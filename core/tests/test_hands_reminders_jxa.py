"""Issue #37: the Reminders script's own JavaScript functions through the real ``/usr/bin/osascript -l JavaScript`` on
reminders that exist only in memory and belong to no list, so nothing can be saved. No real reminder is fetched,
saved or changed, and nothing asks macOS for access (``authorizationStatusForEntityType`` only reads the status).
The script's answers are checked through Hands' own Python (``due_key``, ``plan_change``). macOS only."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from ruby.hands import reminders as r

pytestmark = pytest.mark.skipif(sys.platform != "darwin" or not os.path.exists(r.OSASCRIPT),
                                reason="osascript JavaScript (macOS) only")

# an in-memory reminder: no list, never saved
MAKE = """
var store = $.EKEventStore.alloc.init, r = $.EKReminder.reminderWithEventStore(store);
r.title = 'Invented test reminder';
"""
SHAPE = "var o = fields(r); o.ok = true; o.found = true; o.id = 'INVENTED-1'; return JSON.stringify(o);"


def jxa(body: str):
    src = r.SCRIPT.replace("function run(argv) {", "function original(argv) {", 1) + "\nfunction run(argv) {" + body + "}"
    p = subprocess.run([r.OSASCRIPT, "-l", "JavaScript", "-e", src], capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr[-400:]
    return json.loads(p.stdout.strip())


def got(body: str) -> dict:
    """The script's ``get`` answer for an in-memory reminder, read through Hands' own adapter."""
    doc = jxa(MAKE + body + SHAPE)
    return r.Adapter(run=lambda req: doc).get("INVENTED-1")


def test_the_status_check_takes_the_real_return_type():
    out = jxa("var s = $.EKEventStore.authorizationStatusForEntityType(1); var three = typeof s === 'string' ? '3' : 3;"
              "return JSON.stringify([typeof s, String(s), granted(s), granted(three), granted(3), granted('2'),"
              " granted('0'), granted('9223372036854775807'), granted(null), granted('x')]);")
    kind, value, real, three, *refused = out
    assert kind == "string"                         # what the bridge really returns (the defect: !== 3 was always true)
    assert real is (value == "3")
    assert three is True and refused[0] is True     # "3" and 3 both mean full access
    assert refused[1:] == [False] * 5


@pytest.mark.parametrize("parts,want", [
    ("{y: 2027, m: 3, d: 9, h: 15, mi: 30, tz: 'America/New_York'}", "2027-03-09T15:30"),
    ("{y: 2027, m: 3, d: 9, h: 15, mi: 30, tz: null}", "2027-03-09T15:30"),
    ("{y: 2027, m: 3, d: 9, h: null, mi: null, tz: null}", "2027-03-09"),
])
def test_comps_reads_numbers_and_unset_parts(parts, want):
    """``comps`` alone (the reader every get goes through): numbers, and null for NSDateComponentUndefined."""
    c = jxa(MAKE + f"r.dueDateComponents = mk({parts}); return JSON.stringify(comps(r.dueDateComponents));")
    assert all(type(c[k]) is int for k in ("y", "m", "d"))
    assert r.due_key(c) == want


def test_timed_with_a_zone():
    task = got("r.dueDateComponents = mk({y: 2027, m: 3, d: 9, h: 15, mi: 30, tz: 'America/New_York'});")
    assert task["due"] == {"y": 2027, "m": 3, "d": 9, "h": 15, "mi": 30, "tz": "America/New_York"}
    assert r.due_key(task["due"]) == "2027-03-09T15:30"
    assert r.plan_change(task, "2027-03-10")["due"] == {**task["due"], "d": 10}


def test_floating_time():
    task = got("r.dueDateComponents = mk({y: 2027, m: 3, d: 9, h: 15, mi: 30, tz: null});")
    assert task["due"] == {"y": 2027, "m": 3, "d": 9, "h": 15, "mi": 30, "tz": None}
    assert r.due_key(task["due"]) == "2027-03-09T15:30"
    assert r.plan_change(task, "2027-03-10")["due"]["d"] == 10


def test_all_day_is_recognised_as_all_day():
    task = got("r.dueDateComponents = mk({y: 2027, m: 3, d: 9, h: null, mi: null, tz: null});")
    assert task["due"] == {"y": 2027, "m": 3, "d": 9, "h": None, "mi": None, "tz": None}    # not "9223372036854775807"
    assert r.due_key(task["due"]) == "2027-03-09"
    assert r.plan_change(task, "2027-03-10")["due"] == {**task["due"], "d": 10}


def test_undated_is_refused():
    task = got("")
    assert task["due"] is None and task["start"] is None and task["alarms"] == []
    with pytest.raises(r.AdapterError) as e:
        r.plan_change(task, "2027-03-10")
    assert e.value.code == "undated"


def test_an_alarm_at_the_due_time_and_a_same_day_start_move_with_the_day():
    at = datetime(2027, 3, 9, 15, 30, tzinfo=ZoneInfo("America/New_York")).timestamp()
    task = got("r.dueDateComponents = mk({y: 2027, m: 3, d: 9, h: 15, mi: 30, tz: 'America/New_York'});"
               "r.startDateComponents = mk({y: 2027, m: 3, d: 9, h: 9, mi: 0, tz: 'America/New_York'});"
               f"r.addAlarm($.EKAlarm.alarmWithAbsoluteDate($.NSDate.dateWithTimeIntervalSince1970({at})));"
               "r.addAlarm($.EKAlarm.alarmWithRelativeOffset(-600));")
    assert set(task["alarms"]) == {"2027-03-09 20:30:00 +0000", None}     # the order is EventKit's
    w = r.plan_change(task, "2027-03-10")
    assert w["start"]["d"] == 10 and w["alarm_from"] == "2027-03-09 20:30:00 +0000"
    assert w["alarm_at"] == at + 86400


def test_repeating_and_done_reminders_are_read_as_such():
    task = got("r.dueDateComponents = mk({y: 2027, m: 3, d: 9, h: null, mi: null, tz: null});"
               "r.addRecurrenceRule($.EKRecurrenceRule.alloc.initRecurrenceWithFrequencyIntervalEnd(0, 1, $()));"
               "r.completed = true;")
    assert task["recurring"] is True and task["completed"] is True
    with pytest.raises(r.AdapterError):
        r.plan_change(task, "2027-03-10")


def test_the_test_double_returns_the_real_scripts_shape():
    """``tests/test_hands_reminders.FakeEventKit`` answers in the same shape and types as the real script."""
    import test_hands_reminders as th
    real = jxa(MAKE + "r.dueDateComponents = mk({y: 2027, m: 3, d: 9, h: 15, mi: 30, tz: 'America/New_York'});" + SHAPE)
    fake = th.FakeEventKit(**{"INVENTED-1": th.reminder()})({"op": "get", "id": "INVENTED-1"})
    assert set(real) == set(fake)
    assert set(real["due"]) == set(fake["due"])
    assert {k: type(v) for k, v in real["due"].items()} == {k: type(v) for k, v in fake["due"].items()}
    assert {k: type(real[k]) for k in ("title", "completed", "recurring", "alarms")} == \
        {k: type(fake[k]) for k in ("title", "completed", "recurring", "alarms")}


def test_an_invented_id_is_found_false_when_access_is_allowed():
    """The script's real ``run`` (status check included) on an id no reminder has."""
    status = jxa("return JSON.stringify(String($.EKEventStore.authorizationStatusForEntityType(1)));")
    if status == "3":
        assert r.run_script({"op": "get", "id": "00000000-INVENTED"}) == {"ok": True, "found": False}
        assert r.Adapter().get("00000000-INVENTED") is None
    else:
        with pytest.raises(r.AdapterError) as e:
            r.run_script({"op": "get", "id": "00000000-INVENTED"})
        assert e.value.code == "no_permission"
