"""S18 Max behavior repair r2: the last open acceptance gaps.

1. Crash-safe reset publication. A REAL subprocess answers the reset and hard-exits (``os._exit``) at a chosen point:
   inside the reply transaction, after a grant / request file, between COMMIT and publication, and again during the
   recovery publication. Invariant after every crash: an executor can only ever see (and act on) a request whose
   grant AND full-choice budget admission are committed; recovery (a tick, or the user's replay) publishes each
   committed request exactly once under its deterministic id; a STOP or an expired grant voids an unpublished request
   visibly (never published, never claimed); partial external execution is reported as partial, never rolled back.
2. Two-way logical follow-up ownership (task, local day): the Day Driver's question and a follow-up's question are one
   question in BOTH orders (also after a restart and an ambiguous send); a follow-up agreed after the driver asked, or
   on another day, is still a separate legitimate event; dismissal / done / the reminder's "then I'll leave it"
   suppress later nudges of that task that day; an authenticated follow-up ``done`` marks only the corresponding local
   block done (no request, no provider write).
3. Boost expiry: waiting follow-ups are shown ``deferred`` (``max_off``), never a stale promised time.
4. The comparison manifest hashes the boost windows together with the unchanged ``input_digest``.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import subprocess
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path

import pytest

import max_world as mw
from max_world import CHAT, T2, T4, T6, TASKS, USER, t
from ruby import actions, backlog, controls, followups, phone, store
from test_max_behavior_r1 import FlakyTelegram, _reset_world, env, q, reset_row  # noqa: F401  (env = fixture)
from test_max_scenario import at

HERE = Path(__file__).resolve().parent
CRASH = 77


# ---- helpers -----------------------------------------------------------------------------------------------------

CHILD = r'''
import json, os, sys
from datetime import datetime
from pathlib import Path
from ruby import backlog, feedback, store
from ruby.hands import authority, queue as hqueue

point, n = os.environ["R2_POINT"].split(":")
n = int(n)
seen = {"c": 0}


def crash_after(mod, name):
    real = getattr(mod, name)

    def wrapped(*a, **k):
        out = real(*a, **k)
        seen["c"] += 1
        if seen["c"] == n:
            os._exit(77)               # hard exit: no finally, no rollback handler, no atexit
        return out
    setattr(mod, name, wrapped)


if point == "grant":
    crash_after(authority, "write_grant")
elif point == "enqueue":
    crash_after(hqueue, "enqueue")
elif point == "agree":                 # inside the reply transaction, after every request of the choice was staged
    crash_after(backlog, "_agree_checkback")
elif point == "publish":               # after COMMIT, before the first publication
    backlog.publish_pending = lambda *a, **k: os._exit(77)
job = json.loads(os.environ["R2_JOB"])
now = datetime.fromisoformat(job["now"])
conn = store.open_store(Path(os.environ["RUBY_DATA"]))
if job["op"] == "reply":
    out = feedback.record_text_feedback(conn, home_chat_id=job["chat"], chat_id=job["chat"], chat_type="private",
                                        from_bot=False, reply_to_message_id=job["mid"], text="1", now=now,
                                        sender_id=job["user"], allowed_users={job["user"]},
                                        message_id=job["user_mid"])
else:
    out = backlog.publish_pending(conn, data=Path(os.environ["RUBY_DATA"]), now=now)
conn.close()
if point in ("publish", "reply_end"):
    os._exit(77)                       # the process dies right after the reply returned
print(json.dumps(out, default=str))
'''


def _child(point: str, *, op: str, now, mid=None, user_mid="990") -> subprocess.CompletedProcess:
    job = {"op": op, "now": now.isoformat(), "mid": mid, "user_mid": user_mid, "chat": CHAT, "user": USER}
    env_ = dict(os.environ, R2_POINT=point, R2_JOB=json.dumps(job),
                PYTHONPATH=os.pathsep.join([str(HERE.parent), str(HERE)]), PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-B", "-c", CHILD], env=env_, cwd=str(HERE.parent), capture_output=True,
                          text=True, timeout=240)


def _files(r) -> tuple[set, set]:
    """(request ids, grant ids) visible in either executor queue, in any area."""
    reqs, grants = set(), set()
    for root in (r.calq, r.handq):
        for area in ("incoming", "processing", "done", "held", "voided"):
            reqs |= {p.stem for p in (root / area).glob("*.json")}
        for area in ("grants", "grants/used", "grants/voided"):
            grants |= {p.stem for p in (root / area).glob("*.json")}
    return reqs, grants


def _journal(r) -> list:
    return r.cal_exec.journal + r.hands_exec.journal


def _n_date(opts) -> int:
    return sum(1 for o in opts if o["kind"] == "todoist_date")


def _proposals(r) -> int:
    return q(r, "SELECT count(*) n FROM proposals WHERE kind = 'reset'")[0]["n"]


def _new_grants(r, before: set) -> list:
    return [g for g in r.grants() if g["grant_id"] not in before]


def _crash_reply(r, point: str, now=None):
    rs = reset_row(r)
    res = _child(point, op="reply", now=now or t(12, 5), mid=rs["message_id"])
    assert res.returncode == CRASH, (res.returncode, res.stdout[-800:], res.stderr[-3000:])
    return rs


def _db_requests(r) -> set:
    """Every request id Ruby's store has COMMITTED (reset grants, Day Driver request rows, action proposals)."""
    rows = q(r, "SELECT request_id FROM grants_issued UNION SELECT request_id FROM day_events "
                "UNION SELECT request_id FROM proposals")
    return {x["request_id"] for x in rows if x["request_id"]}


def _assert_only_committed_is_visible(r, req0, gr0, g0, opts) -> set:
    req1, gr1 = _files(r)
    committed = _new_grants(r, g0)
    c_req = {g["request_id"] for g in committed}
    orphans = (req1 - req0) - _db_requests(r)
    assert not orphans, ("an uncommitted request is visible to an executor", sorted(orphans))
    stray = (gr1 - gr0) - {g["grant_id"] for g in r.grants()}
    assert not stray, ("an uncommitted grant file exists", sorted(stray))
    row = reset_row(r)
    if committed:     # the whole choice and its budget admission were committed together, before any file
        assert row["state"] == "answered" and len(committed) == len(opts), (row["state"], len(committed))
        assert _proposals(r) == _n_date(opts)
        assert set(json.loads(row["requests"])) == {o["option_id"] for o in opts}
    else:
        assert row["state"] == "sent" and _proposals(r) == 0 and not row["requests"]
    return c_req


def _reset_rids(r) -> set:
    return {v["request_id"] for v in json.loads(reset_row(r)["requests"] or "{}").values()}


def _assert_exactly_once_and_verified(r, g0, opts, j0: int) -> None:
    final = _new_grants(r, g0)
    assert len(final) == len(opts), ("each request is granted exactly once", len(final))
    rids = {g["request_id"] for g in final}
    assert rids == _reset_rids(r)
    new = _journal(r)[j0:]
    unknown = {e["request_id"] for e in new} - _db_requests(r)
    assert not unknown, ("an executor saw a request Ruby never committed", sorted(unknown))
    done = Counter(e["request_id"] for e in new if e["status"] == "executed")
    assert rids <= set(done) and set(done.values()) == {1}, done
    cal = [e for e in new if e["request_id"] in rids and e["action"] == "calendar.block.move"]
    assert cal and all(e["granted"] and e["code"] == "ok" for e in cal), ("calendar move ran on its grant", cal)
    outs = json.loads(reset_row(r)["outcomes"] or "{}")
    assert set(outs) == {o["option_id"] for o in opts} and {v["status"] for v in outs.values()} == {"verified"}, outs


def _recover(r, *, reanswer: bool, start=t(12, 30)) -> None:
    r._tick(start)                                 # recovery: an ordinary, non-held tick
    if reanswer:                                   # nothing committed: the user's choice is still answerable
        r._reply(start + timedelta(minutes=1), "reset", "1", USER, CHAT, reset_row(r)["message_id"])
    for k in range(4):
        r._drain(start + timedelta(minutes=15 + 30 * k))
        r._tick(start + timedelta(minutes=30 * (k + 1)))


# ---- 1. crash-safe publication -------------------------------------------------------------------------------------

POINTS = ("agree:1", "grant:1", "grant:2", "enqueue:1", "enqueue:2", "publish:1", "reply_end:1")


@pytest.mark.parametrize("point", POINTS)
def test_hard_exit_in_the_reset_reply_never_exposes_an_uncommitted_action(env, point):
    r = _reset_world(env)
    opts = json.loads(reset_row(r)["options"])
    req0, gr0 = _files(r)
    g0, j0 = {g["grant_id"] for g in r.grants()}, len(_journal(r))
    _crash_reply(r, point)
    c_req = _assert_only_committed_is_visible(r, req0, gr0, g0, opts)
    r._drain(t(12, 15))                            # executors run before Ruby recovers
    acted = {e["request_id"] for e in _journal(r)[j0:]}
    assert acted <= _db_requests(r), ("an executor acted on an uncommitted request", sorted(acted - _db_requests(r)))
    _recover(r, reanswer=not c_req)
    _assert_exactly_once_and_verified(r, g0, opts, j0)


@pytest.mark.parametrize("second", ("grant:1", "grant:2", "enqueue:1", "enqueue:3"))
def test_hard_exit_during_recovery_publication_still_publishes_each_request_once(env, second):
    r = _reset_world(env)
    opts = json.loads(reset_row(r)["options"])
    req0, gr0 = _files(r)
    g0, j0 = {g["grant_id"] for g in r.grants()}, len(_journal(r))
    _crash_reply(r, "publish:1")
    assert _files(r) == (req0, gr0), "nothing is published before the recovery runs"
    _assert_only_committed_is_visible(r, req0, gr0, g0, opts)
    res = _child(second, op="recover", now=t(12, 10))
    assert res.returncode == CRASH, (res.returncode, res.stderr[-3000:])
    c_req = _assert_only_committed_is_visible(r, req0, gr0, g0, opts)
    r._drain(t(12, 15))
    assert {e["request_id"] for e in _journal(r)[j0:]} <= _db_requests(r)
    assert c_req == _reset_rids(r)
    _recover(r, reanswer=False)
    _assert_exactly_once_and_verified(r, g0, opts, j0)


def test_replayed_reply_after_a_crash_publishes_the_committed_choice_without_new_grants(env):
    r = _reset_world(env)
    opts = json.loads(reset_row(r)["options"])
    req0, gr0 = _files(r)
    g0, j0 = {g["grant_id"] for g in r.grants()}, len(_journal(r))
    rs = _crash_reply(r, "publish:1")
    committed = _new_grants(r, g0)
    r._reply(t(12, 7), "reset", "1", USER, CHAT, rs["message_id"])        # the user sends "1" again
    rep = r.reply_log[-1]["result"]
    assert rep["requested"] == 0 and rep["reason"] == "already", rep
    assert _new_grants(r, g0) == committed, "a replay never issues new grants"
    req1, _gr1 = _files(r)
    assert req1 - req0 == {g["request_id"] for g in committed}, "the replay published the committed requests"
    _recover(r, reanswer=False)
    _assert_exactly_once_and_verified(r, g0, opts, j0)


def test_stop_after_commit_voids_unpublished_requests_visibly(env):
    r = _reset_world(env)
    opts = json.loads(reset_row(r)["options"])
    req0, gr0 = _files(r)
    j0 = len(_journal(r))
    _crash_reply(r, "publish:1")
    phone.write_stop(r.data, command="stop", now=t(12, 6), source={"chat_id": CHAT, "message_id": "2",
                                                                  "user_id": USER})
    _recover(r, reanswer=False)
    rids = _reset_rids(r)
    assert len(rids) == len(opts) and not rids & _files(r)[0], "nothing is published after the user's STOP"
    assert not [e for e in _journal(r)[j0:] if e["request_id"] in rids]
    outs = json.loads(reset_row(r)["outcomes"] or "{}")
    assert set(outs) == {o["option_id"] for o in opts} and all(v == {"status": "failed", "code": "stopped"}
                                                                for v in outs.values()), outs
    conn = store.open_store(r.data)
    try:
        line = backlog.outcome_line(conn, reset_row(r)["id"])
    finally:
        conn.close()
    assert "did not go through" in line and "went through (read back)" not in line, line


def test_an_expired_grant_is_never_published_by_a_late_recovery(env):
    r = _reset_world(env)
    opts = json.loads(reset_row(r)["options"])
    req0, gr0 = _files(r)
    j0 = len(_journal(r))
    _crash_reply(r, "publish:1")
    r._tick(t(14, 30))                              # Ruby was down past the 2 h grant lifetime
    r._drain(t(14, 45))
    rids = _reset_rids(r)
    assert len(rids) == len(opts) and not rids & _files(r)[0]
    assert not [e for e in _journal(r)[j0:] if e["request_id"] in rids]
    outs = json.loads(reset_row(r)["outcomes"] or "{}")
    assert set(outs) == {o["option_id"] for o in opts} and all(v == {"status": "failed", "code": "grant_expired"}
                                                                for v in outs.values()), outs


def test_partial_external_execution_is_reported_as_partial_never_as_rolled_back(env):
    r = mw.Run(env)
    drifted = {}
    drain = r.hands_exec.drain

    def drift_one_date_task_then_drain(now):   # someone edits one task in Todoist after consent: its re-date refuses
        rows = q(r, "SELECT options, requests FROM support_resets WHERE requests IS NOT NULL")
        if rows and not drifted:
            o = next(x for x in json.loads(rows[0]["options"]) if x["kind"] == "todoist_date")
            tid = o["ref"].partition(":")[2]
            r.world.api[tid]["priority"] = 4
            drifted.update(ref=o["ref"], due=r.world.api[tid]["due"]["date"], oid=o["option_id"])
        return drain(now)
    r.hands_exec.drain = drift_one_date_task_then_drain
    r.run()
    assert drifted, "positive control: the reset choice was requested"
    rs = reset_row(r)
    opts = json.loads(rs["options"])
    outs = json.loads(rs["outcomes"])
    assert outs[drifted["oid"]]["status"] == "failed"
    assert sorted(v["status"] for v in outs.values()) == ["failed"] + ["verified"] * (len(opts) - 1), outs
    assert r.world.tasks[drifted["ref"]]["due"] == drifted["due"], "the refused task is unchanged"
    moved = [o for o in opts if o["option_id"] != drifted["oid"] and o["kind"] == "todoist_date"]
    for o in moved:                    # what really executed stays executed: nothing pretends it was undone
        assert r.world.tasks[o["ref"]]["due"] == "2026-11-24"
    cb = [m for m in r.messages("checkin") if "today's reset" in m["text"]]
    assert cb, "the check-back still happens"
    text = cb[0]["text"]
    good = len(opts) - 1
    assert f"{good} of the {len(opts)} changes you picked went through (read back)" in text, text
    assert "1 did not go through" in text and f": the {len(opts)} changes you picked went through" not in text, text
    assert "undone" not in text and "rolled back" not in text


def test_outbox_records_grant_before_request_and_the_explicit_admission_of_each_kind(env, monkeypatch):
    from ruby.hands import queue as hqueue
    r = _reset_world(env)
    opts = json.loads(reset_row(r)["options"])
    real = hqueue.enqueue
    order = []

    def checked(root, doc):
        granted = [g for g in r.grants() if g["request_id"] == doc["request_id"]]
        assert granted, "the grant row is committed before the request is published"
        on_disk = [json.loads(p.read_text()) for p in (Path(root) / "grants").glob("*.json")]
        assert any(g["request_id"] == doc["request_id"] for g in on_disk), "grant file before request file"
        order.append(doc["request_id"])
        return real(root, doc)
    monkeypatch.setattr(hqueue, "enqueue", checked)
    r._reply(t(12, 5), "reset", "1", USER, CHAT, reset_row(r)["message_id"])
    assert len(order) == len(opts)
    reqs = json.loads(reset_row(r)["requests"])
    for o in opts:
        want = "ruby_action_budget" if o["kind"] == "todoist_date" else "calendar_executor_policy"
        assert reqs[o["option_id"]]["admission"] == want, reqs[o["option_id"]]
        assert reqs[o["option_id"]]["published"] is True
    assert not [k for k in actions.BUDGETS if k.startswith("calendar")], "no invented calendar budget type"


# ---- 2. two-way logical follow-up ownership ------------------------------------------------------------------------

def _first_asks(r, ref, day=23) -> list:
    """Every first question about ``ref`` on ``day``: a Day Driver end check / shape ask, or a follow-up's first
    send (its single reminder is part of the same question)."""
    title = TASKS[ref]["title"]
    out = []
    for m in r.messages():
        if at(m).day != day or title not in m["text"]:
            continue
        if m["kind"] == "ping" and "done?" in m["text"]:
            out.append(m)
        elif m["kind"] == "checkin" and not m["text"].startswith("One more follow-up"):
            out.append(m)
    return out


class FlakyEndCheck(mw.RecordingTelegram):
    """The Day Driver's 17:30 end check about T4 times out (it may or may not have arrived)."""

    def __call__(self, url, payload, timeout):
        if self.now == t(17, 30) and "done?" in payload.get("text", "") and TASKS[T4]["title"] in payload["text"]:
            raise TimeoutError("synthetic")
        return super().__call__(url, payload, timeout)


@pytest.mark.parametrize("variant", ("plain", "restart", "unconfirmed"))
def test_day_driver_question_first_then_the_follow_up_never_asks_again(env, variant):
    r = mw.Run(env, commitments={T4: "by 6pm"})
    if variant == "restart":
        orig = r._status

        def restart(now):
            from ruby.dayplan import driver
            for mod in (followups, backlog, driver):
                importlib.reload(mod)
            return orig(now)
        r._status = restart
        r.status_at = [t(17, 40)]
    if variant == "unconfirmed":
        r.tg = FlakyEndCheck()
    r.run()
    asked = [e for e in r.day_events() if e["ref"] == T4 and e["ping_kind"] == "end_check"
             and e["outcome"] in ("sent", "unconfirmed")]
    # the 13:00 check is cadence-suppressed (busy) and retried until it goes out at 15:00; unanswered, it slips and
    # the block is re-planned to 17:00-17:30 and asked again — the driver asked first before the 6pm follow-up either way
    assert asked and mw.hm(asked[0]["at"]) == "15:00", ("positive control: the Day Driver asked first", asked)
    later = [m for m in r.messages() if at(m) > t(17, 30) and TASKS[T4]["title"] in m["text"]
             and m["kind"] != "reply_confirm"]
    assert later == [], [(m["at"][11:16], m["kind"], m["text"][:60]) for m in later]
    fu = q(r, "SELECT state, last_reason FROM followups WHERE ref = ? AND kind = 'commitment'", T4)
    assert fu == [{"state": "closed", "last_reason": "dayplan_asked"}], fu


def test_a_follow_up_agreed_after_the_driver_asked_is_a_separate_legitimate_check(env):
    r = mw.Run(env, commitments={T4: "by 6pm"})
    orig = r._status

    def new_time(now):               # after the driver's 17:30 question the user set a fresh 7pm check
        conn = store.open_store(r.data)
        try:
            followups.agree(conn, kind="commitment", ref=T4, lane=TASKS[T4]["lane"], due_at=t(19, 0), now=now)
        finally:
            conn.close()
        return orig(now)
    r._status = new_time
    r.status_at = [t(17, 40)]
    r.run()
    fresh = [m for m in r.messages("checkin") if TASKS[T4]["title"] in m["text"] and at(m) >= t(19, 0)
             and not m["text"].startswith("One more")]
    assert len(fresh) == 1 and at(fresh[0]) == t(19, 0), [(m["at"], m["text"][:50]) for m in fresh]


def test_same_task_on_another_day_is_still_asked(env):
    r = mw.Run(env, days=(23, 24))
    orig = r._status

    def promise_tomorrow(now):
        conn = store.open_store(r.data)
        try:
            followups.agree(conn, kind="commitment", ref=T4, lane=TASKS[T4]["lane"], due_at=t(9, 0, day=24), now=now)
        finally:
            conn.close()
        return orig(now)
    r._status = promise_tomorrow
    r.status_at = [t(8, 0, day=24)]
    r.run()
    assert _first_asks(r, T4, day=23), "positive control: T4 was asked on Monday"
    tue = _first_asks(r, T4, day=24)
    assert tue and tue[0]["kind"] == "checkin", [(m["at"], m["kind"]) for m in tue]


def test_no_task_nudge_after_the_follow_up_promised_to_leave_it(env):
    r = mw.Run(env).run()
    rem = [m for m in r.messages("checkin") if m["text"].startswith("One more follow-up on " + TASKS[T4]["title"])]
    assert rem, "positive control: the reminder promised 'then I'll leave it'"
    after = [m for m in r.messages() if at(m) > at(rem[0]) and TASKS[T4]["title"] in m["text"]
             and m["kind"] != "reply_confirm"]
    assert after == [], [(m["at"][11:16], m["kind"], m["text"][:60]) for m in after]
    handed = [e for e in r.day_events() if e["ref"] == T4 and e["ping_kind"] == "end_check"
              and e["outcome"] == "suppressed" and e["reason"] == "followup"]
    assert handed, "positive control: the driver handed this day's question to the follow-up, visibly"
    late = [e for e in r.day_events() if e["ref"] == T4 and e["kind"] == "ping" and at(e) > at(rem[0])]
    assert late == [], "after the 'then I'll leave it' promise nothing about the task is asked or attempted"


@pytest.mark.parametrize("word", ("dismiss", "done"))
def test_dismissal_or_done_ends_every_question_and_nudge_about_that_task_today(env, word):
    r = mw.Run(env, replies=mw.MAIN_REPLIES + ((t(15, 5), "checkin@" + T4, word, USER, CHAT),))
    r.run()
    ack = [x for x in r.reply_log if x["text"] == word]
    assert ack and ack[0]["result"]["target"] == "followup", ack
    after = [m for m in r.messages() if at(m) > t(15, 5) and TASKS[T4]["title"] in m["text"]
             and m["kind"] != "reply_confirm"]
    assert after == [], [(m["at"][11:16], m["kind"], m["text"][:60]) for m in after]
    t6 = [m for m in r.messages("checkin") if TASKS[T6]["title"] in m["text"]]
    assert t6 and at(t6[0]) == t(18, 0), "a different task's scheduled check-in is preserved"
    blocks = [b for b in r.blocks() if b["ref"] == T4]
    reqs = [e for e in r.day_events() if e["kind"] == "request" and e["ref"] == T4 and at(e) > t(15, 5)]
    if word == "done":     # the authenticated done reaches the corresponding LOCAL block only
        assert [b["state"] for b in blocks] == ["done"], blocks
        assert reqs == [], ("no unsolicited provider write (no calendar.block.complete)", reqs)
        tid = T4.partition(":")[2]
        assert r.world.api[tid]["due"]["date"] == TASKS[T4]["due"], "Todoist untouched"
        assert not [e for e in _journal(r) if at(e) > t(15, 5) and T4 in json.dumps(e)]
        assert "done" not in [b["state"] for b in r.blocks() if b["ref"] not in (T4, mw.T1)], "only that block"
    else:
        assert "done" not in [b["state"] for b in blocks]


def test_boost_expiry_shows_waiting_follow_ups_deferred_not_a_stale_time(env):
    r = mw.Run(env, boosts=[(t(11, 30), t(13, 0))], status_at=(t(13, 10), t(14, 10)))
    r.run()
    fu = q(r, "SELECT state, last_reason, due_at FROM followups WHERE ref = ? AND kind = 'commitment'", T4)
    assert fu and fu[0]["state"] == "deferred" and fu[0]["last_reason"] == "max_off", fu
    for when in (t(13, 10), t(14, 10)):
        st = r.statuses[when.isoformat()]
        b = st["behavior"]
        assert st["next_checkin_state"] == "unknown" and st["next_checkin"] is None
        items = b["promises"]["items"]
        assert b["promises"]["state"] == "ok" and items, b
        assert all(i["state"] == "deferred" and i["will_send_at"] is None for i in items), items
        assert any(x["reason"] == "max_off" for x in b["suppression"]["last"]), b["suppression"]
    after = [m for m in r.messages() if at(m) >= t(13, 0) and m["kind"] in ("reset", "checkin")]
    assert after == []


def test_hold_during_a_waiting_follow_up_is_shown_deferred(env):
    r = mw.Run(env, hold_at=t(13, 50), status_at=(t(14, 10),))
    r.run()
    st = r.statuses[t(14, 10).isoformat()]
    assert st["support_budget"]["state"] == "held"
    items = st["behavior"]["promises"]["items"]
    assert items and all(i["state"] == "deferred" and i["will_send_at"] is None for i in items), st["behavior"]
    assert [m for m in r.messages() if at(m) >= t(13, 50) and m["kind"] in ("reset", "checkin")] == []


# ---- 4. comparison manifest ----------------------------------------------------------------------------------------

def test_comparison_manifest_hashes_the_boost_windows_with_the_unchanged_inputs(env):
    tr = mw.Run(env, replies=()).trace()
    man = tr["manifest"]
    assert tr["input_digest"] == mw.input_digest() == man["input_digest"]
    # Open-source rename pin edit (was 50b8ab80…9edd): the spec equals the previous one after the lane-name
    # substitution only (checked by rendering the previous tree and applying the rename).
    assert man["input_digest"].startswith("2a1412a4") and man["input_digest"].endswith("8d2d")
    assert man["boosts"] == [[s.isoformat(), e.isoformat()] for s, e in (mw.BOOSTS[23],)]
    want = hashlib.sha256(json.dumps(man, sort_keys=True).encode()).hexdigest()
    assert tr["manifest_digest"] == want
    other = mw.Run(env, replies=(), boosts=[(t(11, 30), t(13, 0))]).trace()
    assert other["manifest_digest"] != tr["manifest_digest"]
