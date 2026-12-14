"""R5 fix 3 -- an item leaving its source is never ``acted`` by itself. Todoist / Reminders tasks leave the collectors'
48 h window also when postponed, deleted or moved to an ignored project, and Ruby's store holds no completion
evidence, so such a nudge closes ``unknown`` (no signal); calendar, travel, weather, bills, mail and notes leaving their
source stay no evidence at all (``ignored`` after expiry). Explicit signals (labels, replies, handling markers, Ruby's
own proposals, a recurring task's advanced date) still decide. Invented refs and data; read-only derivation."""
from __future__ import annotations

from datetime import timedelta

import pytest

from ruby import handling, outcomes, store
from test_phase_a_outcomes import T0, _by_offer, _nudge, _rec

AFTER = T0 + timedelta(days=1)                     # every offer here expires 19:00 the same day
REFS = {"todoist": "todoist:5001", "reminders": "reminder:5002", "calendar": "cal:0123456789abcdef",
        "travel": "travel:cal:fedcba9876543210", "weather": "weather:home:2026-12-04", "bills": "bill:5003",
        "mail": "mail:5004", "notes": "note:apple:5005"}
NO_SIGNAL = {"todoist": "unknown", "reminders": "unknown", "calendar": "ignored", "travel": "ignored",
             "weather": "ignored", "bills": "ignored", "mail": "ignored", "notes": "ignored"}


def _gone(conn, ref, at):
    conn.execute("INSERT INTO thread_items(ref, last_seen, gone_at) VALUES (?, ?, ?)",
                 (ref, store.iso(T0), store.iso(at)))


@pytest.mark.parametrize("source", sorted(REFS))
def test_an_item_leaving_its_source_is_never_acted_by_itself(tmp_path, source):
    conn = store.open_store(tmp_path)
    ref = REFS[source]
    oid = _nudge(conn, ref, T0, tick="g1", records=[])
    _gone(conn, ref, T0 + timedelta(hours=2))
    row = _by_offer(outcomes.derive(conn, AFTER))[oid]
    assert row["outcome"] == NO_SIGNAL[source] and row["outcome"] != "acted"
    assert row["strength"] is None
    assert _by_offer(outcomes.derive(conn, T0 + timedelta(hours=3)))[oid]["outcome"] == "pending"   # before expiry


def test_a_task_gone_after_the_24h_window_is_plain_no_response(tmp_path):
    conn = store.open_store(tmp_path)
    oid = _nudge(conn, REFS["todoist"], T0, tick="g2", records=[])
    _gone(conn, REFS["todoist"], T0 + timedelta(hours=30))
    assert _by_offer(outcomes.derive(conn, T0 + timedelta(days=2)))[oid]["outcome"] == "ignored"


@pytest.mark.parametrize("signal,expect", [("handling_done", "acted"), ("handling_doing", "acted"),
                                           ("label_useful", "useful"), ("label_not_useful", "dismissed"),
                                           ("label_tune", "unsure"), ("proposal_executed", "acted")])
def test_explicit_signals_still_decide_for_a_task_that_left(tmp_path, signal, expect):
    conn = store.open_store(tmp_path)
    ref = REFS["todoist"]
    oid = _nudge(conn, ref, T0, tick="g3", records=[_rec(ref, "2026-12-04")])
    at = T0 + timedelta(hours=1)
    if signal.startswith("handling_"):
        handling.mark(conn, ref, now=at, state=signal.split("_")[1], source="chat", require_known=False)
    elif signal.startswith("label_"):
        store.set_feedback(conn, oid, signal[len("label_"):], at, reaction="x", source="reaction")
    else:
        conn.execute("INSERT INTO proposals(kind, action_type, level, local_date, status, origin_lane, plan, offer_id, "
                     "created_at, updated_at, executed_at) VALUES ('judge','todoist.reschedule','act','2026-12-04',"
                     "'executed','personal','[]',?,?,?,?)", (oid, store.iso(at), store.iso(at), store.iso(at)))
    _gone(conn, ref, T0 + timedelta(hours=2))
    row = _by_offer(outcomes.derive(conn, AFTER))[oid]
    assert row["outcome"] == expect and row["strength"] == "strong" and row["evidence"] != "thread_items:gone"


def test_a_calendar_event_with_a_reaction_keeps_the_reaction(tmp_path):
    conn = store.open_store(tmp_path)
    oid = _nudge(conn, REFS["calendar"], T0, tick="g4", records=[])
    store.set_feedback(conn, oid, "useful", T0 + timedelta(minutes=10), reaction="👍", source="reaction")
    _gone(conn, REFS["calendar"], T0 + timedelta(hours=1))
    assert _by_offer(outcomes.derive(conn, AFTER))[oid]["outcome"] == "useful"


def test_a_recurring_task_whose_date_advanced_stays_acted_even_if_it_later_left(tmp_path):
    conn = store.open_store(tmp_path)
    ref = REFS["todoist"]
    rec = dict(_rec(ref, "2026-12-04"), recurring=True)
    oid = _nudge(conn, ref, T0, tick="g5", records=[rec])
    store.save_snapshot(conn, "g6", T0 + timedelta(hours=2), "weekday", [dict(rec, due="2026-12-05")], [])
    _gone(conn, ref, T0 + timedelta(hours=3))
    row = _by_offer(outcomes.derive(conn, AFTER))[oid]
    assert (row["outcome"], row["evidence"]) == ("acted", "snapshot:g6")


def test_summary_counts_a_left_task_as_unknown_not_acted(tmp_path):
    conn = store.open_store(tmp_path)
    for i, src in enumerate(("todoist", "reminders", "calendar")):
        _nudge(conn, REFS[src], T0 + timedelta(minutes=i), tick=f"s{i}", records=[])
        _gone(conn, REFS[src], T0 + timedelta(hours=2))
    s = outcomes.summary(conn, AFTER)
    assert s["counts"]["acted"] == 0 and s["counts"]["unknown"] == 2 and s["counts"]["ignored"] == 1
    assert sum(s["counts"].values()) == s["nudges"] == 3 and "thread_items" not in str(s)
