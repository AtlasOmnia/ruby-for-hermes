"""F9 (c15 tuning round 2, after a real full-size profile ran at Max): five faults.

1. a thinking call has room for its answer; a reply cut off by the token allowance is ``truncated`` (not
   ``invalid:schema``) and is retried once with thinking off when the tick's request budget and deadline allow;
2. a message always names its item: a task's own due day / time is not pressure, a guard remainder that no longer
   names the item is rebuilt from the deterministic wording, and a bill's fallback names the payee;
3. exactly one practice note, the code's;
4. a model-written label prefix is stripped; when the guard removed every question and proposal and nothing was
   accepted, a template level stays silent (``guard_emptied``);
5. at most one sent judge-path message per rolling 60 minutes (``judge_spacing``, pilot) unless the item is
   time-critical by the code's own measure; practice mode stays unspaced (pinned) and already counts questions.

The tick tests drive the real tick entry point (``tick.run``) with real Controls v4 files, a fake clock, a fake router
transport (the fake model) and a fake Telegram. The model texts keep the structure of what the real run produced;
names and details are invented. No network, no model, no real profile.
"""
from __future__ import annotations

import json
from contextlib import closing
from datetime import timedelta

import pytest

from acting_helpers import T0, rec
from judge_helpers import MODEL, bill, cal, decision
from router_helpers import FakeClock, completion_doc, models_doc, slots_doc
from send_helpers import FakeTelegram
from test_day_suggestion import q, qroot, setup  # noqa: F401
from test_level_tick import Model, run, wake_state
from test_r7_router_chain import ChainTransport
from ruby import judge, judge_tick, offer_text, prompt, router as router_mod, store

TEMPLATE = ("balanced", "active", "close", "max")
FLAGS = ({}, {"day_suggestion": True}, {"day_suggestion": True, "event_lookup": True})
NO_DEADLINE = {"deadline_state": "none", "deadline": None}
HALF = timedelta(minutes=30)

# T0 is Friday 2026-11-27 09:00 ET. The permit task was due at 08:15 today and is still open.
PERMIT = {**rec(100, "File the November permit", due="2026-11-27T08:15:00"), "due_has_time": True, **NO_DEADLINE}
CLINIC_TITLE = "Email the clinic office: invoice #1234 is not mine"
CLINIC = {**rec(101, CLINIC_TITLE, due="2026-11-27", overdue=False), **NO_DEADLINE}
PLANTS = {**rec(102, "Water the plants"), **NO_DEADLINE}
SHELVES = {**rec(103, "Sort the garage shelves", due="2026-11-29", overdue=False), **NO_DEADLINE}
RENT = {**rec(104, "Pay rent today", due="2026-11-27", overdue=False), **NO_DEADLINE}
WATER = bill("water", "2026-11-30", payee="Water utility")
SOON = cal("dentist", "2026-11-27T09:30:00-05:00", title="Dentist checkup")   # starts 30 min after T0

NAMES = "filing the November permit is past its 8:15 slot today and still open."
BUMP = "Want me to bump it to p1 so it clears ahead of the rest of the day's list?"
NOTE = "(Practice: I would set 1 Todoist task to p1; nothing changes.)"
DRAFT = "Want me to draft the short note so all you have to do is send it?"
# M1: was "... is due today and still open."; a clause with "due" may name only the item and its date (Beta 10.5
# ``schedule_evidence``), so the longer sentence is now refused before the wording guard these tests are about
STILL_OPEN = f'"{CLINIC_TITLE}" is due today.'
PLANTS_TEXT = "Water the plants has been open for a week."
SHELVES_TEXT = "Sort the garage shelves is a short job that keeps drifting."


def world(data, mode="shadow", level="max", judge_cfg=None):
    setup(data, mode=mode, level=level)
    if judge_cfg is not None:
        (data / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", **judge_cfg}))
    return data


def offer(text, ref="todoist:100", priority=None, **extra):
    d = decision("offer", item_ref=ref, text=text, trigger="open_item")
    if priority:
        d["proposed_action"] = {"action_type": "todoist.set_priority", "reason_ref": ref,
                                "params": {"tasks": [{"ref": ref, "priority": priority}]}}
    return {**d, **extra}


def question(text, ref, topic):
    d = decision("question", ref, text)
    d.update(question_category="preference", question_topic=topic)
    return d


def cut(reasoning="x" * 15000, content=""):
    """The reply of the real run: the whole allowance went to thinking, no answer."""
    doc = completion_doc(content, model=MODEL, prompt_tokens=23000, completion_tokens=4096)
    doc["choices"][0]["finish_reason"] = "length"
    doc["choices"][0]["message"]["reasoning_content"] = reasoning
    return 200, doc


def texts(data):
    return [r["text"] for r in q(data, "SELECT text FROM offers ORDER BY id")]


def one_tick(data, doc, records, now=T0, telegram=None):
    m = Model(doc)
    row = run(now, m, records, telegram=telegram)
    return row, m


def review(text, item, bound=False):
    return offer_text.review(text, item=item, annotation={}, action_bound=bound, want_ask=False, now=T0)


# ================================================================ fault 1: thinking and the token allowance

def test_a_thinking_call_gets_room_for_its_answer_and_a_call_without_thinking_keeps_its_budget(data_dir):
    world(data_dir)
    row, m = one_tick(data_dir, decision("silent"), {"todoist": [PERMIT]})
    assert row["decision"] == "model_silent"
    body = m.posts[0]
    assert body["chat_template_kwargs"] == {"enable_thinking": True}
    assert body["max_tokens"] == judge.DEFAULTS["reply_tokens"] + judge.THINKING_TOKENS == 8192
    assert judge.DEFAULTS["reply_tokens"] == router_mod.MAX_TOKENS_CEILING == 4096     # the answer's own budget
    assert router_mod.THINKING_TOKENS_CEILING == 8192
    assert (router_mod.DEFAULTS["max_tokens"], router_mod.DEFAULTS["enable_thinking"]) == (1024, False)


def test_with_thinking_off_the_judge_call_is_unchanged(data_dir):
    world(data_dir, judge_cfg={"thinking": False})
    _, m = one_tick(data_dir, decision("silent"), {"todoist": [PERMIT]})
    assert m.posts[0]["chat_template_kwargs"] == {"enable_thinking": False} and m.posts[0]["max_tokens"] == 4096
    with pytest.raises(judge.ConfigError):
        judge.parse_config({"reply_tokens": 8192})          # the answer budget itself keeps its ceiling


def _chain(primary_limit, fallback_limit):
    a, b = "http://127.0.0.1:18080", "http://127.0.0.1:18081"
    script = {"GET /models": [(200, models_doc([(MODEL, "loaded")]))], "GET /slots": [(200, slots_doc([False]))],
              "POST /v1/chat/completions": [(200, completion_doc({"ok": True}, model=MODEL))]}
    clock = FakeClock()
    t = ChainTransport({a: script, b: script}, clock)
    cfg = {"schema": "ruby-router/v1", "base_url": a, "model": MODEL, "poll_interval_s": 30,
           "context_limit_tokens": primary_limit,
           "fallbacks": [{"label": "big", "base_url": b, "model": MODEL, "context_limit_tokens": fallback_limit,
                          "shares_primary_gpu": False}]}
    r = router_mod.Router(cfg, transport=t, clock=clock.monotonic, sleep=clock.sleep, health=router_mod.HealthMemory())
    return r, t, a, b


OK_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["ok"],
             "properties": {"ok": {"type": "boolean"}}}


def test_the_context_limit_counts_the_larger_allowance():
    # ~10,016 estimated prompt tokens: fits a 16,384 context with 4,096 reply tokens, not with 8,192
    msgs = [{"role": "user", "content": "x" * 30000}]
    r, t, a, b = _chain(16384, 262144)
    res = r.complete(msgs, OK_SCHEMA, deadline_s=600, thinking=True, max_tokens=8192)
    assert res.outcome == "ok" and res.endpoint == "big" and res.sampler["max_tokens"] == 8192
    assert [(x["endpoint"], x["outcome"], x["error"]) for x in res.attempts] == [
        ("primary", "skipped", "context_limit"), ("big", "ok", None)]
    assert not t.posts(a) and len(t.posts(b)) == 1
    r, t, a, b = _chain(16384, 262144)
    res = r.complete(msgs, OK_SCHEMA, deadline_s=600, thinking=False, max_tokens=4096)
    assert res.outcome == "ok" and res.endpoint == "primary"
    # a full-size prompt (~23,000 real tokens, ~92,000 characters) with the thinking allowance fits a 256k context
    full = [{"role": "user", "content": "x" * 92000}]
    assert router_mod.estimate_prompt_tokens(full) + 8192 < 262144
    r, t, a, b = _chain(262144, 262144)
    assert r.complete(full, OK_SCHEMA, deadline_s=600, thinking=True, max_tokens=8192).endpoint == "primary"
    # and is refused, with nothing sent, when no endpoint's context can hold it
    r, t, a, b = _chain(16384, 32768)
    res = r.complete(full, OK_SCHEMA, deadline_s=600, thinking=True, max_tokens=8192)
    assert (res.outcome, res.error) == ("offline", "no_usable_endpoint") and not t.posts()


def test_the_larger_allowance_is_only_for_a_thinking_call():
    r, t, a, b = _chain(262144, 262144)
    msgs = [{"role": "user", "content": "invented"}]
    for kw in ({"max_tokens": 8192}, {"thinking": False, "max_tokens": 8192}, {"thinking": True, "max_tokens": 8193}):
        res = r.complete(msgs, OK_SCHEMA, deadline_s=600, **kw)
        assert (res.outcome, res.error) == ("error", "override_invalid"), kw
    assert not t.posts()
    with pytest.raises(router_mod.ConfigError):
        router_mod.parse_config({"model": MODEL, "max_tokens": 8192})    # router.json keeps its 4096 ceiling


def test_the_router_names_a_reply_cut_off_by_the_allowance():
    r, t, a, b = _chain(262144, 262144)
    msgs = [{"role": "user", "content": "invented"}]
    t.fakes[a].script["POST /v1/chat/completions"] = [cut()]
    res = r.complete(msgs, OK_SCHEMA, deadline_s=600, thinking=True, max_tokens=8192)
    assert (res.outcome, res.error, res.tokens_out) == ("invalid_output", "truncated", 4096)
    t.fakes[a].script["POST /v1/chat/completions"] = [cut(content='{"ok": tr')]     # cut inside the answer
    assert r.complete(msgs, OK_SCHEMA, deadline_s=600).error == "truncated"
    t.fakes[a].script["POST /v1/chat/completions"] = [(200, completion_doc("not json", model=MODEL))]
    assert r.complete(msgs, OK_SCHEMA, deadline_s=600).error == "unparseable"       # finish_reason stop: as before


def test_a_truncated_thinking_reply_is_retried_once_without_thinking(data_dir):
    world(data_dir)
    m = Model(cut(), offer(PLANTS_TEXT, ref="todoist:102"))
    row = run(T0, m, {"todoist": [PLANTS]})
    assert (row["decision"], row["reason"]) == ("offer", "shadow_prepared"), row
    assert len(m.posts) == 2 and "truncated_retry" in row["gate_reason"].split(",")
    assert m.posts[0]["chat_template_kwargs"] == {"enable_thinking": True} and m.posts[0]["max_tokens"] == 8192
    assert m.posts[1]["chat_template_kwargs"] == {"enable_thinking": False} and m.posts[1]["max_tokens"] == 4096
    assert m.posts[1]["messages"] == m.posts[0]["messages"]
    assert json.loads(q(data_dir, "SELECT sampler FROM ticks")[0]["sampler"])["enable_thinking"] is False
    assert texts(data_dir) == [PLANTS_TEXT]


def test_a_reply_truncated_twice_fails_as_truncated_and_keeps_the_wake(data_dir):
    world(data_dir)
    m = Model(cut(), cut())
    row = run(T0, m, {"todoist": [PLANTS]})
    assert (row["decision"], row["reason"], row["outcome"]) == ("failed", "truncated", "failed"), row
    assert len(m.posts) == 2 and texts(data_dir) == [] and wake_state(data_dir) is None


def test_no_retry_when_the_deadline_has_passed(data_dir):
    world(data_dir)
    clock = FakeClock()
    m = Model(cut(), offer(PLANTS_TEXT, ref="todoist:102"),
              on_post=lambda n: setattr(clock, "t", clock.t + judge.MAX_LEVEL_DEADLINE_S))
    row = run(T0, m, {"todoist": [PLANTS]}, clock=clock)
    assert (row["decision"], row["reason"]) == ("failed", "truncated"), row
    assert len(m.posts) == 1 and wake_state(data_dir) is None


def test_no_retry_when_thinking_was_already_off(data_dir):
    world(data_dir, judge_cfg={"thinking": False})
    m = Model(cut(reasoning=""), offer(PLANTS_TEXT, ref="todoist:102"))
    row = run(T0, m, {"todoist": [PLANTS]})
    assert (row["decision"], row["reason"]) == ("failed", "truncated") and len(m.posts) == 1


def test_no_retry_beyond_the_ticks_two_requests(data_dir):
    world(data_dir)
    # the first request waits 330 s for a busy GPU, so its answer is stale and the tick re-collects and judges again
    # (request 2); that one is truncated: the lease budgets two requests, so there is no third
    busy, free = (200, slots_doc([True])), (200, slots_doc([False]))
    m = Model(offer(PLANTS_TEXT, ref="todoist:102"), cut(), offer(PLANTS_TEXT, ref="todoist:102"),
              slots=[free] + [busy] * 11 + [free])
    row = run(T0, m, {"todoist": [PLANTS]})
    assert (row["decision"], row["reason"], row["rejudged"]) == ("failed", "truncated", 1), row
    assert len(m.posts) == 2 and texts(data_dir) == [] and wake_state(data_dir) is None


# ================================================================ fault 2: the message names its item

def test_a_tasks_own_due_time_and_day_are_not_pressure():
    first = NAMES[0].upper() + NAMES[1:]
    assert review(f"{first} {BUMP}", PERMIT, bound=True) == (f"{first} {BUMP}", False, ())
    for text in ("It was due at 8:15 today.", "The permit filing is overdue since 8:15 AM.",
                 "Friday's 8:15 slot for the permit has passed."):
        assert review(text, PERMIT) == (text, False, ()), text


@pytest.mark.parametrize("text", [
    "The permit filing is past its 9:30 slot.",        # a clock time the task does not have
    "The permit filing is due tomorrow.",              # the wrong day
    "The permit filing is urgent.",                    # urgency is never grounded by a due time
    "File it by noon.",                                # another deadline
    "The permit filing is due tonight.",               # tonight is not a morning due time
])
def test_times_the_task_does_not_have_are_still_pressure(text):
    out, _, codes = review(text, PERMIT)
    assert "pressure" in codes and out.startswith("Reminder: File the November permit"), out


def test_a_task_that_is_not_past_due_is_not_overdue():
    later = {**PERMIT, "due": "2026-11-27T16:00:00", "overdue": False}
    assert "pressure" in review("The permit filing is overdue.", later)[2]
    assert review("The permit filing is due at 4 PM today.", later)[2] == ()
    dated = {**PERMIT, "due": "2026-11-30", "due_has_time": False, "overdue": False}
    assert review("The permit filing is due Monday.", dated)[2] == ()
    assert "pressure" in review("The permit filing is due at 8:15 Monday.", dated)[2]     # no time on the record


def test_the_run_message_keeps_the_sentence_that_names_the_task(data_dir):
    world(data_dir)
    row, _ = one_tick(data_dir, offer(f"Shop · permit — {NAMES} {BUMP}", priority="p1"), {"todoist": [PERMIT]})
    assert (row["decision"], row["reason"], row["action_outcome"]) == ("offer", "shadow_prepared", "practice"), row
    assert texts(data_dir) == [f"Filing the November permit is past its 8:15 slot today and still open. {BUMP} {NOTE}"]


def test_a_remainder_that_no_longer_names_the_item_is_rebuilt_with_its_question_and_proposal(data_dir):
    world(data_dir)
    lost = "The permit filing is urgent and you are running out of time."     # removed: ungrounded pressure
    row, _ = one_tick(data_dir, offer(f"{lost} {BUMP}", priority="p1"), {"todoist": [PERMIT]})
    assert (row["decision"], row["reason"]) == ("offer", "shadow_prepared"), row
    (text,) = texts(data_dir)
    assert text == f"Reminder: File the November permit — was due today at 8:15 AM. {BUMP} {NOTE}"
    assert "renamed" in row["guard_codes"]


def test_a_remainder_that_still_names_the_item_is_not_rebuilt():
    for text, item in ((STILL_OPEN, CLINIC), ("The November permit still needs filing.", PERMIT),
                       ("The hallway collage photos keep drifting.", {"title": "Choose five photos for a hallway "
                                                                               "collage"}),
                       ("Anything at all.", {"source": "mail", "subject": "Velvet Meridian announces a tour"})):
        assert offer_text.names_item(text, item), text
    for text, item in ((BUMP, PERMIT), ("It is still open.", CLINIC), ("Want me to check on it?", WATER)):
        assert not offer_text.names_item(text, item), text


def test_the_fallback_for_a_bill_names_the_payee(data_dir):
    assert review("Pay this now, it is urgent.", WATER)[0] == "Reminder: Water utility — due Mon Nov 30."
    world(data_dir)
    row, _ = one_tick(data_dir, offer("Pay this now, it is urgent.", ref="bill:water"), {"bills": [WATER]})
    assert (row["decision"], row["reason"]) == ("offer", "shadow_prepared"), row
    assert texts(data_dir) == ["Reminder: Water utility — due Mon Nov 30."]


def test_a_message_that_cannot_name_its_item_is_not_sent(data_dir):
    world(data_dir)       # the title itself reads as pressure, so the deterministic wording may not echo it
    row, _ = one_tick(data_dir, offer(f"The rent is urgent. {BUMP}", ref="todoist:104", priority="p1"),
                      {"todoist": [RENT]})
    assert (row["decision"], row["reason"], row["outcome"]) == ("offer", "guard_unnamed", "dropped"), row
    assert texts(data_dir) == [] and q(data_dir, "SELECT id FROM proposals") == []
    assert wake_state(data_dir) is not None


def test_a_text_the_guard_did_not_change_is_not_rebuilt(data_dir):
    # pinned by earlier tests (for example tests/test_tuning_r1.py): the model's own untouched wording goes out as
    # written even when it paraphrases the title, so the name check runs only after the guard removed something
    world(data_dir)
    text = "That permit paperwork is a short job."
    row, _ = one_tick(data_dir, offer(text), {"todoist": [PERMIT]})
    assert row["reason"] == "shadow_prepared" and texts(data_dir) == [text] and row["guard_codes"] == ()


# ================================================================ fault 3: one practice note, the code's

@pytest.mark.parametrize("model_note", [
    NOTE,                                                                   # the code's own words, copied
    "(Practice: I would set 1 Todoist task's priority to p1.)",             # the model's own words
    "(practice: nothing changes)",
])
def test_a_practice_note_the_model_writes_is_replaced_by_the_codes_one(data_dir, model_note):
    world(data_dir)
    row, _ = one_tick(data_dir, offer(f"File the November permit is still open. {BUMP} {model_note}", priority="p1"),
                      {"todoist": [PERMIT]})
    assert (row["decision"], row["reason"]) == ("offer", "shadow_prepared"), row
    assert texts(data_dir) == [f"File the November permit is still open. {BUMP} {NOTE}"]


def test_a_practice_note_or_reply_line_without_an_accepted_action_is_removed(data_dir):
    world(data_dir)
    text = f"File the November permit is still open. {NOTE} Reply go and I'll set it to p1 (undo within 24 h)."
    row, _ = one_tick(data_dir, offer(text), {"todoist": [PERMIT]})        # no proposed_action at all
    assert (row["decision"], row["reason"]) == ("offer", "shadow_prepared"), row
    assert texts(data_dir) == ["File the November permit is still open."]


def test_the_rules_tell_the_model_not_to_write_code_lines_at_template_levels_only():
    from test_level_rules import build
    for level in TEMPLATE:
        for flags in FLAGS:
            sysmsg = build(level=level, **flags).messages[0]["content"]
            assert prompt.CODE_LINES_RULE in sysmsg and prompt.CAN_DO_RULE in sysmsg, (level, flags)
    assert "(Practice:" in prompt.CODE_LINES_RULE and "Reply go" in prompt.CODE_LINES_RULE
    for word in ("draft", "send", "call", "book", "buy"):
        assert word in prompt.CAN_DO_RULE, word
    today = build()
    for level in (None, "quiet", "off", "current", "custom"):
        for flags in FLAGS:
            p = build(level=level, **flags)
            assert p.messages == today.messages
            for part in (prompt.CODE_LINES_RULE, prompt.CAN_DO_RULE):
                assert part.splitlines()[0] not in p.messages[0]["content"]
    assert prompt.CODE_LINES_RULE in prompt.safety_block() and prompt.CAN_DO_RULE in prompt.safety_block()


# ================================================================ fault 4: label prefixes and emptied messages

@pytest.mark.parametrize("label", ["Pilot · finances — ", "Shop · permit — ", "Pilot · Todoist: ",
                                   "Home · Errands – ", "Pilot · finances - "])
def test_a_model_written_label_prefix_is_stripped(label):
    assert judge_tick.clean_model_text(label + "the permit is still open.") == "The permit is still open."


@pytest.mark.parametrize("text", [
    "Milk · eggs · bread are on the list.", "Note: the permit is still open.", "The permit — still open.",
    "Water the plants: still open.", "Shop · permit is still open."])
def test_ordinary_openings_are_not_label_prefixes(text):
    assert judge_tick.clean_model_text(text) == text


@pytest.mark.parametrize("level", TEMPLATE)
def test_a_message_the_guard_emptied_is_silence_at_template_levels(data_dir, level):
    world(data_dir, level=level)
    row, _ = one_tick(data_dir, offer(f"Pilot · Todoist: {STILL_OPEN} {DRAFT}", ref="todoist:101"),
                      {"todoist": [CLINIC]})
    assert (row["decision"], row["reason"], row["outcome"]) == ("offer", "guard_emptied", "dropped"), row
    assert texts(data_dir) == [] and q(data_dir, "SELECT id FROM offer_topics") == []
    assert wake_state(data_dir) is not None        # a usable judgment that ended in silence: not judged again


def test_at_base_rules_the_remainder_is_still_sent_without_the_label(data_dir):
    world(data_dir, level=None)
    row, _ = one_tick(data_dir, offer(f"Pilot · Todoist: {STILL_OPEN} {DRAFT}", ref="todoist:101"),
                      {"todoist": [CLINIC]})
    assert (row["decision"], row["reason"]) == ("offer", "shadow_prepared"), row
    assert texts(data_dir) == [STILL_OPEN]


def test_an_emptied_message_about_a_time_critical_item_is_still_sent(data_dir):
    world(data_dir)
    text = "Dentist checkup starts at 9:30."
    row, _ = one_tick(data_dir, offer(f"{text} Want me to book a cab?", ref="cal:dentist"), {"calendar": [SOON]})
    assert (row["decision"], row["reason"]) == ("offer", "shadow_prepared"), row
    assert texts(data_dir) == [text]


def test_the_models_time_critical_flag_does_not_keep_an_emptied_message(data_dir):
    world(data_dir)
    row, _ = one_tick(data_dir, offer(f"{STILL_OPEN} {DRAFT}", ref="todoist:101", time_critical=True),
                      {"todoist": [CLINIC]})
    assert row["reason"] == "guard_emptied" and texts(data_dir) == []


def test_a_message_that_keeps_a_question_or_an_accepted_proposal_is_not_emptied(data_dir):
    world(data_dir)
    kept = "Do you still have the invoice?"
    promise = "I can draft the short note for you."
    row, _ = one_tick(data_dir, offer(f"{STILL_OPEN} {promise} {kept}", ref="todoist:101"), {"todoist": [CLINIC]})
    assert row["reason"] == "shadow_prepared" and texts(data_dir) == [f"{STILL_OPEN} {kept}"]


def test_a_statement_that_never_had_a_question_is_not_emptied(data_dir):
    world(data_dir)
    row, _ = one_tick(data_dir, offer(STILL_OPEN, ref="todoist:101"), {"todoist": [CLINIC]})
    assert row["reason"] == "shadow_prepared" and texts(data_dir) == [STILL_OPEN]


# ================================================================ fault 5: one judge message per rolling hour

def _two(data, second, records=None, telegram=None, gap=HALF):
    # issue #24: Max asks again only for a real reason, so without its own records the second check has a changed task
    later = records or {"todoist": [PLANTS, {**SHELVES, "priority": "p2"}]}
    records = records or {"todoist": [PLANTS, SHELVES]}
    first, _ = one_tick(data, offer(PLANTS_TEXT, ref="todoist:102"), records, telegram=telegram)
    assert first["outcome"] in ("prepared", "sent"), first
    row, m = one_tick(data, second, later, now=T0 + gap, telegram=telegram)
    return first, row, m


def test_a_second_message_inside_the_hour_is_spaced_out_and_stays_eligible(data_dir, qroot):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    first, row, m = _two(data_dir, offer(SHELVES_TEXT, ref="todoist:103"), telegram=tg)
    assert first["outcome"] == "sent" and len(m.posts) == 1          # a changed task: the model is asked
    assert (row["decision"], row["reason"], row["outcome"]) == ("offer", "judge_spacing", "dropped"), row
    assert len(tg.calls) == 1 and texts(data_dir) == [PLANTS_TEXT]
    # the spaced-out item keeps its eligibility: no offer, no topic row, and the wake state of the first tick
    assert [r["offer_id"] for r in q(data_dir, "SELECT DISTINCT offer_id FROM offer_topics")] == [1]
    before = wake_state(data_dir)["evaluated_at"]
    assert before == first["finished_at"]
    row, _ = one_tick(data_dir, offer(SHELVES_TEXT, ref="todoist:103"), {"todoist": [PLANTS, {**SHELVES, "priority": "p2"}]},
                      now=T0 + 2 * HALF, telegram=tg)
    assert row["outcome"] == "sent" and len(tg.calls) == 2, row
    assert texts(data_dir) == [PLANTS_TEXT, SHELVES_TEXT] and wake_state(data_dir)["evaluated_at"] != before


def test_spacing_holds_at_base_rules_and_does_not_consume_the_wake(data_dir, qroot):
    world(data_dir, mode="pilot", level=None)     # no Controls level: base rules, the weekday band's 30-minute checks
    tg = FakeTelegram()
    first, _ = one_tick(data_dir, offer(PLANTS_TEXT, ref="todoist:102"), {"todoist": [PLANTS]}, telegram=tg)
    assert first["reason"] == "sent"
    both = {"todoist": [PLANTS, SHELVES]}
    row, _ = one_tick(data_dir, offer(SHELVES_TEXT, ref="todoist:103"), both, now=T0 + HALF, telegram=tg)
    assert (str(row.get("gate_reason")).split(",")[0], row["reason"]) == ("material_change", "judge_spacing"), row
    row, _ = one_tick(data_dir, offer(SHELVES_TEXT, ref="todoist:103"), both, now=T0 + 2 * HALF, telegram=tg)
    assert (str(row.get("gate_reason")).split(",")[0], row["reason"]) == ("material_change", "sent"), row
    assert texts(data_dir) == [PLANTS_TEXT, SHELVES_TEXT] and len(tg.calls) == 2


def test_a_question_counts_and_is_spaced_like_an_offer(data_dir, qroot):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    records = {"todoist": [PLANTS, SHELVES]}
    ask = question("Do you still have the shelf brackets for the garage shelves?", "todoist:103", "shelf-brackets")
    first, _ = one_tick(data_dir, ask, records, telegram=tg)
    assert (first["decision"], first["reason"]) == ("question", "sent"), first
    ask2 = question("Is the watering can for the plants still in the shed?", "todoist:102", "watering-can")
    records = {"todoist": [PLANTS, {**SHELVES, "priority": "p2"}]}     # a real reason to ask again (issue #24)
    row, _ = one_tick(data_dir, ask2, records, now=T0 + HALF, telegram=tg)
    assert (row["decision"], row["reason"]) == ("question", "judge_spacing"), row
    assert len(q(data_dir, "SELECT id FROM questions")) == 1          # a spaced-out question costs no budget
    row, _ = one_tick(data_dir, offer(PLANTS_TEXT, ref="todoist:102"), records, now=T0 + 2 * HALF, telegram=tg)
    assert (row["decision"], row["reason"]) == ("offer", "sent"), row


def test_a_time_critical_item_by_the_codes_measure_is_not_spaced_out(data_dir, qroot):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    records = {"todoist": [PLANTS], "calendar": [cal("dentist", "2026-11-27T10:00:00-05:00",
                                                     title="Dentist checkup")]}
    text = "Dentist checkup starts at 10:00."
    first, row, _ = _two(data_dir, offer(text, ref="cal:dentist"), records=records, telegram=tg)   # 09:30
    assert (row["decision"], row["reason"]) == ("offer", "sent"), row
    assert texts(data_dir) == [PLANTS_TEXT, text]


def test_the_models_time_critical_flag_alone_does_not_bypass_spacing(data_dir, qroot):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    _, row, _ = _two(data_dir, offer(SHELVES_TEXT, ref="todoist:103", time_critical=True), telegram=tg)
    assert row["reason"] == "judge_spacing" and texts(data_dir) == [PLANTS_TEXT] and len(tg.calls) == 1


def test_a_send_that_was_refused_does_not_count_toward_spacing(data_dir, qroot):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    first, _ = one_tick(data_dir, offer(PLANTS_TEXT, ref="todoist:102"), {"todoist": [PLANTS, SHELVES]}, telegram=tg)
    assert first["outcome"] == "sent"
    with closing(store.open_store(data_dir)) as conn:
        assert judge_tick._spaced_out(conn, T0 + HALF) is True
        assert judge_tick._spaced_out(conn, T0 + 2 * HALF) is False              # rolling 60 minutes
        with conn:
            conn.execute("UPDATE deliveries SET status = 'not_sent'")
        assert judge_tick._spaced_out(conn, T0 + HALF) is False
        with conn:   # a hands report or mission offer (no judge prompt) never counts
            conn.execute("UPDATE deliveries SET status = 'confirmed'")
            conn.execute("UPDATE offers SET prompt_hash = NULL")
        assert judge_tick._spaced_out(conn, T0 + HALF) is False


def test_practice_mode_is_not_spaced_because_that_is_pinned(data_dir):
    # tests/test_tick_judge.py::test_shadow_has_no_cap_or_spacing pins this; the brief says: then do not make
    # practice count toward the spacing rule
    world(data_dir)
    first, row, _ = _two(data_dir, offer(SHELVES_TEXT, ref="todoist:103"))
    assert (first["reason"], row["reason"]) == ("shadow_prepared", "shadow_prepared")
    assert texts(data_dir) == [PLANTS_TEXT, SHELVES_TEXT]


def test_practice_mode_counts_prepared_questions_toward_the_level_cap(data_dir):
    world(data_dir, level="balanced")                                # 1 question a day at Balanced (J5)
    records = {"todoist": [PLANTS]}
    ask = question("Is the watering can for the plants still in the shed?", "todoist:102", "watering-can")
    first, _ = one_tick(data_dir, ask, records)
    assert (first["decision"], first["reason"]) == ("question", "shadow_prepared"), first
    both = {"todoist": [PLANTS, SHELVES]}
    ask2 = question("Do you still have the shelf brackets for the garage shelves?", "todoist:103", "shelf-brackets")
    row, _ = one_tick(data_dir, ask2, both, now=T0 + 4 * HALF)
    assert (row["decision"], row["reason"]) == ("question", "question_budget"), row
