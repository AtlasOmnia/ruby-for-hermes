"""Issue #3: a line about a mail may say that the money in it does not cover the bills due that day.

``am_dates.due_conflict`` read "$75 short of the $285 total due today" as a due day of the bank's mail, which has none, and the
brief sent "An email needs a look." instead. Now that day passes, but only when the bills shown beside the mail really are due
then and the line's count or total is theirs. Invented records; Mon 23 Nov 2026, New York."""
from __future__ import annotations

import pytest

from conftest import et
from judge_helpers import bill, mail, task
from rhythm_helpers import Routed, rdoc, run, setup
from ruby import am_dates
from send_helpers import FakeTelegram

NOW = et(2026, 11, 23, 8, 0)


def owed(ref, day, payee, amount, **kw):
    return {**bill(ref, day, payee=payee, **kw), "amount": amount}


BANK = mail(1, "Balance alert: $210 left in your account", needs_reply=False)
TRIP = mail(2, "School trip money", needs_reply=False)
POWER, WATER = owed("elec", "2026-11-23", "Electricity", 190.0), owed("water", "2026-11-23", "Water", 95.0)
PHONE = owed("phone", "2026-11-24", "Phone", 30.0)
BOOKS = task(1, "2026-11-23", title="Return the library books")
ALL = [BANK, TRIP, POWER, WATER, PHONE, BOOKS]
SHORT = "The Balance alert email shows $210 left in your account, which is $75 short of the $285.0 total due today."


def conflict(text, item=BANK, others=ALL):
    return am_dates.due_conflict(text, [item], NOW, others)


@pytest.mark.parametrize("line", [
    SHORT,
    "You have $210 left, not enough for the two bills due today.",
    "A balance alert shows $210.0 left in your account, which is insufficient to cover both bills due today.",
    "Your account holds $210, which won\u2019t cover the $285 in bills due today.",
    "There is $210 in the account, $75 short of the $285 due today.",
    "The balance of $210 is less than the $285.00 total due on Monday.",
    "The $210 left is not enough to cover all bills due today.",
    "With $210 in the account, you can't cover both of the bills due November 23.",
])
def test_the_day_the_bills_are_due_is_no_due_day_of_the_mail(line):
    assert conflict(line) is None


@pytest.mark.parametrize("line", [
    # the day is not the bills' day
    "You have $210 left, not enough for the two bills due tomorrow.",
    "You have $210 left, which is $75 short of the $285 total due Friday.",
    "The $210 left will not cover both bills due yesterday.",
    "You have $210 left, not enough for the two bills overdue today.",
    # the count, the total or the gap is not theirs
    "You have $210 left, not enough for the three bills due today.",
    "You have $210 left, which is $85 short of the $295 total due today.",
    "You have $210 left, which is $105 short of the $315 total due today.",
    "You have $210 left, which is less than the $315 total due today.",
    "You have $210 left, which is $60 short of the $285 total due today.",
    "You have $310 left, which is less than the $285 total due today.",
    # the mail's own matter is given the day
    "The trip money of $285 is due today.", "The $285 trip total is due today.", "The $210 alert is due today.",
    "The trip money is part of the $285 total due today.", "The $210 and the two bills are due today.",
    "The $210 fee is due the same day, and it is not enough for the two bills due today.",
    "The $210 is owed as well, and that is $75 short of the $285 total due today.",
    "You have $210 left, not enough for the two bills due today, the last day for the trip money.",
    "You have $210 left, not enough for the two bills due today. The trip money is too.",
    "You have $210 left, not enough for the two bills due today and the trip money.",
    "You have $210 left, not enough for the trip money due today.",
    "You have $210 left, not enough for the two letters due today.",
    "You have $210 left, not enough for the $285 trip total due today.",
    "Reply by tomorrow: $210 is not enough for the two bills due today.",
    "The trip money is due Friday; $210 is not enough for the two bills due today.",
])
def test_every_other_due_day_is_still_caught(line):
    assert conflict(line) is not None


def test_only_bills_shown_beside_the_line_count():
    assert conflict(SHORT, others=[BANK, BOOKS]) is BANK
    assert conflict(SHORT, others=[BANK, POWER, BOOKS]) is BANK
    assert conflict(SHORT, others=[BANK, POWER, {**WATER, "next_due": "2026-11-24"}]) is BANK
    assert conflict(SHORT, others=[BANK, POWER, owed("water", "2026-11-23", "Water", 95.0, eligible=False)]) is BANK
    assert conflict(SHORT, others=[BANK, POWER, {**WATER, "amount": None}]) is BANK


def test_a_dated_item_is_judged_as_before():
    late = task(9, "2026-11-25", title="Sort the account")
    assert conflict("You have $210 left, not enough for the two bills due today.", late) is late


def test_the_brief_sends_the_point(data_dir):
    setup(data_dir)
    tg = FakeTelegram()
    run(NOW, {"mail": [BANK], "bills": [POWER, WATER]}, Routed(rhythm_docs=[rdoc("brief", [(BANK["ref"], SHORT)])]), tg)
    assert f"\u2022 {SHORT}" in tg.texts()[0] and "needs a look" not in tg.texts()[0]
