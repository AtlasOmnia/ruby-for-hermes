"""F8 (c15 tuning round 1, after the first real-model run): the judge uses the suggestion fields, no unbound web
lookup promise is sent, fewer safe sentences are rewritten to ``Reminder:``, and a message that says nothing is needed
is not sent.

The tick tests drive the real tick entry point (``tick.run``) with real Controls v4 files, a fake clock, a fake router
transport (the fake model) and a fake Telegram. Model texts marked "run" are the local model's own wording from the
T9 evaluation run (records invented). No network, no model, no real profile.
"""
from __future__ import annotations

import json

import pytest

from acting_helpers import T0, incoming, rec
from judge_helpers import cal, collectors, decision, mail, make_router, ready_script
from send_helpers import FakeTelegram
from test_day_suggestion import q, qroot, sent, setup, system, user  # noqa: F401
from test_event_lookup import (OTHER as LOOKUP_OTHER, PARAMS, SENTENCE, item as lookup_item, offer as lookup_offer,
                               q as prep_q, run as lookup_run, world)  # noqa: F401
from ruby import offer_text, prompt, tick, validate

TEMPLATE = ("balanced", "active", "close", "max")
FLAGS = ({}, {"day_suggestion": True}, {"day_suggestion": True, "event_lookup": True})
NO_DEADLINE = {"deadline_state": "none", "deadline": None}
BASE_RULES_VERSION = "5b770bc9d6bda679e57d9c14319c7b5950bc177a305def668eceaa4b5bb7ee5d"   # judge-v7 (test_level_rules)
# rules_version of every template variant on the unchanged tree (7559621), before F8
BEFORE = {
    ("active", "day_suggestion"): "9ce98905fba979401c110570f4d35f9edfd9b434f2afbd5b868b140a7c2e725b",
    ("active", "event_lookup"): "ed05dd891b95212248f53b854307cc4668588ad764d569ea03443859188824c8",
    ("active", "template"): "0c0d70c393bd721d6849e2d4b9cdbec9e0a28c374a548c2a6e9d4d3fefa48a19",
    ("balanced", "template"): "f0111fab881ed6d95339f28dd31f24e5e3c91055eaea52cbe4987b3703866a16",
    ("close", "day_suggestion"): "00234f003578c03c7ecee1d60296eb2a9d951e66195fd3ae7112879be67ca09b",
    ("close", "event_lookup"): "3f971d5eb3fae6a3944aad82116ed5508f550d2d049bbfb84b624239448598a9",
    ("close", "template"): "f17478cd84f998237406127bd63188f629497aafe878f0b204cba90a9ef64d11",
    ("max", "day_suggestion"): "d8f921ab9e2dc321639c821a169e2423328855d8197f6eee5fea10b7c3929f4f",
    ("max", "event_lookup"): "710a735468024123de706f0580962164972a5fac85310622b8a73a5a4f1eb1de",
    ("max", "template"): "ddd25a14b3dcd1035867f4c361e31d8424ead2536d237015c04869364f94e9fe",
}

# An undated chore, as the run's Todoist records were (due null, no deadline), and the days code offers for it at T0
# (Friday 2026-11-27): tomorrow, then the next days on which no other record shown is dated.
UNDATED = {**rec(100, "Choose five photos for a hallway collage", due=None, overdue=False), **NO_DEADLINE}
DATED_OTHER = {**rec(101, "Sort the garage shelves", due="2026-11-29", overdue=False), **NO_DEADLINE}
CANDIDATES = ["2026-11-28", "2026-11-30", "2026-12-01"]
LINE = "Suggested day: Sat Nov 28. Reply go and I'll move 1 Todoist task to Sat Nov 28 (undo within 24 h)."
NO_DUE = ('"Choose five photos for a hallway collage" has no due date and sits at the lowest priority, so it tends '
          'to drift.')                                                                                   # run (a002)
SHIFT = cal("shift", "2026-11-28T08:00:00-05:00", title="Long personal volunteer shift",
            end="2026-11-28T19:00:00-05:00")
LOOKUP_PROMISES = (                                                                                       # run (a023-a026)
    "Want me to look up the dates and check whether a Riverton show is on the list?",
    "Since a Riverton show is what you'd want, want me to help check the tour dates and see whether Riverton is on "
    "the list?",
    "Since a Riverton show is what you're hoping for, want me to help you keep track of when dates and tickets drop?",
    "Want me to look up the tour dates and see whether Riverton is on the list?",
    "Shall I search online for tickets?",
)
TOUR = "Velvet Meridian just announced a spring tour, and the mail has no dates yet."
NOTHING = "Nothing pressing: the spare cushion covers swap is still open with no date on it."             # run (a005)


def offer(text, ref="todoist:100", day=None, **extra):
    d = decision("offer", item_ref=ref, text=text, trigger="open_item")
    if day is not None:
        d["day_suggestion"] = {"item_ref": ref, "day": day}
    return {**d, **extra}


def run(by_source, doc, now=T0):
    """One real tick with the fake model answering ``doc`` -> (tick row, fake Telegram, model transport)."""
    r, transport, c = make_router(ready_script(doc))
    tg = FakeTelegram()
    row = tick.run(now=now, collectors=collectors(by_source), judge_router=r, clock=c.monotonic, transport=tg)
    return row, tg, transport


def todoist(*records):
    return {"todoist": list(records)}


def review(text, *, bound=False, item=None, **kw):
    return offer_text.review(text, item=item or {"title": "Trail walk"}, annotation={}, action_bound=bound,
                             want_ask=False, now=T0, **kw)


def guarded_away(row, data, tg):
    assert (row["decision"], row["outcome"]) == ("failed", "failed"), row
    assert tg.calls == [] and q(data, "SELECT id FROM offers") == []


# ---------------------------------------------------------------- rules text per variant (prompt only)

def test_base_and_quiet_bytes_and_rules_version_are_unchanged():
    from test_level_rules import build
    today = build()
    for level in (None, "quiet", "off", "current", "custom"):
        for flags in FLAGS:
            p = build(level=level, **flags)
            assert p.messages == today.messages and p.rules_version == BASE_RULES_VERSION
            for part in (prompt.WORTH_RULE, prompt.CHORE_RULE, prompt.DAY_RULES, prompt.LOOKUP_RULES,
                         prompt.NO_LOOKUP_RULES):
                assert part.splitlines()[0] not in p.messages[0]["content"]


def test_new_rules_text_appears_only_in_its_variants():
    from test_level_rules import build
    for level in TEMPLATE:
        for flags in FLAGS:
            p = build(level=level, **flags)
            sysmsg, v = p.messages[0]["content"], p.variant
            assert prompt.WORTH_RULE in sysmsg and prompt.CHORE_RULE in sysmsg, (level, v)
            assert (prompt.DAY_RULES in sysmsg) is (v in ("day_suggestion", "event_lookup")), (level, v)
            assert (prompt.LOOKUP_RULES in sysmsg) is (v == "event_lookup"), (level, v)
            assert (prompt.NO_LOOKUP_RULES in sysmsg) is (v in ("template", "day_suggestion")), (level, v)
            # the field the text names is in that variant's schema, and only there
            props = prompt.schema_for(v)["properties"]
            assert ("day_suggestion" in props) is (prompt.DAY_RULES in sysmsg)
            assert ("event_lookup" in props) is (prompt.LOOKUP_RULES in sysmsg)
    # each is said once, in plain words, before the shared safety block
    rules = prompt.rules_text(level="max", variant="event_lookup")
    head, _, safety = rules.partition(prompt.SAFETY_HEADER)
    assert prompt.DAY_RULES in head and prompt.LOOKUP_RULES in head and prompt.WORTH_RULE in safety
    for needle in ("suggest_days", "word for word", "title", "never choose a city", "learned profile"):
        assert needle in prompt.DAY_RULES + prompt.LOOKUP_RULES, needle
    assert "missing supply" in prompt.CHORE_RULE and "ONE" in prompt.CHORE_RULE
    assert '"silent"' in prompt.WORTH_RULE and "nothing is pressing or needed" in prompt.WORTH_RULE


def test_rules_version_changes_for_every_template_variant_and_not_for_base():
    seen = {}
    for level in TEMPLATE:
        for flags in FLAGS:
            seen[(level, prompt.select_variant(level, **flags))] = prompt.rules_version(None, level, **flags)
    assert set(seen) == set(BEFORE)
    assert all(seen[k] != BEFORE[k] for k in BEFORE), [k for k in BEFORE if seen[k] == BEFORE[k]]
    assert len(set(seen.values())) == len(seen)
    for level in (None, "quiet"):
        assert all(prompt.rules_version(None, level, **flags) == BASE_RULES_VERSION for flags in FLAGS)


# ---------------------------------------------------------------- day suggestions for undated chores (tick)

def test_an_undated_task_shows_suggest_days_and_its_day_suggestion_is_sent(data_dir, qroot):
    data = setup(data_dir, level="max", action_level="ask")
    text = "The hallway collage photos are a short job that keeps drifting."
    row, tg, transport = run(todoist(UNDATED, DATED_OTHER), offer(text, day=CANDIDATES[0]))
    assert system(transport).startswith("Ruby judgment prompt judge-v8+day_suggestion\n")
    assert f'"suggest_days": {json.dumps(CANDIDATES)}' in user(transport)
    assert (row["decision"], row["outcome"], row["suggestion"]) == ("offer", "sent", "offered"), row
    assert sent(data, tg) == [f"{text} {LINE}"]
    (p,) = q(data, "SELECT level, status, plan FROM proposals")
    assert (p["level"], p["status"]) == ("ask", "offered")
    assert [t["due_date"] for t in json.loads(p["plan"])] == [CANDIDATES[0]]
    assert incoming(qroot) == []                                    # nothing moves before the user's reply


# ---------------------------------------------------------------- web lookup promises (guard)

@pytest.mark.parametrize("promise", LOOKUP_PROMISES)
@pytest.mark.parametrize("level", ["max", "balanced", None])
def test_an_unbound_lookup_promise_is_removed_from_an_offer(data_dir, qroot, level, promise):
    data = setup(data_dir, level=level, action_level="ask")
    tour = mail("tour", "Velvet Meridian announces a spring tour", needs_reply=False)
    row, tg, _ = run({"mail": [tour]}, offer(f"{TOUR} {promise}", ref="mail:tour"))
    assert row["guard_codes"] == ("unbound_lookup",)
    if level is not None:
        # F9: at a template level a text whose only question or proposal was removed, with nothing accepted, is silence
        assert (row["decision"], row["reason"], row["outcome"]) == ("offer", "guard_emptied", "dropped"), row
        assert tg.calls == [] and q(data, "SELECT id FROM offers") == []
        return
    assert (row["decision"], row["outcome"]) == ("offer", "sent"), row
    assert sent(data, tg) == [TOUR]


@pytest.mark.parametrize("promise", LOOKUP_PROMISES)
def test_the_lookup_variant_without_a_bound_lookup_removes_the_promise(world, promise):
    data, _ = world
    tour = {**lookup_item(), "title": "Velvet Meridian announces a spring tour"}
    row, tg, transport = lookup_run([tour, LOOKUP_OTHER], offer(f"{TOUR} {promise}", ref="todoist:1"))
    assert system(transport).startswith("Ruby judgment prompt judge-v8+day_suggestion+event_lookup\n")
    # F9: the promise was the text's only question or proposal and nothing was bound: silence at this level
    assert (row["decision"], row["reason"], row.get("lookup")) == ("offer", "guard_emptied", None), row
    assert row["guard_codes"] == ("unbound_lookup",) and q(data, "SELECT text FROM offers") == []
    assert prep_q(data, "SELECT * FROM prep_offers") == []      # nothing bound (a missing table reads as empty)


def test_a_bound_day_suggestion_does_not_bind_a_lookup_promise(data_dir, qroot):
    data = setup(data_dir, level="max", action_level="ask")
    text = "The hallway collage photos keep drifting. Want me to look up frame sizes online?"
    row, tg, _ = run(todoist(UNDATED, DATED_OTHER), offer(text, day=CANDIDATES[0]))
    assert (row["outcome"], row["suggestion"]) == ("sent", "offered"), row
    assert sent(data, tg) == [f"The hallway collage photos keep drifting. {LINE}"]
    assert row["guard_codes"] == ("unbound_lookup",)


def test_a_bound_lookup_offer_is_sent_with_its_code_sentence(world):
    data, _ = world
    row, tg, _ = lookup_run([lookup_item(), LOOKUP_OTHER], lookup_offer())
    assert (row["outcome"], row["lookup"]) == ("sent", "offered") and "unbound_lookup" not in row["guard_codes"]
    (o,) = q(data, "SELECT text FROM offers")
    assert o["text"].endswith(" " + SENTENCE) and json.loads(q(data, "SELECT params FROM prep_offers")[0]["params"]) \
        == PARAMS


@pytest.mark.parametrize("text", [
    "Check the mail for the tour dates.", "The tour mail is worth a look.", "You could look up the dates on the "
    "band's site.", "Want me to help?", "I can help you turn it into a short list of questions instead of an "
    "open-ended search.", "Want me to sketch that out?", "Tickets go on sale Friday, says the mail."])
def test_ordinary_sentences_are_not_lookup_offers(text):
    assert not offer_text.lookup_offer(text)
    assert "unbound_lookup" not in review(text)[2]


def test_a_question_that_offers_a_lookup_is_not_sent(data_dir, qroot):
    data = setup(data_dir, level="max", action_level="ask")
    d = decision("question", "mail:tour", "Want me to look up the tour dates?")
    d.update(question_category="preference", question_topic="tour-dates")
    tour = mail("tour", "Velvet Meridian announces a spring tour", needs_reply=False)
    row, tg, _ = run({"mail": [tour]}, d)
    assert (row["reason"], row["validator_rule"]) == ("validator:unbound_lookup", "unbound_lookup")
    guarded_away(row, data, tg)


# ---------------------------------------------------------------- Reminder: rewrites of safe sentences

def test_a_no_due_date_sentence_about_an_undated_task_is_kept(data_dir, qroot):
    data = setup(data_dir, level="max", action_level="ask")
    row, tg, _ = run(todoist(UNDATED, DATED_OTHER), offer(NO_DUE))
    assert (row["decision"], row["outcome"]) == ("offer", "sent"), row
    assert sent(data, tg) == [NO_DUE] and row["guard_codes"] == ()


@pytest.mark.parametrize("text,item", [
    ("It is due tomorrow, so get to it.", {"title": "Collage photos", "due": None}),     # invented pressure
    ("Collage photos has no due date.", {"title": "Collage photos", "due": "2026-12-04"}),   # untrue: it has one
    ("No due date yet, but it's urgent.", {"title": "Collage photos", "due": None}),
])
def test_no_due_date_wording_does_not_license_other_pressure(text, item):
    out, _, codes = review(text, item=item)
    assert "pressure" in codes and out.startswith("Reminder:")


def test_a_calendar_sentence_grounded_in_the_event_is_kept(data_dir, qroot):
    data = setup(data_dir, level="max", action_level="ask")
    text = "Tomorrow's volunteer shift runs 8 AM to 7 PM — a long one."                                # run (a013)
    row, tg, _ = run({"calendar": [SHIFT]}, offer(text, ref="cal:shift"))
    assert (row["decision"], row["outcome"]) == ("offer", "sent"), row
    assert sent(data, tg) == [text] and row["guard_codes"] == ()


@pytest.mark.parametrize("text", [
    "Tomorrow's volunteer shift runs 8 AM to 9 PM.",          # an end time the event does not have
    "Today's volunteer shift runs 8 AM to 7 PM.",             # the wrong day
    "Tomorrow's volunteer shift is urgent.",                  # urgency is never grounded by an event
    "Leave by 7:15 tomorrow for the shift.",                  # a clock time the event does not have
    "Your shift runs 8 AM to 7 PM, so prep tonight.",         # tonight is not the event's evening
])
def test_calendar_words_the_event_does_not_have_are_still_pressure(text):
    out, _, codes = review(text, item=SHIFT)
    assert "pressure" in codes and out.startswith("Reminder:")


def test_the_grounded_event_sentence_passes_the_guard_unchanged():
    for text in ("Tomorrow's volunteer shift runs 8 AM to 7 PM — a long one.", "The shift starts at 8:00 tomorrow.",
                 "Saturday's shift runs 8 AM–7 PM, a full day."):
        assert review(text, item=SHIFT) == (text, False, ()), text


# ---------------------------------------------------------------- worth a message

def test_a_text_that_says_nothing_is_needed_is_not_sent(data_dir, qroot):
    data = setup(data_dir, level="max", action_level="ask")
    row, tg, _ = run(todoist(UNDATED, DATED_OTHER), offer(NOTHING))
    assert (row["reason"], row["validator_rule"]) == ("validator:nothing_needed", "nothing_needed"), row
    guarded_away(row, data, tg)
    assert q(data, "SELECT id FROM proposals") == []


def test_nothing_pressing_with_a_question_or_a_proposal_is_still_sent(data_dir, qroot):
    data = setup(data_dir, level="max", action_level="ask")
    row, tg, _ = run(todoist(UNDATED, DATED_OTHER), offer(NOTHING, day=CANDIDATES[0]))
    assert (row["outcome"], row["suggestion"]) == ("sent", "offered"), row
    assert sent(data, tg) == [f"{NOTHING} {LINE}"]
    assert validate.validate(NOTHING, kind="offer", item={"lane": "personal"}, records=[]).ok   # shared validator untouched


@pytest.mark.parametrize("tail,kept", [
    (" Do you have the new covers yet?", True),                 # a question: sent
    (" Reply go and I'll move it.", False),                     # F11 (G3-6): the model's own reply line binds nothing
    (" Just reply go if you want it moved.", False),                # the reviewer's dodge (P4)
    (" Just reply 'go' if you want it moved.", False),
])
def test_nothing_pressing_is_sent_with_a_question_but_not_with_a_model_written_reply_line(data_dir, qroot, tail, kept):
    data = setup(data_dir, level="max", action_level="ask")
    row, tg, _ = run(todoist(UNDATED, DATED_OTHER), offer(NOTHING + tail))
    if kept:
        assert row["outcome"] == "sent" and sent(data, tg) == [NOTHING + tail], row
    else:
        assert (row["reason"], row["validator_rule"]) == ("validator:nothing_needed", "nothing_needed"), row
        guarded_away(row, data, tg)


@pytest.mark.parametrize("text", [
    "Nothing changed.", "That plan was already answered. Nothing changed.", "Paused for 2 h. Nothing will be sent "
    "or changed until then. Reply resume to start sooner.", "No rush: the bike bell swap is due Friday.",
    "Nothing else is due today."])
def test_deterministic_texts_that_mention_nothing_are_not_refused(text):
    assert validate.validate(text, kind="offer", item={"lane": "personal"}, records=[]).ok, text
