"""A message whose model text only says that nothing needs attention is silence, whatever the wording guard makes of it.

The wording guard replaces "Nothing urgent ..." (an urgency word the record does not support) with a deterministic
reminder, so the decision is made on the model's own text. The tests drive the real tick entry point (``tick.run``)
with a fake clock, a fake router transport (the fake model) and a fake Telegram. Names and details are invented.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from judge_helpers import cal, collectors, decision, mail, make_router, ready_script, task
from send_helpers import FakeTelegram, write_env
from test_context_judgment import go, put
from test_day_suggestion import qroot  # noqa: F401
from test_event_lookup import OTHER, SENTENCE, item as lookup_item, offer as lookup_offer, run as lookup_run
from test_event_lookup import world as lookup_world  # noqa: F401
from test_r6_work_offer import WORK_CAL, WORK_MAIL, WORK_TASK, _offer
from test_tick_judge import T0, run, setup  # noqa: F401  (setup = fixture)
from test_tuning_r2 import PERMIT, SHELVES, TEMPLATE, offer, one_tick, question, texts, world
from ruby import offer_text, store, tick

SILENT = ("failed", "validator:nothing_needed", "nothing_needed")
PERSONAL = task(1, "2026-11-23", title="Renew library card")
BUSINESS = task(2, "2026-11-23", lane="business", title="Order the shelf labels")
PERSONAL_MAIL = mail(12, "Garden club minutes", body="The minutes are attached.")
BUSINESS_MAIL = mail(13, "Shelf label proof", lane="business", body="The proof is attached.")
LATER = cal("later", "2026-11-23T15:00:00-05:00", title="Piano lesson")
SOON = cal("soon", "2026-11-23T09:30:00-05:00", title="Dentist checkup")          # 30 minutes after T0
NOTE = "(Practice: I would set 1 Todoist task to p1; nothing changes.)"


def judged(item, text, kind="offer", **extra):
    doc = {**decision(kind, item["ref"], text, lane=item["lane"]), **extra}
    if kind == "question":
        doc.update(question_category=extra.get("question_category", "preference"), question_topic="topic")
    return run(T0, {item["source"]: [item]}, ready_script(doc))[0]


def outcome(rec):
    return rec["decision"], rec["reason"], rec.get("validator_rule")


@pytest.mark.parametrize("item,name", [
    (PERSONAL, "the library card"), (PERSONAL_MAIL, "the garden club minutes"), (LATER, "the piano lesson"),
    (BUSINESS, "the shelf labels"), (BUSINESS_MAIL, "the shelf label proof"),
    (WORK_TASK, "the staffing grid"), (WORK_MAIL, "the Lakeside incident report"),
], ids=lambda v: v["ref"] if isinstance(v, dict) else "")
@pytest.mark.parametrize("text", [
    "Nothing urgent on {}.", "Nothing is urgent about {} right now.", "There's nothing urgent with {}.",
    "All quiet: nothing urgent on {} today.", "Nothing needs your attention on {}.",
    "Nothing urgent on {}. I'll keep it on the list.",
    "Nothing urgent on {}. Want me to move it?",
])
def test_a_text_that_only_says_nothing_is_urgent_is_silence_in_every_lane(setup, item, name, text):
    data = setup()
    rec = judged(item, text.format(name))
    assert outcome(rec) == SILENT, rec
    assert "render_step" not in rec and _offer(data) == []


@pytest.mark.parametrize("level", [None, *TEMPLATE])
def test_nothing_urgent_is_not_sent_in_pilot_mode_at_any_level(data_dir, qroot, level):
    world(data_dir, mode="pilot", level=level)
    tg = FakeTelegram()
    row, _ = one_tick(data_dir, offer("Nothing urgent on the garage shelves.", ref="todoist:103"),
                      {"todoist": [SHELVES]}, telegram=tg)
    assert outcome(row) == SILENT and texts(data_dir) == [] and tg.calls == [], row


@pytest.mark.parametrize("item,text", [
    (SOON, "Nothing urgent about the dentist checkup."), (SOON, NOTE), (SOON, "Reply go and I'll handle it."),
    (WORK_CAL, "Nothing urgent for the Lakeside review."), (WORK_CAL, NOTE),
])
def test_a_time_critical_item_is_never_silenced_by_it(setup, item, text):
    data = setup()
    rec = judged(item, text)
    assert (rec["decision"], rec["outcome"]) == ("offer", "prepared"), rec
    sent = _offer(data)[0]["text"]
    assert "nothing" not in sent.lower() and "Practice" not in sent and "Reply" not in sent
    assert (item["title"] if item is SOON else "Check WORK calendar.") in sent


def test_the_models_own_time_critical_flag_does_not_count(setup):
    data = setup()
    rec = judged(PERSONAL, "Nothing urgent on the library card.", time_critical=True)
    assert outcome(rec) == SILENT and _offer(data) == [], rec


@pytest.mark.parametrize("item,text,part", [
    (PERSONAL, "Nothing urgent on the library card. Do you still have the old one?", "Do you still have the old one?"),
    (PERSONAL, "Nothing urgent, but the library now takes card renewals by phone.", "Renew library card"),
    (PERSONAL, "Nothing urgent on the library card. The branch moved to Elm Square.", "moved to Elm Square."),
    (PERSONAL, "Nothing urgent except the library card.", "Renew library card"),
    (BUSINESS, "Nothing urgent, just the shelf labels.", "Order the shelf labels"),
    (BUSINESS, "Nothing urgent on the shelf labels: the printer closes at noon.", "Order the shelf labels"),
    (WORK_TASK, "Nothing urgent on the staffing grid. Two names are still missing.", "Two names are still missing."),
])
def test_a_text_that_says_more_is_still_prepared(setup, item, text, part):
    data = setup()
    rec = judged(item, text)
    assert (rec["decision"], rec["reason"]) == ("offer", "shadow_prepared"), rec
    assert part in _offer(data)[0]["text"]


def test_nothing_urgent_with_an_accepted_proposal_is_still_prepared(data_dir):
    data = world(data_dir)
    row, _ = one_tick(data, offer("Nothing urgent on the November permit.", priority="p1"), {"todoist": [PERMIT]})
    assert row["reason"] == "shadow_prepared" and row["action_outcome"] == "practice", row
    assert "(Practice: I would set" in texts(data)[0]


def test_nothing_urgent_with_a_bound_lookup_is_still_sent(lookup_world):
    row, tg, _ = lookup_run([lookup_item(), OTHER], lookup_offer("Nothing urgent on the Lantern Choir tickets."))
    assert (row["outcome"], row["lookup"]) == ("sent", "offered") and len(tg.calls) == 1, row
    assert texts(lookup_world[0])[0].endswith(" " + SENTENCE)


def test_a_work_text_the_validator_refuses_gets_no_fallback_wording_when_nothing_is_needed(setup):
    data = setup()
    review = cal("W", "2026-11-23T15:00:00-05:00", lane="work", title="Corrective action review",
                 location="Willow Annex")
    rec = judged(review, "Nothing urgent for the review at Willow Annex.")
    assert outcome(rec) == SILENT and "render_step" not in rec and _offer(data) == [], rec


def test_nothing_urgent_with_the_code_written_when_question_is_still_prepared(setup):
    data = setup()
    rec = judged(PERSONAL, "Nothing urgent on the library card.", ask_when=True)
    assert rec["reason"] == "shadow_prepared" and "?" in _offer(data)[0]["text"], rec


# ---------------------------------------------------------------- a text that is only what code writes

@pytest.mark.parametrize("item,kind", [
    (PERSONAL, "offer"), (BUSINESS, "offer"), (WORK_TASK, "offer"), (WORK_MAIL, "offer"),
    (PERSONAL, "question"), (BUSINESS, "question")], ids=lambda v: v["ref"] if isinstance(v, dict) else v)
@pytest.mark.parametrize("text", [NOTE, "Reply go and I'll set it to p1.", NOTE + " Just reply go."])
def test_a_text_that_is_only_a_note_or_reply_line_is_silence(setup, item, text, kind):
    data = setup()
    rec = judged(item, text, kind)
    assert outcome(rec) == SILENT and _offer(data) == [], rec


def test_a_note_with_an_accepted_action_leaves_the_named_reminder_and_the_codes_own_note(data_dir):
    data = world(data_dir)
    row, _ = one_tick(data, offer("(Practice: I would do it; nothing changes.)", priority="p1"),
                      {"todoist": [PERMIT]})
    assert row["reason"] == "shadow_prepared", row
    text = texts(data)[0]
    assert text.startswith("Reminder: File the November permit") and text.count("(Practice:") == 1
    assert "I would do it" not in text


def test_a_time_critical_question_that_is_only_a_note_becomes_the_reminder(setup):
    data = setup()
    rec = judged(SOON, NOTE, "question")
    assert rec["outcome"] == "prepared" and _offer(data)[0]["text"] == "Reminder: Dentist checkup.", rec


def test_a_time_critical_health_question_that_is_only_a_note_never_names_the_item(setup):
    data = setup()
    rec = judged(SOON, NOTE, "question", question_category="health")
    assert outcome(rec) == SILENT and _offer(data) == [], rec


# ---------------------------------------------------------------- the decision itself

@pytest.mark.parametrize("text", [
    "", "Nothing urgent.", "Nothing here is urgent.", "No urgent action needed.", "Nothing urgent for now.",
    "Library card: nothing urgent, no due date.", "All quiet today; nothing urgent.",
    "Just a heads-up: nothing urgent.", "Nothing urgent, it can wait.",
    "Renew library card: nothing urgent.", "Nothing urgent needs your attention.",
    "Nothing on the library card is urgent.", "Everything's quiet; nothing needs attention.",
])
def test_only_nothing_needed(text):
    assert offer_text.only_nothing_needed(text, PERSONAL)


@pytest.mark.parametrize("text", [
    "The library card is due today.", "Urgent: renew the library card.", "Nothing urgent besides the library card.",
    "Nothing urgent but the library card.",
    "Nothing urgent on the list except the library card.", "The clinic replied and nothing urgent is left.",
    "Nothing urgent on the card that arrived.", "Nothing urgent before 5 PM.", "If nothing urgent comes up, renew it.",
    "Nothing urgent on the list; the gate code is 4411.", "Nothing urgent, due Friday.", "All good.",
    "Is nothing urgent on the library card?", "Nothing required a signature last year.",
    "Nothing urgent with the card approved.", "Nothing urgent on your side, the branch replied.",
])
def test_not_only_nothing_needed(text):
    assert not offer_text.only_nothing_needed(text, PERSONAL)


def test_a_mail_is_named_by_its_subject():
    assert offer_text.only_nothing_needed("Garden club minutes: nothing urgent.", PERSONAL_MAIL)


# ---------------------------------------------------------------- "nothing urgent" beside the item itself is a message

RENT = task(3, "2026-11-23", title="Pay rent")
BANK = task(4, "2026-11-23T09:30:00-05:00", title="Call the bank")                  # due 30 minutes after T0
PASSPORT = task(5, "2026-11-20", title="Renew passport")                            # overdue
NEXT_UP = cal("next", "2026-11-23T10:15:00-05:00", title="Dentist checkup")         # in 75 minutes


@pytest.mark.parametrize("item,name", [
    (RENT, "Rent"), (BANK, "Call the bank"), (PASSPORT, "Renew passport"), (NEXT_UP, "Dentist checkup"),
    (BUSINESS, "Shelf labels"), (WORK_TASK, "Staffing grid"),
], ids=lambda v: v["ref"] if isinstance(v, dict) else "")
@pytest.mark.parametrize("text", [
    "{} today, nothing else urgent.", "{} today, nothing urgent otherwise.", "{} today. Nothing urgent.",
    "{} today - nothing else urgent.", "{} needs your attention today. Nothing else urgent.",
    "{} is still open. Nothing urgent.", "{} still open, nothing else urgent.", "Nothing else urgent today, just {}.",
    "Nothing urgent. {} today.", "Nothing urgent: {} is still open.", "Nothing urgent this morning; {} tonight.",
    "All quiet, nothing urgent. {}.", "{}, nothing urgent.", "{} today: nothing else is urgent.",
])
def test_a_nothing_urgent_clause_beside_the_item_is_still_prepared(setup, item, name, text):
    data = setup()
    rec = judged(item, text.format(name))
    assert (rec["decision"], rec["reason"]) == ("offer", "shadow_prepared") and len(_offer(data)) == 1, rec


@pytest.mark.parametrize("text", [
    "Nothing else urgent.", "Nothing else needs your attention.", "Nothing urgent until Friday.",
    "Still open today. Nothing urgent.", "Due today, nothing urgent.", "It needs your attention. Nothing urgent.",
    "Nothing urgent. I'll remind you about the library card.", "Nothing urgent. I'll check again tonight.",
    "Nothing urgent on the list today with the library card due.", "Nothing urgent in the inbox tonight library card.",
    "The library card is on track; nothing urgent.", "No urgent items, library card today.",
    "Library card. Nothing urgent. Have a good day!", "No other urgent items.", "The rest is quiet, nothing urgent.",
    "Nothing urgent from the others.", "Library card nothing urgent.", "Library card today: nothing urgent.",
    "Nothing urgent on the list with the library card due.",
])
def test_when_in_doubt_it_is_a_message(text):
    assert not offer_text.only_nothing_needed(text, PERSONAL)


@pytest.mark.parametrize("text", [
    "You have nothing urgent today.", "You've got nothing urgent.", "No urgent items today.", "No urgent tasks.",
    "No pressing matters right now.", "Nothing urgent. Have a good day!", "Nothing urgent this morning, enjoy the day.",
    "Good morning. Nothing urgent.", "Nothing that needs your attention.",
])
@pytest.mark.parametrize("item", [PERSONAL, BUSINESS, WORK_TASK], ids=lambda i: i["ref"])
def test_plain_forms_of_the_statement_are_silence(setup, item, text):
    data = setup()
    assert outcome(judged(item, text)) == SILENT and _offer(data) == []


# ---------------------------------------------------------------- local context: the model's own text decides

@pytest.mark.parametrize("text", ["Nothing urgent on the library card.", "Nothing pressing on the library card.", NOTE])
def test_nothing_urgent_is_silence_when_the_model_saw_context(setup, text):
    data = setup(judge_cfg={"read_context": True})
    put(data)
    rec, transport = go({"todoist": [PERSONAL]}, decision("offer", PERSONAL["ref"], text))
    assert outcome(rec) == SILENT and _offer(data) == [] and len(transport.posts()) == 1, rec


@pytest.mark.parametrize("item,text", [(PERSONAL, "Library card today, nothing else urgent."),
                                       (SOON, "Nothing urgent about the dentist checkup.")])
def test_a_useful_or_time_critical_answer_is_still_prepared_when_the_model_saw_context(setup, item, text):
    data = setup(judge_cfg={"read_context": True})
    put(data)
    rec, _ = go({item["source"]: [item]}, decision("offer", item["ref"], text))
    assert rec["reason"] == "shadow_prepared" and item["title"] in _offer(data)[0]["text"], rec


# ---------------------------------------------------------------- the wake: asked again only when something changes

def checks(times, text, records):
    """One tick per time, the model always answering ``text`` about the library card -> (rows, model calls)."""
    out, calls = [], 0
    for minutes in times:
        r, transport, c = make_router(ready_script(decision("offer", PERSONAL["ref"], text)))
        out.append(tick.run(now=T0 + timedelta(minutes=minutes), collectors=collectors(records(minutes)),
                            judge_router=r, clock=c.monotonic, transport=FakeTelegram()))
        calls += len(transport.posts())
    return out, calls


@pytest.mark.parametrize("text", ["Nothing urgent on the library card.", "Nothing pressing on the library card.", NOTE])
def test_an_unchanged_day_is_not_judged_again_at_every_check(setup, text):
    setup()
    out, calls = checks(range(0, 180, 30), text, lambda m: {"todoist": [PERSONAL]})
    assert calls == 1 and [r["reason"] for r in out] == ["validator:nothing_needed"] + ["no_change"] * 5


def test_a_changed_item_is_judged_again(setup):
    setup()
    out, calls = checks((0, 30, 60), "Nothing urgent on the library card.", lambda m: {
        "todoist": [PERSONAL if m < 60 else {**PERSONAL, "priority": "p1"}]})
    assert calls == 2 and out[1]["reason"] == "no_change" and "material_change" in out[2]["gate_reason"], out[2]


def test_an_item_that_becomes_time_critical_is_judged_again_and_sent(setup):
    data = setup()
    piano = cal("piano", "2026-11-23T10:45:00-05:00", title="Piano lesson")          # 105, 75, then 45 minutes away
    seen = []
    for minutes in (0, 30, 60):
        doc = decision("offer", piano["ref"], "Nothing urgent on the piano lesson.")
        r, transport, c = make_router(ready_script(doc))
        rec = tick.run(now=T0 + timedelta(minutes=minutes), collectors=collectors({"calendar": [piano]}),
                       judge_router=r, clock=c.monotonic)
        seen.append((rec["reason"], len(transport.posts())))
    assert seen == [("validator:nothing_needed", 1), ("no_change", 0), ("shadow_prepared", 1)]
    assert "Piano lesson" in _offer(data)[0]["text"]


def test_a_silence_does_not_use_up_the_wake_of_another_item_that_is_time_critical_now(setup):
    setup()
    out, calls = checks((0, 30, 60, 90), "Nothing urgent on the library card.", lambda m: {
        "todoist": [PERSONAL], "calendar": [cal("soon", "2026-11-23T09:45:00-05:00", title="Dentist checkup")]})
    # asked again while the dentist is within the hour; once it has started, one more silence settles the day
    assert calls == 3 and [r["reason"] for r in out] == ["validator:nothing_needed"] * 3 + ["no_change"]


BANK = task(2, "2026-11-23T10:15:00-05:00", title="Call the bank")


@pytest.mark.parametrize("text", ["Nothing urgent on the library card.", "Nothing pressing on the library card."])
def test_a_silence_does_not_postpone_a_task_with_a_time_later_today(setup, text):
    setup()
    out, calls = checks((0, 30, 60, 90, 120), text, lambda m: {"todoist": [PERSONAL, BANK]})
    # asked at every check until the task's time has passed; then once more as overdue, and the day is settled
    assert calls == 4 and [r["reason"] for r in out] == ["validator:nothing_needed"] * 4 + ["no_change"]


def test_a_task_with_a_time_on_another_day_does_not_keep_ruby_asking(setup):
    setup()
    later = {**BANK, "due": "2026-11-24T10:15:00-05:00"}
    out, calls = checks((0, 30, 60), "Nothing urgent on the library card.", lambda m: {"todoist": [PERSONAL, later]})
    assert calls == 1 and [r["reason"] for r in out][1:] == ["no_change"] * 2


@pytest.mark.parametrize("text", [
    "Nothing urgent on the library card or the bank call at noon.", "Nothing urgent on the library card behind schedule.",
    "Nothing urgent on the library card despite the missing form."])
def test_a_fact_inside_the_subject_is_a_message(text):
    assert not offer_text.only_nothing_needed(text, PERSONAL)


# ---------------------------------------------------------------- "the <item> can wait" beside nothing urgent (PR #29)

@pytest.mark.parametrize("text", [
    "Nothing urgent; the garage shelves can wait.",
    "The garage shelves can wait; nothing urgent.",
    "Nothing urgent; the garage shelves can wait for now.",
])
def test_nothing_urgent_with_named_item_can_wait_is_silence(data_dir, text):
    assert offer_text.only_nothing_needed(text, SHELVES)
    world(data_dir)
    row, _ = one_tick(data_dir, offer(text, ref="todoist:103"), {"todoist": [SHELVES]})
    assert outcome(row) == SILENT and texts(data_dir) == [], row


@pytest.mark.parametrize("text", [
    "The garage shelves can wait.",
    "Nothing urgent; the garage shelves can wait until Friday.",
    "Nothing urgent; the garage shelves can wait today.",
])
def test_can_wait_without_nothing_needed_or_with_a_date_is_a_message(text):
    assert not offer_text.only_nothing_needed(text, SHELVES)


# ---------------------------------------------------------------- local_only / pointer_only_template -> nothing_needed

def _seed_local_candidate(data, *, ref="scan:abc", lane="work", text="Wants the audit binder finished before Thursday",
                          due="2026-11-26", local_only=1):
    conn = store.open_store(data)
    try:
        conn.execute(
            "INSERT INTO candidates(item_ref, lane, source, status, created_at, kind, text, due, source_profile, "
            "session_ref, message_ref, confidence, local_only) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ref, lane, "session_scan", "open", store.iso(T0), "deadline", text, due, lane, "s001", "m1", 0.9,
             local_only),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("mode", ["shadow", "pilot"])
@pytest.mark.parametrize("text", [
    "Nothing urgent on the audit binder.",
    "No action needed on the audit binder.",
])
def test_local_only_work_nothing_needed_records_reason_and_advances_wake(setup, mode, text):
    data = setup(mode=mode)
    if mode == "pilot":
        write_env(data, token="000:TEST", chat="999")
    _seed_local_candidate(data)
    tg = FakeTelegram()
    r1, t1, c1 = make_router(ready_script(decision("offer", "scan:abc", text, lane="work")))
    first = tick.run(now=T0, collectors=collectors({}), judge_router=r1, clock=c1.monotonic, transport=tg)
    assert outcome(first) == SILENT, first
    assert "render_step" not in first and _offer(data) == [] and tg.calls == []
    assert len(t1.posts()) == 1
    r2, t2, c2 = make_router(ready_script(decision("offer", "scan:abc", text, lane="work")))
    second = tick.run(now=T0 + timedelta(minutes=30), collectors=collectors({}), judge_router=r2,
                      clock=c2.monotonic, transport=tg)
    assert second["reason"] == "no_change" and len(t2.posts()) == 0 and tg.calls == [], second


@pytest.mark.parametrize("text", [
    "Nothing urgent on the library card.",
    "No action needed on the library card.",
])
def test_personal_local_only_nothing_needed_records_reason_and_advances_wake(setup, text):
    setup()
    item = {**PERSONAL, "local_only": True}
    r1, t1, c1 = make_router(ready_script(decision("offer", item["ref"], text, lane="personal")))
    first = tick.run(now=T0, collectors=collectors({"todoist": [item]}), judge_router=r1, clock=c1.monotonic)
    assert outcome(first) == SILENT, first
    assert len(t1.posts()) == 1
    r2, t2, c2 = make_router(ready_script(decision("offer", item["ref"], text, lane="personal")))
    second = tick.run(now=T0 + timedelta(minutes=30), collectors=collectors({"todoist": [item]}), judge_router=r2,
                      clock=c2.monotonic)
    assert second["reason"] == "no_change" and len(t2.posts()) == 0, second
