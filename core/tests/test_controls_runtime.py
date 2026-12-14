"""Ruby Controls v0.1 runtime enforcement through the real tick / send boundaries (invented world, fake router and
fake Telegram; nothing reaches the network)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import interrupt_world as W
from judge_helpers import cal, task
from judge_helpers import ok as judge_ok
from ruby import caps, controls, paths, phone, store, tick
from ruby.hands import authority

ET = ZoneInfo("America/New_York")


def _t(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


def _save(data, **over):
    s = {"schema": controls.SCHEMA, "profile": data.parent.name}
    s.update(over)
    cur = controls.read_revision(data)
    return controls.save(data, s, base_revision=cur, now=_t(2026, 11, 20, 12))


@pytest.fixture
def ruby_data(tmp_path, monkeypatch):
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    return d


def _sent_times(data):
    conn = store.open_store(data)
    try:
        return [datetime.fromisoformat(r[0]) for r in
                conn.execute("SELECT at FROM send_ledger WHERE counted = 1 ORDER BY at")]
    finally:
        conn.close()


def test_missing_and_current_settings_are_byte_identical_behaviour(tmp_path, monkeypatch):
    base = tmp_path / "a" / "profiles" / "ruby" / "workspace"
    cur = tmp_path / "b" / "profiles" / "ruby" / "workspace"
    for d in (base, cur):
        d.mkdir(parents=True)
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("RUBY_DATA", str(base))
    r0 = W.run_world(base, "off")
    monkeypatch.setenv("RUBY_DATA", str(cur))
    _save(cur, support={"preset": "current", "checks": "current", "nudges": "current"})
    r1 = W.run_world(cur, "off")
    assert r0 == r1
    assert not (base / "controls" / "settings.json").exists()   # no settings written implicitly, no preset selected
    ack0 = json.loads((base / "controls" / "effective.json").read_text())
    assert ack0["source_state"] == "absent" and ack0["applied"]["nudges"] == controls.NUDGES["current"]
    ack = json.loads((cur / "controls" / "effective.json").read_text())
    assert ack["revision"] == 1 and ack["applied"]["checks_level"] == "current"


def test_quiet_reduces_checks_and_nudges_within_caps(ruby_data):
    _save(ruby_data, support={"preset": "quiet", "checks": "quiet", "nudges": "quiet"})
    r = W.run_world(ruby_data, "off")
    sent = _sent_times(ruby_data)
    by_day = {}
    for t in sent:
        by_day.setdefault(t.astimezone(ET).date(), []).append(t)
    for day, ts in by_day.items():
        cap = controls.NUDGES["quiet"]["weekend" if day.weekday() >= 5 else "weekday"]
        assert len(ts) <= cap
        for a, b in zip(ts, ts[1:]):
            assert b - a >= timedelta(minutes=120)
    assert r["judge_calls"] <= 13          # quiet checks: weekday every 90 min, weekend every 180 min
    assert sent, "quiet still sends within its caps"
    ack = json.loads((ruby_data / "controls" / "effective.json").read_text())
    assert ack["applied"]["nudges"] == controls.NUDGES["quiet"] and ack["source_state"] == "ok"


def test_quiet_checks_fewer_judge_calls_than_current(tmp_path, monkeypatch):
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME"):
        monkeypatch.delenv(k, raising=False)
    calls = {}
    for level in ("current", "quiet", "close"):
        d = tmp_path / level / "profiles" / "ruby" / "workspace"
        d.mkdir(parents=True)
        monkeypatch.setenv("RUBY_DATA", str(d))
        _save(d, support={"preset": level, "checks": level, "nudges": level})
        calls[level] = W.run_world(d, "off")["judge_calls"]
    assert calls["quiet"] < calls["current"]


def test_dnd_gates_ticks_and_every_send(ruby_data):
    _save(ruby_data, support={"preset": "current", "checks": "current", "nudges": "current"},
          dnd={"enabled": True, "timezone": "America/New_York", "weekday": {"start": "09:00", "end": "12:00"},
               "weekend": None})
    r = W.run_world(ruby_data, "off")
    for t in _sent_times(ruby_data):
        local = t.astimezone(ET)
        assert not (local.weekday() < 5 and 9 <= local.hour < 12), local
    gated = [row for row in r["ticks"] if row[2] == "controls_dnd"]
    assert gated and all(row[1] == "gated_off_band" and row[3] == "silent" for row in gated)
    conn = store.open_store(ruby_data)
    try:
        assert caps.global_claim(conn, _t(2026, 11, 23, 10), surface="digest", kind="digest") == "controls_dnd"
        assert caps.global_claim(conn, _t(2026, 11, 23, 10), surface="rhythm", kind="brief") == "controls_dnd"
        assert caps.global_claim(conn, _t(2026, 11, 23, 10), surface="control", kind="confirm") is None  # user cmd
        assert caps.global_claim(conn, _t(2026, 11, 23, 13), surface="digest", kind="digest") is None
    finally:
        conn.close()


def test_nudge_caps_and_gap_at_global_claim(ruby_data):
    _save(ruby_data, support={"preset": "quiet", "checks": "quiet", "nudges": "quiet"})
    conn = store.open_store(ruby_data)
    try:
        t = _t(2026, 11, 23, 9)
        assert caps.global_claim(conn, t, surface="offer", kind="offer") is None
        assert caps.global_claim(conn, t + timedelta(minutes=61), surface="offer", kind="offer") == "controls_gap"
        assert caps.global_claim(conn, t + timedelta(minutes=120), surface="offer", kind="offer") is None
        assert caps.global_claim(conn, t + timedelta(minutes=240), surface="offer", kind="offer") is None
        assert caps.global_claim(conn, t + timedelta(minutes=360), surface="offer", kind="offer") is None
        assert caps.global_claim(conn, t + timedelta(minutes=480), surface="offer", kind="offer") == "global_day_cap"
        # reserved first brief still uncounted and allowed
        assert caps.global_claim(conn, t + timedelta(minutes=481), surface="rhythm", kind="brief") is None
        assert caps.global_used(conn, t + timedelta(minutes=481))["day_cap"] == 4
    finally:
        conn.close()


def test_max_intensity_never_exceeds_installed_envelope(ruby_data):
    _save(ruby_data, support={"preset": "close", "checks": "close", "nudges": "close"})
    conn = store.open_store(ruby_data)
    try:
        u = caps.global_used(conn, _t(2026, 11, 23, 9))
        assert (u["day_cap"], u["hour_cap"]) == (12, 3)
        assert caps.global_used(conn, _t(2026, 11, 28, 10))["day_cap"] == 6
    finally:
        conn.close()


def test_saving_changes_nothing_outside_controls(ruby_data):
    W.setup(ruby_data, "off")
    authority_files = {p: p.read_bytes() for p in ruby_data.rglob("*") if p.is_file()}
    _save(ruby_data, support={"preset": "close", "checks": "close", "nudges": "close"},
          follow_through={"tone": "direct", "one_thing": False, "starting_help": True})
    after = {p: p.read_bytes() for p in ruby_data.rglob("*") if p.is_file() and "controls" not in p.parts}
    assert after == authority_files      # mode, ramp, judge/router/collector config, env all untouched
    assert paths.load_config(ruby_data)["mode"] == "pilot"


def test_busy_meeting_suppresses_sends(ruby_data):
    W.setup(ruby_data, "off")
    _save(ruby_data, busy_suppression=True)
    meeting = cal("mtg", "2026-11-23T09:45:00-05:00", end="2026-11-23T11:15:00-05:00", title="Team sync")
    todo = task(1, "2026-11-23", title="Renew library card")

    def make(source):
        def fn(cfg, now, *rest):
            recs = {"calendar": [meeting], "todoist": [todo]}.get(source, [])
            return judge_ok(source, recs)
        return fn
    colls = {s: make(s) for s in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}
    from judge_helpers import ROUTER_CFG
    from router_helpers import FakeClock
    from send_helpers import FakeTelegram
    from ruby import router
    pol, tg = W.PolicyTransport(), FakeTelegram()
    rows = []
    for now in (_t(2026, 11, 23, 10), _t(2026, 11, 23, 11, 30)):
        clock = FakeClock()
        r = router.Router(dict(ROUTER_CFG), transport=pol, clock=clock.monotonic, sleep=clock.sleep)
        rows.append(tick.run(now=now, collectors=colls, judge_router=r, clock=clock.monotonic, transport=tg))
    assert (rows[0]["decision"], rows[0]["reason"], rows[0]["outcome"]) == ("gated_off_band", "controls_busy", "silent")
    assert rows[1]["outcome"] == "sent" and len(tg.texts()) == 1   # after the meeting ends the offer goes out once
    ack = json.loads((ruby_data / "controls" / "effective.json").read_text())
    assert ack["busy_until"] is None or ack["busy_until"] <= _t(2026, 11, 23, 11, 30).isoformat()


def test_one_thing_and_no_reply_followup(ruby_data):
    _save(ruby_data, follow_through={"one_thing": True, "no_reply_followup": False})
    r = W.run_world(ruby_data, "off")
    reasons = {row[2] for row in r["ticks"]}
    assert "controls_one_thing" in reasons
    sent = _sent_times(ruby_data)
    for a, b in zip(sent, sent[1:]):
        assert b - a >= timedelta(hours=3) or a.astimezone(ET).date() != b.astimezone(ET).date()


def test_dismissed_stay_dismissed_extends_mute(ruby_data):
    _save(ruby_data, follow_through={"dismissed_stay_dismissed": True})
    eff = controls.effective(ruby_data, _t(2026, 11, 23, 9))
    assert eff.mute_days(14.0) == 3650.0
    _save(ruby_data, follow_through={"dismissed_stay_dismissed": False})
    assert controls.effective(ruby_data, _t(2026, 11, 23, 9)).mute_days(14.0) == 14.0


def test_transition_reminders_off_blocks_dayplan_pings(ruby_data):
    _save(ruby_data, follow_through={"transition_reminders": False})
    conn = store.open_store(ruby_data)
    try:
        assert caps.global_claim(conn, _t(2026, 11, 23, 9), surface="dayplan", kind="ping") == "controls_transitions"
        assert caps.global_claim(conn, _t(2026, 11, 23, 9), surface="dayplan", kind="plan") is None
    finally:
        conn.close()


def test_prompt_carries_preferences_only_when_set(ruby_data):
    from judge_helpers import ROUTER_CFG
    from router_helpers import FakeClock
    from send_helpers import FakeTelegram
    from ruby import router
    W.setup(ruby_data, "off")
    _save(ruby_data, follow_through={"tone": "brief", "starting_help": True})
    texts = []

    class Spy(W.PolicyTransport):
        def __call__(self, method, url, body, ct, tt):
            if method == "POST":
                texts.append(self._user(body))
            return super().__call__(method, url, body, ct, tt)
    spy = Spy()
    clock = FakeClock()
    r = router.Router(dict(ROUTER_CFG), transport=spy, clock=clock.monotonic, sleep=clock.sleep)
    tick.run(now=_t(2026, 11, 23, 9), collectors=W.collectors_at(), judge_router=r, clock=clock.monotonic,
             transport=FakeTelegram())
    assert texts and "USER PREFERENCES" in texts[0] and "brief" in texts[0]


def test_ui_pause_stop_resume_authority(ruby_data):
    now = _t(2026, 11, 23, 10)
    assert controls.control(ruby_data, "pause_1h", now=now)["outcome"] == "hold_set"
    doc = json.loads((ruby_data / "HOLD").read_text())
    assert doc["by"] == "ui" and doc["command"] == "pause_1h"
    assert tick.run(now=now + timedelta(minutes=30))["decision"] == "held"
    assert tick.run(now=now + timedelta(minutes=61))["decision"] != "held"   # expired user HOLD lifted by tick
    assert not (ruby_data / "HOLD").exists()
    assert controls.control(ruby_data, "stop_today", now=now)["outcome"] == "hold_set"
    stop = authority.read_stop(ruby_data)
    assert stop is not None and phone.before_stop(ruby_data, now - timedelta(seconds=1))
    assert controls.control(ruby_data, "resume", now=now)["outcome"] == "lifted"
    assert not (ruby_data / "HOLD").exists() and authority.read_stop(ruby_data) is not None   # STOP epoch stays
    (ruby_data / "HOLD").write_text("held by rubyctl\n")           # CLI / operator HOLD
    assert controls.control(ruby_data, "resume", now=now)["outcome"] == "refused"
    assert (ruby_data / "HOLD").read_text() == "held by rubyctl\n"
    assert controls.control(ruby_data, "pause_1h", now=now)["outcome"] == "hold_kept"   # never overwrites it
    (ruby_data / "HOLD").unlink()
    phone.write_phone_hold(ruby_data, command="pause", now=now, expires_at=now + timedelta(hours=2),
                           source={"chat_id": "1", "message_id": "1", "user_id": "1"})
    assert controls.control(ruby_data, "resume", now=now)["outcome"] == "lifted"     # the user's own pause
    with pytest.raises(controls.ControlsError):
        controls.control(ruby_data, "unhold_everything", now=now)


def test_stop_today_voids_open_asks_and_expires_at_0400(ruby_data):
    now = _t(2026, 11, 23, 15)
    conn = store.open_store(ruby_data)
    conn.close()
    controls.control(ruby_data, "stop_today", now=now)
    doc = json.loads((ruby_data / "HOLD").read_text())
    assert doc["expires_at"] == _t(2026, 11, 24, 4).isoformat(timespec="seconds")
    assert tick.run(now=_t(2026, 11, 24, 3, 59))["decision"] == "off_hours"   # v4 gate: overnight = no fire work
    assert json.loads((ruby_data / "HOLD").read_text())["expires_at"].endswith("04:00:00-05:00")
    assert tick.run(now=_t(2026, 11, 24, 8))["decision"] != "held"


def test_held_tick_acknowledges_nothing(ruby_data):
    _save(ruby_data, support={"preset": "quiet", "checks": "quiet", "nudges": "quiet"})
    (ruby_data / "HOLD").write_text("x\n")
    tick.run(now=_t(2026, 11, 23, 9))
    assert not (ruby_data / "controls" / "effective.json").exists()
    (ruby_data / "HOLD").unlink()
    tick.run(now=_t(2026, 11, 23, 9))
    assert json.loads((ruby_data / "controls" / "effective.json").read_text())["revision"] == 1


def test_invalid_settings_ack_reports_invalid_and_uses_current(ruby_data):
    (ruby_data / "controls").mkdir()
    (ruby_data / "controls" / "settings.json").write_text('{"schema": "ruby-controls/v1", "revision": 1, '
                                                         '"profile": "ruby", "support": {"preset": "x"}}')
    tick.run(now=_t(2026, 11, 23, 9))
    ack = json.loads((ruby_data / "controls" / "effective.json").read_text())
    assert ack["source_state"] == "invalid" and ack["code"] == "invalid:support"
    assert ack["applied"]["nudges"] == controls.NUDGES["current"]
