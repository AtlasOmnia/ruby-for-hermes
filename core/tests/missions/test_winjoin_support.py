"""Shared helpers for the winjoin lane and the runtime tests that now run on Windows too (no tests here).

* :func:`child_env` builds a from-scratch child environment: on POSIX it returns the given mapping unchanged; on
  Windows it adds what CPython needs to start there (``SYSTEMROOT``/``WINDIR``, a System32-only ``PATH``), a
  synthetic ``USERPROFILE``/``APPDATA``/``LOCALAPPDATA`` under the given ``HOME`` (never the real profile), the
  test root's own ``TEMP``/``TMP`` (outside the synthetic profile) and ``PYTHONTZPATH`` (zoneinfo for ``-I``-style
  children that lose user site-packages).
* :func:`assert_owner_only` proves owner-only storage: POSIX exact mode bits; Windows the owner and every allow
  entry of the DACL read from the handle (only this user, SYSTEM, Administrators, OWNER RIGHTS, CREATOR OWNER) plus
  the product's own check. Windows-only fixtures (:func:`set_dacl`, :func:`add_foreign_ace`) replace a test entry's
  DACL; they never touch anything outside the test's temporary root.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

from ruby.missions import permissions as P

WINDOWS = os.name == "nt"
EVERYONE, USERS, AUTH_USERS = "S-1-1-0", "S-1-5-32-545", "S-1-5-11"
READ, MODIFY = 0x120089, 0x1301BF

if WINDOWS:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _adv = ctypes.WinDLL("advapi32", use_last_error=True)
    _CreateFileW = _k32.CreateFileW
    _CreateFileW.restype = wintypes.HANDLE
    _CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                             wintypes.DWORD, wintypes.HANDLE)
    _CloseHandle = _k32.CloseHandle
    _CloseHandle.argtypes = (wintypes.HANDLE,)
    _SetKernelObjectSecurity = _adv.SetKernelObjectSecurity
    _SetKernelObjectSecurity.restype = wintypes.BOOL
    _SetKernelObjectSecurity.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID)


def child_env(env: dict) -> dict:
    """``env`` for a from-scratch child process (see module docstring); POSIX: returned unchanged."""
    if not WINDOWS:
        return env
    out = dict(env)
    root = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or r"C:\Windows"
    home = out.get("HOME") or os.environ.get("TEMP")
    out.update({"SYSTEMROOT": root, "WINDIR": root, "PATH": os.path.join(root, "System32"),
                "USERPROFILE": home, "APPDATA": os.path.join(home, "AppData", "Roaming"),
                "LOCALAPPDATA": os.path.join(home, "AppData", "Local")})
    for key in ("TEMP", "TMP"):
        if os.environ.get(key):
            out[key] = os.environ[key]
    if os.environ.get("PYTHONTZPATH"):
        out["PYTHONTZPATH"] = os.environ["PYTHONTZPATH"]
    if out.get("TMPDIR") in ("", "/tmp"):
        out["TMPDIR"] = os.environ.get("TEMP", "")
    return out


def user_sid() -> str:
    return P._win_token()[0]


def descriptor(path: Path):
    """(owner SID, DACL entries) of ``path`` read without following a reparse point (Windows only)."""
    h = _CreateFileW(str(path), 0x00020000 | 0x80, 7, None, 3, 0x02000000 | 0x00200000, None)
    assert h not in (None, wintypes.HANDLE(-1).value), ctypes.get_last_error()
    try:
        return P.parse_security_descriptor(P._win_descriptor(h))
    finally:
        _CloseHandle(h)


def assert_owner_only(path: Path, *, directory: bool) -> None:
    path = Path(path)
    if not WINDOWS:
        assert stat.S_IMODE(os.lstat(path).st_mode) == (0o700 if directory else 0o600)
        return
    owner, entries = descriptor(path)
    assert owner in P._win_token()[1]
    assert entries is not None                                     # a NULL DACL would grant everyone everything
    allowed = {sid for ace_type, _flags, mask, sid in entries if ace_type == 0 and mask}
    assert allowed <= (P.TRUSTED_SIDS | P._win_token()[1]), allowed
    assert not allowed & {EVERYONE, USERS, AUTH_USERS}
    if directory:
        P.check_dir(path, private=True)
    else:
        assert P.check_file(path, private=True)


def owner_entries(*extra):
    full = P.FILE_ALL_ACCESS
    return [(0, 0x3, full, user_sid()), (0, 0x3, full, P.SYSTEM), (0, 0x3, full, P.ADMINISTRATORS), *extra]


def set_dacl(path: Path, entries) -> None:
    """Replace the (protected) DACL of the test entry ``path`` (Windows test fixture only)."""
    blob = P.build_security_descriptor(user_sid(), entries, protected=True)
    h = _CreateFileW(str(path), 0x00040000 | 0x00020000, 7, None, 3, 0x02000000 | 0x00200000, None)
    assert h not in (None, wintypes.HANDLE(-1).value), ctypes.get_last_error()
    try:
        buf = ctypes.create_string_buffer(blob)
        assert _SetKernelObjectSecurity(h, 0x4, buf), ctypes.get_last_error()
    finally:
        _CloseHandle(h)


def add_foreign_ace(path: Path, sid: str = EVERYONE, mask: int = READ) -> None:
    set_dacl(path, owner_entries((0, 0, mask, sid)))


def restore_owner_only(path: Path) -> None:
    set_dacl(path, owner_entries())
