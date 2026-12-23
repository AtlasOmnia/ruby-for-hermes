"""Review 7 P3 (owner: release-blocking): on a Hermes route treated as remote, a check-in leaves out an earlier message
thread -- Ruby's earlier text, the user's reply to it and what changed since -- in which Ruby recognises a secret
(``secrets.contains``, the check ``judge_tick._holds_secret`` uses), the same way it leaves out a WORK thread
(``threads.tainted``). Counted with the other left-out parts; nothing of the secret is in the request, in what Ruby
stores about the tick or in its output. A reviewed local route is unchanged. The daily messages (rhythm) carry no
thread at all, so nothing of a thread reaches them either.

Synthetic only: the Hermes LLM facade is ``test_model4.FakeLlm``; invented items, replies and keys; no sockets.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import collectors, decision, task
from rhythm_helpers import setup as rsetup
from send_helpers import FakeTelegram
from test_hosted_privacy_fixes import Llm, _doc
from test_model4 import CLOUD, LOCAL, OFFER, T0, TASK, FakeLlm, _offline, hcfg, make, rows, run_tick, setup  # noqa: F401
from ruby import cooldown, judge_tick, secrets, store, threads, tick

TOKEN = "ghp_" + "Zq8Lm2Vx7Rt4Nw6Ks9Pd3Hf5Jb1Gc0Ya2Ue4Wo"[:36]   # invented, GitHub-shaped
OTHER = task(9, "2026-11-23", title="Return the borrowed ladder")
OTHER_OFFER = decision("offer", "todoist:9", "The ladder goes back today.")
SEEDED = {"offers", "offer_topics", "commitments"}   # where the test itself put the secret (local data)

# where in the earlier-message thread the secret sits, and a harmless value for the same spot
CASES = {
    "reply": ({"reply": f"done, the door code is {TOKEN}"}, {"reply": "done, renewed it at the front desk"}),
    "earlier_text": ({"text": f"Your library card renewal is due; the saved code is {TOKEN}."},
                     {"text": "Your library card renewal is due on Monday."}),
    "since": ({"since_status": TOKEN}, {"since_status": "waiting"}),
}


def _seed(data, *, at, reply=None, text="About renewing the library card", since_status=None, cooled=False):
    """An earlier Ruby message about TASK (shadow and live rows), as the tick stores it, with the user's reply."""
    conn = store.open_store(data)
    try:
        for shadow in (0, 1):
            iso = store.iso(at)
            oid = conn.execute("INSERT INTO offers(tag, lane, item_ref, text, state, created_at, updated_at) "
                               "VALUES ('interrupt','personal','todoist:1',?,'resolved',?,?)", (text, iso, iso)).lastrowid
            state = cooldown.current_state(["todoist:1"], [TASK], at)["todoist:1"] if cooled else \
                {"f": cooldown.diff_fields(TASK)}
            if since_status is not None:
                state["f"] = {**state["f"], "status": since_status}
            conn.execute("INSERT INTO offer_topics(tick_id, offer_id, topic, state, shadow, created_at) "
                         "VALUES (?,?,?,?,?,?)", (f"seed-{shadow}", oid, "todoist:1",
                                                  json.dumps({**state, "u": 0}, sort_keys=True), shadow, iso))
            if reply is not None:
                conn.execute("INSERT INTO commitments(offer_id, item_ref, lane, shadow, state, reply, asked_at, "
                             "replied_at, closed_at, updated_at) VALUES (?,'todoist:1','personal',?,'done',?,?,?,?,?)",
                             (oid, shadow, reply, iso, iso, iso, iso))
        conn.commit()
    finally:
        conn.close()


def _sent(llm) -> str:
    return json.dumps([c["messages"] for c in llm.calls], ensure_ascii=False)


def _gate(data) -> list:
    return (rows(data, "SELECT gate_reason FROM ticks ORDER BY id DESC LIMIT 1")[0]["gate_reason"] or "").split(",")


def _stored_elsewhere(data) -> list:
    """Every table except the ones the test seeded: where does the secret appear?"""
    conn = store.open_store(data)
    try:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        hits = []
        for name in names:
            if name in SEEDED:
                continue
            for r in conn.execute(f'SELECT * FROM "{name}"'):
                if TOKEN in json.dumps([str(v) for v in tuple(r)], ensure_ascii=False):
                    hits.append(name)
        return hits
    finally:
        conn.close()


def test_premise_the_invented_token_is_a_secret_and_the_controls_are_not():
    assert len(TOKEN) == 40 and secrets.contains(TOKEN)
    for _, clean in CASES.values():
        assert not any(secrets.contains(str(v)) for v in clean.values())
    assert not judge_tick._holds_secret(TASK)


@pytest.mark.parametrize("where", list(CASES))
def test_hosted_checkin_leaves_out_an_earlier_message_thread_holding_a_secret(setup, where, capsys, caplog):
    data = setup(CLOUD)
    _seed(data, at=T0 - timedelta(days=4), **CASES[where][0])
    llm = FakeLlm(OFFER)
    with caplog.at_level(logging.DEBUG):
        rec, _ = run_tick(CLOUD, {"todoist": [TASK]}, llm)
    assert (rec["decision"], rec["reason"]) == ("offer", "shadow_prepared")
    assert len(llm.calls) == 1
    sent = _sent(llm)
    assert "Renew library card" in sent                       # the item itself is still judged
    assert TOKEN not in sent and TOKEN[4:20] not in sent
    assert '<thread ref=\\"todoist:1\\"' not in sent          # the whole thread is left out, as a WORK one is
    assert "work_excluded:1" in _gate(data)                   # counted like the other left-out parts (no text)
    assert rec.get("thread_items_shown", 0) == 0
    assert _stored_elsewhere(data) == []                      # not in the tick row, snapshot, offer ... anything
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err + caplog.text
    assert TOKEN not in json.dumps(rec, default=str)


@pytest.mark.parametrize("where", list(CASES))
def test_control_the_same_thread_without_a_secret_is_still_shown(setup, where):
    data = setup(CLOUD)
    _seed(data, at=T0 - timedelta(days=4), **CASES[where][1])
    llm = FakeLlm(OFFER)
    run_tick(CLOUD, {"todoist": [TASK]}, llm)
    sent = _sent(llm)
    assert '<thread ref=\\"todoist:1\\"' in sent
    value = next(iter(CASES[where][1].values()))
    assert value in sent
    assert not any(x.startswith("work_excluded") for x in _gate(data))


@pytest.mark.parametrize("where", list(CASES))
def test_reviewed_local_route_still_sees_the_thread(setup, where):
    data = setup(LOCAL)
    _seed(data, at=T0 - timedelta(days=4), **CASES[where][0])
    llm = FakeLlm(OFFER)
    run_tick(LOCAL, {"todoist": [TASK]}, llm)
    assert '<thread ref=\\"todoist:1\\"' in _sent(llm) and TOKEN in _sent(llm)
    assert not any(x.startswith("work_excluded") for x in _gate(data))


def test_refocus_rejudge_never_carries_the_thread_either(setup):
    """TASK was messaged about an hour ago (cooled down, NOT NOW, still rendered as context); the judge picks it anyway,
    so the tick re-judges once. Both requests are built by ``build_view``: neither holds the secret thread."""
    data = setup(CLOUD)
    _seed(data, at=T0 - timedelta(hours=1), cooled=True, **CASES["reply"][0])
    llm = FakeLlm(OFFER, OTHER_OFFER)
    rec, _ = run_tick(CLOUD, {"todoist": [TASK, OTHER]}, llm)
    assert len(llm.calls) == 2, rec
    assert "refocus" in (rec["gate_reason"] or "") and rec["item_ref"] == "todoist:9"
    for call in llm.calls:
        one = json.dumps(call["messages"], ensure_ascii=False)
        assert TOKEN not in one and '<thread ref=\\"todoist:1\\"' not in one
        assert "Renew library card" in one
    assert "work_excluded:1" in _gate(data)
    assert _stored_elsewhere(data) == []


def test_stale_rejudge_never_carries_the_thread_either(setup, monkeypatch):
    """A first answer judged on a stale snapshot is re-judged on a fresh collect: that request too leaves it out."""
    from ruby import judge
    data = setup(CLOUD)
    _seed(data, at=T0 - timedelta(days=4), **CASES["reply"][0])
    real, n = judge.judge, {"calls": 0}

    def stale(*a, **kw):
        j = real(*a, **kw)
        n["calls"] += 1
        if n["calls"] == 1:
            j.result.wait_ms = 400_000   # longer than rejudge_after_s: the answer was judged on a stale snapshot
        return j
    monkeypatch.setattr(judge, "judge", stale)
    llm = FakeLlm(OFFER)
    rec, _ = run_tick(CLOUD, {"todoist": [TASK]}, llm)
    assert len(llm.calls) == 2, (rec["decision"], rec["reason"])
    assert TOKEN not in _sent(llm) and '<thread ref=\\"todoist:1\\"' not in _sent(llm)
    assert _stored_elsewhere(data) == []


def test_daily_messages_carry_no_earlier_message_thread(data_dir):
    """The morning brief (and midday / wrap-up, same ``build_prompt``) never shows threads: nothing of one leaves."""
    rsetup(data_dir)
    (data_dir / "router.json").write_text(json.dumps(hcfg(CLOUD)))
    _seed(data_dir, at=et(2026, 11, 19, 9, 0), **CASES["reply"][0])
    llm, tg = Llm(_doc([("todoist:1", "The library card renewal is due today.")])), FakeTelegram()
    r, _, clock = make(CLOUD, llm=llm)
    tick.run(now=et(2026, 11, 23, 8, 0), collectors=collectors({"todoist": [TASK]}), judge_router=r,
             clock=clock.monotonic, transport=tg)
    assert llm.rhythm_calls, "the brief made no request"
    brief = json.dumps(llm.rhythm_calls, ensure_ascii=False)
    assert TOKEN not in brief and threads.SECTION not in brief    # the brief itself: no thread, before and after
    assert TOKEN not in _sent(llm)                                # nor the check-in the same tick ran
    assert TOKEN not in json.dumps(tg.texts())
