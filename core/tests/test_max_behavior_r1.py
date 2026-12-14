"""S18 Max behavior repair r1: regressions found in acceptance review.

1. Activation: the user-facing Ruby Controls PREVIEW + COMMIT of a temporary ``support_boost`` (real
   ``ruby_controls.py`` CLI) switches Max support on by itself: no config edit, no ``set_mode`` shortcut. Saved
   close / default users are unchanged; expiry, HOLD, STOP and the explicit legacy ``off`` switch restore safely.
2. One question per logical check: the reset's agreed check-back and the Day Driver's end-check of the same moved
   block are ONE text (restart- and ambiguous-send-safe), and the verified action outcome is still reported.
3. Reset actions take part in Ruby's own daily action budget (``proposals``) as well as the executor caps; admission
   is all-or-nothing before ANY grant or queue write (exhausted cap, mid-issue failure, replay, concurrency).
4. Collector fidelity: the world's Todoist records come from the real collector (``recurring``, ``deadline=None``,
   real ``fp``), so BOTH a calendar move and a Todoist date change run reset-reply -> grant -> queue -> executors
   (real hands executor) -> fresh read-back inside the acceptance scenario itself.
5. Confirmations and status stay protected: no task title in a reset confirmation, every confirmation passes the
   unchanged validator, and nothing is called done before the exact read-back.
"""
from __future__ import annotations

import importlib
import json
import re
import threading
from datetime import datetime, timedelta

import pytest

import max_world as mw
from max_world import CHAT, MAIN_REPLIES, T2, T4, TASKS, WORK_TITLES, USER, t
from ruby import acting, actions, controls, feedback, followups, paths, phone, store, validate
from test_max_scenario import PROMISE, at, promise_violations, reply_entry, the_reset

SUPPORT = ("reset", "checkin")


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = mw.make_env(tmp_path / "w")
    for k in e["unset"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in e["env"].items():
        monkeypatch.setenv(k, v)
    return e


def run(env, **kw) -> mw.Run:
    return mw.Run(env, **kw).run()


def kinds(r) -> set:
    return {x["kind"] for x in r.ledger()}


def q(r, sql, *a) -> list:
    return mw._q(r.data, sql, *a)


def reset_row(r) -> dict:
    rows = q(r, "SELECT * FROM support_resets")
    assert len(rows) == 1, rows
    return rows[0]


# ---- 1. activation through the real Controls preview + commit ---------------------------------------------------

def test_controls_cli_preview_commit_boost_alone_activates_max(env):
    r = run(env, status_at=(t(12, 10),))
    act = r.activation[0]
    assert act["preview"]["ok"] and act["preview"]["digest"] and act["commit"]["ok"], act
    raw = json.loads((r.data / "config.json").read_text())
    assert "max_support" not in raw, "no hidden config switch: the Controls commit is the only activation"
    reset = the_reset(r)
    assert at(reset) >= mw.BOOSTS[23][0]
    assert r.messages("checkin"), "agreed check-ins follow from the committed boost"
    cli = mw.controls_cli(r.data, "status", {}, t(12, 10))
    assert cli["ok"] and cli["support_budget"]["state"] == "active" and cli["support_budget"]["effective"]["active"]
    assert cli["next_checkin_state"] == "scheduled" and cli["next_checkin"]


@pytest.mark.parametrize("saved", [None, "close"])
def test_without_a_boost_default_and_saved_close_users_are_unchanged(env, saved):
    r = mw.Run(env, boosts=())
    if saved:
        mw.setup(r.data)
        s = {"schema": controls.SCHEMA, "profile": r.data.parent.name,
             "support": {"preset": saved, "checks": saved, "nudges": saved}}
        pv = mw.controls_cli(r.data, "preview", {"settings": s}, t(9, 0, day=20))
        sv = mw.controls_cli(r.data, "save", {"settings": s, "base_revision": 0, "digest": pv["digest"]},
                             t(9, 0, day=20))
        assert sv["ok"], sv
        r.run = _run_without_setup(r)
    r.run()
    assert not kinds(r) & set(SUPPORT), kinds(r)
    assert q(r, "SELECT count(*) n FROM followups")[0]["n"] == 0
    assert q(r, "SELECT count(*) n FROM support_resets")[0]["n"] == 0
    st = controls.status(r.data, t(17, 0))
    assert st["next_checkin"] is None and st["next_checkin_state"] == "unknown"
    assert st["support_budget"]["state"] == "none"


def _run_without_setup(r):
    real = mw.setup

    def go():
        mw.setup = lambda *a, **k: None
        try:
            return mw.Run.run(r)
        finally:
            mw.setup = real
    return go


def test_boost_expiry_restores_and_never_leaves_a_promise_it_cannot_keep(env):
    r = run(env, boosts=[(t(11, 30), t(13, 0))], status_at=(t(13, 10),))
    reset = the_reset(r)
    assert at(reset) == t(12, 0)
    after = [m for m in r.messages() if at(m) >= t(13, 0) and m["kind"] in SUPPORT]
    assert after == [], [m["text"][:60] for m in after]
    assert promise_violations(r) == []
    st = r.statuses[t(13, 10).isoformat()]
    assert st["support_budget"]["state"] == "expired" and st["support_budget"]["restored_at"]
    assert st["next_checkin_state"] == "unknown"
    assert st["counters"]["day_cap"] == controls.NUDGES["current"]["weekday"]


def test_ui_pause_holds_support_then_the_boost_resumes(env):
    r = mw.Run(env)
    orig = r._status

    def status_and_pause(now):
        if now == t(14, 50):
            assert mw.controls_cli(r.data, "control", {"action": "pause_1h"}, now)["ok"]
        return orig(now)
    r._status = status_and_pause
    r.status_at = [t(14, 50)]
    r.run()
    held = [m for m in r.messages() if t(14, 50) <= at(m) < t(15, 50)]
    assert held == []
    t4 = [m for m in r.messages("checkin") if TASKS[T4]["title"] in m["text"]]
    assert t4 and at(t4[0]) == t(16, 0), [m["at"] for m in t4]


def test_stop_voids_the_boost_for_good(env):
    r = mw.Run(env)
    orig = r._status

    def stop_then_resume(now):
        if now == t(12, 20):
            phone.write_stop(r.data, command="stop", now=now, source={"chat_id": CHAT, "message_id": "1",
                                                                      "user_id": USER})
        if now == t(12, 40):
            controls.lift_user_hold(r.data)
        return orig(now)
    r._status = stop_then_resume
    r.status_at = [t(12, 20), t(12, 40), t(17, 0)]
    r.run()
    the_reset(r)
    assert [m for m in r.messages() if at(m) > t(12, 20) and m["kind"] in SUPPORT] == []
    assert r.statuses[t(17, 0).isoformat()]["support_budget"]["state"] == "stopped"


def test_explicit_legacy_off_switch_still_wins_over_a_boost(env):
    r = mw.Run(env)
    real = mw.setup

    def setup_off(data, **kw):
        real(data, **kw)
        followups.set_mode(data, "off", by="operator", now=t(12, day=20))
    mw.setup = setup_off
    try:
        r.run()
    finally:
        mw.setup = real
    assert r.activation[0]["commit"]["ok"]
    assert not kinds(r) & set(SUPPORT)


def test_boost_never_changes_action_permissions(env):
    r = run(env, status_at=(t(11, 0), t(12, 10)))
    a, b = r.statuses[t(11, 0).isoformat()], r.statuses[t(12, 10).isoformat()]
    assert a["support_budget"]["state"] == "none" and b["support_budget"]["state"] == "active"
    assert a["permissions"] == b["permissions"]
    assert b["permissions"]["actions"]["levels"] == {"todoist.reschedule": "practice",
                                                     "todoist.set_priority": "practice"}


# ---- 2. one question per logical check ----------------------------------------------------------------------------

def _t2_texts(r, lo, hi):
    return [m for m in r.messages() if lo <= at(m) < hi and TASKS[T2]["title"] in m["text"]
            and m["kind"] != "reply_confirm"]


def _assert_one_question_for_the_moved_block(r):
    rep = reply_entry(r, "reset", "1")
    assert rep["result"] and rep["result"]["requested"] >= 1
    checkback = [m for m in r.messages("checkin") if "today's reset" in m["text"]]
    assert len(checkback) == 1, [m["text"][:70] for m in checkback]
    cb = checkback[0]
    same_tick = [m for m in r.messages() if at(m) == at(cb) and m["message_id"] != cb["message_id"]
                 and m["kind"] != "reply_confirm"]
    assert not [m for m in same_tick if TASKS[T2]["title"] in m["text"] or "?" in m["text"]], (
        "a second question in the check-back's tick", [(m["kind"], m["text"][:60]) for m in same_tick])
    asks = [e for e in r.day_events() if e["ref"] == T2 and e["ping_kind"] in ("end_check", "ask_shape")
            and e["outcome"] in ("sent", "unconfirmed", "send_claimed")
            and datetime.fromisoformat(e["at"]) > datetime.fromisoformat(rep["at"])]
    assert asks == [], asks
    merged = [e for e in r.day_events() if e["ref"] == T2 and e["ping_kind"] == "end_check"
              and e["reason"] == "followup"]
    assert len(merged) == 1, "the Day Driver records that the follow-up owns this check"
    return cb


def test_reset_checkback_and_day_driver_end_check_are_one_question_with_the_outcome(env):
    r = run(env)
    cb = _assert_one_question_for_the_moved_block(r)
    assert "went through (read back)" in cb["text"], cb["text"]
    assert len(_t2_texts(r, at(cb), t(22, 31))) == 1


def test_one_question_survives_a_restart_between_reply_and_check(env):
    r = mw.Run(env)
    orig = r._status

    def restart(now):
        from ruby import backlog
        from ruby.dayplan import driver
        for mod in (followups, backlog, driver):
            importlib.reload(mod)
        return orig(now)
    r._status = restart
    r.status_at = [t(12, 50), t(16, 50)]
    r.run()
    _assert_one_question_for_the_moved_block(r)


class FlakyTelegram(mw.RecordingTelegram):
    """The 17:00 reset check-back send times out (an ambiguous send: it may or may not have arrived)."""

    def __call__(self, url, payload, timeout):
        if self.now == t(17, 0) and "today's reset" in payload.get("text", ""):
            raise TimeoutError("synthetic")
        return super().__call__(url, payload, timeout)


def test_ambiguous_checkback_send_is_never_followed_by_a_second_question(env):
    r = mw.Run(env)
    r.tg = FlakyTelegram()
    r.run()
    fu = q(r, "SELECT state, last_reason FROM followups WHERE kind = 'reset'")
    assert fu and fu[0]["state"] == "unconfirmed", fu
    assert _t2_texts(r, t(16, 59), t(22, 31)) == [], [m["text"][:60] for m in _t2_texts(r, t(16, 59), t(22, 31))]
    assert not [e for e in r.day_events() if e["ref"] == T2 and e["ping_kind"] == "end_check"
                and e["outcome"] in ("sent", "unconfirmed", "send_claimed") and e["at"] >= store.iso(t(16, 59))]


def test_day_driver_never_reasks_a_task_the_follow_up_already_asked_today(env):
    r = run(env)
    t4 = [m for m in r.messages("checkin") if TASKS[T4]["title"] in m["text"]]
    assert t4, "positive control: T4's agreed check-in went out"
    later = [m for m in r.messages() if at(m) > at(t4[0]) and TASKS[T4]["title"] in m["text"] and "?" in m["text"]
             and m["kind"] == "ping"]
    assert later == [], [(m["at"], m["text"][:60]) for m in later]


def test_reset_never_offers_tomorrow_for_a_task_with_an_open_promise_today(env):
    r = run(env)
    opts = json.loads(reset_row(r)["options"])
    promised = set(mw.COMMITMENTS)
    assert not [o for o in opts if o["kind"] == "todoist_date" and o["ref"] in promised], opts


# ---- 3 + 4. shared action budget, all-or-nothing admission, both kinds end to end ---------------------------------

def _reset_world(env, until=t(12, 0)) -> mw.Run:
    r = mw.Run(env, replies=())
    mw.setup(r.data, commitments=r.commitments)
    ev = [(x, 1, "tick", None) for x in mw.tick_times(r.days) if x <= until]
    ev += [(x, 0, "drain", None) for x in mw.executor_times(r.days) if x <= until]
    ev += [(b[0], -2, "boost", b) for b in r.boosts if b[0] <= until]
    ev += [(t(8, 5), 2, "go", None)]
    for now, _p, kind, arg in sorted(ev, key=lambda e: (e[0], e[1])):
        r._drain(now)
        if kind == "tick":
            r._tick(now)
        elif kind == "boost":
            r.activation.append(mw.commit_boost(r.data, *arg))
        elif kind == "go":
            r._reply(now, "plan", "go", USER, CHAT)
    return r


def _reply1(r, when, mid=None):
    rs = reset_row(r)
    r._reply(when, "reset", "1", USER, CHAT, mid or rs["message_id"])
    return r.reply_log[-1]


def _grants(r, entry):
    return [g for g in r.grants() if g["message_id"] == entry["user_message_id"]]


def _queued(r) -> list:
    return sorted(p.name for root in (r.calq, r.handq) for p in (root / "incoming").glob("*.json"))


def _grant_files(r) -> list:
    return sorted(p.name for root in (r.calq, r.handq) for p in (root / "grants").glob("*.json"))


def test_both_option_kinds_run_end_to_end_in_the_acceptance_world(env):
    r = run(env)
    rs = reset_row(r)
    opts = json.loads(rs["options"])
    assert {o["kind"] for o in opts} == {"calendar_block", "todoist_date"}, [o["kind"] for o in opts]
    rep = reply_entry(r, "reset", "1")
    grants = _grants(r, rep)
    assert len(grants) == len(opts) == rep["result"]["requested"]
    rids = {g["request_id"] for g in grants}
    cal = [e for e in r.cal_exec.journal if e["request_id"] in rids]
    hands = [e for e in r.hands_exec.journal if e["request_id"] in rids]
    assert cal and hands and all(e["status"] == "executed" for e in cal + hands), cal + hands
    assert {e["params_sha256"] for e in cal + hands} == {o["params_sha256"] for o in opts}
    tomorrow = "2026-11-24"
    from ruby.hands import protocol
    fresh = r.world.tasks                       # a fresh collector read of the provider state
    for o in opts:
        if o["kind"] == "todoist_date":
            tid = o["ref"].partition(":")[2]
            assert fresh[o["ref"]]["due"] == tomorrow
            assert fresh[o["ref"]]["fp"] == protocol.fingerprint(r.world.api_view(r.world.api[tid]))
            assert fresh[o["ref"]]["fp"] != o["precondition"]["seen"]
    outs = json.loads(reset_row(r)["outcomes"])
    assert {v["status"] for v in outs.values()} == {"verified"} and set(outs) == {o["option_id"] for o in opts}
    cb = [m for m in r.messages("checkin") if "today's reset" in m["text"]]
    assert cb and f"the {len(opts)} changes you picked went through (read back)" in cb[0]["text"], cb


def test_collector_fidelity_of_the_world_records(env):
    from ruby.hands import protocol
    w = mw.World()
    res = w.collectors()["todoist"](mw.CCFG, t(9, 0))
    recs = {r["ref"]: r for r in res.records}
    assert set(recs) == set(TASKS)
    for ref, spec in TASKS.items():
        rec = recs[ref]
        if spec["lane"] == "work":
            assert "fp" not in rec and rec.get("project") == "WORK"
            continue
        assert rec["recurring"] is False and rec["fp"] == protocol.fingerprint(w.api[ref.partition(":")[2]])
        assert (rec["deadline_state"], rec["deadline"]) == (("date", spec["deadline"]) if spec.get("deadline")
                                                            else ("none", None))


def test_reset_actions_count_in_rubys_own_daily_action_budget(env):
    r = run(env)
    rs = reset_row(r)
    n_date = sum(1 for o in json.loads(rs["options"]) if o["kind"] == "todoist_date")
    assert n_date >= 1
    rows = q(r, "SELECT kind, action_type, level, status, task_count, request_id FROM proposals WHERE kind = 'reset'")
    assert len(rows) == n_date and all(x["action_type"] == "todoist.reschedule" and x["level"] == "ask"
                                       for x in rows), rows
    assert {x["status"] for x in rows} == {"executed"}, rows
    conn = store.open_store(r.data)
    try:
        used = acting.budget_used(conn, "todoist.reschedule", t(18, 0))
    finally:
        conn.close()
    assert used == {"requests": n_date, "tasks": n_date}


def _fill_budget(r, leave: int) -> None:
    cap = actions.BUDGETS["todoist.reschedule"]["requests_per_day"]
    conn = store.open_store(r.data)
    try:
        for n in range(cap - leave):
            acting.create_proposal(conn, kind="judge", action_type="todoist.reschedule", level="practice",
                                   plan=[{"id": "8000", "seen": "ab" * 8, "due_date": "2026-11-24"}],
                                   origin_lane="personal", offer_id=None, now=t(9, n))
    finally:
        conn.close()


def test_exhausted_action_budget_refuses_the_whole_choice_before_any_grant(env):
    r = _reset_world(env)
    opts = json.loads(reset_row(r)["options"])
    n_date = sum(1 for o in opts if o["kind"] == "todoist_date")
    assert n_date >= 2 and len(opts) > n_date
    _fill_budget(r, leave=n_date - 1)
    q0, g0 = _queued(r), _grant_files(r)
    rep = _reply1(r, t(12, 5))
    assert rep["result"]["requested"] == 0 and rep["result"]["reason"] == "budget", rep["result"]
    assert _grants(r, rep) == [] and _queued(r) == q0 and _grant_files(r) == g0
    assert not re.search(r"\b(moved|rescheduled|updated|requested:)", rep["result"]["confirm"])
    assert q(r, "SELECT count(*) n FROM proposals WHERE kind = 'reset'")[0]["n"] == 0


def test_a_failure_mid_issue_leaves_no_partial_grant_and_the_choice_can_be_retried(env, monkeypatch):
    # behavior-r2: no file is written inside the reply transaction any more (transactional outbox), so an in-process
    # failure BEFORE COMMIT (here: while agreeing the check-back, after every request was staged) rolls everything
    # back exactly as before; a failure AFTER COMMIT (publication) is covered just below.
    r = _reset_world(env)
    opts = json.loads(reset_row(r)["options"])
    from ruby import backlog
    real = backlog._agree_checkback

    def boom(*a, **k):
        raise OSError("synthetic disk failure")
    monkeypatch.setattr(backlog, "_agree_checkback", boom)
    q0, g0 = _queued(r), _grant_files(r)
    rep = _reply1(r, t(12, 5))
    assert rep["result"]["requested"] == 0, rep["result"]
    assert _grants(r, rep) == [] and _queued(r) == q0 and _grant_files(r) == g0
    assert q(r, "SELECT count(*) n FROM proposals WHERE kind = 'reset'")[0]["n"] == 0
    assert reset_row(r)["state"] == "sent", "rolled back: the user's choice can be sent again"
    monkeypatch.setattr(backlog, "_agree_checkback", real)
    again = _reply1(r, t(12, 7))
    assert again["result"]["requested"] == len(opts) == len(_grants(r, again))
    assert len(_queued(r)) == len(q0) + len(opts)
    replay = _reply1(r, t(12, 8))
    assert replay["result"]["reason"] == "already" and _grants(r, replay) == []


def test_a_failure_mid_publication_keeps_the_committed_choice_and_publishes_it_once(env, monkeypatch):
    from ruby.hands import queue as hqueue
    r = _reset_world(env)
    opts = json.loads(reset_row(r)["options"])
    real = hqueue.enqueue
    calls = []

    def flaky(root, doc):
        calls.append(doc["request_id"])
        if len(calls) == 2:
            raise OSError("synthetic disk failure")
        return real(root, doc)
    monkeypatch.setattr(hqueue, "enqueue", flaky)
    q0, g0 = _queued(r), _grant_files(r)
    rep = _reply1(r, t(12, 5))
    grants = _grants(r, rep)
    assert rep["result"]["requested"] == len(opts) == len(grants), rep["result"]
    assert reset_row(r)["state"] == "answered"
    assert q(r, "SELECT count(*) n FROM proposals WHERE kind = 'reset'")[0]["n"] == sum(
        1 for o in opts if o["kind"] == "todoist_date")
    visible = set(_queued(r)) - set(q0)
    assert len(visible) == len(opts) - 1 and visible <= {f"{g['request_id']}.json" for g in grants}
    monkeypatch.setattr(hqueue, "enqueue", real)
    replay = _reply1(r, t(12, 8))                  # the replay re-publishes the committed choice, never re-issues
    assert replay["result"]["reason"] == "already" and _grants(r, replay) == []
    assert set(_queued(r)) - set(q0) == {f"{g['request_id']}.json" for g in grants}
    assert len(_grant_files(r)) == len(g0) + len(opts)


def test_concurrent_replies_issue_one_set_and_count_the_budget_once(env):
    r = _reset_world(env)
    rs = reset_row(r)
    opts = json.loads(rs["options"])
    n_date = sum(1 for o in opts if o["kind"] == "todoist_date")
    outs, barrier = [], threading.Barrier(4)

    def answer(n):
        conn = store.open_store(r.data)
        try:
            barrier.wait()
            outs.append(feedback.record_text_feedback(
                conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private", from_bot=False,
                reply_to_message_id=rs["message_id"], text="1", now=t(12, 5), sender_id=USER, allowed_users={USER},
                message_id=str(970 + n)))
        finally:
            conn.close()
    threads = [threading.Thread(target=answer, args=(n,)) for n in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    winners = [o for o in outs if o and o.get("requested")]
    assert len(outs) == 4 and len(winners) == 1, outs
    assert len(r.grants()) - len([g for g in r.grants() if g["message_id"] == "951"]) == len(opts)
    assert q(r, "SELECT count(*) n FROM proposals WHERE kind = 'reset'")[0]["n"] == n_date


# ---- 5. protected confirmations / status, nothing done before the read-back ---------------------------------------

def test_reset_confirmations_carry_no_task_title_and_pass_the_validator(env):
    r = _reset_world(env)
    conn = store.open_store(r.data)
    try:     # a stored title must never reach the user unchecked (here: a protected WORK title planted in the row)
        conn.execute("UPDATE support_resets SET focus_title = ?", (WORK_TITLES[0],))
    finally:
        conn.close()
    rep = _reply1(r, t(12, 5))
    confirm = rep["result"]["confirm"]
    assert rep["result"]["requested"] >= 1
    for title in WORK_TITLES + tuple(s["title"] for s in TASKS.values()):
        assert title not in confirm, confirm
    assert validate.validate(confirm, kind="offer", item={"lane": "personal", "source": "support"},
                             records=r.world.todoist_records(t(12, 5)), lane_label="WORK").ok
    assert PROMISE.search(confirm) and "report what actually went through" in confirm
    blob = json.dumps(controls.status(r.data, t(12, 10)))
    for title in WORK_TITLES + tuple(s["title"] for s in TASKS.values()):
        assert title not in blob
    outs = json.loads(reset_row(r)["outcomes"] or "{}")
    assert not [v for v in outs.values() if v.get("status") == "verified"], "verified before any read-back"
