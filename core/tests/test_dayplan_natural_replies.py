"""Natural replies to Day Driver check-ins (``ruby.dayplan.replies`` + ``driver._natural``).

Everything goes through the real feedback path (``feedback.record_text_feedback`` -> ``driver.on_reply``) and, for
routing, through the ``ruby_feedback`` plugin's registered ``pre_gateway_dispatch`` hook. Invented world (the S16c
live world: Monday 2026-11-23, a 08:00-09:00 meeting, three invented tasks); Telegram, the calendar-executor queue and
the hands queue are fakes / temp dirs; nothing reaches a network, a model or a real profile.

Rules under test: narrow explicit aliases run exactly their legacy word's path; "still working" is never +30 and never
a move; "after lunch" (and any other time / duration Ruby cannot place precisely) is a clarifying question with no
write anywhere; nothing natural ever becomes ``go``; the legacy closed vocabulary is byte-for-byte unchanged; only the
authenticated sender's reply is handled.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from dayplan_helpers import blocks, events, item, q, run, t
from send_helpers import CHAT, FakeTelegram
from test_dayplan_live import (accept, check_msg, hands_incoming, incoming, plan_doc, plan_msg, planned, reply,  # noqa: F401
                               sent, _conn)
from test_dayplan_live import queues  # noqa: F401  (fixture)
from test_acceptance_imsg_approvals import daywatch  # noqa: F401  (fixture: Day Driver live over a bound iMessage chat)

STRANGER = "31337"
ONE = plan_doc(item("todoist:1", 30))           # one 30-minute block, 09:10-09:40 after the meeting


def _end_check(data_dir, *, accepted=True, doc=ONE):
    w, r, tg = planned(data_dir, doc=doc)
    if accepted:
        accept(data_dir)
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    return w, r, tg, check_msg(data_dir)


def _b1(data_dir):
    return [b for b in blocks(data_dir) if b["ref"] == "todoist:1"][0]


def _snapshot(data_dir, calq, handq):
    """Every place a reply could write: Ruby's day tables, proposals, grants, both queues."""
    return {
        "events": q(data_dir, "SELECT * FROM day_events ORDER BY id"),
        "blocks": q(data_dir, "SELECT * FROM day_blocks ORDER BY id"),
        "plans": q(data_dir, "SELECT * FROM day_plans ORDER BY id"),
        "proposals": q(data_dir, "SELECT count(*) n FROM proposals")[0]["n"],
        "cal": sorted(p.name for p in calq.rglob("*") if p.is_file()),
        "hands": sorted(p.name for p in handq.rglob("*") if p.is_file()),
    }


def _assert_asked_only(before, after, ev_id, now):
    """A clarification to an end check: nothing outside Ruby changed; inside, only that check's ``ASKED`` marker and
    its fresh no-reply window (``checked_at``) on the block."""
    from ruby import store
    from ruby.dayplan import replies
    for k in ("plans", "proposals", "cal", "hands"):
        assert after[k] == before[k], k
    assert len(after["events"]) == len(before["events"])
    for a, b in zip(before["events"], after["events"]):
        if b["id"] == ev_id:
            assert b["code"] == replies.ASKED and a["code"] is None
            a, b = dict(a, code=None), dict(b, code=None)
        assert a == b
    for a, b in zip(before["blocks"], after["blocks"]):
        if b["check_event_id"] == ev_id:
            assert b["checked_at"] == store.iso(now) and b["state"] == a["state"] == "planned"
            a, b = dict(a, checked_at=None, updated_at=None), dict(b, checked_at=None, updated_at=None)
        assert a == b


def _ev_id(data_dir, message_id):
    return [e for e in events(data_dir, "ping") if e["message_id"] == message_id][-1]["id"]


def _stranger_reply(data_dir, message_id, text, now):
    """A private-chat message whose sender is NOT on the allowed-user list: no grant source."""
    from ruby import feedback
    conn = _conn(data_dir)
    try:
        return feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private",
                                             from_bot=False, reply_to_message_id=message_id, text=text, now=now,
                                             sender_id=STRANGER, allowed_users={CHAT}, message_id="977")
    finally:
        conn.close()


# ---------- the classifier (pure) ----------

@pytest.mark.parametrize("text,want", [
    ("I’m still working on it", ("ack", "still_working")),          # curly apostrophe (phone keyboards)
    ("I'm still working on it.", ("ack", "still_working")),
    ("im still working on it", ("ack", "still_working")),
    ("Still working on it!", ("ack", "still_working")),
    ("give me another half hour", ("word", "+30")),
    ("Give me another half hour.", ("word", "+30")),
    ("let’s do that after lunch", ("clarify", "time")),
    ("Let's do that after lunch.", ("clarify", "time")),
    ("after lunch", ("clarify", "time")),
    ("finished", ("word", "done")),
    ("Finished!", ("word", "done")),
    ("I’m done", ("word", "done")),
    ("skip this one", ("word", "skip")),
    ("Skip this one.", ("word", "skip")),
    ("let's do that tomorrow", ("word", "tomorrow")),
    ("later today", ("word", "later")),
    ("give me an hour", ("clarify", "duration")),
    ("15 more minutes", ("clarify", "duration")),
    ("a few more minutes", ("clarify", "duration")),
    ("+15", ("clarify", "duration")),
    ("in an hour", ("clarify", "time")),
    ("at 3pm", ("clarify", "time")),
    ("this afternoon", ("clarify", "time")),
    ("tomorrow morning", ("clarify", "time")),
    ("not yet", ("clarify", "not_yet")),
])
def test_classify_exact_phrases(text, want):
    from ruby.dayplan import replies
    assert replies.classify(text, ping_kind="end_check") == want


@pytest.mark.parametrize("text", ["done", "+30", "later", "tomorrow", "skip", "✅", "30", "go", "remove", "keep"])
def test_classify_never_shadows_a_legacy_word(text):
    from ruby.dayplan import driver, replies
    for kind in ("start_nudge", "end_check", "ask_shape", "plan_offer"):
        got = replies.classify(text, ping_kind=kind)
        assert got is None or got[0] != "word"
    assert not set(replies.ALIASES) & set(driver.REPLY_WORDS)
    assert not set(replies.SHAPE_ALIASES) & set(driver.SHAPE_WORDS)


@pytest.mark.parametrize("text", [
    "I finished the report but skip the next one please, I am heading out now",      # long: conversation
    "what's on my calendar", "thanks", "finished?? really", "can you skip this one and also the next",
    "I'm still working on it but give me another half hour and then skip the rest"])
def test_classify_ignores_conversation(text):
    from ruby.dayplan import replies
    assert replies.classify(text, ping_kind="end_check") is None


def test_nothing_natural_ever_maps_to_go():
    from ruby.dayplan import replies
    phrases = set(replies.ALIASES) | set(replies.STILL_WORKING) | set(replies.NOT_YET) | set(replies.PLAN_AGREE) | {
        "let's do that after lunch", "go ahead", "do it", "let's go", "yes", "sounds good"}
    for p in phrases:
        for kind in ("start_nudge", "end_check", "ask_shape", "plan_offer"):
            got = replies.classify(p, ping_kind=kind)
            assert got is None or got[1] != "go", (p, kind)
        got = replies.classify(p, ping_kind="plan_offer")
        assert got is None or got == ("clarify", "plan")


def test_confirm_texts_are_plain_short_and_carry_no_number_but_30():
    import re
    from ruby.dayplan import replies
    texts = [*replies.CLARIFY.values(), *replies.ACK.values(), replies.DONE_AFTER_ACK] + [
        replies.word_confirm(k) for k in ("close", "drop", "extend", "ask_tomorrow", "ask_shape", "stale",
                                          "shape:drop", "shape:shrink")] + [
        replies.word_confirm("push_tomorrow", rescheduled=True), replies.word_confirm("push_tomorrow", rescheduled=False)]
    for x in texts:
        assert x and len(x) <= 160 and "\n" not in x
        assert set(re.findall(r"\d+", x)) <= {"30"}, x           # never an invented time or duration


# ---------- "I'm still working on it" ----------

def test_still_working_on_an_end_check_is_an_ack_never_plus30_or_a_move(data_dir, queues):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    b0 = _b1(data_dir)
    before = len(incoming(calq))
    out = reply(data_dir, mid, "I’m still working on it", t(9, 45))
    assert out["kind"] == "ack" and out["confirm"] == "Okay, keep going. I won't add time or move it. Reply done " \
                                                      "when you're finished."
    b1 = _b1(data_dir)
    assert (b1["start"], b1["end"]) == (b0["start"], b0["end"]) and b1["state"] == "left"
    assert len(incoming(calq)) == before and hands_incoming(handq) == []
    assert events(data_dir, "request", action="calendar.block.move") == []
    assert events(data_dir, "ping", ping_kind="end_check")[-1]["reply"] == "still_working"
    # the no-reply rule never fires for it: no move, no back-off mark, no further ping for that block
    for hh, mm in ((10, 10), (10, 30), (11, 0)):
        run(t(hh, mm), w, r, tg)
    assert events(data_dir, "request", action="calendar.block.move") == []
    assert [e for e in events(data_dir, "ping", ref="todoist:1") if e["ignored_at"]] == []
    assert len(events(data_dir, "ping", ping_kind="end_check", ref="todoist:1")) == 1
    assert len(incoming(calq)) == before


def test_finished_after_still_working_closes_it_like_done(data_dir, queues):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    reply(data_dir, mid, "I'm still working on it", t(9, 45))
    out = reply(data_dir, mid, "finished", t(10, 5), msg="951")
    assert out["kind"] == "close" and out["confirm"] == "Nice work, marked done in today's plan."
    assert _b1(data_dir)["state"] == "done"
    done = [d for d in incoming(calq) if d["action_type"] == "calendar.block.mark_done"]
    assert len(done) == 1 and hands_incoming(handq) == []
    assert events(data_dir, "ping", ping_kind="end_check")[-1]["reply"] == "done"
    again = reply(data_dir, mid, "done", t(10, 6), msg="952")          # a second done changes nothing
    assert again["kind"] == "stale" and len([d for d in incoming(calq)
                                             if d["action_type"] == "calendar.block.mark_done"]) == 1


def test_still_working_on_a_start_nudge_writes_nothing(data_dir, queues):
    calq, handq = queues
    w, r, tg = planned(data_dir, doc=ONE)
    accept(data_dir)
    run(t(9, 10), w, r, tg)
    nudge = [e for e in sent(data_dir, "start_nudge") if e["ref"] == "todoist:1"][-1]
    snap = _snapshot(data_dir, calq, handq)
    out = reply(data_dir, nudge["message_id"], "still working on it", t(9, 20))
    assert out["kind"] == "ack" and out["confirm"] == "Okay, keep going."
    assert _snapshot(data_dir, calq, handq) == snap
    run(t(9, 40), w, r, tg)                                             # its end check still comes as before
    assert check_msg(data_dir)


# ---------- "give me another half hour" = +30 exactly ----------

@pytest.mark.parametrize("text", ["+30", "give me another half hour"])
def test_another_half_hour_is_exactly_plus30(data_dir, queues, text):
    calq, _ = queues
    w, r, tg, mid = _end_check(data_dir)
    out = reply(data_dir, mid, text, t(9, 45))
    assert out["kind"] == "extend"
    mv = [d for d in incoming(calq) if d["action_type"] == "calendar.block.move"]
    assert len(mv) == 1
    blk = mv[0]["params"]["blocks"][0]
    assert blk["start"] == "2026-11-23T09:10:00-05:00"
    assert datetime.fromisoformat(blk["end"]) == datetime.fromisoformat("2026-11-23T10:15:00-05:00")
    assert events(data_dir, "request", action="calendar.block.move")[0]["reason"] == "extend"
    assert events(data_dir, "ping", ping_kind="end_check")[-1]["reply"] == "+30"
    if text == "+30":
        assert "confirm" not in out                                     # legacy word: legacy result, unchanged
    else:
        assert out["confirm"] == "Okay, 30 more minutes." and out["word"] == "+30"


@pytest.mark.parametrize("text", ["give me an hour", "15 more minutes", "a few more minutes", "a bit longer",
                                  "need more time", "+45"])
def test_other_durations_clarify_and_write_nothing(data_dir, queues, text):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    snap = _snapshot(data_dir, calq, handq)
    out = reply(data_dir, mid, text, t(9, 45))
    assert out["kind"] == "clarify" and out["clarify"] == "duration"
    assert out["confirm"] == "I can only add 30 minutes at a time, so nothing changed. Reply +30 for 30 more minutes."
    _assert_asked_only(snap, _snapshot(data_dir, calq, handq), _ev_id(data_dir, mid), t(9, 45))


# ---------- "let's do that after lunch": a question, no write ----------

@pytest.mark.parametrize("accepted", [True, False])
@pytest.mark.parametrize("text", ["let’s do that after lunch", "Let's do that after lunch.", "after my meeting",
                                  "this afternoon", "at 2pm", "in an hour"])
def test_after_lunch_asks_and_writes_nothing(data_dir, queues, text, accepted):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir, accepted=accepted)
    snap = _snapshot(data_dir, calq, handq)
    out = reply(data_dir, mid, text, t(9, 45))
    assert out["kind"] == "clarify" and out["clarify"] == "time"
    assert "nothing changed" in out["confirm"] and "lunch" not in out["confirm"]
    assert ("tomorrow" in out["confirm"]) is accepted                  # tomorrow is offered only on an accepted plan
    _assert_asked_only(snap, _snapshot(data_dir, calq, handq), _ev_id(data_dir, mid), t(9, 45))   # no task/calendar
    assert (q(data_dir, "SELECT accepted_at FROM day_plans")[0]["accepted_at"] is None) is (not accepted)
    out2 = reply(data_dir, mid, "later", t(9, 46), msg="953")           # the question stays open for a real answer
    assert out2["kind"] == "move"


@pytest.mark.parametrize("accepted", [True, False])
def test_unanswered_clarification_leaves_the_block_never_an_implicit_later(data_dir, queues, accepted):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir, accepted=accepted)
    cal_before, b0 = len(incoming(calq)), _b1(data_dir)
    reply(data_dir, mid, "let's do that after lunch", t(9, 55))         # 15 min into the 20 min no-reply window
    run(t(10, 5), w, r, tg)                                             # old window passed: the fresh one has not
    assert _b1(data_dir)["state"] == "planned" and events(data_dir, "request", action="calendar.block.move") == []
    run(t(10, 20), w, r, tg)                                            # fresh window passed, still no answer
    b1 = _b1(data_dir)
    assert b1["state"] == "left" and (b1["start"], b1["end"]) == (b0["start"], b0["end"])
    assert events(data_dir, "request", action="calendar.block.move") == []          # no no-reply move
    assert [e for e in events(data_dir, "ping") if e["ignored_at"]] == []            # not counted as ignored
    assert q(data_dir, "SELECT backoff_at FROM day_plans")[0]["backoff_at"] is None
    assert len(incoming(calq)) == cal_before and hands_incoming(handq) == []
    for hh, mm in ((10, 40), (11, 30)):
        run(t(hh, mm), w, r, tg)
    assert len(events(data_dir, "ping", ping_kind="end_check", ref="todoist:1")) == 1   # no new check for it


def test_plain_no_reply_keeps_its_legacy_move(data_dir, queues):
    w, r, tg, mid = _end_check(data_dir)
    run(t(10, 5), w, r, tg)                                             # no answer at all: unchanged legacy rule
    assert len(events(data_dir, "request", action="calendar.block.move")) == 1
    assert [e for e in events(data_dir, "ping") if e["ignored_at"]]


# ---------- "finished" / "skip this one" ----------

@pytest.mark.parametrize("text", ["done", "finished", "Finished!", "I'm finished"])
def test_finished_is_done(data_dir, queues, text):
    calq, _ = queues
    w, r, tg, mid = _end_check(data_dir)
    out = reply(data_dir, mid, text, t(9, 45))
    assert out["kind"] == "close"
    assert len([d for d in incoming(calq) if d["action_type"] == "calendar.block.mark_done"]) == 1
    assert _b1(data_dir)["state"] == "done"
    assert events(data_dir, "ping", ping_kind="end_check")[-1]["reply"] == "done"
    assert ("confirm" in out) is (text != "done")


@pytest.mark.parametrize("text", ["skip", "skip this one", "Skip this one."])
def test_skip_this_one_is_skip(data_dir, queues, text):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    out = reply(data_dir, mid, text, t(9, 45))
    assert out["kind"] == "drop"
    assert len([d for d in incoming(calq) if d["action_type"] == "calendar.block.remove"]) == 1
    assert hands_incoming(handq) == [] and _b1(data_dir)["state"] == "dropped"
    if text != "skip":
        assert out["confirm"] == "Okay, skipped for today."


def test_aliases_on_a_soft_plan_request_nothing_outside_ruby(data_dir, queues):
    from ruby.dayplan import driver
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir, accepted=False)
    out = reply(data_dir, mid, "give me another half hour", t(9, 45))
    assert out["kind"] == "extend" and out["confirm"] == "Okay, 30 more minutes."
    assert incoming(calq) == [] and hands_incoming(handq) == []
    assert {e["code"] for e in events(data_dir, "request")} == {"not_on_calendar"}
    assert q(data_dir, "SELECT accepted_at FROM day_plans")[0]["accepted_at"] is None     # still not go
    run(t(10, 15), w, r, tg)
    mid2 = check_msg(data_dir)
    out = reply(data_dir, mid2, "let's do that tomorrow", t(10, 20), msg="954")
    assert out["kind"] == "push_tomorrow" and out["confirm"] == driver.SOFT_TOMORROW_CONFIRM
    assert incoming(calq) == [] and hands_incoming(handq) == [] and q(data_dir, "SELECT count(*) n FROM proposals")[0]["n"] == 0


def test_tomorrow_alias_on_an_accepted_plan_uses_the_legacy_hands_path(data_dir, queues):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    out = reply(data_dir, mid, "move it to tomorrow", t(9, 45))
    assert out["kind"] == "push_tomorrow"
    docs = hands_incoming(handq)
    assert len(docs) == 1 and docs[0]["action_type"] == "todoist.reschedule"
    assert out["confirm"] == "Okay, off today's plan. I asked to move it to tomorrow on your to-do list."


# ---------- never go; plan message ----------

@pytest.mark.parametrize("text", ["yes", "Sounds good!", "do it", "go ahead", "let's do that after lunch", "ok",
                                  "let’s go", "finished"])
def test_natural_replies_to_the_plan_message_never_apply_it(data_dir, queues, text):
    calq, handq = queues
    w, r, tg = planned(data_dir)
    snap = _snapshot(data_dir, calq, handq)
    out = reply(data_dir, plan_msg(data_dir), text, t(8, 5), msg="901")
    assert out["kind"] == "clarify" and out["accepted"] is False
    assert out["confirm"] == "Nothing was added. To put these blocks on your Ruby calendar, reply go to the plan " \
                             "message."
    assert _snapshot(data_dir, calq, handq) == snap
    assert not list((calq / "grants").glob("*.json")) if (calq / "grants").exists() else True
    ok = reply(data_dir, plan_msg(data_dir), "go", t(8, 6), msg="902")  # the exact legacy go still works afterwards
    assert ok["accepted"] is True and ok["blocks"] >= 1


@pytest.mark.parametrize("text", ["do it", "go ahead", "yes", "let's do that after lunch"])
def test_consent_words_on_a_check_in_are_never_a_grant(data_dir, queues, text):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir, accepted=False)
    snap = _snapshot(data_dir, calq, handq)
    reply(data_dir, mid, text, t(9, 45))
    after = _snapshot(data_dir, calq, handq)
    assert after["plans"] == snap["plans"] and after["cal"] == snap["cal"] and after["hands"] == snap["hands"]
    assert after["proposals"] == snap["proposals"]
    assert [(b["state"], b["start"], b["end"], b["cal"]) for b in after["blocks"]] == \
        [(b["state"], b["start"], b["end"], b["cal"]) for b in snap["blocks"]]
    assert len(after["events"]) == len(snap["events"])                  # no request row of any kind


# ---------- legacy vocabulary is unchanged; owner checks ----------

@pytest.mark.parametrize("word,kind", [("done", "close"), ("+30", "extend"), ("later", "move"), ("skip", "drop"),
                                       ("tomorrow", "push_tomorrow")])
def test_legacy_words_return_their_legacy_result(data_dir, queues, word, kind):
    w, r, tg, mid = _end_check(data_dir)
    out = reply(data_dir, mid, word, t(9, 45))
    assert out == {"target": "dayplan", "event": out["event"], "kind": kind}


@pytest.mark.parametrize("text", ["I’m still working on it", "give me another half hour", "let’s do that after lunch",
                                  "finished", "skip this one"])
def test_natural_phrases_need_the_authenticated_sender(data_dir, queues, text):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    snap = _snapshot(data_dir, calq, handq)
    assert _stranger_reply(data_dir, mid, text, t(9, 45)) is None
    assert _snapshot(data_dir, calq, handq) == snap


def test_natural_phrases_from_another_chat_or_a_bot_are_ignored(data_dir, queues):
    from ruby import feedback
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    snap = _snapshot(data_dir, calq, handq)
    conn = _conn(data_dir)
    try:
        for chat, bot in (("-100999", False), (CHAT, True)):
            assert feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=chat, chat_type="private",
                                                 from_bot=bot, reply_to_message_id=mid, text="finished",
                                                 now=t(9, 45), sender_id=CHAT, allowed_users={CHAT},
                                                 message_id="978") is None
    finally:
        conn.close()
    assert _snapshot(data_dir, calq, handq) == snap


def test_hold_still_blocks_the_calendar_effect_of_an_alias(data_dir, queues):
    from ruby import paths
    calq, _ = queues
    w, r, tg, mid = _end_check(data_dir)
    before = len(incoming(calq))
    paths.hold_path(data_dir).write_text("hold")
    out = reply(data_dir, mid, "finished", t(9, 45))
    assert out["kind"] == "close" and len(incoming(calq)) == before
    req = events(data_dir, "request", action="calendar.block.complete")
    assert req and req[-1]["outcome"] == "blocked" and req[-1]["reason"] == "held"


def test_closed_check_in_answers_plainly(data_dir, queues):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    reply(data_dir, mid, "done", t(9, 45))
    snap = _snapshot(data_dir, calq, handq)
    for text in ("let's do that after lunch", "I'm still working on it", "give me an hour"):
        out = reply(data_dir, mid, text, t(9, 50), msg="955")
        assert out["kind"] == "stale" and out["confirm"] == "That check-in is already closed. Nothing changed."
    assert _snapshot(data_dir, calq, handq) == snap


# ---------- shape question (after three moves) ----------

def test_shape_question_natural_replies(data_dir, queues):
    calq, handq = queues
    w, r, tg = planned(data_dir, doc=ONE)
    accept(data_dir)
    now, shape = t(9, 10), None
    answered = set()
    for _ in range(80):                       # reply "later" to every end check until the shape question comes
        run(now, w, r, tg)
        rows = [e for e in sent(data_dir) if e["ref"] == "todoist:1" and e["ping_kind"] in ("end_check", "ask_shape")]
        for e in rows:
            if e["ping_kind"] == "ask_shape":
                shape = e
            elif e["id"] not in answered:
                answered.add(e["id"])
                reply(data_dir, e["message_id"], "later", now, msg=f"8{e['id']}")
        if shape is not None:
            break
        now += timedelta(minutes=10)
    assert shape is not None, "no shape question was sent"
    snap = _snapshot(data_dir, calq, handq)
    for text in ("skip this one", "let's do that after lunch", "I'm still working on it"):
        out = reply(data_dir, shape["message_id"], text, now, msg="990")
        assert out["kind"] == "clarify" and out["confirm"] == "Nothing changed. Reply drop, shrink, or fixed time."
    assert _snapshot(data_dir, calq, handq) == snap
    out = reply(data_dir, shape["message_id"], "drop it", now, msg="991")
    assert out["kind"] == "shape:drop" and out["confirm"] == "Okay, dropped for today."
    assert _b1(data_dir)["state"] == "dropped"


# ---------- routing: the registered gateway hook (Telegram) ----------

def test_gateway_hook_answers_natural_replies_in_code_and_skips_the_model_turn(tmp_path, monkeypatch, queues):
    import importlib.util
    import sys
    from types import SimpleNamespace
    from conftest import REPO
    calq, handq = queues
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    w, r, tg = planned(d, doc=ONE)
    with (d.parent / ".env").open("a") as fh:
        fh.write(f"TELEGRAM_ALLOWED_USERS={CHAT}\n")
    monkeypatch.setenv("HERMES_HOME", str(d.parent))
    monkeypatch.setenv("RUBY_PACKAGE_DIR", str(REPO / "ruby"))
    name = f"ruby_feedback_natural_{id(d)}"
    spec = importlib.util.spec_from_file_location(name, REPO / "plugins" / "ruby_feedback" / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)

    class Ctx:
        hooks: dict = {}

        def register_hook(self, n, cb):
            self.hooks.setdefault(n, []).append(cb)
    ctx = Ctx()
    mod.register(ctx)
    mod.TRANSPORT = hook_tg = FakeTelegram()
    cb = ctx.hooks["pre_gateway_dispatch"][0]

    def call(text, reply_to, at, mid, user=CHAT):
        monkeypatch.setenv("RUBY_NOW", at.isoformat())
        src = SimpleNamespace(platform=SimpleNamespace(value="telegram"), chat_id=CHAT, chat_type="dm", is_bot=False,
                              profile=None, user_id=user)
        ev = SimpleNamespace(text=text, source=src, reply_to_message_id=reply_to, internal=False, message_id=mid)
        return cb(event=ev, gateway=object(), session_store=None)

    # a natural yes to the plan message: a clarification, never go
    assert call("sounds good", plan_msg(d), t(8, 4), "900") == {"action": "skip", "reason": "ruby_consent"}
    assert q(d, "SELECT accepted_at FROM day_plans")[0]["accepted_at"] is None and incoming(calq) == []
    assert call("go", plan_msg(d), t(8, 5), "901") == {"action": "skip", "reason": "ruby_consent"}
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    mid = check_msg(d)
    snap = _snapshot(d, calq, handq)
    assert call("Let’s do that after lunch.", mid, t(9, 45), "960") == {"action": "skip", "reason": "ruby_consent"}
    _assert_asked_only(snap, _snapshot(d, calq, handq), _ev_id(d, mid), t(9, 45))
    assert call("I’m still working on it", mid, t(9, 46), "961") == {"action": "skip", "reason": "ruby_consent"}
    assert call("Finished!", mid, t(10, 0), "962") == {"action": "skip", "reason": "ruby_consent"}
    assert _b1(d)["state"] == "done"
    texts = [x for x in hook_tg.texts()]
    assert texts[0].startswith("Nothing was added.")
    assert any("nothing changed" in x and "later" in x for x in texts)
    assert "Okay, keep going. I won't add time or move it. Reply done when you're finished." in texts
    assert texts[-1] == "Nice work, marked done in today's plan."
    for x in texts:                                                      # no task title, no invented time
        assert "Renew library card" not in x and "lunch" not in x
    # a stranger's natural phrase reaches nothing (falls through untouched; no confirmation)
    n = len(hook_tg.calls)
    assert call("skip this one", mid, t(10, 1), "963", user=STRANGER) is None
    assert len(hook_tg.calls) == n


# ---------- routing: the registered gateway hook (iMessage, bound chat + owned GUIDs) ----------

def test_imessage_natural_replies_route_through_the_bound_chat(daywatch):
    from dayplan_helpers import Routed
    from send_helpers import Boom
    from test_acceptance_imsg_approvals import grants
    from test_dayplan_live import world as day_world
    w = daywatch
    skip = {"action": "skip", "reason": "ruby_consent"}
    # natural yes / after lunch to the plan message: one fixed clarification each, never go
    n = len(w.fake.calls("send"))
    w.fake.set({"send": {"ok": "G-CLAR1"}})
    assert w.plugin.reply("Yes please", "G-PLAN", "A1B2C3D4-B001", t(8, 3)) == skip
    w.fake.set({"send": {"ok": "G-CLAR2"}})
    assert w.plugin.reply("Let’s do that after lunch.", "G-PLAN", "A1B2C3D4-B002", t(8, 4)) == skip
    texts = w.fake.texts()[n:]
    # the iMessage outbound journal refuses a second identical text while the first is unresolved (no loops)
    assert 1 <= len(texts) <= 2 and set(texts) == {
        "RUBY Nothing was added. To put these blocks on your Ruby calendar, reply go to the plan message."}
    assert incoming(w.calq) == [] and grants(w.calq) == []
    assert q(w.data, "SELECT accepted_at FROM day_plans")[0]["accepted_at"] is None
    # soft plan check-ins over iMessage
    world_, routed, tg = day_world(), Routed(), Boom()
    w.fake.set({"send": {"ok": "G-NUDGE"}})
    run(t(9, 10), world_, routed, tg)
    w.fake.set({"send": {"ok": "G-CHECK"}})
    run(t(9, 40), world_, routed, tg)
    chk = [e for e in events(w.data, "ping", ping_kind="end_check") if e["outcome"] == "sent"]
    assert chk and chk[-1]["message_id"] == "G-CHECK"
    n = len(w.fake.calls("send"))
    w.fake.set({"send": {"ok": "G-ACK"}})
    assert w.plugin.reply("I’m still working on it", "G-CHECK", "A1B2C3D4-B003", t(9, 45)) == skip
    w.fake.set({"send": {"ok": "G-DONE"}})
    assert w.plugin.reply("finished", "G-CHECK", "A1B2C3D4-B004", t(10, 0)) == skip
    assert w.fake.texts()[n:] == ["RUBY Okay, keep going. I won't add time or move it. Reply done when you're "
                                  "finished.", "RUBY Nice work, marked done in today's plan."]
    b = [x for x in blocks(w.data) if x["ref"] == chk[-1]["ref"]][0]
    assert b["state"] == "done"
    assert incoming(w.calq) == [] and grants(w.calq) == [] and hands_incoming(w.handq) == []   # soft: nothing outside
