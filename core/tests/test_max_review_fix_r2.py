"""S18 repair r2: progress is NOT completion (re-review finding N2, FR05/FR07).

Only an explicit completed reply records ``done``. A progress reply ("on track", "all good", "working on it") is
answered without marking anything done: the follow-up, its commitment and today's local Day Driver block are left
exactly as they were. The reset check-back prompt asks for ``done`` only once the task is finished.

End to end through the REAL inbound hook (``plugins/ruby_feedback`` ``pre_gateway_dispatch`` over the accepted imsg
channel: exact registered GUID owner, fake ``imsg rpc`` at the subprocess boundary). Synthetic data only.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

import max_world as mw
from imsg_helpers import FakeImsg, write_binding
from max_world import t
from ruby import followups, paths, store
from send_helpers import Boom
from test_imsg_channel import _ev, _hook
from test_max_followups import REF, TITLE, agree, data, row, snap  # noqa: F401 — ``data`` is the shared Max fixture
from types import SimpleNamespace

# Every phrase that may record completion, each a statement that the task IS finished (past/perfect, no hedge).
# Changing DONE_WORDS must change this table on purpose: a phrase that only reports progress never belongs here.
COMPLETED_ONLY = {
    "done": "bare completed answer to 'reply done'",
    "did it": "past tense: the task was done",
    "already done": "completed, earlier",
    "all done": "completed in full",
    "finished": "completed",
    "completed": "completed",
    "done already": "completed, earlier",
    "its done": "the task is done (missing apostrophe)",
    "it's done": "the task is done",
    "yes done": "affirmed completion",
    "took care of it": "past tense: the task was handled",
    "already did it": "completed, earlier",
    "already did": "completed, earlier",
    "handled": "past participle: the task was dealt with",
    "sorted": "past participle (en-GB): the task was dealt with",
}
PROGRESS = ("on track", "all good", "On track!", "all good thanks", "working on it", "in progress", "getting there",
            "almost there", "going well", "making progress", "good so far", "still working on it")
NEGATION = ("not done", "I'm not done", "didn't finish", "not finished yet", "haven't done it")
FUTURE = ("will have it done tomorrow", "done by 7pm", "I'll finish it tonight", "gonna be done soon")
QUOTED = ('"done"', "he said 'done'", "\u201cdone\u201d", "`finished`")
NOT_COMPLETION = PROGRESS + NEGATION + FUTURE + QUOTED


@pytest.fixture
def fake(tmp_path, monkeypatch):
    return FakeImsg(tmp_path / "imsgfake", monkeypatch)


def _step(data, now):
    conn = store.open_store(data)
    try:
        return followups.step(conn, data=data, cfg=paths.load_config(data), snap=snap(), now=now, transport=Boom(),
                              label="WORK")
    finally:
        conn.close()


def _sent_commitment_checkin(data, fake):
    """A promise check-in tied to a commitment and today's local block, sent over iMessage at 11:00."""
    conn = store.open_store(data)
    try:
        mw._seed_commitment(conn, REF, "by 11am", msg_id="7001")
        at = store.iso(t(8, 0))
        conn.execute("INSERT INTO day_plans(plan_id, local_date, day_type, mode, outcome, created_at) "
                     "VALUES ('p1','2026-11-23','weekday','live','planned',?)", (at,))
        conn.execute("INSERT INTO day_blocks(block_id, plan_id, local_date, ref, lane, planned_start, planned_end, "
                     "start, end, state, created_at, updated_at) VALUES ('blk1','p1','2026-11-23',?,'personal',?,?,?,"
                     "?, 'planned', ?, ?)", (REF, store.iso(t(10)), store.iso(t(11)), store.iso(t(10)),
                                              store.iso(t(11)), at, at))
    finally:
        conn.close()
    write_binding(data.parent, fake)
    fake.set({"send": {"ok": "G-CHK1"}})
    assert _step(data, t(11, 0))["sent"] == 1
    f = mw._q(data, "SELECT * FROM followups WHERE commitment_id IS NOT NULL")
    assert len(f) == 1 and f[0]["state"] == "sent" and f[0]["message_id"] == "G-CHK1", f
    return f[0]


def _states(data, f) -> tuple:
    return (row(data, f["id"])["state"],
            mw._q(data, "SELECT state FROM commitments WHERE id = ?", f["commitment_id"])[0]["state"],
            mw._q(data, "SELECT state FROM day_blocks WHERE block_id = 'blk1'")[0]["state"])


def _say(data, monkeypatch, fake, text, n=1):
    hook = _hook(SimpleNamespace(home=data.parent), monkeypatch)
    fake.set({"send": {"ok": f"G-CONF{n}"}})
    return hook.call(_ev(text, reply_to="G-CHK1", mid=f"A1B2C3D4-0R{n:02d}"), t(11, 10))


# ---------- vocabulary ----------

def test_done_words_are_exactly_the_reviewed_completed_only_phrases():
    assert set(followups.DONE_WORDS) == set(COMPLETED_ONLY)
    assert not {followups._norm(p) for p in PROGRESS} & set(followups.DONE_WORDS)


@pytest.mark.parametrize("phrase", sorted(COMPLETED_ONLY))
def test_every_done_word_is_done_alone_and_with_a_courtesy_tail(phrase):
    assert followups.classify(phrase, t(11, 10))[0] == "done", phrase
    assert followups.classify(f"{phrase}, thanks", t(11, 10))[0] == "done", phrase


@pytest.mark.parametrize("text", PROGRESS)
def test_progress_is_its_own_kind_never_done(text):
    assert followups.classify(text, t(11, 10))[0] == "progress", text


@pytest.mark.parametrize("text", NEGATION + FUTURE + QUOTED)
def test_negation_future_and_quotation_stay_unclear(text):
    assert followups.classify(text, t(11, 10))[0] == "unclear", text


# ---------- end to end through the real inbound hook ----------

@pytest.mark.parametrize("phrase", sorted(COMPLETED_ONLY))
def test_every_done_word_completes_through_the_real_hook(data, fake, monkeypatch, phrase):
    f = _sent_commitment_checkin(data, fake)
    assert _say(data, monkeypatch, fake, phrase) == {"action": "skip", "reason": "ruby_consent"}
    assert _states(data, f) == ("done", "done", "done"), phrase
    assert fake.texts()[-1].startswith("RUBY ") and "No more follow-ups" in fake.texts()[-1]


@pytest.mark.parametrize("text", NOT_COMPLETION)
def test_progress_negation_future_quoted_change_nothing_through_the_real_hook(data, fake, monkeypatch, text):
    f = _sent_commitment_checkin(data, fake)
    before = _states(data, f)
    assert before == ("sent", "missed", "planned")      # the owed check-in happened; nothing is done yet
    assert _say(data, monkeypatch, fake, text) == {"action": "skip", "reason": "ruby_consent"}
    assert _states(data, f) == before, text
    r = row(data, f["id"])
    assert r["closed_at"] is None and r["replied_at"] is None and r["reply"] is None
    reply = fake.texts()[-1]
    assert reply.startswith("RUBY ") and "haven't marked it done" in reply, reply
    assert "No more follow-ups" not in reply and "noted" not in reply.lower()


def test_progress_reply_wording_acknowledges_progress_and_asks_for_done_only_when_finished(data, fake, monkeypatch):
    f = _sent_commitment_checkin(data, fake)
    _say(data, monkeypatch, fake, "on track")
    assert fake.texts()[-1] == "RUBY " + followups.CONFIRM["progress"]
    assert followups.CONFIRM["progress"] == ("Good to hear. I haven't marked it done: reply done once it is "
                                             "finished, or a new time (like 7pm).")
    assert _states(data, f) == ("sent", "missed", "planned")


def test_progress_then_explicit_done_then_replay(data, fake, monkeypatch):
    f = _sent_commitment_checkin(data, fake)
    _say(data, monkeypatch, fake, "all good", n=1)
    assert _states(data, f) == ("sent", "missed", "planned")
    _say(data, monkeypatch, fake, "done", n=2)
    assert _states(data, f) == ("done", "done", "done")
    _say(data, monkeypatch, fake, "done", n=3)
    assert fake.texts()[-1] == "RUBY " + followups.CONFIRM["already"]


def test_progress_reply_keeps_the_bounded_reminder_cycle(data, fake, monkeypatch):
    f = _sent_commitment_checkin(data, fake)
    _say(data, monkeypatch, fake, "on track")
    fake.set({"send": {"ok": "G-REM1"}})
    _step(data, t(12, 0))
    r = row(data, f["id"])
    assert r["state"] == "reminded" and r["reminder_message_id"] == "G-REM1"
    assert _states(data, f)[1:] == ("missed", "planned")


# ---------- the reset check-back prompt asks for done only when finished ----------

def test_reset_checkback_prompt_is_task_specific_and_completed_only(data, fake, monkeypatch):
    write_binding(data.parent, fake)
    fid = agree(data, t(17, 0))
    fake.set({"send": {"ok": "G-RST1"}})
    assert _step(data, t(17, 0))["sent"] == 1
    text = fake.texts()[-1]
    assert "on track" not in text and "all good" not in text
    assert f"How is {TITLE} going? Reply done once it is finished, a new time (like 7pm), blocked, or dismiss." \
        in text, text
    assert row(data, fid)["state"] == "sent"


def test_reset_checkback_candidates_never_offer_done_for_progress():
    f = {"lane": "personal", "title": TITLE, "kind": "reset", "due_at": store.iso(t(17, 0))}
    for text in followups.checkin_texts(f, None, reminder=False, label="WORK"):
        assert "on track" not in text and "Reply done once it is finished" in text, text
