"""Dates logic (ruby.planning_dates): persistent unified commitments + progressive deadline protection.

Every task, event, goal and title here is invented; no real person, employer, place or schedule appears.
Real pathways: the unchanged Todoist / calendar collectors (fake HTTP / Almanac), the migrated store, the goals API,
the follow-ups table and the outbound validator.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from conftest import et
from ruby import goals, planning_dates as md, store, validate
from ruby.collectors import calendar as cal_collector
from ruby.collectors import todoist as td_collector

NOW = et(2026, 12, 14, 9, 0)        # Monday 09:00 local


@pytest.fixture
def conn(data_dir):
    c = store.open_store(data_dir)
    yield c
    c.close()


def _run_days(conn, start, days, hour=9):
    """Call the reminder pathway once (twice, to prove idempotence) per local day -> {date: [stage, ...]}."""
    out = {}
    for i in range(days):
        now = et(start.year, start.month, start.day, hour) + timedelta(days=i)
        got = []
        for _ in range(2):
            for r in md.due_reminders(conn, now):
                assert md.mark_reminded(conn, r, now, "sent") is True
                assert md.mark_reminded(conn, r, now, "sent") is False      # never recorded twice
                got.append(r["stage"])
        if got:
            out[now.date().isoformat()] = got
    return out


def _task(tid, title, due, **kw):
    return {"id": tid, "content": title, "description": "", "project_id": "p1", "due": {"date": due}, "priority": 1,
            "deadline": None, **kw}


def _todoist(tasks, *, status=200):
    def http(url, headers, timeout):
        if status != 200:
            return status, None
        if "/projects" in url:
            return 200, {"results": [{"id": "p1", "name": "Home"}]}
        return 200, {"results": tasks}
    return http


def _collect_todoist(tasks, now, *, status=200):
    return td_collector.collect({"projects": {"Home": "personal"}, "env_var": "T"}, now, http=_todoist(tasks, status=status),
                                env={"T": "x"})


def _event(eid, title, start, *, location=None, recurring=False, all_day=False):
    end = (datetime.fromisoformat(start) + timedelta(hours=1)).isoformat()
    return {"id": eid, "occurrence": start, "title": title, "start": start, "end": end, "allDay": all_day,
            "calendar": "Home", "recurring": recurring, "location": location}


def _collect_cal(events, now):
    return cal_collector.collect({"lanes": {"Home": "personal"}, "horizon_h": 24}, now,
                                 almanac=lambda req, timeout: {"events": events})


def _all_text(conn) -> str:
    out = []
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'planning_dates_%'"):
        for row in conn.execute(f"SELECT * FROM {name}"):
            out.append(" ".join(str(v) for v in tuple(row)))
    return "\n".join(out)


# ---------------------------------------------------------------- storage contract

def test_lazy_prefixed_tables_keep_schema_version_and_caller_transaction(conn):
    v = store.schema_version(conn)
    conn.execute("BEGIN")
    md.record(conn, ref="chat:1", owner="owner", kind="deadline", title="Send the club form", due="2026-12-20", now=NOW)
    conn.execute("ROLLBACK")                       # the caller's transaction was never committed by the helper
    md.ensure(conn)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    mine = {n for n in names if n.startswith("planning_dates_")}
    assert mine == set(md.TABLES)
    assert conn.execute("SELECT count(*) FROM planning_dates_items").fetchone()[0] == 0
    md.ensure(conn)                                # idempotent
    assert store.schema_version(conn) == v


def test_naive_now_and_bad_input_refused(conn):
    with pytest.raises(ValueError):
        md.due_reminders(conn, datetime(2026, 12, 14, 9, 0))
    with pytest.raises(md.DatesError):
        md.record(conn, ref="chat:1", owner="someone", kind="task", title="x", due="2026-12-20", now=NOW)
    with pytest.raises(md.DatesError):
        md.record(conn, ref="chat:1", owner="owner", kind="task", title="x", due="20/12/2026", now=NOW)
    with pytest.raises(md.DatesError):
        md.record(conn, ref="chat:1", owner="owner", kind="task", title="x", due=datetime(2026, 12, 20, 9), now=NOW)


# ---------------------------------------------------------------- progressive protection

def test_progressive_7_3_1_today_then_overdue_once_each(conn):
    md.record(conn, ref="chat:a", owner="owner", kind="deadline", title="Send the club form", due="2026-12-28",
              now=et(2026, 12, 1, 10))                                     # an old mention, weeks ahead
    got = _run_days(conn, et(2026, 12, 1), 40)
    assert got == {"2026-12-21": ["d7"], "2026-12-25": ["d3"], "2026-12-27": ["d1"], "2026-12-28": ["today"],
                   "2026-12-29": ["overdue"]}


def test_stage_texts_are_deterministic_and_validator_clean(conn):
    md.record(conn, ref="chat:a", owner="owner", kind="deadline", title="Send the club form", due="2026-12-21", now=NOW)
    md.record(conn, ref="chat:b", owner="other", kind="deadline", title="Quote for the fence", due="2026-12-15",
              now=NOW)
    md.record(conn, ref="chat:c", owner="owner", kind="event", title="Piano recital",
              due=et(2026, 12, 14, 18, 30), now=NOW)
    texts = {r["key"]: r["text"] for r in md.due_reminders(conn, NOW)}
    by_ref = {k: md.get(conn, k)["refs"][0] for k in texts}
    t = {by_ref[k]: v for k, v in texts.items()}
    assert t["chat:a"] == "Send the club form — due Mon Dec 21 (in 7 days)."
    assert t["chat:b"] == "Waiting on: Quote for the fence — due tomorrow (Tue Dec 15)."
    assert t["chat:c"] == "Piano recital — today at 6:30 PM."
    for text in t.values():
        assert validate.validate(text, kind="offer", item={"lane": "personal"}, records=[]).ok


def test_late_discovery_never_replays_skipped_stages(conn):
    md.record(conn, ref="chat:a", owner="owner", kind="task", title="Return the library books", due="2026-12-16",
              now=NOW)
    got = _run_days(conn, NOW, 4)
    assert got == {"2026-12-14": ["d3"], "2026-12-15": ["d1"], "2026-12-16": ["today"], "2026-12-17": ["overdue"]}


def test_old_unchanged_mentions_do_not_reset_or_repeat(conn):
    first = md.record(conn, ref="chat:a", owner="owner", kind="deadline", title="Send the club form",
                      due="2026-12-21", now=NOW)
    assert first["created"] is True
    assert [r["stage"] for r in md.due_reminders(conn, NOW)] == ["d7"]
    md.mark_reminded(conn, md.due_reminders(conn, NOW)[0], NOW, "sent")
    for i in range(1, 3):                                              # mentioned again, unchanged
        again = md.record(conn, ref="chat:a", owner="owner", kind="deadline", title="Send the club form",
                          due="2026-12-21", now=NOW + timedelta(days=i))
        assert again == {"key": first["key"], "created": False, "rescheduled": False}
        assert md.due_reminders(conn, NOW + timedelta(days=i)) == []   # still the d7 stage: never twice
    item = md.get(conn, first["key"])
    assert item["first_seen"] == store.iso(NOW) and item["reschedules"] == 0


def test_outlook_collapses_unchanged_mentions_and_reshows_on_stage_change(conn):
    md.record(conn, ref="chat:a", owner="owner", kind="deadline", title="Send the club form", due="2026-12-20",
              now=NOW)
    md.record(conn, ref="chat:b", owner="owner", kind="task", title="Water the plants", due="2026-12-14", now=NOW)
    o = md.outlook(conn, NOW)
    assert o["lines"] == ["Water the plants — due today.", "Send the club form — due Sun Dec 20 (in 6 days)."]
    md.mark_shown(conn, o, NOW)
    assert md.due_reminders(conn, NOW) == []          # the morning outlook consumed both stages: no double reminder
    o2 = md.outlook(conn, NOW + timedelta(days=1))    # club form: same d7 stage, unchanged -> collapsed
    assert o2["collapsed"] == 1
    assert o2["lines"] == ["Water the plants — overdue since Mon Dec 14.", "Also 1 date already mentioned, unchanged."]
    md.mark_shown(conn, o2, NOW + timedelta(days=1))
    o3 = md.outlook(conn, NOW + timedelta(days=3))    # Dec 17: club form enters d3 -> shown again; overdue collapses
    assert o3["lines"] == ["Send the club form — due Sun Dec 20 (in 3 days).",
                           "Also 1 date already mentioned, unchanged."]


# ---------------------------------------------------------------- reschedules

def test_reschedule_later_rearms_without_repeating_and_nearer_realerts(conn):
    md.record(conn, ref="chat:a", owner="owner", kind="deadline", title="Send the club form", due="2026-12-20",
              now=NOW)
    got = _run_days(conn, et(2026, 12, 17), 1)
    assert got == {"2026-12-17": ["d3"]}
    r = md.record(conn, ref="chat:a", owner="owner", kind="deadline", title="Send the club form", due="2026-12-25",
                  now=et(2026, 12, 18, 8))
    assert r["rescheduled"] is True
    got = _run_days(conn, et(2026, 12, 18), 8)
    # Dec 18: d7 (7 days) right after a d3 -> not repeated within the guard; Dec 21 d7, Dec 22 d3, Dec 24 d1, 25 today
    assert got == {"2026-12-21": ["d7"], "2026-12-22": ["d3"], "2026-12-24": ["d1"], "2026-12-25": ["today"]}
    item = md.get(conn, r["key"])
    assert item["reschedules"] == 1 and item["prev_due"] == "2026-12-20"
    # moved nearer: the more urgent stage goes out at once
    md.record(conn, ref="chat:b", owner="owner", kind="deadline", title="Pay the club dues", due="2026-12-28",
              now=NOW)
    _run_days(conn, et(2026, 12, 21), 1)
    md.record(conn, ref="chat:b", owner="owner", kind="deadline", title="Pay the club dues", due="2026-12-23",
              now=et(2026, 12, 22, 8))
    stages = [r["stage"] for r in md.due_reminders(conn, et(2026, 12, 22, 9)) if r["key"] == md.get(
        conn, "chat:b")["key"]]
    assert stages == ["d1"]
    assert "rescheduled" in [c for _, c in md.log(conn, md.get(conn, "chat:b")["key"])]


def test_todoist_due_change_is_a_reschedule_of_the_same_commitment(conn):
    res = _collect_todoist([_task("t1", "Book the car service", "2026-12-15")], NOW)
    md.observe(conn, res.records, [res.coverage], NOW)
    key = md.get(conn, "todoist:t1")["key"]
    later = NOW + timedelta(hours=2)
    res = _collect_todoist([_task("t1", "Book the car service", "2026-12-16")], later)
    counts = md.observe(conn, res.records, [res.coverage], later)
    assert counts["rescheduled"] == 1
    item = md.get(conn, "todoist:t1")
    assert item["key"] == key and item["due_date"] == "2026-12-16" and item["state"] == "open"


# ---------------------------------------------------------------- events vs overdue tasks

def test_events_pass_quietly_tasks_go_overdue(conn):
    md.record(conn, ref="chat:e", owner="owner", kind="event", title="Bake sale", due="2026-12-13", now=NOW)
    md.record(conn, ref="chat:t", owner="owner", kind="task", title="Mail the parcel", due="2026-12-13", now=NOW)
    md.record(conn, ref="chat:e2", owner="owner", kind="event", title="Morning swim", due=et(2026, 12, 14, 8),
              now=NOW)
    md.record(conn, ref="chat:t2", owner="owner", kind="task", title="Call the plumber",
              due=et(2026, 12, 14, 8, 30), now=NOW)
    rems = {md.get(conn, r["key"])["refs"][0]: r for r in md.due_reminders(conn, NOW)}
    assert set(rems) == {"chat:t", "chat:t2"}
    assert rems["chat:t"]["stage"] == "overdue" and rems["chat:t2"]["stage"] == "overdue"
    assert rems["chat:t"]["text"] == "Mail the parcel — overdue since Sun Dec 13."
    assert rems["chat:t2"]["text"] == "Call the plumber — overdue since 8:30 AM today."
    lines = md.outlook(conn, NOW)["lines"]
    assert not any("Bake sale" in x or "Morning swim" in x for x in lines)
    assert md.readiness(conn, NOW)["overdue"] == 2


# ---------------------------------------------------------------- quiet / dismissal

def test_dismissal_for_this_date_lifts_on_reschedule_and_forever_does_not(conn):
    a = md.record(conn, ref="chat:a", owner="owner", kind="task", title="Fix the gate latch", due="2026-12-15",
                  now=NOW)["key"]
    b = md.record(conn, ref="chat:b", owner="owner", kind="task", title="Sort the garage shelf", due="2026-12-15",
                  now=NOW)["key"]
    md.dismiss(conn, a, NOW)
    md.dismiss(conn, b, NOW, scope="all")
    assert _run_days(conn, NOW, 4) == {}                     # incl. today / overdue: dismissed means quiet
    assert md.outlook(conn, NOW)["lines"] == []
    md.record(conn, ref="chat:a", owner="owner", kind="task", title="Fix the gate latch", due="2026-12-21",
              now=et(2026, 12, 18, 8))
    md.record(conn, ref="chat:b", owner="owner", kind="task", title="Sort the garage shelf", due="2026-12-21",
              now=et(2026, 12, 18, 8))
    got = md.due_reminders(conn, et(2026, 12, 18, 9))
    assert [(r["key"], r["stage"]) for r in got] == [(a, "d3")]
    assert md.get(conn, b)["state"] == "dismissed"
    md.record(conn, ref="chat:a", owner="owner", kind="task", title="Fix the gate latch", due="2026-12-15",
              now=et(2026, 12, 18, 8))                         # moved back: the old dismissal does not return
    assert [(r["key"], r["stage"]) for r in md.due_reminders(conn, et(2026, 12, 18, 9))] == [(a, "overdue")]


def test_quiet_until_holds_reminders_and_never_replays(conn):
    k = md.record(conn, ref="chat:a", owner="owner", kind="deadline", title="Send the club form", due="2026-12-21",
                  now=NOW)["key"]
    md.quiet(conn, k, until=et(2026, 12, 19, 0), now=NOW)
    got = _run_days(conn, NOW, 9)
    assert got == {"2026-12-19": ["d3"], "2026-12-20": ["d1"], "2026-12-21": ["today"], "2026-12-22": ["overdue"]}


def test_one_reminder_per_item_per_day_and_complete_closes(conn):
    k = md.record(conn, ref="chat:a", owner="owner", kind="task", title="Fix the gate latch", due="2026-12-15",
                  now=NOW)["key"]
    r = md.due_reminders(conn, NOW)[0]
    md.mark_reminded(conn, r, NOW, "sent")
    assert md.due_reminders(conn, NOW + timedelta(hours=10)) == []
    assert md.mark_reminded(conn, dict(r), NOW, "refused") is False       # not delivered: never consumes
    md.complete(conn, k, NOW)
    assert md.due_reminders(conn, NOW + timedelta(days=1)) == []
    assert md.get(conn, k)["state"] == "done"
    t = md.record(conn, ref="chat:t", owner="owner", kind="task", title="Call the plumber", due=et(2026, 12, 14, 17),
                  now=NOW)["key"]
    r = md.due_reminders(conn, NOW)[0]
    assert (r["key"], r["stage"]) == (t, "today")
    md.mark_reminded(conn, r, NOW, "sent")
    assert md.due_reminders(conn, et(2026, 12, 14, 18)) == []                  # overdue now, but one per day
    assert [x["stage"] for x in md.due_reminders(conn, et(2026, 12, 15, 9))] == ["overdue"]


# ---------------------------------------------------------------- unified links, owners

def test_linked_task_and_event_are_one_commitment_with_one_reminder(conn):
    k = md.record(conn, ref="chat:a", owner="owner", kind="deadline", title="Pick up the new glasses",
                  due="2026-12-15", now=NOW)["key"]
    res = _collect_todoist([_task("t9", "Pick up glasses", "2026-12-15")], NOW)
    md.observe(conn, res.records, [res.coverage], NOW)
    other = md.get(conn, "todoist:t9")["key"]
    assert other != k
    md.link(conn, k, "todoist:t9", NOW)                      # explicit, by stable ref (no name matching)
    item = md.get(conn, k)
    assert set(item["refs"]) == {"chat:a", "todoist:t9"}
    assert md.get(conn, other)["state"] == "merged"
    rems = md.due_reminders(conn, NOW)
    assert [(r["key"], r["stage"]) for r in rems] == [(k, "d1")]
    later = NOW + timedelta(hours=1)                          # the task's date moves -> the commitment moves
    res = _collect_todoist([_task("t9", "Pick up glasses", "2026-12-16")], later)
    md.observe(conn, res.records, [res.coverage], later)
    assert md.get(conn, k)["due_date"] == "2026-12-16"
    later = NOW + timedelta(hours=2)  # moving outside the filter and completing look identical
    res = _collect_todoist([], later)
    md.observe(conn, res.records, [res.coverage], later)
    assert md.get(conn, k)["state"] == "open"
    assert md.get(conn, "todoist:t9")["key"] == k
    md.complete(conn, k, later + timedelta(minutes=1))  # explicit confirmation closes both refs
    assert md.get(conn, k)["state"] == "done"
    assert md.get(conn, "todoist:t9")["state"] == "done"
    assert not md.due_reminders(conn, later + timedelta(days=2))


def test_ruby_promises_show_in_outlook_but_followups_own_the_reminder(conn):
    from ruby import followups
    fid = followups.agree(conn, kind="commitment", due_at=et(2026, 12, 14, 17), now=NOW, ref="todoist:t1",
                          lane="personal", title="Check the parcel status")
    counts = md.sync_followups(conn, NOW)
    assert counts["open"] == 1
    assert md.due_reminders(conn, NOW) == []
    assert md.outlook(conn, NOW)["lines"] == ["Ruby check-back: Check the parcel status — today at 5 PM."]
    conn.execute("UPDATE followups SET state = 'done' WHERE id = ?", (fid,))
    md.sync_followups(conn, NOW)
    assert md.outlook(conn, NOW)["lines"] == []


def test_goal_milestones_and_targets_via_goals_api(conn, data_dir):
    from zoneinfo import ZoneInfo
    ctx = goals.Ctx(conn=conn, data=data_dir, now=NOW, actor="chat", writable=True, tz=ZoneInfo("America/New_York"))
    goals.create(ctx, title="Run a 10k", category="health", target="2026-12-24")
    ms = goals.milestone_add(ctx, "run-a-10k", title="Long run of 8k", due="2026-12-17")["milestone"]
    c = md.sync_goals(conn, NOW)
    assert c["open"] == 2
    texts = sorted(r["text"] for r in md.due_reminders(conn, NOW))
    assert texts == ["Long run of 8k — due Thu Dec 17 (in 3 days)."]          # the target is 10 days out: no stage
    assert md.get(conn, "goal:run-a-10k")["due_date"] == "2026-12-24"
    goals.milestone_done(ctx, "run-a-10k", milestone=ms["id"])
    md.sync_goals(conn, NOW)
    assert md.get(conn, f"goal-ms:{ms['id']}")["state"] == "done"
    assert md.get(conn, "goal:run-a-10k")["state"] == "open"


# ---------------------------------------------------------------- real collector pathway, persistence

def test_collectors_pathway_persists_through_outage_and_closes_only_when_verified(conn):
    tasks = [_task("t1", "Renew the parking permit", "2026-12-15"), _task("t2", "Return the drill", "2026-12-14")]
    res = _collect_todoist(tasks, NOW)
    cal = _collect_cal([_event("e1", "School concert", "2026-12-14T18:00:00-05:00", location="1 Sample Road"),
                        _event("e2", "Daily standup", "2026-12-14T10:00:00-05:00", recurring=True)], NOW)
    counts = md.observe(conn, res.records + cal.records, [res.coverage, cal.coverage], NOW)
    assert counts["new"] == 3                                   # recurring events are not commitments
    assert "Sample Road" not in _all_text(conn)                 # places are never stored
    t1 = md.get(conn, "todoist:t1")["key"]
    # the source fails: absence is not completion, protection continues from the persisted ledger
    fail_at = NOW + timedelta(days=1)
    down = _collect_todoist([], fail_at, status=503)
    assert down.coverage["ok"] is False
    md.observe(conn, down.records, [down.coverage], fail_at)
    assert md.get(conn, t1)["state"] == "open"
    rem = [r for r in md.due_reminders(conn, fail_at) if r["key"] == t1][0]
    assert rem["stage"] == "today" and rem["verified"] is True              # last OK report only 24 h ago
    late = NOW + timedelta(days=1, hours=8)
    rem = [r for r in md.due_reminders(conn, late) if r["key"] == t1][0]
    assert rem["verified"] is False and rem["text"].endswith("(not re-checked since Mon Dec 14).")
    rd = md.readiness(conn, late)
    assert rd["ready"] is False and "stale:todoist" in rd["blockers"]
    # a far-ahead task is out of the collector's window: its absence never closes it
    md.record(conn, ref="chat:far", owner="owner", kind="task", title="Renew the gym card", due="2026-12-24",
              now=NOW)
    md.link(conn, md.get(conn, "chat:far")["key"], "todoist:t7", NOW)
    md.record(conn, ref="chat:soon", owner="owner", kind="task", title="Sign the trip slip", due="2026-12-16",
              now=NOW)
    md.link(conn, md.get(conn, "chat:soon")["key"], "todoist:t8", NOW)   # bound, never seen yet: not "gone"
    back = NOW + timedelta(days=1, hours=9)
    ok = _collect_todoist([_task("t2", "Return the drill", "2026-12-14")], back)
    c = md.observe(conn, ok.records, [ok.coverage], back)
    assert md.get(conn, t1)["state"] == "done" and c["closed"] == 1     # gone from a source that reported
    assert md.get(conn, "chat:far")["state"] == "open" and md.get(conn, "chat:soon")["state"] == "open"
    assert md.readiness(conn, back)["ready"] is True
    # t1 comes back (e.g. un-completed): the commitment reopens with its stages intact
    again = back + timedelta(minutes=30)
    ok = _collect_todoist([_task("t1", "Renew the parking permit", "2026-12-15")], again)
    assert md.observe(conn, ok.records, [ok.coverage], again)["reopened"] == 1
    assert md.get(conn, t1)["state"] == "open"


def test_absence_outside_the_collection_window_is_not_completion(conn):
    res = _collect_todoist([_task("t3", "Order the school photos", "2026-12-16")], NOW)
    md.observe(conn, res.records, [res.coverage], NOW)
    later = NOW + timedelta(hours=1)
    gone = _collect_todoist([], later)
    c = md.observe(conn, gone.records, [gone.coverage], later, windows={"todoist": (None, 12)})
    assert c["closed"] == 0 and md.get(conn, "todoist:t3")["state"] == "open"     # Dec 16 is past a 12 h window
    c = md.observe(conn, gone.records, [gone.coverage], later)                     # default 48 h window covers it
    assert c["closed"] == 1 and md.get(conn, "todoist:t3")["state"] == "done"


def test_reader_change_does_not_close_dates(conn):
    res = _collect_todoist([_task("t3", "Order school photos", "2026-12-16")], NOW)
    md.observe(conn, res.records, [res.coverage], NOW)
    other = dict(res.coverage, ref_prefix="todoist_mcp", n=0)
    assert md.observe(conn, [], [other], NOW + timedelta(hours=1))["closed"] == 0
    assert md.get(conn, "todoist:t3")["state"] == "open"


def test_calendar_event_moved_is_rescheduled_not_duplicated(conn):
    a = _collect_cal([_event("e1", "School concert", "2026-12-14T18:00:00-05:00")], NOW)
    md.observe(conn, a.records, [a.coverage], NOW)
    b = _collect_cal([_event("e1", "School concert", "2026-12-14T19:00:00-05:00")], NOW + timedelta(hours=1))
    c = md.observe(conn, b.records, [b.coverage], NOW + timedelta(hours=1))
    assert c["new"] == 0 and c["rescheduled"] == 1
    assert conn.execute("SELECT count(*) FROM planning_dates_items WHERE state = 'open'").fetchone()[0] == 1


# ---------------------------------------------------------------- protected data

def test_protected_records_store_no_title_and_render_pointer_only(conn):
    res = _collect_todoist([_task("t5", "Confidential review packet", "2026-12-14")], NOW)
    recs = [dict(r, local_only=True) for r in res.records]
    work = [{"lane": "work", "source": "todoist", "ref": "todoist:u1", "fetched_at": store.iso(NOW),
            "title": "Shift handover notes", "due": "2026-12-15", "due_has_time": False, "overdue": False}]
    md.observe(conn, recs + work, [res.coverage], NOW)
    assert "Confidential" not in _all_text(conn)
    rems = {md.get(conn, r["key"])["refs"][0]: r for r in md.due_reminders(conn, NOW)}
    p = rems["todoist:t5"]
    assert p["protected"] is True and validate.POINTER_RE.match(p["text"])
    assert p["text"] == "A WORK item needs you today — check WORK tasks."
    assert rems["todoist:u1"]["imessage_only"] is True and rems["todoist:u1"]["lane"] == "work"
    o = md.outlook(conn, NOW)
    assert o["work"] is True and "A WORK item needs you today — check WORK tasks." in o["lines"]
    for code in (c for k in rems.values() for _, c in md.log(conn, k["key"])):
        assert " " not in code                                     # log rows hold codes only, never text


# ---------------------------------------------------------------- readiness, DST

def test_readiness_reports_limits_and_counts(conn):
    rd = md.readiness(conn, NOW, horizons={"todoist": 48, "calendar": 24, "bills": 168})
    assert rd["ready"] is True and rd["blockers"] == []
    assert rd["limitations"] == ["short_horizon:calendar", "short_horizon:todoist"]
    assert rd["contract"] == md.CONTRACT
    md.record(conn, ref="chat:a", owner="other", kind="deadline", title="Quote for the fence", due="2026-12-16",
              now=NOW)
    rd = md.readiness(conn, NOW, coverage=[{"source": "todoist", "ok": False, "error": "http_503", "n": 0}])
    assert rd["open"] == 1 and rd["by_owner"] == {"other": 1}
    assert rd["next"] == {"stage": "d3", "due_date": "2026-12-16"}
    assert rd["ready"] is True and "failed:todoist" in rd["limitations"]   # no open item depends on it


def test_dst_change_counts_local_days(conn):
    md.record(conn, ref="chat:a", owner="owner", kind="deadline", title="File the permit", due="2027-03-15",
              now=et(2027, 3, 1, 9))
    got = _run_days(conn, et(2027, 3, 7), 10, hour=0)        # midnight ticks across the spring-forward day
    assert got == {"2027-03-08": ["d7"], "2027-03-12": ["d3"], "2027-03-14": ["d1"], "2027-03-15": ["today"],
                   "2027-03-16": ["overdue"]}
    k = md.record(conn, ref="chat:b", owner="owner", kind="deadline", title="Post the entry form", due="2027-03-16",
                  now=et(2027, 3, 1, 9))["key"]
    late = datetime(2027, 3, 15, 3, 30, tzinfo=timezone.utc)                     # 23:30 on Mar 14 local (EDT)
    assert [r["stage"] for r in md.due_reminders(conn, late) if r["key"] == k] == ["d3"]


def test_tick_snapshot_pathway_end_to_end(conn):
    """The exact objects the parent hook passes: ``snapshot.build`` over the real collectors (fake transports)."""
    from ruby import snapshot
    from ruby.collectors import base, config as ccfg
    fetched = store.iso(NOW)
    bills = [base.record("personal", "bills", "bill:aaa", fetched, payee="Water utility", next_due="2026-12-17",
                         eligible=True, autopay=False, overdue=False, status="active"),
             base.record("personal", "bills", "bill:bbb", fetched, payee="Phone plan", next_due="2026-12-15",
                         eligible=True, autopay=True, overdue=False, status="active")]
    mail = base.record("personal", "mail", "mail:abc", fetched, subject="Re: due Friday", body="call me by friday")
    cfg = ccfg.parse({"schema": "ruby-collectors/v1", "calendar": {}, "todoist": {}, "bills": {}, "mail": {}})
    fns = {"calendar": lambda c, n: _collect_cal([_event("e1", "School concert", "2026-12-14T18:00:00-05:00")], n),
           "todoist": lambda c, n: _collect_todoist([_task("t1", "Renew the parking permit", "2026-12-15")], n),
           "bills": lambda c, n: base.Result(bills, base.coverage("bills", True, None, len(bills))),
           "mail": lambda c, n: base.Result([mail], base.coverage("mail", True, None, 1))}
    snap = snapshot.build(cfg, NOW, collectors=fns)
    counts = md.observe(conn, snap["records"], snap["coverage"], NOW)
    assert counts["new"] == 4                                             # mail carries no commitment date
    assert "call me" not in _all_text(conn)
    texts = sorted(r["text"] for r in md.due_reminders(conn, NOW))       # autopay bill: shown, never reminded
    assert texts == ["Renew the parking permit — due tomorrow (Tue Dec 15).", "School concert — today at 6 PM.",
                     "Water utility — due Thu Dec 17 (in 3 days)."]
    assert "Phone plan — due tomorrow (Tue Dec 15)." in md.outlook(conn, NOW)["lines"]
    assert md.readiness(conn, NOW)["ready"] is True
