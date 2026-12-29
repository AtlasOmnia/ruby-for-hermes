"""Goal help, lane B: one plain fact about a goal, worked out overnight (``ruby.goal_fact``).

The model states its working; code checks every operand, does every sum again and writes the line. Here: a keep and a
drop for each rule of that check, the line code writes, the record built from his own ``told`` lines only, and the
night (off by default, HOLD, three goals a night, one open fact, nothing again until the record changes, a cut-off
reply is silence), then what he sees and answers. Every goal, line and reply is invented; the router is a stand-in or
a real ``ruby.router.Router`` over an in-process transport.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from zoneinfo import ZoneInfo

import pytest

from conftest import et
from judge_helpers import MODEL
from router_helpers import FakeClock, completion_doc, models_doc, slots_doc
from ruby import goal_fact as gf
from ruby import goals, router, store

MADE = et(2027, 1, 2, 10, 0)                 # when the goals were typed
NIGHT, FIRE = "2027-01-03", et(2027, 1, 4, 0, 30)
MORNING = et(2027, 1, 4, 9, 0)
TODAY = date(2027, 1, 4)
TITLE, TARGET = "Buy the second-hand scooter for 840 pounds", "2027-03-20"
SAVED, WEEKLY = "I have 360 pounds saved.", "I add 40 pounds every Friday, starting on Friday 8 January 2027."
RECORD = {1: TITLE, 2: "by " + TARGET, 3: SAVED, 4: WEEKLY}
LOOK, WORK = "ruby_goal_look_around", "ruby_goal_working"
TEXT = ("From your own numbers: saved by the date = £800 (360 + 11 x 40; 11 Fridays from 8 January 2027 to "
        "20 March 2027); short of the price = £40 (840 - 800).")


# ---------------------------------------------------------------- helpers

def step(what, expr, result, unit="", approx=False):
    return dict(what=what, expr=expr, result=result, unit=unit, approx=approx)


STEPS = [step("saved by the date", "360 + fridays(D2, D1) * 40", 800, "£"),
         step("short of the price", "840 - s1", 40, "£")]


def looked(*items):
    return {"items": [dict(noticed=noticed, lines=list(lines), can_do="work it out", protects="the scooter", kind=kind)
                      for kind, lines, noticed in items]}


FOUND = looked(("problem", [1, 3, 4], "The savings land 40 pounds short of the price."))


def check(steps, record=RECORD, today=TODAY):
    """Code's check of a working and the line it writes: (text, dated) when it holds, else the reason."""
    done, dated, why = gf.verify(steps, *gf._material(record), today)
    return why if why else (gf.write(done), dated)


class Script:
    """A stand-in router. ``answers`` maps a request's schema name to a reply, or to a list used in order (the last
    one repeats). A reply is the parsed answer, or a ``RouterResult`` to return as it is."""

    def __init__(self, answers=None, *, tokens_out=200, max_tokens=8192, before=None):
        self.cfg = {"max_tokens": max_tokens}
        self.answers = {LOOK: FOUND, WORK: {"steps": STEPS}, **(answers or {})}
        self.tokens_out, self.before, self.calls = tokens_out, before, []

    def complete(self, messages, schema, schema_name="ruby", deadline_s=0.0, **kw):
        self.calls.append(dict(name=schema_name, messages=messages, schema=schema, kw=kw))
        if self.before:
            self.before(schema_name)
        answer = self.answers[schema_name]
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, router.RouterResult):
            return answer
        return router.RouterResult("ok", data=answer, tokens_out=self.tokens_out)

    @property
    def names(self):
        return [c["name"] for c in self.calls]


def ctx(data, now=MADE):
    return goals.Ctx(conn=store.open_existing(data), data=data, now=now, actor="controls", writable=True,
                     tz=ZoneInfo("America/New_York"))


def add_goal(data, title=TITLE, target=TARGET, lines=(SAVED, WEEKLY), now=MADE):
    c = ctx(data, now)
    try:
        slug = goals.create(c, title=title, category="finance", target=target)["goal"]["slug"]
        for text in lines:
            goals.progress(c, [slug], text=text, provenance="told")
        return slug
    finally:
        c.conn.close()


def say(data, slug, text, *, provenance="told", now=MADE):
    c = ctx(data, now)
    try:
        goals.progress(c, [slug], text=text, provenance=provenance)
    finally:
        c.conn.close()


def switch(data, **on):
    (data / "controls").mkdir(exist_ok=True)
    (data / "controls" / "goals.json").write_text(json.dumps({"schema": "ruby-goals/v1", "mode": "on"}))
    if on:
        (data / "controls" / "goal_help.json").write_text(json.dumps(
            {"schema": "ruby-goal-help/v1", **{k: "on" if v else "off" for k, v in on.items()}}))


@pytest.fixture
def ws(data_dir):
    store.open_store(data_dir).close()
    switch(data_dir, fact=True)
    return data_dir


def rows(data):
    conn = sqlite3.connect(data / "ruby.db")
    conn.row_factory = sqlite3.Row
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'goal_facts'").fetchone() is None:
            return None
        return [dict(r) for r in conn.execute("SELECT * FROM goal_facts ORDER BY id")]
    finally:
        conn.close()


def forget(data):
    conn = store.open_existing(data)
    conn.execute("DELETE FROM goal_facts")
    conn.close()


def night(data, script, n=0):
    """The n-th night after the first: the same hour, one day on."""
    day = date.fromisoformat(NIGHT) + timedelta(days=n)
    return gf.run_night(data, now=FIRE + timedelta(days=n), night=day.isoformat(), router=script)


# ---------------------------------------------------------------- code's check of the working, rule by rule

def test_a_working_that_holds_becomes_the_line_code_writes():
    assert check(STEPS) == (TEXT, False)
    assert check([step("left to save", "840 - 360", 480, "pounds")]) == (
        "From your own numbers: left to save = 480 pounds (840 - 360).", False)


def test_the_result_must_be_what_the_sum_gives():
    assert check([step("left to save", "840 - 360", 470)]) == "result"
    assert check([step("left to save", "840 - 360", 480.4, approx=True)]) == "result"
    assert check([step("weeks of saving", "(840 - 360) / 40", 12)]) == (
        "From your own numbers: weeks of saving = 12 ((840 - 360) / 40).", False)
    part = step("price over savings", "840 / 360", 2.33, approx=True)
    assert check([part]) == ("From your own numbers: price over savings = about 2.33 (840 / 360).", False)
    assert check([dict(part, approx=False)]) == "result"               # rounded, and it does not say so
    assert check([dict(part, result=2.3)])[0] == "From your own numbers: price over savings = about 2.3 (840 / 360)."
    assert check([dict(part, result=2.4)]) == "result"                 # "about" is ordinary rounding, no more
    assert check([step("left to save", "360 - 840", -480)]) == "not_positive"
    assert check([step("left to save", "840 / (360 - 360)", 1)]) == "expr"


def test_every_number_must_be_his_or_a_listed_constant():
    assert check([step("saved by the date", "360 + 11 * 40", 800)]) == "operand"        # he never wrote 11
    assert check([step("saved in a year", "40 * 52", 2080, "£")])[0] == (
        "From your own numbers: saved in a year = £2,080 (40 x 52).")
    assert check([step("saved in a month", "40 * 30 / 7", 171, approx=True)]) == "operand"   # 30 is not a constant
    assert check([step("left to save", "840 - 361", 479)]) == "operand"
    assert check([step("years away", "2027 - 8", 2019)]) == "operand"   # a number that is only part of a date
    assert gf.CONSTANTS == (7, 12, 52, 60, 24, 100, 1000, 365)
    his = {**RECORD, 3: "I have two jars with 180 pounds in each."}     # a number he wrote as a word is his
    assert check([step("saved in the jars", "2 * 180", 360), step("left to save", "840 - s1", 480)], his)[1] is False
    assert check([step("left to save", "1,840 - 360", 1480)], {**RECORD, 1: "Buy the scooter for 1,840 pounds"})[0] == (
        "From your own numbers: left to save = 1,480 (1,840 - 360).")


def test_only_sums_steps_and_date_functions_are_read():
    for expr in ("840 ** 2", "-360 + 840", "max(840, 360)", "__import__('os').getpid()", "840 if 360 else 40",
                 "840 - x", "days(2027-01-08, D1)", "days(D1)", "days(D1, 40)", "840 -", "", "840; 360", "s1.real",
                 "840 - 360 " * 30):
        assert check([step("left to save", expr, 480)]) == "expr", expr
    assert check([step("left to save", "840 - s1", 480)]) == "step"     # no earlier step
    assert check([step("left to save", "840 - 360", 480), step("left after that", "s1 - s2", 1)]) == "step"
    assert check([step("days to the date", "days(D1, D9)", 71)]) == "date"
    assert check([step("days to the date", "days(D1, D1)", 1)]) == "date"
    signs = [step("left to save", "840 \u2212 360", 480), step("left in each hundred", "s1 \u00f7 840 \u00d7 100", 57, "", True)]
    assert check(signs)[0].endswith("; left in each hundred = about 57 (480 / 840 x 100).")


def test_days_weeks_and_weekdays_are_counted_by_code_on_dates_he_wrote():
    assert gf._count("fridays", date(2027, 1, 8), date(2027, 3, 19)) == (11, "Friday")       # both ends included
    assert gf._count("fridays", date(2027, 1, 9), date(2027, 3, 18)) == (9, "Friday")
    assert gf._count("saturdays", date(2027, 1, 8), date(2027, 3, 20)) == (11, "Saturday")
    assert gf._count("mondays", date(2027, 1, 5), date(2027, 1, 10)) == (0, "Monday")
    assert gf._count("days", date(2027, 1, 4), date(2027, 3, 20)) == (75, "day")
    assert gf._count("weeks", date(2027, 1, 4), date(2027, 3, 20)) == (10, "whole week")
    assert check([step("saved by the date", "360 + fridays(D2, D1) * 40", 760, "£")]) == "result"    # it counted 10
    assert check([step("Fridays to the date", "fridays(D1, D2)", 11)]) == (
        "From your own numbers: Fridays to the date = 11 (11 Fridays from 8 January 2027 to 20 March 2027).", False)
    assert check([step("days to the date", "days(today, D1)", 75, "days"),
                  step("a day", "(840 - 360) / s1", 6.4, "£")]) == (
        "From your own numbers: days to the date = 75 (75 days from 4 January 2027 to 20 March 2027); "
        "a day = £6.40 ((840 - 360) / 75).", True)             # "today" is written as its date, and it is noted
    assert check([step("weeks to the date", "weeks(TODAY, d1)", 10, "weeks"),
                  step("a week", "(840 - 360) / weeks(today, D1)", 48, "£")]) == (
        "From your own numbers: weeks to the date = 10 (10 whole weeks from 4 January 2027 to 20 March 2027); "
        "a week = £48 ((840 - 360) / 10).", True)                      # the count is said in words once


BOOKS = {1: "Read 36 books by 14 November", 2: "Read 36 books by 14 November", 3: "I have read 9 of them so far.",
         4: "The library card runs out on 5 December."}


def test_a_date_without_a_year_is_never_counted_from_or_to():
    """Nobody can say which year "5 December" means: the one just gone or the one to come. Code does not choose and
    the model may not, so such a date gets no name, in the title or anywhere else."""
    assert [d for d, _, _ in gf.dates("due March 3rd, 2027 or 2027-03-04 or 5 March 2027")] == [
        date(2027, 3, 3), date(2027, 3, 4), date(2027, 3, 5)]
    text = "by 30 September, not Sept 3rd or 28 Dec; may 5 times, March 2027, 31 Feb, 29 Feb"
    assert gf.dates(text) == [] and [text[a:b] for a, b in gf.undated(text)] == ["30 September", "Sept 3rd", "28 Dec", "29 Feb"]
    assert gf.undated("on 5 March 2027 and March 6, 2027") == []                       # written with a year: dated
    today = date(2026, 12, 28)
    held, operands, names, _ = gf._material(BOOKS)
    assert names == {} and operands == {36.0, 9.0} and held == {36.0, 14.0, 9.0, 5.0}
    # drop: nothing is counted to either date, and the day of such a date is no figure for a sum
    assert check([step("weeks to the date", "weeks(today, D1)", 46, "weeks")], BOOKS, today) == "date"
    assert check([step("days on the card", "days(today, D2)", 342, "days")], BOOKS, today) == "date"
    assert check([step("books left to read", "36 - 14", 22, "books")], BOOKS, today) == "operand"
    # keep: his numbers are still his
    assert check([step("books left to read", "36 - 9", 27, "books")], BOOKS, today) == (
        "From your own numbers: books left to read = 27 (36 - 9).", False)
    # keep: a date written with its year in the same record is handed over, alone
    dated = {**BOOKS, 4: "I began on 4 January 2027 and the card runs out on 5 December."}
    assert gf._material(dated)[2] == {"d1": (date(2027, 1, 4), [4])}
    entry = {"goal": {"outcome": BOOKS[1], "success": BOOKS[1]}, "person": gf.OWNER, "today": "Monday 28 December 2026",
             "know": [{"text": dated[n], "source": gf.OWNER, "date": "27 Dec 2026"} for n in (3, 4)]}
    user = gf.ask_working(entry, {"noticed": "x"}, today)[0][1]["content"]
    assert user.split("DATES\n")[1].split("\n\n")[0] == "today = Monday 28 December 2026\nD1 = Monday 4 January 2027 (line 4)"


def test_a_count_from_or_to_today_runs_forwards():
    later = date(2027, 2, 1)                              # D1 = 20 March 2027 is ahead, D2 = 8 January 2027 is behind
    assert check([step("days to the date", "days(today, D1)", 47, "days")], RECORD, later)[0] == (
        "From your own numbers: days to the date = 47 (47 days from 1 February 2027 to 20 March 2027).")
    assert check([step("days of saving so far", "days(D2, today)", 24, "days")], RECORD, later)[0] == (
        "From your own numbers: days of saving so far = 24 (24 days from 8 January 2027 to 1 February 2027).")
    assert check([step("days to the date", "days(today, D2)", 24, "days")], RECORD, later) == "date"       # it has passed
    assert check([step("days since the date", "days(D1, today)", 47, "days")], RECORD, later) == "date"    # still to come
    gone = date(2027, 4, 9)                                                                # twenty days after the date
    assert check([step("days left to the date", "days(today, D1)", 20, "days"),
                  step("pounds a day it takes", "(840 - 360) / s1", 24, "£")], RECORD, gone) == "date"
    assert check([step("Fridays of saving", "fridays(D2, D1)", 11)], RECORD, gone)[1] is False   # two dates of his: as before


def test_a_constant_changes_a_unit_and_never_stands_for_an_amount():
    assert check([step("saved by the date", "360 + 100 * 12", 1560, "£")]) == "operand"     # he wrote neither 100 nor 12
    assert check([step("saved in a year", "52 * 100", 5200, "£")]) == "operand"             # no number of his at all
    assert check([step("with a little more", "360 + 12", 372, "£")]) == "operand"
    assert check([step("a round thousand", "1000", 1000, "£")]) == "operand"
    assert check([step("saved in a year", "40 * 52", 2080, "£")])[1] is False               # keep: his 40, fifty-two times
    assert check([step("a month of Fridays", "40 * 52 / 12", 173.33, "£", True)])[1] is False
    twelve = {**RECORD, 5: "I put in 100 pounds on the 1st of each month for 12 months."}   # keep: now they are his
    assert check([step("saved by the date", "360 + 100 * 12", 1560, "£")], twelve)[0] == (
        "From your own numbers: saved by the date = £1,560 (360 + 100 x 12).")


def test_a_figure_that_is_shown_rounded_says_about():
    lessons = {**RECORD, 5: "A pack of 8 lessons is 25 pounds."}
    assert check([step("a lesson", "25 / 8", 3.125, "£")], lessons) == (
        "From your own numbers: a lesson = about £3.12 (25 / 8).", False)                   # money is shown to two decimals
    assert check([step("pounds a lesson", "25 / 8", 3.125)], lessons)[0] == (
        "From your own numbers: pounds a lesson = 3.125 (25 / 8).")                         # nothing rounded: no "about"
    assert check([step("a lesson", "25 / 8", 3.13, "£", True)], lessons)[0] == (
        "From your own numbers: a lesson = about £3.12 (25 / 8).")
    assert check([step("a dozen lessons", "25 / 8 * 12", 37.5, "£")], lessons)[0] == (
        "From your own numbers: a dozen lessons = £37.50 (25 / 8 x 12).")
    # whatever is shown: the figure in the line is the sum's own value, or the line says "about"
    for unit in ("£", "", "kg"):
        for expr in ("25 / 8", "840 / 360", "360 / 8", "25 / 40", "840 / 7", "840 / 8 / 8 / 8"):
            done, _, why = gf.verify([step("a part", expr, gf.arithmetic(expr), unit)], *gf._material(lessons), TODAY)
            assert why is None, (unit, expr)
            said = gf.write(done).split(" = ")[1].split(" (")[0]
            figure = float(said.replace("about ", "").lstrip("£").split(" ")[0].replace(",", ""))
            assert said.startswith("about ") is (abs(figure - done[0]["value"]) > 1e-9), (unit, expr, said)


def test_a_percentage_or_a_currency_he_did_not_write_is_dropped_with_its_step():
    left = step("left to save", "840 - 360", 480, "£")
    assert check([left])[0] == "From your own numbers: left to save = £480 (840 - 360)."    # keep: his lines say pounds
    for foreign in ("$", "\u20ac"):
        assert check([dict(left, unit=foreign)]) == "unit", foreign
        assert check([dict(left, unit=foreign), step("weeks of saving", "(840 - 360) / 40", 12)])[0] == (
            "From your own numbers: weeks of saving = 12 ((840 - 360) / 40).")              # the sound step stays
        assert check([dict(left, unit=foreign), step("weeks of saving", "s1 / 40", 12)]) == "unit"     # it rested on it
    dollars = {1: "Save $500 for the telescope", 2: "by 2027-03-20", 3: "I have 120 dollars in the jar."}
    assert check([step("left to save", "500 - 120", 380, "$")], dollars)[0] == "From your own numbers: left to save = $380 (500 - 120)."
    assert check([step("left to save", "500 - 120", 380, "£")], dollars) == "unit"
    plain = {1: "Collect 500 stamps", 2: "by 2027-03-20", 3: "I have 120 in the album."}    # no currency in his lines
    assert check([step("left to find", "500 - 120", 380, "£")], plain) == "unit"
    assert check([step("left to find", "500 - 120", 380, "stamps")], plain)[1] is False
    assert gf.currencies("840 pounds, 3 quid, 5 EUR and $2") == {"£", "\u20ac", "$"} and gf.currencies("a compound") == set()
    # a percentage cannot be told from its hundredth, so it is never shown
    for unit in ("%", "percent", "per cent", "pct", "Percentage"):
        assert not gf.unit_ok(unit), unit
        assert check([step("share saved", "360 / 840 * 100", 43, unit, True)]) == "label", unit
        assert check([step("share saved", "360 / 840", 0.43, unit, True)]) == "label", unit
    assert check([step("share saved", "360 / 840 * 100", 43, "%", True), left])[0] == (
        "From your own numbers: left to save = £480 (840 - 360).")


def test_the_name_of_a_result_passes_a_screen():
    assert gf.label_ok("short of the price") and gf.label_ok("the owner's spare seed") and gf.label_ok("hours a month")
    for bad in ("seed needed", "still short", "only 40 short", "too little saved", "enough seed", "easy weekly amount",
                "a hard week", "just short", "short but close",
                "what you should save", "behind the plan", "an ambitious rate", "unrealistic rate", "on track amount",
                "not yet saved", "unnecessary box", "aggressive pace", "although short", "I recommend more",
                "40 short", "short of 840", "short (again)", "short, sadly", "short. Save more", "<b>short</b>",
                "short_of_price", "", " ", "a b c d e f g h i", "short £"):
        assert not gf.label_ok(bad), bad
        assert check([step(bad, "840 - 360", 480)]) == "label", bad
    assert gf.label_ok("a b c d e f g h")
    for unit, ok in (("", True), ("£", True), ("$", True), ("%", False), ("kg", True), ("sq m", True),
                     ("only kg", False), ("kg!", False), ("12", False), ("a very long unit of measure", False)):
        assert gf.unit_ok(unit) is ok, unit
    assert check([step("left to save", "840 - 360", 480, "kg!")]) == "label"


def test_goal_and_target_are_plain_nouns_in_a_name_and_the_judgement_words_stay_out():
    for plain in ("hourly rate at the target", "the goal amount", "short of target", "Targets left", "weeks to the goal"):
        assert gf.label_ok(plain), plain
    assert check([step("short of target", "840 - 360", 480, "£")]) == (
        "From your own numbers: short of target = £480 (840 - 360).", False)
    for judging in ("a realistic target", "an ambitious goal", "target still short", "the goal you should set"):
        assert not gf.label_ok(judging), judging
        assert check([step(judging, "840 - 360", 480)]) == "label", judging
    # the working prompt lists the same words: the two nouns are gone from it, every judgement word is still there
    assert "goal" not in gf.AVOID and "target" not in gf.AVOID and len(gf.AVOID) == 22
    entry = {"goal": {"outcome": TITLE, "success": "by " + TARGET}, "person": gf.OWNER, "today": "Monday 4 January 2027",
             "know": [{"text": SAVED, "source": gf.OWNER, "date": "2 Jan 2027"}]}
    system = gf.ask_working(entry, {"noticed": "x"}, TODAY)[0][0]["content"]
    listed = system.split("None of these words may be in it: ")[1].split(".\n")[0].split(", ")
    assert listed == list(gf.AVOID) and {"realistic", "ambitious", "should", "recommend", "too", "only"} <= set(listed)
    assert all(not gf.label_ok("rate " + word) for word in gf.AVOID)


CHOIR = {1: "Learn the spring programme with the choir", 2: "Learn the spring programme with the choir",
         3: "The choir rehearses 8 hours a week.", 4: "The hall costs 450 pounds a month."}
HOURS = step("hours a month", "8 * 52 / 12", 34.67, "hours", True)
HOURS_TEXT = "hours a month = about 34.67 (8 x 52 / 12)"


def test_a_step_with_a_screened_name_or_unit_is_dropped_and_the_sound_steps_are_shown():
    rate = step("cost an hour at the target", "450 / s1", 12.98, "£", True)
    judged = step("a realistic yearly figure", "450 * 12", 5400, "£")
    two = "From your own numbers: %s; cost an hour at the target = about £12.98 (450 / 34.67)." % HOURS_TEXT
    assert check([HOURS, rate, judged], CHOIR) == (two, False)                 # the third is dropped, the first two stay
    assert check([HOURS, rate, dict(judged, what="a year at that monthly figure")], CHOIR)[0] == (
        two[:-1] + "; a year at that monthly figure = £5,400 (450 x 12).")    # all three sound: all three shown
    assert check([judged, HOURS], CHOIR) == ("From your own numbers: %s." % HOURS_TEXT, False)     # wherever it stands
    assert check([HOURS, dict(rate, unit="£ only")], CHOIR) == ("From your own numbers: %s." % HOURS_TEXT, False)
    assert check([HOURS, dict(rate, unit="kg!")], CHOIR)[0] == "From your own numbers: %s." % HOURS_TEXT
    # nothing sound is left, or what is left only repeats him: nothing is shown
    assert check([judged], CHOIR) == "label" and check([judged, dict(rate, what="rate you should ask", expr="450 / 8", result=56.25)], CHOIR) == "label"
    assert check([step("the monthly figure", "450", 450, "£"), judged], CHOIR) == "nothing_new"
    # a sum that is off still silences everything, under a good name or a screened one
    assert check([HOURS, dict(judged, result=5000)], CHOIR) == "result"
    assert check([HOURS, dict(judged, expr="450 * 13", result=5850)], CHOIR) == "operand"
    assert check([HOURS, dict(judged, expr="450 * days(D1, D2)", result=5400)], CHOIR) == "date"
    assert check([dict(judged, expr="8 - 450", result=-442), HOURS], CHOIR) == "not_positive"


def test_a_dropped_step_takes_every_later_step_that_uses_its_result_with_it():
    few = dict(HOURS, what="too few hours a month")
    rate = step("cost an hour", "450 / s1", 12.98, "£", True)
    year = step("a year at that monthly figure", "450 * 12", 5400, "£")
    assert check([few, rate, year], CHOIR) == ("From your own numbers: a year at that monthly figure = £5,400 (450 x 12).", False)
    assert check([few, rate], CHOIR) == "label"                               # the one sound name rested on the dropped step
    chain = [HOURS, dict(rate, what="only a small cost"), step("cost of two hours", "s2 * 2", 25.96, "£", True)]
    assert check(chain, {**CHOIR, 5: "We sing 2 hours at a time."}) == ("From your own numbers: %s." % HOURS_TEXT, False)
    kept = [HOURS, rate, step("cost of two hours", "s2 * 2", 25.96, "£", True)]       # nothing dropped: the chain is whole
    assert check(kept, {**CHOIR, 5: "We sing 2 hours at a time."})[0] == (
        "From your own numbers: %s; cost an hour = about £12.98 (450 / 34.67); "
        "cost of two hours = about £25.96 (12.98 x 2)." % HOURS_TEXT)
    # the count of days is said by the step that is shown, not lost with the dropped one that said it first
    dated = [step("just the days left", "days(today, D1)", 75), step("pounds a day", "(840 - 360) / days(today, D1)", 6.4)]
    assert check(dated) == ("From your own numbers: pounds a day = 6.4 ((840 - 360) / 75; 75 days from 4 January 2027 "
                            "to 20 March 2027).", True)
    assert check([step("the days left", "days(today, D1)", 75), step("too much a day", "(840 - 360) / s1", 6.4)])[1] is True


def test_a_result_shown_as_less_than_a_tenth_is_dropped_like_a_screened_name():
    orchard = {1: "Grow the orchard", 2: "Grow the orchard", 3: "There are 6 apple trees now.", 4: "I want 10 apple trees."}
    plant = step("to plant", "10 - 6", 4)
    weekly = step("trees a week", "s1 / 52", 0.08, "", True)
    assert check([plant, weekly], orchard) == ("From your own numbers: to plant = 4 (10 - 6).", False)
    assert check([plant, dict(weekly, expr="4 / 52")], orchard) == "operand"                # 4 is not a number of his
    assert check([weekly], orchard) == "step" and check([dict(weekly, expr="6 / 100", result=0.06, approx=False)], orchard) == "too_small"
    assert check([dict(weekly, expr="(10 - 6) / 52"), step("trees in a year of that", "s1 * 52", 4)], orchard) == "too_small"
    # a tenth and more is a figure: it stays
    tenth = {1: "Practise daily", 2: "Practise daily", 3: "I did 1 hour.", 4: "Over 10 days."}
    assert check([step("hours a day", "1 / 10", 0.1)], tenth) == ("From your own numbers: hours a day = 0.1 (1 / 10).", False)
    assert check([step("trees a month", "(10 - 6) / 12", 0.33, "", True)], orchard) == (
        "From your own numbers: trees a month = about 0.33 ((10 - 6) / 12).", False)
    assert gf.MIN_SHOWN == 0.1


def test_one_to_three_whole_steps_and_at_least_one_figure_that_is_new_to_him():
    assert check([]) == "no_steps" and check(None) == "no_steps"
    assert check([step("left to save", "840 - 360", 480)] * 4) == "too_many_steps"
    assert check([step("the price", "840", 840, "£")]) == "nothing_new"
    same = [step("the price", "840", 840, "£"), step("a year of Fridays", "40 * 52 / 52", 40, "£")]
    assert check(same) == "nothing_new"
    assert check([step("the price", "840", 840, "£"), step("left to save", "s1 - 360", 480, "£")])[1] is False
    for bad in ({"what": "left", "expr": "840 - 360", "result": 480},
                dict(step("left", "840 - 360", 480), extra=1), dict(step("left", "840 - 360", 480), result="480"),
                dict(step("left", "840 - 360", 480), result=True), dict(step("left", "840 - 360", 480), approx="no"),
                dict(step("left", "840 - 360", 480), what=7), "840 - 360"):
        assert check([bad]) == "shape", bad


def test_an_earlier_result_is_shown_with_the_decimals_the_working_takes():
    record = dict(CHOIR)
    rounded = [HOURS, step("cost an hour", "450 / s1", 12.98, "£", True)]
    text = "From your own numbers: %s; cost an hour = about £12.98 (450 / 34.67)." % HOURS_TEXT
    assert check(rounded, record) == (text, False)
    unrounded = [dict(rounded[0], result=8 * 52 / 12), dict(rounded[1], result=450 / (8 * 52 / 12))]
    assert check(unrounded, record) == (text, False)                    # every decimal given: shown to two, as "about"
    coarse = [dict(rounded[0], result=35), dict(rounded[1], result=13)]
    assert check(coarse, record)[0] == (
        "From your own numbers: hours a month = about 35 (8 x 52 / 12); cost an hour = about £13 (450 / 34.67).")
    thirds = {**record, 3: "We sing 1 hour every 3 days.", 4: "The hall costs 1000 pounds."}
    third = [step("hours a day", "1 / 3", 0.33, "", True), step("an hour", "1000 / s1", 3000, "£")]
    assert check(third, thirds)[0] == (
        "From your own numbers: hours a day = about 0.33 (1 / 3); an hour = about £3,000 (1,000 / 0.3333).")


# ---------------------------------------------------------------- the finding, and the chain

def test_the_finding_cites_two_lines_one_of_them_his_and_is_not_settled():
    def pick(*items):
        got = gf.pick(looked(*items)["items"], RECORD, range(3, 5))
        return got and got["noticed"]
    assert pick(("problem", [1, 3], "kept")) == "kept"
    assert pick(("problem", [1, 2], "title and date only")) is None
    assert pick(("problem", [3], "one line")) is None
    assert pick(("problem", [3, 9], "one real line")) is None
    assert pick(("settled", [1, 3], "a settled worry")) is None
    mixed = (("settled", [1, 3], "settled"), ("extra", [3, 4], "an extra"), ("saving", [2, 4], "a saving"))
    assert pick(*mixed) == "a saving" and pick(*mixed[:2]) == "an extra"


def chain(replies):
    """``consider`` over scripted (text, finish) replies, in the order the chain asks."""
    entry = dict(goal=dict(outcome=TITLE, success="by " + TARGET), person=gf.OWNER, today="Monday 4 January 2027",
                 know=[dict(text=t, source=gf.OWNER, date="2 Jan 2027") for t in (SAVED, WEEKLY)])
    asked, left = [], list(replies)

    def generate(kind, messages, response_format=None):
        asked.append((kind, messages, response_format))
        return left.pop(0)
    return gf.consider(entry, generate, range(3, 5), TODAY), asked


def test_the_chain_is_two_calls_and_the_model_is_handed_his_dates_by_name():
    got, asked = chain([(json.dumps(FOUND), "stop"), (json.dumps({"steps": STEPS}), "stop")])
    assert (got["outcome"], got["sentence"], got["dated"]) == ("fact", TEXT, False)
    assert [s["shown"] for s in got["steps"]] == [800, 40] and got["steps"][0]["expr"] == STEPS[0]["expr"]
    assert [a[0] for a in asked] == ["look", "working"] and asked[1][2] == gf.WORK_FORMAT
    system, user = (m["content"] for m in asked[1][1])
    assert "7, 12, 52, 60, 24, 100, 1000, 365" in system and "needed, unnecessary, enough" in system
    assert "{" not in system.split("Return JSON only")[0]              # every placeholder was filled
    assert user.endswith("DATES\ntoday = Monday 4 January 2027\nD1 = Saturday 20 March 2027 (line 2)\n"
                         "D2 = Friday 8 January 2027 (line 4)\n\nWHAT YOU NOTICED\n" + FOUND["items"][0]["noticed"])
    assert "[3] " + SAVED in user


def test_a_cut_off_or_unusable_reply_is_silence():
    assert chain([("", "length")])[0] == dict(outcome="look_failed")
    assert chain([(json.dumps(looked()), "stop")])[0] == dict(outcome="nothing_found")
    assert chain([(json.dumps(FOUND), "stop"), ("", "length")])[0] == dict(outcome="working_failed")
    assert chain([(json.dumps(FOUND), "stop"), ('{"steps": [', "stop")])[0] == dict(outcome="working_failed")
    assert chain([(json.dumps(FOUND), "stop"), ('{"moves": []}', "stop")])[0] == dict(outcome="working_failed")
    assert chain([(json.dumps(FOUND), "stop"), ('{"steps": []}', "stop")])[0] == dict(outcome="no_steps")
    wrong = {"steps": [dict(STEPS[0], result=760), STEPS[1]]}
    got, asked = chain([(json.dumps(FOUND), "stop"), (json.dumps(wrong), "stop")])
    assert got == dict(outcome="result") and len(asked) == 2            # no second try


# ---------------------------------------------------------------- the night

def test_off_by_default_nothing_is_read_called_or_created(data_dir):
    store.open_store(data_dir).close()
    switch(data_dir)                                                  # goals on, no goal_help.json
    add_goal(data_dir)
    script = Script()
    for doc in (None, {"schema": "ruby-goal-help/v1"}, {"schema": "ruby-goal-help/v1", "fact": "off", "check": "on"},
                {"schema": "ruby-goal-help/v1", "fact": "yes"}, {"fact": "on"}):
        if doc is not None:
            (data_dir / "controls" / "goal_help.json").write_text(json.dumps(doc))
        assert night(data_dir, script)["outcome"] == "disabled"
        assert script.calls == [] and rows(data_dir) is None
        assert gf.view(data_dir, now=MORNING) == [] and gf.review(data_dir, 1, True, now=MORNING) is False


def test_a_night_keeps_one_fact_and_shows_the_line_code_wrote(ws):
    slug = add_goal(ws)
    script = Script()
    out = night(ws, script)
    assert (out["code"], out["outcome"], out["looked"], out["facts"], out["calls"]) == (0, "done", 1, 1, 2)
    assert script.names == [LOOK, WORK]
    assert all("restricted" not in c["kw"] for c in script.calls)     # the router's default stands: restricted
    (row,) = rows(ws)
    assert (row["outcome"], row["sentence"], row["night"], row["day"], row["dated"]) == (
        "fact", TEXT, NIGHT, "2027-01-04", 0)
    kept = json.loads(row["steps"])
    assert [(s["what"], s["expr"], s["shown"], s["about"]) for s in kept] == [
        ("saved by the date", "360 + fridays(D2, D1) * 40", 800, False), ("short of the price", "840 - s1", 40, False)]
    assert gf.view(ws, now=MORNING) == [
        {"id": row["id"], "goal": slug, "title": TITLE, "day": "2027-01-04", "text": TEXT}]
    assert gf.view(ws, now=FIRE - timedelta(hours=1)) == []           # not before its morning


def test_no_prose_of_the_models_is_shown(ws):
    add_goal(ws)
    noticed = "You should really save more, this goal is unrealistic. <b>Act now</b> [see](http://x.example)"
    night(ws, Script({LOOK: looked(("problem", [1, 3, 4], noticed))}))
    assert [f["text"] for f in gf.view(ws, now=MORNING)] == [TEXT]    # what the look said is nowhere in it
    for chatty in ("short of the price, so save more", "short <b>of</b> price", "short [x](http://x.example)"):
        forget(ws)
        out = night(ws, Script({WORK: {"steps": [STEPS[0], dict(STEPS[1], what=chatty)]}}))
        (row,) = rows(ws)                                 # the step with the chatty name is dropped; the sound one stays
        assert out["facts"] == 1 and row["outcome"] == "fact" and [s["what"] for s in json.loads(row["steps"])] == [
            "saved by the date"]
        assert [f["text"] for f in gf.view(ws, now=MORNING)] == [TEXT.split(";")[0] + "; 11 Fridays from 8 January 2027 "
                                                                "to 20 March 2027)."]
        forget(ws)
        out = night(ws, Script({WORK: {"steps": [dict(STEPS[0], what=chatty), STEPS[1]]}}))       # and nothing rests on it
        assert out["facts"] == 0 and [r["outcome"] for r in rows(ws)] == ["label"] and gf.view(ws, now=MORNING) == []


# The independent review's four cases: goals typed as usual, the real night, the real view. Each scripted reply follows
# the prompt's own advice, and each put a false figure on the card before the fix. Nothing may reach the card now.
REVIEW = [
    # an active goal whose finish date passed three weeks ago: "20 days left" when he is 20 days late
    ("overdue", "Save 840 pounds for the scooter", "2026-12-09", ["I have 360 pounds saved."],
     [step("days left to the date", "days(today, D1)", 20, "days"), step("pounds a day it takes", "(840 - 360) / s1", 24, "£")],
     et(2026, 11, 1, 10, 0), date(2026, 12, 28), ["today = Tuesday 29 December 2026", "D1 = Wednesday 9 December 2026 (line 2)"], "date"),
    # a line typed on 5 December 2026, "Paid 200 pounds on 5 December": it was read as December of the year after
    ("past line without a year", "Pay off the 840 pound scooter", None,
     ["Paid 200 pounds on 5 December", "The next payment of 200 pounds is a month after the last"],
     [step("days from today to the payment", "days(today, D1)", 341, "days")],
     et(2026, 12, 5, 10, 0), date(2026, 12, 28), ["today = Tuesday 29 December 2026"], "date"),
    # "by 15 January" in the title, looked at on the night after that day: it was read as January of the year after
    ("title date just gone", "Save 840 pounds by 15 January", None, ["I have 360 pounds saved."],
     [step("days to the date", "days(today, D1)", 364, "days"), step("pounds a week it takes", "(840 - 360) / (s1 / 7)", 9.23, "£", True)],
     et(2026, 12, 5, 10, 0), date(2027, 1, 15), ["today = Saturday 16 January 2027"], "date"),
    # a monthly saving of 100 for 12 months that he never wrote: both are only code's constants for changing units
    ("a number he never wrote", "Save 840 pounds for the scooter", "2027-12-20", ["I have 360 pounds saved."],
     [step("saved by the date", "360 + 100 * 12", 1560, "£"), step("over the price", "s1 - 840", 720, "£")],
     et(2026, 12, 5, 10, 0), date(2026, 12, 28), ["today = Tuesday 29 December 2026", "D1 = Monday 20 December 2027 (line 2)"], "operand"),
]


@pytest.mark.parametrize("name, title, target, lines, steps, made, on_night, handed, why", REVIEW, ids=[c[0] for c in REVIEW])
def test_the_reviews_false_figures_do_not_reach_the_card(ws, name, title, target, lines, steps, made, on_night, handed, why):
    c = ctx(ws, made)
    try:
        slug = goals.create(c, title=title, category="finance", target=target)["goal"]["slug"]
        for text in lines:
            goals.progress(c, [slug], text=text, provenance="told")
    finally:
        c.conn.close()
    script = Script({LOOK: looked(("problem", [1, 3], "What is left and the time to do it.")), WORK: {"steps": steps}})
    fire = et(on_night.year, on_night.month, on_night.day, 0, 30) + timedelta(days=1)
    out = gf.run_night(ws, now=fire, night=on_night.isoformat(), router=script)
    assert (out["outcome"], out["looked"], out["facts"]) == ("done", 1, 0) and script.names == [LOOK, WORK]
    # the dates code handed the model: today, and only a date that was written with its year
    assert script.calls[1]["messages"][1]["content"].split("DATES\n")[1].split("\n\n")[0].split("\n") == handed
    (row,) = rows(ws)
    assert (row["outcome"], row["sentence"], row["steps"]) == (why, None, None)
    assert gf.view(ws, fire + timedelta(hours=8)) == [] and gf.view(ws, fire + timedelta(days=3)) == []


def test_the_same_goals_still_get_a_true_line(ws):
    """The keep side of the review's cases: a finish date still ahead, and the same sum with numbers he did write."""
    c = ctx(ws, et(2026, 12, 5, 10, 0))
    try:
        slug = goals.create(c, title="Save 840 pounds for the scooter", category="finance", target="2027-01-17")["goal"]["slug"]
        goals.progress(c, [slug], text="I have 360 pounds saved.", provenance="told")
    finally:
        c.conn.close()
    steps = [step("days left to the date", "days(today, D1)", 19, "days"), step("pounds a day it takes", "(840 - 360) / s1", 25.26, "£", True)]
    script = Script({LOOK: looked(("problem", [1, 3], "What is left and the time to do it.")), WORK: {"steps": steps}})
    fire = et(2026, 12, 29, 0, 30)
    assert gf.run_night(ws, now=fire, night="2026-12-28", router=script)["facts"] == 1
    assert [f["text"] for f in gf.view(ws, fire + timedelta(hours=8))] == [
        "From your own numbers: days left to the date = 19 (19 days from 29 December 2026 to 17 January 2027); "
        "pounds a day it takes = about £25.26 ((840 - 360) / 19)."]


def test_the_record_holds_his_told_lines_only(ws):
    slug = add_goal(ws)
    say(ws, slug, "Ruby thinks the helmet will be 700 pounds.", provenance="inferred")
    c = ctx(ws)
    try:
        goals.note(c, slug, text="Delivery would be 25 pounds.", provenance="told")
        goals.note(c, slug, text="Probably wants 900 pounds of extras.", provenance="inferred")
        goals.milestone_add(c, slug, title="Pay the 100 pound deposit", due="2027-02-01")
        goals.milestone_add(c, slug, title="Choose the colour")
    finally:
        c.conn.close()
    script = Script()
    night(ws, script)
    for sent in (script.calls[0]["messages"][1]["content"], script.calls[1]["messages"][1]["content"]):
        assert "[1] GOAL: " + TITLE in sent and "[2] DONE LOOKS LIKE: by " + TARGET in sent
        for his in (SAVED, WEEKLY, "Delivery would be 25 pounds.", "Step: Pay the 100 pound deposit (due 2027-02-01)"):
            assert his in sent, his
        for not_his in ("700", "900", "Choose the colour", "inferred"):
            assert not_his not in sent, not_his
        assert "TODAY: Monday 4 January 2027" in sent and sent.count("(the owner, 2 Jan 2027)") == 4
    # and code will not reckon with a figure that only Ruby's guess holds
    say(ws, slug, "The seat is 15 pounds.", now=et(2027, 1, 4, 12, 0))
    guess = Script({WORK: {"steps": [step("with the helmet", "840 + 700", 1540, "£")]}})
    assert night(ws, guess, 1)["facts"] == 0 and rows(ws)[-1]["outcome"] == "operand"


def test_a_goal_with_fewer_than_two_lines_holding_a_figure_is_skipped_with_no_call(ws):
    add_goal(ws, title="Learn to bake bread", target=None, lines=("Bought 2 tins.", "The oven works."))
    add_goal(ws, title="Run 10 kilometres", target=None, lines=("Went out with the club.",))      # no "+" figure
    add_goal(ws, title="Read more", target="2027-06-30", lines=("Joined the library.",))
    script = Script()
    assert night(ws, script)["outcome"] == "nothing_due" and script.calls == [] and rows(ws) is None


def test_hold_at_the_start_or_while_working_writes_nothing(ws):
    add_goal(ws)
    (ws / "HOLD").write_text("paused")
    script = Script()
    assert night(ws, script)["code"] == gf.HELD and script.calls == [] and rows(ws) is None
    (ws / "HOLD").unlink()
    script = Script(before=lambda name: name == WORK and (ws / "HOLD").write_text("paused"))
    out = night(ws, script)
    assert (out["code"], out["outcome"]) == (gf.HELD, "held") and script.names == [LOOK, WORK]
    assert rows(ws) is None                                           # the answer is discarded, not even a table
    (ws / "HOLD").unlink()
    assert night(ws, Script())["facts"] == 1


def test_outside_the_night_or_with_goals_off_or_no_store_nothing_runs(ws, tmp_path):
    add_goal(ws)
    script = Script()
    assert gf.run_night(ws, now=et(2027, 1, 4, 12, 0), night=NIGHT, router=script)["code"] == gf.OUTSIDE
    assert gf.run_night(ws, now=FIRE, night=None, router=script)["code"] == gf.OUTSIDE
    (ws / "controls" / "goals.json").write_text(json.dumps({"schema": "ruby-goals/v1", "mode": "off"}))
    assert night(ws, script)["outcome"] == "goals_off"
    empty = tmp_path / "empty"
    empty.mkdir()
    switch(empty, fact=True)
    assert night(empty, script)["code"] == gf.NO_STORE and script.calls == [] and rows(ws) is None


def test_one_open_fact_per_goal_and_none_again_until_the_record_changes(ws):
    slug = add_goal(ws)
    assert night(ws, Script())["facts"] == 1
    again = Script()
    assert night(ws, again, 1)["outcome"] == "nothing_due" and again.calls == []
    say(ws, slug, "Found another 100 pounds for it.", now=et(2027, 1, 5, 12, 0))
    assert gf.view(ws, now=et(2027, 1, 5, 13, 0)) == []               # the old sum is no longer shown
    more = [step("saved by the date", "360 + 100 + fridays(D2, D1) * 40", 900, "£"),
            step("over the price", "s1 - 840", 60, "£")]
    assert night(ws, Script({WORK: {"steps": more}}), 2)["facts"] == 1
    old, fresh = rows(ws)
    assert (old["closed"], fresh["closed"]) == ("stale", None)
    new = ("From your own numbers: saved by the date = £900 (360 + 100 + 11 x 40; 11 Fridays from 8 January 2027 to "
           "20 March 2027); over the price = £60 (900 - 840).")
    assert [f["text"] for f in gf.view(ws, now=et(2027, 1, 6, 9, 0))] == [new]
    conn = store.open_existing(ws)
    try:
        with pytest.raises(sqlite3.IntegrityError):                   # the table itself refuses a second open fact
            conn.execute("INSERT INTO goal_facts(goal_id, night, day, record_sha, outcome, sentence, created_at) "
                         "VALUES (?, '2027-02-01', '2027-02-02', 'x', 'fact', 'x', 'x')", (fresh["goal_id"],))
    finally:
        conn.close()


def test_a_look_that_gave_nothing_is_not_repeated_until_the_record_changes(ws):
    slug = add_goal(ws)
    out = night(ws, Script({WORK: {"steps": []}}))
    assert (out["looked"], out["facts"]) == (1, 0) and [r["outcome"] for r in rows(ws)] == ["no_steps"]
    assert rows(ws)[0]["sentence"] is None and rows(ws)[0]["steps"] is None and gf.view(ws, now=MORNING) == []
    again = Script()
    assert night(ws, again, 1)["outcome"] == "nothing_due" and again.calls == []
    say(ws, slug, "Still 360 pounds.", now=et(2027, 1, 5, 12, 0))
    assert night(ws, Script(), 2)["looked"] == 1


def test_three_goals_a_night_the_least_recently_looked_at_first(ws):
    slugs = [add_goal(ws, title="Buy scooter number %d for 840 pounds" % n) for n in range(1, 6)]
    first = Script()
    assert night(ws, first)["looked"] == 3 and len(first.calls) == 6
    assert [r["goal_id"] for r in rows(ws)] == [1, 2, 3]
    assert night(ws, Script(), 1)["looked"] == 2
    assert [r["goal_id"] for r in rows(ws)] == [1, 2, 3, 4, 5]
    for slug in (slugs[4], slugs[3], slugs[1], slugs[0]):             # four records change; goal 3 stays as it was
        say(ws, slug, "Still 360 pounds.", now=et(2027, 1, 6, 12, 0))
    out = night(ws, Script({WORK: {"steps": []}}), 3)
    assert out["looked"] == 3 and [r["goal_id"] for r in rows(ws)][5:] == [1, 2, 4]
    assert night(ws, Script({WORK: {"steps": []}}), 3)["outcome"] == "nothing_due"         # the night's three are used


def test_no_answer_from_the_router_stops_the_night_and_the_goal_is_tried_again(ws):
    add_goal(ws)
    add_goal(ws, title="Buy the other scooter for 840 pounds")
    busy = Script({WORK: router.RouterResult("busy_timeout", error="busy")})
    out = night(ws, busy)
    assert (out["code"], out["outcome"], out["reason"], out["looked"]) == (0, "stopped", "router:busy", 0)
    assert busy.names == [LOOK, WORK] and rows(ws) is None            # no row, and the second goal is not started
    assert night(ws, Script(), 1)["facts"] == 2


def test_a_cut_off_reply_is_silence_through_the_real_router(ws):
    add_goal(ws)

    def real(completion_tokens):
        clock, bodies = FakeClock(), []

        def transport(method, url, body, connect_timeout, total_timeout, headers=None):
            if url.endswith("/models"):
                return 200, models_doc([(MODEL, "loaded")])
            if "/slots" in url:
                return 200, slots_doc([False])
            bodies.append(body)
            name = body["response_format"]["json_schema"]["name"]
            return 200, completion_doc({LOOK: FOUND, WORK: {"steps": STEPS}}[name], model=MODEL, prompt_tokens=500,
                                       completion_tokens=completion_tokens)
        return router.Router({"model": MODEL, "poll_interval_s": 30, "max_tokens": 1024}, transport=transport,
                             clock=clock.monotonic, sleep=clock.sleep), bodies

    cut, bodies = real(router.THINKING_TOKENS_CEILING)                # every token of the allowance was used
    out = night(ws, cut)
    assert (out["looked"], out["facts"]) == (1, 0) and rows(ws)[0]["outcome"] == "look_failed" and len(bodies) == 1
    assert gf.view(ws, now=MORNING) == []
    forget(ws)
    whole, bodies = real(300)
    assert night(ws, whole)["facts"] == 1 and len(bodies) == 2
    for body in bodies:                                               # Ruby's own settings, a schema every time
        assert body["temperature"] == 0.2 and "seed" not in body and body["response_format"]["type"] == "json_schema"
        assert body["max_tokens"] == 8192 and body["chat_template_kwargs"] == {"enable_thinking": True}
    assert bodies[1]["response_format"]["json_schema"] == dict(name=WORK, strict=True, schema=gf.WORK_SCHEMA)
    forget(ws)
    half = Script({WORK: router.RouterResult("invalid_output", error="truncated")})
    assert night(ws, half)["facts"] == 0 and rows(ws)[0]["outcome"] == "working_failed"


def test_his_answer_is_kept_and_the_fact_leaves_the_list(ws):
    add_goal(ws)
    night(ws, Script())
    (shown,) = gf.view(ws, now=MORNING)
    assert gf.review(ws, shown["id"] + 1, True, now=MORNING) is False
    for bad in ("yes", 1, None):
        with pytest.raises(ValueError):
            gf.review(ws, shown["id"], bad, now=MORNING)
    with pytest.raises(ValueError):
        gf.review(ws, str(shown["id"]), True, now=MORNING)
    assert gf.review(ws, shown["id"], False, now=MORNING) is True
    assert rows(ws)[0]["answer"] == "not_useful" and gf.view(ws, now=MORNING) == []
    assert gf.review(ws, shown["id"], True, now=MORNING) is True and rows(ws)[0]["answer"] == "useful"
    again = Script()
    assert night(ws, again, 1)["outcome"] == "nothing_due" and again.calls == []     # answered: nothing new either
    assert night(ws, again, 20)["outcome"] == "nothing_due" and again.calls == []    # and not when the days run out
    assert [(r["answer"], r["closed"]) for r in rows(ws)] == [("useful", None)]


def test_a_fact_stays_open_for_fourteen_days_whether_or_not_it_counted_from_today(ws):
    add_goal(ws)                                                      # its fact will count from its own day
    add_goal(ws, title="Buy the other scooter for 840 pounds")        # its fact will not
    dated = [step("days to the date", "days(today, D1)", 75, "days"), step("a day", "(840 - 360) / s1", 6.4, "£")]
    assert night(ws, Script({WORK: [{"steps": dated}, {"steps": STEPS}]}))["facts"] == 2
    assert [r["dated"] for r in rows(ws)] == [1, 0] and gf.OPEN_DAYS == 14
    counted = ("From your own numbers: days to the date = 75 (75 days from 4 January 2027 to 20 March 2027); "
               "a day = £6.40 ((840 - 360) / 75).")
    for later in (0, 1, 13):                                          # the line names its dates: true on any day
        assert [f["text"] for f in gf.view(ws, now=MORNING + timedelta(days=later))] == [counted, TEXT], later
    quiet = Script()
    assert night(ws, quiet, 13)["outcome"] == "nothing_due" and quiet.calls == []
    assert [r["closed"] for r in rows(ws)] == [None, None]
    assert gf.view(ws, now=MORNING + timedelta(days=14)) == []        # fourteen days on: no longer shown,
    again = Script()
    out = night(ws, again, 14)                                        # closed by the next run, and looked at again
    assert (out["looked"], out["facts"]) == (2, 2) and again.names == [LOOK, WORK, LOOK, WORK]
    assert [(r["goal_id"], r["closed"]) for r in rows(ws)] == [(1, "expired"), (2, "expired"), (1, None), (2, None)]
    assert [f["text"] for f in gf.view(ws, now=MORNING + timedelta(days=14))] == [TEXT, TEXT]
    assert night(ws, Script(), 15)["outcome"] == "nothing_due"        # the new ones have their own fourteen days
