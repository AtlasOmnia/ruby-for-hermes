from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from ruby.hotel_watch import Rate, compare

NOW = datetime(2027, 1, 4, 15, tzinfo=timezone.utc)
LIMIT = NOW + timedelta(days=2)
BOOKED = Rate("inn", date(2027, 1, 9), date(2027, 1, 12), 4, "2 queens", "breakfast",
              "USD", 90000, True, LIMIT, "confirmation")
OFFER = replace(BOOKED, total_minor=71400, source="quote")


def check(offer=OFFER, **changes):
    args = dict(now=NOW, checked_at=NOW, valid_until=NOW + timedelta(minutes=15),
                handled=False, minimum_minor=18600)
    return compare(BOOKED, offer, **(args | changes))


def test_comparable_inclusive_threshold_and_evidence():
    result = check()
    assert result.savings_minor == 18600
    assert result.currency == "USD"
    assert result.decide_by == NOW + timedelta(minutes=15)
    assert result.sources == ("confirmation", "quote")
    assert check(valid_until=LIMIT + timedelta(days=1)).decide_by == LIMIT


@pytest.mark.parametrize("changes", [
    dict(property_id="other"), dict(arrive=date(2027, 1, 8)), dict(depart=date(2027, 1, 13)),
    dict(guests=3), dict(beds="1 king"), dict(terms="room only"), dict(currency="EUR"),
    dict(total_minor=71401), dict(total_minor=90000), dict(total_minor=True), dict(total_minor=-1),
    dict(all_in=False), dict(all_in="true"), dict(cancel_by=None), dict(cancel_by=LIMIT.replace(tzinfo=None)),
    dict(cancel_by=LIMIT-timedelta(seconds=1)), dict(source=" "), dict(source="confirmation"),
])
def test_ineligible_offer(changes):
    assert check(replace(OFFER, **changes)) is None


@pytest.mark.parametrize("changes", [
    dict(handled=True), dict(handled=None), dict(valid_until=NOW), dict(checked_at=NOW+timedelta(seconds=1)),
    dict(checked_at=NOW-timedelta(hours=1)), dict(now=NOW.replace(tzinfo=None)),
    dict(minimum_minor=False), dict(minimum_minor=-1), dict(now=LIMIT, checked_at=LIMIT, valid_until=LIMIT+timedelta(hours=1)),
])
def test_do_not_interrupt(changes):
    assert check(**changes) is None


def test_equal_unknowns_do_not_make_equivalent_terms():
    for bad in [dict(terms=""), dict(guests=0), dict(arrive=BOOKED.depart), dict(all_in=False)]:
        assert compare(replace(BOOKED, **bad), replace(OFFER, **bad), now=NOW, checked_at=NOW,
                       valid_until=LIMIT, handled=False, minimum_minor=1) is None


def test_past_stay_with_contradictory_future_cancellation():
    past = dict(arrive=date(2026, 1, 1), depart=date(2026, 1, 2))
    assert compare(replace(BOOKED, **past), replace(OFFER, **past), now=NOW, checked_at=NOW,
                   valid_until=LIMIT, handled=False, minimum_minor=1) is None


def test_freshness_cutoff_and_zero_savings():
    assert check(checked_at=NOW-timedelta(minutes=15)) is None
    assert check(replace(OFFER, total_minor=BOOKED.total_minor), minimum_minor=0) is None
