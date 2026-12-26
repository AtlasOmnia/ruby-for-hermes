"""Status replies vs durable answers. A clear status/polar reply ("yes", "not yet", "done", a bare choice)
closes the question without a learned fact or a permanent slot block; only an explicit, unambiguous preference in
the user's own words ("I prefer Emacs") is stored, scrubbed, without the model's question wording. A later clear
reply to the same question inside its window may correct it; identity and expiry rules still apply; ambiguous
replies stay chat. Real tick, real delivery rows, invented data only."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import MODEL, ready_script
from send_helpers import CHAT, FakeTelegram, write_env
from test_questions import CCFG, MEMBER, T0, TASK, USER, qdecision, run
from ruby import learned, paths, questions, rollup, secrets, store

ERRANDS = "Want reminders for errands like this one?"
EDITOR = "Which editor do you prefer, Vim or Emacs?"
TOKEN = "ghp_" + "Zq8Lm2Vx7Rt4Nw6Ks9Pd3Hf5Jb1Gc0Ya2Ue4Wo"[:36]   # invented, GitHub-shaped
LATER = T0 + timedelta(minutes=10)


@pytest.fixture
def live(data_dir):
    """A live question sent through the real tick -> (conn, chat_id, message_ref, offer_id)."""
    opened = []

    def _live(text=ERRANDS, topic="errand-reminders"):
        (data_dir / "collectors.json").write_text(json.dumps(CCFG))
        (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
        paths.set_mode(data_dir, "pilot", by="test", now=T0)
        write_env(data_dir.parent)
        rec = run(T0, {"todoist": [TASK]}, ready_script(qdecision(text=text, topic=topic)), transport=FakeTelegram())
        assert rec["reason"] == "sent"
        conn = store.open_store(data_dir)
        opened.append(conn)
        d = conn.execute("SELECT chat_id, message_ref, offer_id FROM deliveries").fetchone()
        return conn, d["chat_id"], d["message_ref"], d["offer_id"]
    yield _live
    for c in opened:
        c.close()


def reply(conn, chat, mid, text, now=LATER, **over):
    args = dict(home_chat_id=CHAT, chat_id=chat, chat_type="dm", from_bot=False, reply_to_message_id=mid,
                text=text, now=now)
    args.update(over)
    return questions.record_reply(conn, **args)


def qrow(conn):
    return conn.execute("SELECT * FROM questions").fetchone()


def facts(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM learned_facts ORDER BY id")]


def active_answers(conn):
    return [r["fact"] for r in learned.active_facts(conn) if r["source"] == "answer"]


# ---------- status replies close the question, store nothing ----------

@pytest.mark.parametrize("text", ["Yes", "yes please", "No", "No thanks", "Not yet", "Done", "Already done",
                                  "Yes, the evening before please", "Nope, tomorrow"])
def test_status_reply_closes_without_a_fact_or_slot_block(live, text):
    conn, chat, mid, oid = live()
    out = reply(conn, chat, mid, text)
    assert out == {"question_id": 1, "fact_id": None, "kind": "status"}
    q = qrow(conn)
    assert (q["state"], q["answer_via"], q["answer_fact_id"]) == ("answered", "reply", None)
    assert q["answered_at"] == store.iso(LATER)
    assert facts(conn) == []                                                        # nothing durable
    assert conn.execute("SELECT state, state_reason FROM offers WHERE id = ?", (oid,)).fetchone()[:] == (
        "resolved", "answered")
    assert not questions._answered_slot(conn, "preference", "errand-reminders")      # no permanent block
    nxt = et(2026, 11, 24, 10, 0)
    assert questions.block_reason(conn, text="Should errands get a heads-up the night before?", item_ref="todoist:9",
                                  category="preference", topic="errand-reminders", now=nxt) is None


def test_status_reply_never_supersedes_or_suppresses_inferred_facts(live):
    conn, chat, mid, _ = live()
    _, inferred_id = learned.upsert_inferred(conn, fact="Probably likes errand nudges", category="preference",
                                             topic="errand-reminders", source="session", evidence_ref="s:1",
                                             lane="personal", now=T0, confidence=0.5)
    assert reply(conn, chat, mid, "Yes")["kind"] == "status"
    assert learned.get(conn, inferred_id)["superseded_by"] is None
    assert inferred_id in [r["id"] for r in learned.active_facts(conn)]


def test_status_reply_allows_the_same_question_again_after_the_repeat_window(live):
    conn, chat, mid, _ = live()
    reply(conn, chat, mid, "Not yet")
    later = T0 + timedelta(days=questions.REPEAT_DAYS + 1)
    assert questions.block_reason(conn, text=ERRANDS, item_ref="todoist:1", category="preference",
                                  topic="errand-reminders", now=later) is None


def test_bare_choice_is_status_not_memory(live):
    conn, chat, mid, _ = live(EDITOR, "editor")
    assert reply(conn, chat, mid, "Emacs")["kind"] == "status"
    assert facts(conn) == [] and qrow(conn)["state"] == "answered"


def test_status_reply_counts_as_answered_but_adds_no_learned_fact(live):
    conn, chat, mid, _ = live()
    reply(conn, chat, mid, "Yes")
    doc = rollup.build(conn, LATER + timedelta(minutes=1), {"mode": "pilot", "ramp": "week1"}, hold=False)
    assert doc["productivity"]["questions_answered"] == 1
    assert doc["findings"]["learned_facts_added"]["answered"] == 0


# ---------- explicit preference persists only the user's scrubbed words ----------

@pytest.mark.parametrize("period", ["today", "yesterday", "last week", "last month", "last night"])
def test_time_limited_preference_does_not_become_a_permanent_fact(live, period):
    conn, chat, mid, _ = live()
    reply(conn, chat, mid, "I prefer reminders " + period)
    assert not facts(conn)


def test_explicit_preference_is_stored_in_the_users_words_only(live):
    conn, chat, mid, _ = live(EDITOR, "editor")
    out = reply(conn, chat, mid, "I prefer Emacs.")
    assert out["kind"] == "preference" and out["fact_id"]
    [fact] = facts(conn)
    assert fact["fact"] == "I prefer Emacs."                                          # no question wording
    assert "Vim" not in fact["fact"] and "editor" not in fact["fact"].casefold()
    assert (fact["source"], fact["inferred"], fact["category"], fact["topic"]) == ("answer", 0, "preference",
                                                                                     "editor")
    assert qrow(conn)["answer_fact_id"] == fact["id"]
    assert questions.block_reason(conn, text="Vim or Emacs for notes?", item_ref="todoist:9", category="preference",
                                  topic="editor", now=et(2026, 11, 24, 10, 0)) == "question_answered"


def test_preference_answer_is_scrubbed_before_it_is_cut(live, monkeypatch):
    conn, chat, mid, _ = live(EDITOR, "editor")
    monkeypatch.setattr(questions, "_clear_answer", lambda q, r: True)
    text = "I prefer " + "and " * 34 + TOKEN                                 # the token runs across character 160
    assert TOKEN[:12] in text[:questions.ANSWER_MAX_CHARS]
    out = reply(conn, chat, mid, text)
    assert out["kind"] == "preference"
    stored = learned.get(conn, out["fact_id"])["fact"]
    assert TOKEN[:12] not in stored and not secrets.contains(stored)


@pytest.mark.parametrize("text", ["I don't prefer Emacs", "I prefer Emacs, maybe", "I prefer Emacs but Vim too"])
def test_negated_or_hedged_preference_is_never_memory(live, text):
    conn, chat, mid, _ = live(EDITOR, "editor")
    out = reply(conn, chat, mid, text)
    assert out is None or out["kind"] == "status"
    assert facts(conn) == []


@pytest.mark.parametrize("text, kind", [
    ("I prefer Vim", "preference"), ("Yes, I'd prefer the evening", "preference"),
    ("I would prefer Emacs.", "preference"),
    ("I prefer not to say", "status"), ("I don't prefer Vim", "status"), ("I'd prefer Vim, I think", "status"),
    ("I prefer Vim but sometimes Emacs", "status"), ("I prefer Vim if it is quick", "status"),
    ("I never prefer Vim", "status"), ("Yes", "status"), ("Vim", "status"), ("prefer Vim", "status"),
])
def test_answer_kind_needs_an_unhedged_first_person_preference(text, kind):
    """Witness for the hedge veto on its own (``_clear_answer`` refuses most of these first)."""
    assert questions.answer_kind(text) == kind


# ---------- corrections ----------

def test_status_then_correction_then_preference_then_change_of_mind(live):
    conn, chat, mid, _ = live(EDITOR, "editor")
    assert reply(conn, chat, mid, "Emacs")["kind"] == "status"
    t2 = LATER + timedelta(minutes=5)
    assert reply(conn, chat, mid, "Vim", now=t2)["kind"] == "status"                 # corrected status
    assert facts(conn) == [] and qrow(conn)["answered_at"] == store.iso(t2)
    first = reply(conn, chat, mid, "I prefer Vim", now=t2 + timedelta(minutes=1))
    assert first["kind"] == "preference" and active_answers(conn) == ["I prefer Vim"]
    second = reply(conn, chat, mid, "I prefer Emacs", now=t2 + timedelta(minutes=2))
    assert second["fact_id"] != first["fact_id"] and active_answers(conn) == ["I prefer Emacs"]
    assert learned.get(conn, first["fact_id"])["superseded_by"] == second["fact_id"]
    assert qrow(conn)["answer_fact_id"] == second["fact_id"]
    again = reply(conn, chat, mid, "I prefer Emacs", now=t2 + timedelta(minutes=3))   # replay: no new row
    assert again["fact_id"] == second["fact_id"] and len(facts(conn)) == 2
    # A status reply after a durable answer does not silently rewrite or retract memory: it stays chat.
    assert reply(conn, chat, mid, "Vim", now=t2 + timedelta(minutes=4)) is None
    assert active_answers(conn) == ["I prefer Emacs"] and qrow(conn)["answer_fact_id"] == second["fact_id"]


def test_correction_after_the_answer_window_is_refused(live):
    conn, chat, mid, _ = live(EDITOR, "editor")
    reply(conn, chat, mid, "Emacs")
    late = T0 + questions.ANSWER_WINDOW + timedelta(minutes=1)
    assert reply(conn, chat, mid, "I prefer Vim", now=late) is None
    assert facts(conn) == [] and qrow(conn)["answered_at"] == store.iso(LATER)


@pytest.mark.parametrize("over", [{"chat_id": "999"}, {"reply_to_message_id": "77777"}, {"from_bot": True},
                                  {"chat_type": "group", "sender_id": MEMBER, "allowed_users": {USER}}])
def test_correction_keeps_the_identity_rules(live, over):
    conn, chat, mid, _ = live(EDITOR, "editor")
    reply(conn, chat, mid, "Emacs")
    assert reply(conn, chat, mid, "I prefer Vim", now=LATER + timedelta(minutes=1), **over) is None
    assert facts(conn) == [] and qrow(conn)["answered_at"] == store.iso(LATER)


def test_relay_path_uses_the_same_status_rule(live):
    conn, _, _, oid = live(EDITOR, "editor")
    assert questions.answer_for_offer(conn, oid, "Not yet", LATER) is None             # no option named
    assert questions.answer_for_offer(conn, oid, "Vim", LATER) == {"question_id": 1, "fact_id": None,
                                                                   "kind": "status"}
    out = questions.answer_for_offer(conn, oid, "I prefer Vim", LATER + timedelta(minutes=1))
    assert out["kind"] == "preference" and active_answers(conn) == ["I prefer Vim"]
    assert qrow(conn)["answer_via"] == "relay"


# ---------- ambiguous replies stay chat ----------

@pytest.mark.parametrize("text", ["Yes, and add milk to my list", "Yes but later", "Maybe", "Why?", "Yes?",
                                  "Done?", "Not sure", "yes if it rains", "Tell me more"])
def test_ambiguous_or_compound_reply_stays_chat(live, text):
    conn, chat, mid, _ = live()
    assert reply(conn, chat, mid, text) is None
    assert qrow(conn)["state"] == "asked" and facts(conn) == []
    assert questions.is_question_reply(conn, chat_id=chat, reply_to_message_id=mid)


# ---------- races: the decision is re-made inside the write transaction ----------

def test_stale_row_cannot_overwrite_a_newer_answer(live):
    conn, chat, mid, _ = live(EDITOR, "editor")
    stale = qrow(conn)
    assert reply(conn, chat, mid, "I prefer Vim")["kind"] == "preference"
    assert questions._answer(conn, stale, "reply", "I prefer Emacs", LATER + timedelta(minutes=1)) is None
    assert active_answers(conn) == ["I prefer Vim"]


def test_question_text_is_read_inside_the_transaction(live, monkeypatch):
    """A question rewritten between the caller's read and the write is judged by its stored text at write time."""
    conn, chat, mid, oid = live(EDITOR, "editor")
    real = questions._clear_answer
    seen = []

    def spy(q, r):
        seen.append((q, conn.in_transaction))
        return real(q, r)
    monkeypatch.setattr(questions, "_clear_answer", spy)
    assert reply(conn, chat, mid, "Emacs")["kind"] == "status"
    assert seen and seen[-1] == (EDITOR, True)


@pytest.mark.parametrize("change", ["forgotten", "superseded", "newer_than_status", "out_of_order"])
def test_old_question_cannot_restore_obsolete_memory(live, change):
    conn, chat, mid, _ = live(EDITOR, "editor")
    first = reply(conn, chat, mid, "Vim" if change == "newer_than_status" else "I prefer Vim")
    later = LATER + timedelta(minutes=2)
    if change == "forgotten":
        assert learned.forget(conn, first["fact_id"], later)
    elif change == "out_of_order":
        later = LATER - timedelta(minutes=1)
    else:
        learned.add_answer(conn, fact="I prefer another editor", category="preference", topic="editor", now=later)
    before = list(map(tuple, facts(conn)))
    assert reply(conn, chat, mid, "I prefer Emacs", now=later) is None
    assert list(map(tuple, facts(conn))) == before
