"""Issue #33 (follow-up): a scan answer cut off at the model's token limit must not block later scans.

The model double sits UNDER the real ``router.Router`` (llama.cpp client): a scripted transport answers each
completion with the JSON the "model" would write, and when that JSON is longer than the double's allowance it
returns the first part only with ``finish_reason`` ``length`` — the reply a real server sends when ``max_tokens``
runs out. The router itself turns that into ``invalid_output`` / ``truncated``, so the shape under test is the one
``Router._complete`` produces, not one written here.
"""
from __future__ import annotations

import json
import sqlite3

from router_helpers import FakeClock, completion_doc, models_doc, slots_doc
from test_extract import H, NOW, cfg, env, seed, wm  # noqa: F401  (env is a fixture)
from test_extract_cutoff_routes import more
from ruby import extract, router as router_mod, scan_tick, store

MODEL = "daily/test-model"
BASE = "http://127.0.0.1:18080"
ALLOWANCE = 1500   # characters of answer the double can write before it is cut off
PER = 4            # items per message: 4 messages -> about 2,100 characters (cut off), 2 messages -> about 1,050


def items_for(payload, per=PER):
    return [{"kind": "want", "text": f"item {k} from {m['ref']} with a few more words", "due": None,
             "message_ref": m["ref"], "confidence": 0.6} for m in payload["messages"] for k in range(per)]


def refs(payload):
    return [m["ref"] for m in payload["messages"]]


class ModelTransport:
    """llama.cpp-shaped transport: ``fn(payload)`` -> items, or ``(status, doc)`` to answer as is."""

    def __init__(self, fn, clock, cost_s=0.0, allowance=ALLOWANCE):
        self.fn, self.clock, self.cost_s, self.allowance = fn, clock, cost_s, allowance
        self.payloads: list[dict] = []
        self.cut: list[bool] = []

    def __call__(self, method, url, body, connect_timeout, total_timeout):
        path = url.split("?", 1)[0]
        if path.endswith("/models"):
            return 200, models_doc([(MODEL, "loaded")])
        if path.endswith("/slots"):
            return 200, slots_doc([False])
        payload = json.loads(body["messages"][-1]["content"])
        self.payloads.append(payload)
        self.clock.t += self.cost_s
        out = self.fn(payload)
        if isinstance(out, tuple):
            self.cut.append(False)
            return out
        text = json.dumps({"items": out})
        cut = len(text) > self.allowance
        self.cut.append(cut)
        doc = completion_doc(text[:self.allowance] if cut else text, model=MODEL,
                             completion_tokens=body["max_tokens"] if cut else 30)
        if cut:
            doc["choices"][0]["finish_reason"] = "length"
        return 200, doc


def make_router(fn, cost_s=0.0, allowance=ALLOWANCE):
    clock = FakeClock()
    t = ModelTransport(fn, clock, cost_s=cost_s, allowance=allowance)
    r = router_mod.Router({"schema": "ruby-router/v1", "base_url": BASE, "model": MODEL, "poll_interval_s": 30},
                          transport=t, clock=clock.monotonic, sleep=clock.sleep, health=router_mod.HealthMemory())
    return r, t, clock


def count(conn):
    return conn.execute("SELECT count(*) FROM candidates").fetchone()[0]


def saved_refs(conn):
    return {r[0] for r in conn.execute("SELECT message_ref FROM candidates")}


def test_the_double_gets_the_routers_own_cut_off_shape():
    r, t, _ = make_router(lambda p: items_for(p, per=40))
    res = r.complete(extract.build_messages({"messages": [{"message_ref": "default:1", "session_ref": "s",
                                                            "role": "user", "time": "t", "source": "tui",
                                                            "text": "x"}]}, NOW),
                     extract.SCHEMA, schema_name="ruby_extract", deadline_s=600)
    assert (res.outcome, res.error, res.data) == ("invalid_output", "truncated", None) and t.cut == [True]


def test_cut_off_group_is_split_and_every_item_saved(env):
    root, conn = env
    ids = seed(root, "default", n=4)
    r, t, _ = make_router(items_for)
    summary = scan_tick.run_scan(conn, cfg(root), r, NOW)
    st = summary["stores"]["default"]
    assert [len(p["messages"]) for p in t.payloads] == [4, 2, 2] and t.cut == [True, False, False]
    assert summary["outcome"] == "ok" and summary["failures"] == 0 and summary["invalid_outputs"] == 0
    assert count(conn) == 4 * PER and wm(conn, "default") == ids[-1]
    assert st["truncated_split"] == 1 and st["batches_split"] == 1 and st["truncated_skipped"] == 0
    assert tuple(conn.execute("SELECT outcome, invalid_outputs FROM scans").fetchone()) == ("ok", 0)


def test_single_message_still_cut_off_is_skipped_and_the_scan_moves_on(env):
    root, conn = env
    ids = seed(root, "default", n=4)
    last = f"default:{ids[-1]}"
    r, t, _ = make_router(lambda p: items_for(p, per=40 if last in refs(p) else 1))
    summary = scan_tick.run_scan(conn, cfg(root), r, NOW)
    st = summary["stores"]["default"]
    # 4 cut -> [1,2] ok -> [3,4] cut -> [3] ok -> [4] cut, skipped
    assert [len(p["messages"]) for p in t.payloads] == [4, 2, 2, 1, 1]
    assert t.cut == [True, False, True, False, True]
    assert st["truncated_split"] == 2 and st["truncated_skipped"] == 1 and st["batches_split"] == 2
    assert saved_refs(conn) == {f"default:{i}" for i in ids[:3]}     # nothing made up from the partial answer
    assert summary["outcome"] == "ok" and wm(conn, "default") == ids[-1]
    # A newer message is read by the next scan; the cut-off message is not asked about again.
    db = sqlite3.connect(str(root / "state.db"), isolation_level=None)
    new = db.execute("INSERT INTO messages(session_id, role, content, timestamp) VALUES ('s001','user',?,?)",
                     ("please find a newer thing", (NOW - 2 * H).timestamp())).lastrowid
    db.close()
    r2, t2, _ = make_router(lambda p: items_for(p, per=1))
    scan_tick.run_scan(conn, cfg(root), r2, NOW)
    assert [refs(p) for p in t2.payloads] == [[f"default:{new}"]] and wm(conn, "default") == new


def test_a_lone_message_cut_off_on_the_first_ask_is_skipped(env):
    """Once the store's last scan saved a batch (round 2, F1'; on a fresh store it is a failure instead:
    ``test_extract_cutoff_evidence``)."""
    root, conn = env
    seed(root, "default", n=1)
    scan_tick.run_scan(conn, cfg(root), make_router(lambda p: items_for(p, per=1))[0], NOW)
    before = count(conn)
    ids = more(root)
    r, t, _ = make_router(lambda p: items_for(p, per=40))
    summary = scan_tick.run_scan(conn, cfg(root), r, NOW)
    st = summary["stores"]["default"]
    assert len(t.payloads) == 1 and count(conn) == before
    assert summary["outcome"] == "ok" and wm(conn, "default") == ids[0]
    assert st["truncated_skipped"] == 1 and st["truncated_split"] == 0 and st["batches_failed"] == 0


def test_failed_half_after_a_cut_off_keeps_watermark_before_unsaved_messages(env):
    root, conn = env
    ids = seed(root, "default", n=4)

    def fn(p):
        if len(p["messages"]) == 4 or refs(p)[0] == f"default:{ids[0]}":
            return items_for(p)
        return 500, None

    r, t, _ = make_router(fn)
    summary = scan_tick.run_scan(conn, cfg(root), r, NOW)
    assert len(t.payloads) == 3 and summary["outcome"] == "http_error"
    assert wm(conn, "default") == ids[1] and saved_refs(conn) == {f"default:{i}" for i in ids[:2]}
    r2, t2, _ = make_router(lambda p: items_for(p, per=1))
    scan_tick.run_scan(conn, cfg(root), r2, NOW)
    assert refs(t2.payloads[0]) == [f"default:{i}" for i in ids[2:]] and wm(conn, "default") == ids[-1]


def test_halves_wait_when_the_scan_budget_is_spent(env):
    root, conn = env
    ids = seed(root, "default", n=4)
    r, t, clock = make_router(items_for, cost_s=100)      # each answer takes 100 s of a 150 s budget
    summary = scan_tick.run_scan(conn, cfg(root, wait_deadline_s=150), r, NOW, clock=clock.monotonic)
    st = summary["stores"]["default"]
    assert len(t.payloads) == 2 and st["deferred_budget"] == 1 and st["truncated_split"] == 1
    assert wm(conn, "default") == ids[1] and summary["outcome"] == "ok"   # the second half waits for the next slot


def test_an_unreadable_answer_that_was_not_cut_off_still_fails_as_before(env):
    root, conn = env
    seed(root, "default", n=4)
    r, t, _ = make_router(lambda p: (200, completion_doc('{"items": [', model=MODEL)))   # finish_reason stop
    summary = scan_tick.run_scan(conn, cfg(root), r, NOW)
    st = summary["stores"]["default"]
    assert len(t.payloads) == 1 and summary["outcome"] == "failed" and summary["invalid_outputs"] == 1
    assert wm(conn, "default") is None and st["truncated_split"] == 0 and st["truncated_skipped"] == 0
    assert store.get_watermark(conn, "default") is None
