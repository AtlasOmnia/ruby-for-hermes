"""rubyctl against the REAL ``hermes plugins enable|disable`` CLI in a temporary HERMES_HOME.

The fake CLI in test_rubyctl.py cannot catch ordering bugs: the real ``disable`` must resolve the plugin
from its directory, so removing files first leaves ``ruby_feedback`` enabled in the profile config.
Nothing here touches a real Hermes home: every call runs with HERMES_HOME = a tmp_path profile.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from child_env import venv_exe
from conftest import REPO

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
PY, HERMES = venv_exe(AGENT, "python"), venv_exe(AGENT, "hermes")
PLUGIN = "ruby_feedback"

pytestmark = pytest.mark.skipif(not (HERMES.exists() and (AGENT / "cron" / "jobs.py").exists()),
                                reason="real Hermes CLI not present")

_DROP = {"PYTHONPATH", "HERMES_HOME", "RUBY_DATA", "RUBY_MODE", "RUBY_NOW", "RUBY_GPU_LEASE", "RUBY_HERMES_BIN"}


def ctl(home: Path, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in _DROP}
    exe = str(PY) if PY.exists() else sys.executable
    return subprocess.run([exe, str(REPO / "rubyctl.py"), *args, "--hermes-home", str(home)],
                          capture_output=True, text=True, timeout=300, cwd=str(home), env=env)


def hermes(profile: Path, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in _DROP}
    env["HERMES_HOME"] = str(profile)
    return subprocess.run([str(HERMES), *args], capture_output=True, text=True, timeout=120, cwd=str(profile),
                          env=env, stdin=subprocess.DEVNULL)


def lists(profile: Path) -> tuple[list, list]:
    cfg = profile / "config.yaml"
    doc = (yaml.safe_load(cfg.read_text()) or {}) if cfg.exists() else {}
    plugins = doc.get("plugins") or {}
    return list(plugins.get("enabled") or []), list(plugins.get("disabled") or [])


def effectively_enabled(profile: Path) -> bool:
    """The loader's rule: on the allow-list and not on the deny-list (explicit disable wins)."""
    enabled, disabled = lists(profile)
    return PLUGIN in enabled and PLUGIN not in disabled


@pytest.fixture
def home(tmp_path):
    (tmp_path / "profiles" / "ruby").mkdir(parents=True)
    return tmp_path


def _install(home: Path) -> Path:
    profile = home / "profiles" / "ruby"
    r = ctl(home, "install")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    assert effectively_enabled(profile)
    return profile


def test_real_cli_uninstall_disables_plugin_and_removes_files(home):
    profile = _install(home)
    r = ctl(home, "status")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and f"plugin {PLUGIN}: enabled" in r.stdout
    r = ctl(home, "uninstall")
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout, r.stdout + r.stderr
    assert not effectively_enabled(profile), lists(profile)
    assert PLUGIN not in lists(profile)[0]
    assert not (profile / "plugins" / PLUGIN).exists()
    assert not (home / "plugins").exists() and not (home / "config.yaml").exists(), "root home untouched"


def test_real_cli_double_uninstall_is_clean(home):
    profile = _install(home)
    assert ctl(home, "uninstall").returncode == 0
    before = (profile / "config.yaml").read_text()
    r = ctl(home, "uninstall")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (profile / "config.yaml").read_text() == before
    assert not effectively_enabled(profile) and not (profile / "plugins" / PLUGIN).exists()


def test_real_cli_uninstall_after_manual_plugin_dir_deletion(home):
    profile = _install(home)
    shutil.rmtree(profile / "plugins" / PLUGIN)
    r = ctl(home, "uninstall")
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout, r.stdout + r.stderr
    assert not effectively_enabled(profile), lists(profile)
    assert not (profile / "plugins" / PLUGIN).exists()


def test_real_cli_uninstall_cleans_stale_enabled_entry_without_manifest(home):
    """A config still listing the plugin after its files and manifest are gone (e.g. left by an older
    rubyctl) is cleaned up through the supported CLI, not reported as 'nothing to uninstall'."""
    profile = _install(home)
    assert ctl(home, "uninstall").returncode == 0
    assert hermes(profile, "plugins", "list").returncode == 0
    # Reproduce the pre-fix end state through the supported CLI: plugin enabled, files and manifest gone.
    shutil.copytree(REPO / "plugins" / PLUGIN, profile / "plugins" / PLUGIN,
                    ignore=shutil.ignore_patterns("__pycache__"))
    assert hermes(profile, "plugins", "enable", PLUGIN).returncode == 0
    shutil.rmtree(profile / "plugins" / PLUGIN)
    assert effectively_enabled(profile)
    r = ctl(home, "uninstall")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not effectively_enabled(profile), lists(profile)
    assert not (profile / "plugins" / PLUGIN).exists()


def test_real_cli_reinstall_and_upgrade_keep_plugin_enabled(home):
    profile = _install(home)
    r = ctl(home, "upgrade")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and effectively_enabled(profile), r.stdout + r.stderr
    # Disabled behind rubyctl's back (lands on the deny-list): verify fails, upgrade re-enables.
    assert hermes(profile, "plugins", "disable", PLUGIN).returncode == 0
    assert PLUGIN in lists(profile)[1]
    r = ctl(home, "status")
    assert r.returncode == 1 and "plugin not enabled" in r.stdout
    r = ctl(home, "upgrade")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    assert effectively_enabled(profile)
    # Uninstall then a fresh install re-enables despite the deny-list entry the uninstall left.
    assert ctl(home, "uninstall").returncode == 0
    _install(home)
