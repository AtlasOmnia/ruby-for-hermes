"""S16b cadence caps (docs/design/s16-dayplan-contract.md §5; design §6, §11a.3): pure, enforced on would-pings
exactly as if live."""
from __future__ import annotations

from datetime import timedelta

import pytest

from dayplan_helpers import t


def _check(now, pings=(), busy=False, backoff_at=None, backoff_budget=None, caps=None):
    from ruby.dayplan import cadence
    return cadence.check(now, pings=list(pings), caps=caps or dict(cadence.DEFAULT_CAPS), busy_now=busy,
                         backoff_at=backoff_at, backoff_budget=backoff_budget)


def test_defaults_are_the_s11a_decisions():
    from ruby.dayplan import cadence
    assert cadence.DEFAULT_CAPS == {"weekday": 10, "weekend": 4, "per_hour": 2, "min_spacing_min": 20,
                                    "quiet_start": "22:30", "quiet_end": "08:00", "backoff_after_ignored": 3}


def test_first_ping_in_band_allowed():
    assert _check(t(9, 0)) is None


@pytest.mark.parametrize("now", [t(22, 30), t(23, 59), t(7, 59), t(3, 0)])
def test_quiet_hours_2230_to_0800_suppress(now):
    assert _check(now) == "quiet"


def test_quiet_edges_allowed():
    assert _check(t(8, 0)) is None
    assert _check(t(22, 29)) is None


def test_busy_event_in_progress_suppresses():
    assert _check(t(10, 0), busy=True) == "busy"


def test_daily_cap_weekday_10():
    pings = [t(8, 0) + timedelta(minutes=40 * i) for i in range(10)]   # 08:00 … 14:00
    assert _check(t(15, 0), pings=pings) == "daily_cap"
    assert _check(t(15, 0), pings=pings[:9]) is None


def test_daily_cap_weekend_4():
    pings = [t(9, 0, day=28) + timedelta(minutes=40 * i) for i in range(4)]
    assert _check(t(13, 0, day=28), pings=pings) == "daily_cap"
    assert _check(t(13, 0, day=28), pings=pings[:3]) is None


def test_hourly_cap_2_per_60_min():
    assert _check(t(10, 0), pings=[t(9, 10), t(9, 35)]) == "hourly_cap"
    assert _check(t(10, 11), pings=[t(9, 10), t(9, 35)]) is None   # 09:10 left the 60-min window


def test_min_spacing_20_min():
    assert _check(t(10, 0), pings=[t(9, 45)]) == "spacing"
    assert _check(t(10, 5), pings=[t(9, 45)]) is None


def test_backoff_half_of_remaining_and_40_min_apart():
    from ruby.dayplan import cadence
    assert cadence.backoff_budget(t(12, 0), pings=[t(9, 0), t(10, 0)], caps=dict(cadence.DEFAULT_CAPS)) == 4
    at = t(12, 0)
    # 25 min after the last ping: fine normally, too close under back-off
    assert _check(t(12, 25), pings=[t(12, 0)], backoff_at=at, backoff_budget=4) == "backoff_spacing"
    assert _check(t(12, 40), pings=[t(12, 0)], backoff_at=at, backoff_budget=4) is None
    four_after = [t(12, 40), t(13, 20), t(14, 0), t(14, 40)]
    assert _check(t(15, 30), pings=four_after, backoff_at=at, backoff_budget=4) == "backoff_cap"


def test_caps_may_tighten_never_loosen():
    from ruby.dayplan import driver
    assert driver.parse_config({"caps": {"weekday": 6}})["caps"]["weekday"] == 6
    for bad in ({"weekday": 11}, {"weekend": 5}, {"per_hour": 3}, {"min_spacing_min": 10},
                {"backoff_after_ignored": 0}):
        with pytest.raises(driver.ConfigError):
            driver.parse_config({"caps": bad})
