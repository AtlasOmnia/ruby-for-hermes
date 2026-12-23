"""A daily message never states a due day that contradicts the item's own (brief, midday, wrap-up and the closing line).
Invented records, fixed clocks: Wed 6 Jan 2027, New York."""
import json
from datetime import datetime, timezone

import pytest

from conftest import et
from judge_helpers import bill, cal, mail, task
from rhythm_helpers import Routed, decision, q, rdoc, run, setup
from send_helpers import FakeTelegram

NOW = et(2027, 1, 6, 8, 0)
CAR = task("car", "2027-01-08", title="Book the car service")
DRILL = task("drill", "2027-01-06", title="Return the drill")
CARD = task("card", "2027-01-07", title="Renew library card")
FORM = task("form", "2027-01-04", title="Send the school form", overdue=True)
CAKE = task("cake", "2027-01-11", title="Order the birthday cake")
LEASE = task("lease", "2027-01-15", title="Sign the lease papers")
UNDATED = dict(task("photos", "2027-01-06", title="Sort the photos"), due=None)
WATER = bill("water", "2027-01-07")
POWER = bill("power", "2027-01-06", payee="Example Power")
DENTIST = cal("dentist", "2027-01-07T09:30:00-05:00", end="2027-01-07T10:30:00-05:00")
REVIEW = cal("review", "2027-01-06T15:00:00-05:00", title="Tax review", end="2027-01-06T16:00:00-05:00")
ALL = [CAR, DRILL, CARD, FORM, CAKE, LEASE, UNDATED, WATER, POWER, DENTIST, REVIEW]


def sources(*records):
    out = {}
    for r in records:
        out.setdefault(r["source"], []).append(r)
    return out


def sent(data_dir, slot, item, line, *, records=None, suggestion=None):
    """The whole message a live run sends when the model writes ``line`` for ``item``."""
    setup(data_dir)
    records, tg = sources(*(records or ALL)), FakeTelegram()
    if slot == "brief":
        run(NOW, records, Routed(rhythm_docs=[rdoc("brief", [(item["ref"], line)])]), tg)
    elif slot == "midday":
        run(NOW, {}, Routed(rhythm_docs=[rdoc("brief")]), FakeTelegram())
        run(et(2027, 1, 6, 11, 30), records, Routed(rhythm_docs=[rdoc("midday", [(item["ref"], line)])]), tg)
    else:
        run(NOW, records, Routed(rhythm_docs=[rdoc("brief")]), FakeTelegram())
        run(et(2027, 1, 6, 14, 30), records,
            Routed(rhythm_docs=[rdoc("wrap", [(item["ref"], line)], suggestion=suggestion)]), tg)
    return "\n".join(tg.texts())


# ---------- through the live run ----------

@pytest.mark.parametrize("slot", ["brief", "midday", "wrap"])
@pytest.mark.parametrize("item,line,safe", [
    (CAR, "Book the car service is due today.", "• Book the car service — due Fri Jan 8."),
    (WATER, "The water bill is due today.", "• Reminder: Water utility — due tomorrow."),
])
def test_wrong_due_day_becomes_the_code_built_line(data_dir, slot, item, line, safe):
    text = sent(data_dir, slot, item, line)
    assert safe in text and line not in text
    row = q(data_dir, "SELECT outcome, dropped, items_shown FROM rhythm_runs ORDER BY id DESC LIMIT 1")[0]
    assert (row["outcome"], row["items_shown"], json.loads(row["dropped"])["due_day"]) == ("sent", 1, 1)


def test_wrong_event_day_and_wrong_overdue(data_dir):
    assert "• Dentist checkup — tomorrow at 9:30 AM." in sent(data_dir, "brief", DENTIST, "Dentist checkup is today.")


@pytest.mark.parametrize("item,line", [
    (CAR, "Call them today about the car service booking due Friday."),
    (WATER, "Set up the water payment tonight, it's due tomorrow."),
    (REVIEW, "Tax review is today at 3 PM; the filing itself is due Friday."),
    (DRILL, "The drill is ready to go back."),
    (DRILL, "Return the drill today; the library card renewal is due tomorrow."),
])
def test_right_lines_are_sent_unchanged(data_dir, item, line):
    text = sent(data_dir, "brief", item, line)
    assert f"• {line}" in text.split("\n")
    assert "due_day" not in json.loads(q(data_dir, "SELECT dropped FROM rhythm_runs")[0]["dropped"])


def test_check_runs_after_the_weekday_repair(data_dir):
    """``am_dates`` turns "Friday, Jan 7" into "Thursday, Jan 7": still not the item's day."""
    text = sent(data_dir, "brief", CAR, "Book the car service by Friday, Jan 7.", records=[CAR])
    assert "Jan 7" not in text and "• Book the car service — due Fri Jan 8." in text


def test_a_repaired_weekday_is_a_right_day(data_dir):
    text = sent(data_dir, "brief", CAR, "Book the car service by Thursday, January 8.")
    assert "• Book the car service by Friday, January 8." in text


def test_an_item_whose_title_cannot_be_sent_is_dropped(data_dir):
    named = task("t", "2027-01-08", title="I booked the car service")     # reads like a claim: validator refuses it
    text = sent(data_dir, "brief", named, "The car is due today.", records=[named, DRILL])
    assert "due today" not in text and "booked" not in text


def test_a_protected_item_keeps_a_pointer_with_the_right_day(data_dir):
    secret = dict(task("s", "2027-01-07", title="Private matter"), local_only=True)
    setup(data_dir, rhythm_mode="shadow")
    run(NOW, sources(secret), Routed(rhythm_docs=[rdoc("brief", [
        (secret["ref"], "A WORK item needs you today — check WORK tasks.")])]), FakeTelegram())
    text = q(data_dir, "SELECT text FROM rhythm_runs")[0]["text"]
    assert "• A WORK item needs you tomorrow — check WORK tasks." in text and "Private" not in text


def test_an_item_without_a_title_keeps_its_own_words(data_dir):
    noted = dict(CAR, title=None, text="Return the ladder")
    assert "• Reminder: Return the ladder — due Fri Jan 8." in sent(data_dir, "brief", noted, "The ladder is due today.",
                                                                  records=[noted])


def test_a_mail_gains_no_deadline(data_dir):
    letter = mail(3, "School trip money")
    assert "• An email needs a look." in sent(data_dir, "brief", letter, "The trip money is due Friday.", records=[letter])


def test_a_finished_item_is_not_called_overdue(data_dir):
    setup(data_dir)
    tg = FakeTelegram()
    run(NOW, sources(FORM, DRILL), Routed(rhythm_docs=[rdoc("brief")]), FakeTelegram())
    run(et(2027, 1, 6, 14, 30), sources(DRILL), Routed(rhythm_docs=[rdoc("wrap", [
        (FORM["ref"], "The school form, due yesterday, is off the list.")])]), tg)
    assert "Done:\n• Reminder: Send the school form." in tg.texts()[0] and "overdue" not in tg.texts()[0]


def test_the_local_day_counts_after_midnight_utc(data_dir):
    """19:05 in New York is already the next day in UTC."""
    setup(data_dir, slots={"wrap": {"weekday": "18:45"}})
    tg, line = FakeTelegram(), "The drill is still here and due today."
    run(et(2027, 1, 6, 19, 5), sources(DRILL), Routed(rhythm_docs=[rdoc("wrap", [(DRILL["ref"], line)])]), tg)
    assert f"• {line}" in tg.texts()[0]


def test_an_event_already_under_way_is_not_called_overdue(data_dir):
    trip = cal("trip", "2027-01-05", title="School trip", end="2027-01-08", all_day=True)
    text = sent(data_dir, "brief", trip, "School trip is next Monday.", records=[trip])
    assert "• Reminder: School trip." in text and "overdue" not in text


@pytest.mark.parametrize("suggestion,expected", [
    ("Book the car service tonight, it's due tomorrow.", "Next: Book the car service — due Fri Jan 8."),
    ("Pay the water bill, it's due Friday.", "Next: Reminder: Water utility — due tomorrow."),
    ("Finish it tonight, it's due tomorrow.", "Next: Return the drill — due today."),
    ("Return the drill tomorrow on the way to the dentist.", "Next: Return the drill tomorrow on the way to the dentist."),
    ("Book the car service tomorrow; it's due Friday.", "Next: Book the car service tomorrow; it's due Friday."),
])
def test_closing_suggestion(data_dir, suggestion, expected):
    assert expected in sent(data_dir, "wrap", DRILL, "The drill is still here.", suggestion=suggestion).split("\n")


@pytest.mark.parametrize("line,safe", [
    ("Sort the photos is due Friday.", "• Reminder: Sort the photos."),
    ("Sort the photos by tomorrow.", "• Reminder: Sort the photos."),
    ("Sorting the photos is overdue.", "• Reminder: Sort the photos."),
    ("Sort the photos today if it stays quiet.", "• Sort the photos today if it stays quiet."),
])
def test_an_undated_item_gains_no_deadline(data_dir, line, safe):
    assert safe in sent(data_dir, "brief", UNDATED, line).split("\n")


@pytest.mark.parametrize("line,safe", [
    ("Book the car service today.", "Reminder: Book the car service — due Fri Jan 8."),
    ("Book the car service by Thursday.", "Reminder: Book the car service — due Fri Jan 8."),
    ("Book the car service by Friday.", "Book the car service by Friday."),
    ("The car service isn't due until Friday, so today can stay light.",
     "The car service isn't due until Friday, so today can stay light."),
    ("Book the car service today. Want a list of garages?",
     "Reminder: Book the car service — due Fri Jan 8. Want a list of garages?"),
    ("The car service still needs booking. Is tomorrow a good day for it?",      # as before: only the question goes
     "The car service still needs booking."),
])
def test_ordinary_check_in_has_the_same_check(data_dir, line, safe):
    setup(data_dir, rhythm_mode=None)
    tg = FakeTelegram()
    run(et(2027, 1, 6, 9, 0), sources(CAR), Routed([decision("offer", CAR["ref"], line)]), tg)
    assert tg.texts()[0].split("\n")[0] == f"[H1] {safe}"


def test_ordinary_check_in_about_an_event(data_dir):
    setup(data_dir, rhythm_mode=None)
    tg = FakeTelegram()
    run(et(2027, 1, 6, 9, 0), sources(DENTIST), Routed([
        decision("offer", DENTIST["ref"], "Dentist checkup today at 9:30 AM.")]), tg)
    assert tg.texts()[0].startswith("[H1] Dentist checkup — tomorrow at 9:30 AM.")


def test_ordinary_check_in_about_a_work_task(data_dir, tmp_path, monkeypatch):
    from imsg_helpers import FakeImsg, write_binding
    setup(data_dir, rhythm_mode=None)
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    write_binding(data_dir.parent, fake, fallback="telegram")
    fake.set({"send": {"ok": "G1"}})
    audit = task("w", "2027-01-08", lane="work", title="Order the binders")
    run(et(2027, 1, 6, 9, 0), sources(audit), Routed([
        decision("offer", audit["ref"], "Order the binders today.", lane="work")]), FakeTelegram())
    assert q(data_dir, "SELECT text FROM offers")[0]["text"].startswith("Reminder: Order the binders — due Fri Jan 8.")


# ---------- the check itself ----------

def conflict(text, item, now=NOW, others=(), **kw):
    from ruby.am_dates import due_conflict
    return due_conflict(text, [item], now, others, **kw)


@pytest.mark.parametrize("item,line", [
    (CAR, "Book it tonight."), (CAR, "It is due tomorrow."), (CAR, "It is overdue."), (CAR, "It was due yesterday."),
    (CAR, "It is due Thursday."), (CAR, "It is due next Friday."), (CAR, "It is due in 3 days."), (CAR, "Due in a week."),
    (CAR, "It is due the day after tomorrow, Thursday."), (CAR, "It is due January 9."), (CAR, "Due 9 January."),
    (CAR, "Due 2027-01-09."), (CAR, "Due Friday, 9 January."), (CAR, "Due Friday, which is tomorrow."),
    (CAR, "Due Friday (tomorrow)."), (CAR, "It was due Friday."), (CAR, "It is due today or Friday."),
    (CAR, "Must be booked today, though it's due Friday."), (CAR, "Not due Friday."), (CAR, "Due today at 9 AM."),
    (CAR, "It is due Friday, and today is the deadline."), (CAR, "It is one day overdue."), (CAR, "Due this evening."),
    (CAR, "Due by the end of the day."), (CAR, "Due January 8, 2026."), (CAR, "Due February 30."),
    (FORM, "It is due Monday."), (FORM, "It is three days overdue."), (FORM, "It is not overdue."),
    (LEASE, "It is due Friday."), (LEASE, "It is due this Friday."), (CAKE, "It is due last Monday."),
    (DRILL, "Return it tomorrow, today is packed."), (DRILL, "It is not due today."),
    (DENTIST, "Dentist checkup today, so a light day tomorrow."), (REVIEW, "The tax review was last night."),
    (CAR, "Due Thu."), (CAR, "Due Thursday, 8 January."), (CAR, "Book it by Thursday, before Friday comes."),
    (task("m", "2027-01-13", title="Water the plants"), "It is due this Wednesday."),
    (DENTIST, "The checkup is due Friday, and tomorrow is when you go."), (DENTIST, "The checkup moved to Friday."),
])
def test_contradictions(item, line):
    assert conflict(line, item) is item


@pytest.mark.parametrize("item,line", [
    (CAR, "It is due Friday."), (CAR, "Due this Friday, Jan 8."), (CAR, "Due 8 January 2027."), (CAR, "Due in two days."),
    (CAR, "Due the day after tomorrow."), (CAR, "Due 2027-01-08."), (CAR, "It is not due today."), (CAR, "Not due until Friday."),
    (CAR, "Call today; it's due Friday."), (CAR, "It's due Friday, not today."), (CAR, "Due within 3 days."),
    (CAR, "Aim to book by Thursday; it's due Friday."), (CAR, "Book it today, before it's overdue; it's due Friday."),
    (CAR, "Sam emailed yesterday about it."), (CAR, "Rain is likely today, so a good one for indoors."),
    (CAR, "Tomorrow is packed, so a call first would help."), (CAR, "Do it before tomorrow's meeting."),
    (CAR, "The garage is shut every Thursday."), (CAR, "Not overdue yet."),
    (FORM, "It was due Monday."), (FORM, "Overdue since Monday."), (FORM, "Two days overdue."), (FORM, "It was due 2 days ago."),
    (FORM, "Overdue; send it today."), (LEASE, "It is due next Friday."), (CAKE, "It is due next Monday."),
    (DRILL, "Return it today, tomorrow is packed."), (DRILL, "It is due tonight."), (DRILL, "Due by end of day."),
    (DENTIST, "Dentist checkup tomorrow; pack the forms tonight."), (DENTIST, "It is on Thursday at 9:30 AM."),
])
def test_no_contradiction(item, line):
    assert conflict(line, item) is None


@pytest.mark.parametrize("item,line", [
    # words that point elsewhere never excuse the item's own day
    (CAR, "Sam said it's tomorrow."), (CAR, "The form slipped, so it is overdue."), (CAR, "Before lunch, it is overdue."),
    (CAR, "The renewal closed yesterday."), (DRILL, "The errand is due Friday, so today is optional."),
    (task("h", "2027-01-08", title="Check the heat"), "Check the heat today."),
    (cal("d", "2027-01-08T09:30:00-05:00"), "Get ready for tomorrow's appointment."),
    (CAR, "It is due Friday; the car service is due today."), (CAR, "Overdue by 2 days."), (FORM, "Overdue for three days."),
    (CAR, "It is due in a couple of days, or a couple of weeks from now."), (CAR, "Two weeks left on it."),
    (CAR, "Tomorrow is the final deadline."),
])
def test_excuses_are_narrow(item, line):
    assert conflict(line, item) is item


@pytest.mark.parametrize("item,line", [
    (CAR, "You're free after 4 PM today, and it's due Friday."), (CAR, "Two days left on it."), (CAR, "Due in a couple of days."),
    (CAR, "Call today, since Friday is the due date."), (CAR, "The garage is closed today; it's due Friday."),
    (CAR, "Added on Monday, due Friday."), (FORM, "It should have gone out on Monday."), (FORM, "Overdue by 2 days."),
    (FORM, "Open since Monday, now overdue."), (CAR, "Due Friday, a day before the sun and Sat nav talk is over."),
    (dict(DRILL, overdue=True), "It is overdue."), (task("e", "2027-01-06T07:00:00-05:00"), "It is overdue."),
    (CAR, "The booking sat in the pile."), (REVIEW, "Tax review is today; the library books are overdue."),
    (DENTIST, "The checkup is tomorrow; the claim form is due Friday."), (DRILL, "Return it by 5 PM, tonight at the latest."),
    (task("m", "2027-01-13", title="Water the plants"), "It is due Wednesday."),      # said on a Wednesday: next week's
])
def test_everyday_wording_is_left_alone(item, line):
    assert conflict(line, item) is None


def test_other_items_in_the_same_line():
    photo = task("photo", "2027-01-20", title="Library card photo")
    assert conflict("Library card renewal is due tomorrow.", CARD, others=[photo]) is None
    assert conflict("The drill is due today and the water bill tomorrow.", DRILL, others=ALL) is None
    assert conflict("Return the drill today, before the dentist checkup tomorrow.", DRILL, others=ALL) is None
    assert conflict("Water bill due tomorrow; Example Power is due today.", WATER, others=ALL) is None
    assert conflict("Return the drill today; the water bill is due today too.", DRILL, others=ALL) is WATER
    assert conflict("The water bill and Example Power are due today.", WATER, others=ALL) is WATER
    assert conflict("The form goes with the dentist checkup, so it's due tomorrow.", FORM, others=ALL) is FORM
    assert conflict("Sign it at tomorrow's tax review; it's due next Friday.", LEASE, others=ALL) is REVIEW
    assert conflict("Return the drill today and renew your library card by Friday.", DRILL, others=ALL) is CARD


def test_a_day_in_the_items_own_title_is_a_name():
    item = task("n", "2027-01-08", title="Send the Monday report")
    assert conflict("Send the Monday report.", item) is None and conflict("Send the Monday report by Friday.", item) is None
    assert conflict("Send the Monday report by Monday.", item) is item
    today = task("n", "2027-01-08", title="Today")
    assert conflict("It is due today.", today) is today      # a title that is only a day hides nothing


def test_todoist_deadline_is_a_right_day_too():
    item = dict(CAR, deadline="2027-01-12")
    assert conflict("Book the car service; the deadline is Tuesday.", item) is None


def test_done_item_may_say_when_it_was_done():
    done = dict(CAR, wrap_status="done")
    assert conflict("The car service got sorted today.", done) is None
    assert conflict("The car service, due today, is off the list.", done) is done


def test_multi_day_event():
    trip = cal("trip", "2027-01-05", title="School trip", end="2027-01-08", all_day=True)
    assert conflict("School trip today.", trip) is None and conflict("School trip until Thursday.", trip) is None
    assert conflict("School trip is on Friday.", trip) is trip      # an all-day end is the day after


@pytest.mark.parametrize("now,right,wrong", [
    (et(2026, 12, 31, 23, 59), "tomorrow", "today"), (et(2027, 1, 1, 0, 1), "today", "tomorrow"),
    (et(2026, 12, 31, 23, 59), "January 1", "December 31"), (et(2027, 1, 2, 0, 0), "yesterday", "today"),
    (et(2026, 12, 30, 12, 0), "in two days", "in three days"),
])
def test_midnight_and_year_end(now, right, wrong):
    item = task("y", "2027-01-01", title="Pay the storage fee")
    assert conflict(f"It is due {right}.", item, now) is None
    assert conflict(f"It is due {wrong}.", item, now) is item


def test_days_are_judged_in_rubys_saved_zone(data_dir):
    """03:30Z on the 8th is still the 7th in New York and already the 8th in Kolkata."""
    from ruby import schedule
    item = task("z", "2027-01-08T03:30:00+00:00", title="Join the call")
    at = datetime(2027, 1, 7, 12, 0, tzinfo=timezone.utc)
    assert conflict("It is due today.", item, schedule.to_local(at)) is None
    with schedule.scoped({"timezone": "Asia/Kolkata"}):
        assert conflict("It is due today.", item, schedule.to_local(at)) is item
        assert conflict("It is due tomorrow.", item, schedule.to_local(at)) is None


def test_a_deadline_the_undated_item_states_itself():
    letter = mail(3, "School form needed by Friday")
    letter["received"] = "2027-01-04T08:10:00-05:00"
    assert conflict("The school form is due Friday.", letter) is None
    assert conflict("The school form is due Thursday.", letter) is letter
    late = dict(letter, subject="Due today", received="2027-01-05T03:30:00+00:00")      # still the 4th in New York
    assert conflict("It is due today.", late) is late and conflict("It is due Monday.", late) is late
    assert conflict("It was due January 4.", late) is None
    note = dict(task("n", "2027-01-06", title="Reply to the landlord by 12 January 2027"), due=None)
    assert conflict("Reply to the landlord by Tuesday.", note) is None
    assert conflict("Reply to the landlord by Monday.", note) is note
    weather = dict(UNDATED, source="weather", ref="weather:x", title="Rain")
    assert conflict("Rain by Friday.", weather) is None


def test_plan_wording():
    def plan(text, *slid):
        from ruby.am_dates import due_conflict
        return due_conflict(text, list(slid), NOW, ALL, plan=True)
    assert plan("Return the drill tomorrow.", DRILL) is None
    assert plan("Finish it by tomorrow.", DRILL) is DRILL and plan("Finish it tomorrow.", DRILL) is None
    assert plan("It's due today.", DRILL, FORM) is None      # one of the open items is
    assert plan("Both are due tomorrow.", DRILL, FORM) is not None
    assert plan("Both are due today.", DRILL, POWER) is None
    assert plan("Buy milk before Saturday.", DRILL) is None
    assert plan("Dentist checkup today, so leave early.", DRILL) is DENTIST
    assert plan("Lay out the papers for today's dentist checkup.", DRILL) is DENTIST
    assert plan("The dentist checkup is on Friday.", DENTIST) is DENTIST
    assert plan("Drop the drill off tomorrow, when it's due.", DRILL) is DRILL
    assert plan("Renew the library card on Friday, the day it's due.", DRILL) is CARD
    assert plan("Pay Example Power tomorrow, which is the due date.", DRILL) is POWER
    assert plan("Return the drill and renew the library card on Friday, both are due then.", DRILL) is CARD
    assert plan("Return the drill tonight. It's due tomorrow.", FORM) is DRILL


# ---------- after review ----------

def _wrap(data_dir, suggestion, line="The school form is in."):
    """A wrap-up where the school form is finished and the drill (due today) is still open."""
    setup(data_dir)
    tg = FakeTelegram()
    run(NOW, sources(FORM, DRILL), Routed(rhythm_docs=[rdoc("brief")]), FakeTelegram())
    run(et(2027, 1, 6, 14, 30), sources(DRILL), Routed(rhythm_docs=[rdoc("wrap", [
        (FORM["ref"], line), (DRILL["ref"], "The drill is still here.")], suggestion=suggestion)]), tg)
    return tg.texts()[0]


@pytest.mark.parametrize("suggestion", ["The school form is in; you should hear back by Friday.",
                                        "You sent the school form, and it should be answered by Monday."])
def test_a_suggestion_about_a_finished_item_is_no_due_day(data_dir, suggestion):
    assert f"Next: {suggestion}" in _wrap(data_dir, suggestion)


def test_a_finished_item_is_never_suggested_again(data_dir):
    text = _wrap(data_dir, "The school form was due Friday and is already in.")
    assert "Next:" not in text and "due Friday" not in text and "The school form is in." in text


def test_the_same_reminder_is_not_sent_twice(data_dir):
    twice = sent(data_dir, "wrap", DRILL, "The drill is due tomorrow.", suggestion="Return the drill, it's due tomorrow.")
    assert twice.count("Return the drill — due today.") == 1


TRIP = cal("ski", "2027-01-07", title="Ski trip", end="2027-01-10", all_day=True)      # Thursday to Saturday
CONF = cal("conf", "2027-01-05", title="Design conference", end="2027-01-08", all_day=True)      # began yesterday


@pytest.mark.parametrize("item,line", [
    (TRIP, "Ski trip starts Friday."), (TRIP, "Ski trip starts Friday, so pack tomorrow."),
    (TRIP, "Ski trip ends Friday."), (TRIP, "The ski trip leaves on Friday."), (TRIP, "The ski trip leaves Friday, so pack tomorrow."), (TRIP, "Ski trip begins Friday at 8 AM."),
    (CONF, "Design conference starts tomorrow."), (CONF, "Design conference ends today."),
])
def test_first_and_last_day_of_an_event(item, line):
    assert conflict(line, item) is item


@pytest.mark.parametrize("item,line", [
    (TRIP, "Ski trip starts tomorrow."), (TRIP, "Ski trip ends Saturday."), (TRIP, "Ski trip starts tomorrow and ends Saturday."),
    (TRIP, "You're on the ski trip Friday."), (CONF, "Design conference started yesterday."),
    (TRIP, "The ski trip leaves tomorrow."), (TRIP, "Everyone from the ski trip leaves Saturday."),      # out, or home
    (CONF, "Design conference is on today."), (CONF, "Design conference ends tomorrow."),
])
def test_right_first_and_last_day(item, line):
    assert conflict(line, item) is None


def test_a_date_far_ahead_is_read_in_the_items_year():
    far = task("tax", "2027-10-02", title="File the extension")
    assert conflict("The extension is due October 2.", far) is None
    assert conflict("The extension is due October 3.", far) is far
    old = task("old", "2026-01-08", title="File the extension", overdue=True)      # a year ago, not in two days
    assert conflict("The extension is due January 8.", old) is old


def test_a_title_with_invisible_characters_is_not_sent(data_dir):
    odd = task("odd", "2027-01-08", title="Pay the\u202e car service")
    text = sent(data_dir, "brief", odd, "The car service is due today.", records=[odd, DRILL])
    assert "\u202e" not in text and "due today" not in text
