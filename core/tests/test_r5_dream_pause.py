"""R5 fix 2 -- a plain Controls UI pause stops messages only: the overnight dream's core stages still run under it.
Every other HOLD (phone stop / stop today / pause Nh, UI stop_today, an automatic safety stop, ``rubyctl hold``, an
unreadable or malformed HOLD) still holds the dream, and external stages are held by ANY HOLD (the UI pause
included). The Controls v4 dream gate and the zero-sends rule are unchanged. Invented data; fakes only."""
from __future__ import annotations

import json
import sys
from datetime import timedelta

import pytest

from ruby import controls, dream, phone, safety, store
from test_dream import FIRE, conn_, run, run_row, stage_rows, write_cfg

UI_SRC = {"chat_id": "ui", "message_id": "0", "user_id": "ui"}
PAUSED_AT = FIRE - timedelta(hours=2, minutes=16)        # e.g. a Controls Pause at 22:14 the evening before


def _ui(data_dir, action, hours=None, at=PAUSED_AT):
    out = controls.control(data_dir, action, now=at, hours=hours)
    assert out["outcome"] == "hold_set"
    return out


def _ext(name, marker):
    return {"name": name, "command": [sys.executable, "-c", f"open({str(marker)!r}, 'a').write('x')"],
            "timeout_s": 30}


@pytest.mark.parametrize("action,hours", [("pause_1h", None), ("pause", 3), ("pause", 24)])
def test_ui_pause_does_not_hold_the_core_dream(data_dir, action, hours):
    _ui(data_dir, action, hours)
    assert dream.ui_pause(data_dir) and not dream.hold_blocks_core(data_dir)
    out = run(data_dir)
    assert out["outcome"] == "done"
    st = stage_rows(conn_(data_dir))
    assert {"replay", "consolidate", "learn", "prepare"} <= set(st) and st["prepare"]["status"] == "done"
    assert (data_dir / "HOLD").exists()                   # the dream never lifts or rewrites the pause


def test_ui_pause_set_mid_run_does_not_stop_the_core_stages(data_dir, monkeypatch):
    real = dream.stage_consolidate

    def consolidate_then_pause(*a, **k):
        out = real(*a, **k)
        _ui(data_dir, "pause_1h", at=FIRE)
        return out

    monkeypatch.setattr(dream, "stage_consolidate", consolidate_then_pause)
    assert run(data_dir)["outcome"] == "done"


def _phone_hold(data_dir, command, hours=None):
    exp = None if command == "stop" else (FIRE + timedelta(hours=hours or 4))
    assert phone.write_phone_hold(data_dir, command=command, now=PAUSED_AT, expires_at=exp,
                                  source={"chat_id": "1", "message_id": "2", "user_id": "1"})


@pytest.mark.parametrize("kind", ["ui_stop_today", "phone_pause", "phone_stop", "phone_stop_today", "auto_stop",
                                  "rubyctl_text", "malformed_json", "ui_wrong_version", "ui_unknown_command"])
def test_every_other_hold_still_holds_the_dream_and_writes_nothing(data_dir, kind):
    if kind == "ui_stop_today":
        _ui(data_dir, "stop_today")
    elif kind == "phone_pause":
        _phone_hold(data_dir, "pause", 2)
    elif kind == "phone_stop":
        _phone_hold(data_dir, "stop")
    elif kind == "phone_stop_today":
        _phone_hold(data_dir, "stop_today")
    elif kind == "auto_stop":
        c = store.open_store(data_dir)
        try:
            safety.stop(c, data_dir, "duplicate_send", PAUSED_AT)
            c.commit()
        finally:
            c.close()
        (data_dir / "ruby.db").unlink()
        for side in ("ruby.db-wal", "ruby.db-shm"):
            (data_dir / side).unlink(missing_ok=True)
    elif kind == "rubyctl_text":
        (data_dir / "HOLD").write_text("x")
    elif kind == "malformed_json":
        (data_dir / "HOLD").write_text('{"v": 1, "by": "ui", "command": "pause_1h"')
    elif kind == "ui_wrong_version":
        (data_dir / "HOLD").write_text(json.dumps({"v": 2, "by": "ui", "command": "pause_1h", "source": UI_SRC}))
    else:
        (data_dir / "HOLD").write_text(json.dumps({"v": 1, "by": "ui", "command": "maintenance", "source": UI_SRC}))
    assert dream.hold_blocks_core(data_dir) and not dream.ui_pause(data_dir)
    assert run(data_dir)["outcome"] == "held"
    assert not (data_dir / "ruby.db").exists()


def test_other_hold_mid_run_still_stops_the_run(data_dir, monkeypatch):
    real = dream.stage_consolidate

    def consolidate_then_stop(*a, **k):
        out = real(*a, **k)
        _ui(data_dir, "stop_today", at=FIRE)
        return out

    monkeypatch.setattr(dream, "stage_consolidate", consolidate_then_stop)
    assert run(data_dir)["outcome"] == "held"
    conn = conn_(data_dir)
    assert set(stage_rows(conn)) == {"replay", "consolidate"} and run_row(conn)["status"] == "held"


def test_stop_marker_alone_never_held_the_dream(data_dir):
    phone.write_stop(data_dir, command="stop", now=PAUSED_AT, source=UI_SRC, by="ui")
    assert not (data_dir / "HOLD").exists()
    assert run(data_dir)["outcome"] == "done"


def test_external_stages_stay_held_under_a_ui_pause_and_run_after_resume(data_dir, tmp_path):
    marker = tmp_path / "ext.txt"
    write_cfg(data_dir, {"external_stages": [_ext("deep", marker)]})
    _ui(data_dir, "pause", 3)
    out = run(data_dir, clock=__import__("time").monotonic)
    assert out["outcome"] == "held" and not marker.exists()
    conn = conn_(data_dir)
    st = stage_rows(conn)
    assert st["prepare"]["status"] == "done" and "ext:deep" not in st
    assert run_row(conn)["status"] == "held" and run_row(conn)["reason"] == "HOLD:ui_pause"
    assert controls.control(data_dir, "resume", now=FIRE + timedelta(minutes=20))["outcome"] == "lifted"
    out = run(data_dir, now=FIRE + timedelta(minutes=30), clock=__import__("time").monotonic)
    assert out["outcome"] == "done" and marker.read_text() == "x"
    assert stage_rows(conn)["ext:deep"]["status"] == "done"


@pytest.fixture
def pdata(tmp_path, monkeypatch):
    """A profile-shaped workspace (``<tmp>/profiles/ruby/workspace``): Controls settings are bound to the profile."""
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    return d


def test_ui_pause_keeps_the_controls_v4_dream_gate(pdata):
    from test_hours_floor import _save, v4
    data_dir = pdata
    doc = v4("05:00", "24:00")
    doc["hours"]["days"]["tue"] = {"start": "01:00", "end": "24:00"}
    _save(data_dir, doc, FIRE - timedelta(hours=12))
    _ui(data_dir, "pause_1h")
    assert controls.dream_gate(data_dir, FIRE) == "gap_too_short"
    assert run(data_dir)["outcome"] == "gap_too_short"
    assert counts_runs(data_dir) == 0


def counts_runs(data_dir):
    if not (data_dir / "ruby.db").exists():
        return 0
    return conn_(data_dir).execute("SELECT count(*) FROM dream_runs").fetchone()[0]


def test_dream_under_a_ui_pause_sends_nothing(data_dir, monkeypatch):
    from ruby import asks, digest, sender

    def boom(*a, **k):
        raise AssertionError("no sends overnight")

    for mod, name in ((sender, "urllib_transport"), (sender, "deliver_offer"), (sender, "send_text"),
                      (asks, "ask"), (asks, "maybe_ask"), (digest, "run")):
        monkeypatch.setattr(mod, name, boom)
    _ui(data_dir, "pause_1h")
    conn = conn_(data_dir)
    before = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
              for t in ("offers", "deliveries", "asks", "digest_items", "send_ledger")}
    assert run(data_dir)["outcome"] == "done"
    assert {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in before} == before
