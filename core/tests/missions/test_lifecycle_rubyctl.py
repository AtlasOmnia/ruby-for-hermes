"""Beta 5 (G) lifecycle lane through ``rubyctl.py`` in a disposable Hermes home: install never registers the
optional mission job, ``missions enable|disable|status`` drive it explicitly, verify counts it apart, and uninstall
removes only the owned job (foreign jobs stay) and archives its state. Fake ``hermes`` CLI, real cron store API."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO
from ruby import mission_jobs as mj
from test_lifecycle import AGENT, Sched, needs_hermes, put_worker

pytestmark = needs_hermes


def ctl(hh: Path, tmp_path: Path, *args: str):
    from test_rubyctl import FAKE_HERMES
    from test_rubyctl import ctl as _ctl
    # Our own fake `hermes` on this interpreter: a shebang cannot name a path with spaces (the Hermes source may be
    # checked out under one), so never point it at <HERMES_AGENT_DIR>/venv.
    exe = tmp_path / "fake-hermes"
    if not exe.exists():
        exe.write_text(FAKE_HERMES.format(python=sys.executable))
        exe.chmod(0o755)
    return _ctl(hh, *args, extra_env={"HERMES_AGENT_DIR": str(AGENT), "HOME": str(tmp_path / "userhome"),
                                      "TMPDIR": str(tmp_path / "tmp"), "PYTHONDONTWRITEBYTECODE": "1",
                                      "RUBY_HERMES_BIN": str(exe), "FAKE_HERMES_LOG": str(tmp_path / "fake.log")})


@pytest.fixture
def hh(tmp_path):
    root = Path(os.path.realpath(tmp_path)) / "hh"
    (root / "profiles" / "ruby" / "workspace").mkdir(parents=True)
    (tmp_path / "userhome").mkdir()
    (tmp_path / "tmp").mkdir()
    return root


def cron_ids(profile: Path) -> set[str]:
    p = profile / "cron" / "jobs.json"
    return {j["id"] for j in json.loads(p.read_text())["jobs"]} if p.exists() else set()


def test_install_registers_nothing_and_missions_lifecycle_round_trip(hh, tmp_path):
    profile = hh / "profiles" / "ruby"
    r = ctl(hh, tmp_path, "install", "--dry-run")
    assert r.returncode == 0 and "optional mission job: not created" in r.stdout, r.stdout + r.stderr
    r = ctl(hh, tmp_path, "install")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    standard = cron_ids(profile)
    assert len(standard) == 3 and not (profile / "workspace" / mj.DIRNAME).exists()
    assert (profile / "scripts" / mj.ENTRY).exists() and mj.entry_installed(profile)
    r = ctl(hh, tmp_path, "status")
    assert r.returncode == 0 and "mission job: not registered" in r.stdout, r.stdout + r.stderr
    assert not (profile / "workspace" / mj.DIRNAME).exists() and cron_ids(profile) == standard

    worker = profile / "scripts" / "ruby" / "missions" / "worker.py"
    original = worker.read_bytes() if worker.exists() else None
    worker.unlink(missing_ok=True)
    r = ctl(hh, tmp_path, "missions", "enable")
    assert r.returncode == 2 and "REFUSED: worker_missing" in r.stdout and cron_ids(profile) == standard
    if original is not None:
        worker.write_bytes(original)
    else:
        put_worker(profile)
    r = ctl(hh, tmp_path, "missions", "enable", "--dry-run")
    assert r.returncode == 0 and "DRY RUN MISSIONS enable" in r.stdout and cron_ids(profile) == standard
    r = ctl(hh, tmp_path, "missions", "enable")
    assert r.returncode == 0 and "MISSIONS ENABLE OK: state enabled" in r.stdout, r.stdout + r.stderr
    assert "does not authorize execution" in r.stdout
    mid = json.loads((profile / "workspace" / mj.DIRNAME / mj.REGISTRY).read_text())["job_id"]
    assert cron_ids(profile) == standard | {mid}
    r = ctl(hh, tmp_path, "missions", "enable")
    assert r.returncode == 0 and "(nothing to do)" in r.stdout and cron_ids(profile) == standard | {mid}
    r = ctl(hh, tmp_path, "verify")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "plus 1 optional mission job (enabled)" in r.stdout, \
        r.stdout + r.stderr
    r = ctl(hh, tmp_path, "missions", "status", "--json")
    st = json.loads(r.stdout)
    assert st["ok"] and st["job_id"] == mid and st["ownership"] == "ok" and st["authorizes_execution"] is False
    r = ctl(hh, tmp_path, "missions", "disable")
    assert r.returncode == 0 and "state disabled" in r.stdout
    r = ctl(hh, tmp_path, "verify")
    assert r.returncode == 0 and "plus 1 optional mission job (disabled)" in r.stdout, r.stdout

    s = Sched(profile, tmp_path)
    foreign = s("foreign")["id"]
    impostor = s("clone", name="[ruby-missions m0000000000000000]")["id"]
    r = ctl(hh, tmp_path, "verify")
    assert r.returncode == 1 and "profile job count 5 != expected 3" in r.stdout, r.stdout   # strangers still fail
    r = ctl(hh, tmp_path, "uninstall", "--dry-run")
    assert r.returncode == 0 and f"remove optional mission job {mid}" in r.stdout, r.stdout + r.stderr
    assert cron_ids(profile) == standard | {mid, foreign, impostor}
    if original is None:
        worker.unlink()
    r = ctl(hh, tmp_path, "uninstall")
    assert r.returncode == 0 and f"mission job {mid}: removed" in r.stdout and "UNINSTALL OK" in r.stdout, \
        r.stdout + r.stderr
    assert "unowned jobs still reference the removed mission entry" in r.stdout          # the impostor stays
    assert cron_ids(profile) == {foreign, impostor}
    archives = list((profile / "ruby-archive").iterdir())
    assert len(archives) == 1 and (archives[0] / mj.DIRNAME / mj.REGISTRY).is_file()
    assert json.loads((archives[0] / mj.DIRNAME / mj.REGISTRY).read_text())["state"] == "absent"
    assert not (profile / "workspace" / mj.DIRNAME).exists() and not (profile / "scripts" / mj.ENTRY).exists()


def test_uninstall_and_install_refuse_unsettled_mission_state(hh, tmp_path):
    profile = hh / "profiles" / "ruby"
    assert ctl(hh, tmp_path, "install").returncode == 0
    worker = profile / "scripts" / "ruby" / "missions" / "worker.py"
    unmanaged = not worker.exists()
    if unmanaged:
        put_worker(profile)
    s = Sched(profile, tmp_path)
    s("crash", rc=9, verb="enable", at="after_create")
    before = cron_ids(profile)
    r = ctl(hh, tmp_path, "verify")
    assert r.returncode == 1 and "interrupted mission job registration" in r.stdout, r.stdout
    r = ctl(hh, tmp_path, "uninstall")
    assert r.returncode == 2 and "interrupted mission job registration" in r.stdout and cron_ids(profile) == before
    assert (profile / "workspace" / "manifest.json").exists()
    r = ctl(hh, tmp_path, "missions", "recover")
    assert r.returncode == 0 and "state enabled" in r.stdout, r.stdout + r.stderr
    assert ctl(hh, tmp_path, "verify").returncode == 0
    if unmanaged:
        worker.unlink()
    r = ctl(hh, tmp_path, "uninstall")
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout and cron_ids(profile) == set(), r.stdout + r.stderr
    (profile / "workspace" / mj.DIRNAME).mkdir()            # leftover, unarchived mission state blocks a reinstall
    r = ctl(hh, tmp_path, "install")
    assert r.returncode == 2 and "unarchived mission state" in r.stdout and cron_ids(profile) == set()


def test_missions_commands_refuse_without_install_and_bad_usage(hh, tmp_path):
    r = ctl(hh, tmp_path, "missions", "enable")
    assert r.returncode == 2 and "not installed" in r.stdout and not (hh / "profiles/ruby/cron/jobs.json").exists()
    r = ctl(hh, tmp_path, "missions", "launch")
    assert r.returncode == 2 and "usage:" in r.stdout
    r = ctl(hh, tmp_path, "missions", "status")
    assert r.returncode == 0 and "not registered" in r.stdout
    assert not (hh / "profiles/ruby/workspace" / mj.DIRNAME).exists()
    # scripts/ruby_missions.py is the same operator surface
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "HERMES_HOME"}}
    env.update(HERMES_AGENT_DIR=str(AGENT), HOME=str(tmp_path / "userhome"), PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run([sys.executable, "-B", str(REPO / "scripts" / "ruby_missions.py"), "status",
                        "--hermes-home", str(hh)], capture_output=True, text=True, timeout=120, env=env)
    assert r.returncode == 0 and "not registered" in r.stdout, r.stdout + r.stderr