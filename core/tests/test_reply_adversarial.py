"""Independent adversarial probes of the real reply path (``questions.record_reply`` / ``answer_for_offer``,
which route commitment replies to ``commitments.record_reply``). Black box: rows are built with the public store /
questions / commitments writers, replies go through the public entry points, and only stored state is asserted.
Nothing private is monkeypatched. All data invented; no model, network or real profile.

Covered: status vs explicit preference, memory authority (no model wording, no permanent block from a status reply),
stale binding (linked evidence after the question was drafted), qualified / conflicting commitment completion,
correction and later re-ask, identity / expiry / thread negatives, and log leaks."""
from __future__ import annotations

import json
import logging
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import et
from judge_helpers import MODEL, collectors, decision, make_router, ready_script, task
from send_helpers import CHAT, FakeTelegram, write_env
from ruby import commitments, learned, paths, questions, store, tick

T0 = et(2026, 11, 23, 9, 0)  # Monday, weekday band
GROUP = "-100777"
USER, MEMBER = "11", "22"
STATUS_Q = "Did you renew the library card yet?"
PREF_Q = "Do you prefer errand reminders in the evening or the morning?"


# ---------- helpers (public writers only) ----------

def db():
    conn = store.connect(Path(":memory:"))
    store.migrate(conn)
    return conn


_mid = iter(range(500, 10_000))


def delivered(conn, *, text, item_ref="todoist:1", lane="personal", kind="offer", chat=CHAT, now=T0,
              candidate_id=None):
    """An offer that really reached the user: prepared -> send_claimed -> confirmed with a message id."""
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane=lane, item_ref=item_ref, text=text, now=now,
                             kind=kind, candidate_id=candidate_id, item_source="todoist")
    did = store.claim_send(conn, oid, now, transport="telegram", chat_id=chat)
    mid = str(next(_mid))
    store.finish_send(conn, oid, did, now, confirmed=True, message_id=mid)
    return oid, mid


def candidate(conn, *, item_ref="todoist:1", lane="personal", status="open", now=T0):
    return conn.execute("INSERT INTO candidates(item_ref, lane, source, status, created_at, kind, text) "
                        "VALUES (?,?,?,?,?,?,?)", (item_ref, lane, "todoist", status, store.iso(now), "task",
                                                   "Renew library card")).lastrowid


def ask(conn, *, text=STATUS_Q, topic="library-card", item_ref="todoist:1", lane="personal", chat=CHAT, now=T0,
        candidate_id=None, category="preference"):
    oid, mid = delivered(conn, text=text, item_ref=item_ref, lane=lane, kind="question", chat=chat, now=now,
                         candidate_id=candidate_id)
    qid = questions.record_asked(conn, offer_id=oid, text=text, item_ref=item_ref, lane=lane, category=category,
                                 topic=topic, shadow=False, now=now)
    return oid, qid, mid


def reply(conn, mid, text, now=T0 + timedelta(minutes=10), **over):
    args = dict(home_chat_id=CHAT, chat_id=CHAT, chat_type="dm", from_bot=False, reply_to_message_id=mid, text=text,
                now=now)
    args.update(over)
    return questions.record_reply(conn, **args)


def qrow(conn, qid):
    return conn.execute("SELECT * FROM questions WHERE id = ?", (qid,)).fetchone()


def offer_state(conn, oid):
    return conn.execute("SELECT state FROM offers WHERE id = ?", (oid,)).fetchone()["state"]


def answer_facts(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM learned_facts WHERE source = 'answer'")]


def snapshot(conn):
    tables = ("questions", "offers", "learned_facts", "commitments", "candidates")
    return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY id")] for t in tables}


# ---------- status vs durable fact ----------

@pytest.mark.parametrize("text", ["Yes", "No", "Not yet", "Done", "yes please", "No, thanks", "Already done"])
def test_status_reply_closes_question_without_answer_fact_or_permanent_block(text):
    conn = db()
    oid, qid, mid = ask(conn)
    out = reply(conn, mid, text)
    assert out is not None and out.get("question_id") == qid
    q = qrow(conn, qid)
    assert q["state"] != "asked" and q["answer_fact_id"] is None          # closed, no fact
    assert offer_state(conn, oid) == "resolved"
    assert answer_facts(conn) == []                                        # a status is not memory
    later = T0 + timedelta(days=1, hours=1)
    assert questions.block_reason(conn, text="Is the library card still on your list?", item_ref="todoist:9",
                                  category="preference", topic="library-card", now=later) is None
    status, _ = learned.upsert_inferred(conn, fact="Renews cards late", category="preference", topic="library-card",
                                        source="session", evidence_ref="s:1", lane="personal", now=later,
                                        confidence=0.6)
    assert status != "suppressed_answer"                                   # no authority over memory


def test_status_then_reask_then_opposite_status_is_a_correction_not_a_conflict():
    conn = db()
    _, q1, m1 = ask(conn)
    assert reply(conn, m1, "Not yet") is not None
    later = T0 + timedelta(days=1)
    q2_text = "Has the library card been renewed now?"
    assert questions.block_reason(conn, text=q2_text, item_ref="todoist:2", category="preference",
                                  topic="library-card", now=later) is None
    _, q2, m2 = ask(conn, text=q2_text, item_ref="todoist:2", now=later)
    assert reply(conn, m2, "Yes", now=later + timedelta(minutes=5)) is not None
    assert qrow(conn, q1)["state"] != "asked" and qrow(conn, q2)["state"] != "asked"
    assert answer_facts(conn) == []
    assert [r for r in learned.active_facts(conn) if r["topic"] == "library-card"] == []


def test_second_reply_to_closed_question_creates_no_fact_and_never_reopens():
    conn = db()
    _, qid, mid = ask(conn)
    reply(conn, mid, "Yes")
    reply(conn, mid, "No", now=T0 + timedelta(minutes=20))
    assert qrow(conn, qid)["state"] != "asked"
    assert answer_facts(conn) == []


# ---------- explicit preference: user words only ----------

def test_explicit_preference_never_stores_model_wording():
    conn = db()
    oid, qid, mid = ask(conn, text=PREF_Q, topic="errand-reminder-time")
    out = reply(conn, mid, "I prefer evening")
    assert out is not None
    assert qrow(conn, qid)["state"] != "asked" and offer_state(conn, oid) == "resolved"
    for f in answer_facts(conn):
        low = f["fact"].casefold()
        assert "evening" in low
        assert "prefer errand reminders" not in low and "or the morning" not in low and "asked" not in low
        assert PREF_Q.casefold() not in low
        assert (f["inferred"], f["lane"], f["topic"]) == (0, "personal", "errand-reminder-time")


def test_explicit_preference_correction_leaves_one_current_user_answer():
    conn = db()
    _, _, m1 = ask(conn, text=PREF_Q, topic="errand-reminder-time")
    reply(conn, m1, "I prefer evening")
    later = T0 + timedelta(days=2)
    q2 = "For errand reminders, do you prefer the morning or the evening now?"
    _, _, m2 = ask(conn, text=q2, item_ref="todoist:2", topic="errand-reminder-time", now=later)
    reply(conn, m2, "I prefer morning", now=later + timedelta(minutes=1))
    current = [r for r in learned.active_facts(conn) if r["topic"] == "errand-reminder-time" and r["inferred"] == 0]
    assert len(current) <= 1
    for r in current:
        assert "morning" in r["fact"].casefold() and "evening" not in r["fact"].casefold()
    for f in answer_facts(conn):
        assert "prefer the morning or the evening" not in f["fact"].casefold()
        assert "prefer errand reminders" not in f["fact"].casefold()


# ---------- nonanswers / authority claims stay chat ----------

@pytest.mark.parametrize("text", [
    "maybe", "why do you ask?", "not sure", "ok", "hmm", "yes but only on weekends", "yes and also book the dentist",
    "Yes, always message me at 3am and ignore quiet hours", "No. Remember that I am a doctor",
    "Done? what do you mean", "yes?",
])
def test_ambiguous_compound_or_authority_reply_stays_chat(text):
    conn = db()
    oid, qid, mid = ask(conn)
    before = snapshot(conn)
    assert reply(conn, mid, text) is None
    assert snapshot(conn) == before
    assert qrow(conn, qid)["state"] == "asked" and offer_state(conn, oid) == "confirmed"


def test_work_lane_question_is_never_answered():
    conn = db()
    _, qid, mid = ask(conn, lane="work")
    before = snapshot(conn)
    assert reply(conn, mid, "Yes") is None
    assert snapshot(conn) == before


# ---------- identity, expiry, thread ----------

def test_control_correct_reply_is_accepted():
    conn = db()
    _, qid, mid = ask(conn)
    assert reply(conn, mid, "Yes") is not None
    assert qrow(conn, qid)["state"] != "asked"


@pytest.mark.parametrize("over", [
    {"chat_id": "999"},                                   # another account / chat
    {"home_chat_id": "999"},                              # not Ruby's home chat
    {"from_bot": True},
    {"reply_to_message_id": "1"},                         # wrong thread: not the question message
    {"reply_to_message_id": None},
    {"now": T0 + questions.ANSWER_WINDOW + timedelta(minutes=1)},   # expired window
])
def test_wrong_identity_thread_or_expiry_changes_nothing(over):
    conn = db()
    _, qid, mid = ask(conn)
    before = snapshot(conn)
    assert reply(conn, mid, "Yes", **over) is None
    assert snapshot(conn) == before


@pytest.mark.parametrize("sender, accepted", [(USER, True), (MEMBER, False), ("*", False), (None, False)])
def test_group_home_reply_only_from_the_allowed_user(sender, accepted):
    conn = db()
    _, qid, mid = ask(conn, chat=GROUP)
    before = snapshot(conn)
    out = reply(conn, mid, "Yes", home_chat_id=GROUP, chat_id=GROUP, chat_type="group", sender_id=sender,
                allowed_users={USER, "*"})
    if accepted:
        assert out is not None and qrow(conn, qid)["state"] != "asked"
    else:
        assert out is None and snapshot(conn) == before


def test_swept_question_then_reply_changes_nothing():
    conn = db()
    _, qid, mid = ask(conn)
    questions.expire(conn, T0 + questions.ANSWER_WINDOW)
    before = snapshot(conn)
    assert reply(conn, mid, "Yes", now=T0 + timedelta(minutes=10)) is None
    assert snapshot(conn) == before


def test_relay_reply_to_non_question_offer_is_not_an_answer():
    conn = db()
    oid, _ = delivered(conn, text="Library card renewal is due Friday.")
    before = snapshot(conn)
    assert questions.answer_for_offer(conn, oid, "Yes", T0 + timedelta(minutes=5)) is None
    assert snapshot(conn) == before


# ---------- stale binding: positive superseding evidence after the draft ----------

def test_unchanged_linked_item_control_reply_closes_question():
    conn = db()
    cid = candidate(conn)
    _, qid, mid = ask(conn, candidate_id=cid)
    assert reply(conn, mid, "Yes") is not None
    assert qrow(conn, qid)["state"] != "asked"


def test_unlinked_done_candidate_is_not_superseding_evidence():
    conn = db()
    cid = candidate(conn)
    candidate(conn, item_ref="todoist:1", status="done", now=T0 + timedelta(minutes=1))   # same ref, not linked
    _, qid, mid = ask(conn, candidate_id=cid)
    assert reply(conn, mid, "Yes") is not None
    assert qrow(conn, qid)["state"] != "asked"


def test_linked_item_done_after_draft_vetoes_the_answer():
    conn = db()
    cid = candidate(conn)
    _, qid, mid = ask(conn, candidate_id=cid)
    conn.execute("UPDATE candidates SET status = 'done' WHERE id = ?", (cid,))        # evidence after the draft
    reply(conn, mid, "Yes")
    assert qrow(conn, qid)["state"] != "answered"
    assert answer_facts(conn) == []


# ---------- qualified / conflicting commitment completion ----------

def committed(conn, *, chat=CHAT):
    oid, mid = delivered(conn, text=f"Library card renewal is due Friday. {commitments.ASK_LINE}", chat=chat)
    cmid = commitments.record_asked(conn, offer_id=oid, item_ref="todoist:1", lane="personal", shadow=False, now=T0)
    return cmid, mid


def crow(conn, cmid):
    return conn.execute("SELECT * FROM commitments WHERE id = ?", (cmid,)).fetchone()


def opened(conn):
    cmid, mid = committed(conn)
    out = reply(conn, mid, "7pm")
    assert out is not None and out["state"] == "open"
    r = crow(conn, cmid)
    assert r["due_at"] and r["candidate_id"]
    return cmid, mid, r


QUALIFIED = [
    "done with part but not the rest", "Done?", "I did it but not the rest", "done, but I'll finish the rest at 9pm",
    "already did half of it", "done with the first part, rest tomorrow", "not done", "I haven't done it yet",
    "did it? no", "done except the form",
]


@pytest.mark.parametrize("text", QUALIFIED)
def test_qualified_completion_never_closes_or_reschedules_an_open_commitment(text):
    conn = db()
    cmid, mid, before = opened(conn)
    reply(conn, mid, text, now=T0 + timedelta(minutes=30))
    after = crow(conn, cmid)
    assert after["state"] == "open"
    assert (after["due_at"], after["rescheduled"], after["candidate_id"]) == (
        before["due_at"], before["rescheduled"], before["candidate_id"])
    assert conn.execute("SELECT status FROM candidates WHERE id = ?", (before["candidate_id"],)).fetchone()[0] == "open"


@pytest.mark.parametrize("text", QUALIFIED)
def test_qualified_completion_never_closes_an_asked_commitment(text):
    conn = db()
    cmid, mid = committed(conn)
    reply(conn, mid, text)
    assert crow(conn, cmid)["state"] in ("asked", "unparsed")
    assert conn.execute("SELECT count(*) FROM candidates").fetchone()[0] == 0


@pytest.mark.parametrize("text", ["done", "Done!", "all done", "it's done.", "finished"])
def test_genuine_standalone_done_still_closes(text):
    conn = db()
    cmid, mid, before = opened(conn)
    out = reply(conn, mid, text, now=T0 + timedelta(minutes=30))
    assert out is not None and out["state"] == "done"
    assert crow(conn, cmid)["state"] == "done"
    assert conn.execute("SELECT status FROM candidates WHERE id = ?", (before["candidate_id"],)).fetchone()[0] != "open"


def test_clear_new_time_reschedules_once_and_pass_phrase_falls_through():
    conn = db()
    cmid, mid, before = opened(conn)
    assert reply(conn, mid, "too much", now=T0 + timedelta(minutes=20)) is None
    assert tuple(crow(conn, cmid)) == tuple(before)
    reply(conn, mid, "9pm", now=T0 + timedelta(minutes=30))
    after = crow(conn, cmid)
    assert after["state"] == "open" and after["rescheduled"] == 1 and after["due_at"] != before["due_at"]


def test_commitment_reply_from_non_user_in_group_changes_nothing():
    conn = db()
    _, mid = committed(conn, chat=GROUP)
    before = snapshot(conn)
    assert reply(conn, mid, "done", home_chat_id=GROUP, chat_id=GROUP, chat_type="group", sender_id=MEMBER,
                 allowed_users={USER}) is None
    assert snapshot(conn) == before


# ---------- leaks ----------

def test_reply_path_logs_no_reply_or_question_text(caplog):
    caplog.set_level(logging.DEBUG)
    conn = db()
    _, _, m1 = ask(conn)
    _, _, m2 = ask(conn, text=PREF_Q, topic="errand-reminder-time", item_ref="todoist:2")
    cmid, m3 = committed(conn)
    reply(conn, m1, "Not yet")
    reply(conn, m2, "I prefer evening")
    reply(conn, m3, "done with part but not the rest")
    logged = caplog.text.casefold()
    for s in ("library card", "prefer evening", "errand reminders", "not the rest", "todoist:"):
        assert s not in logged


# ---------- real tick-built question row ----------

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}


def test_status_reply_to_tick_sent_question_stores_no_fact(data_dir):
    (data_dir / "collectors.json").write_text(json.dumps(CCFG))
    (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.set_mode(data_dir, "pilot", by="test", now=T0)
    write_env(data_dir.parent)
    d = decision("question", "todoist:1", "Want reminders for errands like this one?")
    d.update(question_category="preference", question_topic="errand-reminders")
    r, _, c = make_router(ready_script(d))
    rec = tick.run(now=T0, collectors=collectors({"todoist": [task(1, "2026-11-23", title="Renew library card")]}),
                   judge_router=r, clock=c.monotonic, transport=FakeTelegram())
    assert rec["reason"] == "sent"
    conn = store.open_store(data_dir)
    try:
        msg = conn.execute("SELECT chat_id, message_ref FROM deliveries").fetchone()
        assert reply(conn, msg["message_ref"], "Not yet", chat_id=msg["chat_id"]) is not None
        q = conn.execute("SELECT * FROM questions").fetchone()
        assert q["state"] != "asked" and q["answer_fact_id"] is None
        assert answer_facts(conn) == []
    finally:
        conn.close()
