"""Issue #37 review (P1): Apple Reminders day changes across a clock change. The moved alarm is the due wall time on
the new day in the reminder's own zone; a wall time that does not exist, is ambiguous or cannot be computed is refused
before any write; the read-back is checked field by field against the exact planned write; undo restores the exact
earlier due, start, zone and alarm, and refuses when the person edited the reminder in between. EventKit is the
in-memory double of ``test_hands_reminders``; ids, titles and dates are invented."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from test_hands_reminders import RID, FakeEventKit, build, configure, mods, reminder, run

NY, LH = "America/New_York", "Australia/Lord_Howe"     # Lord Howe moves its clock by half an hour


def comps(day: str, h=None, mi=None, tz=None) -> dict:
    d = datetime.fromisoformat(day)
    return {"y": d.year, "m": d.month, "d": d.day, "h": h, "mi": mi, "tz": tz}


def alarm_at(day: str, h: int, mi: int, tz: str) -> str:
    d = datetime.fromisoformat(day)
    local = datetime(d.year, d.month, d.day, h, mi, tzinfo=ZoneInfo(tz))
    return local.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S %z")


def move(tmp_path, rem, new, *, now, rid="dst_move", kit=None):
    _executor, p, _log, r, _ = mods()
    kit = kit or FakeEventKit(**{RID: rem})
    data = configure(tmp_path / "hands")
    resp, conn = run(data, build(p, r, rem, day=new, now=now, request_id=rid), kit, now=now)
    conn.close()
    return resp, kit, data


def undo(data, kit, resp, *, now, rid="dst_undo"):
    _executor, p, _log, _r, _ = mods()
    doc = p.build_undo(resp["undo_token"], request_id=rid, why_ref="dayplan:b1", now=now)
    out, conn = run(data, doc, kit, now=now)
    conn.close()
    return out


SEASONS = [  # (zone, old day, new day): the new day is the clock-change day (or the day after)
    (NY, "2027-03-13", "2027-03-14"),        # spring forward
    (NY, "2027-11-06", "2027-11-07"),        # fall back
    (NY, "2027-03-15", "2027-03-12"),        # moved back across the spring change
    (LH, "2027-10-02", "2027-10-03"),        # half an hour forward
    (LH, "2027-04-03", "2027-04-04"),        # half an hour back
]


@pytest.mark.parametrize("tz, old, new", SEASONS)
def test_alarm_keeps_the_due_wall_time_and_undo_restores_everything(tmp_path, tz, old, new):
    rem = reminder(due=comps(old, 15, 30, tz), start=comps(old, 9, 0, tz), alarms=[alarm_at(old, 15, 30, tz), None])
    now = datetime.fromisoformat(old).replace(hour=12, tzinfo=ZoneInfo(tz)).astimezone(timezone.utc)
    resp, kit, data = move(tmp_path, rem, new, now=now)
    assert resp["status"] == "executed", resp
    after = kit.rems[RID]
    assert after["due"] == comps(new, 15, 30, tz) and after["start"] == comps(new, 9, 0, tz)
    assert after["alarms"] == [alarm_at(new, 15, 30, tz), None]          # the relative alarm follows the due date
    out = undo(data, kit, resp, now=now + timedelta(hours=1))             # production clock: UTC
    assert out["status"] == "undone", out
    assert kit.rems[RID]["due"] == rem["due"] and kit.rems[RID]["start"] == rem["start"]
    assert kit.rems[RID]["alarms"] == rem["alarms"]


@pytest.mark.parametrize("tz, old, new, h, mi, code", [
    (NY, "2027-03-13", "2027-03-14", 2, 30, "time_not_on_new_day"),     # 02:30 does not exist that day
    (NY, "2027-11-06", "2027-11-07", 1, 30, "ambiguous_time"),          # 01:30 happens twice that day
    (LH, "2027-10-02", "2027-10-03", 2, 15, "time_not_on_new_day"),
    (LH, "2027-04-03", "2027-04-04", 1, 45, "ambiguous_time"),
])
def test_a_wall_time_that_does_not_exist_or_is_ambiguous_on_the_new_day_is_refused(tmp_path, tz, old, new, h, mi,
                                                                                   code):
    for alarms in ([], [alarm_at(old, h, mi, tz)]):
        rem = reminder(due=comps(old, h, mi, tz), alarms=alarms)
        resp, kit, _ = move(tmp_path / str(len(alarms)), rem, new, now=datetime(2027, 1, 1, tzinfo=timezone.utc))
        assert (resp["status"], resp["code"]) == ("refused", code) and kit.sets() == []


def test_a_start_time_that_does_not_exist_on_the_new_day_is_refused(tmp_path):
    rem = reminder(due=comps("2027-03-13", 15, 30, NY), start=comps("2027-03-13", 2, 30, NY))
    resp, kit, _ = move(tmp_path, rem, "2027-03-14", now=datetime(2027, 1, 1, tzinfo=timezone.utc))
    assert (resp["status"], resp["code"]) == ("refused", "time_not_on_new_day") and kit.sets() == []


@pytest.mark.parametrize("due, alarms", [
    (comps("2027-03-13", 15, 30, "Mars/Invented_City"), []),            # a zone name that cannot be computed
    (comps("2027-03-13", 15, 30, None), [alarm_at("2027-03-13", 15, 30, NY)]),   # floating time, absolute alarm
])
def test_what_cannot_be_computed_is_refused_before_writing(tmp_path, due, alarms):
    rem = reminder(due=due, alarms=alarms)
    resp, kit, _ = move(tmp_path, rem, "2027-03-14", now=datetime(2027, 1, 1, tzinfo=timezone.utc))
    assert resp["status"] == "refused" and resp["code"] in ("zone_unknown", "alarm") and kit.sets() == []


@pytest.mark.parametrize("due, start", [
    (comps("2027-03-13", 2, 30, None), None),                             # floating: no zone, nothing to shift
    (comps("2027-03-13"), comps("2027-03-13")),                           # all-day with an all-day start
])
def test_floating_and_all_day_reminders_move_only_the_day_and_undo(tmp_path, due, start):
    rem = reminder(due=due, start=start)
    now = datetime(2027, 3, 13, 17, tzinfo=timezone.utc)
    resp, kit, data = move(tmp_path, rem, "2027-03-14", now=now)
    assert resp["status"] == "executed", resp
    assert kit.rems[RID]["due"] == {**due, "d": 14} and kit.rems[RID]["start"] == (start and {**start, "d": 14})
    assert undo(data, kit, resp, now=now + timedelta(hours=1))["status"] == "undone"
    assert kit.rems[RID]["due"] == due and kit.rems[RID]["start"] == start


BEFORE = reminder(due=comps("2027-01-04", 15, 30, NY), start=comps("2027-01-04", 9, 0, NY),
                  alarms=[alarm_at("2027-01-04", 15, 30, NY), None])


def _good():
    _executor, _p, _log, r, _ = mods()
    w = r.plan_change(BEFORE, "2027-01-05")
    after = copy.deepcopy(BEFORE)
    after.update(due=w["due"], start=w["start"], modified="2027-01-04 18:00:00 +0000")
    after["alarms"] = [alarm_at("2027-01-05", 15, 30, NY), None]
    return r, w, after


@pytest.mark.parametrize("field, value", [
    ("due", comps("2027-01-05", 15, 30, "Europe/London")),               # the zone
    ("due", comps("2027-01-05", 16, 30, NY)),                             # the time
    ("start", comps("2027-01-05", 10, 0, NY)),
    ("start", None),
    ("alarms", [alarm_at("2027-01-05", 16, 30, NY), None]),                                 # the moved alarm
    ("alarms", [alarm_at("2027-01-05", 15, 30, NY), "2027-01-03 08:00:00 +0000", None]),   # another alarm
    ("alarms", [alarm_at("2027-01-05", 15, 30, NY)]),                                       # one went away
    ("title", "Water the plants twice"),
    ("completed", True),
    ("recurring", True),
])
def test_landed_checks_every_field_against_the_exact_planned_write(field, value):
    r, _w, after = _good()
    assert r.landed(BEFORE, after, "2027-01-05") is True
    assert r.landed(BEFORE, {**after, field: value}, "2027-01-05") is False


def test_landed_takes_the_planned_write_itself():
    r, w, after = _good()
    assert r.landed(BEFORE, after, w) is True
    assert r.landed(BEFORE, {**after, "due": {**after["due"], "tz": "Europe/London"}}, w) is False


@pytest.mark.parametrize("damage", ["alarm_not_moved", "nothing_written", "zone_changed"])
def test_a_mismatch_after_a_write_is_could_not_confirm_never_done_or_nothing_changed(tmp_path, damage):
    rem = reminder(due=comps("2027-03-13", 15, 30, NY), alarms=[alarm_at("2027-03-13", 15, 30, NY)])

    class Kit(FakeEventKit):          # EventKit saved something other than the planned write
        def __call__(self, req):
            out = super().__call__(req)
            if req["op"] == "set":
                r = self.rems[RID]
                if damage == "alarm_not_moved":
                    r["alarms"] = list(rem["alarms"])
                elif damage == "nothing_written":
                    r.update(copy.deepcopy(rem))
                else:
                    r["due"] = {**r["due"], "tz": "America/Chicago"}
            return out
    kit = Kit(**{RID: rem})
    resp, _, _ = move(tmp_path, rem, "2027-03-14", now=datetime(2027, 3, 13, 17, tzinfo=timezone.utc), kit=kit)
    assert (resp["status"], resp["code"]) == ("failed", "unverified") and not resp.get("undo_token")
    assert len(kit.sets()) == 1                                                        # never retried


@pytest.mark.parametrize("edit", [
    {"alarms": [alarm_at("2027-03-14", 16, 0, NY)]},
    {"start": comps("2027-03-14", 8, 0, NY)},
    {"due": comps("2027-03-14", 15, 30, "America/Chicago")},
    {"title": "Water the plants twice"},
])
def test_undo_refuses_when_the_person_edited_the_reminder_in_between(tmp_path, edit):
    rem = reminder(due=comps("2027-03-13", 15, 30, NY), alarms=[alarm_at("2027-03-13", 15, 30, NY)])
    now = datetime(2027, 3, 13, 17, tzinfo=timezone.utc)
    resp, kit, data = move(tmp_path, rem, "2027-03-14", now=now)
    assert resp["status"] == "executed"
    kit.rems[RID].update(edit)
    writes = len(kit.sets())
    out = undo(data, kit, resp, now=now + timedelta(hours=1))
    assert (out["status"], out["code"]) == ("refused", "undo_drift") and len(kit.sets()) == writes


class UnorderedAlarms(FakeEventKit):
    """EventKit returns the same alarms in either order from one read to the next (seen on a real Mac)."""

    def __call__(self, req):
        out = super().__call__(req)
        if out.get("alarms") and sum(c["op"] == "get" for c in self.calls) % 2 == 0:
            out["alarms"] = out["alarms"][::-1]
        return out


@pytest.mark.parametrize("alarm_first", [True, False])
@pytest.mark.parametrize("extra_read", [0, 1])
def test_the_order_of_the_alarms_is_not_a_change(tmp_path, alarm_first, extra_read):
    alarms = [alarm_at("2027-03-13", 15, 30, NY), None, None]
    rem = reminder(due=comps("2027-03-13", 15, 30, NY), alarms=alarms if alarm_first else alarms[::-1])
    now = datetime(2027, 3, 13, 17, 0, tzinfo=timezone.utc)
    kit = UnorderedAlarms(**{RID: rem})
    for _ in range(extra_read):
        kit({"op": "get", "id": RID})
    resp, kit, data = move(tmp_path, rem, "2027-03-14", now=now, kit=kit)
    assert resp["status"] == "executed", resp
    for _ in range(extra_read):
        kit({"op": "get", "id": RID})
    out = undo(data, kit, resp, now=now + timedelta(hours=1))
    assert out["status"] == "undone", out
    assert kit.rems[RID]["alarms"] == rem["alarms"]
