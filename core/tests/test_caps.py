"""Ramp caps and spacing (spec §7, §10)."""
from __future__ import annotations

from datetime import timedelta

import pytest

from conftest import et
from ruby import caps, schedule


def band(name):
    return next(b for b in schedule.BANDS if b.name == name)


@pytest.mark.parametrize("name,week1,ceiling", [("weekday", 4, 10), ("evening", 1, 2), ("weekend", 2, 5)])
def test_pilot_caps(name, week1, ceiling):
    assert caps.cap_for(band(name), "pilot", "week1") == week1
    assert caps.cap_for(band(name), "pilot", "ceiling") == ceiling


def test_shadow_uncapped_but_overnight_zero():
    for b in schedule.BANDS:
        assert caps.cap_for(b, "shadow", "week1") is None
    assert caps.cap_for(None, "shadow", "week1") == 0
    assert caps.cap_for(None, "pilot", "ceiling") == 0


def test_unknown_mode_or_ramp_rejected():
    with pytest.raises(ValueError):
        caps.cap_for(band("weekday"), "live", "week1")
    with pytest.raises(ValueError):
        caps.cap_for(band("weekday"), "pilot", "week9")


def test_pilot_cap_reached_blocks_even_time_critical():
    now = et(2026, 11, 23, 12, 0)
    ok, reason = caps.send_decision(now, band("weekday"), sent_in_band=4, last_sent_at=None,
                                    mode="pilot", ramp="week1", time_critical=True)
    assert (ok, reason) == (False, "cap_reached")
    assert caps.send_decision(now, band("weekday"), 3, None, "pilot", "week1", False) == (True, "ok")


def test_spacing_thirty_minutes_except_time_critical():
    now = et(2026, 11, 23, 12, 0)
    b = band("weekday")
    recent = now - timedelta(minutes=29)
    assert caps.send_decision(now, b, 1, recent, "pilot", "week1", False) == (False, "spacing")
    assert caps.send_decision(now, b, 1, recent, "pilot", "week1", True) == (True, "ok")
    assert caps.send_decision(now, b, 1, now - timedelta(minutes=30), "pilot", "week1", False) == (True, "ok")


def test_spacing_is_elapsed_real_time_across_dst():
    # 01:50 EDT -> 01:10 EST on 2026-11-01 is 20 real minutes, even though the wall clock went backwards.
    from datetime import datetime, timezone
    last = datetime(2026, 11, 1, 5, 50, tzinfo=timezone.utc)
    now = datetime(2026, 11, 1, 6, 10, tzinfo=timezone.utc)
    assert caps.spacing_ok(now, last, time_critical=False) is False


def test_shadow_logs_every_would_send_and_off_band_denied():
    now = et(2026, 11, 23, 12, 0)
    assert caps.send_decision(now, band("weekday"), 50, now, "shadow", "week1", False) == (True, "ok")
    assert caps.send_decision(et(2026, 11, 23, 2, 0), None, 0, None, "shadow", "week1", True) == (False, "off_band")
