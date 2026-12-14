"""Band / slot math (spec §10): America/New_York, DST-safe, weekend aware."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from conftest import REPO, et
from ruby import schedule


@pytest.mark.parametrize("when,band", [
    (et(2026, 11, 23, 7, 59), None),          # Monday before the weekday band
    (et(2026, 11, 23, 8, 0), "weekday"),
    (et(2026, 11, 27, 18, 59), "weekday"),    # Friday
    (et(2026, 11, 27, 19, 0), "evening"),
    (et(2026, 11, 27, 22, 59), "evening"),
    (et(2026, 11, 27, 23, 0), None),          # overnight
    (et(2026, 11, 28, 3, 0), None),
    (et(2026, 11, 28, 8, 0), None),           # Saturday 08:00 is still overnight
    (et(2026, 11, 28, 8, 59), None),
    (et(2026, 11, 28, 9, 0), "weekend"),
    (et(2026, 11, 29, 18, 59), "weekend"),    # Sunday
    (et(2026, 11, 29, 19, 0), "evening"),     # evening band runs every day
    (et(2026, 11, 30, 0, 0), None),
])
def test_band_boundaries(when, band):
    got = schedule.band_at(when)
    assert (got.name if got else None) == band


def test_band_params_match_spec():
    b = {x.name: x for x in schedule.BANDS}
    assert (b["weekday"].interval_min, b["weekday"].ceiling) == (30, 10)
    assert (b["evening"].interval_min, b["evening"].ceiling) == (60, 2)
    assert (b["weekend"].interval_min, b["weekend"].ceiling) == (90, 5)


def test_utc_input_is_converted_to_new_york():
    # 13:00 UTC on a Monday in November (EST, UTC-5) is 08:00 local -> weekday band.
    assert schedule.band_at(datetime(2026, 11, 23, 13, 0, tzinfo=timezone.utc)).name == "weekday"
    # 12:30 UTC is 07:30 local -> off band.
    assert schedule.band_at(datetime(2026, 11, 23, 12, 30, tzinfo=timezone.utc)) is None


def test_naive_datetime_rejected():
    with pytest.raises(ValueError):
        schedule.band_at(datetime(2026, 11, 23, 9, 0))


@pytest.mark.parametrize("when,slot", [
    (et(2026, 11, 23, 8, 0), 0), (et(2026, 11, 23, 8, 29), 0), (et(2026, 11, 23, 8, 30), 1),
    (et(2026, 11, 23, 18, 30), 21),
    (et(2026, 11, 23, 19, 30), 0), (et(2026, 11, 23, 20, 0), 1), (et(2026, 11, 23, 22, 30), 3),
    (et(2026, 11, 28, 9, 0), 0), (et(2026, 11, 28, 10, 29), 0), (et(2026, 11, 28, 10, 30), 1),
    (et(2026, 11, 28, 18, 0), 6),
])
def test_slot_index(when, slot):
    s = schedule.slot_at(when)
    assert s.index == slot
    assert s.key == f"{when.date().isoformat()}/{s.band.name}/{slot}"


def test_slot_none_off_band():
    assert schedule.slot_at(et(2026, 11, 23, 23, 30)) is None


# --- DST: 2026-03-08 spring forward, 2026-11-01 fall back (both Sundays) ---

def test_dst_spring_forward_weekday_band_starts_at_local_eight():
    before = et(2026, 3, 6, 8, 0)   # Friday, EST
    after = et(2026, 3, 9, 8, 0)    # Monday, EDT
    assert before.utcoffset() != after.utcoffset()
    for when in (before, after):
        s = schedule.slot_at(when)
        assert (s.band.name, s.index) == ("weekday", 0)
    # 12:00 UTC is 08:00 EDT on the Monday after, but 07:00 EST on the Friday before.
    assert schedule.band_at(datetime(2026, 3, 9, 12, 0, tzinfo=timezone.utc)).name == "weekday"
    assert schedule.band_at(datetime(2026, 3, 6, 12, 0, tzinfo=timezone.utc)) is None


def test_dst_transition_days_weekend_slots():
    for day in (et(2026, 3, 8), et(2026, 11, 1)):
        s = schedule.slot_at(day.replace(hour=10, minute=30))
        assert (s.band.name, s.index) == ("weekend", 1)
        assert schedule.slot_at(day.replace(hour=18, minute=59)).index == 6


def test_dst_fall_back_ambiguous_hour_is_overnight():
    # 05:30 and 06:30 UTC on 2026-11-01 are both 01:30 local (EDT then EST).
    for hour in (5, 6):
        assert schedule.band_at(datetime(2026, 11, 1, hour, 30, tzinfo=timezone.utc)) is None


def test_cron_schedule_covers_every_band_slot_and_documented():
    spec = json.loads((REPO / "jobs" / "jobs.json").read_text())
    tick = next(j for j in spec["jobs"] if j["key"] == "tick")
    assert tick["schedule"] == schedule.CRON_SCHEDULE
    minute, hour, *_ = schedule.CRON_SCHEDULE.split()
    assert minute == "*/30"
    assert hour == "*"      # Controls v4 (P1.4): full-day grid; the hours gate decides (tests/test_hours_floor.py)
    fires = {(h, m) for h in range(24) for m in (0, 30)}
    # Every slot start of every band in a full week must be a cron fire time.
    start = et(2026, 11, 23)
    for day in range(7):
        t = start + timedelta(days=day)
        while t < start + timedelta(days=day + 1):
            s = schedule.slot_at(t)
            if s is not None and s.start == t:
                assert (t.hour, t.minute) in fires, t
            t += timedelta(minutes=1)
    # The old grid's fires (08:00-22:30) are exactly the fires the legacy hours gate lets through.
    from ruby import hours as H
    legacy = {(h, m) for h, m in fires if H.is_open(H.legacy_hours(), et(2026, 11, 23, h, m))}
    assert min(legacy) == (8, 0) and max(legacy) == (22, 30) and len(legacy) == 30
