"""Ruby Controls v0.1 (contract docs/design/controls-contract-v1.md): settings authority, CAS, profile binding,
fail-closed parsing, DND / override time rules, envelope. Invented data only."""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from conftest import REPO, et
from ruby import caps, controls

CONTRACT_SHA256 = "PINNED_BELOW"


def _home(tmp_path, name="ruby"):
    home = tmp_path / "profiles" / name
    data = home / "workspace"
    data.mkdir(parents=True)
    return data


def _settings(**over):
    s = {"schema": controls.SCHEMA, "profile": "ruby",
         "support": {"preset": "balanced", "checks": "balanced", "nudges": "balanced"}}
    s.update(over)
    return s


def test_contract_file_is_pinned():
    raw = (REPO / "docs" / "design" / "controls-contract-v1.md").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == controls.CONTRACT_SHA256


def test_levels_stay_inside_s17_envelope():
    for name, n in controls.NUDGES.items():
        assert n["weekday"] <= caps.GLOBAL["weekday"] and n["weekend"] <= caps.GLOBAL["weekend"]
        assert n["hour"] <= caps.GLOBAL["per_hour"] and n["gap_min"] >= 30, name
    for name, c in controls.CHECKS.items():
        for band, minutes in c.items():
            assert minutes % 30 == 0 and minutes >= 30, (name, band)  # on the */30 cron grid
    assert controls.NUDGES["current"] == {"weekday": 12, "weekend": 6, "hour": 3, "gap_min": 30}
    assert controls.CHECKS["current"] == {"weekday": 30, "evening": 60, "weekend": 90}
    assert caps.GLOBAL == {"weekday": 12, "weekend": 6, "per_hour": 3}       # never raised
    assert caps.RESERVED == {"brief": 1, "plan": 1, "digest": 1}               # reserved counting unchanged


def test_missing_settings_is_current_behaviour(tmp_path):
    data = _home(tmp_path)
    eff = controls.effective(data, et(2026, 11, 23, 10))
    assert eff.source_state == "absent" and eff.revision == 0
    assert eff.checks == controls.CHECKS["current"] and eff.nudges == controls.NUDGES["current"]
    assert eff.follow_through == controls.FOLLOW_DEFAULTS and not eff.dnd_enabled and not eff.busy_suppression
    assert eff.preferences_prompt() is None


@pytest.mark.parametrize("bad,code", [
    ({"schema": "ruby-controls/v9"}, "invalid:schema"),   # v2 (S18) and v3 (daily Max hours, 2026-12-04) are valid
    ({"surprise": 1}, "unknown_field"),
    ({"support": {"preset": "turbo", "checks": "quiet", "nudges": "quiet"}}, "invalid:support"),
    ({"support": {"preset": "quiet", "checks": "close", "nudges": "quiet"}}, "invalid:support"),
    ({"support": {"preset": "balanced", "checks": "balanced", "nudges": "balanced", "human": True}},
     "unknown_field"),
    ({"dnd": {"enabled": True, "timezone": "Mars/Base", "weekday": None, "weekend": None}}, "invalid:dnd"),
    ({"dnd": {"enabled": True, "timezone": "UTC", "weekday": {"start": "22:00", "end": "22:00"},
              "weekend": None}}, "invalid:dnd"),
    ({"dnd": {"enabled": True, "timezone": "UTC", "weekday": {"start": "25:00", "end": "07:00"},
              "weekend": None}}, "invalid:dnd"),
    ({"follow_through": {"tone": "shouty"}}, "invalid:follow_through"),
    ({"follow_through": {"one_thing": "yes"}}, "invalid:follow_through"),
    ({"busy_suppression": 1}, "invalid:busy_suppression"),
    ({"override": {"level": "close", "set_at": "2026-11-23T10:00:00-05:00",
                   "expires_at": "2026-11-25T10:00:00-05:00"}}, "invalid:override"),
    ({"override": {"level": "current", "set_at": "2026-11-23T10:00:00-05:00",
                   "expires_at": "2026-11-23T11:00:00-05:00"}}, "invalid:override"),
    ({"executor_level": "act"}, "unknown_field"),
    ({"caps": {"weekday": 50}}, "unknown_field"),
])
def test_validate_refuses_with_fixed_codes(bad, code):
    with pytest.raises(controls.ControlsError) as e:
        controls.validate(_settings(**bad), profile="ruby")
    assert e.value.code == code


def test_validate_refuses_wrong_profile():
    with pytest.raises(controls.ControlsError) as e:
        controls.validate(_settings(profile="assistant"), profile="ruby")
    assert e.value.code == "wrong_profile"


def test_save_cas_revision_and_atomic_file(tmp_path):
    data = _home(tmp_path)
    now = et(2026, 11, 23, 10)
    first = controls.save(data, _settings(), base_revision=0, now=now)
    assert first["revision"] == 1
    doc = json.loads((data / "controls" / "settings.json").read_text())
    assert doc["revision"] == 1 and doc["saved_via"] == "controls-ui" and doc["profile"] == "ruby"
    with pytest.raises(controls.ControlsError) as e:
        controls.save(data, _settings(), base_revision=0, now=now)   # stale (duplicate commit / second window)
    assert e.value.code == "stale_revision" and e.value.detail == {"current_revision": 1}
    second = controls.save(data, _settings(support={"preset": "quiet", "checks": "quiet", "nudges": "quiet"}),
                           base_revision=1, now=now)
    assert second["revision"] == 2
    assert not [p for p in (data / "controls").iterdir() if p.name.startswith(".settings")]  # no temp left


def test_save_digest_binding(tmp_path):
    data = _home(tmp_path)
    s = _settings()
    good = controls.preview(data, s)["digest"]
    with pytest.raises(controls.ControlsError) as e:
        controls.save(data, s, base_revision=0, now=et(2026, 11, 23, 10), digest="0" * 64)
    assert e.value.code == "digest_mismatch"
    assert controls.save(data, s, base_revision=0, now=et(2026, 11, 23, 10), digest=good)["digest"] == good


def test_concurrent_saves_one_winner(tmp_path):
    data = _home(tmp_path)
    results = []

    def go(level):
        try:
            results.append(controls.save(data, _settings(support={"preset": level, "checks": level, "nudges": level}),
                                         base_revision=0, now=et(2026, 11, 23, 10))["revision"])
        except controls.ControlsError as exc:
            results.append(exc.code)
    ts = [threading.Thread(target=go, args=(lv,)) for lv in ("quiet", "active", "close", "balanced")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(map(str, results)) == ["1", "stale_revision", "stale_revision", "stale_revision"]


def test_symlinked_controls_dir_or_file_refused(tmp_path):
    data = _home(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (data / "controls").symlink_to(elsewhere)
    with pytest.raises(controls.ControlsError) as e:
        controls.save(data, _settings(), base_revision=0, now=et(2026, 11, 23, 10))
    assert e.value.code == "unsafe_path"
    assert list(elsewhere.iterdir()) == []
    (data / "controls").unlink()
    (data / "controls").mkdir()
    target = tmp_path / "victim.json"
    target.write_text("{}")
    (data / "controls" / "settings.json").symlink_to(target)
    eff = controls.effective(data, et(2026, 11, 23, 10))
    assert eff.source_state == "invalid" and eff.code == "unsafe_path"
    with pytest.raises(controls.ControlsError):
        controls.save(data, _settings(), base_revision=0, now=et(2026, 11, 23, 10))
    assert target.read_text() == "{}"


def test_blank_malformed_oversized_fail_closed_to_current(tmp_path):
    data = _home(tmp_path)
    (data / "controls").mkdir()
    f = data / "controls" / "settings.json"
    for body, code in (("", "unreadable"), ("{not json", "unreadable"), ("[]", "invalid:schema"),
                       (json.dumps({**_settings(), "revision": 1, "x": "y" * 9000}), "too_large")):
        f.write_text(body)
        eff = controls.effective(data, et(2026, 11, 23, 10))
        assert eff.source_state == "invalid" and eff.code == code
        assert eff.nudges == controls.NUDGES["current"] and eff.checks == controls.CHECKS["current"]


def test_status_reports_raw_revision_for_invalid_file(tmp_path):
    """The UI needs the CAS base even when the stored file is invalid (to save a repair)."""
    data = _home(tmp_path)
    (data / "controls").mkdir()
    (data / "controls" / "settings.json").write_text('{"schema": "ruby-controls/v1", "revision": 4, "profile": "ruby", '
                                                     '"support": {"preset": "x"}}')
    st = controls.status(data, et(2026, 11, 23, 10))
    assert st["settings_state"] == "invalid" and st["settings"] is None and st["revision"] == 4
    assert controls.save(data, _settings(), base_revision=4, now=et(2026, 11, 23, 10))["revision"] == 5


def test_settings_for_other_profile_fail_closed(tmp_path):
    data = _home(tmp_path, name="ruby")
    (data / "controls").mkdir()
    doc = {**_settings(profile="assistant"), "revision": 1}
    (data / "controls" / "settings.json").write_text(json.dumps(doc))
    eff = controls.effective(data, et(2026, 11, 23, 10))
    assert eff.source_state == "invalid" and eff.code == "wrong_profile"
    assert eff.nudges == controls.NUDGES["current"]


def test_override_applies_then_expires_to_baseline(tmp_path):
    data = _home(tmp_path)
    now = et(2026, 11, 23, 10)
    s = _settings(override={"level": "quiet", "set_at": now.isoformat(),
                            "expires_at": (now + timedelta(hours=1)).isoformat()})
    controls.save(data, s, base_revision=0, now=now)
    during = controls.effective(data, now + timedelta(minutes=59))
    assert during.nudges == controls.NUDGES["quiet"] and during.override_active and not during.override_expired
    after = controls.effective(data, now + timedelta(hours=1))      # e.g. after an app restart: clock decides
    assert after.nudges == controls.NUDGES["balanced"] and not after.override_active and after.override_expired


ET = ZoneInfo("America/New_York")


@pytest.mark.parametrize("when,expected", [
    (datetime(2026, 11, 23, 21, 59, tzinfo=ET), False),   # Mon before window
    (datetime(2026, 11, 23, 22, 0, tzinfo=ET), True),     # Mon window start
    (datetime(2026, 11, 24, 6, 59, tzinfo=ET), True),     # crosses midnight into Tue
    (datetime(2026, 11, 24, 7, 0, tzinfo=ET), False),
    (datetime(2026, 11, 28, 2, 0, tzinfo=ET), True),      # Sat 02:00 belongs to Fri's (weekday) window
    (datetime(2026, 11, 28, 22, 30, tzinfo=ET), False),   # Sat evening: weekend window is 23:30-09:00
    (datetime(2026, 11, 28, 23, 45, tzinfo=ET), True),
    (datetime(2026, 11, 29, 7, 30, tzinfo=ET), True),     # Sun morning, from Sat's weekend window
    (datetime(2026, 11, 29, 8, 30, tzinfo=ET), False),    # weekend window ends 08:00
    (datetime(2026, 11, 30, 7, 30, tzinfo=ET), True),     # Mon 07:30 belongs to Sun's (weekend) window
    (datetime(2026, 11, 30, 7, 0, tzinfo=ET), True),
])
def test_dnd_cross_midnight_weekday_weekend(when, expected):
    dnd = {"enabled": True, "timezone": "America/New_York", "weekday": {"start": "22:00", "end": "07:00"},
           "weekend": {"start": "23:30", "end": "08:00"}}
    assert controls.in_dnd(dnd, when) is expected


def test_dnd_timezone_and_dst():
    dnd = {"enabled": True, "timezone": "Europe/London", "weekday": {"start": "09:00", "end": "10:00"},
           "weekend": None}
    assert controls.in_dnd(dnd, datetime(2026, 11, 23, 9, 30, tzinfo=timezone.utc))      # London = UTC in Nov
    assert not controls.in_dnd(dnd, datetime(2026, 7, 13, 9, 30, tzinfo=timezone.utc))   # BST: 10:30 local
    ny = {"enabled": True, "timezone": "America/New_York", "weekday": None,
          "weekend": {"start": "01:00", "end": "03:30"}}
    # 2026-11-01 is the US fall-back Sunday: 01:30 happens twice; both are inside the wall-clock window
    first = datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc)   # 01:30 EDT
    second = datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc)  # 01:30 EST
    assert controls.in_dnd(ny, first) and controls.in_dnd(ny, second)
    assert not controls.in_dnd({**ny, "enabled": False}, first)


def test_effective_dnd_can_only_restrict(tmp_path):
    data = _home(tmp_path)
    s = _settings(dnd={"enabled": True, "timezone": "America/New_York",
                       "weekday": {"start": "06:00", "end": "23:00"}, "weekend": None})
    controls.save(data, s, base_revision=0, now=et(2026, 11, 23, 10))
    eff = controls.effective(data, et(2026, 11, 23, 3))
    # overnight (no band) stays silent regardless of DND; DND never opens hours
    from ruby import schedule
    assert schedule.band_at(et(2026, 11, 23, 3)) is None
    assert eff.dnd_active is False  # 03:00 is outside the window, yet still no band: no send can happen


def test_preferences_prompt_only_when_changed(tmp_path):
    data = _home(tmp_path)
    s = _settings(follow_through={"tone": "gentle", "starting_help": True, "transition_reminders": False,
                                  "one_thing": True})
    controls.save(data, s, base_revision=0, now=et(2026, 11, 23, 10))
    text = controls.effective(data, et(2026, 11, 23, 10)).preferences_prompt()
    assert "gentle" in text and "start" in text.lower() and "one thing" in text.lower()
    assert "never" in text.lower()  # states that preferences are style, never permission


def test_acknowledge_records_exact_revision_and_digest(tmp_path):
    data = _home(tmp_path)
    now = et(2026, 11, 23, 10)
    saved = controls.save(data, _settings(), base_revision=0, now=now)
    eff = controls.effective(data, now)
    controls.acknowledge(data, eff, now=now, tick_id="t1")
    ack = json.loads((data / "controls" / "effective.json").read_text())
    assert ack["schema"] == controls.EFFECTIVE_SCHEMA and ack["profile"] == "ruby"
    assert ack["revision"] == saved["revision"] and ack["settings_digest"] == saved["digest"]
    assert ack["observed_at"] == now.isoformat(timespec="seconds") and ack["tick_id"] == "t1"
    assert ack["applied"]["nudges"] == controls.NUDGES["balanced"]


def test_status_pending_until_acknowledged(tmp_path):
    data = _home(tmp_path)
    now = et(2026, 11, 23, 10)
    controls.save(data, _settings(), base_revision=0, now=now)
    st = controls.status(data, now)
    assert st["pending"] is True and st["effective"] is None and st["revision"] == 1
    controls.acknowledge(data, controls.effective(data, now), now=now, tick_id="t1")
    st = controls.status(data, now + timedelta(minutes=1))
    assert st["pending"] is False and st["effective"]["revision"] == 1
    assert st["next_check"] is not None and st["counters"]["day_cap"] == 8


def test_next_check_respects_interval_dnd_and_hold(tmp_path):
    data = _home(tmp_path)
    now = et(2026, 11, 23, 10, 5)  # Monday
    s = _settings(support={"preset": "quiet", "checks": "quiet", "nudges": "quiet"},
                  dnd={"enabled": True, "timezone": "America/New_York",
                       "weekday": {"start": "11:00", "end": "12:00"}, "weekend": None})
    controls.save(data, s, base_revision=0, now=now)
    nxt = controls.next_check(data, now)
    # quiet weekday slots 08:00, 09:30, 11:00 (DND), 12:30 -> 12:30
    assert nxt == et(2026, 11, 23, 12, 30)
    controls.control(data, "pause_1h", now=now)
    assert controls.next_check(data, now) == et(2026, 11, 23, 12, 30)
    controls.control(data, "stop_today", now=now)
    assert controls.next_check(data, now) == et(2026, 11, 24, 8, 0)
