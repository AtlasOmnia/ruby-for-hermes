"""Phase 3 tests: opt-in adaptive goals, temporary routine exceptions, auto-expiry, undo, and prep spawning."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
import pytest

from ruby import adaptive_goals, adaptive_goals_mode, research_mode
import rubyctl

NOW = datetime(2026, 12, 30, 14, 0, tzinfo=timezone.utc)


def test_adaptive_goals_mode_defaults_and_fail_closed(tmp_path):
    assert adaptive_goals_mode.load(tmp_path) == {
        "mode": "off", "max_exception_days": 7,
        "allow_difficulty_step_down": "on", "spawn_prep_work": "off",
    }
    assert adaptive_goals_mode.save(tmp_path, "mode", "suggest")["mode"] == "suggest"
    assert adaptive_goals_mode.save(tmp_path, "max_exception_days", 5)["max_exception_days"] == 5
    assert adaptive_goals_mode.save(tmp_path, "allow_difficulty_step_down", "off")["allow_difficulty_step_down"] == "off"
    assert adaptive_goals_mode.save(tmp_path, "spawn_prep_work", "on")["spawn_prep_work"] == "on"

    with pytest.raises(ValueError):
        adaptive_goals_mode.save(tmp_path, "mode", "permanent_overwrite")
    with pytest.raises(ValueError):
        adaptive_goals_mode.save(tmp_path, "max_exception_days", 30)

    # Corrupt / symlink fails closed to mode="off"
    p = adaptive_goals_mode.path(tmp_path)
    p.write_text("{bad", encoding="utf-8")
    assert adaptive_goals_mode.load(tmp_path)["mode"] == "off"

    target = tmp_path / "other.json"
    target.write_text(json.dumps({"schema": adaptive_goals_mode.SCHEMA, "mode": "auto_adjust_temp"}))
    p.unlink()
    os.symlink(target, p)
    assert adaptive_goals_mode.load(tmp_path)["mode"] == "off"


def test_muse_style_overload_suggest_and_auto_expiry(tmp_path):
    # Off by default -> refuses
    r = adaptive_goals.evaluate_overload(
        tmp_path, goal_id=1, goal_title="Spanish practice", base_cadence="daily",
        signals={"user_overwhelmed": True}, now=NOW,
    )
    assert r == {"ok": False, "code": "adaptive_goals_off"}

    # Suggest mode proposes without activating
    adaptive_goals_mode.save(tmp_path, "mode", "suggest")
    adaptive_goals_mode.save(tmp_path, "max_exception_days", 4)
    prop = adaptive_goals.evaluate_overload(
        tmp_path, goal_id=1, goal_title="Spanish practice", base_cadence="daily",
        signals={"user_overwhelmed": True}, requested_days=10, now=NOW,
    )
    assert prop["ok"] is True
    assert prop["state"] == "proposed"
    assert prop["temp_cadence"] == "light_check_once"
    assert prop["restart_step"] and "5-minute restart step" in prop["restart_step"]
    # Requested 10 days capped strictly to max_exception_days=4 (inclusive: Dec 30, 31, Jan 1, Jan 2)
    assert prop["starts_on"] == "2026-12-30"
    assert prop["expires_on"] == "2027-01-02"
    assert adaptive_goals.active_exception(tmp_path, 1, now=NOW) is None

    # Approving activates the temporary exception
    app = adaptive_goals.approve(tmp_path, prop["adaptation_id"], now=NOW)
    assert app["ok"] is True and app["state"] == "active"
    cur = adaptive_goals.active_exception(tmp_path, 1, now=NOW + timedelta(days=2))
    assert cur is not None and cur["temp_cadence"] == "light_check_once"

    # After expires_on, exception auto-expires and base routine resumes automatically!
    later = NOW + timedelta(days=6)
    assert adaptive_goals.active_exception(tmp_path, 1, now=later) is None
    rows = adaptive_goals.list_adaptations(tmp_path)
    assert rows[0]["state"] == "expired"


def test_auto_adjust_temp_and_revert_undo(tmp_path):
    adaptive_goals_mode.save(tmp_path, "mode", "auto_adjust_temp")
    res = adaptive_goals.evaluate_overload(
        tmp_path, goal_id=2, goal_title="Gym", base_cadence="weekdays",
        signals={"missed_count": 3}, requested_days=5, now=NOW,
    )
    assert res["ok"] is True and res["state"] == "active" and res["temp_cadence"] == "twice_this_week"
    assert adaptive_goals.active_exception(tmp_path, 2, now=NOW) is not None

    # Immediate undo via revert()
    rev = adaptive_goals.revert(tmp_path, res["adaptation_id"], now=NOW)
    assert rev["ok"] is True and rev["state"] == "reverted"
    assert adaptive_goals.active_exception(tmp_path, 2, now=NOW) is None


def test_spawn_goal_prep_requires_both_opt_ins(tmp_path):
    adaptive_goals_mode.save(tmp_path, "mode", "suggest")
    # spawn_prep_work still off
    assert adaptive_goals.spawn_goal_prep(tmp_path, goal_id=1, topic="Compare Spanish tutors", now=NOW) == {
        "ok": False, "code": "spawn_prep_off"
    }
    adaptive_goals_mode.save(tmp_path, "spawn_prep_work", "on")
    # research_mode still off -> blocked by Phase 2 gate
    assert adaptive_goals.spawn_goal_prep(tmp_path, goal_id=1, topic="Compare Spanish tutors", now=NOW) == {
        "ok": False, "code": "research_off"
    }
    research_mode.save(tmp_path, "mode", "auto_prepare")
    queued = adaptive_goals.spawn_goal_prep(tmp_path, goal_id=1, topic="Compare Spanish tutors", now=NOW)
    assert queued["ok"] is True and queued["state"] == "queued"


def test_rubyctl_adaptive_goals_cli(tmp_path, capsys):
    assert rubyctl.adaptive_goals_cmd(["--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["adaptive_goals"]["mode"] == "off"

    assert rubyctl.adaptive_goals_cmd(["mode", "auto_adjust_temp", "--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["adaptive_goals"]["mode"] == "auto_adjust_temp"

    assert rubyctl.adaptive_goals_cmd(["max-days", "5", "--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["adaptive_goals"]["max_exception_days"] == 5

    assert rubyctl.adaptive_goals_cmd(["spawn-prep", "on", "--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["adaptive_goals"]["spawn_prep_work"] == "on"

    assert rubyctl.adaptive_goals_cmd(["max-days", "99", "--data-dir", str(tmp_path), "--json"]) == 2
