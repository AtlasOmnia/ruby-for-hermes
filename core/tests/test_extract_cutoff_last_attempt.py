"""Issue #33, owner decision 2026-12-23 ("skip the cut-off message"): a store with no evidence the model answers it.

After fixtrunc2 a single message whose answer is still cut off is skipped only when the model has answered this store
(an ok batch earlier in the same scan, or ``batches_ok`` in the store's last scan that got a reply). Without that
evidence a first message that is always cut off failed every attempt of every scan, so later messages waited forever.

Now, with no evidence, that one message is skipped on the slot's LAST attempt (``max_attempts_per_slot``), and only
when every earlier attempt of the slot was cut off on that same message and skipped nothing for the store. Nothing is
read from the cut-off answer, the watermark moves past only that message, it counts in ``truncated_skipped``, the store
reports ``cut_off_skipped`` and the attempt ends ``partial`` (not ``ok``). At most one message per store per slot is
skipped, whatever the kind, so a model that cuts off everything skips one message per store per slot and saves nothing.

Round-3 review (N6, N7, N9), added on the parent's instruction: evidence that the model answers a store is an ok
batch that SAVED at least one item for it (``candidates_added``), this scan or the store's last scan with a reply, and
a stored row counts only when its ``model`` is the model that wrote the current cut-off answer. An answer with no items
(small talk) is no evidence. The one-skip bound holds across every attempt of a slot on both paths.

The attempts are driven through the real scheduler (``scan_tick.maybe_run``: slots, attempt count, lease), and every
model double sits UNDER the real ``router.Router`` (llama.cpp and openai-local reply shapes from
``test_extract_cutoff_routes``), so the router builds every cut-off result itself.
"""
from __future__ import annotations

import json

from datetime import timedelta

from conftest import et
from router_helpers import FakeClock, completion_doc, models_doc, slots_doc
from session_fixtures import db_for
from test_extract import H, NOW, cfg, env, seed, wm  # noqa: F401  (env is a fixture)
from test_extract_cutoff_routes import (_no_sockets, items_for, llama_router, local_router,  # noqa: F401
                                        more, refs, saved)
from ruby import paths, rollup, router as router_mod, scan_tick, store

PARTIAL = '{"items": [{"kind": "want", "text": "Renew the pa'           # a JSON prefix (small max_tokens)
R1_REASONING = "Okay, so the user wants me to pull out wants and commitments. Let me look at the first message. It"
SLOTS = [NOW, et(2026, 11, 23, 18, 0), et(2026, 11, 24, 9, 0), et(2026, 11, 24, 18, 0)]   # 09:00 / 18:00 ET


def configure(data_dir, root, **over):
    doc = {"schema": "ruby-scan/v1", "hermes_root": str(root), "memory": {"enabled": False}, **over}
    (data_dir / "scan.json").write_text(json.dumps(doc))


def slot(conn, data_dir, fn, now, *, tries=4, make=llama_router):
    """Every scheduler tick of one slot (more ticks than attempts): (outcome, watermark, truncated_skipped, error,
    calls) per attempt that ran; a tick the scheduler refuses (slot done or out of attempts) is left out."""
    out = []
    for _ in range(tries):
        r, m = make(fn)
        s = scan_tick.maybe_run(conn, data_dir, now, router=r)
        if s is None:
            assert m.payloads == []
            continue
        st = s["stores"]["default"]
        out.append((s["outcome"], wm(conn, "default"), st["truncated_skipped"], st["error"], len(m.payloads)))
    return out


def good(p):
    return items_for(p, per=1)


def cut_first(first):
    return lambda p: ("content", PARTIAL) if first in refs(p) else good(p)


# ---------- the owner's decision: skip on the slot's last attempt ----------

def test_red_always_cut_off_first_message_is_skipped_on_the_last_attempt(env, data_dir):
    root, conn = env
    ids = seed(root, "default", n=3)
    configure(data_dir, root)
    runs = slot(conn, data_dir, cut_first(f"default:{ids[0]}"), NOW)
    # [3] cut -> [1] cut, no evidence: attempts 1 and 2 fail and keep the watermark; attempt 3 skips it -> [2] ok
    assert runs == [("failed", None, 0, None, 2), ("failed", None, 0, None, 2),
                    ("partial", ids[-1], 1, "cut_off_skipped", 3)], runs
    assert saved(conn) == {f"default:{ids[1]}", f"default:{ids[2]}"}     # nothing read from the cut-off answer
    rows = conn.execute("SELECT outcome, invalid_outputs, failures FROM scans ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("failed", 1, 1), ("failed", 1, 1), ("partial", 0, 0)]


def test_red_cut_off_with_no_answer_text_is_skipped_on_the_last_attempt_too(env, data_dir):
    root, conn = env
    ids = seed(root, "default", n=1)
    configure(data_dir, root)
    runs = slot(conn, data_dir, lambda p: ("think",), NOW)
    assert runs == [("failed", None, 0, None, 1), ("failed", None, 0, None, 1),
                    ("partial", ids[0], 1, "cut_off_skipped", 1)], runs
    assert saved(conn) == set()


def test_red_openai_local_cut_off_is_skipped_on_the_last_attempt(env, data_dir):
    root, conn = env
    ids = seed(root, "default", n=2)
    first = f"default:{ids[0]}"
    fn = lambda p: (("doc", lambda d: d["choices"][0]["message"].update(content=R1_REASONING))   # noqa: E731
                    if first in refs(p) else good(p))
    configure(data_dir, root)
    runs = slot(conn, data_dir, fn, NOW, make=local_router)
    assert [r[:4] for r in runs] == [("failed", None, 0, None), ("failed", None, 0, None),
                                     ("partial", ids[1], 1, "cut_off_skipped")], runs
    assert saved(conn) == {f"default:{ids[1]}"}


def test_red_one_attempt_per_slot_skips_on_that_attempt(env, data_dir):
    root, conn = env
    ids = seed(root, "default", n=2)
    configure(data_dir, root, max_attempts_per_slot=1)
    runs = slot(conn, data_dir, cut_first(f"default:{ids[0]}"), NOW)
    assert runs == [("partial", ids[1], 1, "cut_off_skipped", 3)], runs
    assert saved(conn) == {f"default:{ids[1]}"}


# ---------- at most one per store per slot; a model that cuts off everything ----------

def test_red_model_that_cuts_off_everything_skips_one_message_per_slot_and_saves_nothing(env, data_dir):
    root, conn = env
    ids = seed(root, "default", n=6, text="Renew the passport before March and book the vet for Luna")
    configure(data_dir, root)
    per_slot = []
    for now in SLOTS:
        runs = slot(conn, data_dir, lambda p: ("content", PARTIAL), now)
        assert len(runs) == 3 and all(o == "failed" for o, *_ in runs), runs   # the second cut-off fails the attempt
        assert [t for _, _, t, _, _ in runs] == [0, 0, 1], runs
        per_slot.append(runs[-1][1])
    assert per_slot == ids[:4]                     # one message per slot, in order, never more
    assert saved(conn) == set()
    skips = [json.loads(r[0])["default"]["truncated_skipped"] for r in conn.execute("SELECT stores FROM scans")]
    assert len(skips) == 12 and sum(skips) == 4


def test_a_slot_whose_earlier_attempt_already_skipped_a_message_skips_no_second_one(env, data_dir):
    root, conn = env
    ids = seed(root, "default", n=1)
    r, _ = llama_router(good)
    assert scan_tick.run_scan(conn, cfg(root), r, NOW)["outcome"] == "ok"   # a scan that saved a batch (no slot)
    new = more(root, n=2)
    configure(data_dir, root)
    runs = slot(conn, data_dir, lambda p: ("content", PARTIAL), NOW)
    # attempt 1: evidence -> new[0] skipped (fixtrunc2), new[1] fails; attempts 2 and 3: no evidence, new[1] held,
    # and the slot already skipped one message for this store -> no second skip
    assert runs == [("failed", new[0], 1, None, 3), ("failed", new[0], 0, None, 1),
                    ("failed", new[0], 0, None, 1)], runs
    runs = slot(conn, data_dir, lambda p: ("content", PARTIAL), SLOTS[1])
    assert [r[:4] for r in runs] == [("failed", new[0], 0, None), ("failed", new[0], 0, None),
                                     ("partial", new[1], 1, "cut_off_skipped")], runs
    assert saved(conn) == {f"default:{ids[0]}"}


def test_a_message_not_cut_off_on_every_attempt_of_the_slot_is_not_skipped(env, data_dir):
    root, conn = env
    ids = seed(root, "default", n=1)
    configure(data_dir, root)
    offline = scan_tick.maybe_run(conn, data_dir, NOW, router=_Offline())
    assert offline["outcome"] == "offline" and wm(conn, "default") is None
    runs = slot(conn, data_dir, lambda p: ("content", PARTIAL), NOW)
    assert runs == [("failed", None, 0, None, 1), ("failed", None, 0, None, 1)], runs    # no skip in this slot
    runs = slot(conn, data_dir, lambda p: ("content", PARTIAL), SLOTS[1])
    assert runs[-1][:4] == ("partial", ids[0], 1, "cut_off_skipped"), runs


class _Offline:
    """A router whose server is down (the real ``RouterResult`` of an unreachable server)."""

    def complete(self, messages, schema, schema_name="", deadline_s=0.0):
        from ruby.router import RouterResult
        return RouterResult(outcome="offline", error="connect")


def test_an_earlier_attempt_held_on_another_message_is_not_this_one(env, data_dir):
    root, conn = env
    ids = seed(root, "default", n=1)
    configure(data_dir, root)
    key = scan_tick.current_slot(cfg(root), NOW)
    for held in (ids[0], ids[0] + 1000):       # one earlier attempt on this message, one on another
        rec = scan_tick._base(NOW, key)
        rec.update(outcome="failed", stores={"default": {"truncated_skipped": 0, "cut_off_held": held}})
        store.record_scan(conn, rec)
    runs = slot(conn, data_dir, lambda p: ("content", PARTIAL), NOW)
    assert runs == [("failed", None, 0, None, 1)], runs
    assert wm(conn, "default") is None


def test_a_direct_run_scan_outside_the_scheduler_never_counts_as_the_last_attempt(env):
    root, conn = env
    seed(root, "default", n=1)
    for _ in range(4):
        r, _ = llama_router(lambda p: ("content", PARTIAL))
        s = scan_tick.run_scan(conn, cfg(root), r, NOW)
        assert s["outcome"] == "failed" and s["stores"]["default"]["truncated_skipped"] == 0
    assert wm(conn, "default") is None


# ---------- visible, and the fixtrunc2 evidence rule unchanged ----------

def test_the_skip_shows_in_the_daily_rollup(env, data_dir):
    root, conn = env
    ids = seed(root, "default", n=2)
    configure(data_dir, root)
    slot(conn, data_dir, cut_first(f"default:{ids[0]}"), NOW)
    doc = rollup.build(conn, NOW, paths.load_config(data_dir), hold=False)
    assert doc["productivity"]["scan_skipped"]["truncated_skipped"] == 1
    assert doc["productivity"]["scans"]["partial"] == 1 and doc["productivity"]["scans"]["ok"] == 0


def test_a_store_with_evidence_still_skips_on_the_first_attempt_and_ends_ok(env, data_dir):
    root, conn = env
    ids = seed(root, "default", n=2)
    r, _ = llama_router(good)
    assert scan_tick.run_scan(conn, cfg(root), r, NOW)["outcome"] == "ok"
    new = more(root, n=2)
    configure(data_dir, root)
    runs = slot(conn, data_dir, cut_first(f"default:{new[0]}"), NOW)
    assert runs == [("ok", new[1], 1, None, 3)], runs
    assert saved(conn) == {f"default:{i}" for i in ids + new[1:]}


def test_a_store_with_evidence_still_fails_a_cut_off_with_no_answer_text(env, data_dir):
    root, conn = env
    seed(root, "default", n=2)
    r, _ = llama_router(good)
    scan_tick.run_scan(conn, cfg(root), r, NOW)
    before = wm(conn, "default")
    more(root)
    configure(data_dir, root, max_attempts_per_slot=1)
    runs = slot(conn, data_dir, lambda p: ("think",), NOW)
    assert runs == [("failed", before, 0, None, 1)], runs


# ---------- round-3 review N6 / N7 / N9: what counts as evidence; one skip per slot on both paths ----------

CHAT = [  # small talk the model answers at once with no items, and messages that carry a real task (probe N6)
    ("small", "thanks!"),
    ("task", "Pick up Mia's prescription at the Walgreens on 5th before Thursday"),
    ("small", "ok"),
    ("task", "I promised Dana I'd send the lease renewal back by Friday"),
    ("small", "lol yes"),
    ("task", "Remind me to book the vet for Luna's booster next week"),
]
TASK_PREFIX = '{"items": [{"kind": "want", "text": "Pick up M'   # probe N7: max_tokens fits [] but not one item


def seed_chat(root):
    db = db_for(root, "default")
    s = db.session(source="telegram", started=NOW - 5 * H)
    ids = [db.msg(s, "user", text, NOW - 4 * H + k * timedelta(minutes=3)) for k, (_, text) in enumerate(CHAT)]
    db.close()
    return ids


def has_task(p):
    return any(any(t == x["text"] for k, t in CHAT if k == "task") for x in p["messages"])


def lost(conn, ids):
    """Task messages below the watermark whose item was never saved: marked read unseen."""
    w = wm(conn, "default") or 0
    return [i for (k, _), i in zip(CHAT, ids) if k == "task" and i <= w and f"default:{i}" not in saved(conn)]


class NamedLlama:
    """A llama.cpp-shaped server answering as ``model`` (the reply shape of ``LlamaModel``): ``fn(payload)`` ->
    items (a whole answer), or ``("cut", content)`` (finish_reason length with that content)."""

    def __init__(self, fn, model):
        self.fn, self.model = fn, model
        self.payloads: list[dict] = []

    def __call__(self, method, url, body, connect_timeout, total_timeout):
        path = url.split("?", 1)[0]
        if path.endswith("/models"):
            return 200, models_doc([(self.model, "loaded")])
        if path.endswith("/slots"):
            return 200, slots_doc([False])
        payload = json.loads(body["messages"][-1]["content"])
        self.payloads.append(payload)
        out = self.fn(payload)
        if isinstance(out, tuple):
            doc = completion_doc(out[1], model=self.model, completion_tokens=body["max_tokens"])
            doc["choices"][0]["finish_reason"] = "length"
            return 200, doc
        return 200, completion_doc(json.dumps({"items": out}), model=self.model)


def named_router(model):
    def make(fn):
        clock = FakeClock()
        m = NamedLlama(fn, model)
        r = router_mod.Router({"schema": "ruby-router/v1", "base_url": "http://127.0.0.1:18080", "model": model,
                               "poll_interval_s": 30}, transport=m, clock=clock.monotonic, sleep=clock.sleep,
                              health=router_mod.HealthMemory())
        return r, m
    return make


def day(conn, data_dir, fn, slots, make=llama_router):
    """One slot after another, lazily, so the caller can check the store between slots."""
    for now in slots:
        yield slot(conn, data_dir, fn, now, make=make)


def test_red_N6_small_talk_answers_are_no_evidence_one_task_per_slot_at_most(env, data_dir):
    root, conn = env
    ids = seed_chat(root)
    configure(data_dir, root)
    fn = lambda p: ("content", "Okay, the second message mentions a deadline, so") if has_task(p) \
        else []   # noqa: E731
    for k, runs in enumerate(day(conn, data_dir, fn, SLOTS[:2]), 1):
        assert len(runs) == 3 and sum(t for _, _, t, _, _ in runs) == 1, runs
        assert runs[0][2] == runs[1][2] == 0, runs           # small talk saved nothing: no evidence before attempt 3
        assert len(lost(conn, ids)) == k, (runs, lost(conn, ids))
    assert saved(conn) == set()


def test_red_N7_small_max_tokens_one_task_per_slot_at_most(env, data_dir):
    root, conn = env
    ids = seed_chat(root)
    configure(data_dir, root)
    fn = lambda p: ("content", TASK_PREFIX) if has_task(p) else []   # noqa: E731
    for k, runs in enumerate(day(conn, data_dir, fn, SLOTS[:2]), 1):
        assert [t for _, _, t, _, _ in runs] == [0, 0, 1], runs
        assert len(lost(conn, ids)) == k


def test_red_N6_direct_scans_outside_the_scheduler_mark_no_task_read(env):
    root, conn = env
    ids = seed_chat(root)
    for _ in range(6):
        r, _ = llama_router(lambda p: ("content", TASK_PREFIX) if has_task(p) else [])
        s = scan_tick.run_scan(conn, cfg(root), r, NOW)
        assert s["outcome"] == "failed" and s["stores"]["default"]["truncated_skipped"] == 0
    assert lost(conn, ids) == []


def test_red_an_earlier_scan_that_answered_with_no_items_is_no_evidence(env, data_dir):
    root, conn = env
    seed(root, "default", n=1)
    r, _ = llama_router(lambda p: [])
    assert scan_tick.run_scan(conn, cfg(root), r, NOW)["stores"]["default"]["batches_ok"] == 1
    before = wm(conn, "default")
    more(root)
    configure(data_dir, root)
    runs = slot(conn, data_dir, lambda p: ("content", PARTIAL), NOW)
    assert [r[:4] for r in runs[:2]] == [("failed", before, 0, None)] * 2, runs    # no skip before the last attempt


def test_red_N9_evidence_from_another_model_does_not_count(env, data_dir):
    root, conn = env
    ids = seed(root, "default", n=1)
    r, _ = named_router("daily/old-model")(lambda p: items_for(p, per=1))
    assert scan_tick.run_scan(conn, cfg(root), r, NOW)["stores"]["default"]["candidates_added"] == 1
    new = more(root, n=2)
    configure(data_dir, root)
    runs = slot(conn, data_dir, lambda p: ("cut", R1_REASONING), NOW, make=named_router("daily/new-model"))
    assert [r[:4] for r in runs] == [("failed", ids[0], 0, None)] * 2 + [("failed", new[0], 1, "cut_off_skipped")]
    assert saved(conn) == {f"default:{ids[0]}"}


def test_evidence_from_the_same_model_still_counts(env, data_dir):
    root, conn = env
    seed(root, "default", n=1)
    r, _ = named_router("daily/old-model")(lambda p: items_for(p, per=1))
    scan_tick.run_scan(conn, cfg(root), r, NOW)
    new = more(root, n=2)
    configure(data_dir, root)
    runs = slot(conn, data_dir, lambda p: ("cut", R1_REASONING) if f"default:{new[0]}" in refs(p)
                else items_for(p, per=1), NOW, make=named_router("daily/old-model"))
    assert runs == [("ok", new[1], 1, None, 3)], runs


def test_red_the_evidence_path_skips_at_most_one_message_per_slot_over_its_attempts(env, data_dir):
    root, conn = env
    seed(root, "default", n=1)
    r, _ = llama_router(good)
    scan_tick.run_scan(conn, cfg(root), r, NOW)                     # a scan that saved an item (same model)
    a, g1, b, g2 = more(root, n=4)
    cut = {f"default:{a}", f"default:{b}"}
    fn = lambda p: ("content", PARTIAL) if cut & set(refs(p)) else good(p)   # noqa: E731
    configure(data_dir, root)
    runs = slot(conn, data_dir, fn, NOW)
    # attempt 1: evidence -> a skipped, g1 saved, b cut (a second skip) -> failed. Attempt 2 now has evidence again
    # (g1 was saved), but this slot already skipped a message for the store: no second skip, in any attempt.
    assert [r[:4] for r in runs] == [("failed", g1, 1, None)] + [("failed", g1, 0, None)] * 2, runs
    runs = slot(conn, data_dir, fn, SLOTS[1])
    assert sum(t for _, _, t, _, _ in runs) == 1 and wm(conn, "default") == g2, runs
    assert f"default:{g1}" in saved(conn) and f"default:{g2}" in saved(conn)


def test_an_earlier_attempt_that_stopped_with_an_error_may_have_skipped_so_none_follows(env, data_dir):
    root, conn = env
    seed(root, "default", n=1)
    r, _ = llama_router(good)
    scan_tick.run_scan(conn, cfg(root), r, NOW)                     # a scan that saved an item (same model)
    before = wm(conn, "default")
    more(root, n=2)
    configure(data_dir, root)
    rec = scan_tick._base(NOW, scan_tick.current_slot(cfg(root), NOW))
    rec.update(outcome="error", error="OSError")                    # what maybe_run records after an exception
    store.record_scan(conn, rec)
    runs = slot(conn, data_dir, lambda p: ("content", PARTIAL), NOW)
    assert [r[:4] for r in runs] == [("failed", before, 0, None)] * 2, runs
