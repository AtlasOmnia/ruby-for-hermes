"""Public offer wording contract."""
from datetime import datetime, timezone

import pytest

from ruby.prompt import MAX_TEXT

NOW = datetime(2027, 1, 4, 10, tzinfo=timezone.utc)


def check(wording, bound=False, ask=False, **item):
    from ruby.offer_text import review
    return review(wording, item=item, annotation={}, action_bound=bound, want_ask=ask, now=NOW)


@pytest.mark.parametrize("sentence", ["Want me to bump its priority?", "Shall I book it?", "I can send it.",
                                      "I’ll pay it!", "I'll cancel it.", "Would you like me to move it?"])
def test_unbound_priority_offer_sentence_removed(sentence):
    assert check("Check the map. " + sentence + " Bring boots.") == (
        "Check the map. Bring boots.", False, ("unbound_action",))


def test_bound_action_text_untouched():
    text = "Map ready.  Want me to set a reminder?"
    assert check(text, bound=True) == (text, False, ())


def test_generic_help_offer_kept():
    assert check("Want me to help?") == ("Want me to help?", False, ())


def test_ask_not_stacked_on_existing_question():
    assert check("Ready? Bring boots.", ask=True) == ("Ready? Bring boots.", False, ("ask_skipped",))


def test_ask_kept_when_text_has_no_question():
    assert check("Bring boots. Shall I move it?", ask=True)[:2] == ("Bring boots.", True)


@pytest.mark.parametrize("pressure", ["Urgent", "ASAP", "right now", "Last chance", "Deadline today"])
def test_pressure_removed_without_due_or_cue(pressure):
    assert check(pressure + "! Check the map.", title="Trail map") == ("Check the map.", False, ("pressure",))


@pytest.mark.parametrize("item", [dict(due="2027-01-04"), dict(text="Return by noon"), dict(title="Meet at 3pm")])
def test_pressure_kept_with_due_or_cue(item):
    assert check("Urgent!", **item) == ("Urgent!", False, ())


def test_all_sentences_removed_falls_back_to_reminder():
    assert check("I can reschedule it.", text="Trail walk", due="2027-01-04") == (
        "Reminder: Trail walk — due today.", False, ("unbound_action", "reminder"))


@pytest.mark.parametrize("record", ["Map " * 150, "I'll send it.", "Urgent!", ""])
def test_idempotent_and_within_max_text(record):
    item = dict(title=record)
    text, ask, _ = check("I'll send it.", ask=True, **item)
    assert 0 < len(text) <= MAX_TEXT and "send" not in text and "Urgent" not in text
    assert check(text, ask=True, **item)[:2] == (text, ask)

@pytest.mark.parametrize("offer", ["I’m glad to handle that.", "I am happy to forward it.",
                                   "Leave it to me.", "I'll take care of it.", "I can do that for you."])
def test_unbound_promise(offer):
    assert check("Bring boots. " + offer)[0] == "Bring boots."


@pytest.mark.parametrize("source,due", [("Delayed yesterday. No deadline.", None),
                                        ("Review tomorrow", None), ("Review", "2027-02-10")])
def test_unrelated_time_is_not_support(source, due):
    result, _, codes = check("Urgent! Review due by noon.", text=source, due=due)
    assert "pressure" in codes and "Urgent" not in result and "noon" not in result


def test_stacked_questions_in_record_do_not_reappear():
    result, ask, _ = check("Ready?Next？", text="Which? Why?", ask=True)
    assert result == "Reminder: check this item." and not ask

@pytest.mark.parametrize('wording', ['Due tomorrow.', 'Due Tuesday.', 'By Tuesday, Jan 5.'])
def test_preserve_verified_date(wording):
    assert check(wording, due='2027-01-05')[0] == wording
    assert check(wording, due='2027-01-06')[0] != wording
