"""A UI pause only exempts the night if its own snapshot proves no stronger stop."""
from datetime import timedelta

import pytest

from ruby import check_monitor, controls, dream, paths, phone, safety
from test_check_monitor import World as Monitor, mon
from test_dream import FIRE, conn_, run, run_row, stage_rows
from test_dream_hermes import _offline, jazz, w  # noqa: F401 (fixtures)


START = FIRE - timedelta(minutes=20)
ENDED = {"by": "phone", "command": "pause", "source": {},
         "set_at": (START - timedelta(hours=1)).isoformat(), "expires_at": FIRE.isoformat()}
BROKEN = [None, "stop", {"by": "phone"}, {"by": "phone", "expires_at": FIRE.isoformat()},
          dict(ENDED, command="stop"), dict(ENDED, command="unknown"), dict(ENDED, keeps={}),
          dict(ENDED, by="ui"), dict(ENDED, source=None), dict(ENDED, set_at=None),
          {k: v for k, v in ENDED.items() if k != "source"}]


def _wrapper(data, inner, at=START):
    assert controls.control(data, "pause_1h", now=at)["outcome"] == "hold_set"
    phone._write_user_hold(data, dict(phone.read_hold(data), keeps=inner), at)


@pytest.mark.parametrize("inner", BROKEN)
@pytest.mark.parametrize("phase", ["active", "expired", "restoration"])
def test_no_night_work_under_ambiguous_pause(data_dir, inner, phase):
    _wrapper(data_dir, inner)
    marker = paths.hold_path(data_dir)
    before = marker.read_bytes()
    now = FIRE if phase == "active" else START + timedelta(hours=1)
    if phase == "restoration":
        assert not phone.expire_hold(data_dir, now)
    conn = conn_(data_dir)
    try:
        out = run(data_dir, now)
        assert run_row(conn) is None and not stage_rows(conn)
        assert out == {"outcome": "held"} and not dream.ui_pause(data_dir, now)
        assert marker.read_bytes() == before
    finally:
        conn.close()


@pytest.mark.parametrize("inner", BROKEN + [ENDED])
def test_permitted_model_rechecks_retained_stop_at_send(w, monkeypatch, inner):
    monkeypatch.setenv("RUBY_NOW", FIRE.isoformat())
    w.permit()
    conn = conn_(w.data)
    try:
        jazz(conn, w)
        fit = dream._fit

        def at_request(*args):
            _wrapper(w.data, inner)
            return fit(*args)

        monkeypatch.setattr(dream, "_fit", at_request)
        w.run()
        if inner == ENDED:
            assert len(w.llm.calls) == 1
        else:
            assert not w.llm.calls and stage_rows(conn)["connect"]["reason"] == "refused:revoked"
    finally:
        conn.close()


def test_pause_and_safety_cutoff_come_from_one_read(data_dir, monkeypatch):
    conn = conn_(data_dir)
    try:
        safety.stop(conn, data_dir, "hold_violation", START)
        # Legacy pause chain spanning that safety stop; a later document starts after it.
        first = {"v": 1, "by": "ui", "command": "pause_1h", "set_at": FIRE.isoformat(),
                 "since": START.isoformat(), "expires_at": (FIRE + timedelta(hours=1)).isoformat(), "source": {}}
        phone._write_user_hold(data_dir, first, FIRE)
        read = phone.read_hold

        def replace_after_read(data):
            snapshot = read(data)
            phone._write_user_hold(data, dict(first, since=FIRE.isoformat()), FIRE)
            return snapshot

        monkeypatch.setattr(phone, "read_hold", replace_after_read)
        assert dream.hold_blocks_core(data_dir, FIRE, conn)
    finally:
        conn.close()


def test_monitor_uses_one_authority_decision(relay_data, monkeypatch):
    monitor = Monitor(relay_data)
    monitor.enable(mon(9))
    monitor.tick(mon(9))
    original = check_monitor.authority.hold_state

    def replace_after_decision(data, now):
        result = original(data, now)
        if not result[0]:
            _wrapper(data, None, now)
        return result

    monkeypatch.setattr(check_monitor.authority, "hold_state", replace_after_decision)
    assert monitor.run(mon(9, 5)) in ("ok", "paused")
    assert monitor.run(mon(9, 10)) == "paused" and not monitor.sent
