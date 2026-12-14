"""plugin_api.py on Windows: the Ruby child's environment, argv and options, and the scope's link rules.

The Windows branch is selected by ``_WINDOWS``; it is forced here on POSIX too (values only, nothing is spawned with
a Windows environment off Windows). The real spawn test runs this platform's own branch."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import WINDOWS, make_dir_link, make_junction

PROBE = r'''import json, os, sys
raw = sys.stdin.read()
print(json.dumps({"env": sorted(os.environ), "cwd": os.getcwd(), "isolated": sys.flags.isolated,
                  "utf8": sys.flags.utf8_mode, "no_bytecode": sys.dont_write_bytecode, "argv": sys.argv[1:],
                  "stdin": json.loads(raw), "temp": os.environ.get("TEMP"), "home": os.environ.get("HERMES_HOME")}))
'''
# Variables a platform may add on its own: the Windows venv redirector and macOS CoreFoundation.
PLATFORM_ADDED = {"__PYVENV_LAUNCHER__", "__CF_USER_TEXT_ENCODING"}


def _fake_root(tmp_path: Path) -> Path:
    root = tmp_path / "FakeWindows"
    (root / "System32").mkdir(parents=True)
    return root


def _force_windows(api, monkeypatch, root: Path | None):
    monkeypatch.setattr(api, "_WINDOWS", True)
    for k in ("SYSTEMROOT", "WINDIR"):
        if root is None:
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, str(root))


def test_posix_branch_is_unchanged(api, profile, monkeypatch):
    monkeypatch.setattr(api, "_WINDOWS", False)
    assert api._child_env(profile) == {"HERMES_HOME": str(profile), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
    assert api._child_argv(profile / "scripts" / "ruby_controls.py", "describe") == \
        [sys.executable, "-I", "-B", str(profile / "scripts" / "ruby_controls.py"), "describe"]
    assert api._child_options() == {"text": True}


def test_windows_env_is_minimal_and_carries_no_parent_variables(api, profile, child_tmp, tmp_path, monkeypatch):
    root = _fake_root(tmp_path)
    _force_windows(api, monkeypatch, root)
    monkeypatch.setenv("RC_CANARY_TOKEN", "synthetic-canary-value")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    env = api._child_env(profile)
    assert env == {"HERMES_HOME": str(profile), "SYSTEMROOT": str(root), "WINDIR": str(root),
                   "PATH": os.path.join(str(root), "System32") + ";" + str(root),
                   "TEMP": str(child_tmp), "TMP": str(child_tmp)}
    assert "synthetic-canary-value" not in json.dumps(env)
    argv = api._child_argv(profile / "scripts" / "ruby_controls.py", "status")
    assert argv[1:] == ["-I", "-B", "-X", "utf8", str(profile / "scripts" / "ruby_controls.py"), "status"]
    opts = api._child_options()
    assert opts["encoding"] == "utf-8" and opts["errors"] == "strict" and "text" not in opts
    assert opts["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)


@pytest.mark.parametrize("bad", ["relative\\Windows", "C:\\Win;dows", "C:\\Win\"dows", "missing"])
def test_windows_env_fails_closed_without_a_usable_system_root(api, profile, tmp_path, monkeypatch, bad):
    _force_windows(api, monkeypatch, None)
    value = str(tmp_path / "does-not-exist") if bad == "missing" else bad
    monkeypatch.setenv("SYSTEMROOT", value)
    monkeypatch.setenv("WINDIR", value)
    if not WINDOWS:   # off Windows there is no GetSystemWindowsDirectoryW fallback to find the real one
        assert api._windows_root() is None
        assert api._child_env(profile) is None
        monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("spawned without an environment"))
        assert api._ruby(profile, "describe") == {"ok": False, "code": "ruby_unavailable"}
    else:            # on Windows the fallback asks Windows itself; never the bad value
        assert api._windows_root() not in (None, value)


def test_windows_temp_inside_the_profile_is_refused(api, profile, tmp_path, monkeypatch):
    import tempfile
    _force_windows(api, monkeypatch, _fake_root(tmp_path))
    inside = profile / "workspace" / "tmp"
    inside.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(inside))
    assert api._windows_temp(profile) is None and api._child_env(profile) is None
    monkeypatch.setattr(tempfile, "tempdir", str(profile))
    assert api._child_env(profile) is None


def test_windows_prefers_console_python_beside_pythonw(api, tmp_path, monkeypatch):
    d = tmp_path / "py"
    d.mkdir()
    (d / "pythonw.exe").write_bytes(b"")
    monkeypatch.setattr(api, "_WINDOWS", True)
    monkeypatch.setattr(sys, "executable", str(d / "pythonw.exe"))
    assert api._child_python() == str(d / "pythonw.exe")      # no console sibling: keep what the host runs
    (d / "python.exe").write_bytes(b"")
    assert api._child_python() == str(d / "python.exe")
    monkeypatch.setattr(sys, "executable", str(d / "python.exe"))
    assert api._child_python() == str(d / "python.exe")


def test_real_spawn_uses_exactly_the_plugin_environment(api, profile, child_tmp, monkeypatch):
    """This platform's own branch, a real child: the environment, flags, cwd and stdin the host would give Ruby."""
    (profile / "scripts" / "rc_env_probe.py").write_text(PROBE, encoding="utf-8")
    monkeypatch.setenv("RC_CANARY_TOKEN", "synthetic-canary-value")
    monkeypatch.setenv("RUBY_NOW", "2026-11-23T10:00:00-05:00")
    out = api._ruby(profile, "status", {"text": "caf\u00e9 \u2713"}, script_name="rc_env_probe.py")
    assert out.get("isolated") == 1, out
    want = {"HERMES_HOME", "RUBY_NOW"} | ({"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"} if WINDOWS
                                         else {"PATH", "LANG"})
    assert want <= set(out["env"]) <= want | PLATFORM_ADDED
    assert out["stdin"] == {"text": "caf\u00e9 \u2713"} and out["argv"] == ["status"]
    assert Path(out["cwd"]).resolve() == profile.resolve() and Path(out["home"]) == profile
    if WINDOWS:
        assert out["utf8"] == 1 and Path(out["temp"]) == child_tmp


def test_real_spawn_failure_is_a_fixed_code(api, profile):
    (profile / "scripts" / "rc_bad.py").write_text("import sys\nsys.stdout.write('not json')\n", encoding="utf-8")
    assert api._ruby(profile, "describe", script_name="rc_bad.py") == {"ok": False, "code": "ruby_unavailable"}
    (profile / "scripts" / "rc_bad.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    assert api._ruby(profile, "describe", script_name="rc_bad.py") == {"ok": False, "code": "ruby_unavailable"}


def test_reparse_attribute_counts_as_a_link(api):
    """``lstat`` on Windows reports a junction as a directory; only the reparse attribute tells it apart."""
    d = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_file_attributes=0x10, st_nlink=1)
    j = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_file_attributes=0x10 | 0x400, st_nlink=1)
    f = SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_file_attributes=0x20 | 0x400, st_nlink=1)
    assert api._real_dir(d) and not api._real_dir(j) and api._linkish(f)
    assert api._real_dir(SimpleNamespace(st_mode=stat.S_IFDIR | 0o755))      # POSIX stat: no attribute


def _scope(api):
    return api._scope()["state"]


def test_scope_accepts_a_plain_profile(api, profile):
    assert _scope(api) == "ruby"


@pytest.mark.parametrize("where", ["profiles", "workspace", "scripts"])
def test_scope_refuses_a_linked_directory(api, profile, tmp_path, where):
    if where == "profiles":
        real = tmp_path / "real-profiles"
        (profile.parent).rename(real)
        make_dir_link(real, profile.parent)
    else:
        real = tmp_path / f"real-{where}"
        (profile / where).rename(real)
        make_dir_link(real, profile / where)
    assert _scope(api) == "unsafe_path"


def test_scope_refuses_a_junctioned_workspace_on_windows(api, profile, tmp_path):
    if not WINDOWS:
        pytest.skip("junctions are Windows-only")
    real = tmp_path / "elsewhere"
    (profile / "workspace").rename(real)
    assert make_junction(real, profile / "workspace")
    st = os.lstat(profile / "workspace")
    assert stat.S_ISDIR(st.st_mode)          # what a POSIX-only check would have accepted
    assert _scope(api) == "unsafe_path"


@pytest.mark.parametrize("name", ["ruby.db", "ruby.db-wal"])
def test_scope_refuses_a_hard_linked_store_file(api, profile, tmp_path, name):
    other = tmp_path / "other.db"
    other.write_bytes(b"synthetic")
    try:
        os.link(other, profile / "workspace" / name)
    except OSError:
        pytest.skip("hard links unavailable here")
    assert _scope(api) == "unsafe_path"


def test_scope_without_the_entry_is_not_installed(api, profile):
    (profile / "scripts" / "ruby_controls.py").unlink()
    assert _scope(api) == "ruby_not_installed"


def test_scope_other_profile_is_not_ruby(api, tmp_path):
    other = tmp_path / "profiles" / "assistant"
    (other / "workspace").mkdir(parents=True)
    api.test_holder["home"] = other
    assert _scope(api) == "not_ruby_profile"
