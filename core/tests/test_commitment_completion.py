"""Commitment completion protection: a reply closes a commitment only when the WHOLE reply is a clear completion.

A qualified ("done with part but not the rest"), negated ("not done"), questioned ("done?"), quoted or conflicting
("done? not yet", "finished half, rest tomorrow") completion phrase neither closes the commitment and its check-in
candidate nor reschedules it. Genuine standalone completions and the independent commands (later / a time /
"too much" / "undo") keep working. Driven through the real tick, ``questions.record_reply`` and real store rows;
every record and reply is invented.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from conftest import et
from test_s14_4 import H1, SUN, offer, ptask, q, reply, run, setup  # noqa: F401  (setup is a fixture)
from send_helpers import FakeTelegram

from ruby import commitments, store

NOW = SUN

QUALIFIED = (
    "done with part but not the rest",
    "Done with part, but not the rest.",
    "done but not the rest",
    "done? not yet",
    "done?",
    "Done ?",
    "did it?",
    "not done",
    "not done yet",
    "I'm not done",
    "almost done",
    "nearly finished",
    "done by 7pm",
    "done tomorrow",
    "finished half, rest tomorrow",
    "finished part of it, the rest in 3 hours",
    "later, actually done",
    "not yet... wait, done",
    "\"done\"",
    "'done'",
    "handled? not really",
    "completed? no",
    "did it yesterday but it needs redoing tonight",
    "already did half, the rest tomorrow",
    "I did most of it, rest at 7pm",
)

GENUINE = ("done", "Done!", "Already done!", "did it", "Done, thanks!", "done thank you", "all done", "finished",
           "it's done", "completed", "took care of it", "I did it", "already did it", "yes done", "done already")


@pytest.mark.parametrize("text", QUALIFIED)
def test_qualified_or_conflicting_completion_is_neither_done_nor_a_time(text):
    kind, due = commitments.classify(text, NOW)
    assert (kind, due) == ("unparsed", None), text


@pytest.mark.parametrize("text", GENUINE)
def test_genuine_standalone_completion_is_done(text):
    assert commitments.classify(text, NOW) == ("done", None)


@pytest.mark.parametrize("text,kind", [("later", "later"), ("not yet", "later"), ("7pm", "time"),
                                       ("tomorrow morning", "time"), ("in 3 hours", "time"),
                                       ("not yet, tomorrow", "time"), ("didn't get to it, tomorrow", "time"),
                                       ("too much", "pass"), ("undo", "pass"),
                                       ("Undo that", "pass"), ("after dinner", "unparsed")])
def test_independent_commands_unchanged(text, kind):
    assert commitments.classify(text, NOW)[0] == kind


# ---------- real rows through the real reply path ----------

def _asked(setup):
    data = setup()
    t = FakeTelegram()
    rec = run(SUN, {"todoist": [ptask(1, "2026-11-29")]}, offer("todoist:1", ask_when=True), t)
    assert rec["reason"] == "sent"
    (c,) = q(data, "SELECT * FROM commitments")
    assert c["state"] == "asked"
    return data, t


def _open(setup, when="7pm"):
    data, t = _asked(setup)
    out = reply(data, t, when, SUN + timedelta(minutes=20))
    assert out["state"] == "open"
    (c,) = q(data, "SELECT * FROM commitments")
    (cand,) = q(data, "SELECT id, status, not_before FROM candidates WHERE source = 'commitment'")
    assert cand["status"] == "open" and c["candidate_id"] == cand["id"]
    return data, t, c, cand


def _snapshot(data):
    return (q(data, "SELECT id, state, due_at, rescheduled, candidate_id, closed_at, checkin_offer_id "
                    "FROM commitments ORDER BY id"),
            q(data, "SELECT id, status, not_before, expires_at FROM candidates WHERE source = 'commitment' "
                    "ORDER BY id"))


@pytest.mark.parametrize("text", ("done with part but not the rest", "done? not yet", "not done, tomorrow",
                                  "finished half, rest in 3 hours", "done by 9pm"))
def test_qualified_reply_to_open_commitment_neither_closes_nor_reschedules(setup, text):
    data, t, c, cand = _open(setup)
    before = _snapshot(data)
    out = reply(data, t, text, SUN + timedelta(minutes=30))
    assert out is not None and out["state"] == "open"
    assert _snapshot(data) == before                      # same row, same due, same open candidate, no new one
    out = reply(data, t, "Done, thanks!", SUN + timedelta(minutes=40))   # a later clear completion still closes
    assert out["state"] == "done"
    (row,) = q(data, "SELECT state, closed_at FROM commitments")
    assert row["state"] == "done" and row["closed_at"]
    assert q(data, "SELECT status FROM candidates WHERE id = ?", cand["id"])[0]["status"] == "closed"


@pytest.mark.parametrize("text", ("done with part but not the rest", "done?", "almost done, tonight"))
def test_qualified_reply_to_ask_is_kept_unparsed_not_done_or_scheduled(setup, text):
    data, t = _asked(setup)
    out = reply(data, t, text, SUN + timedelta(minutes=20))
    assert out["state"] == "unparsed"
    (c,) = q(data, "SELECT state, due_at, candidate_id, closed_at FROM commitments")
    assert (c["state"], c["due_at"], c["candidate_id"], c["closed_at"]) == ("unparsed", None, None, None)
    assert q(data, "SELECT * FROM candidates WHERE source = 'commitment'") == []
    assert reply(data, t, "did it", SUN + timedelta(minutes=25))["state"] == "done"


def test_qualified_reply_to_checkin_does_not_use_the_single_reschedule(setup):
    data, t, c, _ = _open(setup)
    late = et(2026, 11, 29, 19, 5)
    recs = {"todoist": [ptask(1, "2026-11-29")]}
    rec = run(late, recs, offer(f"commitment:{c['id']}", "You'd planned the beds by 7. Still on?"), t)
    assert rec["reason"] == "sent"
    assert q(data, "SELECT state FROM commitments")[0]["state"] == "missed"
    before = _snapshot(data)
    out = reply(data, t, "finished part of it, the rest in 2 hours", late + timedelta(minutes=3))
    assert out["state"] == "missed" and _snapshot(data) == before
    out = reply(data, t, "in 2 hours", late + timedelta(minutes=4))     # the one genuine reschedule is still there
    assert out["state"] == "open"
    (row,) = q(data, "SELECT rescheduled, due_at FROM commitments")
    assert row["rescheduled"] == 1 and row["due_at"] == store.iso(late + timedelta(minutes=4) + 2 * H1)


def test_genuine_done_and_independent_commands_on_real_rows(setup):
    data, t, c, cand = _open(setup)
    assert reply(data, t, "too much", SUN + timedelta(minutes=25)) is None      # still reaches feedback
    assert _snapshot(data)[0][0]["state"] == "open"
    out = reply(data, t, "later", SUN + timedelta(minutes=26))                  # the one reschedule
    assert out["state"] == "open"
    out = reply(data, t, "Already done!", SUN + timedelta(minutes=27))
    assert out["state"] == "done"
    assert q(data, "SELECT count(*) AS n FROM candidates WHERE source = 'commitment' AND status = 'open'")[0]["n"] == 0
