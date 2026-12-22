"""F13: the code-built ``Reminder:`` lead writes the due for a person, and a question that states an unsupported
deadline is rewritten like an offer.

1. The lead printed the record's raw timestamp ("— due 2026-12-21 08:15:00-05:00"). It now says "— was due today at
   8:15 AM", "— due tomorrow", "— was due Wed Dec 16" ..., computed from the record and the check's local time only
   (``offer_text._due_text``), in the day suggestions' day format (``actions._day``). The evidence check still skips
   exactly that lead and nothing else (``judge_tick._without_reminder``), and the lead passes the pressure guard and
   the validator.
2. A question whose deadline clause the evidence check refuses ended ``failed`` / ``validator:unconfirmed_deadline``.
   For an item the guard may rewrite, the refused clause now goes (``offer_text.without_unsupported``), the lead names
   the item (a bill by its payee) with its due, the model's question follows and the final text is checked again
   (``offer_text.lead_question``). Nothing asked is left: silent ``guard_unsupported``. Reservation and conflict
   claims, WORK-lane items and health questions are not rewritten.

Tick tests drive ``tick.run`` with real Controls v4 files, a fake clock, a fake model and a fake Telegram. The model
texts keep the structure of what the real run produced; names and details are invented. No network, no model.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from acting_helpers import T0, rec
from judge_helpers import bill, cal, decision
from send_helpers import FakeTelegram
from test_day_suggestion import q, qroot, setup  # noqa: F401
from test_level_tick import wake_state
from test_tuning_r2 import NO_DEADLINE, offer, one_tick, texts, world
from ruby import judge_tick, offer_text, schedule_evidence, validate

ET = ZoneInfo("America/New_York")
TITLE = "File and pay Shop sales tax — November 2026"
ASK = "Want me to bump it to top priority?"
NOTE = "(Practice: I would set 1 Todoist task to p1; nothing changes.)"
TAG = re.compile(r"^\[H\d+\] ")


def sent(tg):
    """What the user read in each text, without the sender's first-texts onboarding note."""
    return [t.split("\n\n")[0] for t in tg.texts()]


def et(*a):
    return datetime(*a, tzinfo=ET)


def task(due, has_time=True, title=TITLE):
    return {"source": "todoist", "ref": "todoist:1", "lane": "personal", "title": title, "due": due,
            "due_has_time": has_time, "overdue": False}


MON = et(2026, 12, 21, 10, 30)   # Monday 2026-12-21 10:30 ET (15:30 UTC)

# (record due, due_has_time, check time, the due as the lead writes it)
TABLE = [
    ("2026-12-21T08:15:00-05:00", True, et(2026, 12, 21, 7, 0), "due today at 8:15 AM"),          # later today
    ("2026-12-21T08:15:00-05:00", True, MON, "was due today at 8:15 AM"),                         # earlier today
    ("2026-12-21T08:15:00", True, MON, "was due today at 8:15 AM"),                               # no offset: local
    ("2026-12-21T12:00:00-05:00", True, MON, "due today at 12:00 PM"),
    ("2026-12-20T11:30:00-05:00", True, MON, "was due yesterday at 11:30 AM"),
    ("2026-12-20", False, MON, "was due yesterday"),
    ("2026-12-16", False, MON, "was due Wed Dec 16"),
    ("2026-12-10T09:00:00-05:00", True, MON, "was due Thu Dec 10 at 9:00 AM"),                    # > a week past
    ("2026-12-01", False, MON, "was due Tue Dec 1"),
    ("2026-12-21", False, et(2026, 12, 21, 23, 59), "due today"),                                 # date-only: no time
    ("2026-12-21T00:00:00", False, MON, "due today"),                                             # due_has_time false
    ("2026-12-22", False, MON, "due tomorrow"),
    ("2026-12-25T15:00:00-05:00", True, MON, "due Fri Dec 25 at 3:00 PM"),
    ("2027-01-04", False, MON, "due Mon Jan 4"),
    # midnight edges
    ("2026-12-22T00:00:00-05:00", True, et(2026, 12, 21, 23, 59), "due tomorrow at 12:00 AM"),
    ("2026-12-22T00:00:00-05:00", True, et(2026, 12, 22, 0, 0), "due today at 12:00 AM"),
    ("2026-12-22T00:00:00-05:00", True, et(2026, 12, 22, 0, 1), "was due today at 12:00 AM"),
    ("2026-12-21T23:59:00-05:00", True, et(2026, 12, 22, 0, 1), "was due yesterday at 11:59 PM"),
    ("2026-12-21", False, et(2026, 12, 22, 0, 0), "was due yesterday"),
    # the UTC date differs from the local date
    ("2026-12-22T03:30:00+00:00", True, MON, "due today at 10:30 PM"),                            # due: Dec 22 UTC
    ("2026-12-21", False, et(2026, 12, 21, 21, 0), "due today"),                                  # check: Dec 22 UTC
    ("2026-12-22", False, et(2026, 12, 21, 21, 0), "due tomorrow"),
    # another zone: read on the check's own clock
    ("2026-12-21T20:00:00-05:00", True, datetime(2026, 12, 22, 9, 0, tzinfo=ZoneInfo("Asia/Tokyo")),
     "due today at 10:00 AM"),
]


# ================================================================ fix 1: the lead's due, written for a person

@pytest.mark.parametrize("due,has_time,now,phrase", TABLE, ids=[f"{d}@{n:%m%d-%H%M%z}" for d, _, n, _ in TABLE])
def test_the_lead_writes_the_due_for_a_person(due, has_time, now, phrase):
    item = task(due, has_time)
    lead = f"Reminder: {TITLE} — {phrase}."
    # every builder writes the same lead: the F9 rename and the guard's own fallback
    assert offer_text.name_item(ASK, item=item, now=now) == (f"{lead} {ASK}", "renamed")
    assert offer_text.review("", item=item, annotation={}, action_bound=False, want_ask=False, now=now)[0] == lead
    # the evidence check skips exactly this lead, at this check time
    assert judge_tick._without_reminder(f"{lead} {ASK}", item, now) == ASK
    # the lead passes the pressure / dated-task guard unchanged, and the validator
    assert offer_text.review(f"{lead} {ASK}", item=item, annotation={}, action_bound=True, want_ask=False,
                             now=now) == (f"{lead} {ASK}", False, ())
    assert validate.validate(f"{lead} {ASK}", kind="offer", item=item, records=[item]).ok


def test_a_bill_lead_names_its_payee_with_its_due():
    item = {**bill("loan", "2026-12-16", payee="Shop loan"), "amount": 66.01}
    assert offer_text.name_item("Did it go out?", item=item, now=MON) == (
        "Reminder: Shop loan — was due Wed Dec 16. Did it go out?", "renamed")


def test_no_timestamp_survives_in_any_lead():
    for due, has_time, now, _ in TABLE:
        lead = offer_text.review("", item=task(due, has_time), annotation={}, action_bound=False, want_ask=False,
                                 now=now)[0]
        assert not re.search(r"\d{4}-\d\d-\d\d|\d\d:\d\d:\d\d|[+-]\d\d:\d\d", lead), lead


@pytest.mark.parametrize("head", [
    f"Reminder: {TITLE} — due 2026-12-21 08:15:00-05:00.",       # the old wording
    f"Reminder: {TITLE} — due tomorrow at 8:15 AM.",             # same shape, a false due
    f"Reminder: {TITLE} — due today at 8:15 AM.",                # the lead of another check time (before 8:15)
    f"Reminder: {TITLE} — was due today at 9:15 AM.",            # same shape, another clock
    "Reminder: File the Shop payroll — was due today at 8:15 AM.",   # same shape, another item
], ids=["old_iso", "false_day", "other_check_time", "false_clock", "other_item"])
def test_a_model_written_sentence_in_the_lead_shape_is_still_checked(head):
    item = {**task("2026-12-21T08:15:00-05:00"), "_today": MON.date()}
    text = f"{head} {ASK}"
    assert judge_tick._without_reminder(text, item, MON) == text        # not exempted
    assert schedule_evidence.refusal(text, item, [item]) == "unconfirmed_deadline"
    # the real lead at this check time is exempted, and only the lead
    lead = f"Reminder: {TITLE} — was due today at 8:15 AM."
    assert judge_tick._without_reminder(f"{lead} {head}", item, MON) == head


# the run shapes: T0 is Friday 2026-11-27 09:00 ET; the check runs at 10:30
CHECK = T0 + timedelta(minutes=90)
TAX = {**rec(110, TITLE, due="2026-11-27T08:15:00-05:00"), "due_has_time": True, **NO_DEADLINE}
RIVERTON = {**rec(111, "Schedule interview for Riverton", due="2026-11-26"), **NO_DEADLINE}
EX2 = ("The November Shop sales tax filing was due at 8:15 this morning and is still open, with several other Shop "
       "items due today too. Want me to bump it to top priority so it doesn't get lost behind them?")
EX3 = ("Still open from earlier: scheduling the Riverton interview is past due, and the Riverton cleaner role is still "
       "unfilled. Want me to bump it to highest priority?")


@pytest.mark.parametrize("record,text,want", [
    (TAX, EX2, f"[H1] Reminder: {TITLE} — was due today at 8:15 AM. Want me to bump it to top priority so it doesn't "
               f"get lost behind them? {NOTE}"),
    (RIVERTON, EX3, f"[H1] Reminder: Schedule interview for Riverton — was due yesterday. Want me to bump it to "
                    f"highest priority? {NOTE}"),
], ids=["timed_with_offset", "date_only"])
def test_the_sent_lead_says_the_due_in_words_in_pilot_at_max(data_dir, qroot, record, text, want):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    row, _ = one_tick(data_dir, offer(text, ref=record["ref"], priority="p1"), {"todoist": [TAX, RIVERTON]},
                      now=CHECK, telegram=tg)
    assert (row["decision"], row["reason"], row["outcome"]) == ("offer", "sent", "sent"), row
    assert sent(tg) == [want]


# ================================================================ fix 2: a question that states a deadline

LOAN = {**bill("loan", "2026-11-16", payee="Shop loan"), "amount": 66.01}
LOANQ = ("The Shop loan payment of $66.01 due the 16th is still showing unpaid — did that one go out, or is it still "
         "open?")
TAXQ = "Shop November sales tax was due at 8:15 this morning — do you still plan to file it today?"


def ask(ref, text, category="finance", topic="loan"):
    d = decision("question", ref, text)
    d.update(question_category=category, question_topic=topic)
    return d


def item_of(record, now=CHECK):
    return {**record, "_today": now.date()}


def test_the_question_rewrite_keeps_the_question_and_leads_with_the_record():
    loan = item_of(LOAN)
    assert schedule_evidence.refusal(LOANQ, loan, [loan]) == "unconfirmed_deadline"
    kept = offer_text.without_unsupported(LOANQ, item=loan, records=[loan])
    assert kept == "Did that one go out, or is it still open?"            # the amount sentence went with the claim
    assert offer_text.lead_question(kept, item=loan, now=CHECK) == (
        "Reminder: Shop loan — was due Mon Nov 16. Did that one go out, or is it still open?", "renamed")
    assert offer_text.lead_question("It is a short job.", item=loan, now=CHECK) == ("", "unsupported_only")
    rent = item_of({**rec(104, "Pay rent today", due="2026-11-27"), **NO_DEADLINE})
    assert offer_text.lead_question("Did it go out?", item=rent, now=CHECK) == ("", "unnamed")


@pytest.mark.parametrize("record,text,want", [
    (LOAN, LOANQ, "[H1] Reminder: Shop loan — was due Mon Nov 16. Did that one go out, or is it still open?"),
    (TAX, TAXQ, f"[H1] Reminder: {TITLE} — was due today at 8:15 AM. Do you still plan to file it today?"),
], ids=["bill", "task"])
def test_a_question_with_an_unsupported_deadline_is_rewritten_and_sent(data_dir, qroot, record, text, want):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    row, _ = one_tick(data_dir, ask(record["ref"], text), {"todoist": [TAX], "bills": [LOAN]}, now=CHECK,
                      telegram=tg)
    assert (row["decision"], row["reason"], row["outcome"]) == ("question", "sent", "sent"), row
    assert sent(tg) == [want]
    assert "$66.01" not in tg.texts()[0] and "this morning" not in tg.texts()[0]
    assert TAG.sub("", want) == texts(data_dir)[0]
    item = item_of(record)
    assert schedule_evidence.refusal(judge_tick._without_reminder(TAG.sub("", want), item, CHECK), item,
                                     [item]) is None
    # the question rules record it as before: category, topic and item
    assert [(r["item_ref"], r["category"], r["topic"], r["state"])
            for r in q(data_dir, "SELECT item_ref, category, topic, state FROM questions")] == [
        (record["ref"], "finance", "loan", "asked")]


def test_the_question_rewrite_is_the_same_in_practice_mode(data_dir):
    world(data_dir)
    row, _ = one_tick(data_dir, ask("bill:loan", LOANQ), {"bills": [LOAN]}, now=CHECK)
    assert (row["decision"], row["reason"], row["outcome"]) == ("question", "shadow_prepared", "prepared"), row
    assert texts(data_dir) == ["Reminder: Shop loan — was due Mon Nov 16. Did that one go out, or is it still open?"]


@pytest.mark.parametrize("text", [
    "Is the Shop November sales tax still due at 8:15 this morning?",                 # the question itself is refused
    "Shop November sales tax was due at 8:15 this morning and is still open.",        # nothing asked
    "Shop November sales tax was due at 8:15 this morning. It is a short job.",       # what is left asks nothing
], ids=["question_refused", "claim_only", "no_question_left"])
def test_a_question_whose_question_part_goes_ends_silent(data_dir, qroot, text):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    row, _ = one_tick(data_dir, ask("todoist:110", text, "preference", "tax"), {"todoist": [TAX]}, now=CHECK,
                      telegram=tg)
    assert (row["decision"], row["reason"], row["outcome"]) == ("question", "guard_unsupported", "dropped"), row
    assert not row.get("validator_rule")
    assert tg.calls == [] and texts(data_dir) == [] and q(data_dir, "SELECT id FROM questions") == []
    assert wake_state(data_dir) is None              # not consumed: a later check can still judge the item


def test_a_question_about_an_item_the_lead_cannot_name_ends_unnamed(data_dir, qroot):
    # F9: a title that reads as pressure is never echoed; as for an offer, a judged silence (the wake advances)
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    rent = {**rec(104, "Pay rent today", due="2026-11-27"), **NO_DEADLINE}
    row, _ = one_tick(data_dir, ask("todoist:104", "The rent was due this morning — did it go out?", "finance",
                                    "rent"), {"todoist": [rent]}, now=CHECK, telegram=tg)
    assert (row["decision"], row["reason"], row["outcome"]) == ("question", "guard_unnamed", "dropped"), row
    assert tg.calls == [] and texts(data_dir) == [] and wake_state(data_dir) is not None


@pytest.mark.parametrize("text,rule", [
    ("The sales tax filing is booked for Friday at 7 pm — do you still want that slot?", "unconfirmed_reservation"),
    ("The sales tax filing overlaps your dentist checkup — which one should move?", "unconfirmed_conflict"),
    ("Shop November sales tax was due at 8:15 this morning, and Friday 7 pm is reserved for it. Do you still plan "
     "to file it today?", "unconfirmed_deadline"),
], ids=["reservation", "conflict", "deadline_and_reservation"])
def test_a_question_with_a_reservation_or_conflict_claim_still_fails(data_dir, qroot, text, rule):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    dentist = cal("dentist", "2026-11-27T11:00:00-05:00", end="2026-11-27T12:00:00-05:00")
    row, _ = one_tick(data_dir, ask("todoist:110", text, "preference", "tax"),
                      {"todoist": [TAX], "calendar": [dentist]}, now=CHECK, telegram=tg)
    assert (row["reason"], row["outcome"]) == ("validator:" + rule, "failed"), row
    assert tg.calls == [] and texts(data_dir) == []


def test_a_work_lane_question_with_an_unsupported_deadline_still_fails(data_dir, qroot):
    world(data_dir)
    work = {**rec(120, "Send the Q4 vendor report", due="2026-11-27", lane="work"), **NO_DEADLINE}
    d = decision("question", "todoist:120", "The Q4 vendor report was due this morning — is it out?", lane="work")
    d.update(question_category="work", question_topic="report")
    row, _ = one_tick(data_dir, d, {"todoist": [work]}, now=CHECK)
    assert (row["reason"], row["outcome"]) == ("validator:unconfirmed_deadline", "failed"), row
    assert texts(data_dir) == []


def test_the_final_check_decides_for_a_rewritten_question(data_dir, qroot, monkeypatch):
    # a strip that leaves the claim in: the evidence check on the final text refuses before any sender
    monkeypatch.setattr(offer_text, "without_unsupported", lambda text, **kw: text)
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    row, _ = one_tick(data_dir, ask("todoist:110", TAXQ, "preference", "tax"), {"todoist": [TAX]}, now=CHECK,
                      telegram=tg)
    assert (row["reason"], row["outcome"], row["validator_rule"]) == (
        "validator:unconfirmed_deadline", "failed", "unconfirmed_deadline"), row
    assert tg.calls == [] and texts(data_dir) == []


REFILL = {**rec(130, "Refill the sertraline prescription", due="2026-11-26"), **NO_DEADLINE}
REFILLQ = "The refill was due yesterday — did you manage to pick it up?"


def test_a_health_question_never_gains_a_lead(data_dir, qroot):
    # control: the same question in another category is rewritten with the lead, which names the medicine
    item = item_of(REFILL)
    kept = offer_text.without_unsupported(REFILLQ, item=item, records=[item])
    assert kept == "Did you manage to pick it up?"
    assert "sertraline" in offer_text.lead_question(kept, item=item, now=CHECK)[0]
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    row, _ = one_tick(data_dir, ask("todoist:130", REFILLQ, "health", "refill"), {"todoist": [REFILL]}, now=CHECK,
                      telegram=tg)
    assert (row["decision"], row["reason"], row["outcome"]) == ("question", "guard_unsupported", "dropped"), row
    assert tuple(row["guard_codes"]) == ("health_no_lead",)
    assert tg.calls == [] and texts(data_dir) == [] and q(data_dir, "SELECT id FROM questions") == []


def test_the_question_rules_still_hold_for_a_rewritten_question(data_dir, qroot):
    # a category cooldown (energy: one per 7 days) still holds a rewritten question
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    first, _ = one_tick(data_dir, ask("bill:loan", LOANQ, "energy", "loan"), {"todoist": [TAX], "bills": [LOAN]},
                        now=CHECK, telegram=tg)
    assert (first["reason"], first["outcome"]) == ("sent", "sent"), first
    row, _ = one_tick(data_dir, ask("todoist:110", TAXQ, "energy", "tax"),
                      {"todoist": [{**TAX, "priority": "p2"}], "bills": [LOAN]},      # a real reason (issue #24)
                      now=CHECK + timedelta(minutes=90), telegram=tg)
    assert (row["decision"], row["reason"], row["outcome"]) == ("question", "question_category_cooldown",
                                                                "dropped"), row
    assert len(tg.calls) == 1
