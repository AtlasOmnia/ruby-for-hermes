"""#37 with #39 (combine): the built-in Reminders reader's whole open set (``apple_events.read_open_reminders``,
release A) feeds the day plan's task list, so undated open reminders can be picked for today; a partial or failed
read never closes a task. A stand-in osascript (invented reminders), the real Day Driver step. No real Reminders."""
from __future__ import annotations

import os
from datetime import datetime

import pytest

from dayplan_helpers import FakeClock, ROUTER_CFG, Routed, World, item, t
from dayplan_helpers import setup
from send_helpers import FakeTelegram
from test_apple_events import fake_osascript, mac  # noqa: F401  (fixture)
from test_dayplan_tasklists import REMINDERS_ONLY, choices, collectors_json, reminder, shown_refs
from ruby import router, snapshot, store, tick
from ruby.collectors import apple_events
from ruby.dayplan import tasklist

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the stand-in osascript is a POSIX script")
LISTS = {"Home Example": "personal", "Hidden Example": "ignore"}
ROWS = [
    {"id": "R-1", "title": "Water the plants", "list": "Home Example", "completed": False,
     "due": [int(t(0).timestamp()), int(t(0).utcoffset().total_seconds())], "dueHasTime": False},
    {"id": "R-2", "title": "Sort the photo box", "list": "Home Example", "completed": False, "due": None,
     "dueHasTime": False},
    {"id": "R-3", "title": "Clean the invented shed", "list": "Home Example", "completed": False, "due": None,
     "dueHasTime": False},
    {"id": "R-4", "title": "Private list item", "list": "Hidden Example", "completed": False, "due": None,
     "dueHasTime": False},
]


def collectors(world, exe, limit=apple_events.OPEN_SET_LIMIT):
    fns = world.collectors()
    fns["reminders_open"] = lambda sec: apple_events.read_open_reminders({**sec, "lists": LISTS}, osascript=str(exe),
                                                                         limit=limit)
    return fns


def run(now, fns, routed):
    c = FakeClock()
    r = router.Router(dict(ROUTER_CFG), transport=routed, clock=c.monotonic, sleep=c.sleep)
    return tick.run(now=now, collectors=fns, judge_router=r, clock=c.monotonic, transport=FakeTelegram())


@pytest.fixture
def world(data_dir):
    setup(data_dir)
    collectors_json(data_dir, REMINDERS_ONLY)
    w = World()
    w.add(reminder("R-1", "2026-11-23", "Water the plants"))       # the window collector's dated reminder
    return w


def test_undated_open_reminders_reach_todays_picks_and_a_pick_reaches_the_plan(data_dir, tmp_path, mac, world):  # noqa: F811
    exe, _ = fake_osascript(tmp_path, {"ok": True, "reminders": ROWS})
    r = Routed(plans=[{"items": [item("reminder:R-1", 30)]}])
    run(t(8, 0), collectors(world, exe), r)
    assert shown_refs(r) == ["reminder:R-1"]                           # undated and not picked: not offered yet
    assert [(c["ref"], c["title"]) for c in choices(data_dir)] == [
        ("reminder:R-3", "Clean the invented shed"), ("reminder:R-2", "Sort the photo box")]   # ignored list left out
    conn = store.open_store(data_dir)
    try:
        tasklist.pick(conn, ["reminder:R-2"], local_date="2026-11-23", now=t(8, 5))
        conn.commit()
        snap = tasklist.with_open_reminders(
            snapshot.build(REMINDERS_ONLY, t(9, 0), collectors=world.collectors()), REMINDERS_ONLY, t(9, 0),
            tasklist.open_reader(REMINDERS_ONLY, collectors(world, exe)))
        planned = [x["ref"] for x in tasklist.plan_records(conn, snap, "reminders", "2026-11-23")]
    finally:
        conn.close()
    assert planned == ["reminder:R-1", "reminder:R-2"]                  # the dated one and today's pick, not R-3


@pytest.mark.parametrize("how", ["partial", "failed"])
def test_a_partial_or_failed_open_read_never_closes_a_task(data_dir, tmp_path, mac, world, how):  # noqa: F811
    doc = {"ok": True, "reminders": ROWS} if how == "partial" else {"ok": False, "code": "no_access", "status": 2}
    exe, _ = fake_osascript(tmp_path, doc)
    fns = collectors(world, exe, limit=2)
    snap = tasklist.with_open_reminders(snapshot.build(REMINDERS_ONLY, t(8, 0), collectors=world.collectors()),
                                        REMINDERS_ONLY, t(8, 0), tasklist.open_reader(REMINDERS_ONLY, fns))
    refs = [x["ref"] for x in tasklist.records(snap, "reminders")]
    assert refs == (["reminder:R-1", "reminder:R-2"] if how == "partial" else ["reminder:R-1"])
    assert tasklist.absence_closes(snap, "reminders") is False          # R-3 missing here is never "done"
    cov, = [c for c in snap["coverage"] if c["source"] == "reminders"]
    assert cov["ok"] is True                                            # the window read's coverage, unchanged


def test_almanac_and_the_window_collector_are_unchanged(data_dir, world):
    assert tasklist.open_reader(REMINDERS_ONLY, None) is None           # no built-in reader chosen: nothing more read
    assert tasklist.open_reader({**REMINDERS_ONLY, "apple_reader": "builtin"}, None) is apple_events.read_open_reminders
    assert tasklist.open_reader({**REMINDERS_ONLY, "apple_reader": "builtin", "almanac": {"json_dir": "/x"}},
                                None) is None
    snap = snapshot.build(REMINDERS_ONLY, t(8, 0), collectors=world.collectors())
    assert tasklist.with_open_reminders(snap, REMINDERS_ONLY, t(8, 0), None) is snap
    assert isinstance(datetime.now(), datetime)
