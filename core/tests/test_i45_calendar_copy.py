"""A queued calendar request is not a verified calendar write."""
import pytest
from ruby.dayplan import driver


@pytest.mark.parametrize("key", ["accepted", "accepted_partial", "late_partial"])
def test_calendar_confirmation_reports_requests_not_writes(key):
    text = driver.GO_CONFIRM[key].format(n=2)
    assert "requested" in text.lower()
    assert "not confirmed" in text.lower()
    assert "Putting" not in text


def test_no_calendar_and_zero_requests_stay_explicit():
    assert "No calendar is set up" in driver.GO_CONFIRM["accepted_no_calendar"]
    assert "no blocks could be requested" in driver.GO_CONFIRM["accepted_none"]
