"""A dashboard review and its commit run in different interpreters."""
import json
import os
import subprocess
import sys

import pytest

from conftest import REPO, et
from ruby import controls, phone

NOW = et(2026, 11, 23, 10)
SOURCE = {"chat_id": "12", "message_id": "34", "user_id": "56"}


def child(data, command, **payload):
    result = subprocess.run([sys.executable, "-I", "-B", str(REPO / "ruby_controls.py"), command],
                            env=dict(os.environ, HERMES_HOME=str(data.parent), RUBY_NOW=NOW.isoformat()),
                            input=json.dumps(payload), text=True, capture_output=True, timeout=15, check=True)
    return json.loads(result.stdout)


@pytest.fixture
def workspace(tmp_path):
    data = tmp_path / "profiles" / "ruby" / "workspace"
    data.mkdir(parents=True, mode=0o700)
    assert controls.control(data, "pause_1h", now=NOW)["outcome"] == "hold_set"
    return data


@pytest.mark.parametrize("change", ["phone", "identical", "stop_only", "workspace", "auto"])
def test_review_identifies_actual_instance_across_children(workspace, change):
    data = workspace
    hold = data / "HOLD"
    if change in ("stop_only", "identical"):
        assert phone.write_phone_hold(data, command="stop", now=NOW, expires_at=None, source=SOURCE)
        phone.write_stop(data, command="stop", now=NOW, source=SOURCE)
    before = hold.read_bytes()
    reviewed = child(data, "resume-intent")
    assert reviewed["ok"], reviewed
    if change in ("phone", "identical"):
        assert phone.write_phone_hold(data, command="stop", now=NOW, expires_at=None, source=SOURCE)
    if change in ("phone", "stop_only"):
        phone.write_stop(data, command="stop", now=NOW, source=SOURCE)
    if change == "workspace":
        old = data.rename(data.with_name("previous"))
        data.mkdir(mode=0o700)
        for name in ("HOLD", ".HOLD.lock"):
            (old / name).rename(data / name)
    if change == "auto":
        hold.write_text('{"v":1,"by":"auto"}')
    successor = hold.read_bytes()
    if change in ("stop_only", "identical", "workspace"):
        assert successor == before
    assert child(data, "resume-checked", revision=reviewed["revision"]) == {
        "ok": False, "code": "stale_revision"}
    assert hold.read_bytes() == successor
    fresh = child(data, "resume-intent")
    result = child(data, "resume-checked", revision=fresh["revision"])
    assert result["outcome"] == ("refused" if change == "auto" else "lifted")
    assert hold.exists() == (change == "auto")


def test_checked_command_never_falls_back_to_unconditional_resume(workspace):
    before = (workspace / "HOLD").read_bytes()
    for payload in ({}, {"revision": None}, {"revision": ""}, {"revision": 1}):
        assert child(workspace, "resume-checked", **payload) == {"ok": False, "code": "stale_revision"}
    (workspace / "STOP").write_text("broken")
    assert child(workspace, "resume-intent") == {"ok": False, "code": "resume_failed"}
    assert (workspace / "HOLD").read_bytes() == before
