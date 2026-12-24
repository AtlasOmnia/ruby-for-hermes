"""A message may say when the person brought something up ("you mentioned it two weeks ago"), and only then (issue #36).

``am_dates.due_conflict`` read "two weeks ago" as a due day. Now the day passes when the line says the person said,
mentioned, asked or wanted it, and it is the day of the item's own ``said_at``. Invented items; Tue 24 Nov 2026, New York.
"""
import json
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import bill, decision, task
from rhythm_helpers import Routed, rdoc, run, setup
from ruby import am_dates, store
from send_helpers import FakeTelegram

NOW = et(2026, 11, 24, 9, 0)


def scan(text, said, due=None, n=1):
    said = store.iso(said)
    return {"lane": "personal", "source": "session_scan", "ref": f"scan:{n}", "fetched_at": said, "candidate_id": n,
            "kind": "want", "text": text, "due": due, "local_only": False, "said_at": said}


PLUMBER = scan("Book the plumber.", et(2026, 11, 10, 21, 30))                             # already the 11th in UTC
PERMIT = scan("Renew the parking permit.", et(2026, 11, 17, 13, 0), "2026-11-27", 2)      # due Friday
PROJECTOR = scan("Return the projector.", et(2026, 11, 24, 8, 0), "2026-11-25", 3)        # said today, due tomorrow
KEY = scan("Ask Dana about the spare key.", et(2026, 11, 23, 12, 0), n=4)
INK = task("ink", "2026-11-26", title="Order the printer ink")
WATER = bill("water", "2026-11-30")
ALL = [PLUMBER, PERMIT, PROJECTOR, KEY, INK, WATER]


def conflict(text, item, now=NOW, **kw):
    return am_dates.due_conflict(text, [item], now, ALL, **kw)


@pytest.mark.parametrize("item,line", [
    (PLUMBER, "You mentioned it two weeks ago."), (PLUMBER, "You mentioned the plumber 14 days ago; a short call could settle it."),
    (PLUMBER, "You mentioned booking the plumber two weeks ago. Still want to?"),
    (PLUMBER, "Two weeks ago you wanted to book the plumber. Is that still open?"),
    (PLUMBER, "Two weeks ago you said you\u2019d like to book the plumber."),
    (PLUMBER, "You said two weeks ago that you want to book the plumber."),
    (PLUMBER, "The plumber you mentioned two weeks ago is still not booked."),
    (PLUMBER, "You brought it up on 10 November, two weeks ago."), (PLUMBER, "You asked about a plumber two weeks ago."),
    (KEY, "You asked about the spare key one day ago."),
    (PERMIT, "You mentioned the parking permit a week ago, and it's due Friday."),
    (PERMIT, "You mentioned a week ago that it's due Friday."),
    (PERMIT, "On 17 November you said you want to renew the parking permit."),
    (PERMIT, "Last Tuesday you wanted to renew the parking permit."),
    (PLUMBER, "You mentioned it two weeks ago, and the printer ink is due Thursday."),
])
def test_the_day_an_item_was_said_is_no_due_day(item, line):
    assert conflict(line, item) is None


@pytest.mark.parametrize("item,line", [
    # not the day it was said
    (PLUMBER, "You mentioned it three weeks ago."), (PLUMBER, "You mentioned the plumber 13 days ago."),
    (PLUMBER, "Three weeks ago you wanted to book the plumber."), (PLUMBER, "You mentioned the plumber on 11 November."),
    (PLUMBER, "You mentioned it on 10 November, a week ago."), (KEY, "You mentioned it two days ago."),
    # the right day, given as the day it was due
    (PLUMBER, "The plumber was due two weeks ago."), (PLUMBER, "You said it was due two weeks ago."),
    (PLUMBER, "You wanted the plumber booked by 10 November."), (PLUMBER, "You mentioned a deadline two weeks ago."),
    (PLUMBER, "The deadline you mentioned was two weeks ago."), (PLUMBER, "You wanted it done two weeks ago."),
    (PLUMBER, "You mentioned it two weeks ago, and that was the deadline."),
    (PLUMBER, "You mentioned it two weeks ago. That was the last day for it."),
    (PLUMBER, "You mentioned it two weeks ago, which is when it had to be done."),
    (PLUMBER, "Two weeks ago you said it was due then."), (PLUMBER, "It slipped: you wanted to book the plumber two weeks ago."),
    (PLUMBER, "You said the plumber had to be booked two weeks ago."), (PLUMBER, "Book the plumber was two weeks ago."),
    # somebody else, or something else
    (PLUMBER, "Sam mentioned the plumber two weeks ago."), (PLUMBER, "You mentioned the spare key two weeks ago."),
    (INK, "You mentioned the printer ink two weeks ago."),      # no day on record
    # a wrong due day beside a right said day
    (PLUMBER, "You mentioned it two weeks ago. It's due today."), (PLUMBER, "You mentioned it two weeks ago, so book it by Friday."),
    (PLUMBER, "You mentioned it two weeks ago and it's overdue."), (PERMIT, "You mentioned a week ago that it's due Thursday."),
    (PERMIT, "You wanted to renew the parking permit a week ago; it's due tomorrow."),
    (PLUMBER, "You mentioned it two weeks ago, and the printer ink is due tomorrow."),
    # said today, due tomorrow: "today" is when to do it
    (PROJECTOR, "You wanted to return the projector today."), (PROJECTOR, "You said you'd return the projector today."),
    (KEY, "You said you'd ask Dana about the spare key 2 days ago."), (PERMIT, "You said you'd renew the parking permit on 17 November."),
    (PROJECTOR, "Today you wanted to return the projector."), (PROJECTOR, "You asked for it today."),
])
def test_any_other_day_is_still_a_conflict(item, line):
    assert conflict(line, item) is not None


def test_the_day_said_is_the_persons_day():
    line = "You mentioned it 13 days ago."      # 11 November: the UTC day
    assert conflict(line, PLUMBER) is PLUMBER and conflict("You mentioned it 14 days ago.", PLUMBER) is None


def test_only_the_very_day_passes():
    """Every distance against every day of saying, across the end of daylight saving time and a month."""
    for back in range(1, 31):
        item = scan("Book the plumber.", NOW - timedelta(days=back))
        for n in range(1, 31):
            said = [f"You mentioned it {n} days ago.", f"{n} days ago you wanted to book the plumber."]
            said += [f"You asked about the plumber {n // 7} weeks ago."] if n % 7 == 0 else []
            for line in said:
                assert (conflict(line, item) is None) is (n == back), (line, back)


@pytest.mark.parametrize("line", [
    "You mentioned the plumber two weeks ago, the return day.", "You mentioned the plumber two weeks ago. Time ran out.",
    "You mentioned the plumber two weeks ago, but the slot closed.", "You mentioned the plumber two weeks ago; the cover stops today.",
    "You wanted Sam to have the plumber two weeks ago.", "You said the plumber was fine two weeks ago.",
    "You mentioned the plumber cracked two weeks ago.", "You mentioned Sam wanted the plumber two weeks ago.",
    "Two weeks ago you mentioned today for the plumber.", "You said two weeks ago \u00a6 for the plumber.",
    "You mentioned the plumber coming two weeks ago.", "You mentioned the plumber two weeks ago, his return slot.",
    "You asked the plumber two weeks ago.", "You mentioned two weeks ago as the day for the plumber.",
])
def test_what_code_does_not_understand_stays_a_conflict(line):
    assert conflict(line, PLUMBER) is PLUMBER


def test_somebody_elses_wish_is_no_saying():
    assert conflict("You mentioned Dana wanted the spare key one day ago.", KEY) is KEY


def test_the_closing_line_has_the_same_rule():
    def plan(text, *slid):
        return am_dates.due_conflict(text, list(slid), NOW, ALL, plan=True)
    assert plan("Renew the parking permit; you mentioned it a week ago.", PERMIT) is None
    assert plan("Renew the parking permit; you mentioned it two weeks ago.", PERMIT) is PERMIT
    assert plan("Renew the parking permit; it was due a week ago.", PERMIT) is PERMIT


def _stored(data):
    conn = store.open_store(data)
    conn.execute("INSERT INTO candidates(item_ref, lane, source, status, kind, text, created_at, payload, confidence, "
                 "source_profile, session_ref, message_ref) VALUES ('scan:1','personal','session_scan','open','commitment',"
                 "'Book the plumber',?,?,0.7,'default','s1','m1')",
                 (store.iso(NOW - timedelta(days=13)), json.dumps({"said_at": PLUMBER["said_at"]})))
    conn.close()


@pytest.mark.parametrize("line,kept", [("You mentioned the plumber two weeks ago.", True),
                                       ("You mentioned the plumber three weeks ago.", False),
                                       ("The plumber was due two weeks ago.", False)])
def test_through_the_brief(data_dir, line, kept):
    setup(data_dir)
    _stored(data_dir)
    tg = FakeTelegram()
    run(et(2026, 11, 24, 8, 0), {}, Routed(rhythm_docs=[rdoc("brief", [("scan:1", line)])]), tg)
    assert (line in "\n".join(tg.texts())) is kept and "lumber" in tg.texts()[0]


@pytest.mark.parametrize("line,kept", [("You mentioned the plumber two weeks ago.", True),
                                       ("You mentioned the plumber three weeks ago.", False),
                                       ("The plumber was due two weeks ago.", False)])
def test_through_an_ordinary_check_in(data_dir, line, kept):
    setup(data_dir, rhythm_mode=None)
    _stored(data_dir)
    tg = FakeTelegram()
    run(NOW, {}, Routed([decision("offer", "scan:1", line)]), tg)
    assert (line in "\n".join(tg.texts())) is kept
