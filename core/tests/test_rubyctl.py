"""rubyctl round trip in a temporary HERMES_HOME (subprocess; uses Hermes' cron store API)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from child_env import WINDOWS, script_exe, venv_exe
from conftest import REPO, et

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
PY = venv_exe(AGENT, "python")

pytestmark = pytest.mark.skipif(not (AGENT / "cron" / "jobs.py").exists(), reason="Hermes agent not present")


FAKE_HERMES = """#!{python}
# Fake `hermes` CLI for tests. Records the call and mirrors the real enable/disable semantics: the plugin
# must resolve from $HERMES_HOME/plugins/<name> (exit 1 otherwise); enable moves it onto plugins.enabled
# and off plugins.disabled, disable the reverse (explicit disable wins at load time).
import os, sys
from pathlib import Path
import yaml
home = Path(os.environ["HERMES_HOME"])
with open(os.environ["FAKE_HERMES_LOG"], "a") as fh:
    fh.write(str(home) + " " + " ".join(sys.argv[1:]) + "\\n")
verb, name = sys.argv[2], sys.argv[3]
if not (home / "plugins" / name / "plugin.yaml").exists():
    print(f"No plugin named '{{name}}'.")
    sys.exit(1)
cfg = home / "config.yaml"
doc = (yaml.safe_load(cfg.read_text()) or {{}}) if cfg.exists() else {{}}
plugins = doc.setdefault("plugins", {{}})
enabled, disabled = set(plugins.get("enabled") or ()), set(plugins.get("disabled") or ())
if verb == "enable":
    enabled.add(name); disabled.discard(name)
else:
    enabled.discard(name); disabled.add(name)
plugins.update(enabled=sorted(enabled), disabled=sorted(disabled))
cfg.write_text(yaml.safe_dump(doc))
"""


def fake_hermes(home: Path) -> tuple[Path, Path]:
    exe = home / "fake-hermes"
    import shlex
    python = str(PY) if PY.exists() else sys.executable
    if WINDOWS:
        return script_exe(exe, FAKE_HERMES.format(python=python)), home / "fake-hermes.log"
    # A shebang cannot quote a Python path containing spaces. Keep the same CLI fixture.
    script = home / "fake-hermes.py"
    script.write_text(FAKE_HERMES.format(python=python))
    exe.write_text(f'#!/bin/sh\nexec {shlex.quote(python)} {shlex.quote(str(script))} "$@"\n')
    exe.chmod(0o755)
    return exe, home / "fake-hermes.log"


def ctl(home: Path, *args: str, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items()
           if k not in {"PYTHONPATH", "HERMES_HOME", "RUBY_DATA", "RUBY_MODE", "RUBY_NOW", "RUBY_GPU_LEASE"}}
    exe, log = fake_hermes(home)  # tests never run the real hermes CLI
    env.update({"RUBY_HERMES_BIN": str(exe), "FAKE_HERMES_LOG": str(log)})
    env.update(extra_env or {})
    exe = str(PY) if PY.exists() else sys.executable
    return subprocess.run([exe, str(REPO / "rubyctl.py"), *args, "--hermes-home", str(home)],
                          capture_output=True, text=True, timeout=120, cwd=str(home), env=env)


def run_installed_tick(profile: Path, now: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "RUBY_DATA", "RUBY_MODE", "RUBY_GPU_LEASE"}}
    env.update({"HERMES_HOME": str(profile), "RUBY_NOW": now})
    return subprocess.run([sys.executable, str(profile / "scripts" / "ruby_tick.py")], capture_output=True,
                          text=True, timeout=60, cwd=str(profile), env=env)


def cron_jobs(profile: Path) -> list[dict]:
    path = profile / "cron" / "jobs.json"
    return json.loads(path.read_text()).get("jobs", []) if path.exists() else []


def test_install_refused_without_profile(tmp_path):
    r = ctl(tmp_path, "install")
    assert r.returncode == 2 and "profile" in r.stdout.lower()
    assert not (tmp_path / "profiles").exists() and not (tmp_path / "cron").exists()


def test_round_trip(tmp_path):
    home = tmp_path
    profile = home / "profiles" / "ruby"
    profile.mkdir(parents=True)
    (profile / "workspace").mkdir()
    (profile / "workspace" / "notes.txt").write_text("unrelated agent file")

    r = ctl(home, "install", "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DRY RUN" in r.stdout and not (profile / "scripts").exists()

    r = ctl(home, "install")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "VERIFY OK" in r.stdout
    jobs = [j for j in cron_jobs(profile) if j["name"] == "[ruby] Tick"]
    assert len(jobs) == 1
    job = jobs[0]
    assert job["no_agent"] is True and job["deliver"] == "local" and job["enabled_toolsets"] == []
    assert job["script"] == "ruby_tick.py" and job["schedule"]["expr"] == "*/30 * * * *"
    assert (profile / "scripts" / "ruby_tick.py").exists() and (profile / "scripts" / "ruby" / "tick.py").exists()
    assert (profile / "scripts" / "ruby" / "collectors" / "calendar.py").exists()  # S2 subpackage ships
    # S5: digest job (no-agent, evening band), plugin copied into the ruby profile only and enabled there.
    dj = [j for j in cron_jobs(profile) if j["name"] == "[ruby] Shadow digest"]
    assert len(dj) == 1 and dj[0]["no_agent"] is True and dj[0]["script"] == "ruby_digest.py"
    assert dj[0]["schedule"]["expr"] == "*/30 19-22 * * *" and dj[0]["deliver"] == "local"
    assert (profile / "scripts" / "ruby_digest.py").exists()
    # S12: the overnight dream job (no-agent, overnight grid), Ruby's third job.
    dr = [j for j in cron_jobs(profile) if j["name"] == "[ruby] Dream"]
    assert len(dr) == 1 and dr[0]["no_agent"] is True and dr[0]["script"] == "ruby_dream.py"
    assert dr[0]["schedule"]["expr"] == "*/30 0-8,22-23 * * *" and dr[0]["deliver"] == "local"
    assert (profile / "scripts" / "ruby_dream.py").exists() and (profile / "scripts" / "ruby" / "dream.py").exists()
    assert len([j for j in cron_jobs(profile) if j["name"].startswith("[ruby]")]) == 3
    plug = profile / "plugins" / "ruby_feedback"
    assert (plug / "__init__.py").exists() and (plug / "plugin.yaml").exists()
    assert not (home / "plugins").exists(), "plugin must not be installed for the root/default profile"
    log = (home / "fake-hermes.log").read_text().splitlines()
    assert log == [f"{profile} plugins enable ruby_feedback"]
    assert "ruby_feedback" in (profile / "config.yaml").read_text()
    manifest = json.loads((profile / "workspace" / "manifest.json").read_text())
    assert manifest["jobs"]["tick"] == job["id"] and manifest["profile"] == "ruby"
    assert not (home / "cron").exists(), "root cron store must not be touched"

    assert "REFUSED" in ctl(home, "install").stdout  # second install refused

    r = ctl(home, "status")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "hold: off" in r.stdout
    assert "ruby 3 = 3" in r.stdout

    # A dream job removed behind rubyctl's back fails verify; upgrade re-creates exactly that job.
    store_doc = json.loads((profile / "cron" / "jobs.json").read_text())
    store_doc["jobs"] = [j for j in store_doc["jobs"] if j["name"] != "[ruby] Dream"]
    (profile / "cron" / "jobs.json").write_text(json.dumps(store_doc))
    r = ctl(home, "verify")
    assert r.returncode == 1 and "job missing: dream" in r.stdout
    r = ctl(home, "upgrade")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    assert len([j for j in cron_jobs(profile) if j["name"] == "[ruby] Dream"]) == 1

    # The installed copy runs standalone (cron's view: HERMES_HOME = profile home) and is silent.
    t = run_installed_tick(profile, et(2026, 11, 23, 9, 0).isoformat())
    assert t.returncode == 0 and t.stdout == "", t.stderr
    assert (profile / "workspace" / "ruby.db").exists() and (profile / "workspace" / "metrics" / "daily.json").exists()

    r = ctl(home, "hold")
    assert r.returncode == 0 and (profile / "workspace" / "HOLD").exists()
    assert "hold: ON" in ctl(home, "status").stdout
    t = run_installed_tick(profile, et(2026, 11, 23, 9, 30).isoformat())
    assert t.returncode == 0 and t.stdout == ""
    r = ctl(home, "unhold")
    assert r.returncode == 0 and not (profile / "workspace" / "HOLD").exists()

    r = ctl(home, "upgrade")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    assert list((profile / "cron" / "backups").glob("jobs-before-ruby-upgrade-*.json"))
    assert list((profile / "cron" / "backups").glob("jobs-before-ruby-*.json"))

    # Plugin disabled behind rubyctl's back is detected.
    cfg_text = (profile / "config.yaml").read_text()
    (profile / "config.yaml").write_text("plugins:\n  enabled: []\n")
    r = ctl(home, "status")
    assert r.returncode == 1 and "plugin not enabled" in r.stdout
    # Still on the allow-list but also on the deny-list: the loader skips it (explicit disable wins).
    (profile / "config.yaml").write_text("plugins:\n  enabled: [ruby_feedback]\n  disabled: [ruby_feedback]\n")
    r = ctl(home, "status")
    assert r.returncode == 1 and "plugin not enabled" in r.stdout
    (profile / "config.yaml").write_text(cfg_text)

    # Tampering is detected.
    (profile / "scripts" / "ruby" / "tick.py").write_text("# edited\n")
    r = ctl(home, "status")
    assert r.returncode == 1 and "VERIFY FAILED" in r.stdout
    assert ctl(home, "upgrade").returncode == 2  # edited since install -> refused without --force
    r = ctl(home, "upgrade", "--force")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout
    backups = list((profile / "workspace" / "upgrade-backups").rglob("tick.py"))
    assert backups and backups[0].read_text() == "# edited\n"

    r = ctl(home, "uninstall")
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout, r.stdout + r.stderr
    assert not [j for j in cron_jobs(profile) if j["name"].startswith("[ruby]")]
    assert not (profile / "scripts" / "ruby_tick.py").exists() and not (profile / "scripts" / "ruby").exists()
    assert not (profile / "plugins" / "ruby_feedback").exists()
    log = (home / "fake-hermes.log").read_text().splitlines()
    assert log[-1] == f"{profile} plugins disable ruby_feedback"
    plugins_cfg = (profile / "config.yaml").read_text()
    assert "disabled:\n  - ruby_feedback" in plugins_cfg and "enabled: []" in plugins_cfg, plugins_cfg
    assert not (profile / "workspace" / "ruby.db").exists()
    assert (profile / "workspace" / "notes.txt").read_text() == "unrelated agent file"
    archives = list((profile / "ruby-archive").glob("removed-*"))
    assert len(archives) == 1 and (archives[0] / "ruby.db").exists()
    assert ctl(home, "status").stdout.strip() == "not installed"
