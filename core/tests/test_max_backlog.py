"""S18 Max FR03 / FR05 / FR06: backlog assessment, dedupe, unknown-is-not-unfinished, and the reset's exact choice
through the real reply path (``feedback.record_text_feedback``) -> exact grants -> the fake calendar / hands
executors -> read-back verification -> the agreed check-back. Synthetic data only (``max_world``)."""
from __future__ import annotations

import json
import re
from datetime import timedelta

import pytest

import max_world as mw
from judge_helpers import FETCHED, cal
from max_world import CHAT, STRANGER, T2, TASKS, WORK_TITLES, USER, t
from ruby import backlog, feedback, followups, paths, phone, store, validate
from ruby.collectors import base

OK = [{"source": "todoist", "ok": True}, {"source": "calendar", "ok": True}]
TODO_FAILED = [{"source": "todoist", "ok": False}, {"source": "calendar", "ok": True}]


def task(ref, due, *, lane="personal", title="Synthetic task", overdue=False, **extra):
    return base.record(lane, "todoist", ref, FETCHED, title=title, due=due, due_has_time=False, overdue=overdue,
                       recurring=False, fp="ab" * 8, evidence_sources=["todoist"], **extra)


def block(ref, start, end, state="planned"):
    return {"ref": ref, "start": start, "end": end, "state": state}


# ---------- assess (pure) ----------

def test_dedupes_ruby_calendar_block_vs_todoist_task_and_ruby_blocks_are_not_busy():
    recs = [task("todoist:1", "2026-11-23"),
            cal("ruby-b1", "2026-11-23T09:00:00-05:00", end="2026-11-23T10:00:00-05:00", title="Synthetic task",
                calendar="Ruby")]
    a = backlog.assess(recs, OK, now=t(8, 0), blocks=[block("todoist:1", "2026-11-23T09:00:00-05:00",
                                                            "2026-11-23T10:00:00-05:00")])
    assert [x["ref"] for x in a["tasks"]] == ["todoist:1"]
    assert a["demand_min"] == 60                        # the block is the estimate, not a second task
    assert a["free_min"] == 600                         # 08:00-18:00: Ruby's own block is not busy time


def test_failed_todoist_source_is_unknown_never_backlog():
    recs = [task("todoist:1", "2026-11-20", overdue=True), task("todoist:2", "2026-11-19", overdue=True)]
    a = backlog.assess(recs, TODO_FAILED, now=t(10, 40), deferrals={"todoist:1": 9},
                       blocks=[block("todoist:1", "2026-11-23T08:00:00-05:00", "2026-11-23T08:30:00-05:00")])
    assert a["state"] == "unknown" and a["trigger"] is False and a["tasks"] == []
    assert a["unknown_refs"] == ["todoist:1"] and a["reason"] == "todoist_unavailable"


def test_past_block_end_alone_is_not_backlog():
    # the block ended hours ago, but the task is due tomorrow (not backlog) / gone from an ok source (done)
    blocks = [block("todoist:1", "2026-11-23T08:00:00-05:00", "2026-11-23T08:30:00-05:00"),
              block("todoist:9", "2026-11-23T08:30:00-05:00", "2026-11-23T09:00:00-05:00")]
    a = backlog.assess([task("todoist:1", "2026-11-24")], OK, now=t(15, 0), blocks=blocks)
    assert a["state"] == "ok" and a["tasks"] == [] and a["trigger"] is False and a["overdue"] == 0


def test_trigger_thresholds_and_capacity_are_deterministic():
    one = backlog.assess([task("todoist:1", "2026-11-20", overdue=True)], OK, now=t(9, 0))
    assert one["trigger"] is False
    two = backlog.assess([task("todoist:1", "2026-11-20", overdue=True), task("todoist:2", "2026-11-21")], OK,
                         now=t(9, 0))
    assert two["trigger"] and two["reasons"] == ["overdue"]
    deferred = backlog.assess([task("todoist:1", "2026-11-23")], OK, now=t(9, 0), deferrals={"todoist:1": 3})
    assert deferred["reasons"] == ["deferred"]
    busy = [cal("m", "2026-11-23T09:00:00-05:00", end="2026-11-23T17:30:00-05:00", title="Synthetic offsite")]
    cap = backlog.assess([task(f"todoist:{i}", "2026-11-23") for i in range(5)] + busy, OK, now=t(9, 0))
    assert cap["free_min"] == 30 and cap["demand_min"] == 150 and cap["reasons"] == ["capacity"]
    again = backlog.assess([task(f"todoist:{i}", "2026-11-23") for i in range(5)] + busy, OK, now=t(9, 0))
    assert again == cap


def test_protected_tasks_are_counted_never_named():
    recs = [task("todoist:9001", "2026-11-22", lane="work", title=WORK_TITLES[0], overdue=True, project="WORK",
                 local_only=True),
            task("todoist:1", "2026-11-20", overdue=True, title="Renew synthetic permit")]
    a = backlog.assess(recs, OK, now=t(12, 0))
    assert a["protected_n"] == 1 and backlog.focus(a)["ref"] == "todoist:1"
    text = backlog.reset_text(a, [], {"todoist:1": "Renew synthetic permit"}, "todoist:1")
    assert WORK_TITLES[0] not in text and "protected work item" in text
    assert validate.validate(text, kind="offer", item=recs[1], records=recs).ok
    for n in (1, 2, 3):
        assert f"{n})" in text


def test_build_options_exact_deadline_safe_and_never_one_task_twice():
    from ruby import reschedule
    recs = [task("todoist:1", "2026-11-20", overdue=True, deadline="2026-11-23", title="Renew synthetic permit"),
            task("todoist:2", "2026-11-23", deadline=None, title="Book the boiler service"),
            task("todoist:3", "2026-11-23", title="Unknown deadline task"),               # no deadline key
            task("todoist:4", "2026-11-23", deadline="2026-11-23", title="Due-today deadline"),
            cal("m", "2026-11-23T13:00:00-05:00", end="2026-11-23T15:00:00-05:00", title="Synthetic call")]
    blocks = [{"block_id": "aaaaaaaaaaaa", "ref": "todoist:1", "start": "2026-11-23T21:05:00+00:00",
               "end": "2026-11-23T21:35:00+00:00", "lane": "personal", "state": "planned", "cal": "on"}]
    a = backlog.assess(recs, OK, now=t(12, 0), deferrals={"todoist:1": 4}, blocks=blocks)
    opts, refusals = backlog.build_options(a, recs, blocks, now=t(12, 0), calendar_id=mw.CAL_ID)
    kinds = {o.ref: o.kind for o in opts}
    assert kinds == {"todoist:1": "calendar_block", "todoist:2": "todoist_date"}
    assert {r["ref"]: r["code"] for r in refusals} == {"todoist:3": "deadline_unknown", "todoist:4": "past_deadline"}
    move = next(o for o in opts if o.kind == "calendar_block")
    assert move.params["blocks"][0]["start"] < "2026-11-23T16:05:00-05:00"     # earlier than the 16:05 block
    assert all(o.params_sha256 == reschedule.authority.params_sha256(o.params) for o in opts)
    assert isinstance(reschedule.bundle(opts), dict)


# ---------- the real reply path on the overloaded world ----------

# behavior-r1: the acceptance world itself now serves records from the REAL Todoist collector (``recurring``,
# ``deadline`` None for deadline-free tasks, real ``fp``), so the separate "realistic" world is just that world.
RealisticWorld = mw.World


def _run_until(r: mw.Run, end, replies=()) -> None:
    """Drive the world's real entry points in time order up to ``end`` (ticks, executor drains, replies)."""
    mw.setup(r.data, commitments=r.commitments)
    ev = [(x, 1, "tick", None) for x in mw.tick_times(r.days) if x <= end]
    ev += [(x, 0, "drain", None) for x in mw.executor_times(r.days) if x <= end]
    ev += [(rp[0], 2, "reply", rp) for rp in replies]
    ev += [(b[0], -2, "boost", b) for b in r.boosts if b[0] <= end]     # the user's Controls preview + commit
    for now, _p, kind, arg in sorted(ev, key=lambda e: (e[0], e[1])):
        r._drain(now)
        if kind == "tick":
            r._tick(now)
        elif kind == "reply":
            r._reply(*arg)
        elif kind == "boost":
            r.activation.append(mw.commit_boost(r.data, *arg))


@pytest.fixture
def world(tmp_path, monkeypatch):
    e = mw.make_env(tmp_path / "w")
    for k in e["unset"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in e["env"].items():
        monkeypatch.setenv(k, v)

    def make(realistic=False, boosts=None):
        r = mw.Run(e, replies=(), boosts=boosts)
        if realistic:
            r.world = RealisticWorld()
            r.cal_exec.world = r.hands_exec.world = r.world
        _run_until(r, t(12, 0), replies=[(t(8, 5), "plan", "go", USER, CHAT)])
        return r
    return make


def _reset(r):
    rows = mw._q(r.data, "SELECT * FROM support_resets")
    assert len(rows) == 1 and rows[0]["state"] == "sent", rows
    return rows[0]


def _reply(r, at, text, *, sender=USER, mid=None):
    rs = mw._q(r.data, "SELECT message_id FROM support_resets")[0]
    r._reply(at, "reset", text, sender, CHAT, mid if mid is not None else rs["message_id"])
    return r.reply_log[-1]


def _grants_for(r, entry):
    return [g for g in r.grants() if g["message_id"] == entry["user_message_id"]]


def test_choice_one_both_kinds_exact_grants_executors_readback_and_checkback(world):
    r = world(realistic=True)
    rs = _reset(r)
    opts = json.loads(rs["options"])
    assert {o["kind"] for o in opts} == {"calendar_block", "todoist_date"}
    assert len({o["ref"] for o in opts}) == len(opts)
    rep = _reply(r, t(12, 5), "1")
    assert rep["result"]["requested"] == len(opts)
    grants = _grants_for(r, rep)
    assert len(grants) == len(opts) and {(g["chat_id"], g["user_id"]) for g in grants} == {(CHAT, USER)}
    want = {json.dumps(o["params"], sort_keys=True) for o in opts}
    r._drain(t(12, 15))
    journal = [e for e in r.cal_exec.journal + r.hands_exec.journal if e["request_id"] in
               {g["request_id"] for g in grants}]
    assert len(journal) == len(opts) and all(e["granted"] and e["status"] == "executed" for e in journal)
    assert {e["params_sha256"] for e in journal} == {o["params_sha256"] for o in opts}
    assert want                                                        # frozen params were what was executed
    for o in opts:
        if o["kind"] == "todoist_date":
            assert r.world.tasks[o["ref"]]["due"] == "2026-11-24"
    # the next tick reads back what actually happened
    r._tick(t(12, 30))
    outs = json.loads(mw._q(r.data, "SELECT outcomes FROM support_resets")[0]["outcomes"])
    assert {v["status"] for v in outs.values()} == {"verified"}, outs
    fu = mw._q(r.data, "SELECT * FROM followups WHERE kind = 'reset'")
    assert len(fu) == 1 and fu[0]["state"] == "agreed"
    m = re.search(r"check back around (\d{1,2}:\d{2}[ap]m)", rep["result"]["confirm"])
    assert m and followups.fmt(followups._dt(fu[0]["due_at"])) == m.group(1)


def test_wrong_user_foreign_message_and_replay_issue_no_grant(world):
    r = world()
    stranger = _reply(r, t(12, 2), "1", sender=STRANGER)
    foreign = _reply(r, t(12, 3), "1", mid="88888")
    ok = _reply(r, t(12, 5), "1")
    replay = _reply(r, t(12, 6), "1")
    assert stranger["result"]["reason"] == "not_authorized" and foreign["result"] is None
    assert _grants_for(r, ok) and not _grants_for(r, stranger) and not _grants_for(r, foreign)
    assert replay["result"]["reason"] == "already" and not _grants_for(r, replay)


@pytest.mark.parametrize("case", ["block_moved", "tampered", "expired", "hold", "stop", "source_failed"])
def test_precondition_consent_and_gates_refuse_with_zero_grants(world, case):
    r = world()
    rs = _reset(r)
    at = t(12, 5)
    conn = store.open_store(r.data)
    try:
        if case == "block_moved":
            conn.execute("UPDATE day_blocks SET start = ? WHERE ref = ?", (store.iso(t(17, 10)), T2))
        elif case == "tampered":
            opts = json.loads(rs["options"])
            opts[0]["params"]["blocks"][0]["start"] = "2026-11-23T16:15:00-05:00"
            conn.execute("UPDATE support_resets SET options = ?", (json.dumps(opts),))
        elif case == "expired":
            at = followups._dt(rs["expires_at"]) + timedelta(minutes=1)
        elif case == "source_failed":
            obs = json.loads(rs["observed"])
            obs["ok"] = False
            conn.execute("UPDATE support_resets SET observed = ?", (json.dumps(obs),))
    finally:
        conn.close()
    if case == "hold":
        paths.hold_path(r.data).write_text("hold")
    if case == "stop":
        phone.write_stop(r.data, command="stop", now=t(12, 3), source={"chat_id": CHAT, "message_id": "1",
                                                                         "user_id": USER})
    rep = _reply(r, at, "1")
    assert rep["result"] is not None and rep["result"].get("requested", 0) == 0
    assert not _grants_for(r, rep), rep
    code = {"block_moved": "block_changed", "tampered": "tampered", "expired": "expired", "hold": "held",
            "stop": "stopped", "source_failed": "source_unavailable"}[case]
    assert rep["result"]["reason"] == code
    assert "confirm" in rep["result"] and not re.search(r"\b(moved|rescheduled|updated)\b", rep["result"]["confirm"])


def test_choice_two_is_supported_help_and_choice_three_leaves_it(world):
    r = world()
    two = _reply(r, t(12, 5), "2")
    assert two["result"]["requested"] == 0 and not _grants_for(r, two)
    assert "3-step start" in two["result"]["confirm"] and "check back around" in two["result"]["confirm"]
    assert mw._q(r.data, "SELECT kind, state FROM followups WHERE kind = 'reset'") == [{"kind": "reset",
                                                                                     "state": "agreed"}]


def test_reset_waits_for_a_successful_todoist_read(world):
    r = world(boosts=[(t(8, 0), t(16, 0))])        # Max on from the first tick: the morning deferrals are visible
    rs = _reset(r)
    assert rs["sent_at"] == store.iso(t(12, 0))           # not during the 10:25-11:55 outage, not in a busy event
    ev = mw._q(r.data, "SELECT at, reason FROM support_events WHERE kind = 'reset'")
    assert {"plan_first", "busy"} <= {e["reason"] for e in ev}
    assert TASKS[mw.T1]["title"] not in r.messages("reset")[0]["text"]


def test_controls_one_thing_defers_the_reset(tmp_path, monkeypatch):
    from ruby import controls
    e = mw.make_env(tmp_path / "w")
    for k in e["unset"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in e["env"].items():
        monkeypatch.setenv(k, v)
    r = mw.Run(e, replies=())
    mw.setup(r.data)
    s = {"schema": controls.SCHEMA, "profile": r.data.parent.name, "follow_through": {"one_thing": True}}
    controls.save(r.data, s, base_revision=controls.read_revision(r.data), now=t(9, 0, day=20))
    conn = store.open_store(r.data)
    try:
        conn.execute("INSERT INTO send_ledger(at, local_date, surface, kind, counted) VALUES (?,?,?,?,1)",
                     (store.iso(t(11, 30)), "2026-11-23", "judge", "offer"))
    finally:
        conn.close()
    assert mw.commit_boost(r.data, *mw.BOOSTS[23])["commit"]["ok"]     # Max on: the user's Controls boost
    r._tick(t(12, 0))
    assert not mw._q(r.data, "SELECT * FROM support_resets")
    assert mw._q(r.data, "SELECT reason FROM support_events WHERE kind = 'reset'")[-1]["reason"] == \
        "controls_one_thing"
