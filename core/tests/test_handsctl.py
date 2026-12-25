"""handsctl subprocess acceptance in temporary Hermes homes."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from child_env import privacy_gaps, venv_exe
from conftest import REPO

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
PY = venv_exe(AGENT, "python")
pytestmark = pytest.mark.skipif(not (AGENT / "cron" / "jobs.py").exists(), reason="Hermes agent not present")

REQUIRED_SOURCES = (
    REPO / "scripts" / "ruby_hands.py",
    REPO / "ruby" / "__init__.py",
    REPO / "ruby" / "hands" / "__init__.py",
)


def ctl(home: Path, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items()
           if k != "PYTHONPATH" and k != "HERMES_HOME" and not k.startswith("RUBY_")}
    env["HERMES_AGENT_DIR"] = str(AGENT)
    exe = str(PY) if PY.exists() else sys.executable
    return subprocess.run([exe, str(REPO / "handsctl.py"), *args, "--hermes-home", str(home)],
                          capture_output=True, text=True, timeout=120,
                          cwd=str(home if home.exists() else home.parent), env=env)


def require_sources() -> None:
    missing = [str(path.relative_to(REPO)) for path in REQUIRED_SOURCES if not path.is_file()]
    if missing:
        pytest.skip("hands executor sources are being created by the parallel package owner: " + ", ".join(missing))


def profile_at(home: Path) -> Path:
    return home / "profiles" / "ruby-hands"


def jobs_at(profile: Path) -> list[dict]:
    path = profile / "cron" / "jobs.json"
    return json.loads(path.read_text()).get("jobs", []) if path.exists() else []


def run_install(home: Path) -> subprocess.CompletedProcess:
    require_sources()
    result = ctl(home, "install")
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def test_cli_unknown_verb_prints_usage_and_returns_two(tmp_path):
    result = ctl(tmp_path, "undo")
    assert result.returncode == 2
    assert "usage:" in (result.stdout + result.stderr).lower()


def test_install_activate_is_the_explicit_opt_in_for_an_active_poll_job(tmp_path):
    require_sources()
    result = ctl(tmp_path, "install", "--activate")
    assert result.returncode == 0 and "SETUP INCOMPLETE" in result.stdout, result.stdout + result.stderr
    poll = [job for job in jobs_at(profile_at(tmp_path)) if job["name"] == "[ruby-hands] Poll"]
    assert len(poll) == 1 and poll[0]["enabled"] is True and poll[0]["state"] == "scheduled"
    assert "created PAUSED" not in result.stdout
    refused = ctl(tmp_path, "verify", "--activate")
    assert refused.returncode == 2 and "--activate" in refused.stdout


def test_status_uninstalled_succeeds_but_verify_fails(tmp_path):
    status = ctl(tmp_path, "status")
    status_json = ctl(tmp_path, "status", "--json")
    verify = ctl(tmp_path, "verify")
    assert status.returncode == 0 and "not installed" in status.stdout
    assert status_json.returncode == 0
    status_report = json.loads(status_json.stdout)
    assert status_report["installed"] is False
    assert status_report["actions"]["note"] == "no actions yet"
    assert set(status_report["queue"].values()) == {0}
    assert verify.returncode == 1 and "not installed" in verify.stdout
    assert not (tmp_path / "profiles").exists()


def test_hands_job_spec_is_the_no_agent_poll_job():
    doc = json.loads((REPO / "jobs" / "hands.json").read_text())
    assert doc["tag"] == "[ruby-hands]"
    assert doc["profile"] == "ruby-hands"
    assert doc["failure_deliver"] is None
    assert doc["schedule_note"] == "Every minute during Ruby's bands (08:00-22:59 local); no-agent script, no model; catch_up=false."
    assert doc["jobs"] == [{
        "key": "poll",
        "name": "[ruby-hands] Poll",
        "schedule": "* 8-22 * * *",
        "script": "ruby_hands.py",
        "enabled_toolsets": [],
        "deliver": "local",
        "no_agent": True,
    }]


def test_install_creates_minimal_profile_and_only_hands_package(tmp_path):
    require_sources()
    home = tmp_path
    root_ruby = home / "profiles" / "ruby"
    root_ruby.mkdir(parents=True)
    root_env = root_ruby / ".env"
    root_env.write_bytes(b"TODOIST_API_KEY=x\nTELEGRAM_BOT_TOKEN=y\n")
    original_root_env = root_env.read_bytes()

    result = ctl(home, "install")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "SETUP INCOMPLETE" in result.stdout
    assert "CREDENTIAL STEP (the owner or their optional assistant; rubyctl never copies credentials): add TODOIST_API_TOKEN=<your Todoist API token> to " in result.stdout
    assert f"{profile_at(home)}/.env and run chmod 600 {profile_at(home)}/.env" in result.stdout
    assert "Ruby's actions stay at level practice until `rubyctl level set`" in result.stdout

    profile = profile_at(home)
    assert profile.is_dir()
    assert (profile / "scripts").is_dir() and (profile / "workspace").is_dir() and (profile / "cron").is_dir()
    queue = profile / "workspace" / "queue"
    for name in ("incoming", "processing", "done", "responses", "held", "voided", "grants", "grants/used",
                 "grants/voided"):          # S17: held / voided requests and the grant store
        path = queue / name
        assert path.is_dir()
        assert privacy_gaps(path, 0o700) == []

    config_path = profile / "config.yaml"
    config_text = config_path.read_text()
    config = yaml.safe_load(config_text)
    assert isinstance(config, dict) and config.get("toolsets") == []
    assert "no-agent hands executor profile created by rubyctl" in config_text.lower()
    assert "no model is needed" in config_text.lower()
    assert "model" not in config and not (profile / ".env").exists()

    installed = {p.relative_to(profile / "scripts").as_posix()
                 for p in (profile / "scripts").rglob("*.py") if "__pycache__" not in p.parts}
    source_hands = {p.relative_to(REPO).as_posix() for p in (REPO / "ruby" / "hands").glob("*.py")}
    expected = {"ruby_hands.py", "ruby/__init__.py", *source_hands}
    assert installed == expected
    assert not (profile / "scripts" / "ruby" / "store.py").exists()

    manifest = json.loads((profile / "workspace" / "hands-manifest.json").read_text())
    assert manifest["profile"] == "ruby-hands" and manifest["created_profile"] is True
    assert manifest["config_written"] is True
    assert set(manifest["files"]) == {str(profile / "scripts" / rel) for rel in expected}
    assert len(manifest["jobs"]) == 1 and manifest["jobs"].get("poll")
    poll = [job for job in jobs_at(profile) if job["name"] == "[ruby-hands] Poll"]
    assert len(poll) == 1
    assert poll[0]["no_agent"] is True and poll[0]["deliver"] == "local"
    assert poll[0]["enabled_toolsets"] == [] and poll[0]["script"] == "ruby_hands.py"
    assert poll[0]["schedule"]["expr"] == "* 8-22 * * *"
    # practice default: the poll job is created paused (nothing runs until the owner opts in)
    assert poll[0]["enabled"] is False and poll[0]["state"] == "paused" and poll[0].get("next_run_at") is None
    assert "created PAUSED" in result.stdout
    assert root_env.read_bytes() == original_root_env
    assert not (profile / ".env").exists()
    assert not (home / "cron").exists()
    assert not (home / "plugins").exists()
    for path in profile.rglob("*"):
        if path.is_file():
            raw = path.read_bytes()
            assert b"TODOIST_API_KEY=x" not in raw and b"TELEGRAM_BOT_TOKEN=y" not in raw
    assert "SETUP INCOMPLETE" in ctl(home, "verify").stdout


def test_install_dry_run_and_refusals_do_not_copy_or_overwrite(tmp_path):
    require_sources()
    home = tmp_path / "dry"
    result = ctl(home, "install", "--dry-run")
    assert result.returncode == 0 and "DRY RUN" in result.stdout
    assert not home.exists()

    result = ctl(home, "install")
    assert result.returncode == 0, result.stdout + result.stderr
    second = ctl(home, "install")
    assert second.returncode == 2 and "manifest" in second.stdout.lower()

    conflict_home = tmp_path / "conflict"
    target = profile_at(conflict_home) / "scripts" / "ruby_hands.py"
    target.parent.mkdir(parents=True)
    target.write_text("user-owned different file\n")
    conflict = ctl(conflict_home, "install")
    assert conflict.returncode == 2 and "exists and differs" in conflict.stdout
    assert target.read_text() == "user-owned different file\n"
    assert not (profile_at(conflict_home) / "workspace" / "hands-manifest.json").exists()


def test_install_keeps_existing_config_byte_for_byte(tmp_path):
    require_sources()
    profile = profile_at(tmp_path)
    profile.mkdir(parents=True)
    cfg = profile / "config.yaml"
    cfg.write_bytes(b"# user's existing profile config\ntoolsets: [local]\n")
    original = cfg.read_bytes()
    result = ctl(tmp_path, "install")
    assert result.returncode == 0, result.stdout + result.stderr
    assert cfg.read_bytes() == original
    manifest = json.loads((profile / "workspace" / "hands-manifest.json").read_text())
    assert manifest["config_written"] is False


def test_verify_detects_tampering_and_reports_credentials_without_values(tmp_path):
    require_sources()
    run_install(tmp_path)
    profile = profile_at(tmp_path)
    missing = ctl(tmp_path, "verify")
    assert missing.returncode == 0 and "credential: TODOIST_API_TOKEN MISSING" in missing.stdout

    manifest = json.loads((profile / "workspace" / "hands-manifest.json").read_text())
    target = Path(next(iter(manifest["files"])))
    target.write_text(target.read_text() + "# changed\n")
    tampered = ctl(tmp_path, "verify")
    assert tampered.returncode == 1 and "file missing/changed" in tampered.stdout
    assert "VERIFY FAILED" in tampered.stdout

    (profile / ".env").write_text("TODOIST_API_TOKEN=fake-test-token\n")
    present = ctl(tmp_path, "verify")
    assert "credential: TODOIST_API_TOKEN present" in present.stdout
    assert "fake-test-token" not in present.stdout + present.stderr


def test_status_json_reports_recent_action_counts_and_queue_counts(tmp_path):
    require_sources()
    run_install(tmp_path)
    profile = profile_at(tmp_path)
    db = profile / "workspace" / "hands.db"
    now = datetime.now(timezone.utc)
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE actions (action_type TEXT, status TEXT, created_at TEXT)")
        conn.executemany("INSERT INTO actions VALUES (?, ?, ?)", [
            ("calendar.create", "done", (now - timedelta(hours=2)).isoformat()),
            ("calendar.create", "failed", (now - timedelta(hours=3)).isoformat()),
            ("mail.send", "done", (now - timedelta(hours=30)).isoformat()),
        ])
    incoming = profile / "workspace" / "queue" / "incoming"
    (incoming / "one.json").write_text("{}")
    (incoming / "two.json").write_text("{}")
    (profile / "workspace" / "queue" / "done" / "finished.json").write_text("{}")

    result = ctl(tmp_path, "status", "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["verification"]["ok"] is True
    assert report["queue"]["incoming"] == 2 and report["queue"]["done"] == 1
    counts = {(row["action_type"], row["status"]): row["count"] for row in report["actions"]["counts"]}
    assert counts == {("calendar.create", "done"): 1, ("calendar.create", "failed"): 1}


def test_upgrade_refuses_edits_then_forces_with_backup_and_preserves_credentials(tmp_path):
    require_sources()
    run_install(tmp_path)
    profile = profile_at(tmp_path)
    env = profile / ".env"
    env.write_text("TODOIST_API_TOKEN=keep-this\n")
    config = profile / "config.yaml"
    env_before, config_before = env.read_bytes(), config.read_bytes()
    manifest = json.loads((profile / "workspace" / "hands-manifest.json").read_text())
    target = Path(next(iter(manifest["files"])))
    target.write_text("user edit to preserve\n")

    refused = ctl(tmp_path, "upgrade")
    assert refused.returncode == 2 and "edited since install" in refused.stdout
    assert target.read_text() == "user edit to preserve\n"
    forced = ctl(tmp_path, "upgrade", "--force")
    assert forced.returncode == 0 and "SETUP INCOMPLETE" in forced.stdout
    backups = list((profile / "workspace" / "upgrade-backups").rglob(target.name))
    assert backups and any(p.read_text() == "user edit to preserve\n" for p in backups)
    assert env.read_bytes() == env_before and config.read_bytes() == config_before
    assert "TODOIST_API_TOKEN=keep-this" not in forced.stdout + forced.stderr


def test_uninstall_archives_state_preserves_edits_and_is_idempotent(tmp_path):
    require_sources()
    run_install(tmp_path)
    profile = profile_at(tmp_path)
    env = profile / ".env"
    env.write_text("TODOIST_API_TOKEN=keep-this\n")
    config = profile / "config.yaml"
    env_before, config_before = env.read_bytes(), config.read_bytes()
    workspace = profile / "workspace"
    (workspace / "hands.db").write_bytes(b"synthetic db placeholder")
    (workspace / "hands.db-wal").write_bytes(b"synthetic wal")
    (workspace / "hands.json").write_text("{}")
    (workspace / "queue" / "incoming" / "request.json").write_text("{}")
    (workspace / "upgrade-backups" / "old").mkdir(parents=True)
    (workspace / "upgrade-backups" / "old" / "old.py").write_text("backup")

    manifest = json.loads((workspace / "hands-manifest.json").read_text())
    target = Path(next(iter(manifest["files"])))
    target.write_text("modified hands source\n")
    removed = ctl(tmp_path, "uninstall")
    assert removed.returncode == 0 and "UNINSTALL OK" in removed.stdout, removed.stdout + removed.stderr
    assert not jobs_at(profile)
    assert not any(Path(p).exists() for p in manifest["files"])
    assert not (profile / "scripts" / "ruby" / "hands").exists()
    assert env.read_bytes() == env_before and config.read_bytes() == config_before

    archives = list((profile / "hands-archive").glob("removed-*"))
    assert len(archives) == 1
    archive = archives[0]
    assert (archive / "hands.db").exists() and (archive / "hands.db-wal").exists()
    assert (archive / "queue" / "incoming" / "request.json").exists()
    assert (archive / "hands.json").exists() and (archive / "hands-manifest.json").exists()
    assert (archive / "upgrade-backups" / "old" / "old.py").exists()
    modified = list((archive / "modified-files").rglob(target.name))
    assert modified and modified[0].read_text() == "modified hands source\n"

    again = ctl(tmp_path, "uninstall")
    assert again.returncode == 0 and "nothing to uninstall" in again.stdout


def test_uninstall_leaves_ruby_profile_and_root_cron_untouched(tmp_path):
    require_sources()
    root_ruby = tmp_path / "profiles" / "ruby"
    root_ruby.mkdir(parents=True)
    sentinel = root_ruby / ".env"
    sentinel.write_bytes(b"TODOIST_API_KEY=x\nTELEGRAM_BOT_TOKEN=y\n")
    original = sentinel.read_bytes()
    run_install(tmp_path)
    assert ctl(tmp_path, "uninstall").returncode == 0
    assert sentinel.read_bytes() == original
    assert not (tmp_path / "cron").exists()
    assert not (profile_at(tmp_path) / ".env").exists()


def test_install_refuses_preexisting_profile_job_tag(tmp_path):
    require_sources()
    profile = profile_at(tmp_path)
    cron = profile / "cron"
    cron.mkdir(parents=True)
    (cron / "jobs.json").write_text(json.dumps({"jobs": [{"id": "preexisting", "name": "[ruby-hands] Old"}]}))
    result = ctl(tmp_path, "install")
    assert result.returncode == 2 and "[ruby-hands]" in result.stdout
    assert not (profile / "workspace" / "hands-manifest.json").exists()
