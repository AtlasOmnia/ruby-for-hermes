"""Judgement with local context (``judge.json`` ``read_context``, docs/CONTEXT.md): only a model on this machine sees
an item, only while it is live at the moment of the request, and nothing from it is stored or sent. Everything here is
invented; every model answer is replayed by a fake transport."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from imsg_helpers import NOT_STARTED, FakeImsg, write_binding
from judge_helpers import (MODEL, bill, cal, collectors, decision, mail, make_router, posted_user_text, ready_script,
                           task)
from router_helpers import FakeTransport, completion_doc
from send_helpers import Boom, FakeTelegram, write_env
from ruby import context_review as cr, context_store as cs, judge, judge_tick, paths, router as router_mod, store, tick
from test_tick_judge import CCFG, T0, rows, setup  # noqa: F401  (setup = fixture)

FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "context_judgment.json").read_text(encoding="utf-8"))
SRC = "notes-export"
TASK = task(1, "2026-11-23", title="Renew library card")
CODE_TEXT = "Renew library card — due today."
SECRETIVE = "Quillfeather promised the marmalade to Ottoline"
MARKERS = ("Quillfeather", "marmalade", "Ottoline")
QUOTING = decision("offer", "todoist:1", "Quillfeather says renew the library card.", trigger="ottoline_marmalade")
PLAIN = decision("offer", "todoist:1", "Your library card renewal is due today.")
SILENT = decision("silent")


def put(data, ident="one", text=SECRETIVE, kind="development", at=T0, **over):
    doc = {"schema": "ruby-context/v1", "source": SRC, "id": ident, "kind": kind, "text": text,
           "observed_at": (at - timedelta(hours=1)).isoformat(), "expires_at": (at + timedelta(days=5)).isoformat(),
           **over}
    with cs.Store(data, create=True) as s:
        s.state["enabled"] = True
        cs.allow(s.state, SRC)
        cs.import_payload(s.state, json.dumps(doc).encode(), source=SRC, now=at)
        s.save()


def change(data, fn):
    with cs.Store(data, write=True) as s:
        fn(s.state)
        s.save()


def revoke(data):
    change(data, lambda st: cs.revoke(st, SRC))


def switch(data, on):
    (data / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", "read_context": on}))


def go(recs, *answers, now=T0, on=None, telegram=None, **cfg):
    """One tick with the real router client. ``on``: {"GET /slots" | "POST": fn(call index)} run when a call arrives."""
    r, t, c = make_router(ready_script(*answers), **cfg)
    inner, seen = r.transport, {}

    def transport(method, url, body, *rest):
        key = "POST" if method == "POST" else f"{method} /" + url.split("/", 3)[3].split("?")[0]
        seen[key] = seen.get(key, -1) + 1
        if on and key in on:
            on[key](seen[key])
        return inner(method, url, json.loads(json.dumps(body)), *rest)
    r.transport = transport
    for _, ep in r.chain:
        ep.transport = transport
    rec = tick.run(now=now, collectors=collectors(recs), judge_router=r, clock=c.monotonic,
                   **({"transport": telegram} if telegram is not None else {}))
    return rec, t


def leaked(data, markers=MARKERS):
    """Files outside ``context/`` that hold any marker."""
    out = []
    for p in sorted(data.parent.rglob("*")):
        if p.is_file() and (data / "context") not in p.parents:
            raw = p.read_bytes().lower()
            out += [p.name for m in markers if m.lower().encode() in raw]
    return out


def offers(data):
    return rows(data, "SELECT text, trigger, item_ref FROM offers")


@pytest.fixture
def on(setup):
    data = setup(judge_cfg={"read_context": True})
    put(data)
    return data


# ---------------------------------------------------------------- the setting

def test_setting_is_off_by_default_and_strict():
    assert judge.parse_config({})["read_context"] is False
    for bad in ("true", 1, None):
        with pytest.raises(judge.ConfigError):
            judge.parse_config({"read_context": bad})


@pytest.mark.parametrize("cfg", [None, {"read_context": False}])
def test_without_the_setting_the_store_is_never_opened_and_the_prompt_is_unchanged(setup, monkeypatch, cfg):
    data = setup(judge_cfg=cfg)
    _, bare = go({"todoist": [TASK]}, SILENT)
    (data / "ruby.db").unlink()
    put(data)
    monkeypatch.setattr(cs, "Store", lambda *a, **k: pytest.fail("the context store was opened"))
    from ruby import context_judge as cj
    monkeypatch.setattr(cj, "start", lambda *a, **k: pytest.fail("the context code ran"))
    rec, t = go({"todoist": [TASK]}, SILENT)
    assert rec["decision"] == "model_silent"
    assert t.posts()[0][2] == bare.posts()[0][2]


def test_with_the_setting_but_nothing_eligible_the_request_is_unchanged(setup):
    data = setup()
    _, bare = go({"todoist": [TASK]}, SILENT)
    (data / "ruby.db").unlink()
    switch(data, True)
    _, t = go({"todoist": [TASK]}, SILENT)
    assert t.posts()[0][2] == bare.posts()[0][2]


# ---------------------------------------------------------------- replayed scenarios

@pytest.mark.parametrize("case", FIXTURES["scenarios"], ids=lambda c: c["name"])
def test_replayed_scenario(setup, case):
    data = setup(judge_cfg={"read_context": True})
    for n, step in enumerate(case["steps"]):
        now, where = datetime.fromisoformat(step["at"]), f"step {n}"
        for op, *arg in step.get("context", []):
            if op == "import":
                put(data, arg[0]["id"], at=now, **{k: v for k, v in arg[0].items() if k != "id"})
            elif op == "done":
                change(data, lambda st: cr.record_feedback(st, SRC, arg[0], "done", now))
            else:
                revoke(data)
        if step.get("useful"):
            conn = store.open_store(data)
            store.set_feedback(conn, conn.execute("SELECT max(id) FROM offers").fetchone()[0], "useful", now)
            conn.close()
        before = len(offers(data)) if (data / "ruby.db").exists() else 0
        answers = [decision(a["decision"], a.get("item_ref"), a.get("text")) for a in step["answers"]]
        rec, t = go({"todoist": [task(i, due, title=title) for i, due, title in step["tasks"]]}, *answers, now=now)
        assert [rec["decision"], rec["reason"]] == step["expect"], where
        assert len(t.posts()) == len(answers), where
        first = posted_user_text(t, 0) if answers else ""
        assert all(s in first for s in step.get("seen", [])), where
        assert not any(s in first for s in step.get("unseen", [])), where
        assert [o["text"] for o in offers(data)][before:] == ([step["message"]] if "message" in step else []), where
        if "ratings" in step:
            assert rows(data, "SELECT count(*) AS n FROM feedback WHERE label = 'useful'")[0]["n"] == step["ratings"]
        if step.get("store_empty"):
            with cs.Store(data) as s:
                assert (s.state["items"], s.state["feedback"], s.state["sources"]) == ({}, {}, [])
    assert leaked(data, ("Brightwave", "Orlagh", "Tamsin", "Delphine", "Zebedee")) == []


# ---------------------------------------------------------------- nothing from context is stored or sent

def test_only_the_decision_and_the_item_are_used_from_an_answer_that_saw_context(on):
    answer = {**QUOTING, "related_refs": ["todoist:2"], "ask_when": True,
              "proposed_action": {"action_type": "todoist.reschedule", "params": {"due": "2026-11-25"},
                                  "reason_ref": "todoist:1"}}
    rec, t = go({"todoist": [TASK, task(2, "2026-11-24", title="Return the drill")]}, answer)
    assert (rec["decision"], rec["reason"]) == ("offer", "shadow_prepared")
    assert "Quillfeather" in posted_user_text(t)
    assert offers(on) == [{"text": CODE_TEXT, "trigger": None, "item_ref": "todoist:1"}]
    assert rec.get("action_outcome") is None
    assert {r["topic"] for r in rows(on, "SELECT topic FROM offer_topics")} == {"todoist:1"}
    assert leaked(on) == []


def test_recorded_request_hash_does_not_depend_on_context(on):
    rec, _ = go({"todoist": [TASK]}, SILENT)
    (on / "ruby.db").unlink()
    revoke(on)
    assert go({"todoist": [TASK]}, SILENT)[0]["request_hash"] == rec["request_hash"]


@pytest.mark.parametrize("recs,ref", [
    ({"mail": [mail(5, "Parcel at the depot")]}, "mail:5"),                                    # no title to name
    ({"todoist": [task(1, "2026-11-23", lane="work", title="Submit the staffing grid")]}, "todoist:1"),
    ({"todoist": [{**TASK, "local_only": True}]}, "todoist:1"),
    ({"todoist": [task(1, "2026-11-23", title="Is the shed locked?")]}, "todoist:1"),         # code cannot word it
])
def test_an_item_code_cannot_word_is_judged_again_without_context(on, recs, ref):
    rec, t = go(recs, {**QUOTING, "item_ref": ref}, SILENT)
    assert rec["decision"] == "model_silent" and len(t.posts()) == 2
    assert "Quillfeather" in posted_user_text(t, 0) and "owner_context" not in posted_user_text(t, 1)
    assert "context_retry" in rec["gate_reason"]


@pytest.mark.parametrize("source,rec,text", [
    ("todoist", task(1, "2026-11-20", title="Renew library card", overdue=True), "Renew library card — overdue."),
    ("todoist", task(1, "2026-11-23T15:00:00-05:00", title="Call the bakery"), "Call the bakery — today at 3 PM."),
    ("calendar", cal("a", "2026-11-23T09:45:00-05:00"), "Dentist checkup — today at 9:45 AM."),
    ("bills", bill(4, "2026-11-23"), "Water utility — due today."),
])
def test_wording_comes_from_the_record_alone(on, source, rec, text):
    go({source: [rec]}, {**QUOTING, "item_ref": rec["ref"]})
    assert [o["text"] for o in offers(on)] == [text] and leaked(on) == []


# ---------------------------------------------------------------- which items

def test_conversation_summaries_are_always_excluded(setup):
    data = setup(judge_cfg={"read_context": True})
    put(data, "chat", kind="conversation")
    put(data, "conv:42", kind="commitment")          # an id that belongs to a summary
    put(data, "ok", text="The library moved to Elm Square", kind="development")
    _, t = go({"todoist": [TASK]}, SILENT)
    assert "Elm Square" in posted_user_text(t) and "Quillfeather" not in posted_user_text(t)


@pytest.mark.parametrize("how", ["disabled", "source", "done", "expired", "secret"])
def test_items_that_are_not_live_are_not_shown(on, how):
    now = T0
    if how == "disabled":
        change(on, lambda st: st.update(enabled=False))
    elif how == "source":
        change(on, lambda st: st.update(sources=[]))
    elif how == "done":
        change(on, lambda st: cr.record_feedback(st, SRC, "one", "done", T0))
    elif how == "expired":
        now = T0 + timedelta(days=7)
    else:
        put(on, text=SECRETIVE + " token ghp_" + "a1B2c3D4e5" * 4)
    _, t = go({"todoist": [TASK]}, SILENT, now=now)
    assert "owner_context" not in posted_user_text(t)


def test_count_and_size_are_bounded_newest_first(setup):
    from ruby import context_judge as cj
    data = setup(judge_cfg={"read_context": True})
    for i in range(12):
        put(data, f"i{i}", text=f"entry{i:02d} " + "<&>" * 1000, observed_at=(T0 - timedelta(hours=1 + i)).isoformat())
    _, t = go({"todoist": [TASK]}, SILENT)
    text = posted_user_text(t)
    assert "entry00" in text and "entry11" not in text
    assert 0 < text.count("<item ") <= cj.MAX_ITEMS
    section = text[:text.index("</owner_context>")]
    assert len(section) <= cj.MAX_CHARS + len(cj.HEADER) + 100


def test_unusable_store_means_no_context_and_a_normal_check(on):
    state = on / "context" / "state.json"
    if os.name == "nt":   # no POSIX mode bits there: a damaged store instead
        state.write_bytes(b"{")
    else:
        state.chmod(0o644)
    rec, t = go({"todoist": [TASK]}, PLAIN)
    assert rec["reason"] == "shadow_prepared" and "owner_context" not in posted_user_text(t)


# ---------------------------------------------------------------- which model

def ep(**cfg):
    return router_mod.Router({"model": MODEL, **cfg}, transport=None if cfg.get("client") else FakeTransport({}))


@pytest.mark.parametrize("cfg,ok", [
    ({}, True), ({"base_url": "http://[::1]:18080"}, True), ({"client": "openai-local"}, True),
    ({"base_url": "http://localhost:18080"}, False),                                        # a name, not an address
    ({"base_url": "http://192.168.7.2:18080", "allowed_hosts": ["192.168.7.2"]}, False),
    ({"base_url": "http://100.64.0.9:18080", "allowed_hosts": ["100.64.0.9"]}, False),
    ({"api_key_env": "HERMES_PROVIDER_SAMPLE_API_KEY"}, False),                             # a keyed relay
])
def test_only_a_keyless_loopback_endpoint_counts_as_local(cfg, ok):
    from ruby import context_judge as cj
    assert cj.is_local(ep(**cfg)) is ok


def test_a_hermes_route_never_gets_context():
    from ruby import context_judge as cj
    r = ep()
    r.hermes = object()
    assert cj.is_local(r) is False
    r.cfg["client"], r.hermes = "hermes", None
    assert cj.is_local(r) is False
    r = ep()
    r.hermes, r.cfg["hermes"] = SimpleNamespace(location="local"), {"route": "x"}   # and the client refuses the hook itself, before anything is sent
    res = r.complete([{"role": "user", "content": "x"}], {}, prepare=lambda *a: pytest.fail("prepared"))
    assert (res.outcome, res.error) == ("error", "override_unsupported")


def test_a_lan_primary_gets_the_plain_prompt(on):
    _, t = go({"todoist": [TASK]}, SILENT, base_url="http://192.168.7.2:18080", allowed_hosts=["192.168.7.2"])
    assert len(t.posts()) == 1 and "owner_context" not in posted_user_text(t)


def test_a_fallback_that_is_not_loopback_gets_the_plain_prompt_and_its_wording_stands(on):
    lan = {"label": "lan", "base_url": "http://192.168.7.2:18080", "model": MODEL}
    rec, t = go({"todoist": [TASK]}, (500, None), PLAIN, allowed_hosts=["192.168.7.2"], fallbacks=[lan])
    assert [c[1].split("/")[2] for c in t.posts()] == ["127.0.0.1:18080", "192.168.7.2:18080"]
    assert "Quillfeather" in posted_user_text(t, 0) and "owner_context" not in posted_user_text(t, 1)
    assert offers(on)[0]["text"] == PLAIN["text"] and rec["reason"] == "shadow_prepared"


def test_openai_local_request_is_prepared_right_before_it_is_sent():
    calls, order = [], []

    def lt(method, port, path, body, *_):
        order.append(method)
        if method == "GET":
            return 200, json.dumps({"object": "list", "data": [{"id": MODEL}]}).encode()
        calls.append(json.loads(body))
        return 200, json.dumps(completion_doc({"a": 1})).encode()
    r = router_mod.Router({"model": MODEL, "client": "openai-local"}, local_transport=lt)

    def prepare(endpoint, messages, max_tokens):
        order.append("prepare")
        return [{"role": "user", "content": "with context"}]
    res = r.complete([{"role": "user", "content": "plain"}], {"type": "object"}, deadline_s=5, prepare=prepare)
    assert res.outcome == "ok" and order == ["GET", "prepare", "POST"]
    assert calls[0]["messages"][0]["content"] == "with context"


def test_context_that_does_not_fit_the_endpoint_is_left_out(on):
    _, t = go({"todoist": [TASK]}, SILENT, context_limit_tokens=8192)
    assert len(t.posts()) == 1 and "owner_context" not in posted_user_text(t)


# ---------------------------------------------------------------- checked again right before each send

@pytest.mark.parametrize("undo", [revoke, lambda d: switch(d, False)], ids=["revoked", "switched_off"])
def test_a_change_while_waiting_for_the_model_reaches_the_request(on, undo):
    # the first /slots poll is the tick's own wait; the second is the last step before the request itself
    rec, t = go({"todoist": [TASK]}, PLAIN, on={"GET /slots": lambda n: undo(on) if n == 1 else None})
    assert len(t.posts()) == 1 and "owner_context" not in posted_user_text(t)
    assert rec["reason"] == "shadow_prepared" and offers(on)[0]["text"] == PLAIN["text"]


@pytest.mark.parametrize("first", [QUOTING, SILENT], ids=["offer", "silent"])
@pytest.mark.parametrize("undo", [revoke, lambda d: switch(d, False)], ids=["revoked", "switched_off"])
def test_a_change_during_the_call_discards_the_answer(on, first, undo):
    rec, t = go({"todoist": [TASK]}, first, PLAIN, on={"POST": lambda n: undo(on) if n == 0 else None})
    assert len(t.posts()) == 2 and "owner_context" not in posted_user_text(t, 1)
    assert [o["text"] for o in offers(on)] == [PLAIN["text"]] and leaked(on) == []


def test_a_change_after_the_answer_stops_the_message_and_the_next_check_judges_again(on, monkeypatch):
    real = judge_tick._delivery_block

    def block(*a, **k):
        revoke(on)
        return real(*a, **k)
    monkeypatch.setattr(judge_tick, "_delivery_block", block)
    rec, _ = go({"todoist": [TASK]}, QUOTING)
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "context_changed", "dropped")
    assert offers(on) == []
    monkeypatch.setattr(judge_tick, "_delivery_block", real)
    rec, t = go({"todoist": [TASK]}, PLAIN, now=T0 + timedelta(minutes=30))
    assert rec["reason"] == "shadow_prepared" and "owner_context" not in posted_user_text(t)


# ---------------------------------------------------------------- live delivery follows the unknown-lane rule

@pytest.fixture
def live(data_dir):
    (data_dir / "collectors.json").write_text(json.dumps(CCFG))
    (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.set_mode(data_dir, "pilot", by="test", now=T0 - timedelta(days=30))
    write_env(data_dir.parent)
    switch(data_dir, True)
    put(data_dir)
    return data_dir


def test_live_on_telegram_context_is_not_read_and_messages_go_out_as_before(live):
    tg = FakeTelegram()
    rec, t = go({"todoist": [TASK]}, PLAIN, telegram=tg)
    assert "owner_context" not in posted_user_text(t) and rec["reason"] == "sent" and len(tg.calls) == 1


def test_live_on_imessage_the_code_wording_goes_out_and_never_falls_back_to_telegram(live, tmp_path, monkeypatch):
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    write_binding(live.parent, fake, fallback="telegram")
    fake.set({"send": {"error": NOT_STARTED}})
    rec, _ = go({"todoist": [TASK]}, QUOTING, telegram=Boom())
    assert rec["reason"] == "send_refused:held_work_imessage_only"
    fake.set({"send": {"ok": "G2"}})
    rec, t = go({"todoist": [TASK]}, QUOTING, now=T0 + timedelta(minutes=30), telegram=Boom())
    assert rec["reason"] == "sent" and "Quillfeather" in posted_user_text(t)
    assert CODE_TEXT in fake.texts()[-1] and leaked(live) == []


# ---------------------------------------------------------------- nothing else reads it

def test_only_the_check_in_tick_uses_context():
    root = Path(judge_tick.__file__).parent
    users = {p.relative_to(root).as_posix() for p in root.rglob("*.py")
             if "context_judge" in p.read_text(encoding="utf-8")}
    assert users == {"judge_tick.py"}
