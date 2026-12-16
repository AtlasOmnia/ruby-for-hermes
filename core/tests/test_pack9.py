"""pack9: ``rubyctl`` ships the opt-in ``ruby_model`` plugin with Ruby and never turns it on.

``install`` / ``upgrade`` / ``verify`` / ``uninstall`` cover ``plugins/ruby_model/`` beside ``ruby_feedback`` (manifest,
edit protection, upgrade backups, containment). Ruby never enables it and never writes its trust settings; it refuses
to place the files where Hermes would load them without the user's own step (a stale ``plugins.enabled`` entry, a
pre-opt-in config that Hermes' migration grandfathers, a copy in the root plugins dir), and uninstall takes it off
``plugins.enabled`` before removing it.

The journey test runs the files ``rubyctl install`` put in a synthetic profile through the installed Hermes
(``HERMES_AGENT_DIR``): its real plugin listing, loader, CLI, ``ctx.llm`` and cron ``run_job``, against a loopback
endpoint, every process under ``sandbox-exec`` with remote network denied. The user's enable is written into the
synthetic ``config.yaml`` (the real ``hermes plugins enable`` bootstraps Hermes' package runtime over the network). The
``rubyctl`` plugin CLI step is the semantic fake from ``test_rubyctl`` (the real CLI is never run by these tests).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from conftest import REPO
from test_model8 import (AGENT, LOOPBACK_ONLY, MODEL, RUN_JOB, SANDBOX, SEED, SETUP, Endpoint, _config, _json, _py,
                         last_tick, personal_snapshot, write_bills)
from test_rubyctl import FAKE_HERMES, PY

BASELINE = "cfbb71816a6e68d1f57a183f475a6da0b2ecf94b"   # pre-pack9 rubyctl (ruby_feedback only)
MODEL_FILES = ("ruby_model/__init__.py", "ruby_model/plugin.yaml")

pytestmark = pytest.mark.skipif(not (AGENT / "agent" / "plugin_llm.py").exists()
                                or not (AGENT / "cron" / "scheduler.py").exists() or not SANDBOX.exists(),
                                reason="installed Hermes (HERMES_AGENT_DIR) or sandbox-exec not present")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _fake(tmp: Path, *, side_effect: bool = False) -> Path:
    """test_rubyctl's semantic fake ``hermes plugins enable|disable``; *side_effect*: enabling ruby_feedback also
    puts ruby_model on the allow-list (what a config migration triggered by the CLI would do)."""
    src = FAKE_HERMES
    if side_effect:
        line = "    enabled.add(name); disabled.discard(name)\n"
        src = src.replace(line, line + "    if name == 'ruby_feedback': enabled.add('ruby_model')\n")
    exe = tmp / ("fake-hermes-se" if side_effect else "fake-hermes")
    exe.write_text(src.format(python=str(PY) if PY.exists() else sys.executable))
    exe.chmod(0o755)
    return exe


def _env(tmp: Path, **extra) -> dict:
    env = {"PATH": "/opt/homebrew/bin:/usr/bin:/bin", "HOME": str(tmp / "h"), "TMPDIR": str(tmp),
           "PYTHONDONTWRITEBYTECODE": "1", "HERMES_DISABLE_LAZY_INSTALLS": "1", "RUBY_NO_NETWORK": "1",
           "HERMES_AGENT_DIR": str(AGENT), "FAKE_HERMES_LOG": str(tmp / "fake-hermes.log")}
    env.update(extra)
    return {k: v for k, v in env.items() if v is not None}


def ctl(tmp: Path, root: Path | None, *args: str, rubyctl: Path = REPO / "rubyctl.py", fake: Path | None = None,
        **extra) -> subprocess.CompletedProcess:
    """rubyctl in a loopback-only sandbox; ``root=None`` runs it bare (no ``--hermes-home``)."""
    cmd = [str(SANDBOX), "-p", LOOPBACK_ONLY, sys.executable, str(rubyctl), *args]
    cmd += ["--hermes-home", str(root)] if root is not None else []
    return subprocess.run(cmd, capture_output=True, text=True, timeout=240, cwd=str(tmp),
                          env=_env(tmp, RUBY_HERMES_BIN=str(fake or _fake(tmp)), **extra))


def hermes(tmp: Path, *args: str, home: Path | None = None) -> subprocess.CompletedProcess:
    """The installed Hermes CLI, loopback only; *home* = HERMES_HOME (None: bare, the default root)."""
    return subprocess.run([str(SANDBOX), "-p", LOOPBACK_ONLY, str(AGENT / "venv" / "bin" / "hermes"), *args],
                          capture_output=True, text=True, timeout=240, cwd=str(tmp), stdin=subprocess.DEVNULL,
                          env=_env(tmp, HERMES_HOME=str(home) if home else None, COLUMNS="200"))


def cfg(profile: Path) -> dict:
    p = profile / "config.yaml"
    return (yaml.safe_load(p.read_text()) or {}) if p.exists() else {}


def lists(profile: Path) -> tuple[list, list]:
    plugins = cfg(profile).get("plugins") or {}
    return list(plugins.get("enabled") or []), list(plugins.get("disabled") or [])


def user_enables(profile: Path, *, trust: bool = True) -> None:
    """The user's own step (docs/HERMES-MODEL.md): ruby_model on plugins.enabled plus the trust block."""
    doc = cfg(profile)
    plugins = doc.setdefault("plugins", {})
    plugins["enabled"] = sorted(set(plugins.get("enabled") or []) | {"ruby_model"})
    plugins["disabled"] = [n for n in plugins.get("disabled") or [] if n != "ruby_model"]
    if trust:
        plugins.setdefault("entries", {})["ruby_model"] = {"llm": {
            "allow_provider_override": True, "allowed_providers": ["custom"], "allow_model_override": True,
            "allowed_models": [MODEL]}}
    (profile / "config.yaml").write_text(yaml.safe_dump(doc))


def new_root(tmp: Path, config: str | None = None) -> tuple[Path, Path]:
    root = tmp / "h" / ".hermes"
    profile = root / "profiles" / "ruby"
    (profile / "workspace").mkdir(parents=True)
    if config is not None:
        (profile / "config.yaml").write_text(config)
    return root, profile


def manifest(profile: Path) -> dict:
    return json.loads((profile / "workspace" / "manifest.json").read_text())


def fake_calls(tmp: Path) -> list[str]:
    log = tmp / "fake-hermes.log"
    return [" ".join(line.split()[-3:]) for line in log.read_text().splitlines()] if log.exists() else []


# ---------------------------------------------------------------- lifecycle: install, edit, upgrade, uninstall

def test_lifecycle_ships_the_model_plugin_off_and_keeps_every_protection(tmp_path):
    root, profile = new_root(tmp_path)
    r = ctl(tmp_path, root, "install", "--dry-run")
    assert r.returncode == 0 and "plugin ruby_model: files only, NOT enabled" in r.stdout, r.stdout + r.stderr
    assert not (profile / "plugins").exists()

    r = ctl(tmp_path, root, "install")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    plug = profile / "plugins"
    for rel in MODEL_FILES:
        assert _sha(plug / rel) == _sha(REPO / "plugins" / rel) == manifest(profile)["files"][str(plug / rel)]
    assert lists(profile) == (["ruby_feedback"], []) and "ruby_model" not in json.dumps(cfg(profile))
    assert fake_calls(tmp_path) == ["plugins enable ruby_feedback"]           # rubyctl never enables ruby_model
    assert f"plugin ruby_model (opt-in): installed, NOT enabled" in r.stdout
    assert f"HERMES_HOME={profile} hermes plugins enable ruby_model" in r.stdout
    assert not (root / "plugins").exists() and not (root / "config.yaml").exists()   # root profile untouched

    # Edit protection: verify flags the change, upgrade refuses, --force backs up the edit and restores the file.
    init = plug / "ruby_model" / "__init__.py"
    init.write_text(init.read_text() + "\n# local edit\n")
    r = ctl(tmp_path, root, "status")
    assert r.returncode == 1 and f"file missing/changed: {init}" in r.stdout, r.stdout
    r = ctl(tmp_path, root, "upgrade")
    assert r.returncode == 2 and f"edited since install: {init}" in r.stdout, r.stdout
    r = ctl(tmp_path, root, "upgrade", "--force")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    (backup,) = (profile / "workspace" / "upgrade-backups").glob("*/plugins/ruby_model/__init__.py")
    assert backup.read_text().endswith("# local edit\n") and _sha(init) == _sha(REPO / "plugins" / MODEL_FILES[0])
    assert "ruby_model" not in lists(profile)[0]

    # The user's own enable + trust: reported, kept by upgrade, never written by Ruby.
    user_enables(profile)
    r = ctl(tmp_path, root, "upgrade")
    assert r.returncode == 0 and "plugin ruby_model (opt-in): enabled by you; trust settings present" in r.stdout
    assert "ruby_model" in lists(profile)[0]

    # Uninstall: off plugins.enabled through the CLI before the files go; the user's trust block is left and named.
    r = ctl(tmp_path, root, "uninstall")
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout, r.stdout + r.stderr
    assert "plugins disable ruby_model" in fake_calls(tmp_path)
    assert not (plug / "ruby_model").exists() and not (plug / "ruby_feedback").exists()
    assert "ruby_model" not in lists(profile)[0] and "NOTE: your trust settings plugins.entries.ruby_model" in r.stdout
    assert not (root / "plugins").exists()

    # Reinstall: files back, still off (the disable left it on the deny-list; nothing re-enables it).
    r = ctl(tmp_path, root, "install")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "installed, NOT enabled" in r.stdout, r.stdout
    assert "ruby_model" not in lists(profile)[0]
    assert fake_calls(tmp_path).count("plugins enable ruby_model") == 0


# ---------------------------------------------------------------- refusals before anything is written

def test_hermes_migration_grandfathers_a_pre_opt_in_profile_and_rubyctl_refuses_it(tmp_path):
    """Characterize the real Hermes migration, then prove rubyctl refuses exactly that config."""
    probe = tmp_path / "probe" / "profiles" / "ruby"
    shutil.copytree(REPO / "plugins" / "ruby_model", probe / "plugins" / "ruby_model")
    code = """
        import json
        from hermes_cli.config import migrate_config
        from hermes_cli.plugins_discovery import _get_enabled_plugins
        migrate_config(interactive=False, quiet=True)
        print(json.dumps(sorted(_get_enabled_plugins() or [])))
    """
    seen = {}
    for label, text in (("v20", "model:\n  provider: auto\n_config_version: 20\n"),
                        ("unversioned", "model:\n  provider: auto\n")):
        (probe / "config.yaml").write_text(text)
        seen[label] = _json(_py(tmp_path, probe, code, path=[AGENT]))
    assert seen == {"v20": ["ruby_model"], "unversioned": []}, seen       # Hermes enables it on its own at v20

    root, profile = new_root(tmp_path / "a", "model:\n  provider: auto\n_config_version: 20\n")
    r = ctl(tmp_path / "a", root, "install")
    assert r.returncode == 2 and "predates Hermes' opt-in plugins (_config_version 20)" in r.stdout, r.stdout
    assert not (profile / "plugins").exists() and not (profile / "workspace" / "manifest.json").exists()
    root, profile = new_root(tmp_path / "b", "model:\n  provider: auto\n")   # unversioned: not grandfathered
    r = ctl(tmp_path / "b", root, "install")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "ruby_model" not in lists(profile)[0], r.stdout


def test_stale_enable_and_root_copy_are_refused_until_cleared(tmp_path):
    root, profile = new_root(tmp_path, "plugins:\n  enabled: [ruby_model]\n")
    r = ctl(tmp_path, root, "install")
    assert r.returncode == 2 and "ruby_model is on plugins.enabled" in r.stdout, r.stdout
    assert not (profile / "plugins").exists() and not (profile / "workspace" / "manifest.json").exists()
    # `rubyctl uninstall` without a manifest clears the stale entry through the CLI (files restored only for the call).
    r = ctl(tmp_path, root, "uninstall")
    assert r.returncode == 0 and "stale ruby_model entry disabled" in r.stdout, r.stdout + r.stderr
    assert "ruby_model" not in lists(profile)[0] and not (profile / "plugins" / "ruby_model").exists()

    (root / "plugins" / "ruby_model").mkdir(parents=True)                     # the root profile would load it
    r = ctl(tmp_path, root, "install")
    assert r.returncode == 2 and "ruby_model is in the root plugins dir" in r.stdout, r.stdout
    assert not (profile / "workspace" / "manifest.json").exists()
    shutil.rmtree(root / "plugins")
    r = ctl(tmp_path, root, "install")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    (root / "plugins" / "ruby_model").mkdir(parents=True)
    r = ctl(tmp_path, root, "status")
    assert r.returncode == 1 and "ruby_model is in the root plugins dir" in r.stdout
    r = ctl(tmp_path, root, "upgrade")
    assert r.returncode == 2 and "REFUSED (nothing was changed)" in r.stdout


def test_a_side_effect_enable_during_install_is_undone(tmp_path):
    root, profile = new_root(tmp_path)
    r = ctl(tmp_path, root, "install", fake=_fake(tmp_path, side_effect=True))
    assert "ruby_model was enabled as a side effect of this command; disabled again" in r.stdout, r.stdout
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "ruby_model" not in lists(profile)[0]


def test_symlinked_model_plugin_dir_is_refused(tmp_path):
    root, profile = new_root(tmp_path)
    assert ctl(tmp_path, root, "install").returncode == 0
    plug = profile / "plugins" / "ruby_model"
    elsewhere = tmp_path / "outside-plugin"
    plug.rename(elsewhere)
    plug.symlink_to(elsewhere, target_is_directory=True)
    before = {p.name: p.read_bytes() for p in elsewhere.iterdir()}
    for args in (("upgrade",), ("uninstall",)):
        r = ctl(tmp_path, root, *args)
        assert r.returncode == 2 and "REFUSED" in r.stdout and "link" in r.stdout, (args, r.stdout)
    assert {p.name: p.read_bytes() for p in elsewhere.iterdir()} == before


# ---------------------------------------------------------------- legacy install and rollback

def test_legacy_install_upgrades_to_the_model_plugin_off_and_old_rubyctl_fails_closed(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    arch = subprocess.run(["git", "-C", str(REPO.parent), "archive", BASELINE, "core"], capture_output=True,
                          timeout=120)
    if arch.returncode != 0:
        pytest.skip(f"baseline {BASELINE[:7]} not in this clone")
    subprocess.run(["tar", "-x", "-C", str(base)], input=arch.stdout, check=True, timeout=120)
    old = base / "core" / "rubyctl.py"
    root, profile = new_root(tmp_path)
    r = ctl(tmp_path, root, "install", rubyctl=old)
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    assert not (profile / "plugins" / "ruby_model").exists()                 # the legacy layout

    r = ctl(tmp_path, root, "status")
    assert r.returncode == 1 and "missing [" in r.stdout and "ruby_model/__init__.py" in r.stdout, r.stdout
    r = ctl(tmp_path, root, "upgrade", "--dry-run")
    assert r.returncode == 0 and "ruby_model/__init__.py" in r.stdout and "NOT enabled; left off" in r.stdout
    r = ctl(tmp_path, root, "upgrade")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    assert (profile / "plugins" / "ruby_model" / "plugin.yaml").exists() and "ruby_model" not in lists(profile)[0]

    # Rolling back with the pre-pack9 rubyctl: it cannot account for the new files, so it changes nothing.
    snap = {str(p): p.read_bytes() for p in profile.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    for args in (("uninstall",), ("upgrade", "--force")):
        r = ctl(tmp_path, root, *args, rubyctl=old)
        assert r.returncode == 2 and "outside the Ruby profile" in r.stdout, (args, r.stdout)
    assert {str(p): p.read_bytes() for p in profile.rglob("*") if p.is_file() and "__pycache__" not in p.parts} == snap
    r = ctl(tmp_path, root, "uninstall")                                      # the pack9 rubyctl removes it cleanly
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout and not (profile / "plugins" / "ruby_model").exists()


# ---------------------------------------------------------------- the installed plugin through the real host

class Journey:
    def __init__(self, tmp: Path, endpoint: Endpoint):
        from datetime import datetime, timedelta
        from conftest import ET
        self.tmp, self.endpoint, self.cards = tmp, endpoint, 0
        day = datetime.now(ET).date() + timedelta(days=1)
        self.slots = (datetime(day.year, day.month, day.day, 9, 0, tzinfo=ET) + timedelta(hours=h) for h in range(10))
        self.root, self.profile = new_root(tmp, _config(endpoint.port, enabled=False, trust=False))
        ws = self.profile / "workspace"
        personal_snapshot(ws)   # privacy10: the route is potentially remote; Kanban (WORK) is never sent
        (ws / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", "offline_grace_s": 0}))

    def py(self, code: str, path: list, home: Path | None = None, **extra) -> subprocess.CompletedProcess:
        return _py(self.tmp, home or self.profile, code, path=path, **extra)

    def fire(self) -> dict:
        jobs = json.loads((self.profile / "cron" / "jobs.json").read_text())["jobs"]
        (job,) = [j["id"] for j in jobs if j["name"] == "[ruby] Tick"]
        self.cards += 1
        slot = next(self.slots)
        write_bills(self.profile / "workspace", self.cards, slot.date())
        before = len(self.endpoint.requests)
        run = _json(self.py(f"JOB = {job!r}\n" + RUN_JOB, [AGENT], RUBY_NOW=slot.isoformat()))
        assert run["ok"] is True and run["final"] == "[SILENT]", run
        out = {**last_tick(self.profile / "workspace"), "calls": len(self.endpoint.requests) - before}
        print(json.dumps({"fire": out}))
        return out


@pytest.fixture
def endpoint():
    e = Endpoint()
    yield e
    e.close()


def _row(listing: str) -> str | None:
    return next((line for line in listing.splitlines() if "│ ruby_model " in line), None)


def test_installed_plugin_runs_the_tick_through_the_real_loader_only_after_the_users_enable(tmp_path, endpoint):
    w = Journey(tmp_path, endpoint)
    r = ctl(tmp_path, w.root, "install")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    installed = w.profile / "plugins" / "ruby_model"
    assert {f"ruby_model/{p.name}" for p in installed.iterdir()} == set(MODEL_FILES)
    assert all(_sha(w.profile / "plugins" / rel) == _sha(REPO / "plugins" / rel) for rel in MODEL_FILES)

    # The documented profile-scoped forms find the installed copy; bare `hermes` (the root profile) does not.
    by_flag, by_home, bare = (hermes(tmp_path, "-p", "ruby", "plugins", "list"),
                              hermes(tmp_path, "plugins", "list", home=w.profile), hermes(tmp_path, "plugins", "list"))
    assert by_flag.returncode == by_home.returncode == bare.returncode == 0, by_flag.stderr + bare.stderr
    assert "not enabled" in _row(by_flag.stdout) and "user" in _row(by_flag.stdout), by_flag.stdout
    assert "not enabled" in _row(by_home.stdout) and _row(bare.stdout) is None, bare.stdout

    saved = _json(w.py(SETUP, [w.profile / "scripts", AGENT]))
    assert saved["model"] == "selected" and saved["permit"] == "granted", saved

    # Installed, choice saved and permitted, but not enabled by the user: no command, no request, no fallback.
    off = w.fire()
    assert off["calls"] == 0 and (off["decision"], off["reason"]) == ("held", "provider:model:host_capability_missing")

    # The user's enable + trust: the exact installed copy, loaded by Hermes, serves the tick (one loopback request).
    user_enables(w.profile)
    on = w.fire()
    assert on["calls"] == 1 and on["decision"] == "model_silent", on
    assert endpoint.requests[-1]["model"] == MODEL
    probe = """
        import json
        from hermes_cli.plugins import discover_plugins, get_plugin_manager
        discover_plugins()
        p = get_plugin_manager()._plugins["ruby_model"]
        print(json.dumps({"path": str(p.manifest.path), "source": p.manifest.source, "enabled": p.enabled}))
    """
    loaded = _json(w.py(probe, [AGENT]))
    assert Path(loaded["path"]).resolve() == installed.resolve() and loaded["source"] == "user" and loaded["enabled"]

    # The root profile never has the command, even with the same choice saved in the ruby profile.
    root_tick = hermes(tmp_path, "ruby-model", "tick", home=w.root)
    assert root_tick.returncode != 0 and "'ruby-model' is not a `hermes` command" in root_tick.stderr + root_tick.stdout

    # Bare rubyctl (no --hermes-home, as documented) finds this profile from HOME.
    r = ctl(tmp_path, None, "status")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and str(w.profile) in r.stdout, r.stdout + r.stderr
    assert "plugin ruby_model (opt-in): enabled by you; trust settings present" in r.stdout

    # Uninstall: plugin off the allow-list and gone; `hermes -p ruby ruby-model tick` no longer exists.
    assert ctl(tmp_path, w.root, "uninstall").returncode == 0
    assert "ruby_model" not in lists(w.profile)[0] and not installed.exists()
    gone = hermes(tmp_path, "-p", "ruby", "ruby-model", "tick")
    assert gone.returncode != 0 and "'ruby-model' is not a `hermes` command" in gone.stderr + gone.stdout
    assert len(endpoint.requests) == 1
