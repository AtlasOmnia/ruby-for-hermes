"""S5 modes: shadow by default; pilot only through ``rubyctl mode`` (who/when recorded); env can only downgrade."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from conftest import REPO, et
from ruby import paths, tick

T0 = et(2026, 11, 23, 9, 0)


def test_default_is_shadow(data_dir):
    assert paths.load_config(data_dir)["mode"] == "shadow"


def test_hand_edited_pilot_is_refused(data_dir):
    (data_dir / "config.json").write_text(json.dumps({"mode": "pilot", "ramp": "week1"}))
    with pytest.raises(paths.ConfigError):
        paths.load_config(data_dir)
    r = tick.run(now=T0)
    assert (r["decision"], r["reason"]) == ("held", "config_invalid")


def test_set_mode_records_who_and_when_and_keeps_ramp(data_dir):
    (data_dir / "config.json").write_text(json.dumps({"mode": "shadow", "ramp": "ceiling"}))
    paths.set_mode(data_dir, "pilot", by="owner", now=T0)
    cfg = paths.load_config(data_dir)
    assert (cfg["mode"], cfg["ramp"]) == ("pilot", "ceiling")
    raw = json.loads((data_dir / "config.json").read_text())
    assert raw["mode_set_by"] == "owner" and raw["mode_set_via"] == "rubyctl"
    assert raw["mode_set_at"] == T0.isoformat(timespec="seconds")
    paths.set_mode(data_dir, "shadow", by="operator", now=T0)
    hist = [json.loads(x) for x in (data_dir / "mode-history.jsonl").read_text().splitlines()]
    assert [(h["mode"], h["by"]) for h in hist] == [("pilot", "owner"), ("shadow", "operator")]
    with pytest.raises(paths.ConfigError):
        paths.set_mode(data_dir, "live", by="x", now=T0)


def test_env_can_downgrade_to_shadow_but_never_escalate(data_dir, monkeypatch):
    paths.set_mode(data_dir, "pilot", by="t", now=T0)
    monkeypatch.setenv("RUBY_MODE", "shadow")
    assert paths.load_config(data_dir)["mode"] == "shadow"
    paths.set_mode(data_dir, "shadow", by="t", now=T0)
    monkeypatch.setenv("RUBY_MODE", "pilot")
    with pytest.raises(paths.ConfigError):
        paths.load_config(data_dir)


def test_rubyctl_mode_command(tmp_path):
    data = tmp_path / "ws"
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "HERMES_HOME", "RUBY_DATA", "RUBY_MODE"}}
    r = subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "mode", "pilot", "--by", "owner",
                        "--data-dir", str(data), "--hermes-home", str(tmp_path)],
                       capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "mode pilot" in r.stdout and "owner" in r.stdout
    assert paths.load_config(data)["mode"] == "pilot"
    r = subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "mode", "--data-dir", str(data),
                        "--hermes-home", str(tmp_path)], capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0 and "mode pilot" in r.stdout          # no argument: show current mode
    r = subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "mode", "live", "--data-dir", str(data),
                        "--hermes-home", str(tmp_path)], capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 2
