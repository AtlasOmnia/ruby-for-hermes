"""NTFS-native mission storage checks (run on Windows; skipped elsewhere): protected owner-only directories,
foreign and inherited ACEs, NULL DACLs, junctions, hard links, an artifact held open without delete sharing during
retention, a volume without persistent ACLs, and a full engine run whose every entry passes the owner-only check.
Synthetic temporary roots only; nothing outside them is touched."""
from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

import pytest

from ruby.missions import engine, permissions as P
from test_engine_support import NOW, Prep, event, listed, make_data, rows, run, settings

pytestmark = pytest.mark.skipif(os.name != "nt", reason="NTFS ACL / reparse semantics")

EVERYONE, AUTH_USERS = "S-1-1-0", "S-1-5-11"
READ, MODIFY = 0x120089, 0x1301BF

if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _adv = ctypes.WinDLL("advapi32", use_last_error=True)
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                 wintypes.DWORD, wintypes.HANDLE)
    _k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _adv.SetKernelObjectSecurity.restype = wintypes.BOOL
    _adv.SetKernelObjectSecurity.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID)


def user() -> str:
    return P._win_token()[0]


def set_dacl(path: Path, entries, *, null: bool = False) -> None:
    """Replace the DACL of ``path`` (test fixture only)."""
    blob = bytearray(P.build_security_descriptor(user(), entries, protected=True))
    if null:
        blob[16:20] = b"\0\0\0\0"
    h = _k32.CreateFileW(str(path), 0x00040000 | 0x00020000, 7, None, 3, 0x02000000 | 0x00200000, None)
    assert h not in (None, wintypes.HANDLE(-1).value), ctypes.get_last_error()
    try:
        buf = ctypes.create_string_buffer(bytes(blob))
        assert _adv.SetKernelObjectSecurity(h, 0x4, buf), ctypes.get_last_error()
    finally:
        _k32.CloseHandle(h)


def owner_entries(*extra):
    full = P.FILE_ALL_ACCESS
    return [(0, 0x3, full, user()), (0, 0x3, full, P.SYSTEM), (0, 0x3, full, P.ADMINISTRATORS), *extra]


def code(fn, *a, **k) -> str:
    with pytest.raises(P.UnsafeStorage) as info:
        fn(*a, **k)
    return info.value.code


def refused(data, reason):
    prep = Prep()
    assert run(data, settings(), [event()], prepare=prep) == {"status": "refused", "reason": reason}
    assert prep.calls == []


def private_data(tmp_path: Path) -> Path:
    d = tmp_path / "ruby data ü"
    P.make_private_dir(d)
    return d


def test_win_private_dir_is_protected(tmp_path):
    d = tmp_path / "p"
    assert P.make_private_dir(d)
    h = _k32.CreateFileW(str(d), 0x00020000 | 0x80, 7, None, 3, 0x02000000 | 0x00200000, None)
    try:
        owner, entries = P.parse_security_descriptor(P._win_descriptor(h))
    finally:
        _k32.CloseHandle(h)
    assert owner == user()
    assert {e[3] for e in entries} == {user(), P.SYSTEM, P.ADMINISTRATORS}
    f = d / "f"
    f.write_bytes(b"x")
    assert P.check_file(f) and P.check_tree(d) == 1


def test_win_engine_tree_is_owner_only(tmp_path):
    data = private_data(tmp_path)
    assert len(run(data, settings(), [event()])["completed"]) == 1
    assert P.check_tree(data / "missions") >= 6
    s = settings()
    assert all(engine.read_artifact(data, s, a["id"], now=NOW)["ok"] for a in listed(data))


@pytest.mark.parametrize("where", ["missions", "artifacts", "ledger"])
def test_win_foreign_ace_refused(tmp_path, where):
    data = private_data(tmp_path)
    run(data, settings(), [])
    path = {"missions": data / "missions", "artifacts": data / "missions" / "artifacts",
            "ledger": data / "missions" / "ledger.db"}[where]
    set_dacl(path, owner_entries((0, 0, READ, EVERYONE)))
    refused(data, "unsafe_acl")
    assert engine.status(data) == {"ledger": "refused", "reason": "unsafe_acl"}
    set_dacl(path, owner_entries())
    assert run(data, settings(), [event()])["status"] == "ran"


def test_win_null_dacl_refused(tmp_path):
    data = private_data(tmp_path)
    run(data, settings(), [])
    set_dacl(data / "missions" / "ledger.db", [], null=True)
    refused(data, "unsafe_acl")


def test_win_writable_workspace_refused(tmp_path):
    data = private_data(tmp_path)
    set_dacl(data, owner_entries((0, 0x3, READ, AUTH_USERS)))
    assert run(data, settings(), [event()])["status"] == "ran"      # readable workspace is allowed
    set_dacl(data, owner_entries((0, 0x3, MODIFY, AUTH_USERS)))
    refused(data, "unsafe_acl")


def test_win_inherited_foreign_ace_refuses_artifact(tmp_path):
    data = private_data(tmp_path)
    s = settings()
    run(data, s, [event()])
    a = listed(data)[0]
    set_dacl(data / "missions" / "artifacts" / a["filename"], owner_entries((0, 0x10, READ, EVERYONE)))
    assert engine.read_artifact(data, s, a["id"], now=NOW)["reason"] == "artifact_unsafe"


@pytest.mark.parametrize("where", ["missions", "artifacts"])
def test_win_junction_refused(tmp_path, where):
    import _winapi
    data = private_data(tmp_path)
    outside = tmp_path / "outside"
    P.make_private_dir(outside)
    if where == "artifacts":
        P.make_private_dir(data / "missions")
    _winapi.CreateJunction(str(outside), str(data / "missions" / "artifacts" if where == "artifacts"
                                              else data / "missions"))
    refused(data, "unsafe_link")
    assert list(outside.iterdir()) == []
    assert code(P.check_dir, data / where if where == "missions" else data / "missions" / where) == "unsafe_link"


def test_win_hard_link_refused(tmp_path):
    data = private_data(tmp_path)
    run(data, settings(), [])
    os.link(data / "missions" / "ledger.db", tmp_path / "copy.db")
    refused(data, "unsafe_links")


def test_win_open_artifact_retried(tmp_path):
    data = private_data(tmp_path)
    s = settings(retention={"cleanup_consent": True}, caps={"artifact_days": 1, "metadata_days": 2})
    run(data, s, [event()])
    a = listed(data)[0]
    p = data / "missions" / "artifacts" / a["filename"]
    later = NOW + timedelta(days=1, hours=1)
    with open(p, "rb"):                                  # CRT open: no FILE_SHARE_DELETE -> unlink is refused
        run(data, s, [event(now=later)], now=later)
        state = rows(data, "SELECT state FROM artifacts WHERE id = ?", (a["id"],))[0]["state"]
        assert state == "unlisted" and p.exists()
    run(data, s, [event(now=later)], now=later + timedelta(minutes=10))
    assert rows(data, "SELECT state FROM artifacts WHERE id = ?", (a["id"],))[0]["state"] == "purged"
    assert not p.exists()


def test_win_fat_volume_refused(tmp_path, monkeypatch):
    data = private_data(tmp_path)
    monkeypatch.setattr(P, "_win_fs_flags", lambda handle: 0)        # no FILE_PERSISTENT_ACLS (FAT, exFAT)
    refused(data, "unsupported_filesystem")
    assert not (data / "missions" / "ledger.db").exists()


def test_win_short_path_alias_is_same_root(tmp_path):
    data = private_data(tmp_path)
    buf = ctypes.create_unicode_buffer(32768)
    _k32.GetShortPathNameW.restype = wintypes.DWORD
    _k32.GetShortPathNameW.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    if not _k32.GetShortPathNameW(str(data), buf, 32768) or buf.value == str(data):
        pytest.skip("8.3 names disabled on this volume")
    assert len(run(Path(buf.value), settings(), [event()])["completed"]) == 1
    assert run(data, settings(), [event()])["admitted"] == []         # one ledger, one lease
