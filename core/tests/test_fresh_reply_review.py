"""Review regressions: local evidence, preferences and commitment timing."""
from datetime import timedelta
import pytest
from test_answer_status import ERRANDS, LATER, live, qrow, reply, facts  # noqa: F401  (fixture reuse)
from test_questions import T0
from ruby import commitments, questions, store


def _lane(conn, oid, lane, expires=None):
    """Link the delivered question offer to an open candidate for the same item (the shape a real candidate-driven
    offer has), optionally moving offer, question and candidate to ``lane``."""
    o = conn.execute("SELECT item_ref, item_source FROM offers WHERE id = ?", (oid,)).fetchone()
    cid = conn.execute("INSERT INTO candidates(item_ref, lane, source, status, expires_at, payload, created_at) "
                       "VALUES (?,?,?,'open',?,'{}',?)", (o[0], lane, o[1] or "todoist", expires,
                                                           store.iso(T0 - timedelta(minutes=1)))).lastrowid
    conn.execute("UPDATE offers SET lane = ?, candidate_id = ? WHERE id = ?", (lane, cid, oid))
    conn.execute("UPDATE questions SET lane = ? WHERE offer_id = ?", (lane, oid))
    return cid


def test_control_personal_linked_question_is_answered(live):
    conn, chat, mid, oid = live()
    _lane(conn, oid, "personal")
    out = reply(conn, chat, mid, "Yes")
    assert out is not None and out["kind"] == "status", out


def test_business_lane_question_status_reply_is_still_answered(live):
    """Business is a non-WORK lane that may carry questions; the stale veto must not make it unanswerable."""
    conn, chat, mid, oid = live()
    _lane(conn, oid, "business")
    out = reply(conn, chat, mid, "Yes")
    assert out is not None and out["kind"] == "status", (out, dict(qrow(conn)))


def test_business_lane_preference_is_still_recorded(live):
    conn, chat, mid, oid = live()
    _lane(conn, oid, "business")
    out = reply(conn, chat, mid, "I prefer reminders")
    assert out is not None and out["kind"] == "preference", out


def test_open_but_expired_candidate_permits_a_clear_reply_inside_question_window(live):
    conn, chat, mid, oid = live()
    _lane(conn, oid, "personal", expires=store.iso(T0 + timedelta(minutes=5)))
    out = reply(conn, chat, mid, "Not yet")
    assert out is not None, ("question still open until", qrow(conn)["expires_at"], "reply refused")


def test_contradictory_polar_preference_is_not_durable(live):
    """'No, I prefer reminders' to 'Want reminders...?' contradicts itself; it must not become a durable fact."""
    conn, chat, mid, oid = live(text=ERRANDS)
    reply(conn, chat, mid, "No, I prefer reminders")
    assert [f["fact"] for f in facts(conn)] == [], facts(conn)


def test_id_prefer_form_named_in_answer_kind_is_reachable(live):
    conn, chat, mid, oid = live(text="Which editor do you prefer, Vim or Emacs?", topic="editor")
    assert questions.answer_kind("I'd prefer Emacs") == "preference"
    out = reply(conn, chat, mid, "I'd prefer Emacs")
    assert out is not None and out["kind"] == "preference", out


NOW = T0


@pytest.mark.parametrize("text,want", [
    ("I'll get it done tonight", "time"),          # base: time; a future plan, not a completion
    ("will finish it tomorrow morning", "time"),   # base: time
    ("I'll have it completed by 7pm", "time"),     # base: time
    ("already did it this morning", "done"),       # base: done; a genuine whole completion
    ("did it yesterday", "done"),                  # base: done
    ("done by 7pm", "unparsed"),                   # base: done (wrongly closed); now unparsed (fix)
    ("done with part but not the rest", "unparsed"),
    ("done? not yet", "unparsed"),
    ("I'll get it done tonight?", "unparsed"),
    ("I will finish it tomorrow 99pm", "unparsed"),
    ("I will finish it tomorrow today", "unparsed"),
    ("I will finish it tomorrow but not the filing", "unparsed"),
    ("Done, thanks!", "done"),
])
def test_commitment_classify(text, want):
    got = commitments.classify(text, NOW)[0]
    assert got == want, (text, got)


@pytest.mark.parametrize("text", ["Yes, I'd prefer reminders", "Yes I would prefer reminders", "I’d prefer reminders"])
def test_explicit_preference_keeps_original_words(live, text):
    conn, chat, mid, _ = live(text=ERRANDS)
    assert reply(conn, chat, mid, text)["kind"] == "preference"
    assert [r["fact"] for r in facts(conn)] == [text]


@pytest.mark.parametrize("when", ["tomorrow at 7pm", "in 2 hours", "on Friday", "tonight, thanks",
                                  "in half an hour", "on Friday at 14:00", "tomorrow morning", "by 7:30pm",
                                  "by tomorrow", "by tomorrow morning", "by tomorrow 7pm", "by Friday",
                                  "by Friday at 7pm"])
def test_clear_future_promise_uses_same_time_as_short_reply(when):
    due = commitments.parse_time(when, T0)
    assert due is not None
    assert commitments.classify("I'll get it done " + when, T0) == ("time", due)


@pytest.mark.parametrize("when", ["tomorrow at 7pm?", "in 2 hours if possible", "on Friday or Monday",
                                  "tonight, but only half", "tomorrow at 32:00", "tomorrow at 7pm or 8pm",
                                  "by tomorrow or Friday", "by tomorrow if possible", "by Friday 99pm"])
def test_uncertain_or_invalid_future_promise_stays_chat(when):
    assert commitments.classify("I'll finish it " + when, T0) == ("unparsed", None)
