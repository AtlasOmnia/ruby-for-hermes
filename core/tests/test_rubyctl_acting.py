"""S10 rubyctl surface: ``level`` / ``level set`` (who/when, eligibility, one step, override recorded),
``hands undo <token>`` (queues hands.undo, never touches Todoist), ``hands install|verify|uninstall`` through rubyctl,
and Ruby's own install never shipping the hands executor / write adapter / action log."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from acting_helpers import queue_dirs
from conftest import REPO

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
PY = AGENT / "venv" / "bin" / "python"


def ctl(tmp: Path, *args: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "HERMES_HOME", "RUBY_DATA", "RUBY_MODE",
                                                            "RUBY_NOW", "RUBY_HANDS_QUEUE"}}
    env.update(env_extra or {})
    exe = str(PY) if PY.exists() else sys.executable
    return subprocess.run([exe, str(REPO / "rubyctl.py"), *args, "--hermes-home", str(tmp / "home")],
                          capture_output=True, text=True, timeout=120, cwd=str(tmp), env=env)


def test_level_show_set_refuse_and_override(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    r = ctl(tmp_path, "level", "--json", "--data-dir", str(data))
    rows = json.loads(r.stdout)
    assert r.returncode == 0 and {x["action_type"] for x in rows} == {"todoist.reschedule", "todoist.set_priority"}
    assert all(x["level"] == "practice" for x in rows)
    r = ctl(tmp_path, "level", "set", "todoist.reschedule", "ask", "--by", "owner", "--data-dir", str(data))
    assert r.returncode == 2 and "not eligible" in r.stdout
    r = ctl(tmp_path, "level", "set", "email.send", "ask", "--by", "owner", "--override", "--data-dir", str(data))
    assert r.returncode == 2 and "unknown action type" in r.stdout
    r = ctl(tmp_path, "level", "set", "todoist.reschedule", "ask", "--by", "owner", "--override", "--data-dir",
            str(data))
    assert r.returncode == 0 and "set by owner" in r.stdout and "override recorded" in r.stdout
    r = ctl(tmp_path, "level", "--data-dir", str(data))
    assert "todoist.reschedule     ask" in r.stdout and "-> act: not yet" in r.stdout
    assert ctl(tmp_path, "mode", "--override", "--data-dir", str(data)).returncode == 2


def test_hands_undo_queues_a_text_free_undo_request(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    root = queue_dirs(tmp_path / "q")
    r = ctl(tmp_path, "hands", "undo", "tok_" + "e" * 20, "--data-dir", str(data),
            env_extra={"RUBY_HANDS_QUEUE": str(root)})
    assert r.returncode == 0 and "undo requested" in r.stdout
    reqs = [json.loads(p.read_text()) for p in (root / "incoming").glob("*.json")]
    assert len(reqs) == 1 and reqs[0]["action_type"] == "hands.undo"
    assert reqs[0]["params"] == {"undo_token": "tok_" + "e" * 20}
    assert ctl(tmp_path, "hands", "undo", "short", "--data-dir", str(data)).returncode == 2
    r = ctl(tmp_path, "hands", "undo", "tok_" + "f" * 20, "--data-dir", str(data),
            env_extra={"RUBY_HANDS_QUEUE": str(tmp_path / "missing")})
    assert r.returncode == 2 and "hands queue not found" in r.stdout


def test_ruby_install_never_ships_the_hands_executor():
    sys.path.insert(0, str(REPO))
    import rubyctl
    rel = set(rubyctl.sources())
    assert {"ruby/hands/protocol.py", "ruby/hands/queue.py", "ruby/hands/__init__.py"} <= rel
    assert not rel & {"ruby/hands/executor.py", "ruby/hands/todoist.py", "ruby/hands/log.py"}


@pytest.mark.skipif(not (AGENT / "cron" / "jobs.py").exists(), reason="Hermes agent not present")
def test_rubyctl_hands_install_verify_uninstall_round_trip(tmp_path):
    env = {"HERMES_AGENT_DIR": str(AGENT)}
    r = ctl(tmp_path, "hands", "install", env_extra=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "SETUP INCOMPLETE" in r.stdout and "CREDENTIAL STEP" in r.stdout
    prof = tmp_path / "home" / "profiles" / "ruby-hands"
    assert (prof / "scripts" / "ruby" / "hands" / "executor.py").exists() and not (prof / ".env").exists()
    assert not (prof / "scripts" / "ruby" / "store.py").exists()
    assert ctl(tmp_path, "hands", "verify", env_extra=env).returncode == 0
    r = ctl(tmp_path, "hands", "uninstall", env_extra=env)
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout
