"""S18 Max support FR01/FR08 — temporary bounded support budget (``ruby/support_budget.py``) and the backward-compatible
``ruby-controls/v2`` contract (``docs/design/controls-contract-v2.md``; v1 stays frozen and byte-identical).

Policy under test (staged recommendation, never a live default):
- a saved level (``close`` included) never raises caps; only an explicit, previewed (digest-bound) ``support_boost``
  ``{level: max, set_at, expires_at}`` does, 15 min - 8 h, same local day, never past 22:00 local;
- while active: counted texts 16 weekday / 8 weekend / 4 per rolling hour, 20 min gap between unsolicited texts;
  hard ceiling 18 / 9 / 4 / >= 20 asserted at import; expiry (clock), STOP after it was set, or a v1 save restore it;
- every counted kind (unsolicited, reset, checkin, conversation) shares one aggregate budget on every channel; agreed
  kinds skip only the unsolicited gap; sub-limits reset 2/day >= 3 h apart, checkin 4/day, conversation 3/h 8/day and
  only <= 20 min after the user's bound reply; support kinds also refuse quiet hours (22:30-08:00) and HOLD;
- nothing else changes: interrupt ramp + spacing, checks cadence, quiet hours, DND, busy, HOLD/STOP, grants, action
  levels, sources.
Invented data only.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import threading
import types
from datetime import datetime, timedelta

import pytest

from conftest import REPO, et
from ruby import caps, controls, store

MON = (2026, 11, 23)
SAT = (2026, 11, 28)

# Historical reader: ``ruby/controls.py`` exactly as released before ``ruby-controls/v2`` existed (a v1-only runtime),
# kept byte-for-byte under ``tests/fixtures/legacy/`` and pinned by SHA-256 so it cannot drift.
LEGACY = REPO / "tests" / "fixtures" / "legacy"
LEGACY_V1 = ("controls_v1.py", "7bbe0d1a44db44c34bfdd6dbe0da419a4c97ef4aec914e6540b8ccac423c37b2")

# The pinned historical reader imports ``fcntl`` at module level and opens files with ``os.O_NOFOLLOW``; that release
# could never load on Windows, so no older Windows runtime exists to roll back to. Where it cannot load, the rollback
# read is not run and the refusal to load is asserted instead (pinned bytes, ModuleNotFoundError, nothing written).
LEGACY_LOADABLE = importlib.util.find_spec("fcntl") is not None and hasattr(os, "O_NOFOLLOW")
LEGACY_POSIX_ONLY = "pinned historical controls.py imports fcntl and uses os.O_NOFOLLOW; it never ran on this platform"


def _legacy_controls(monkeypatch, name, sha256):
    """Exec a pinned historical ``ruby/controls.py`` as an isolated ``ruby._legacy_*`` module (only for this test;
    its relative imports resolve against the current ``ruby`` package)."""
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


def _boost(set_at, hours=4, level="max"):
    return {"level": level, "set_at": set_at.isoformat(timespec="seconds"),
            "expires_at": (set_at + timedelta(hours=hours)).isoformat(timespec="seconds")}


def _v2(boost=None, level="close", **over):
    s = {"schema": "ruby-controls/v2", "profile": "ruby",
         "support": {"preset": level, "checks": level, "nudges": level}, "support_boost": boost}
    s.update(over)
    return s


def _v1(level="close", **over):
    s = {"schema": "ruby-controls/v1", "profile": "ruby", "support": {"preset": level, "checks": level, "nudges": level}}
    s.update(over)
    return s


def _save(data, settings, now, preview=True):
    dg = controls.preview(data, settings)["digest"] if preview else None
    return controls.save(data, settings, base_revision=controls.read_revision(data), now=now, digest=dg)


def _claim(conn, at, kind="offer", surface="interrupt", **kw):
    return caps.global_claim(conn, at, surface=surface, kind=kind, **kw)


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


# ---------- policy constants, ceilings, contract ----------

def test_policy_numbers_and_hard_ceiling():
    from ruby import support_budget as sb
    assert sb.LEVEL == "max"
    assert sb.NUDGES == {"weekday": 16, "weekend": 8, "hour": 4, "gap_min": 20}
    assert sb.HARD_CEILING == {"weekday": 18, "weekend": 9, "per_hour": 4, "min_gap_min": 20}
    assert sb.DAYPLAN == {"weekday": 14, "weekend": 6, "per_hour": 3, "min_spacing_min": 20}
    assert sb.KIND_LIMITS == {"reset": {"day": 2, "min_gap_min": 180}, "checkin": {"day": 4},
                              "conversation": {"day": 8, "hour": 3, "window_min": 20}}
    assert (sb.MIN_DURATION, sb.MAX_DURATION, sb.QUIET_START) == (timedelta(minutes=15), timedelta(hours=8), "22:00")
    for lv in list(controls.NUDGES.values()) + [sb.NUDGES]:
        assert lv["weekday"] <= sb.HARD_CEILING["weekday"] and lv["weekend"] <= sb.HARD_CEILING["weekend"]
        assert lv["hour"] <= sb.HARD_CEILING["per_hour"] and lv["gap_min"] >= sb.HARD_CEILING["min_gap_min"]
    for k, v in sb.KIND_LIMITS.items():
        assert v["day"] <= sb.HARD_CEILING["weekday"], k
    # no unbounded value anywhere in the policy
    assert all(isinstance(v, int) and 0 < v < 1000 for d in sb.KIND_LIMITS.values() for v in d.values())


def test_saved_levels_and_installed_numbers_are_unchanged():
    from ruby.dayplan import cadence
    assert controls.NUDGES["close"] == {"weekday": 12, "weekend": 6, "hour": 3, "gap_min": 30}  # close never raised
    assert controls.NUDGES["current"] == controls.NUDGES["close"] == controls.NUDGES["active"]
    assert caps.GLOBAL == {"weekday": 12, "weekend": 6, "per_hour": 3}
    assert caps.RAMP_CAPS == {"week1": {"weekday": 4, "evening": 1, "weekend": 2},
                              "ceiling": {"weekday": 10, "evening": 2, "weekend": 5}}
    assert caps.MIN_SPACING == timedelta(minutes=30)
    assert cadence.DEFAULT_CAPS["weekday"] == 10 and cadence.LIMITS["weekday"] == (0, 10)


def test_contract_v2_is_pinned_and_v1_stays_byte_identical():
    v1 = (REPO / "docs" / "design" / "controls-contract-v1.md").read_bytes()
    v2 = (REPO / "docs" / "design" / "controls-contract-v2.md").read_bytes()
    assert hashlib.sha256(v1).hexdigest() == controls.CONTRACT_SHA256 == \
        "7dba94251eb79c33b64de85c9c7dba54f56924c51529f4368aee613f52fe17e1"
    assert hashlib.sha256(v2).hexdigest() == controls.CONTRACT_V2_SHA256
    assert controls.SCHEMA == "ruby-controls/v1" and controls.SCHEMA_V2 == "ruby-controls/v2"
    text = v2.decode()
    for needle in ("16", "18", "22:00", "8 h", "support_boost", "ruby-controls-behavior/v1", "unknown"):
        assert needle in text, needle


# ---------- validation ----------

@pytest.mark.parametrize("boost,code", [
    ({"level": "turbo", "set_at": "2026-11-23T10:00:00-05:00", "expires_at": "2026-11-23T12:00:00-05:00"},
     "invalid:support_boost"),
    ({"level": "max", "set_at": "2026-11-23T10:00:00-05:00", "expires_at": "2026-11-23T10:10:00-05:00"},
     "invalid:support_boost"),                                                     # < 15 min
    ({"level": "max", "set_at": "2026-11-23T10:00:00-05:00", "expires_at": "2026-11-23T18:01:00-05:00"},
     "invalid:support_boost"),                                                     # > 8 h
    ({"level": "max", "set_at": "2026-11-23T15:00:00-05:00", "expires_at": "2026-11-23T22:30:00-05:00"},
     "invalid:support_boost"),                                                     # past 22:00 local
    ({"level": "max", "set_at": "2026-11-23T21:00:00-05:00", "expires_at": "2026-11-24T01:00:00-05:00"},
     "invalid:support_boost"),                                                     # crosses midnight
    ({"level": "max", "set_at": "2026-11-23T10:00:00", "expires_at": "2026-11-23T12:00:00"}, "invalid:support_boost"),
    ({"level": "max", "set_at": "2026-11-23T10:00:00-05:00"}, "invalid:support_boost"),
    ({"level": "max", "set_at": "2026-11-23T10:00:00-05:00", "expires_at": "2026-11-23T12:00:00-05:00",
      "caps": {"weekday": 50}}, "invalid:support_boost"),
    ("max", "invalid:support_boost"),
])
def test_boost_validation_fixed_codes(boost, code):
    with pytest.raises(controls.ControlsError) as e:
        controls.validate(_v2(boost), profile="ruby")
    assert e.value.code == code


def test_v1_schema_cannot_carry_a_boost_and_v4_is_refused():
    with pytest.raises(controls.ControlsError) as e:
        controls.validate({**_v1(), "support_boost": _boost(et(*MON, 10))}, profile="ruby")
    assert e.value.code == "unknown_field"
    with pytest.raises(controls.ControlsError) as e:   # v3 (daily Max hours, 2026-12-04) exists; v4 does not
        controls.validate({**_v1(), "schema": "ruby-controls/v9"}, profile="ruby")
    assert e.value.code == "invalid:schema"


def test_boost_and_override_together_refused():
    now = et(*MON, 10)
    ovr = {"level": "quiet", "set_at": now.isoformat(), "expires_at": (now + timedelta(hours=1)).isoformat()}
    with pytest.raises(controls.ControlsError) as e:
        controls.validate(_v2(_boost(now), override=ovr), profile="ruby")
    assert e.value.code == "invalid:support_boost"


# ---------- explicit preview / commit; existing users never silently raised ----------

def test_existing_v1_close_user_keeps_installed_caps_and_digest(data, conn):
    now = et(*MON, 9)
    saved = controls.save(data, _v1("close"), base_revision=0, now=now)
    old = json.dumps({k: controls.validate(_v1("close"), profile="ruby")[k]
                      for k in ("schema", "profile", "support", "override", "dnd", "busy_suppression",
                                "follow_through")}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    assert saved["digest"] == hashlib.sha256(old.encode()).hexdigest()           # v1 digest formula unchanged
    eff = controls.effective(data, now)
    assert eff.nudges == controls.NUDGES["close"] and not eff.boost_active and eff.boost_state == "none"
    u = caps.global_used(conn, now)
    assert (u["day_cap"], u["hour_cap"]) == (12, 3)
    controls.acknowledge(data, eff, now=now, tick_id="t1")
    ack = json.loads((data / "controls" / "effective.json").read_text())
    assert "support_budget" not in ack["applied"]                                 # v1 ack bytes unchanged
    st = controls.status(data, now)
    assert st["settings"]["schema"] == "ruby-controls/v1" and "support_boost" not in st["settings"]
    assert st["support_budget"]["saved"] is None and st["support_budget"]["state"] == "none"
    assert st["support_budget"]["effective"]["nudges"] == controls.NUDGES["close"]


def test_v2_without_boost_is_not_raised(data, conn):
    now = et(*MON, 9)
    _save(data, _v2(None, "close"), now)
    assert caps.global_used(conn, now)["day_cap"] == 12
    assert controls.effective(data, now).nudges == controls.NUDGES["close"]


def test_boost_requires_preview_digest(data):
    now = et(*MON, 9)
    s = _v2(_boost(now))
    with pytest.raises(controls.ControlsError) as e:
        controls.save(data, s, base_revision=0, now=now)
    assert e.value.code == "digest_required"
    assert not (data / "controls" / "settings.json").exists()


def test_preview_shows_values_expiry_restore_and_no_permission_change(data):
    now = et(*MON, 9)
    s = _v2(_boost(now, hours=3), "balanced")
    pv = controls.preview(data, s)
    assert not (data / "controls").exists()                                       # preview writes nothing
    sb = pv["effects"]["support_budget"]
    assert sb["level"] == "max" and sb["nudges"] == {"weekday": 16, "weekend": 8, "hour": 4, "gap_min": 20}
    assert sb["expires_at"] == (now + timedelta(hours=3)).isoformat(timespec="seconds")
    assert sb["restores_to"] == {"nudges_level": "balanced", "nudges": controls.NUDGES["balanced"]}
    assert sb["hard_ceiling"] == {"weekday": 18, "weekend": 9, "per_hour": 4, "min_gap_min": 20}
    assert sb["permissions_change"] is False and sb["quiet_override"] is False and sb["checks_change"] is False
    assert pv["effects"]["permissions_change"] is False
    assert pv["effects"]["checks"] == controls.CHECKS["balanced"]                 # cadence untouched by the boost


def test_v1_preview_effects_are_unchanged(data):
    pv = controls.preview(data, _v1("quiet"))
    assert set(pv["effects"]) == {"checks", "nudges", "checks_level", "nudges_level", "follow_through", "dnd",
                                  "busy_suppression", "override", "permissions_change"}


@pytest.mark.parametrize("set_off,hours,code", [
    (timedelta(minutes=10), 2, "invalid:support_boost"),        # set_at in the future beyond skew
    (-timedelta(hours=3), 2, "invalid:support_boost"),          # already expired
])
def test_save_clock_checks(data, set_off, hours, code):
    now = et(*MON, 12)
    s = _v2(_boost(now + set_off, hours=hours))
    dg = controls.preview(data, s)["digest"]
    with pytest.raises(controls.ControlsError) as e:
        controls.save(data, s, base_revision=0, now=now, digest=dg)
    assert e.value.code == code


# ---------- effective, expiry, restore ----------

def test_boost_raises_then_expiry_restores_by_clock(data, conn):
    now = et(*MON, 9)
    _save(data, _v2(_boost(now, hours=2), "balanced"), now)
    eff = controls.effective(data, now + timedelta(minutes=30))
    assert eff.boost_active and eff.boost_state == "active" and eff.nudges == {"weekday": 16, "weekend": 8,
                                                                               "hour": 4, "gap_min": 20}
    assert eff.checks == controls.CHECKS["balanced"]
    u = caps.global_used(conn, now + timedelta(minutes=30))
    assert (u["day_cap"], u["hour_cap"]) == (16, 4)
    after = now + timedelta(hours=2)
    eff2 = controls.effective(data, after)
    assert not eff2.boost_active and eff2.boost_state == "expired" and eff2.nudges == controls.NUDGES["balanced"]
    assert (caps.global_used(conn, after)["day_cap"], caps.global_used(conn, after)["hour_cap"]) == (8, 2)
    st = controls.status(data, after)
    sb = st["support_budget"]
    assert sb["state"] == "expired" and sb["restored_at"] == (now + timedelta(hours=2)).isoformat(timespec="seconds")
    assert sb["effective"]["nudges"] == controls.NUDGES["balanced"] and sb["saved"]["level"] == "max"
    assert st["counters"]["day_cap"] == 8


def test_tick_cached_effective_expires_mid_tick(data, conn):
    now = et(*MON, 9)
    _save(data, _v2(_boost(now, hours=1), "balanced"), now)
    controls.begin_tick(data, now + timedelta(minutes=59), "t1")
    try:
        assert caps.global_used(conn, now + timedelta(minutes=59))["day_cap"] == 16
        assert caps.global_used(conn, now + timedelta(minutes=61))["day_cap"] == 8
    finally:
        controls.end_tick()


def test_ack_reports_boost_applied(data):
    now = et(*MON, 9)
    saved = _save(data, _v2(_boost(now), "close"), now)
    eff = controls.effective(data, now)
    controls.acknowledge(data, eff, now=now, tick_id="t1")
    ack = json.loads((data / "controls" / "effective.json").read_text())
    assert ack["settings_digest"] == saved["digest"] and ack["applied"]["nudges"]["weekday"] == 16
    assert ack["applied"]["support_budget"] == {"state": "active", "level": "max",
                                                "expires_at": _boost(now)["expires_at"]}


def test_v1_save_over_boost_restores(data, conn):
    """An older (v1) Controls client cannot see the boost; its save drops it, which only lowers caps."""
    now = et(*MON, 9)
    _save(data, _v2(_boost(now), "close"), now)
    assert caps.global_used(conn, now)["day_cap"] == 16
    controls.save(data, _v1("close"), base_revision=1, now=now + timedelta(minutes=5), allow_downgrade=True)
    assert caps.global_used(conn, now + timedelta(minutes=6))["day_cap"] == 12
    assert controls.status(data, now + timedelta(minutes=6))["support_budget"]["state"] == "none"


@pytest.mark.skipif(not LEGACY_LOADABLE, reason=LEGACY_POSIX_ONLY)
def test_old_runtime_reading_a_v2_file_fails_closed_to_current(data, monkeypatch):
    """Rollback: a v1-only Ruby treats a v2 file as invalid -> current behaviour (never more permissive)."""
    now = et(*MON, 9)
    _save(data, _v2(_boost(now), "quiet"), now)
    raw = json.loads((data / "controls" / "settings.json").read_text())
    assert raw["schema"] == "ruby-controls/v2" and raw["support_boost"]["level"] == "max"
    old = _legacy_controls(monkeypatch, *LEGACY_V1)
    eff = old.effective(data, now + timedelta(minutes=5))
    assert eff.source_state == "invalid" and eff.code in ("unknown_field", "invalid:schema")
    assert eff.nudges == old.NUDGES["current"] == {"weekday": 12, "weekend": 6, "hour": 3, "gap_min": 30}


@pytest.mark.skipif(LEGACY_LOADABLE, reason="the rollback read itself runs on this platform")
def test_old_runtime_cannot_load_where_it_never_ran_and_writes_nothing(data, monkeypatch):
    """Where the pinned historical reader cannot load (Windows: no fcntl) it reads nothing and writes nothing."""
    now = et(*MON, 9)
    _save(data, _v2(_boost(now), "quiet"), now)
    before = {p.relative_to(data).as_posix(): p.read_bytes() for p in sorted(data.rglob("*")) if p.is_file()}
    with pytest.raises(ModuleNotFoundError) as exc:
        _legacy_controls(monkeypatch, *LEGACY_V1)
    assert exc.value.name == "fcntl"
    assert {p.relative_to(data).as_posix(): p.read_bytes() for p in sorted(data.rglob("*")) if p.is_file()} == before


# ---------- STOP / HOLD precedence ----------

def test_hold_suspends_boost_and_refuses_support_kinds(data, conn):
    now = et(*MON, 9)
    _save(data, _v2(_boost(now), "close"), now)
    controls.control(data, "pause_1h", now=now + timedelta(minutes=5))
    t = now + timedelta(minutes=10)
    eff = controls.effective(data, t)
    assert eff.boost_state == "held" and not eff.boost_active
    for kind in ("reset", "checkin"):
        assert _claim(conn, t, kind, "support") == "held"
    assert _claim(conn, t, "conversation", "support", reply_at=t - timedelta(minutes=1)) == "held"
    assert controls.status(data, t)["support_budget"]["state"] == "held"
    controls.control(data, "resume", now=t)
    assert controls.effective(data, t + timedelta(minutes=1)).boost_active        # resume: boost still in window


def test_stop_after_boost_voids_it_for_good(data, conn):
    now = et(*MON, 9)
    _save(data, _v2(_boost(now, hours=6), "close"), now)
    controls.control(data, "stop_today", now=now + timedelta(minutes=5))
    controls.control(data, "resume", now=now + timedelta(minutes=6))
    t = now + timedelta(hours=1)
    eff = controls.effective(data, t)
    assert eff.boost_state == "stopped" and not eff.boost_active and eff.nudges == controls.NUDGES["close"]
    assert caps.global_used(conn, t)["day_cap"] == 12
    assert controls.status(data, t)["support_budget"]["restored_at"] is not None


def test_operator_hold_is_never_lifted_by_boost(data, conn):
    (data / "HOLD").write_text("operator\n")
    now = et(*MON, 9)
    _save(data, _v2(_boost(now), "close"), now)
    assert controls.effective(data, now).boost_state == "held"
    assert _claim(conn, now, "checkin", "support") == "held"
    assert (data / "HOLD").read_text() == "operator\n"


# ---------- quiet / DND / busy never overridden ----------

def test_support_kinds_refuse_quiet_hours_even_with_boost_saved(data, conn):
    now = et(*MON, 14)
    _save(data, _v2(_boost(now, hours=8), "close"), now)       # 14:00-22:00
    assert _claim(conn, et(*MON, 22, 30), "checkin", "support") == "quiet"
    assert _claim(conn, et(*MON, 23, 0), "reset", "support") in ("quiet", "controls_off_hours")   # v4 send floor
    assert _claim(conn, et(2026, 11, 24, 7, 59), "checkin", "support") in ("quiet", "controls_off_hours")
    assert _claim(conn, et(2026, 11, 24, 8, 0), "checkin", "support") is None
    assert controls.effective(data, et(*MON, 22, 0)).boost_state == "expired"


def test_dnd_and_busy_still_block_under_boost(data, conn):
    now = et(*MON, 9)
    _save(data, _v2(_boost(now), "close", busy_suppression=True,
                    dnd={"enabled": True, "timezone": "America/New_York",
                         "weekday": {"start": "11:00", "end": "12:00"}, "weekend": None}), now)
    assert _claim(conn, et(*MON, 11, 15), "checkin", "support") == "controls_dnd"
    controls.begin_tick(data, et(*MON, 10), "t1")
    try:
        controls.note_busy(data, et(*MON, 10, 30), et(*MON, 10))
        assert _claim(conn, et(*MON, 10, 5), "checkin", "support") == "controls_busy"
        assert _claim(conn, et(*MON, 10, 5), "offer") == "controls_busy"
    finally:
        controls.end_tick()


def test_cadence_quiet_and_tightened_caps_survive_boost():
    from ruby import support_budget as sb
    from ruby.dayplan import cadence
    base = dict(cadence.DEFAULT_CAPS)
    assert cadence.with_support_budget(base, False) == base
    up = cadence.with_support_budget(base, True)
    assert (up["weekday"], up["weekend"], up["per_hour"], up["min_spacing_min"]) == (14, 6, 3, 20)
    assert (up["quiet_start"], up["quiet_end"]) == ("22:30", "08:00")
    tight = {**base, "weekday": 5, "per_hour": 1, "min_spacing_min": 45}
    kept = cadence.with_support_budget(tight, True)
    assert (kept["weekday"], kept["per_hour"], kept["min_spacing_min"], kept["weekend"]) == (5, 1, 45, 6)
    assert cadence.check(et(*MON, 22, 45), pings=[], caps=up, busy_now=False) == "quiet"
    assert cadence.check(et(*MON, 12), pings=[], caps=up, busy_now=True) == "busy"
    assert all(up[k] <= sb.DAYPLAN[k] for k in ("weekday", "weekend", "per_hour"))


# ---------- aggregate accounting: every kind, every channel, no unbounded exemption ----------

def test_aggregate_day_cap_includes_checkin_conversation_and_unsolicited(data, conn):
    now = et(*MON, 8)
    _save(data, _v2(_boost(now, hours=8), "close"), now)
    t = et(*MON, 8, 0)
    sent = []
    plan = (["checkin", "offer", "reset", "conversation"] * 10)
    for i, kind in enumerate(plan):
        at = t + timedelta(minutes=11 * i)
        kw = {"reply_at": at - timedelta(minutes=1)} if kind == "conversation" else {}
        if _claim(conn, at, kind, "support" if kind != "offer" else "interrupt", **kw) is None:
            sent.append((at, kind))
    counted = conn.execute("SELECT count(*) FROM send_ledger WHERE counted = 1").fetchone()[0]
    assert counted == len(sent) <= 16
    times = [a for a, _ in sent]
    for a in times:
        assert sum(1 for b in times if a - timedelta(hours=1) < b <= a) <= 4


def test_agreed_kinds_skip_only_the_unsolicited_gap(data, conn):
    now = et(*MON, 9)
    _save(data, _v2(_boost(now), "close"), now)
    assert _claim(conn, now, "offer") is None
    assert _claim(conn, now + timedelta(minutes=5), "offer") == "controls_gap"               # 20-min gap
    assert _claim(conn, now + timedelta(minutes=5), "reset", "support") == "controls_gap"    # reset is unsolicited
    assert _claim(conn, now + timedelta(minutes=6), "checkin", "support") is None
    assert _claim(conn, now + timedelta(minutes=7), "conversation", "support",
                  reply_at=now + timedelta(minutes=6)) is None
    assert _claim(conn, now + timedelta(minutes=30), "offer") is None      # 23 min after the last text; 4th in the hour
    assert _claim(conn, now + timedelta(minutes=55), "checkin", "support") == "global_hour_cap"


def test_kind_sub_limits(data, conn):
    now = et(*MON, 8)
    _save(data, _v2(_boost(now, hours=8), "close"), now)
    assert _claim(conn, et(*MON, 8), "reset", "support") is None
    assert _claim(conn, et(*MON, 10, 30), "reset", "support") == "reset_gap"
    assert _claim(conn, et(*MON, 11), "reset", "support") is None
    assert _claim(conn, et(*MON, 15), "reset", "support") == "reset_day_cap"
    for i, h in enumerate((12, 13, 14, 15)):
        assert _claim(conn, et(*MON, h), "checkin", "support") is None, h
    assert _claim(conn, et(*MON, 16), "checkin", "support") == "checkin_day_cap"


def test_conversation_needs_a_fresh_bound_reply_and_is_bounded(data, conn):
    now = et(*MON, 8)
    _save(data, _v2(_boost(now, hours=8), "close"), now)
    t = et(*MON, 9)
    assert _claim(conn, t, "conversation", "support") == "conversation_window"
    assert _claim(conn, t, "conversation", "support", reply_at=t - timedelta(minutes=21)) == "conversation_window"
    assert _claim(conn, t, "conversation", "support", reply_at=t + timedelta(minutes=1)) == "conversation_window"
    assert _claim(conn, t, "conversation", "support", reply_at=(t - timedelta(minutes=1)).replace(tzinfo=None)) \
        == "conversation_window"
    for i in range(3):
        at = t + timedelta(minutes=i)
        assert _claim(conn, at, "conversation", "support", reply_at=at) is None, i
    at = t + timedelta(minutes=4)
    assert _claim(conn, at, "conversation", "support", reply_at=at) == "conversation_hour_cap"
    n = 3
    for h in range(10, 16):
        at = et(*MON, h)
        if _claim(conn, at, "conversation", "support", reply_at=at) is None:
            n += 1
    assert n == 8
    at = et(*MON, 17)
    assert _claim(conn, at, "conversation", "support", reply_at=at) == "conversation_day_cap"


def test_support_kinds_are_never_reserved_and_count_without_boost(data, conn):
    t = et(*MON, 9)
    assert _claim(conn, t, "checkin", "support") is None
    assert conn.execute("SELECT counted FROM send_ledger").fetchone()[0] == 1
    assert caps.global_used(conn, t)["day_cap"] == 12                               # no settings: installed caps
    assert caps.global_used(conn, t)["support"] == {"reset": 0, "checkin": 1, "conversation": 0}


def test_cross_channel_one_shared_budget(data, conn):
    t = et(*MON, 9)
    assert _claim(conn, t, "offer", channel="telegram") is None
    assert _claim(conn, t + timedelta(minutes=1), "checkin", "support", channel="imessage") is None
    assert _claim(conn, t + timedelta(minutes=2), "checkin", "support", channel="telegram") is None
    assert _claim(conn, t + timedelta(minutes=3), "checkin", "support", channel="imessage") == "global_hour_cap"
    assert _claim(conn, t + timedelta(minutes=3), "offer", channel="sms") == "unknown_channel"
    assert conn.execute("SELECT count(*) FROM send_ledger").fetchone()[0] == 3


def test_weekend_boost_caps(data, conn):
    now = et(*SAT, 9)
    _save(data, _v2(_boost(now), "close"), now)
    assert caps.global_used(conn, now)["day_cap"] == 8


# ---------- concurrency ----------

def test_concurrent_boost_saves_one_winner(data):
    now = et(*MON, 9)
    results = []
    docs = [_v2(_boost(now, hours=h), "close") for h in (1, 2, 3, 4)]
    digests = [controls.preview(data, d)["digest"] for d in docs]

    def go(i):
        try:
            results.append(controls.save(data, docs[i], base_revision=0, now=now, digest=digests[i])["revision"])
        except controls.ControlsError as exc:
            results.append(exc.code)
    ts = [threading.Thread(target=go, args=(i,)) for i in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(map(str, results)) == ["1", "stale_revision", "stale_revision", "stale_revision"]


def test_concurrent_claims_never_exceed_the_cap(data):
    now = et(*MON, 8)
    _save(data, _v2(_boost(now, hours=8), "close"), now)
    store.open_store(data).close()                     # schema exists before the race
    t = et(*MON, 9)
    results = []
    barrier = threading.Barrier(8)

    def go(kind):
        c = store.open_store(data)
        try:
            barrier.wait()
            results.append(_claim(c, t, kind, "support" if kind != "offer" else "interrupt"))
        finally:
            c.close()
    kinds = ["checkin"] * 6 + ["reset"] * 2
    ts = [threading.Thread(target=go, args=(k,)) for k in kinds]
    [x.start() for x in ts]
    [x.join() for x in ts]
    c = store.open_store(data)
    try:
        rows = c.execute("SELECT kind FROM send_ledger WHERE counted = 1").fetchall()
    finally:
        c.close()
    assert len(results) == 8 and all(r is None or isinstance(r, str) for r in results)
    assert 1 <= len(rows) == results.count(None) <= 4
    assert sum(1 for r in rows if r[0] == "reset") <= 1


# ---------- permissions / authority unchanged ----------

def test_boost_changes_nothing_outside_controls(data):
    import interrupt_world as W
    W.setup(data, "off")
    before = {p: p.read_bytes() for p in data.rglob("*") if p.is_file()}
    st0 = controls.status(data, et(*MON, 9))
    now = et(*MON, 9)
    _save(data, _v2(_boost(now), "close"), now)
    after = {p: p.read_bytes() for p in data.rglob("*") if p.is_file() and "controls" not in p.parts}
    assert after == before
    st1 = controls.status(data, now + timedelta(minutes=1))
    assert st1["permissions"] == st0["permissions"]
    assert st1["support_budget"]["permissions_change"] is False


def test_interrupt_ramp_and_spacing_ignore_the_boost(data):
    from ruby.schedule import band_at
    now = et(*MON, 9)
    _save(data, _v2(_boost(now), "close"), now)
    band = band_at(now)
    assert caps.cap_for(band, "pilot", "week1") == 4 and caps.cap_for(band, "pilot", "ceiling") == 10
    assert caps.send_decision(now, band, 0, now - timedelta(minutes=25), "pilot", "ceiling", False) == \
        (False, "spacing")


# ---------- frozen optional behavior / suppression / next_checkin schema ----------

def test_status_behavior_absent_is_unknown(data):
    st = controls.status(data, et(*MON, 9))
    b = st["behavior"]
    assert b["schema"] == "ruby-controls-behavior/v1"
    assert b["next_checkin"] == {"state": "unknown", "at": None, "due_at": None, "kind": None}
    assert b["promises"] == {"state": "unknown", "open": None, "items": []}
    assert b["suppression"] == {"state": "unknown", "last": []}
    assert st["next_checkin"] is None and st["next_checkin_state"] == "unknown"


def test_status_behavior_from_provider_is_validated(data, monkeypatch):
    now = et(*MON, 17)
    good = {"next_checkin": {"state": "scheduled", "at": "2026-11-23T18:00:00-05:00",
                             "due_at": "2026-11-23T17:45:00-05:00", "kind": "checkin"},
            "promises": {"state": "ok", "open": 1, "items": [
                {"due_at": "2026-11-23T17:45:00-05:00", "will_send_at": "2026-11-23T18:00:00-05:00",
                 "kind": "checkin", "state": "agreed"}]},
            "suppression": {"state": "ok", "last": [{"at": "2026-11-23T14:00:00-05:00", "kind": "checkin",
                                                     "reason": "controls_busy"}]}}
    monkeypatch.setattr(controls, "behavior_provider", lambda: (lambda conn, data, now: good))
    st = controls.status(data, now)
    assert st["next_checkin"] == "2026-11-23T18:00:00-05:00" and st["next_checkin_state"] == "scheduled"
    assert st["behavior"]["promises"]["open"] == 1 and st["behavior"]["suppression"]["last"][0]["reason"] == \
        "controls_busy"
    none = {"next_checkin": {"state": "none", "at": None, "due_at": None, "kind": None}}
    monkeypatch.setattr(controls, "behavior_provider", lambda: (lambda conn, data, now: none))
    st = controls.status(data, now)
    assert st["next_checkin"] is None and st["next_checkin_state"] == "none"
    assert st["behavior"]["promises"]["state"] == "unknown"                       # absent section -> unknown


@pytest.mark.parametrize("bad", [
    {"next_checkin": {"state": "scheduled", "at": None, "due_at": None, "kind": "checkin"}},
    {"next_checkin": {"state": "scheduled", "at": "2026-11-23T18:00:00", "due_at": None, "kind": "checkin"}},
    {"next_checkin": {"state": "soon", "at": None, "due_at": None, "kind": None}},
    {"suppression": {"state": "ok", "last": [{"at": "2026-11-23T14:00:00-05:00", "kind": "checkin",
                                             "reason": "Renew synthetic permit was skipped"}]}},
    {"promises": {"state": "ok", "open": 1, "items": [{"due_at": "2026-11-23T17:45:00-05:00",
                                                     "will_send_at": None, "kind": "checkin", "state": "agreed",
                                                     "title": "Draft budget outline"}]}},
    {"promises": {"state": "ok", "open": -1, "items": []}},
    "not a dict",
])
def test_status_behavior_invalid_provider_output_is_unknown(data, monkeypatch, bad):
    monkeypatch.setattr(controls, "behavior_provider", lambda: (lambda conn, data, now: bad))
    st = controls.status(data, et(*MON, 17))
    blob = json.dumps(st)
    assert "Renew synthetic permit" not in blob and "Draft budget outline" not in blob   # no free text passes
    b = st["behavior"]
    assert st["next_checkin"] is None and st["next_checkin_state"] == "unknown" == b["next_checkin"]["state"]
    for sec in ("promises", "suppression"):
        assert b[sec]["state"] == "unknown", sec
        assert b[sec].get("items", b[sec].get("last")) == []


def test_status_behavior_provider_error_is_unknown(data, monkeypatch):
    def boom(conn, data, now):
        raise RuntimeError("/secret/path")
    monkeypatch.setattr(controls, "behavior_provider", lambda: boom)
    st = controls.status(data, et(*MON, 17))
    assert st["next_checkin_state"] == "unknown" and "/secret/path" not in json.dumps(st)
    assert st["behavior"]["code"] == "provider_error"


# ---------- CLI (ruby_controls.py) ----------

def _cli(home, cmd, payload=None, now="2026-11-23T10:00:00-05:00"):
    env = {"PATH": "/usr/bin:/bin", "HERMES_HOME": str(home), "RUBY_NOW": now}
    p = subprocess.run([sys.executable, "-I", "-B", str(REPO / "ruby_controls.py"), cmd],
                       input=json.dumps(payload or {}), capture_output=True, text=True, env=env, timeout=30)
    assert p.returncode == 0 and p.stderr == "", p.stderr
    return json.loads(p.stdout)


def test_cli_describe_v1_default_unchanged_and_v2_on_request(tmp_path):
    home = tmp_path / "profiles" / "ruby"
    (home / "workspace").mkdir(parents=True)
    d1 = _cli(home, "describe")
    assert d1["schema"] == "ruby-controls/v1" and d1["contract_sha256"] == controls.CONTRACT_SHA256
    assert "support_budget" not in d1
    d2 = _cli(home, "describe", {"contract": "ruby-controls/v2"})
    assert d2["schema"] == "ruby-controls/v2" and d2["contract_sha256"] == controls.CONTRACT_V2_SHA256
    assert d2["support_budget"]["nudges"] == {"weekday": 16, "weekend": 8, "hour": 4, "gap_min": 20}
    assert d2["support_budget"]["hard_ceiling"]["weekday"] == 18
    assert d2["support_budget"]["duration_minutes"] == {"min": 15, "max": 480}
    assert _cli(home, "describe", {"contract": "ruby-controls/v9"}) == {"ok": False, "code": "unknown_contract"}


def test_cli_boost_preview_commit_status(tmp_path):
    home = tmp_path / "profiles" / "ruby"
    (home / "workspace").mkdir(parents=True)
    now = et(*MON, 10)
    s = _v2(_boost(now, hours=2), "balanced")
    pv = _cli(home, "preview", {"settings": s})
    assert pv["ok"] and pv["effects"]["support_budget"]["nudges"]["weekday"] == 16
    assert _cli(home, "save", {"settings": s, "base_revision": 0}) == {"ok": False, "code": "digest_required"}
    sv = _cli(home, "save", {"settings": s, "base_revision": 0, "digest": pv["digest"]})
    assert sv == {"ok": True, "revision": 1, "digest": pv["digest"]}
    st = _cli(home, "status", now="2026-11-23T10:30:00-05:00")
    assert st["support_budget"]["state"] == "active" and st["support_budget"]["expires_at"] == s["support_boost"][
        "expires_at"]
    assert st["counters"]["day_cap"] == 16 and st["next_checkin_state"] == "unknown"
    st2 = _cli(home, "status", now="2026-11-23T12:00:00-05:00")
    assert st2["support_budget"]["state"] == "expired" and st2["counters"]["day_cap"] == 8
