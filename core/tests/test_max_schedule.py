"""Daily Max hours — ``support_schedule`` (contract ``docs/design/controls-contract-v3.md``, ``ruby-controls/v3``).

Design decision (2026-12-04): Max support hours are set once in Ruby Controls as a daily schedule that repeats
every local day (example: 08:00-22:00); quiet hours are kept (no Max 22:00-08:00). Same Max caps, no permission change,
STOP / HOLD / pause win, local clock (America/New_York, DST-safe), status / preview show active-now and next window.
Invented data only.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

from conftest import REPO, et
from ruby import caps, controls, followups, store
from ruby import support_budget as sb

MON = (2026, 11, 23)
SAT = (2026, 11, 28)
DST_START = (2027, 3, 14)      # America/New_York springs forward at 02:00
DST_END = (2026, 11, 1)        # ... and falls back at 02:00
DAY = {"level": "max", "start": "08:00", "end": "22:00"}

# Historical reader: ``ruby/controls.py`` exactly as released before ``ruby-controls/v3`` existed (a v1 + v2 runtime),
# kept byte-for-byte under ``tests/fixtures/legacy/`` and pinned by SHA-256 so it cannot drift.
LEGACY = REPO / "tests" / "fixtures" / "legacy"
LEGACY_V2 = ("controls_v2.py", "8b5e1af874aeb53063d6003af93c91f5bb4dd0066e65660cad18029968ff5819")

# The pinned historical reader imports ``fcntl`` at module level and opens files with ``os.O_NOFOLLOW``; that release
# could never load on Windows, so no older Windows runtime exists to roll back to. Where it cannot load, the rollback
# read is not run and the refusal to load is asserted instead (pinned bytes, ModuleNotFoundError, nothing written).
LEGACY_LOADABLE = importlib.util.find_spec("fcntl") is not None and hasattr(os, "O_NOFOLLOW")
LEGACY_POSIX_ONLY = "pinned historical controls.py imports fcntl and uses os.O_NOFOLLOW; it never ran on this platform"


def _legacy_controls(monkeypatch, name, sha256):
    """Exec a pinned historical ``ruby/controls.py`` as an isolated ``ruby._legacy_*`` module (only for this test;
    its relative imports resolve against the current ``ruby`` package)."""
    import types
    raw = (LEGACY / name).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == sha256, f"legacy fixture {name} does not match its pinned digest"
    old = types.ModuleType(f"ruby._legacy_{name.removesuffix('.py')}")
    old.__package__ = "ruby"
    monkeypatch.setitem(sys.modules, old.__name__, old)   # dataclasses resolve annotations via sys.modules
    exec(compile(raw.decode("utf-8"), f"legacy/{name}", "exec"), old.__dict__)
    return old


def _home(tmp_path, name="ruby"):
    data = tmp_path / "profiles" / name / "workspace"
    data.mkdir(parents=True)
    return data


def _v3(schedule=DAY, level="close", boost=None, **over):
    s = {"schema": "ruby-controls/v3", "profile": "ruby",
         "support": {"preset": level, "checks": level, "nudges": level},
         "support_boost": boost, "support_schedule": schedule}
    s.update(over)
    return s


def _boost(set_at, hours=4):
    return {"level": "max", "set_at": set_at.isoformat(timespec="seconds"),
            "expires_at": (set_at + timedelta(hours=hours)).isoformat(timespec="seconds")}


def _save(data, settings, now):
    dg = controls.preview(data, settings, now=now)["digest"]
    return controls.save(data, settings, base_revision=controls.read_revision(data), now=now, digest=dg)


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = _home(tmp_path)
    monkeypatch.setenv("RUBY_DATA", str(d))
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    return d


@pytest.fixture
def conn(data):
    c = store.open_store(data)
    yield c
    c.close()


# ---------- policy, contract ----------

def test_contract_v3_pinned_and_v1_v2_unchanged():
    v3 = (REPO / "docs" / "design" / "controls-contract-v3.md").read_bytes()
    assert hashlib.sha256(v3).hexdigest() == controls.CONTRACT_V3_SHA256
    assert controls.CONTRACT_V2_SHA256 == "6e9b545151059e375b4d131c5a5f4a2471de33e4deb633dc30fd58102920378c"
    assert controls.SCHEMA_V3 == "ruby-controls/v3"
    for needle in ("support_schedule", "08:00", "22:00", "invalid:support_schedule", "2026-12-04", "off_hours"):
        assert needle in v3.decode(), needle
    d2 = controls.describe("ruby-controls/v2")
    assert d2["schemas"] == ["ruby-controls/v1", "ruby-controls/v2"] and "support_schedule" not in d2
    d3 = controls.describe("ruby-controls/v3")
    assert d3["schema"] == "ruby-controls/v3" and d3["contract_sha256"] == controls.CONTRACT_V3_SHA256
    assert d3["support_schedule"]["allowed"] == ["08:00", "22:00"]
    assert d3["support_schedule"]["default"] == DAY
    assert controls.describe() == controls.describe("ruby-controls/v1")


def test_caps_unchanged_and_one_off_limits_kept():
    assert sb.NUDGES == {"weekday": 16, "weekend": 8, "hour": 4, "gap_min": 20}
    assert sb.HARD_CEILING == {"weekday": 18, "weekend": 9, "per_hour": 4, "min_gap_min": 20}
    assert (sb.MIN_DURATION, sb.MAX_DURATION, sb.QUIET_START) == (timedelta(minutes=15), timedelta(hours=8), "22:00")
    assert sb.SUPPORT_QUIET == ("22:30", "08:00") and sb.SCHEDULE_ALLOWED == ("08:00", "22:00")
    assert controls.NUDGES["close"] == {"weekday": 12, "weekend": 6, "hour": 3, "gap_min": 30}


# ---------- validation ----------

@pytest.mark.parametrize("sched", [
    {"level": "max", "start": "07:59", "end": "22:00"},     # reaches quiet hours (before 08:00)
    {"level": "max", "start": "08:00", "end": "22:01"},     # reaches quiet hours (after 22:00)
    {"level": "max", "start": "22:00", "end": "23:00"},
    {"level": "max", "start": "06:00", "end": "09:00"},
    {"level": "max", "start": "21:00", "end": "07:00"},     # overnight
])
def test_quiet_hour_clamp_refused(sched):
    with pytest.raises(controls.ControlsError) as e:
        controls.validate(_v3(sched), profile="ruby")
    assert e.value.code == "invalid:support_schedule"


@pytest.mark.parametrize("sched", [
    {"level": "max", "start": "12:00", "end": "12:00"},      # start == end
    {"level": "max", "start": "15:00", "end": "09:00"},      # start > end
    {"level": "max", "start": "09:00", "end": "09:10"},      # < 15 min
    {"level": "turbo", "start": "09:00", "end": "17:00"},
    {"level": "max", "start": "9:00", "end": "17:00"},
    {"level": "max", "start": "09:00"},
    {"level": "max", "start": "09:00", "end": "17:00", "days": "mon"},
    "08:00-22:00",
])
def test_start_not_before_end_and_shape_refused(sched):
    with pytest.raises(controls.ControlsError) as e:
        controls.validate(_v3(sched), profile="ruby")
    assert e.value.code == "invalid:support_schedule"


def test_v1_v2_cannot_carry_a_schedule():
    for schema in ("ruby-controls/v1", "ruby-controls/v2"):
        with pytest.raises(controls.ControlsError) as e:
            controls.validate({**_v3(), "schema": schema}, profile="ruby")
        assert e.value.code == "unknown_field"


def test_full_day_allowed_and_longer_than_8h(data):
    norm = controls.validate(_v3(), profile="ruby")
    assert norm["support_schedule"] == DAY
    assert controls.validate(_v3({"level": "max", "start": "21:45", "end": "22:00"}), profile="ruby")


def test_schedule_requires_preview_digest(data):
    now = et(*MON, 7)
    with pytest.raises(controls.ControlsError) as e:
        controls.save(data, _v3(), base_revision=0, now=now)
    assert e.value.code == "digest_required"
    assert controls.save(data, _v3(None), base_revision=0, now=now)["revision"] == 1   # off needs no digest


# ---------- active / inactive edges, caps ----------

@pytest.mark.parametrize("hh,mm,active", [(7, 59, False), (8, 0, True), (21, 59, True), (22, 0, False),
                                          (0, 30, False), (23, 59, False), (12, 0, True)])
def test_window_edges(data, conn, hh, mm, active):
    _save(data, _v3(level="close"), et(*MON, 6))
    t = et(*MON, hh, mm)
    eff = controls.effective(data, t)
    assert eff.boost_active is active and eff.schedule_active is active
    assert eff.schedule_state == ("active" if active else "off_hours")
    u = caps.global_used(conn, t)
    assert (u["day_cap"], u["hour_cap"]) == ((16, 4) if active else (12, 3))
    assert eff.nudges == ({"weekday": 16, "weekend": 8, "hour": 4, "gap_min": 20} if active
                          else controls.NUDGES["close"])
    assert followups.active(data, t) is active


def test_repeats_every_day_and_weekend_caps(data, conn):
    _save(data, _v3(level="balanced"), et(*MON, 6))
    for day in range(7):
        t = et(*MON, 12) + timedelta(days=day)
        assert controls.effective(data, t).boost_active, day
    sat = et(*SAT, 10)
    u = caps.global_used(conn, sat)
    assert (u["day_cap"], u["hour_cap"]) == (8, 4)


def test_status_shows_active_now_until_and_next_start(data):
    _save(data, _v3(), et(*MON, 6))
    st = controls.status(data, et(*MON, 10))
    v = st["support_budget"]
    assert v["state"] == "active" and v["source"] == "schedule" and v["effective"]["active"] is True
    assert v["expires_at"] == "2026-11-23T22:00:00-05:00"
    assert v["schedule"]["active_now"] is True and v["schedule"]["until"] == "2026-11-23T22:00:00-05:00"
    assert v["schedule"]["next_start"] == "2026-11-24T08:00:00-05:00"
    before = controls.status(data, et(*MON, 7))["support_budget"]
    assert before["state"] == "none" and before["schedule"]["state"] == "off_hours"
    assert before["schedule"]["until"] is None and before["schedule"]["next_start"] == "2026-11-23T08:00:00-05:00"
    after = controls.status(data, et(*MON, 22, 30))["support_budget"]
    assert after["schedule"]["next_start"] == "2026-11-24T08:00:00-05:00" and not after["effective"]["active"]


def test_ack_reports_schedule_applied(data):
    now = et(*MON, 9)
    saved = _save(data, _v3(), now)
    controls.acknowledge(data, controls.effective(data, now), now=now, tick_id="t1")
    ack = json.loads((data / "controls" / "effective.json").read_text())
    assert ack["settings_digest"] == saved["digest"]
    assert ack["applied"]["support_schedule"] == {"state": "active", "level": "max", "start": "08:00", "end": "22:00"}
    assert ack["applied"]["nudges"]["weekday"] == 16 and "support_budget" not in ack["applied"]


def test_tick_cached_effective_follows_window_end(data, conn):
    _save(data, _v3({"level": "max", "start": "08:00", "end": "17:00"}, level="balanced"), et(*MON, 6))
    controls.begin_tick(data, et(*MON, 16, 59), "t1")
    try:
        assert caps.global_used(conn, et(*MON, 16, 59))["day_cap"] == 16
        assert caps.global_used(conn, et(*MON, 17, 1))["day_cap"] == 8
    finally:
        controls.end_tick()


# ---------- DST ----------

@pytest.mark.parametrize("ymd,utc_offset_h", [(DST_START, -4), (DST_END, -5)])
def test_dst_days_use_local_wall_clock(data, ymd, utc_offset_h):
    _save(data, _v3(), et(*ymd, 1))
    y, m, d = ymd
    off = timezone(timedelta(hours=utc_offset_h))
    start_utc = datetime(y, m, d, 8, 0, tzinfo=off).astimezone(timezone.utc)
    end_utc = datetime(y, m, d, 22, 0, tzinfo=off).astimezone(timezone.utc)
    assert not controls.effective(data, start_utc - timedelta(minutes=1)).boost_active
    assert controls.effective(data, start_utc).boost_active
    assert controls.effective(data, end_utc - timedelta(minutes=1)).boost_active
    assert not controls.effective(data, end_utc).boost_active
    v = controls.status(data, start_utc)["support_budget"]["schedule"]
    assert v["until"] == f"{y}-{m:02d}-{d:02d}T22:00:00{utc_offset_h:+03d}:00"
    # the night before the change: next start is 08:00 local on the DST day, whatever the offset was at 22:30
    prev = datetime(y, m, d, 8, 0, tzinfo=off) - timedelta(hours=10)
    nxt = controls.status(data, prev)["support_budget"]["schedule"]["next_start"]
    assert nxt == f"{y}-{m:02d}-{d:02d}T08:00:00{utc_offset_h:+03d}:00"


# ---------- STOP / HOLD / pause / override win ----------

def test_stop_voids_rest_of_day_then_next_day_resumes(data, conn):
    _save(data, _v3(level="close"), et(*MON, 6))
    controls.control(data, "stop_today", now=et(*MON, 10))
    controls.control(data, "resume", now=et(*MON, 10, 5))
    t = et(*MON, 12)
    eff = controls.effective(data, t)
    assert eff.schedule_state == "stopped" and not eff.boost_active and eff.nudges == controls.NUDGES["close"]
    assert caps.global_used(conn, t)["day_cap"] == 12
    assert controls.status(data, t)["support_budget"]["schedule"]["active_now"] is False
    assert controls.effective(data, et(*MON, 8) + timedelta(days=1)).boost_active   # next day: window again


def test_stop_before_window_on_same_day_wins(data):
    _save(data, _v3(), et(*MON, 6))
    controls.control(data, "stop_today", now=et(*MON, 7))
    controls.control(data, "resume", now=et(*MON, 7, 5))
    assert controls.effective(data, et(*MON, 9)).schedule_state == "stopped"


def test_hold_and_pause_suspend_schedule(data, conn):
    _save(data, _v3(level="close"), et(*MON, 6))
    controls.control(data, "pause_1h", now=et(*MON, 10))
    eff = controls.effective(data, et(*MON, 10, 30))
    assert eff.schedule_state == "held" and not eff.boost_active
    assert caps.global_used(conn, et(*MON, 10, 30))["day_cap"] == 12
    assert controls.effective(data, et(*MON, 11, 30)).boost_active          # pause expired, still in window
    (data / "HOLD").write_text("operator\n")
    assert controls.effective(data, et(*MON, 12)).schedule_state == "held"


def test_override_supersedes_schedule(data):
    now = et(*MON, 9)
    ovr = {"level": "quiet", "set_at": now.isoformat(), "expires_at": (now + timedelta(hours=1)).isoformat()}
    _save(data, _v3(override=ovr), now)
    eff = controls.effective(data, now + timedelta(minutes=5))
    assert eff.schedule_state == "superseded" and not eff.boost_active and eff.nudges == controls.NUDGES["quiet"]
    assert controls.effective(data, now + timedelta(hours=2)).boost_active


def test_support_kinds_still_quiet_after_window(data, conn):
    _save(data, _v3(), et(*MON, 6))
    assert caps.global_claim(conn, et(*MON, 22, 40), surface="support", kind="reset") == "quiet"


def test_v2_save_drops_schedule(data, conn):
    _save(data, _v3(), et(*MON, 6))
    v2 = {"schema": "ruby-controls/v2", "profile": "ruby",
          "support": {"preset": "close", "checks": "close", "nudges": "close"}, "support_boost": None}
    controls.save(data, v2, base_revision=1, now=et(*MON, 9), allow_downgrade=True)
    assert not controls.effective(data, et(*MON, 10)).boost_active
    assert caps.global_used(conn, et(*MON, 10))["day_cap"] == 12


# ---------- one-off boost still works; both together ----------

def test_one_off_boost_still_works_in_v2_and_v3(data, conn):
    now = et(*MON, 6)          # before the window: only the boost can raise caps
    v2 = {"schema": "ruby-controls/v2", "profile": "ruby",
          "support": {"preset": "close", "checks": "close", "nudges": "close"}, "support_boost": _boost(now, 1)}
    _save(data, v2, now)
    eff = controls.effective(data, now + timedelta(minutes=10))
    assert eff.boost_active and eff.one_off_active and eff.schedule is None
    assert "schedule" not in controls.status(data, now)["support_budget"]
    _save(data, _v3(boost=_boost(now + timedelta(minutes=20), 3)), now + timedelta(minutes=20))
    t = now + timedelta(minutes=30)                   # 06:30: boost only
    eff = controls.effective(data, t)
    assert eff.one_off_active and not eff.schedule_active and eff.boost_active
    assert controls.status(data, t)["support_budget"]["source"] == "boost"
    t2 = et(*MON, 10)                                 # 10:00: boost ended at 09:20, schedule on
    eff2 = controls.effective(data, t2)
    assert eff2.boost_state == "expired" and eff2.schedule_active and eff2.max_until == et(*MON, 22)
    assert controls.status(data, t2)["support_budget"]["state"] == "active"


def test_v3_boost_rules_unchanged(data):
    with pytest.raises(controls.ControlsError) as e:     # 8 h still binds the one-off boost on v3
        controls.validate(_v3(boost=_boost(et(*MON, 9), 9)), profile="ruby")
    assert e.value.code == "invalid:support_boost"


# ---------- migration of an existing v2 settings.json ----------

def test_existing_v2_file_reads_unchanged_and_migrates(data, conn):
    """The live shape: a v2 file with today's 08:00-16:00 boost. It keeps working untouched; --set-schedule writes a
    v3 document through preview/save, carrying the boost only while it is still savable."""
    t0 = et(2026, 12, 4, 8)
    v2 = {"schema": "ruby-controls/v2", "profile": "ruby",
          "support": {"preset": "close", "checks": "close", "nudges": "close"},
          "support_boost": {"level": "max", "set_at": t0.isoformat(), "expires_at": et(2026, 12, 4, 16).isoformat()},
          "follow_through": {"tone": "brief"}}
    rev1 = _save(data, v2, t0)
    raw_before = (data / "controls" / "settings.json").read_bytes()
    eff = controls.effective(data, et(2026, 12, 4, 12))
    assert eff.one_off_active and eff.schedule is None and controls.digest(controls.read_settings(data)[0]) \
        == rev1["digest"]
    # migrate after the boost ended: the boost is dropped, everything else kept
    now = et(2026, 12, 4, 17)
    saved = controls.read_settings(data)[0]
    doc = controls.with_schedule(saved, DAY, now)
    assert doc["schema"] == "ruby-controls/v3" and doc["support_boost"] is None and doc["support_schedule"] == DAY
    assert doc["follow_through"]["tone"] == "brief" and "revision" not in doc and "saved_at" not in doc
    pv = controls.preview(data, doc, now=now)
    res = controls.save(data, doc, base_revision=1, now=now, digest=pv["digest"])
    assert res["revision"] == 2 and raw_before != (data / "controls" / "settings.json").read_bytes()
    assert controls.effective(data, now).schedule_active
    # migrate while the boost is still on: it is carried
    data2 = data.parent.parent.parent / "p2" / "profiles" / "ruby" / "workspace"
    data2.mkdir(parents=True)
    _save(data2, v2, t0)
    doc2 = controls.with_schedule(controls.read_settings(data2)[0], DAY, et(2026, 12, 4, 12))
    assert doc2["support_boost"] == v2["support_boost"]
    controls.save(data2, doc2, base_revision=1, now=et(2026, 12, 4, 12),
                  digest=controls.preview(data2, doc2, now=et(2026, 12, 4, 12))["digest"])
    assert controls.effective(data2, et(2026, 12, 4, 12)).one_off_active


def test_with_schedule_from_absent_settings():
    doc = controls.with_schedule(None, DAY, et(*MON, 9))
    norm = controls.validate(doc, profile="ruby")
    assert norm["support"] == controls.SUPPORT_DEFAULT and norm["support_schedule"] == DAY


# ---------- preview / save round trip through Ruby's own entry ----------

def _cli(home, cmd, payload, now):
    env = {"HERMES_HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "RUBY_NOW": now.isoformat()}
    p = subprocess.run([sys.executable, "-I", "-B", str(REPO / "ruby_controls.py"), cmd], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_cli_preview_save_status_round_trip(tmp_path):
    home = tmp_path / "profiles" / "ruby"
    (home / "workspace").mkdir(parents=True)
    now = et(*MON, 7, 30)
    d = _cli(home, "describe", {"contract": "ruby-controls/v3"}, now)
    assert d["ok"] and d["contract_sha256"] == controls.CONTRACT_V3_SHA256
    doc = controls.with_schedule(None, DAY, now)
    pv = _cli(home, "preview", {"settings": doc}, now)
    fx = pv["effects"]["support_schedule"]
    assert fx["permissions_change"] is False and fx["quiet_override"] is False
    assert fx["window"]["active_now"] is False and fx["window"]["next_start"] == "2026-11-23T08:00:00-05:00"
    assert _cli(home, "save", {"settings": doc, "base_revision": 0}, now)["code"] == "digest_required"
    sv = _cli(home, "save", {"settings": doc, "base_revision": 0, "digest": pv["digest"]}, now)
    assert sv["ok"] and sv["revision"] == 1 and sv["digest"] == pv["digest"]
    assert _cli(home, "save", {"settings": doc, "base_revision": 0, "digest": pv["digest"]}, now)["code"] \
        == "stale_revision"
    st = _cli(home, "status", {}, et(*MON, 9))
    sched = st["support_budget"]["schedule"]
    assert sched["active_now"] and sched["until"] == "2026-11-23T22:00:00-05:00"
    assert st["settings"]["support_schedule"] == DAY and st["settings"]["schema"] == "ruby-controls/v3"
    bad = controls.with_schedule(None, {"level": "max", "start": "07:00", "end": "22:00"}, now)
    assert _cli(home, "preview", {"settings": bad}, now)["code"] == "invalid:support_schedule"


@pytest.mark.skipif(not LEGACY_LOADABLE, reason=LEGACY_POSIX_ONLY)
def test_old_v2_runtime_reading_v3_file_fails_closed(data, monkeypatch):
    _save(data, _v3(), et(*MON, 9))
    old = _legacy_controls(monkeypatch, *LEGACY_V2)
    eff = old.effective(data, et(*MON, 10))
    assert eff.source_state == "invalid" and eff.code in ("unknown_field", "invalid:schema")
    assert eff.nudges == old.NUDGES["current"] and not eff.boost_active


@pytest.mark.skipif(LEGACY_LOADABLE, reason="the rollback read itself runs on this platform")
def test_old_v2_runtime_cannot_load_where_it_never_ran_and_writes_nothing(data, monkeypatch):
    """Where the pinned historical reader cannot load (Windows: no fcntl) it reads nothing and writes nothing."""
    _save(data, _v3(), et(*MON, 9))
    before = {p.relative_to(data).as_posix(): p.read_bytes() for p in sorted(data.rglob("*")) if p.is_file()}
    with pytest.raises(ModuleNotFoundError) as exc:
        _legacy_controls(monkeypatch, *LEGACY_V2)
    assert exc.value.name == "fcntl"
    assert {p.relative_to(data).as_posix(): p.read_bytes() for p in sorted(data.rglob("*")) if p.is_file()} == before
