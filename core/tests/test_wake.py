"""Wake gate (spec §5, ruby/wake.py): code-computed time buckets, change/band/deferral/recovery/version triggers,
max-silence floor. The gate only reads; ``last_evaluated_hash`` advancing is the tick's job (test_tick_judge)."""
from __future__ import annotations

from datetime import datetime, timedelta

from conftest import ET, et
from judge_helpers import bill, cal, mail, task, travel
from ruby import wake

COV_OK = [{"source": "calendar", "ok": True, "error": None, "n": 1}, {"source": "mail", "ok": True, "error": None, "n": 0}]


def bk(records, now):
    return {ref: a["buckets"] for ref, a in wake.annotate(records, now).items()}


def gate(prev, records, now, band="weekday", cov=COV_OK, profile="p1", rules="r1", deferred=()):
    return wake.evaluate(prev, records=records, coverage=cov, now=now, band=band, profile_hash=profile,
                         rules_version=rules, deferred=deferred)


# ---------- buckets ----------

def test_event_buckets_2h_and_60m():
    now = et(2026, 11, 23, 9, 0)
    recs = [cal("A", "2026-11-23T10:00:00-05:00"), cal("B", "2026-11-23T10:30:00-05:00"),
            cal("C", "2026-11-23T11:30:00-05:00"), cal("D", "2026-11-23T08:30:00-05:00"),
            cal("E", "2026-11-23", all_day=True)]
    b = bk(recs, now)
    assert b["cal:A"] == ["event_60m"]
    assert b["cal:B"] == ["event_2h"]
    assert b["cal:C"] == [] and b["cal:D"] == [] and b["cal:E"] == []
    assert wake.annotate(recs, now)["cal:A"]["minutes_until"] == 60


def test_event_bucket_uses_real_time_across_fall_back():
    # 01:30 EDT (05:30Z) on the fall-back night; the event is at 01:15 EST (06:15Z): 45 real minutes away,
    # although its wall clock reads earlier than now.
    now = datetime(2026, 11, 1, 1, 30, tzinfo=ET, fold=0)
    recs = [cal("A", "2026-11-01T01:15:00-05:00")]
    a = wake.annotate(recs, now)["cal:A"]
    assert a["buckets"] == ["event_60m"] and a["minutes_until"] == 45


def test_leave_by_reached_from_travel_depart_by():
    ev = cal("A", "2026-11-23T10:00:00-05:00", location="Clinic, Springfield")
    before = travel("A", "2026-11-23T09:40:00-05:00")
    assert "leave_by" not in bk([ev, before], et(2026, 11, 23, 9, 30))["travel:cal:A"]
    assert bk([ev, before], et(2026, 11, 23, 9, 40))["travel:cal:A"] == ["leave_by"]
    # once the event has started the leave-by no longer applies
    assert bk([ev, before], et(2026, 11, 23, 10, 5))["travel:cal:A"] == []


def test_leave_by_across_spring_forward():
    # 2026-03-08: 02:00 EST jumps to 03:00 EDT. depart_by 01:50 EST (06:50Z); now 03:05 EDT (07:05Z) -> reached.
    ev = cal("A", "2026-03-08T03:30:00-04:00")
    tr = travel("A", "2026-03-08T01:50:00-05:00")
    assert bk([ev, tr], datetime(2026, 3, 8, 3, 5, tzinfo=ET))["travel:cal:A"] == ["leave_by"]
    assert bk([ev, tr], datetime(2026, 3, 8, 1, 45, tzinfo=ET))["travel:cal:A"] == []


def test_task_due_today_and_overdue():
    now = et(2026, 11, 23, 9, 0)
    recs = [task(1, "2026-11-23"), task(2, "2026-11-22"), task(3, "2026-11-23T08:00:00-05:00"),
            task(4, "2026-11-23T17:00:00-05:00"), task(5, "2026-11-24"),
            task(6, "2026-11-23", source="reminders")]
    b = bk(recs, now)
    assert b["todoist:1"] == ["task_due_today"]
    assert b["todoist:2"] == ["task_overdue"]
    assert b["todoist:3"] == ["task_overdue"]
    assert b["todoist:4"] == ["task_due_today"]
    assert b["todoist:5"] == []
    assert b["reminders:6"] == ["task_due_today"]


def test_bill_buckets_eligible_only():
    now = et(2026, 11, 23, 9, 0)
    recs = [bill("a", "2026-11-23"), bill("b", "2026-11-26"), bill("c", "2026-11-27"), bill("d", "2026-11-22"),
            bill("e", "2026-11-23", eligible=False)]
    b = bk(recs, now)
    assert b["bill:a"] == ["bill_due_today"]
    assert b["bill:b"] == ["bill_due_3d"]
    assert b["bill:c"] == []
    assert b["bill:d"] == ["bill_overdue"]
    assert b["bill:e"] == []


def test_mail_has_no_time_bucket():
    assert bk([mail(1, "Question about Friday")], et(2026, 11, 23, 9, 0))["mail:1"] == []


# ---------- gate ----------

def test_first_run_wakes():
    g = gate(None, [task(1, "2026-11-30")], et(2026, 11, 23, 9, 0))
    assert g.wake and g.reasons == ["first_run"]
    assert g.state["hash"] and g.state["band"] == "weekday" and g.state["evaluated_at"]


def test_no_change_is_gated_silent():
    recs = [task(1, "2026-11-30")]
    g1 = gate(None, recs, et(2026, 11, 23, 9, 0))
    g2 = gate(g1.state, recs, et(2026, 11, 23, 9, 30))
    assert not g2.wake and g2.reasons == ["no_change"]


def test_material_change_wakes_and_fetched_at_is_not_material():
    recs = [task(1, "2026-11-30")]
    g1 = gate(None, recs, et(2026, 11, 23, 9, 0))
    refetched = [dict(recs[0], fetched_at="2026-11-23T14:30:00+00:00")]
    assert not gate(g1.state, refetched, et(2026, 11, 23, 9, 30)).wake
    changed = [dict(recs[0], title="Renew library card and pay fine")]
    g = gate(g1.state, changed, et(2026, 11, 23, 9, 30))
    assert g.wake and "material_change" in g.reasons


def test_bucket_crossing_wakes_once_per_bucket():
    recs = [cal("A", "2026-11-23T11:00:00-05:00")]
    s0 = gate(None, recs, et(2026, 11, 23, 8, 30)).state            # 150 min: no bucket
    g1 = gate(s0, recs, et(2026, 11, 23, 9, 0))                      # 120 min: event_2h
    assert g1.wake and g1.reasons == ["time_bucket"]
    g2 = gate(g1.state, recs, et(2026, 11, 23, 9, 30))               # 90 min: still event_2h
    assert not g2.wake
    g3 = gate(g1.state, recs, et(2026, 11, 23, 10, 0))               # 60 min: event_60m
    assert g3.wake and g3.reasons == ["time_bucket"]


def test_band_transition_wakes():
    recs = [task(1, "2026-11-30")]
    s = gate(None, recs, et(2026, 11, 23, 18, 30)).state
    g = gate(s, recs, et(2026, 11, 23, 19, 0), band="evening")
    assert g.wake and g.reasons == ["band_transition"]


def test_not_before_reached_wakes_once():
    recs = [task(1, "2026-11-30")]
    s = gate(None, recs, et(2026, 11, 23, 9, 0)).state
    nb = et(2026, 11, 23, 9, 20)
    assert not gate(s, recs, et(2026, 11, 23, 9, 10), deferred=[nb]).wake
    g = gate(s, recs, et(2026, 11, 23, 9, 30), deferred=[nb])
    assert g.wake and g.reasons == ["not_before_reached"]
    assert not gate(g.state, recs, et(2026, 11, 23, 10, 0), deferred=[nb]).wake


def test_source_recovery_wakes():
    recs = [task(1, "2026-11-30")]
    bad = [{"source": "calendar", "ok": True, "error": None, "n": 1}, {"source": "mail", "ok": False,
                                                                        "error": "timeout", "n": 0}]
    s = gate(None, recs, et(2026, 11, 23, 9, 0), cov=bad).state
    assert s["failed_sources"] == ["mail"]
    g = gate(s, recs, et(2026, 11, 23, 9, 30))
    assert g.wake and g.reasons == ["source_recovery"]


def test_profile_and_rules_version_change_wake():
    recs = [task(1, "2026-11-30")]
    s = gate(None, recs, et(2026, 11, 23, 9, 0)).state
    assert gate(s, recs, et(2026, 11, 23, 9, 30), profile="p2").reasons == ["profile_changed"]
    assert gate(s, recs, et(2026, 11, 23, 9, 30), rules="r2").reasons == ["rules_changed"]


def test_max_silence_floor_in_active_band():
    recs = [task(1, "2026-11-30")]
    s = gate(None, recs, et(2026, 11, 23, 9, 0)).state
    assert not gate(s, recs, et(2026, 11, 23, 11, 59)).wake
    g = gate(s, recs, et(2026, 11, 23, 12, 0))
    assert g.wake and g.reasons == ["max_silence"]
    assert "max_silence" not in gate(s, recs, et(2026, 11, 23, 12, 0), band=None).reasons  # off-band: no floor


def test_max_silence_uses_real_elapsed_time_across_fall_back():
    recs = [task(1, "2026-11-30")]
    start = datetime(2026, 11, 1, 0, 30, tzinfo=ET)                          # 04:30Z
    s = gate(None, recs, start, band="weekend").state
    # 02:15 EST = 07:15Z: 2h45m real (wall clock says 1h45m) -> not yet; 02:30 EST = 3h real -> floor.
    assert not gate(s, recs, datetime(2026, 11, 1, 2, 15, tzinfo=ET), band="weekend").wake
    assert gate(s, recs, datetime(2026, 11, 1, 2, 30, tzinfo=ET), band="weekend").reasons == ["max_silence"]


def test_changed_refs_reported_for_prompt_delta():
    a, b = task(1, "2026-11-30"), task(2, "2026-12-01")
    s = gate(None, [a, b], et(2026, 11, 23, 9, 0)).state
    g = gate(s, [a, dict(b, title="Call the plumber")], et(2026, 11, 23, 9, 30))
    assert g.changed == {"todoist:2"}
