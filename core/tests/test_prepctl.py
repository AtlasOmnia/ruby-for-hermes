"""prepctl (ruby-prep installer) acceptance in throwaway Hermes homes.

Every run uses a copy of this checkout and a fake Hermes cron store under the test's temporary directory: no real
profile, no real Hermes cron store, no real key, no provider call and no network. Worker files that another lane builds are written as
placeholders in the copy only (never in the repository).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from child_env import privacy_gaps
from conftest import REPO

WORKER_FILES = ("scripts/ruby_prep.py", "ruby/prep/__init__.py", "ruby/prep/worker.py", "ruby/prep/adapters.py")
NETWORK_FILES = ("ruby/prep/worker.py", "ruby/prep/adapters.py")
# T7b: the worker's whole import closure (prep worker + shared protocol, Hands grant/queue helpers, the GPU lease
# check); Ruby-side prep modules (collect, store) never ship to the worker profile.
WORKER_PACKAGE = ("ruby_prep.py", "ruby/__init__.py", "ruby/gpulease.py", "ruby/schedule.py", "ruby/hours.py",
                  "ruby/hands/__init__.py", "ruby/hands/authority.py", "ruby/hands/protocol.py", "ruby/hands/queue.py",
                  "ruby/prep/__init__.py", "ruby/prep/protocol.py", "ruby/prep/health.py", "ruby/prep/worker.py",
                  "ruby/prep/adapters.py", "ruby/prep/heartbeat.py")
QUEUE_DIRS = ("incoming", "processing", "done", "responses", "held", "voided", "grants", "grants/used",
              "grants/voided")
PLACEHOLDER = "placeholder-value-for-tests-only"   # not a key: it must never be printed
# F3: the web providers are the user's choice in Hermes (``web:`` in the profile config.yaml, written by Hermes' own
# tool setup). prepctl never writes this section; verify only reports whether both capabilities are configured.
WEB = "web:\n  search_backend: brave-free\n  extract_backend: firecrawl\n"
NOT_CONFIGURED = "NOT configured"
SETUP_HINT = "hermes -p ruby-prep tools"
JOB_NAME = "[ruby-prep] Poll"

FAKE_CRON = '''"""Fake Hermes cron.jobs for prepctl tests: one JSON store per profile, nothing else."""
import contextlib
import json
import os
import uuid
from pathlib import Path

_HOME = None


@contextlib.contextmanager
def use_cron_store(home):
    global _HOME
    prev, _HOME = _HOME, Path(home)
    try:
        yield
    finally:
        _HOME = prev


def _file():
    return (_HOME or Path(os.environ["HERMES_HOME"])) / "cron" / "jobs.json"


def _load():
    f = _file()
    return json.loads(f.read_text())["jobs"] if f.exists() else []


def _store(jobs):
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"jobs": jobs}, indent=1))


def create_job(prompt, schedule, name=None, deliver=None, script=None, enabled_toolsets=None, no_agent=False,
               failure_deliver=None, catch_up=True, timezone=None, paused=False, paused_reason=None):
    job = {"id": uuid.uuid4().hex[:12], "name": name, "prompt": prompt,
           "schedule": {"kind": "cron", "expr": schedule}, "deliver": deliver, "script": script,
           "enabled_toolsets": list(enabled_toolsets or []), "no_agent": bool(no_agent),
           "failure_deliver": failure_deliver, "catch_up": catch_up, "enabled": not paused,
           "state": "paused" if paused else "scheduled", "paused_reason": paused_reason}
    if timezone:
        job["timezone"] = timezone
    jobs = _load()
    jobs.append(job)
    _store(jobs)
    return job


def get_job(job_id):
    return next((j for j in _load() if j.get("id") == job_id), None)


def list_jobs(include_disabled=False):
    return [j for j in _load() if include_disabled or j.get("enabled")]


def remove_job(job_id):
    jobs = _load()
    keep = [j for j in jobs if j.get("id") != job_id]
    _store(keep)
    return len(keep) != len(jobs)
'''


@pytest.fixture(scope="module")
def checkout(tmp_path_factory):
    """A copy of this checkout with placeholder worker files (only where the repository has none yet)."""
    root = tmp_path_factory.mktemp("prepctl")
    core = root / "core"
    shutil.copytree(REPO, core, ignore=shutil.ignore_patterns("tests", "__pycache__", "*.pyc", "rubysim", "docs",
                                                              "examples"))
    for rel in WORKER_FILES:
        path = core / rel
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# placeholder written by tests/test_prepctl.py in a throwaway copy\n")
    agent = root / "agent"
    (agent / "cron").mkdir(parents=True)
    (agent / "cron" / "__init__.py").write_text("")
    (agent / "cron" / "jobs.py").write_text(FAKE_CRON)
    return core, agent


def windows_env(home) -> dict:
    """What a child Python needs on Windows; nothing elsewhere."""
    return {"SYSTEMROOT": os.environ["SYSTEMROOT"], "USERPROFILE": str(home)} if os.name == "nt" else {}


def ctl(checkout, home: Path, *args: str) -> subprocess.CompletedProcess:
    core, agent = checkout
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent), "TMPDIR": str(home.parent),
           "HERMES_AGENT_DIR": str(agent), "PYTHONDONTWRITEBYTECODE": "1", **windows_env(home.parent)}
    return subprocess.run([sys.executable, "-B", str(core / "prepctl.py"), *args, "--hermes-home", str(home)],
                          capture_output=True, text=True, timeout=120, cwd=str(home.parent), env=env)


def profile_at(home: Path) -> Path:
    return home / "profiles" / "ruby-prep"


def jobs_at(home: Path) -> list[dict]:
    path = profile_at(home) / "cron" / "jobs.json"
    return json.loads(path.read_text()).get("jobs", []) if path.exists() else []


def write_jobs(home: Path, jobs: list[dict]) -> None:
    (profile_at(home) / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs}, indent=1))


def add_web(home: Path, text: str = WEB) -> None:
    """What Hermes' own tool setup leaves for this profile: a ``web:`` section in config.yaml, keys in ``.env``."""
    config = profile_at(home) / "config.yaml"
    config.write_text(config.read_text() + text)
    env = profile_at(home) / ".env"
    env.write_text(f"BRAVE_SEARCH_API_KEY={PLACEHOLDER}\nFIRECRAWL_API_KEY={PLACEHOLDER}\n")
    os.chmod(env, 0o600)


def installed(checkout, tmp_path: Path, *extra: str) -> Path:
    home = tmp_path / "home"
    result = ctl(checkout, home, "install", *extra)
    assert result.returncode == 0, result.stdout + result.stderr
    return home


def test_prep_job_spec_is_one_no_agent_script_job_without_toolsets():
    doc = json.loads((REPO / "jobs" / "prep.json").read_text())
    assert (doc["tag"], doc["profile"], doc["failure_deliver"]) == ("[ruby-prep]", "ruby-prep", None)
    assert doc["jobs"] == [{"key": "poll", "name": JOB_NAME, "schedule": "* 8-22 * * *", "script": "ruby_prep.py",
                            "enabled_toolsets": [], "deliver": "local", "no_agent": True}]


def test_cli_unknown_verb_prints_usage_and_returns_two(checkout, tmp_path):
    result = ctl(checkout, tmp_path / "home", "undo")
    assert result.returncode == 2 and "usage:" in result.stdout.lower()
    assert not (tmp_path / "home").exists()


def test_install_dry_run_writes_nothing(checkout, tmp_path):
    home = tmp_path / "home"
    result = ctl(checkout, home, "install", "--dry-run")
    assert result.returncode == 0 and "DRY RUN" in result.stdout, result.stdout + result.stderr
    assert "PAUSED" in result.stdout and "no_agent True" in result.stdout
    assert not home.exists()


def test_install_creates_the_job_paused_and_no_agent_with_only_the_prep_package(checkout, tmp_path):
    home = installed(checkout, tmp_path)
    profile = profile_at(home)
    jobs = jobs_at(home)
    assert len(jobs) == 1
    job = jobs[0]
    assert job["name"] == JOB_NAME and job["no_agent"] is True and job["enabled_toolsets"] == []
    assert job["script"] == "ruby_prep.py" and job["schedule"]["expr"] == "* 8-22 * * *"
    assert job["enabled"] is False and job["state"] == "paused"
    scripts = profile / "scripts"
    shipped = sorted(p.relative_to(scripts).as_posix() for p in scripts.rglob("*") if p.is_file())
    assert shipped == sorted(WORKER_PACKAGE)
    assert set(NETWORK_FILES) <= set(shipped)
    config = (profile / "config.yaml").read_text()
    assert [line for line in config.splitlines() if line.strip() and not line.startswith("#")] == ["toolsets: []"]
    assert not (profile / ".env").exists()                         # prepctl never places a key
    manifest = json.loads((profile / "workspace" / "prep-manifest.json").read_text())
    assert set(manifest["jobs"]) == {"poll"} and manifest["config_written"] is True


def test_install_prints_the_exact_resume_command_with_the_job_id(checkout, tmp_path):
    """R2: USER-GUIDE step 4 asks for `hermes cron resume <job id>`; install must print that id (nothing else did)."""
    home = tmp_path / "home"
    result = ctl(checkout, home, "install")
    assert result.returncode == 0, result.stdout + result.stderr
    (job,) = jobs_at(home)
    where, resume = profile_at(home).resolve(), f"hermes cron resume {job['id']}"
    shown = f'cmd /c "set HERMES_HOME={where}&& {resume}"' if os.name == "nt" else f"HERMES_HOME={where} {resume}"
    assert shown in result.stdout


def test_install_activate_is_the_explicit_opt_in_for_an_active_job(checkout, tmp_path):
    home = installed(checkout, tmp_path, "--activate")
    (job,) = jobs_at(home)
    assert job["enabled"] is True and job["state"] == "scheduled" and job["no_agent"] is True
    refused = ctl(checkout, home, "verify", "--activate")
    assert refused.returncode == 2 and "--activate" in refused.stdout


def test_install_needs_no_key_and_asks_for_hermes_web_setup(checkout, tmp_path):
    result = ctl(checkout, tmp_path / "home", "install")
    assert result.returncode == 0, result.stdout + result.stderr                 # only the web step is left
    assert SETUP_HINT in result.stdout and "FIRECRAWL" not in result.stdout
    config = (profile_at(tmp_path / "home") / "config.yaml").read_text()
    assert [line for line in config.splitlines() if line.strip() and not line.startswith("#")] == ["toolsets: []"]


def test_verify_passes_once_hermes_web_providers_are_configured_and_never_prints_a_secret(checkout, tmp_path):
    home = installed(checkout, tmp_path)
    missing = ctl(checkout, home, "verify")
    assert missing.returncode == 1 and NOT_CONFIGURED in missing.stdout and SETUP_HINT in missing.stdout
    add_web(home)
    for args in (("verify",), ("verify", "--json")):
        result = ctl(checkout, home, *args)
        assert result.returncode == 0, result.stdout + result.stderr
        assert PLACEHOLDER not in result.stdout + result.stderr
        assert "brave-free" not in result.stdout and "firecrawl" not in result.stdout.lower()
    assert "VERIFY OK" in ctl(checkout, home, "verify").stdout
    report = json.loads(ctl(checkout, home, "verify", "--json").stdout)
    assert report["ok"] is True and report["web_search_configured"] is True
    assert report["web_page_text_configured"] is True and "credential_present" not in report


def test_a_hermes_rewritten_config_with_the_users_web_section_still_verifies(checkout, tmp_path):
    """Hermes' own setup rewrites config.yaml (comments dropped, its own keys added): that is the user's file now."""
    home = installed(checkout, tmp_path)
    add_web(home)
    (profile_at(home) / "config.yaml").write_text("_config_version: 99\ntoolsets: []\nweb:\n  backend: searxng\n"
                                                  "  keyless_rescue: false\n")
    assert ctl(checkout, home, "verify").returncode == 0


@pytest.mark.parametrize("edit", ["removed", "not-a-mapping", "unparseable"])
def test_verify_fails_without_a_readable_profile_config(checkout, tmp_path, edit):
    home = installed(checkout, tmp_path)
    add_web(home)
    config = profile_at(home) / "config.yaml"
    if edit == "removed":
        config.unlink()
    elif edit == "not-a-mapping":
        config.write_text("- web\n")
    else:
        config.write_text("web: [unclosed\n")
    result = ctl(checkout, home, "verify")
    assert result.returncode == 1 and "VERIFY FAILED" in result.stdout and "config" in result.stdout


@pytest.mark.parametrize("field,value", [("no_agent", False), ("enabled_toolsets", ["web"]),
                                         ("script", "other.py")])
def test_verify_fails_when_the_job_type_is_altered(checkout, tmp_path, field, value):
    home = installed(checkout, tmp_path)
    add_web(home)
    jobs = jobs_at(home)
    jobs[0][field] = value
    write_jobs(home, jobs)
    result = ctl(checkout, home, "verify")
    assert result.returncode == 1 and "VERIFY FAILED" in result.stdout and field in result.stdout


@pytest.mark.parametrize("web,missing", [
    ("", ("search", "page-text")), ("web:\n  backend: ''\n", ("search", "page-text")),
    ("web: null\n", ("search", "page-text")), ("web:\n  keyless_fallback: true\n", ("search", "page-text")),
    ("web:\n  search_backend: brave-free\n", ("page-text",)), ("web:\n  extract_backend: firecrawl\n", ("search",))])
def test_verify_fails_when_no_provider_is_configured_for_the_profile(checkout, tmp_path, web, missing):
    """Keys in .env alone do not count: only a provider chosen in the profile's Hermes config does."""
    home = installed(checkout, tmp_path)
    add_web(home, web)
    result = ctl(checkout, home, "verify")
    assert result.returncode == 1 and "VERIFY FAILED" in result.stdout and SETUP_HINT in result.stdout
    for capability in missing:
        assert f"web {capability} provider: {NOT_CONFIGURED}" in result.stdout
    for capability in {"search", "page-text"} - set(missing):
        assert f"web {capability} provider: configured" in result.stdout
    assert PLACEHOLDER not in result.stdout + result.stderr


def test_install_and_upgrade_keep_the_users_web_section_byte_for_byte(checkout, tmp_path):
    home = tmp_path / "home"
    config = profile_at(home) / "config.yaml"
    config.parent.mkdir(parents=True)
    own = "# mine\ntoolsets: []\nweb:\n  backend: searxng\n  keyless_rescue: false\n"
    config.write_text(own)                                         # a profile the user already set up
    result = ctl(checkout, home, "install")
    assert result.returncode == 0, result.stdout + result.stderr
    assert config.read_text() == own
    assert json.loads((profile_at(home) / "workspace" / "prep-manifest.json").read_text())["config_written"] is False
    worker = profile_at(home) / "scripts" / "ruby" / "prep" / "worker.py"
    worker.write_text("# edited after install\n")
    upgraded = ctl(checkout, home, "upgrade", "--force")
    assert upgraded.returncode == 0 and "VERIFY OK" in upgraded.stdout, upgraded.stdout + upgraded.stderr
    assert config.read_text() == own

    (tmp_path / "second").mkdir()
    home2 = installed(checkout, tmp_path / "second")
    add_web(home2)
    config2 = profile_at(home2) / "config.yaml"
    before = config2.read_bytes()
    assert ctl(checkout, home2, "upgrade").returncode == 0
    assert config2.read_bytes() == before and WEB in config2.read_text()


def test_uninstall_leaves_no_job_or_installed_file(checkout, tmp_path):
    home = installed(checkout, tmp_path)
    add_web(home)
    profile = profile_at(home)
    manifest = json.loads((profile / "workspace" / "prep-manifest.json").read_text())
    dry = ctl(checkout, home, "uninstall", "--dry-run")
    assert dry.returncode == 0 and "DRY RUN" in dry.stdout and len(jobs_at(home)) == 1
    result = ctl(checkout, home, "uninstall")
    assert result.returncode == 0 and "UNINSTALL OK" in result.stdout, result.stdout + result.stderr
    assert jobs_at(home) == []
    assert not any(Path(name).exists() for name in manifest["files"])
    assert not (profile / "scripts" / "ruby").exists() and not (profile / "config.yaml").exists()
    assert not (profile / "workspace" / "prep-manifest.json").exists()
    assert PLACEHOLDER in (profile / ".env").read_text()            # the owner's file is never touched
    assert PLACEHOLDER not in result.stdout + result.stderr
    kept = list((profile / "prep-archive").rglob("modified-files/config.yaml"))
    assert len(kept) == 1 and WEB in kept[0].read_text()            # the user's web section is kept in the archive
    assert ctl(checkout, home, "verify").returncode == 1


def test_upgrade_backs_up_an_edited_file_only_with_force(checkout, tmp_path):
    home = installed(checkout, tmp_path)
    add_web(home)
    worker = profile_at(home) / "scripts" / "ruby" / "prep" / "worker.py"
    original = worker.read_bytes()
    worker.write_text("# edited after install\n")
    refused = ctl(checkout, home, "upgrade")
    assert refused.returncode == 2 and "edited since install" in refused.stdout
    result = ctl(checkout, home, "upgrade", "--force")
    assert result.returncode == 0 and "VERIFY OK" in result.stdout, result.stdout + result.stderr
    assert worker.read_bytes() == original
    backups = list((profile_at(home) / "workspace" / "upgrade-backups").rglob("worker.py"))
    assert len(backups) == 1 and backups[0].read_text() == "# edited after install\n"
    assert len(jobs_at(home)) == 1


def _file_list(checkout, module: str) -> set[str]:
    code = f"import json, sys; sys.path.insert(0, sys.argv[1]); import {module}; print(json.dumps(sorted({module}.sources())))"
    core, _agent = checkout
    out = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(core)], capture_output=True, text=True,
                         timeout=60, cwd=str(core.parent), env={"PATH": "/usr/bin:/bin", "HOME": str(core.parent), **windows_env(core.parent)})
    assert out.returncode == 0, out.stderr[-600:]
    return set(json.loads(out.stdout))


def test_ruby_install_file_list_contains_no_worker_network_module(checkout):
    assert all((checkout[0] / rel).is_file() for rel in WORKER_FILES)
    ruby = _file_list(checkout, "rubyctl")
    assert not ruby & {*NETWORK_FILES, "ruby_prep.py", "scripts/ruby_prep.py"}
    assert "ruby/prep/__init__.py" in ruby                          # Ruby-side prep code still ships with Ruby


def test_prep_install_file_list_is_the_worker_entry_and_the_prep_package_only(checkout):
    prep = _file_list(checkout, "prepctl")
    assert prep == set(WORKER_PACKAGE)
    assert not prep & {"ruby/prep/collect.py", "ruby/prep/store.py", "ruby/store.py", "ruby/sender.py"}


def _imports(path: Path, rel: str) -> set[str]:
    """Absolute ``ruby.*`` modules a shipped file imports (relative imports resolved; lazy imports included)."""
    import ast
    package = rel[:-3].replace("/", ".")
    package = package[: -len(".__init__")] if rel.endswith("__init__.py") else package.rsplit(".", 1)[0]
    out = set()
    for node in ast.walk(ast.parse(path.read_text("utf-8"))):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".")
                parts = parts[: len(parts) - node.level + 1]
                base = ".".join(parts + ([node.module] if node.module else []))
            out.add(base)
            out |= {f"{base}.{a.name}" for a in node.names}
    return {m for m in out if m == "ruby" or m.startswith("ruby.")}


def test_prep_profile_package_closure_is_complete_and_imports_standalone(checkout, tmp_path):
    """Every ``ruby.*`` module a shipped file imports (lazy imports too) ships; the worker imports from the
    installed copy alone, without Ruby's sources and without importing Hermes' web tools (F3: those are imported
    only inside the real adapters' methods, when the job runs)."""
    core, _agent = checkout
    shipped = _file_list(checkout, "prepctl")
    missing = set()
    for rel in shipped:
        src = core / ("scripts/" + rel if rel == "ruby_prep.py" else rel)
        if not rel.endswith(".py"):
            continue
        for module in _imports(src, rel if rel != "ruby_prep.py" else "ruby_prep.py"):
            parts = module.replace(".", "/")
            candidates = (f"{parts}.py", f"{parts}/__init__.py")
            if any((core / c).is_file() for c in candidates) and not any(c in shipped for c in candidates):
                missing.add(f"{rel} -> {module}")
    assert missing == set()
    home = installed(checkout, tmp_path)
    scripts = profile_at(home) / "scripts"
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from ruby.prep import worker, adapters, protocol; "
            "import ruby; assert not {'ddgs', 'firecrawl', 'tools', 'tools.web_tools', 'hermes_cli'} & set(sys.modules); "
            "assert 'ruby.store' not in sys.modules and 'ruby.prep.collect' not in sys.modules; print(ruby.__file__)")
    out = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(scripts)], cwd=tmp_path, capture_output=True,
                         text=True, timeout=60, env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), **windows_env(tmp_path)})
    assert out.returncode == 0, out.stderr[-600:]
    assert out.stdout.strip().startswith(str(scripts))


def test_install_creates_the_prep_queue_ruby_reads_and_verify_checks_it(checkout, tmp_path, monkeypatch):
    from ruby.prep import collect as pc
    monkeypatch.delenv(pc.QUEUE_ENV, raising=False)
    home = installed(checkout, tmp_path)
    add_web(home)
    queue = profile_at(home) / "workspace" / "queue"
    for name in QUEUE_DIRS:
        d = queue / name
        assert d.is_dir() and not d.is_symlink() and privacy_gaps(d, 0o700) == [], name
    ruby_data = home / "profiles" / "ruby" / "workspace"
    assert pc.queue_root(ruby_data) == queue and pc.installed(ruby_data) is True
    assert ctl(checkout, home, "verify").returncode == 0
    (queue / "grants" / "used").rmdir()
    bad = ctl(checkout, home, "verify")
    assert bad.returncode == 1 and "queue directory missing: grants/used" in bad.stdout
    assert pc.installed(ruby_data) is False
    assert ctl(checkout, home, "uninstall").returncode == 0
    assert not queue.exists()
