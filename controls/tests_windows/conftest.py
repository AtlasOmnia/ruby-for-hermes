"""Isolated backend tests for native Windows (they also run on POSIX). No Hermes host, FastAPI or network.

Run through ``scripts/run_windows_backend_tests.py <new-root>``: HOME, USERPROFILE, HERMES_HOME, TEMP and pytest's
basetemp are inside that disposable root and RUBY_NO_NETWORK=1. Every profile is invented under ``tmp_path``.

* The plugin backend (``dashboard/plugin_api.py``) is loaded with FastAPI stand-ins (``scripts/rc_plugin_loader.py``)
  and a ``hermes_constants`` stand-in bound to the test's profile home; routes are driven directly.
* Ruby's entries (``ruby_controls.py``, ``ruby_controls_goals.py``) come from the Ruby core beside ``controls/``
  (``RC_RUBY_CORE`` overrides) and run as real child processes. ``ruby/ideas.py`` (the Ideas engine, another lane) is
  never copied into a test profile, so no test imports a Hermes checkout.
* Where Ruby's own package cannot be imported on this platform yet (``ruby.controls`` needs ``fcntl`` until the
  locking lane lands), the child-process tests skip with that reason; the in-process bridge tests then use a minimal
  ``ruby.controls`` stand-in (only ``profile_of``), so this lane's Windows path code is still exercised.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import pytest

CONTROLS = Path(__file__).resolve().parents[1]
CORE = Path(os.environ.get("RC_RUBY_CORE") or CONTROLS.parent / "core").resolve()
SCRIPTS = CONTROLS / "scripts"
PLUGIN_API = CONTROLS / "dashboard" / "plugin_api.py"
ENTRIES = ("ruby_controls.py", "ruby_controls_goals.py", "ruby_goals.py")
NOW = "2026-11-23T10:00:00-05:00"   # a Monday inside the weekday band
WINDOWS = os.name == "nt"

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import rc_plugin_loader as L  # noqa: E402


def _inside(path: str | None, root: Path) -> bool:
    if not path:
        return False
    p = Path(path).resolve()
    return p == root or root in p.parents


def pytest_configure(config):
    root = os.environ.get("RC_WIN_ROOT")
    if not root or not Path(root).is_dir():
        raise pytest.UsageError("run through scripts/run_windows_backend_tests.py <new-root>")
    root = Path(root).resolve()
    keys = ("HOME", "HERMES_HOME", "TEMP" if WINDOWS else "TMPDIR") + (("USERPROFILE",) if WINDOWS else ())
    bad = [k for k in keys if not _inside(os.environ.get(k), root)]
    if bad:
        raise pytest.UsageError(f"not inside the disposable root: {', '.join(bad)}")
    if os.environ.get("RUBY_NO_NETWORK") != "1":
        raise pytest.UsageError("RUBY_NO_NETWORK=1 required")
    if not all((CORE / e).is_file() for e in ENTRIES) or not (CORE / "ruby" / "store.py").is_file():
        raise pytest.UsageError(f"Ruby core not found at {CORE} (set RC_RUBY_CORE)")


def install_ruby(home: Path) -> Path:
    """Ruby's package and v1-v5 entries into ``home/scripts`` (no Ideas engine)."""
    scripts = home / "scripts"
    shutil.copytree(CORE / "ruby", scripts / "ruby",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "ideas.py"))
    for e in ENTRIES:
        shutil.copyfile(CORE / e, scripts / e)
    return scripts


@pytest.fixture
def profile(tmp_path) -> Path:
    home = tmp_path / "profiles" / "ruby"
    (home / "workspace").mkdir(parents=True)
    install_ruby(home)
    return home


@pytest.fixture
def child_tmp(tmp_path, monkeypatch) -> Path:
    """The host's temp dir (what the plugin hands a Windows child as TEMP / TMP)."""
    d = tmp_path / "host-temp"
    d.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(d))
    return d


@pytest.fixture
def api(profile, child_tmp, monkeypatch):
    mod = L.load_plugin_api(PLUGIN_API)
    holder = {"home": profile}
    monkeypatch.setitem(sys.modules, "hermes_constants", L.hermes_constants_stub(lambda: holder["home"]))
    mod.test_holder = holder
    monkeypatch.delenv("RUBY_NOW", raising=False)
    return mod


@pytest.fixture(scope="session")
def ruby_imports() -> tuple[bool, str]:
    """Whether Ruby's own package imports in a child on this platform (``ruby.controls`` needs ``fcntl`` today)."""
    code = "import sys; sys.path.insert(0, sys.argv[1]); import ruby.controls, ruby.goals, ruby.store, ruby.secrets"
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(CORE)], capture_output=True, text=True,
                       timeout=60)
    last = (p.stderr.strip().splitlines() or [""])[-1]
    return p.returncode == 0, last


@pytest.fixture
def need_ruby(ruby_imports):
    ok, why = ruby_imports
    if not ok:
        pytest.skip(f"Ruby's own package does not import here yet ({why[:160]}); the locking lane owns it")


@pytest.fixture
def bridge(monkeypatch):
    """``ruby_controls_goals`` imported in-process from the Ruby core, fresh per test; with a ``ruby.controls``
    stand-in only when the real one cannot be imported on this platform."""
    saved_path = list(sys.path)
    saved_mods = {k: v for k, v in sys.modules.items() if k == "ruby" or k.startswith("ruby.")
                  or k in ("ruby_goals",)}
    for k in saved_mods:
        del sys.modules[k]
    sys.path.insert(0, str(CORE))
    stubbed = False
    try:
        import ruby.controls  # noqa: F401
    except ImportError:
        import ruby
        stub = types.ModuleType("ruby.controls")
        stub.profile_of = lambda data: Path(data).parent.name
        sys.modules["ruby.controls"] = stub
        ruby.controls = stub
        stubbed = True
    spec = importlib.util.spec_from_file_location("rc_bridge_under_test", CORE / "ruby_controls_goals.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.test_stubbed_controls = stubbed
    try:
        yield mod
    finally:
        mod._drop_snapshots()
        for k in [k for k in sys.modules if k == "ruby" or k.startswith("ruby.") or k == "ruby_goals"]:
            del sys.modules[k]
        sys.modules.update(saved_mods)
        sys.path[:] = saved_path


@pytest.fixture(params=["native", "portable"])
def mode(request, bridge, monkeypatch, tmp_path):
    """``native``: this platform's own branch. ``portable``: the Windows branch (no dir fds, in-memory snapshot,
    TEMP-only private dir), forced on POSIX; on Windows both ids run the same Windows branch."""
    if request.param == "portable" and bridge._PINNED:
        monkeypatch.setattr(bridge, "_PINNED", False)
        monkeypatch.setattr(bridge, "_UNLINK_OPEN", False)
        if hasattr(os, "geteuid"):
            monkeypatch.delattr(os, "geteuid")
    elif request.param == "portable" and WINDOWS:
        pytest.skip("Windows: the native id already runs the Windows branch")
    t = tmp_path / "bridge-temp"
    t.mkdir()
    for k in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(k, str(t))
    monkeypatch.setattr(tempfile, "tempdir", None)
    return request.param


def make_junction(target: Path, link: Path) -> bool:
    """A directory junction (Windows only; no privilege needed). ``False`` elsewhere or when unavailable."""
    if not WINDOWS:
        return False
    try:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
        return True
    except (ImportError, AttributeError, OSError):
        return False


def make_dir_link(target: Path, link: Path) -> str:
    """A link to a directory: a junction on Windows, else a symlink. Returns its kind or skips the test."""
    if make_junction(target, link):
        return "junction"
    try:
        os.symlink(target, link, target_is_directory=True)
        return "symlink"
    except (OSError, NotImplementedError):
        pytest.skip("cannot create a directory link here")


def tree_bytes(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}
