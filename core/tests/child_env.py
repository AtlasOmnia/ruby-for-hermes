"""Platform helpers for tests: synthetic child-process environments and owner-only privacy checks.

POSIX behaviour is exactly what the tests did before: :func:`child_env` returns the environment unchanged and
:func:`privacy_gaps` compares the permission bits exactly (``0o600`` files, ``0o700`` directories).

Native Windows uses platform-specific checks; the DACL check covers broad groups, not individual accounts:

* A Python child started with an environment built from scratch cannot find its home (``Path.home()`` reads
  ``USERPROFILE``, never ``HOME``; it raises ``RuntimeError: Could not determine home directory.``) and, without
  ``SYSTEMROOT``, cannot load Winsock (``asyncio``/``socket`` fail with WinError 10106). :func:`child_env` adds a
  *synthetic* ``USERPROFILE`` and ``LOCALAPPDATA`` (the home the test already gives the child, or one under the test's
  own temp dir) plus the parent's ``SYSTEMROOT`` (the OS directory, not user data). No real profile is passed through.
* ``st_mode`` on Windows only mirrors the read-only attribute (files 0o666/0o444, directories 0o777), so mode bits
  prove nothing there. :func:`privacy_gaps` reads the object's DACL instead and reports any allow entry that gives a
  broad principal (Everyone, Users, Authenticated Users, ...) data access or control of the object -- the Windows
  form of "no group/other access".
"""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

WINDOWS = os.name == "nt"


def child_env(env: dict, *, home=None) -> dict:
    """*env* for a child Python process. POSIX: unchanged. Windows: plus ``USERPROFILE`` = ``env["HOME"]`` (else
    *home*), ``LOCALAPPDATA`` = ``<that>\\AppData\\Local`` and the parent's ``SYSTEMROOT``. Keys already in *env* win."""
    if not WINDOWS:
        return env
    out = dict(env)
    user = out.get("HOME") or (str(home) if home is not None else None)
    if not user:
        raise ValueError("child_env: Windows children need a synthetic home (HOME in env or home=)")
    out.setdefault("USERPROFILE", user)
    out.setdefault("LOCALAPPDATA", str(Path(user) / "AppData" / "Local"))
    if os.environ.get("SYSTEMROOT"):
        out.setdefault("SYSTEMROOT", os.environ["SYSTEMROOT"])
    return out


def script_exe(path: Path, text: str) -> Path:
    """A stand-in for a command-line tool: *text* is a Python script with a ``#!`` line. POSIX: *path* itself.
    Windows cannot start a ``#!`` script: *path*``.py`` plus a *path*``.cmd`` that runs it, which is returned."""
    if not WINDOWS:
        path.write_text(text)
        path.chmod(0o755)
        return path
    script, shim = path.with_name(path.name + ".py"), path.with_name(path.name + ".cmd")
    script.write_text(text.split("\n", 1)[1], encoding="utf-8")
    shim.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8", newline="")
    return shim


def link_dir(link: Path, target: Path) -> None:
    """A directory link: a symlink, or a junction on Windows, where a symlink needs an extra privilege."""
    if not WINDOWS:
        link.symlink_to(target)
        return
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


def venv_exe(agent: Path, name: str) -> Path:
    """``name`` in the Hermes checkout's ``venv``: ``bin/<name>``, or ``Scripts\\<name>.exe`` on Windows."""
    return agent / "venv" / "Scripts" / f"{name}.exe" if WINDOWS else agent / "venv" / "bin" / name


def bridge_env(env: dict) -> dict:
    """Windows Controls requires an absolute private temp root outside the synthetic profile."""
    if not WINDOWS:
        return env
    root = Path(env["HERMES_HOME"]).parent.parent
    tmp = root / "test-bridge-temp"
    tmp.mkdir(mode=0o700, exist_ok=True)
    return child_env(dict(env, TEMP=str(tmp), TMP=str(tmp)), home=root)


def privacy_gaps(path, mode: int) -> list:
    """``[]`` when *path* is private to its owner, else what is not. POSIX: the exact permission bits must equal
    *mode*. Windows: no allow ACE in the DACL may grant a broad principal access (see the module docstring)."""
    path = Path(path)
    if not WINDOWS:
        got = stat.S_IMODE(path.stat().st_mode)
        return [] if got == mode else [f"mode {oct(got)} != {oct(mode)}"]
    return _windows_broad_access(path)


# Well-known SIDs that mean "people other than the owner": Everyone, Local, Network, Interactive, Anonymous,
# Authenticated Users, BUILTIN\Users, BUILTIN\Guests.
BROAD_SIDS = {"S-1-1-0": "Everyone", "S-1-2-0": "Local", "S-1-5-2": "Network", "S-1-5-4": "Interactive",
              "S-1-5-7": "Anonymous", "S-1-5-11": "Authenticated Users", "S-1-5-32-545": "Users",
              "S-1-5-32-546": "Guests"}
# FILE_READ_DATA/LIST_DIRECTORY, FILE_WRITE_DATA/ADD_FILE, FILE_APPEND_DATA/ADD_SUBDIRECTORY, WRITE_DAC, WRITE_OWNER,
# GENERIC_ALL, GENERIC_WRITE, GENERIC_READ.
_SENSITIVE = 0x1 | 0x2 | 0x4 | 0x00040000 | 0x00080000 | 0x10000000 | 0x40000000 | 0x80000000
_ACCESS_ALLOWED_ACE_TYPE = 0
_INHERIT_ONLY_ACE = 0x08


def _windows_broad_access(path: Path) -> list:
    import ctypes
    from ctypes import wintypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    get_info = advapi.GetNamedSecurityInfoW
    get_info.restype = wintypes.DWORD
    get_info.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
                         ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                         ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p)]
    get_ace = advapi.GetAce
    get_ace.restype = wintypes.BOOL
    get_ace.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    sid_str = advapi.ConvertSidToStringSidW
    sid_str.restype = wintypes.BOOL
    sid_str.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    local_free = kernel.LocalFree
    local_free.restype = ctypes.c_void_p
    local_free.argtypes = [ctypes.c_void_p]

    class ACL(ctypes.Structure):
        _fields_ = [("AclRevision", ctypes.c_ubyte), ("Sbz1", ctypes.c_ubyte), ("AclSize", wintypes.WORD),
                    ("AceCount", wintypes.WORD), ("Sbz2", wintypes.WORD)]

    class ACE_HEADER(ctypes.Structure):
        _fields_ = [("AceType", ctypes.c_ubyte), ("AceFlags", ctypes.c_ubyte), ("AceSize", wintypes.WORD)]

    dacl, sd = ctypes.c_void_p(), ctypes.c_void_p()
    # SE_FILE_OBJECT = 1, DACL_SECURITY_INFORMATION = 4
    rc = get_info(str(path), 1, 4, None, None, ctypes.byref(dacl), None, ctypes.byref(sd))
    if rc:
        raise ctypes.WinError(rc)
    try:
        if not dacl.value:
            return ["NULL DACL: everyone has full access"]
        gaps = []
        for i in range(ACL.from_address(dacl.value).AceCount):
            ace = ctypes.c_void_p()
            if not get_ace(dacl, i, ctypes.byref(ace)):
                raise ctypes.WinError(ctypes.get_last_error())
            head = ACE_HEADER.from_address(ace.value)
            if head.AceType != _ACCESS_ALLOWED_ACE_TYPE or head.AceFlags & _INHERIT_ONLY_ACE:
                continue        # deny ACEs only narrow access; inherit-only ACEs do not apply to this object
            mask = wintypes.DWORD.from_address(ace.value + 4).value        # ACCESS_ALLOWED_ACE: header, Mask, SidStart
            text = wintypes.LPWSTR()
            if not sid_str(ace.value + 8, ctypes.byref(text)):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                sid = text.value
            finally:
                local_free(text)
            if sid in BROAD_SIDS and mask & _SENSITIVE:
                gaps.append(f"{BROAD_SIDS[sid]} ({sid}) allowed access mask {mask:#010x}")
        return gaps
    finally:
        local_free(sd)
