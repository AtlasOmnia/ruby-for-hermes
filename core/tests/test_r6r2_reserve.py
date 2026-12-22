"""R6 r2 -- owner decision (owner, 2026-12-05): a share of the day is kept for day-plan nudges and agreed check-ins.

While the Controls level governs, tick offers (and every other counted kind except day-plan nudges ``ping`` and the
agreed ``checkin`` / ``conversation``) may use at most day cap - reserve; the reserve is 25 % of the day cap rounded
down (0 below 4): Max 16 -> 4 kept (ticks 12), 8 on a weekend day -> 2 kept (ticks 6). The reserved, uncounted brief /
plan / digest slots are unchanged. The legacy ramp fallback keeps no reserve. Invented data only.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from ruby import caps, controls, store, support_budget as sb
from test_controls_v4 import JON_RULE, hours_block, save, v4
from test_r6_limits import ET, LEVELS, MON, SAT, _busy_monday, _level, data, et  # noqa: F401  (data = fixture)


@pytest.mark.parametrize("cap,kept", [(16, 4), (8, 2), (12, 3), (6, 1), (4, 1), (3, 0), (2, 0), (0, 0)])
def test_reserve_is_a_quarter_rounded_down_and_zero_below_four(cap, kept):
    assert caps.RESERVE_SHARE == 0.25 and caps.reserve_for(cap) == kept
    assert caps.RESERVE_KINDS == ("ping", "checkin", "conversation")


@pytest.mark.parametrize("level", LEVELS)
def test_every_level_reports_its_reserve(data, level):
    for day in (MON, SAT):
        _level(data, level, et(day, 7))
        st = controls.status(data, et(day, 14))["limits"]
        n = sb.clamp(sb.NUDGES) if level == "max" else controls.NUDGES[level]
        day_cap = n["weekend" if day == SAT else "weekday"]
        urgent = st.get("urgent", 0)      # issue #24: at Max 3 / 1 of what offers leave is for urgent offers only
        assert urgent == ((3 if day == MON else 1) if level == "max" else 0)
        assert (st["day_cap"], st["reserve"] + urgent, st["cap"]) == (day_cap, caps.reserve_for(day_cap),
                                                                      day_cap - caps.reserve_for(day_cap))


def _ledger(conn, day, n, kind="offer", surface="offer"):
    """``n`` counted rows spread an hour apart from 00:30 (under the hour cap and the gap at any later time)."""
    for i in range(n):
        at = et(day, 0, 30) + timedelta(minutes=60 * i) if i < 12 else et(day, 12, 0) + timedelta(minutes=5 * i)
        conn.execute("INSERT INTO send_ledger(at, local_date, surface, kind, counted, ref) VALUES (?,?,?,?,1,?)",
                     (caps._iso(at), at.date().isoformat(), surface, kind, f"x{i}"))


def _claim(data, now, kind, surface, **kw):
    conn = store.open_store(data)
    try:
        return caps.global_claim(conn, now, surface=surface, kind=kind, ref="probe", **kw)
    finally:
        conn.close()


@pytest.mark.parametrize("day,used", [(MON, 12), (SAT, 6)])
def test_max_ticks_stop_at_their_share_and_the_reserve_still_takes_plan_nudges_and_checkins(data, day, used):
    _level(data, "max", et(day, 7))
    conn = store.open_store(data)
    _ledger(conn, day, used)
    conn.close()
    now = et(day, 17, 0)
    assert _claim(data, now, "offer", "offer") == "global_day_cap"          # ticks: 12 / 6 used
    assert _claim(data, now, "rhythm", "rhythm") == "global_day_cap"        # unreserved kinds too
    assert _claim(data, now, "ping", "dayplan") is None                     # a day-plan nudge from the reserve
    # issue #24 recorded pin edit (was: a check-in still fits): 13 / 7 used, the rest is for urgent offers only
    assert _claim(data, now + timedelta(minutes=30), "checkin", "followups") == "global_day_cap"
    assert _claim(data, now + timedelta(minutes=30), "ping", "dayplan") == "global_day_cap"
    assert _claim(data, now + timedelta(minutes=30), "offer", "offer") == "global_day_cap"
    left = 0
    while _claim(data, now + timedelta(minutes=30 * (left + 1)), "offer", "offer", urgent=True) is None:
        left += 1
    assert left == (3 if day == MON else 1)


def test_the_reserve_itself_ends_at_the_day_cap(data):
    _level(data, "max", et(MON, 7))
    conn = store.open_store(data)
    _ledger(conn, MON, 16)
    conn.close()
    assert _claim(data, et(MON, 17, 0), "ping", "dayplan") == "global_day_cap"


def test_no_reserve_without_controls(data):
    conn = store.open_store(data)                    # no Controls settings: the installed budget, as before R6 r2
    _ledger(conn, MON, 11)
    conn.close()
    assert _claim(data, et(MON, 17, 0), "rhythm", "rhythm") is None


def test_busy_monday_ticks_stop_at_12_then_a_plan_nudge_and_a_checkin_still_go(tmp_path, monkeypatch):
    """A synthetic probe: the real tick on the invented busy Monday under Max stops at 12 counted texts; afterwards the
    reserve still lets a day-plan nudge and an agreed check-in through."""
    import interrupt_world as W
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME"):
        monkeypatch.delenv(k, raising=False)
    _busy_monday(monkeypatch, W)
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    save(d, v4(default="close", schedule=[JON_RULE], hrs=hours_block("07:00", "22:00")),
         datetime(2026, 11, 20, 12, tzinfo=ET))
    r = W.run_world(d, "off")
    conn = store.open_store(d)
    counted = conn.execute("SELECT count(*) FROM send_ledger WHERE counted = 1").fetchone()[0]
    conn.close()
    # F9 recorded pin edit (was: counted == 12): judge offers are now also at least an hour apart, so this world's
    # half-hourly Max checks leave one of the 12 unreserved texts unused; one more counted text reaches the 12
    assert counted == 11 and len([t for t in r["ticks"] if t[1] == "offer" and t[2] == "sent"]) <= 12
    assert _claim(d, datetime(2026, 11, 23, 17, 30, tzinfo=ET), "offer", "offer") is None
    later = datetime(2026, 11, 23, 18, 0, tzinfo=ET)
    assert _claim(d, later, "offer", "offer") == "global_day_cap"
    assert _claim(d, later, "ping", "dayplan") is None
    assert _claim(d, later + timedelta(minutes=30), "checkin", "followups") == "global_day_cap"      # issue #24: 13
    assert _claim(d, later + timedelta(minutes=30), "offer", "offer", urgent=True) is None
