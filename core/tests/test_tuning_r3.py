"""F12: the published schedule-evidence check (Beta 10.5) and the Cycle 15 wording guard work together.

A real model paraphrases a true deadline ("The November Shop sales tax filing was due at 8:15 this morning ...").
The evidence check accepts a "due" clause only when it names the item's title word for word, so on the merged tree
every such text ended the judgment ``failed`` / ``validator:unconfirmed_deadline`` before the wording guard could
act. Now:

- the guard removes every part of the text the evidence check refuses as an unconfirmed deadline (the evidence
  module's own clause splitting and rules decide), keeps a question or proposal that follows the claim, without a
  dangling reason fragment, and the F9 rules lead with the deterministic ``Reminder: <title> — due <due>.`` wording;
- the evidence check then runs on the final text and decides: a final text that still states an unsupported
  deadline fails as before;
- a text whose only content is the unsupported claim ends silent (``guard_unsupported``), no action is built;
- unsupported reservation and conflict claims, questions, and WORK-lane offers keep the terminal refusal.

Tick tests drive ``tick.run`` with real Controls v4 files, a fake clock, a fake model and a fake Telegram. The model
texts keep the structure of what the real run produced; names and details are invented. No network, no model.
"""
from __future__ import annotations

import re
from datetime import timedelta

import pytest

from acting_helpers import T0, rec
from judge_helpers import cal, decision
from send_helpers import FakeTelegram
from test_day_suggestion import q, qroot, setup  # noqa: F401
from test_level_tick import wake_state
from test_tuning_r2 import NO_DEADLINE, offer, one_tick, texts, world
from ruby import judge_tick, offer_text, schedule_evidence

# T0 is Friday 2026-11-27 09:00 ET; the check runs at 10:30. The tax task was due at 08:15 today and is still open.
CHECK = T0 + timedelta(minutes=90)
TAX_TITLE = "File and pay Shop sales tax — November 2026"
TAX = {**rec(110, TAX_TITLE, due="2026-11-27T08:15:00"), "due_has_time": True, **NO_DEADLINE}
RIVERTON = {**rec(111, "Schedule interview for Riverton", due="2026-11-26"), **NO_DEADLINE}
NOTE = "(Practice: I would set 1 Todoist task to p1; nothing changes.)"
TAG = re.compile(r"^\[H\d+\] ")

EX1 = ("Shop November sales tax was due at 8:15 this morning and is still open — want me to move it to tomorrow so it "
       "stops sitting overdue?")
EX2 = ("The November Shop sales tax filing was due at 8:15 this morning and is still open, with several other Shop "
       "items due today too. Want me to bump it to top priority so it doesn't get lost behind them?")
EX3 = ("Still open from earlier: scheduling the Riverton interview is past due, and the Riverton cleaner role is still "
       "unfilled. Want me to bump it to highest priority?")
CLAIM_ONLY = "Shop November sales tax was due at 8:15 this morning and is still open."


def item_of(record):
    return {**record, "_today": T0.date()}


def reschedule(ref, day):
    return {"action_type": "todoist.reschedule", "reason_ref": ref,
            "params": {"tasks": [{"ref": ref, "due_date": day}]}}


def unsupported(text, record):
    """What the evidence check says about the message as the user sees it (the code-built lead excluded)."""
    item = item_of(record)
    return schedule_evidence.refusal(judge_tick._without_reminder(TAG.sub("", text), item, CHECK), item, [item])


# ================================================================ the guard's evidence step

def test_the_guard_removes_the_refused_clauses_and_the_dangling_reason():
    item = item_of(TAX)
    assert schedule_evidence.refusal(EX1, item, [item]) == "unconfirmed_deadline"
    out = offer_text.without_unsupported(EX1, item=item, records=[item])
    assert out == "Want me to move it to tomorrow?"          # no "... so it stops sitting overdue"
    assert offer_text.without_unsupported(EX2, item=item, records=[item]) == (
        "Want me to bump it to top priority so it doesn't get lost behind them?")
    riv = item_of(RIVERTON)
    assert offer_text.without_unsupported(EX3, item=riv, records=[riv]) == "Want me to bump it to highest priority?"


def test_the_guard_leaves_supported_text_alone_and_empties_a_claim_only_text():
    item = item_of(TAX)
    for text in ("File and pay Shop sales tax — November 2026 is due at 8:15 am today. Want me to bump it?",
                 "That one is a short job.", ""):
        assert offer_text.without_unsupported(text, item=item, records=[item]) == text, text
    assert offer_text.without_unsupported(CLAIM_ONLY, item=item, records=[item]) == ""


@pytest.mark.parametrize("text", [
    "The sales tax filing is booked for Friday at 7 pm. Want me to bump it?",                 # reservation
    "Shop November sales tax was due at 8:15 this morning, and Friday 7 pm is reserved for it.",  # mixed
    "The sales tax filing overlaps your dentist checkup. Want me to move one?",               # conflict
])
def test_the_guard_does_not_rewrite_reservation_or_conflict_claims(text):
    item = item_of(TAX)
    assert offer_text.without_unsupported(text, item=item, records=[item]) is None


# ================================================================ the three run shapes are sent, rewritten

@pytest.mark.parametrize("record,text,action,kept", [
    (TAX, EX1, reschedule("todoist:110", "2026-11-28"), "(Practice: I would move"),
    (TAX, EX2, "p1", "Want me to bump it to top priority so it doesn't get lost behind them? " + NOTE),
    (RIVERTON, EX3, "p1", "Want me to bump it to highest priority? " + NOTE),
], ids=["move_tomorrow", "bump_top_priority", "riverton_bump"])
def test_the_run_shapes_are_rewritten_and_sent_in_pilot_at_max(data_dir, qroot, record, text, action, kept):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    ref = record["ref"]
    doc = (offer(text, ref=ref, priority=action) if isinstance(action, str) else
           {**offer(text, ref=ref), "proposed_action": action})
    row, _ = one_tick(data_dir, doc, {"todoist": [TAX, RIVERTON]}, now=CHECK, telegram=tg)
    assert (row["decision"], row["reason"], row["outcome"]) == ("offer", "sent", "sent"), row
    assert "unsupported" in row["guard_codes"] and row["action_outcome"] == "practice", row
    (sent,) = tg.texts()
    assert sent.startswith("[H1] Reminder: " + record["title"] + " — was due "), sent  # names the item
    assert kept in sent, sent                                                       # keeps the question / proposal
    for claim in ("this morning", "overdue", "past due", "still open", "due today too", "still unfilled"):
        assert claim not in sent.casefold(), (claim, sent)
    assert unsupported(sent, record) is None


def test_the_rewrite_is_the_same_in_practice_mode(data_dir):
    world(data_dir)
    row, _ = one_tick(data_dir, offer(EX2, ref="todoist:110", priority="p1"), {"todoist": [TAX]}, now=CHECK)
    assert (row["reason"], row["outcome"]) == ("shadow_prepared", "prepared"), row
    assert texts(data_dir) == [f"Reminder: {TAX_TITLE} — was due today at 8:15 AM. Want me to bump it to top "
                               f"priority so it doesn't get lost behind them? {NOTE}"]


# ================================================================ claim-only texts are silent, not failed

@pytest.mark.parametrize("mode", ["pilot", "shadow"])
def test_a_text_that_only_makes_the_unsupported_claim_ends_silent(data_dir, qroot, mode):
    world(data_dir, mode=mode)
    tg = FakeTelegram()
    row, _ = one_tick(data_dir, offer(CLAIM_ONLY, ref="todoist:110", priority="p1"), {"todoist": [TAX]},
                      now=CHECK, telegram=tg)
    assert (row["decision"], row["reason"], row["outcome"]) == ("offer", "guard_unsupported", "dropped"), row
    assert "action_outcome" not in row and not row.get("validator_rule")       # no action built from it
    assert tg.calls == [] and texts(data_dir) == [] and q(data_dir, "SELECT id FROM proposals") == []
    assert wake_state(data_dir) is None              # not consumed: a later check can still judge the item


def test_a_claim_only_text_leaves_the_item_eligible_for_the_next_check(data_dir, qroot):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    first, _ = one_tick(data_dir, offer(CLAIM_ONLY, ref="todoist:110"), {"todoist": [TAX]}, now=CHECK, telegram=tg)
    assert first["reason"] == "guard_unsupported", first
    later = f"{TAX_TITLE} is due today. Want me to bump it to top priority?"
    row, m = one_tick(data_dir, offer(later, ref="todoist:110", priority="p1"), {"todoist": [TAX]},
                      now=CHECK + timedelta(minutes=30), telegram=tg)
    assert len(m.posts) == 1 and (row["reason"], row["outcome"]) == ("sent", "sent"), row
    assert tg.texts()[0].startswith(f"[H1] {later} {NOTE}")


# ================================================================ still terminal

@pytest.mark.parametrize("text,rule", [
    ("The sales tax filing is booked for Friday at 7 pm. Want me to bump it to top priority?",
     "unconfirmed_reservation"),
    ("Shop November sales tax was due at 8:15 this morning, and Friday 7 pm is reserved for it. Want me to bump it "
     "to top priority?", "unconfirmed_deadline"),
    ("The sales tax filing overlaps your dentist checkup. Want me to bump it to top priority?",
     "unconfirmed_conflict"),
])
def test_an_unsupported_reservation_or_conflict_never_reaches_the_user(data_dir, qroot, text, rule):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    dentist = cal("dentist", "2026-11-27T11:00:00-05:00", end="2026-11-27T12:00:00-05:00")
    row, _ = one_tick(data_dir, offer(text, ref="todoist:110", priority="p1"),
                      {"todoist": [TAX], "calendar": [dentist]}, now=CHECK, telegram=tg)
    assert (row["reason"], row["outcome"]) == ("validator:" + rule, "failed"), row
    assert tg.calls == [] and texts(data_dir) == []


def test_a_text_the_guard_cannot_make_compliant_still_fails(data_dir, qroot):
    # each sentence alone is supported, but the evidence check reads "Saturday." as the qualifier of the due clause
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    text = f"{TAX_TITLE} is due at 8:15 a.m. Saturday. Want me to bump it to top priority?"
    item = item_of(TAX)
    assert schedule_evidence.refusal(text, item, [item]) == "unconfirmed_deadline"
    assert offer_text.without_unsupported(text, item=item, records=[item]) is None
    row, _ = one_tick(data_dir, offer(text, ref="todoist:110", priority="p1"), {"todoist": [TAX]}, now=CHECK,
                      telegram=tg)
    assert (row["reason"], row["outcome"]) == ("validator:unconfirmed_deadline", "failed"), row
    assert tg.calls == [] and texts(data_dir) == []


def test_the_final_check_decides_when_the_guard_leaves_a_claim_in(data_dir, qroot, monkeypatch):
    # a guard that removes nothing: the evidence check on the final text still refuses before the sender is reached
    monkeypatch.setattr(offer_text, "without_unsupported", lambda text, **kw: text)
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    row, _ = one_tick(data_dir, offer(EX2, ref="todoist:110", priority="p1"), {"todoist": [TAX]}, now=CHECK,
                      telegram=tg)
    assert (row["reason"], row["outcome"], row["validator_rule"]) == (
        "validator:unconfirmed_deadline", "failed", "unconfirmed_deadline"), row
    assert tg.calls == [] and texts(data_dir) == []


def test_the_recheck_after_a_brief_reads_the_text_that_is_sent(data_dir):
    # a live brief goes first; it fails, the records are collected again and the evidence is rechecked on the final
    # (rewritten) text, not on the model's raw text (which would read as ``stale_evidence``)
    import rhythm_helpers
    from test_am_group import INVALID, NOW
    rhythm_helpers.setup(data_dir)
    wire = FakeTelegram()
    tax = {**rec(110, TAX_TITLE, due="2026-11-23T07:15:00"), "due_has_time": True, **NO_DEADLINE}
    text = ("The November Shop sales tax filing was due at 7:15 this morning and is still open. Do you still plan to "
            "file it today?")
    row = rhythm_helpers.run(NOW, {"todoist": [tax]},
                             rhythm_helpers.Routed([offer(text, ref="todoist:110")], [INVALID]), wire)
    assert row["rhythm_outcome"] == "failed" and (row["reason"], row["outcome"]) == ("sent", "sent"), row
    (sent,) = wire.texts()
    assert sent.startswith(f"[H1] Reminder: {TAX_TITLE} — was due today at 7:15 AM. Do you still plan to file it "
                           "today?"), sent
    assert schedule_evidence.refusal(judge_tick._without_reminder(TAG.sub("", sent), {**tax, "_today": NOW.date()},
                                                                  NOW), {**tax, "_today": NOW.date()}, [tax]) is None


def test_a_question_with_an_unsupported_deadline_is_rewritten(data_dir, qroot):
    # F13: was "still fails"; a question is now rewritten like an offer (tests/test_tuning_r4.py)
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    d = decision("question", "todoist:110", "Shop November sales tax was due at 8:15 this morning — do you still "
                                            "plan to file it today?")
    d.update(question_category="preference", question_topic="tax")
    row, _ = one_tick(data_dir, d, {"todoist": [TAX]}, now=CHECK, telegram=tg)
    assert (row["reason"], row["outcome"]) == ("sent", "sent"), row
    assert tg.texts()[0].startswith(f"[H1] Reminder: {TAX_TITLE} — was due today at 8:15 AM. Do you still plan to "
                                    "file it today?")


def test_a_work_lane_offer_with_an_unsupported_deadline_still_fails(data_dir, qroot):
    world(data_dir)
    work = {**rec(120, "Send the Q4 vendor report", due="2026-11-27", lane="work"), **NO_DEADLINE}
    d = decision("offer", "todoist:120", "The Q4 vendor report for the client was due this morning.", lane="work")
    row, _ = one_tick(data_dir, d, {"todoist": [work]}, now=CHECK)
    assert (row["reason"], row["outcome"]) == ("validator:unconfirmed_deadline", "failed"), row
    assert texts(data_dir) == []


# ================================================================ twenty true paraphrases never fail

PARAPHRASES = [
    "The Shop sales tax filing was due at 8:15 this morning.",
    "Your November Shop sales tax was due this morning.",
    "Filing the Shop sales tax for November is past due.",
    "Shop sales tax for November: due at 8:15 today, still open.",
    "The November sales tax payment for Shop was due at 8:15.",
    "Paying the Shop sales tax was due this morning — want me to bump it to top priority?",
    "Heads up: the Shop November sales tax is overdue since 8:15 this morning.",
    "November's Shop sales tax filing is now past due.",
    "The sales tax for Shop (November) was due at 8:15 AM today and hasn't been filed.",
    "Shop sales tax, November 2026, was due at 8:15 this morning; it is still open.",
    "Your Shop sales tax return for November was due earlier today.",
    "The Shop sales tax is overdue — it was due at 8:15 this morning. Want me to bump it to top priority?",
    "Filing and paying the November Shop sales tax was due at 8:15.",
    "Today at 8:15 the Shop sales tax filing came due, and it's still open.",
    "The November 2026 Shop sales tax is past due as of 8:15 this morning. Should I bump it to top priority?",
    "Still open: the Shop sales tax filing that was due this morning at 8:15.",
    "Shop's November sales tax deadline was 8:15 this morning.",
    "The Shop sales tax (file and pay, November) is overdue.",
    "You still need to file and pay the Shop sales tax — it was due at 8:15 today. Want me to bump it to top "
    "priority?",
    "November Shop sales tax: the 8:15 deadline this morning has passed. Do you still plan to file it today?",
]


def test_there_are_twenty_paraphrases_and_the_check_refuses_every_one():
    item = item_of(TAX)
    assert len(set(PARAPHRASES)) == 20
    assert [schedule_evidence.refusal(t, item, [item]) for t in PARAPHRASES] == ["unconfirmed_deadline"] * 20


@pytest.mark.parametrize("text", PARAPHRASES)
def test_a_true_deadline_paraphrase_never_fails_the_tick(data_dir, text):
    world(data_dir)
    row, _ = one_tick(data_dir, offer(text, ref="todoist:110", priority="p1"), {"todoist": [TAX]}, now=CHECK)
    assert row["outcome"] != "failed", row
    assert row["reason"] in ("shadow_prepared", "guard_unsupported", "guard_emptied"), row
    for prepared in texts(data_dir):
        assert unsupported(prepared, TAX) is None, prepared
        assert prepared.startswith(f"Reminder: {TAX_TITLE} — was due ") or TAX_TITLE in prepared, prepared
