"""Installed-file health is separate from the two offline Hands setup prerequisites."""
import json
import subprocess

import pytest

from test_handsctl import AGENT, PY, REPO, ctl, profile_at, run_install, pytestmark


@pytest.mark.parametrize("token,source", [(False, False), (True, False), (False, True), (True, True)])
def test_setup_matrix_text_json_status_and_upgrade(tmp_path, token, source):
    installed = run_install(tmp_path)
    assert "VERIFY OK" not in installed.stdout
    assert "SETUP INCOMPLETE" in installed.stdout
    profile = profile_at(tmp_path)
    secret = "fictional-hands-token"
    if token:
        (profile / ".env").write_text("TODOIST_API_TOKEN=" + secret + "\n")
    if source:
        config = profile / "workspace" / "hands.json"
        config.write_text(json.dumps({"grant_source": {"chat_id": "123456789", "user_ids": ["123456789"]}}))
        config.chmod(0o600)
    expected = ([] if token else ["TODOIST_API_TOKEN"]) + ([] if source else ["grant_source"])
    for args in [("verify",), ("upgrade",), ("status",)]:
        result = ctl(tmp_path, *args)
        assert result.returncode == 0, result.stdout + result.stderr
        assert secret not in result.stdout + result.stderr
        if expected:
            assert "VERIFY OK" not in result.stdout and "VERIFY FAILED" not in result.stdout
            line = next(x for x in result.stdout.splitlines() if x.startswith("SETUP INCOMPLETE"))
            assert all(x in line for x in expected)
            if args[0] != "status":
                assert result.stdout.splitlines()[-1] == line
        else:
            assert "VERIFY OK" in result.stdout
    for args in [("verify", "--json"), ("status", "--json")]:
        result = ctl(tmp_path, *args)
        assert result.returncode == 0 and secret not in result.stdout + result.stderr
        report = json.loads(result.stdout)
        assert report["installed"] is True
        if args[0] == "status":
            report = report["verification"]
        assert report["ok"] is True
        assert report["ready"] is (not expected)
        assert report["setup_missing"] == expected


@pytest.mark.parametrize("value", ["", "''", '""', "   # no value"])
def test_empty_token_is_not_ready(tmp_path, value):
    run_install(tmp_path)
    (profile_at(tmp_path) / ".env").write_text("TODOIST_API_TOKEN=" + value + "\n")
    result = ctl(tmp_path, "verify", "--json")
    assert result.returncode == 0
    report = json.loads(result.stdout)
    assert report["credential_present"] is False
    assert report["ready"] is False and "TODOIST_API_TOKEN" in report["setup_missing"]


def test_invalid_config_is_not_ready_and_does_not_echo_contents(tmp_path):
    run_install(tmp_path)
    config = profile_at(tmp_path) / "workspace" / "hands.json"
    config.write_text('{"grant_source": "fictional-secret"}')
    config.chmod(0o600)
    result = ctl(tmp_path, "verify", "--json")
    report = json.loads(result.stdout)
    assert result.returncode == 0 and report["ok"] is True and report["ready"] is False
    assert "hands.json invalid" in report["setup_missing"]
    assert "fictional-secret" not in result.stdout + result.stderr


def test_rubyctl_hands_json_and_broken_install_exit_codes(tmp_path):
    run_install(tmp_path)
    result = subprocess.run([str(PY), str(REPO / "rubyctl.py"), "hands", "verify", "--json",
                             "--hermes-home", str(tmp_path)], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0 and json.loads(result.stdout)["ready"] is False
    manifest = json.loads((profile_at(tmp_path) / "workspace" / "hands-manifest.json").read_text())
    target = next(iter(manifest["files"]))
    from pathlib import Path
    Path(target).write_text("# fictional damage\n")
    result = ctl(tmp_path, "verify", "--json")
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["ok"] is False and report["ready"] is False
    assert "VERIFY FAILED" in ctl(tmp_path, "verify").stdout
