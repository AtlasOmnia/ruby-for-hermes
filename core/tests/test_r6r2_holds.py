"""R6 r2 -- review R6 findings 2 and 8: a Controls pause pressed over a stronger stop, after the pause runs out.

Finding 2: every tick first lifts an expired user HOLD (``phone.expire_hold``). Before r2 that dropped the whole HOLD
file, ``keeps`` included, so a phone ``stop`` followed by a short Controls pause ended when the pause did (messaging
and the dream). Now an expired pause that kept a stronger user HOLD still in force puts that HOLD back: a phone
``stop`` lasts until Resume, ``stop today`` / "Stop for today" until its own end. A pause that kept nothing, or kept a
HOLD that has itself ended, is lifted as before. The HOLD put back is the plain v1 HOLD document a17f2c2 also reads.
Finding 8 (missing tests): a pause over a stop that expires before the dream; an auto-stop followed by a second pause
(the second pause keeps the first one's start, ``since``, so the auto-stop still holds the dream). Invented data.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from ruby import controls, dream, phone, safety, store, tick
from test_dream import FIRE, run as dream_run

PAUSED_AT = FIRE - timedelta(hours=2, minutes=16)          # 2026-11-23 22:14 ET; FIRE = 2026-11-24 00:30 ET
SRC = {"chat_id": "1", "message_id": "2", "user_id": "1"}
AFTER_PAUSE = PAUSED_AT + timedelta(hours=1, minutes=6)    # after a 1 h pause ran out
DAY_STOP, DAY_PAUSE, DAY_TICK = et(2026, 11, 23, 15, 0), et(2026, 11, 23, 15, 30), et(2026, 11, 23, 16, 31)


def _ui(data_dir, action, at=PAUSED_AT, hours=None):
    return controls.control(data_dir, action, now=at, hours=hours)


def _phone(data_dir, command, at, hours=None):
    exp = None if command == "stop" else at + timedelta(hours=hours or 12)
    assert phone.write_phone_hold(data_dir, command=command, now=at, expires_at=exp, source=SRC)
    if command in ("stop", "stop_today"):
        phone.write_stop(data_dir, command=command, now=at, source=SRC)


def _hold(data_dir):
    p = data_dir / "HOLD"
    return json.loads(p.read_text()) if p.exists() else None


def test_phone_stop_survives_a_short_pause_that_runs_out(data_dir):
    _phone(data_dir, "stop", PAUSED_AT - timedelta(hours=1))
    _ui(data_dir, "pause", hours=1)
    assert _hold(data_dir)["keeps"]["command"] == "stop"
    assert phone.expire_hold(data_dir, AFTER_PAUSE)
    h = _hold(data_dir)
    assert h == {"v": 1, "by": "phone", "command": "stop", "expires_at": None, "source": SRC,
                 "set_at": (PAUSED_AT - timedelta(hours=1)).isoformat(timespec="seconds")}   # the plain v1 stop again
    assert controls._held(data_dir, AFTER_PAUSE) and controls._held(data_dir, FIRE + timedelta(days=2))
    assert dream.hold_blocks_core(data_dir, FIRE) and dream_run(data_dir)["outcome"] == "held"
    assert not phone.expire_hold(data_dir, FIRE + timedelta(days=2))                # a stop has no end of its own
    assert controls.control(data_dir, "resume", now=FIRE)["outcome"] == "lifted" and _hold(data_dir) is None


def test_the_real_tick_puts_the_stop_back(data_dir):
    """review probe D3: phone stop 15:00, Controls "Pause 1 h" 15:30, the 16:31 tick, the dream that night."""
    _phone(data_dir, "stop", DAY_STOP)
    _ui(data_dir, "pause_1h", at=DAY_PAUSE)
    rec = tick.run(now=DAY_TICK)
    assert rec["decision"] == "held"                                             # messaging stays stopped too
    assert _hold(data_dir)["by"] == "phone" and _hold(data_dir)["command"] == "stop"
    assert dream_run(data_dir)["outcome"] == "held"


@pytest.mark.parametrize("first", ["phone_stop_today", "ui_stop_today"])
def test_stop_today_is_put_back_until_its_own_end(data_dir, first):
    before = PAUSED_AT - timedelta(hours=1)
    if first == "ui_stop_today":
        _ui(data_dir, "stop_today", at=before)
    else:
        _phone(data_dir, "stop_today", before, hours=8)
    end = _hold(data_dir)["expires_at"]
    _ui(data_dir, "pause", hours=1)
    assert phone.expire_hold(data_dir, AFTER_PAUSE)
    h = _hold(data_dir)
    assert (h["by"], h["command"], h["expires_at"]) == (first.split("_")[0], "stop_today", end)
    assert "keeps" not in h
    later = phone.authority.parse_ts(end) + timedelta(minutes=1)
    assert phone.expire_hold(data_dir, later) and _hold(data_dir) is None           # then it ends as it would have


def test_a_kept_hold_that_already_ended_is_not_put_back(data_dir):
    _phone(data_dir, "pause", PAUSED_AT - timedelta(minutes=30), hours=1)          # phone pause ends 22:44
    _ui(data_dir, "pause", hours=1)                                                # UI pause ends 23:14
    assert _hold(data_dir)["keeps"]["command"] == "pause"
    assert phone.expire_hold(data_dir, AFTER_PAUSE) and _hold(data_dir) is None


def test_a_plain_pause_still_simply_ends(data_dir):
    _ui(data_dir, "pause", hours=1)
    assert "keeps" not in _hold(data_dir)
    assert phone.expire_hold(data_dir, AFTER_PAUSE) and _hold(data_dir) is None
    assert dream_run(data_dir)["outcome"] == "done"


@pytest.mark.parametrize("first", ["phone_stop", "ui_stop_today"])
def test_pause_over_a_stop_that_expires_before_the_dream_still_holds_it(data_dir, first):
    """Finding 8: the R6 tests only covered pauses still on at dream time; this one runs out, with a tick between."""
    if first == "phone_stop":
        _phone(data_dir, "stop", DAY_STOP)
    else:
        _ui(data_dir, "stop_today", at=DAY_STOP)
    _ui(data_dir, "pause_1h", at=DAY_PAUSE)
    assert tick.run(now=DAY_TICK)["decision"] == "held"
    assert _hold(data_dir)["command"] in ("stop", "stop_today") and "keeps" not in _hold(data_dir)
    assert dream_run(data_dir)["outcome"] == "held"


def test_an_unreadable_kept_expiry_is_put_back_fail_closed(data_dir):
    _phone(data_dir, "stop", PAUSED_AT - timedelta(hours=1))
    _ui(data_dir, "pause", hours=1)
    doc = _hold(data_dir)
    doc["keeps"]["expires_at"] = "not a time"
    (data_dir / "HOLD").write_text(json.dumps(doc))
    assert phone.expire_hold(data_dir, AFTER_PAUSE) and _hold(data_dir)["command"] == "stop"
    assert not phone.expire_hold(data_dir, AFTER_PAUSE + timedelta(days=2))
    assert _hold(data_dir)["command"] == "stop"


# ---------------------------------------------------------------- finding 8: an auto-stop, then a second pause

def test_auto_stop_then_a_second_pause_still_holds_the_dream(data_dir):
    _ui(data_dir, "pause", hours=6)
    c = store.open_store(data_dir)
    try:
        safety.stop(c, data_dir, "hold_violation", PAUSED_AT + timedelta(minutes=30))
        c.commit()
    finally:
        c.close()
    # R6 r3 recorded pin edit (review R2 finding 4): the safety stop replaced the first pause, so the second press is
    # refused like any press over an automatic HOLD (was: a second pause with ``since``); the dream is held as before
    out = _ui(data_dir, "pause", at=PAUSED_AT + timedelta(minutes=40), hours=6)
    assert (data_dir / "HOLD").read_text().startswith("auto-stop:hold_violation ")
    assert out["outcome"] == "hold_kept"
    assert dream.hold_blocks_core(data_dir, FIRE) and dream_run(data_dir)["outcome"] == "held"


def test_a_pause_after_an_ended_pause_starts_a_new_run(data_dir):
    _ui(data_dir, "pause", hours=1)
    _ui(data_dir, "pause", at=PAUSED_AT + timedelta(hours=2), hours=6)            # the first had already ended
    assert "since" not in _hold(data_dir)
    assert dream_run(data_dir)["outcome"] == "done"
