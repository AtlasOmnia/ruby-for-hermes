"""W9 context9: native Windows context storage and the explicit refusal on any other platform.

Synthetic workspaces under pytest's ``tmp_path`` only; no network, no Hermes state, no real data. :func:`loosen` is the
portable way the context tests widen access to an entry: ``chmod`` on POSIX, an ``Everyone`` read/write allow entry in
the DACL on Windows (``st_mode`` there only mirrors the read-only attribute).
"""
from __future__ import annotations

import builtins
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from child_env import child_env

REPO = Path(__file__).resolve().parents[1]
CLI = REPO / "ruby_context.py"
WINDOWS = os.name == "nt"

sys.path.insert(0, str(REPO))
import ruby_context  # noqa: E402
from ruby import context_store as cs  # noqa: E402

EVERYONE = "S-1-1-0"
_READ_WRITE = 0x120089 | 0x120116               # FILE_GENERIC_READ | FILE_GENERIC_WRITE


def loosen(path, mode: int) -> None:
    """POSIX: ``chmod(path, mode)``. Windows: replace the DACL with this user (full) plus Everyone read/write."""
    if not WINDOWS:
        os.chmod(path, mode)
        return
    import ctypes
    from ctypes import wintypes

    from ruby.missions import permissions as perm
    user = perm._win_token()[0]
    inherit = 0x3 if os.path.isdir(path) else 0
    sd = ctypes.create_string_buffer(perm.build_security_descriptor(
        user, [(0, inherit, perm.FILE_ALL_ACCESS, user), (0, inherit, _READ_WRITE, EVERYONE)]))
    fn = ctypes.WinDLL("advapi32", use_last_error=True).SetFileSecurityW
    fn.restype, fn.argtypes = wintypes.BOOL, (wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p)
    if not fn(str(path), 0x4, sd):                                  # DACL_SECURITY_INFORMATION
        raise ctypes.WinError(ctypes.get_last_error())


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "workspace"
    d.mkdir(mode=0o700)
    (tmp_path / "home").mkdir()
    return d


def _cli(ws: Path, *args: str) -> tuple[dict, int]:
    env = child_env({"HOME": str(ws.parent / "home"), "RUBY_NO_NETWORK": "1", "PYTHONDONTWRITEBYTECODE": "1",
                     "RUBY_DATA": str(ws), "RUBY_NOW": "2026-12-15T15:00:00+00:00"})
    p = subprocess.run([sys.executable, "-I", "-B", str(CLI), *args], capture_output=True, env=env, timeout=60)
    assert p.stderr == b""
    return json.loads(p.stdout.decode("ascii")), p.returncode


# ---------- any platform: an unsupported OS is refused cleanly, before a lock module is imported ----------

def test_unsupported_platform_refuses_before_any_lock_import(ws, monkeypatch):
    real_import = builtins.__import__

    def guarded(name, *a, **k):
        if name in ("fcntl", "msvcrt", "ctypes") or name.endswith("win_io") or name.endswith("permissions"):
            raise AssertionError(f"imported {name} on an unsupported platform")
        return real_import(name, *a, **k)

    monkeypatch.setattr(cs, "_PLATFORM", "other")
    monkeypatch.setattr(cs, "_NT", None)
    monkeypatch.setattr(builtins, "__import__", guarded)
    for kw in ({}, {"write": True}, {"create": True, "write": True}):
        with pytest.raises(cs.ContextError) as err:
            with cs.Store(ws, **kw):
                pass
        assert err.value.code == "unsupported_platform"
    monkeypatch.setattr(builtins, "__import__", real_import)
    for argv in (["enable"], ["status"], ["revoke", "--source", "notes"]):
        assert ruby_context.run_safe(argv, workspace=ws) == ({"ok": False, "code": "unsupported_platform"}, 1)
    assert list(ws.iterdir()) == []                                 # nothing created, nothing guessed


# ---------- native Windows ----------

windows_only = pytest.mark.skipif(not WINDOWS, reason="native Windows storage behaviour (pinned handles, junctions)")


@windows_only
def test_windows_cli_journey_uses_native_storage(ws):
    assert _cli(ws, "enable") == ({"ok": True, "enabled": True, "sources": []}, 0)
    assert sorted(os.listdir(ws / "context")) == [".lock", "state.json"]
    from child_env import privacy_gaps
    assert privacy_gaps(ws / "context", 0o700) == [] and privacy_gaps(ws / "context" / "state.json", 0o600) == []
    assert _cli(ws, "status") == ({"ok": True, "enabled": True, "sources": [], "items": 0, "limit": 500}, 0)


@windows_only
def test_windows_session_pins_workspace_context_and_ancestors(ws, tmp_path):
    _cli(ws, "enable")
    with cs.Store(ws, write=True):
        for victim in (ws / "context", ws, tmp_path):               # the store dir, the workspace, an ancestor
            with pytest.raises(PermissionError):
                os.rename(victim, victim.with_name(victim.name + "-swapped"))
    os.rename(ws / "context", ws / "context-moved")                 # released when the session ends
    os.rename(ws / "context-moved", ws / "context")
    assert _cli(ws, "status")[1] == 0


@windows_only
@pytest.mark.parametrize("where", ["workspace", "context"])
def test_windows_junctions_are_refused_and_never_followed(ws, tmp_path, where):
    import _winapi
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    if where == "workspace":
        target = tmp_path / "junction-ws"
        _winapi.CreateJunction(str(real), str(target))
    else:
        target = ws
        _winapi.CreateJunction(str(real), str(ws / "context"))
    for argv in (("enable",), ("status",), ("revoke", "--source", "notes")):
        assert _cli(target, *argv) == ({"ok": False, "code": "unsafe_storage"}, 1)
    assert list(real.iterdir()) == []


@windows_only
@pytest.mark.parametrize("entry", ["workspace", "context", "state.json"])
def test_windows_broad_dacl_fails_closed(ws, entry):
    _cli(ws, "enable")
    before = (ws / "context" / "state.json").read_bytes()
    loosen({"workspace": ws, "context": ws / "context", "state.json": ws / "context" / "state.json"}[entry], 0o777)
    for argv in (("status",), ("enable",), ("revoke", "--source", "notes")):
        assert _cli(ws, *argv) == ({"ok": False, "code": "unsafe_storage"}, 1)
    assert (ws / "context" / "state.json").read_bytes() == before
