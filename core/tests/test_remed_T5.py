"""T5 remediation: rubyctl names an incompatible Hermes before any mutation, and its installer stays inside the profile.

* Compatibility: install / upgrade / reschedule refuse and status / verify report a Hermes whose ``cron.jobs`` lacks a
  function Ruby uses or offers it with a call shape Ruby does not support (``ruby.ideas.cron_capability`` plus the
  calls rubyctl itself makes), before any file, job, plugin or manifest write.
* Confinement: manifest entries that escape the profile (absolute outside paths, ``..``), symlinked plugin or package
  directories and redirected Hermes homes (including ``hands`` and ``goals``) are refused with every outside
  sentinel byte-for-byte unchanged.
* A valid synthetic install / status / uninstall round trip still works on the supplied host.

Synthetic temporary homes only; the real ``hermes`` CLI is never run (``test_rubyctl.fake_hermes``); offline."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO
from test_rubyctl import AGENT, PY, cron_jobs, ctl, fake_hermes

pytestmark = pytest.mark.skipif(not (AGENT / "cron" / "jobs.py").exists(), reason="Hermes agent not present")

STRIP = {"PYTHONPATH", "HERMES_HOME", "RUBY_DATA", "RUBY_MODE", "RUBY_NOW", "RUBY_GPU_LEASE"}


def tree(root: Path) -> dict:
    """Every entry under *root* (links recorded, never followed); the fake CLI and its log are test plumbing."""
    out = {}
    for dp, dns, fns in os.walk(root):
        for n in dns + fns:
            if n.startswith("fake-hermes"):
                continue
            p = Path(dp) / n
            rel = p.relative_to(root).as_posix()
            if p.is_symlink():
                out[rel] = ("link", os.readlink(p))
            elif p.is_dir():
                out[rel] = ("dir",)
            else:
                out[rel] = ("file", p.read_bytes())
    return out


def ctl_at(home_arg: Path, tools: Path, *args: str, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    """rubyctl with ``--hermes-home home_arg``; the fake CLI lives in *tools*, so a redirected home gets no write."""
    tools.mkdir(parents=True, exist_ok=True)
    exe, log = fake_hermes(tools)
    env = {k: v for k, v in os.environ.items() if k not in STRIP}
    env.update({"RUBY_HERMES_BIN": str(exe), "FAKE_HERMES_LOG": str(log)}, **(extra_env or {}))
    py = str(PY) if PY.exists() else sys.executable
    return subprocess.run([py, str(REPO / "rubyctl.py"), *args, "--hermes-home", str(home_arg)],
                          capture_output=True, text=True, timeout=120, cwd=str(tools), env=env)


def new_profile(home: Path) -> Path:
    profile = home / "profiles" / "ruby"
    (profile / "workspace").mkdir(parents=True)
    (profile / "workspace" / "notes.txt").write_text("unrelated agent file")
    return profile


def installed(home: Path) -> Path:
    profile = new_profile(home)
    r = ctl(home, "install")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    return profile


def outside_sentinels(root: Path) -> Path:
    out = root / "outside"
    (out / "nested").mkdir(parents=True)
    (out / "sentinel.txt").write_text("outside sentinel: must never change")
    (out / "nested" / "keep.bin").write_bytes(bytes(range(256)))
    return out


def manifest_path(profile: Path) -> Path:
    return profile / "workspace" / "manifest.json"


def ruby_job_ids(profile: Path) -> set:
    return {j["id"] for j in cron_jobs(profile) if j["name"].startswith("[ruby]")}


# ---------------------------------------------------------------- the valid round trip (either supported host)

def test_synthetic_round_trip_leaves_outside_untouched(tmp_path):
    home = tmp_path / "home"
    out = outside_sentinels(tmp_path)
    before = tree(out)
    profile = installed(home)
    r = ctl(home, "status")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "INCOMPATIBLE" not in r.stdout, r.stdout + r.stderr
    assert len(ruby_job_ids(profile)) == 3
    r = ctl(home, "uninstall")
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout, r.stdout + r.stderr
    assert not ruby_job_ids(profile) and not (profile / "scripts" / "ruby").exists()
    assert (profile / "workspace" / "notes.txt").read_text() == "unrelated agent file"
    assert ctl(home, "status").stdout.strip() == "not installed"
    assert tree(out) == before


# ---------------------------------------------------------------- incompatible Hermes: named before any mutation

SHIM_INIT = """import sys
REAL = {real!r}
if REAL not in sys.path:
    sys.path.append(REAL)          # hermes_constants, agent, utils, ... from the real checkout
__path__.append(REAL + "/cron")    # cron.<sibling> modules from the real checkout
"""

SHIM_JOBS = """_REAL = {real_jobs!r}
exec(compile(open(_REAL, encoding="utf-8").read(), _REAL, "exec"))   # the real module, then one drifted name
{override}
"""

SHAPES = {
    # passes Ideas' create_job interface but not rubyctl's paused/paused_reason create
    "create_job": "def create_job(prompt, schedule, name=None, deliver=None, script=None, enabled_toolsets=None,\n"
                  "               no_agent=False, failure_deliver=None, catch_up=None, timezone=None,\n"
                  "               attach_to_session=None, grace_minutes=None):\n"
                  "    raise AssertionError('incompatible create_job was called')\n",
    "parse_schedule": "def parse_schedule(schedule, zone):\n    raise AssertionError('called')\n",
    "update_job": "def update_job(job_id):\n    raise AssertionError('called')\n",
    "get_job": "del get_job\n",
}


def shim_agent(root: Path, name: str) -> Path:
    agent = root / f"agent-{name}"
    (agent / "cron").mkdir(parents=True)
    (agent / "cron" / "__init__.py").write_text(SHIM_INIT.format(real=str(AGENT)))
    (agent / "cron" / "jobs.py").write_text(SHIM_JOBS.format(real_jobs=str(AGENT / "cron" / "jobs.py"),
                                                             override=SHAPES[name]))
    return agent


@pytest.mark.parametrize("name", sorted(SHAPES))
def test_incompatible_hermes_refused_before_install(tmp_path, name):
    home = tmp_path / "home"
    profile = new_profile(home)
    env = {"HERMES_AGENT_DIR": str(shim_agent(tmp_path, name))}
    before = tree(home)
    for args in (("install", "--dry-run"), ("install",), ("install", "--activate")):
        r = ctl(home, *args, extra_env=env)
        assert r.returncode == 2, (args, r.stdout + r.stderr)
        assert "incompatible Hermes" in r.stdout and f"cron.jobs.{name}" in r.stdout, r.stdout + r.stderr
        assert "Nothing was changed" in r.stdout and "Traceback" not in r.stderr
        assert tree(home) == before, args
    assert not manifest_path(profile).exists() and not (profile / "scripts").exists()
    assert not (profile / "plugins").exists() and not (profile / "cron").exists()
    assert not (home / "fake-hermes.log").exists(), "the plugin CLI must not run"


@pytest.mark.parametrize("name", sorted(SHAPES))
def test_incompatible_hermes_reported_by_status_and_refused_by_mutators(tmp_path, name):
    home = tmp_path / "home"
    profile = installed(home)
    env = {"HERMES_AGENT_DIR": str(shim_agent(tmp_path, name))}
    before = tree(home)
    for cmd in ("status", "verify"):
        r = ctl(home, cmd, extra_env=env)
        assert r.returncode == 1, (cmd, r.stdout + r.stderr)
        assert "INCOMPATIBLE Hermes" in r.stdout and f"cron.jobs.{name}" in r.stdout and "VERIFY OK" not in r.stdout
    for args in (("upgrade",), ("upgrade", "--force"), ("reschedule",), ("reschedule", "--dry-run")):
        r = ctl(home, *args, extra_env=env)
        assert r.returncode == 2 and "incompatible Hermes" in r.stdout, (args, r.stdout + r.stderr)
    assert tree(home) == before
    r = ctl(home, "status")   # the supplied host is still fine with the same install
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    assert len(ruby_job_ids(profile)) == 3


@pytest.mark.parametrize("jobs_py", ["", "raise ImportError('synthetic: this Hermes has no cron store API')\n"],
                         ids=["empty-module", "import-error"])
def test_missing_cron_api_is_a_clean_refusal(tmp_path, jobs_py):
    home = tmp_path / "home"
    profile = new_profile(home)
    agent = tmp_path / "agent-missing"
    (agent / "cron").mkdir(parents=True)
    (agent / "cron" / "__init__.py").write_text("")
    (agent / "cron" / "jobs.py").write_text(jobs_py)   # present, so the import never falls back to another checkout
    before = tree(home)
    for args in (("install", "--dry-run"), ("install",)):
        r = ctl(home, *args, extra_env={"HERMES_AGENT_DIR": str(agent)})
        assert r.returncode == 2 and "incompatible Hermes" in r.stdout and "Traceback" not in r.stderr, \
            r.stdout + r.stderr
        assert tree(home) == before and not manifest_path(profile).exists()


# ---------------------------------------------------------------- manifest escapes

def _add_manifest_files(profile: Path, entries: dict) -> bytes:
    m = manifest_path(profile)
    original = m.read_bytes()
    doc = json.loads(original)
    doc["files"].update(entries)
    m.write_text(json.dumps(doc, indent=1))
    return original


def _escapes(profile: Path, out: Path) -> dict:
    sha = __import__("hashlib").sha256
    traversal = str(profile / "scripts") + "/../../../../outside/nested/keep.bin"
    return {str(out / "sentinel.txt"): sha((out / "sentinel.txt").read_bytes()).hexdigest(),
            traversal: sha((out / "nested" / "keep.bin").read_bytes()).hexdigest()}


@pytest.mark.parametrize("cmd", [("uninstall",), ("uninstall", "--dry-run"), ("upgrade",), ("upgrade", "--force")])
def test_manifest_escape_refused_with_outside_unchanged(tmp_path, cmd):
    home = tmp_path / "home"
    out = outside_sentinels(tmp_path)
    profile = installed(home)
    original = _add_manifest_files(profile, _escapes(profile, out))
    outside_before, home_before, jobs = tree(out), tree(home), ruby_job_ids(profile)
    r = ctl(home, *cmd)
    assert r.returncode == 2 and "REFUSED" in r.stdout and "outside the Ruby profile" in r.stdout, \
        r.stdout + r.stderr
    assert tree(out) == outside_before
    assert tree(home) == home_before and ruby_job_ids(profile) == jobs
    r = ctl(home, "verify")
    assert r.returncode == 1 and "outside the Ruby profile" in r.stdout
    manifest_path(profile).write_bytes(original)   # repaired manifest: the normal uninstall still completes
    r = ctl(home, "uninstall")
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout, r.stdout + r.stderr
    assert tree(out) == outside_before


# ---------------------------------------------------------------- symlinked plugin / package directories

def hermes_layout(profile: Path) -> None:
    """Import Hermes' cron store for *profile*, as rubyctl does first: some Hermes versions then create their own
    standard folders and ``SOUL.md`` there. Done before a snapshot, any later change is Ruby's."""
    env = {k: v for k, v in os.environ.items() if k not in STRIP}
    env.update({"HERMES_HOME": str(profile), "PYTHONPATH": str(AGENT)})
    subprocess.run([str(PY) if PY.exists() else sys.executable, "-c", "from cron import jobs"], check=True,
                   capture_output=True, timeout=120, cwd=str(profile), env=env)


@pytest.mark.parametrize("rel", ["plugins", "plugins/ruby_feedback", "scripts/ruby/collectors"])
def test_install_refuses_symlinked_target_dir(tmp_path, rel):
    home = tmp_path / "home"
    out = outside_sentinels(tmp_path)
    profile = new_profile(home)
    hermes_layout(profile)
    link = profile / rel
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(out, target_is_directory=True)
    outside_before, home_before = tree(out), tree(home)
    for args in (("install", "--dry-run"), ("install",)):
        r = ctl(home, *args)
        assert r.returncode == 2 and "REFUSED" in r.stdout and "link" in r.stdout, (args, r.stdout + r.stderr)
        assert tree(out) == outside_before and tree(home) == home_before
    assert not manifest_path(profile).exists() and not (profile / "cron" / "jobs.json").exists()


def test_uninstall_refuses_plugin_dir_swapped_for_link(tmp_path):
    home = tmp_path / "home"
    profile = installed(home)
    plug = profile / "plugins" / "ruby_feedback"
    elsewhere = tmp_path / "outside-plugin"
    plug.rename(elsewhere)   # same names outside: an unlink through the link would delete these
    plug.symlink_to(elsewhere, target_is_directory=True)
    outside_before, home_before, jobs = tree(elsewhere), tree(home), ruby_job_ids(profile)
    r = ctl(home, "uninstall")
    assert r.returncode == 2 and "REFUSED" in r.stdout and "link" in r.stdout, r.stdout + r.stderr
    assert tree(elsewhere) == outside_before and tree(home) == home_before and ruby_job_ids(profile) == jobs
    r = ctl(home, "status")
    assert r.returncode == 1 and "link" in r.stdout


# ---------------------------------------------------------------- redirected Hermes homes (hands / goals too)

def _real_home_with_goals(root: Path) -> Path:
    from ruby import goals, store
    real = root / "real-home"
    ws = real / "profiles" / "ruby" / "workspace"
    (ws / "controls").mkdir(parents=True)
    conn = store.open_store(ws)
    conn.executescript(goals.DDL)
    conn.close()
    (ws / "controls" / "goals.json").write_text('{"schema": "ruby-goals/v1", "mode": "on"}')
    for rel in ("scripts", "workspace", "cron"):
        (real / "profiles" / "ruby-hands" / rel).mkdir(parents=True)
    return real


REDIRECTED = [("install",), ("status",), ("uninstall",), ("hands", "install"), ("hands", "status"),
              ("hands", "uninstall"), ("hands", "undo", "u" + "0" * 31),
              ("goals", "create", "--title", "Run a 10k", "--category", "health"), ("goals", "list")]


@pytest.mark.parametrize("args", REDIRECTED, ids=lambda a: "-".join(a[:2]))
def test_redirected_home_refused_with_outside_unchanged(tmp_path, args):
    real = _real_home_with_goals(tmp_path)
    link = tmp_path / "link-home"
    link.symlink_to(real, target_is_directory=True)
    before = tree(real)
    r = ctl_at(link, tmp_path / "tools", *args)
    assert r.returncode == 2 and "REFUSED: redirected Hermes home" in r.stdout, r.stdout + r.stderr
    assert tree(real) == before


def test_goals_with_explicit_data_dir_still_works(tmp_path):
    real = _real_home_with_goals(tmp_path)
    link = tmp_path / "link-home"
    link.symlink_to(real, target_is_directory=True)
    ws = real / "profiles" / "ruby" / "workspace"
    r = ctl_at(link, tmp_path / "tools", "goals", "list", "--data-dir", str(ws))
    assert r.returncode == 0 and "REFUSED" not in r.stdout, r.stdout + r.stderr
