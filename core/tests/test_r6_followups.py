"""R6 B + D -- the review R5 follow-ups (findings 1, 2, 3, 6) and the missing tests of finding 7.

B / finding 1: a late ``go`` refused because every shown block moved or ended says so plainly (no "wait for the next
plan message": there is none that day); the acceptance rule itself is unchanged.
Finding 2: an automatic safety stop that fires while a Controls pause is on holds the dream's core stages.
Finding 3: a Controls pause pressed over a stronger user HOLD (phone stop / pause, "Stop for today") keeps holding
the dream until that HOLD's own end (``keeps``, recorded by ``controls.write_ui_hold``).
Finding 6: soft-plan wording -- the pointer-only block reads "<LANE> — focus time" (never "focus block"), a typed
``tomorrow`` on a soft plan gets a short confirmation, a block a partial ``go`` left off the calendar is not called a
block. Finding 7: soft-plan quiet hours, a late ``go`` after tick-driven moves. Invented data; fakes only."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from dayplan_helpers import blocks, events, item, pin_check_in_style, q, run as dp_run, t
from send_helpers import CHAT
from ruby import controls, dream, phone, safety, store
from ruby.dayplan import driver
from test_dayplan_live import (TICKS, check_msg, hands_incoming, incoming, plan_doc, plan_msg, planned, reply,  # noqa: F401
                               _conn)
from test_dayplan_live import queues  # noqa: F401  (fixture)
from test_dream import FIRE, conn_, run as dream_run

PAUSED_AT = FIRE - timedelta(hours=2, minutes=16)
SRC = {"chat_id": "1", "message_id": "2", "user_id": "1"}


def _block_pings(data_dir, outcome="sent"):
    return [e for e in events(data_dir, "ping") if e["ping_kind"] != "plan_offer" and e["outcome"] == outcome]


# ---------------------------------------------------------------- B (finding 1): late go wording

def test_late_go_after_tick_moves_of_every_block_says_the_times_changed(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir)
    for hh, mm in TICKS[:6]:                               # no replies: the tick moves every shown block (to 11:20)
        dp_run(t(hh, mm), w, r, tg)
    out = reply(data_dir, plan_msg(data_dir), "go", t(11, 22), msg="960")
    assert out["accepted"] is False and out["reason"] == "plan_changed"       # same refusal as R5
    assert out["confirm"] == driver.GO_CONFIRM["plan_passed"]
    assert "wait for the next plan message" not in out["confirm"]
    # R6 r2 (review R6 finding 7): neutral -- the blocks may have moved through his own "later" replies
    assert out["confirm"].startswith("The plan's times have changed since that message, so nothing was added")
    assert "passed" not in out["confirm"] and "keep nudging" in out["confirm"]
    assert incoming(calq) == [] and q(data_dir, "SELECT accepted_at FROM day_plans")[0]["accepted_at"] is None
    conn = _conn(data_dir)
    try:
        plan = conn.execute("SELECT * FROM day_plans").fetchone()
        assert driver._soft(conn, plan)                    # the plan stays soft: nudges go on
    finally:
        conn.close()


def test_late_go_with_every_shown_block_closed_says_nothing_is_left(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir)
    conn = _conn(data_dir)
    try:
        conn.execute("UPDATE day_blocks SET state = 'done'")
        conn.commit()
    finally:
        conn.close()
    out = reply(data_dir, plan_msg(data_dir), "go", t(9, 0), msg="961")
    assert (out["accepted"], out["reason"]) == (False, "plan_changed")
    assert out["confirm"] == driver.GO_CONFIRM["plan_passed_none_left"] and "nudging" not in out["confirm"]
    assert incoming(calq) == []


def test_go_after_an_unrecorded_change_keeps_the_old_refusal_text(data_dir, queues):
    w, r, tg = planned(data_dir)
    conn = _conn(data_dir)
    try:
        conn.execute("UPDATE day_blocks SET start = ?, end = ? WHERE ref = 'todoist:3'",
                     ("2026-11-23T20:00:00+00:00", "2026-11-23T20:45:00+00:00"))
        conn.commit()
    finally:
        conn.close()
    out = reply(data_dir, plan_msg(data_dir), "go", t(8, 10), msg="962")
    assert out["reason"] == "plan_changed" and out["confirm"] == driver.GO_CONFIRM["plan_changed"]


def test_partial_go_rule_unchanged(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir)
    dp_run(t(9, 10), w, r, tg)
    dp_run(t(9, 40), w, r, tg)
    reply(data_dir, check_msg(data_dir), "later", t(9, 45))
    out = reply(data_dir, plan_msg(data_dir), "go", t(9, 49), msg="963")
    assert out["accepted"] is True and out["partial"] is True and out["blocks"] == 2


# ---------------------------------------------------------------- finding 6: soft-plan wording

def test_soft_texts_never_call_the_pointer_block_a_focus_block(data_dir, queues):
    w, r, tg = planned(data_dir)
    for hh, mm in TICKS:
        dp_run(t(hh, mm), w, r, tg)
    work = [e["text"] for e in _block_pings(data_dir) if e["ref"] == "todoist:9"]
    assert work, "the WORK block got no soft ping"
    assert all("focus block" not in x and "block now" not in x for x in work)
    assert any("WORK — focus time" in x for x in work)
    assert all("focus block" not in x for x in tg.texts()[1:])            # the plan message itself is unchanged


def test_accepted_plan_keeps_the_focus_block_title(data_dir, queues):
    from test_dayplan_live import accept
    w, r, tg = planned(data_dir)
    accept(data_dir, t(8, 5))
    for hh, mm in TICKS:
        dp_run(t(hh, mm), w, r, tg)
    work = [e["text"] for e in _block_pings(data_dir) if e["ref"] == "todoist:9"]
    assert work and any("WORK — focus block" in x for x in work)


def test_tomorrow_on_a_soft_plan_gets_a_short_confirmation(data_dir, queues):
    calq, handq = queues
    w, r, tg = planned(data_dir)
    dp_run(t(9, 10), w, r, tg)
    dp_run(t(9, 40), w, r, tg)
    out = reply(data_dir, check_msg(data_dir), "tomorrow", t(9, 45))
    assert out["kind"] == "push_tomorrow" and out["confirm"] == driver.SOFT_TOMORROW_CONFIRM
    assert "not changed" in out["confirm"] and len(out["confirm"]) < 140
    assert incoming(calq) == [] and hands_incoming(handq) == []
    assert [b["state"] for b in blocks(data_dir) if b["ref"] == "todoist:1"] == ["pushed"]


def test_tomorrow_on_an_accepted_plan_has_no_extra_confirmation(data_dir, queues):
    from test_dayplan_live import accept
    w, r, tg = planned(data_dir)
    accept(data_dir, t(8, 5))
    dp_run(t(9, 10), w, r, tg)
    dp_run(t(9, 40), w, r, tg)
    out = reply(data_dir, check_msg(data_dir), "tomorrow", t(9, 45))
    assert out["kind"] == "push_tomorrow" and "confirm" not in out


def test_block_left_off_by_a_partial_go_is_not_called_a_block(data_dir, queues):
    pin_check_in_style(data_dir)                          # legacy wording pinned (quick_replies)
    w, r, tg = planned(data_dir)
    dp_run(t(9, 10), w, r, tg)
    dp_run(t(9, 40), w, r, tg)
    reply(data_dir, check_msg(data_dir), "later", t(9, 45))        # todoist:1 moved locally
    out = reply(data_dir, plan_msg(data_dir), "go", t(9, 49), msg="964")
    assert out["partial"] is True
    before = len(_block_pings(data_dir))
    for hh, mm in TICKS[3:]:
        dp_run(t(hh, mm), w, r, tg)
    late = _block_pings(data_dir)[before:]
    off = [e["text"] for e in late if e["ref"] == "todoist:1"]
    on = [e["text"] for e in late if e["ref"] in ("todoist:3", "todoist:9")]
    # the moved block's start nudge loses its cadence slot (suppressed, retried, the block ends before the slot
    # frees — journal shows it); the end check still goes out and still never claims a "block". Nudge wording for
    # off-calendar blocks is pinned in test_r5_soft_plan / test_private_imsg_titles.
    assert off == ["Renew library card: done? Reply done · +30 · later · tomorrow · skip"]   # tomorrow still works
    assert "Quote follow-up for the office job block now, 45 min" in on        # on-calendar blocks keep their wording


# ---------------------------------------------------------------- finding 7: soft-plan quiet hours (direct)

def test_soft_plan_pings_obey_quiet_hours(data_dir, queues):
    w, r, tg = planned(data_dir, caps={"quiet_end": "12:00"})
    for hh, mm in ((9, 10), (9, 40)):
        dp_run(t(hh, mm), w, r, tg)
    rows = events(data_dir, "ping")
    assert rows and {e["reason"] for e in rows} == {"quiet"}           # not 'not_accepted': the soft plan pings
    assert tg.calls == []


# ---------------------------------------------------------------- finding 2: auto-stop under a Controls pause

def _ui(data_dir, action, at=PAUSED_AT, hours=None):
    return controls.control(data_dir, action, now=at, hours=hours)


def test_auto_stop_during_a_ui_pause_holds_the_dream(data_dir):
    _ui(data_dir, "pause", hours=6)
    c = store.open_store(data_dir)
    try:
        safety.stop(c, data_dir, "hold_violation", PAUSED_AT + timedelta(minutes=30))
        c.commit()
    finally:
        c.close()
    # R6 r3 recorded pin edit (review R2 finding 4): the safety stop now takes the pause's place (was: the pause file
    # was kept), so it outlives the pause; the dream is held as before
    assert phone.read_hold(data_dir) == "other"
    assert (data_dir / "HOLD").read_text().startswith("auto-stop:hold_violation ")
    assert not dream.ui_pause(data_dir, FIRE) and dream.hold_blocks_core(data_dir, FIRE)
    assert dream_run(data_dir)["outcome"] == "held"
    assert "done" not in {r["status"] for r in conn_(data_dir).execute("SELECT status FROM dream_stages")}


def test_an_auto_stop_before_the_pause_does_not_hold_it(data_dir):
    c = store.open_store(data_dir)
    try:
        safety.stop(c, data_dir, "hold_violation", PAUSED_AT - timedelta(days=1))
        c.commit()
    finally:
        c.close()
    (data_dir / "HOLD").unlink()                          # the operator cleared that stop the next day
    _ui(data_dir, "pause", hours=6)
    assert not dream.hold_blocks_core(data_dir, FIRE)
    assert dream_run(data_dir)["outcome"] == "done"


def test_unreadable_store_with_a_ui_pause_holds(data_dir):
    _ui(data_dir, "pause", hours=6)
    (data_dir / "ruby.db").write_bytes(b"not a database")
    assert dream.hold_blocks_core(data_dir, FIRE)


# ---------------------------------------------------------------- finding 3: a pause over a stronger stop

def _phone(data_dir, command, at, hours=None):
    exp = None if command == "stop" else at + timedelta(hours=hours or 12)
    assert phone.write_phone_hold(data_dir, command=command, now=at, expires_at=exp, source=SRC)
    if command in ("stop", "stop_today"):
        phone.write_stop(data_dir, command=command, now=at, source=SRC)


@pytest.mark.parametrize("first", ["phone_stop", "phone_stop_today", "ui_stop_today", "phone_pause"])
def test_pause_over_a_stronger_hold_keeps_holding_the_dream(data_dir, first):
    before = PAUSED_AT - timedelta(hours=1)
    if first == "ui_stop_today":
        _ui(data_dir, "stop_today", at=before)
    else:
        _phone(data_dir, first.removeprefix("phone_"), before)
    assert _ui(data_dir, "pause", hours=1)["outcome"] == "hold_set"
    h = phone.read_hold(data_dir)
    assert h["by"] == "ui" and h["command"] == "pause" and h["keeps"]["command"] in ("stop", "stop_today", "pause")
    assert not dream.ui_pause(data_dir, FIRE) and dream.hold_blocks_core(data_dir, FIRE)
    assert dream_run(data_dir)["outcome"] == "held"


def test_kept_stop_ends_with_its_own_expiry(data_dir):
    _phone(data_dir, "pause", PAUSED_AT - timedelta(hours=1), hours=2)   # ends PAUSED_AT + 1 h
    _ui(data_dir, "pause", hours=6)
    assert phone.read_hold(data_dir)["keeps"]["command"] == "pause"
    assert dream.hold_blocks_core(data_dir, PAUSED_AT + timedelta(minutes=30))
    assert not dream.hold_blocks_core(data_dir, PAUSED_AT + timedelta(hours=1, minutes=1))
    assert dream_run(data_dir)["outcome"] == "done"               # FIRE is after the phone pause's end


def test_an_expired_stronger_hold_is_not_kept(data_dir):
    _phone(data_dir, "pause", PAUSED_AT - timedelta(hours=3), hours=1)
    _ui(data_dir, "pause", hours=6)
    assert "keeps" not in phone.read_hold(data_dir)
    assert not dream.hold_blocks_core(data_dir, FIRE)


def test_a_second_pause_carries_the_kept_stop_and_resume_clears_it(data_dir):
    _phone(data_dir, "stop", PAUSED_AT - timedelta(hours=1))
    _ui(data_dir, "pause", hours=1)
    _ui(data_dir, "pause_1h", at=PAUSED_AT + timedelta(minutes=10))
    assert phone.read_hold(data_dir)["keeps"]["command"] == "stop"
    assert dream.hold_blocks_core(data_dir, FIRE)
    assert controls.control(data_dir, "resume", now=PAUSED_AT + timedelta(minutes=20))["outcome"] == "lifted"
    _ui(data_dir, "pause", at=PAUSED_AT + timedelta(minutes=30), hours=6)
    assert "keeps" not in phone.read_hold(data_dir)
    assert not dream.hold_blocks_core(data_dir, FIRE)


def test_plain_pause_after_a_plain_pause_still_lets_the_dream_run(data_dir):
    _ui(data_dir, "pause", hours=1)
    _ui(data_dir, "pause", at=PAUSED_AT + timedelta(minutes=5), hours=6)
    assert "keeps" not in phone.read_hold(data_dir)
    assert dream_run(data_dir)["outcome"] == "done"


def test_messaging_hold_and_status_view_unchanged_by_keeps(data_dir):
    _phone(data_dir, "stop", PAUSED_AT - timedelta(hours=1))
    _ui(data_dir, "pause", hours=1)
    assert controls._held(data_dir, PAUSED_AT + timedelta(minutes=30))
    view = controls._hold(data_dir, PAUSED_AT)
    assert view == {"held": True, "by": "ui", "command": "pause", "liftable_from_ui": True,
                    "expires_at": (PAUSED_AT + timedelta(hours=1)).isoformat(timespec="seconds")}
    assert json.loads((data_dir / "HOLD").read_text())["v"] == 1
