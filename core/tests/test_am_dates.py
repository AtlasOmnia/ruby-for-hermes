"""Synthetic calendar contradictions in generated prose only."""
from datetime import datetime

import pytest

from conftest import et
from rhythm_helpers import Routed, decision, rdoc, run, setup, task
from send_helpers import FakeTelegram


@pytest.mark.parametrize("raw,expected", [
    ("Monday, December 16th at noon", "Wednesday, December 16th at noon"),
    ("Tue. Dec. 18; MON (Jan 1)", "Fri. Dec. 18; FRI (Jan 1)"),
    ("Due Jan 1 (Monday).", "Due Jan 1 (Friday)."),
    ("Friday 2024-02-29", "Thursday 2024-02-29"),
    ("Sunday, Feb 29, 2024", "Thursday, Feb 29, 2024"),
    ("By Monday, Dec 18 — keep Monday’s deadline in mind.",
     "By Friday, Dec 18 — keep Friday’s deadline in mind."),
    ("Call Monday. Due Monday, Dec 18. Monday is rehearsal.",
     "Call Monday. Due Friday, Dec 18. Monday is rehearsal."),
    ("Monday Feb 29; Monday, April 31; Monday 2026-13-11; Monday Feb 29, 2025",
     "Monday Feb 29; Monday, April 31; Monday 2026-13-11; Monday Feb 29, 2025"),
    ("Monday, May 123; Mondays; May 5; Monday at 8; Monday, May 30thAnniversary",
     "Monday, May 123; Mondays; May 5; Monday at 8; Monday, May 30thAnniversary"),
])
def test_calendar_pairs(raw, expected):
    from ruby.am_dates import correct
    now = et(2026, 12, 16, 8, 0)
    assert correct(raw, now) == expected
    assert correct(expected, now) == expected


@pytest.mark.parametrize("other", ["Payroll has a Monday deadline.", "Payroll has a Monday cutoff.",
                                   "Note the payroll Monday due date.", "Call payroll. Finish it by Monday.",
                                   "File the library fees and pay payroll by Monday."])
def test_unrelated_deadlines_are_not_rewritten(other):
    from ruby.am_dates import correct, suggestion
    now = et(2026, 12, 16, 8, 0)
    line = "Library renewal due Monday, Dec 18."
    assert correct(line + " " + other, now) == line.replace("Monday", "Friday") + " " + other
    assert suggestion(other, now, [line]) == other


@pytest.mark.parametrize("anchor,other", [
    ("Send the library renewal form Monday, Dec 18.", "Send the gym renewal form by Monday."),
    ("Library card renewal due Monday, Dec 18.", "Finish the gym card renewal before Monday."),
    ("North office lease renewal due Monday, Dec 18.", "South office lease renewal due Monday."),
    ("Submit the Q1 expense report Monday, Dec 18.", "Submit the Q2 expense report by Monday."),
    ("Library renewal form due Monday, Dec 18.", "Send the renewal form by Monday."),
    ("Send the renewal form Monday, Dec 18.", "Sign the renewal form by Monday."),
    ("Library renewal form due Monday, Dec 18.", "Note the gym renewal form Monday deadline."),
])
@pytest.mark.parametrize("separate", [False, True])
def test_similar_tasks_do_not_share_weekdays(anchor, other, separate):
    from ruby.am_dates import correct, suggestion
    now = et(2026, 12, 16, 8, 0)
    if separate:
        assert suggestion(other, now, [anchor]) == other
    else:
        assert correct(anchor + " " + other, now) == anchor.replace("Monday", "Friday") + " " + other


@pytest.mark.parametrize("anchor,echo", [
    ("Send the library renewal form Monday, Dec 18.", "Send the library renewal form by Monday."),
    ("Library renewal is due Monday, Dec 18.", "Finish the library renewal before Monday."),
    ("Library renewal due Monday, Dec 18.", "Note the library renewal Monday deadline."),
    ("Library renewal due Monday, Dec 18.", "Remember Monday’s cutoff."),
    ("Library renewal due Monday, Dec 18.", "Complete it by Monday."),
])
def test_explicit_echoes_keep_the_correction(anchor, echo):
    from ruby.am_dates import correct, suggestion
    now = et(2026, 12, 16, 8, 0)
    assert suggestion(echo, now, [anchor]) == echo.replace("Monday", "Friday")
    assert correct(anchor + " " + echo, now) == (anchor + " " + echo).replace("Monday", "Friday")


def test_previous_december():
    from ruby.am_dates import correct
    assert correct("Sunday Dec 31", et(2027, 1, 2, 8, 0)) == "Thursday Dec 31"


def test_brief_wrap_and_linked_suggestion(data_dir):
    setup(data_dir)
    records = {"todoist": [task(1, "2026-11-23", title="Library card renewal")]}
    r = Routed(rhythm_docs=[
        rdoc("brief", [("todoist:1", "Library card renewal: Friday, November 23.")]),
        rdoc("wrap", [("todoist:1", "Library card renewal due Friday, Nov 23.")],
             suggestion="Finish the library card renewal by Friday. Keep Friday lunch free.")])
    tg = FakeTelegram()
    run(et(2026, 11, 23, 8, 0), records, r, tg)
    run(et(2026, 11, 23, 14, 30), records, r, tg)
    assert "Monday, November 23" in tg.texts()[0]
    assert "Monday, Nov 23" in tg.texts()[1]
    assert "Finish the library card renewal by Monday. Keep Friday lunch free." in tg.texts()[1]


def test_generated_offer(data_dir):
    setup(data_dir, rhythm_mode=None)
    r = Routed(interrupt=[decision("offer", "todoist:1", "Renew your card by Friday, Nov 23.")])
    tg = FakeTelegram()
    run(datetime.fromisoformat("2026-11-23T14:00:00+00:00"),
        {"todoist": [task(1, "2026-11-23", title="Renew library card")]}, r, tg)
    assert "Renew your card by Monday, Nov 23." in tg.texts()[0]


def test_suggestion_links_only_matching_deadline():
    from ruby.am_dates import suggestion
    now = et(2026, 12, 16, 8, 0)
    line = "Library renewal is due Monday, Dec 18. Finish it by Monday. Call Monday."
    assert suggestion(line, now, []) == (
        "Library renewal is due Friday, Dec 18. Finish it by Friday. Call Monday.")
    anchor = "Library renewal due Monday, Dec 18."
    for unrelated in ("Visit Monday.", "Call the bank by Monday.", "File it by Monday, Dec 21.",
                      "Monday lunch is confirmed.", "Send this invoice by Monday."):
        assert suggestion(unrelated, now, [anchor]) == unrelated
    assert suggestion("Do it by Monday.", now, [anchor, "Another bill."]) == "Do it by Monday."


def test_ambiguous_and_invalid_dates_do_not_propagate():
    from ruby.am_dates import correct
    raw = "Monday, Dec 18 and Monday, Dec 21. Finish it by Monday."
    assert correct(raw, et(2026, 12, 16, 8, 0)) == raw.replace("Monday", "Friday", 1)
    invalid = "Monday, Feb 29, 2025. Finish it by Monday."
    assert correct(invalid, et(2026, 12, 16, 8, 0)) == invalid