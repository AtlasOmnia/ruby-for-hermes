"""Content-free rubyctl intake listing and status tests."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import REPO


def _ctl(home: Path, data: Path, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items()
           if k not in {"PYTHONPATH", "HERMES_HOME", "RUBY_DATA", "RUBY_MODE", "RUBY_NOW", "RUBY_GPU_LEASE"}}
    return subprocess.run(
        [sys.executable, str(REPO / "rubyctl.py"), "--hermes-home", str(home), "--data-dir", str(data),
         *args],
        capture_output=True, text=True, timeout=30, cwd=str(home), env=env,
    )


def _config() -> dict:
    return {
        "schema": "ruby-intake/v1",
        "sources": {
            "sample": {
                "max_per_day": 2,
                "live": "deadline_only",
                "counts_toward_precision": False,
                "mute_namespace": "sample-items",
            }
        },
    }


def test_rubyctl_intake_list_reports_source_policy_without_item_content(tmp_path):
    home = tmp_path / "home"
    data = tmp_path / "workspace"
    home.mkdir()
    data.mkdir()
    (data / "intake.json").write_text(json.dumps(_config()))

    result = _ctl(home, data, "intake", "list", "--json")

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout) == [{
        "source": "sample",
        "max_per_day": 2,
        "live": "deadline_only",
        "counts_toward_precision": False,
        "mute_namespace": "sample-items",
    }]
    assert "item text" not in result.stdout


def test_rubyctl_intake_status_reports_counts_without_reading_drop_content(tmp_path):
    home = tmp_path / "home"
    data = tmp_path / "workspace"
    home.mkdir()
    data.mkdir()
    (data / "intake.json").write_text(json.dumps(_config()))
    source = data / "intake" / "sample"
    (source / "done").mkdir(parents=True)
    (source / "rejected").mkdir()
    (source / "pending.json").write_text('{"text":"synthetic item text"}')
    (source / "done" / "accepted.json").write_text("{}")
    (source / "rejected" / "bad.json").write_text("{}")

    result = _ctl(home, data, "intake", "status", "--json")

    assert result.returncode == 0, result.stdout + result.stderr
    status = json.loads(result.stdout)
    assert status == {
        "enabled": True,
        "sources": [{
            "source": "sample",
            "live": "deadline_only",
            "counts_toward_precision": False,
            "max_per_day": 2,
            "pending_files": 1,
            "done_files": 1,
            "rejected_files": 1,
        }],
    }
    assert "synthetic item text" not in result.stdout


def test_rubyctl_intake_absent_config_is_off_without_creating_files(tmp_path):
    home = tmp_path / "home"
    data = tmp_path / "workspace"
    home.mkdir()

    listed = _ctl(home, data, "intake", "list", "--json")
    status = _ctl(home, data, "intake", "status", "--json")

    assert listed.returncode == 0 and json.loads(listed.stdout) == []
    assert status.returncode == 0 and json.loads(status.stdout) == {"enabled": False, "sources": []}
    assert not data.exists()
