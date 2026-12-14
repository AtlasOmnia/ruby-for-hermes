"""``ruby_controls.py``: the JSON entry the Ruby Controls plugin calls (contract §6). Runs as a real subprocess
against an invented profile home; nothing outside it is touched."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO
from ruby import controls


def _run(home: Path, cmd: str, payload=None, now="2026-11-23T10:00:00-05:00"):
    env = {"PATH": "/usr/bin:/bin", "HERMES_HOME": str(home), "RUBY_NOW": now}
    p = subprocess.run([sys.executable, "-I", "-B", str(REPO / "ruby_controls.py"), cmd],
                       input=json.dumps(payload or {}), capture_output=True, text=True, env=env, timeout=30)
    assert p.returncode == 0, p.stderr
    assert p.stderr == ""
    return json.loads(p.stdout)


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "profiles" / "ruby"
    (h / "workspace").mkdir(parents=True)
    return h


def test_describe_exposes_single_authority_levels(home):
    d = _run(home, "describe")
    assert d["ok"] and d["schema"] == controls.SCHEMA
    assert d["checks"] == controls.CHECKS and d["nudges"] == controls.NUDGES
    assert d["envelope"] == {"weekday": 12, "weekend": 6, "per_hour": 3, "min_gap_min": 30}
    assert d["presets"] == ["quiet", "balanced", "active", "close"]


def test_preview_save_status_roundtrip(home):
    s = {"schema": controls.SCHEMA, "profile": "ruby",
         "support": {"preset": "quiet", "checks": "quiet", "nudges": "quiet"}}
    pv = _run(home, "preview", {"settings": s})
    assert pv["ok"] and len(pv["digest"]) == 64 and pv["effects"]["nudges"]["weekday"] == 4
    assert not (home / "workspace" / "controls").exists()          # preview writes nothing
    sv = _run(home, "save", {"settings": s, "base_revision": 0, "digest": pv["digest"]})
    assert sv == {"ok": True, "revision": 1, "digest": pv["digest"]}
    again = _run(home, "save", {"settings": s, "base_revision": 0, "digest": pv["digest"]})
    assert again == {"ok": False, "code": "stale_revision", "current_revision": 1}
    st = _run(home, "status")
    assert st["ok"] and st["settings"]["revision"] == 1 and st["pending"] is True and st["effective"] is None
    assert st["profile"] == "ruby"


def test_cli_errors_are_fixed_codes(home):
    bad = _run(home, "save", {"settings": {"schema": controls.SCHEMA, "profile": "ruby", "x": 1},
                              "base_revision": 0, "digest": "0" * 64})
    assert bad == {"ok": False, "code": "unknown_field"}
    assert _run(home, "nonsense") == {"ok": False, "code": "unknown_command"}
    assert _run(home, "control", {"action": "rm -rf"}) == {"ok": False, "code": "invalid:action"}


def test_cli_refuses_non_ruby_profile_home(tmp_path):
    h = tmp_path / "profiles" / "assistant"
    (h / "workspace").mkdir(parents=True)
    s = {"schema": controls.SCHEMA, "profile": "ruby", "support": {"preset": "quiet", "checks": "quiet",
                                                                    "nudges": "quiet"}}
    out = _run(h, "save", {"settings": s, "base_revision": 0, "digest": "0" * 64})
    assert out == {"ok": False, "code": "wrong_profile"}
    assert not (h / "workspace" / "controls").exists()


def test_installer_ships_entry_script():
    import rubyctl
    assert "ruby_controls.py" in rubyctl.sources()
    assert "ruby/controls.py" in rubyctl.sources()
