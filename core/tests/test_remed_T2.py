"""T2 (#1.2): a reply to an earlier local day's Day Driver message changes nothing, on every reply path.

Paths driven: legacy words and natural aliases on an end check (skip / move to tomorrow / later / +30 / finished /
done / I'm done), "still working" acknowledgment then done (``_done_after_ack``), the start-nudge branch, and the
direct ``record_reply`` seam. Each stale reply is compared before/after over every place it could write: Ruby's
plans / blocks / events / proposals / grants, the calendar and hands queues, and the outbox (the tick transport and
the single confirmation the reply returns). Same-day replies still act, the boundary is local midnight, and the day
is the local calendar day across both DST changes (23- and 25-hour days).
Invented world and data only; fakes for Telegram and both queues; no network, model, cron or real profile.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from dayplan_helpers import ET, World, Routed, item, q, run, t
from judge_helpers import task
from send_helpers import FakeTelegram
from test_dayplan_live import (accept, check_msg, live, plan_doc, plan_msg, planned, reply,  # noqa: F401
                               sent)
from test_dayplan_live import queues  # noqa: F401  (fixture)

ONE = plan_doc(item("todoist:1", 30))           # one 30-minute block, 09:10-09:40 after the invented meeting
ALREADY = "That check-in is already closed. Nothing changed."
END_WORDS = ("skip", "skip it", "tomorrow", "move it to tomorrow", "later", "do it later", "+30",
             "another half hour", "done", "Done!", "finished", "I'm done")


def _snap(data_dir, calq, handq, tg):
    """Every place a reply could write (plans, blocks, events, proposals, grants, both queues, the outbox)."""
    files = lambda root: sorted((str(p.relative_to(root)), p.read_bytes()) for p in root.rglob("*") if p.is_file())
    return {
        "plans": q(data_dir, "SELECT * FROM day_plans ORDER BY id"),
        "blocks": q(data_dir, "SELECT * FROM day_blocks ORDER BY id"),
        "events": q(data_dir, "SELECT * FROM day_events ORDER BY id"),
        "proposals": q(data_dir, "SELECT * FROM proposals ORDER BY id"),
        "grants": q(data_dir, "SELECT * FROM grants_issued ORDER BY id"),
        "cal": files(calq),
        "hands": files(handq),
        "outbox": list(tg.calls),
    }


def _end_check(data_dir, accepted=True):
    w, r, tg = planned(data_dir, doc=ONE)
    if accepted:
        accept(data_dir)
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    return w, r, tg, check_msg(data_dir)


def _stale(out):
    assert out is not None and out["target"] == "dayplan" and out["kind"] == "stale", out
    assert out["confirm"] == ALREADY, out


# ---------- yesterday's end check: every word and alias ----------

@pytest.mark.parametrize("accepted", [True, False], ids=["accepted", "soft"])
@pytest.mark.parametrize("text", END_WORDS)
def test_reply_to_yesterdays_end_check_changes_nothing(data_dir, queues, text, accepted):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir, accepted)
    before = _snap(data_dir, calq, handq, tg)
    out = reply(data_dir, mid, text, t(9, 45, day=24))                      # Tuesday morning
    _stale(out)
    assert _snap(data_dir, calq, handq, tg) == before


def test_yesterdays_tomorrow_never_reschedules_to_the_reply_day(data_dir, queues):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    reply(data_dir, mid, "move it to tomorrow", t(9, 45, day=24))
    assert q(data_dir, "SELECT * FROM day_events WHERE kind = 'request' AND action != 'calendar.block.create'") == []
    assert list((handq / "incoming").glob("*.json")) == []


# ---------- yesterday's start nudge ----------

@pytest.mark.parametrize("text", ["skip", "skip it", "later", "tomorrow", "+30", "done", "finished"])
def test_reply_to_yesterdays_start_nudge_changes_nothing(data_dir, queues, text):
    calq, handq = queues
    w, r, tg = planned(data_dir, doc=ONE)
    accept(data_dir)
    run(t(9, 10), w, r, tg)
    nudge = sent(data_dir, "start_nudge")[0]["message_id"]
    before = _snap(data_dir, calq, handq, tg)
    _stale(reply(data_dir, nudge, text, t(9, 15, day=24)))
    assert _snap(data_dir, calq, handq, tg) == before


def test_start_nudge_same_day_still_acts(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir, doc=ONE)
    accept(data_dir)
    run(t(9, 10), w, r, tg)
    nudge = sent(data_dir, "start_nudge")[0]["message_id"]
    out = reply(data_dir, nudge, "skip", t(9, 15))
    assert out["kind"] == "drop"
    assert len(q(data_dir, "SELECT * FROM day_events WHERE kind = 'request' AND action = 'calendar.block.remove'")) == 1


# ---------- acknowledgment ("still working on it") then done the next day ----------

@pytest.mark.parametrize("text", ["done", "finished", "I'm done"])
def test_done_after_yesterdays_ack_changes_nothing(data_dir, queues, text):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    assert reply(data_dir, mid, "still working on it", t(9, 45))["kind"] == "ack"
    before = _snap(data_dir, calq, handq, tg)
    _stale(reply(data_dir, mid, text, t(9, 0, day=24), msg="953"))
    assert _snap(data_dir, calq, handq, tg) == before


def test_yesterdays_ack_repeated_changes_nothing(data_dir, queues):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    before = _snap(data_dir, calq, handq, tg)
    _stale(reply(data_dir, mid, "still working on it", t(9, 0, day=24)))
    assert _snap(data_dir, calq, handq, tg) == before


def test_done_after_ack_same_day_still_closes(data_dir, queues):
    w, r, tg, mid = _end_check(data_dir)
    reply(data_dir, mid, "still working on it", t(9, 45))
    out = reply(data_dir, mid, "finished", t(23, 59), msg="953")
    assert out["kind"] == "close"
    assert q(data_dir, "SELECT state FROM day_blocks WHERE ref = 'todoist:1'") == [{"state": "done"}]


# ---------- the direct record_reply seam ----------

def _ev(data_dir, mid):
    return [e for e in q(data_dir, "SELECT * FROM day_events WHERE kind = 'ping' ORDER BY id")
            if e["message_id"] == mid][-1]["id"]


@pytest.mark.parametrize("word", ["skip", "tomorrow", "later", "+30", "done"])
def test_record_reply_on_a_later_day_changes_nothing(data_dir, queues, word):
    from ruby import store
    from ruby.dayplan import record_reply
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    eid = _ev(data_dir, mid)
    before = _snap(data_dir, calq, handq, tg)
    conn = store.open_store(data_dir)
    try:
        assert record_reply(conn, action_id=f"ruby-day-{eid}", reply=word, now=t(0, 0, day=24)) is None
        conn.commit()
    finally:
        conn.close()
    assert _snap(data_dir, calq, handq, tg) == before


# ---------- local midnight ----------

def test_local_midnight_is_the_boundary(data_dir, queues):
    calq, handq = queues
    w, r, tg, mid = _end_check(data_dir)
    before = _snap(data_dir, calq, handq, tg)
    _stale(reply(data_dir, mid, "skip it", t(0, 0, day=24)))              # exactly local midnight
    assert _snap(data_dir, calq, handq, tg) == before
    late = datetime(2026, 11, 23, 23, 59, 59, tzinfo=ET).astimezone(timezone.utc)   # UTC clock, still Monday local
    out = reply(data_dir, mid, "skip it", late, msg="954")
    assert out["kind"] == "drop" and out["confirm"] == "Okay, skipped for today."
    assert len(q(data_dir, "SELECT * FROM day_events WHERE kind = 'request' AND action = 'calendar.block.remove'")) == 1


@pytest.mark.parametrize("text,kind", [("skip it", "drop"), ("done", "close"), ("finished", "close")])
def test_same_day_reply_still_acts(data_dir, queues, text, kind):
    w, r, tg, mid = _end_check(data_dir)
    out = reply(data_dir, mid, text, t(9, 45))
    assert out["kind"] == kind


# ---------- DST: the local calendar day, not a fixed offset or 24 hours ----------

def _live_since(data_dir, when: datetime):
    """``test_dayplan_live.live`` with every mode / calendar stamp at ``when`` (before the DST plan day)."""
    import json
    from dayplan_helpers import CCFG
    from judge_helpers import MODEL
    from send_helpers import write_env
    from test_dayplan_live import CAL
    from ruby import dayplan, paths
    (data_dir / "collectors.json").write_text(json.dumps(CCFG))
    (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    (data_dir / "judge.json").write_text(json.dumps({"max_silence_h": 12}))
    paths.set_mode(data_dir, "pilot", by="test", now=when)
    write_env(data_dir.parent)
    dayplan.set_calendar(data_dir, CAL, by="test", now=when)
    dayplan.set_mode(data_dir, "live", by="test", now=when)


def _dst_day(data_dir, day: datetime):
    """A live, accepted one-block plan on local date ``day`` (weekend: brief at 09:00, no meeting); ticks until the
    end check leaves."""
    _live_since(data_dir, day - timedelta(days=3))
    w = World()
    rec = dict(task(1, day.date().isoformat()), fetched_at=day.replace(hour=7).astimezone(timezone.utc).isoformat())
    w.add(rec, appears=day - timedelta(days=30))
    r, tg = Routed(plans=[ONE]), FakeTelegram()
    run(day.replace(hour=9), w, r, tg)
    accept(data_dir, now=day.replace(hour=9, minute=5))
    now = day.replace(hour=9, minute=5)
    for _ in range(40):
        now = (now + timedelta(minutes=10)).astimezone(ET)
        run(now, w, r, tg)
        if sent(data_dir, "end_check"):
            return tg, check_msg(data_dir), now
    raise AssertionError("end check was not sent")


@pytest.mark.parametrize("plan_day,same,stale", [
    # Saturday before fall-back (EDT): 00:30 EDT Sunday is Saturday 23:30 at a fixed -05:00 -> still stale
    (datetime(2026, 10, 31, tzinfo=ET), datetime(2026, 10, 31, 23, 59, tzinfo=ET), datetime(2026, 11, 1, 0, 30,
                                                                                             tzinfo=ET)),
    # fall-back Sunday (25 h): 23:30 EST is more than 24 h after local midnight -> still the same day
    (datetime(2026, 11, 1, tzinfo=ET), datetime(2026, 11, 1, 23, 30, tzinfo=ET), datetime(2026, 11, 2, 0, 0,
                                                                                          tzinfo=ET)),
    # spring-forward Sunday (23 h): 00:30 EDT Monday is Sunday 23:30 at a fixed -05:00 -> still stale
    (datetime(2026, 3, 8, tzinfo=ET), datetime(2026, 3, 8, 23, 59, tzinfo=ET), datetime(2026, 3, 9, 0, 30, tzinfo=ET)),
], ids=["before-fall-back", "fall-back-day", "spring-forward-day"])
def test_dst_local_day_boundary(data_dir, queues, plan_day, same, stale):
    calq, handq = queues
    tg, mid, _ = _dst_day(data_dir, plan_day)
    before = _snap(data_dir, calq, handq, tg)
    _stale(reply(data_dir, mid, "skip it", stale.astimezone(timezone.utc)))
    assert _snap(data_dir, calq, handq, tg) == before
    out = reply(data_dir, mid, "skip it", same.astimezone(timezone.utc), msg="955")
    assert out["kind"] == "drop"
    assert len(q(data_dir, "SELECT * FROM day_events WHERE kind = 'request' AND action = 'calendar.block.remove'")) == 1
