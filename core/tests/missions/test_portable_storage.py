"""Portable mission storage on the native platform: the reusable owner-only helpers, macOS extended ACLs, hard
links on every OS, a locked file during retention, simultaneous visibility across generations and expiry edges.
Synthetic temporary roots only; offline. Windows-specific NTFS cases are in test_portable_windows.py."""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from ruby import win_io
from ruby.missions import artifacts, engine, permissions, store
from test_engine_support import NOW, OUTPUTS, Prep, event, listed, make_data, missions, rows, run, settings

DARWIN = sys.platform == "darwin"
darwin_only = pytest.mark.skipif(not DARWIN, reason="macOS extended ACLs")
posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits")


def _symlink(link: Path, target: Path, *, directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=directory)
    except (OSError, NotImplementedError) as exc:     # Windows without symlink privilege
        pytest.skip(f"symlinks unavailable: {exc}")


def _code(fn, *a, **k) -> str:
    with pytest.raises(permissions.UnsafeStorage) as info:
        fn(*a, **k)
    return info.value.code


def _refused(data, code):
    prep = Prep()
    assert run(data, settings(), [event()], prepare=prep) == {"status": "refused", "reason": code}
    assert prep.calls == []


# ---------------------------------------------------------------- reusable helpers (runtime, issuer state)

def test_private_dir_helper_creates_checks_and_never_fixes(tmp_path):
    d = tmp_path / "state ü"
    assert permissions.make_private_dir(d) is True
    assert permissions.make_private_dir(d) is False
    permissions.check_dir(d)
    assert _code(permissions.check_dir, tmp_path / "absent") == "missing"
    f = d / "f.json"
    fd = win_io.open_file(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.write(fd, b"{}")
    permissions.check_fd(fd)
    os.close(fd)
    assert permissions.check_file(f) is True and permissions.check_file(d / "none") is False
    assert permissions.read_private_file(f, limit=2) == b"{}"
    assert permissions.read_private_file(d / "none", limit=2) is None
    assert _code(permissions.read_private_file, f, limit=1) == "too_large"
    assert _code(permissions.check_file, d) == "unsafe_type"
    assert _code(permissions.check_dir, f) == "unsafe_type"
    sub = d / "sub"
    permissions.make_private_dir(sub)
    (sub / "g").write_bytes(b"x")
    if os.name == "posix":
        os.chmod(sub / "g", 0o600)
    assert permissions.check_tree(d) == 3


def test_hard_linked_private_file_is_refused(tmp_path):
    d = tmp_path / "state"
    permissions.make_private_dir(d)
    f = d / "a.json"
    f.write_bytes(b"1")
    if os.name == "posix":
        os.chmod(f, 0o600)
    os.link(f, d / "b.json")
    assert _code(permissions.check_file, f) == "unsafe_links"
    assert _code(permissions.read_private_file, f, limit=9) == "unsafe_links"
    assert _code(permissions.check_tree, d) == "unsafe_links"


def test_linked_entries_are_refused_by_every_helper(tmp_path):
    d = tmp_path / "state"
    permissions.make_private_dir(d)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f").write_bytes(b"secret")
    _symlink(d / "linkdir", outside, directory=True)
    _symlink(d / "linkfile", outside / "f")
    assert _code(permissions.check_dir, d / "linkdir") == "unsafe_link"
    assert _code(permissions.check_file, d / "linkfile") == "unsafe_link"
    assert _code(permissions.read_private_file, d / "linkfile", limit=99) == "unsafe_link"
    assert _code(permissions.check_tree, d) == "unsafe_link"
    assert _code(permissions.make_private_dir, d / "linkdir") == "unsafe_link"
    assert (outside / "f").read_bytes() == b"secret"


@posix_only
def test_loose_modes_refused_by_helpers(tmp_path):
    d = tmp_path / "state"
    permissions.make_private_dir(d)
    f = d / "f"
    f.write_bytes(b"x")
    os.chmod(f, 0o640)
    assert _code(permissions.check_file, f) == "unsafe_permissions"
    assert os.stat(f).st_mode & 0o777 == 0o640                       # never fixed
    os.chmod(f, 0o600)
    os.chmod(d, 0o750)
    try:
        assert _code(permissions.check_dir, d) == "unsafe_permissions"
        permissions.check_dir(d, private=False)                      # readable by group, not writable: workspace
        os.chmod(d, 0o770)
        assert _code(permissions.check_dir, d, private=False) == "unsafe_permissions"
    finally:
        os.chmod(d, 0o700)


# ---------------------------------------------------------------- macOS extended ACLs

def _acl(path: Path, entry: str) -> None:
    subprocess.run(["/bin/chmod", "+a", entry, str(path)], check=True, capture_output=True)


def _clear_acl(path: Path) -> None:
    subprocess.run(["/bin/chmod", "-N", str(path)], check=False, capture_output=True)


@darwin_only
@pytest.mark.parametrize("where", ["missions", "artifacts", "ledger.db"])
def test_mac_allow_acl_on_private_entry_is_refused(tmp_path, where):
    data = make_data(tmp_path)
    run(data, settings(), [event()])
    path = data / "missions" if where == "missions" else data / "missions" / where
    _acl(path, "everyone allow read")
    try:
        _refused(data, "unsafe_acl")
        assert engine.status(data) == {"ledger": "refused", "reason": "unsafe_acl"}
        out = subprocess.run(["/bin/ls", "-led", str(path)], capture_output=True, text=True).stdout
        assert "group:everyone allow" in out                         # never fixed
    finally:
        _clear_acl(path)
    assert run(data, settings(), [event()])["status"] == "ran"


@darwin_only
def test_mac_deny_acl_is_harmless_and_writable_data_acl_refused(tmp_path):
    data = make_data(tmp_path)
    _acl(data, "everyone deny write")
    try:
        assert len(run(data, settings(), [event()])["completed"]) == 1
    finally:
        _clear_acl(data)
    _acl(data, "everyone allow read,list")
    try:
        assert run(data, settings(), [event()])["status"] == "ran"   # workspace: readable is not writable
    finally:
        _clear_acl(data)
    _acl(data, "everyone allow add_file,delete_child")
    try:
        _refused(data, "unsafe_acl")
    finally:
        _clear_acl(data)


@darwin_only
def test_mac_acl_on_artifact_blocks_viewer_and_undo(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    run(data, s, [event()])
    a = listed(data)[0]
    p = data / "missions" / "artifacts" / a["filename"]
    _acl(p, "everyone allow read")
    try:
        assert engine.read_artifact(data, s, a["id"], now=NOW)["reason"] == "artifact_unsafe"
        assert engine.undo(data, s, missions(data)[0]["id"], now=NOW)["reason"] == "artifact_unsafe"
    finally:
        _clear_acl(p)
    assert engine.read_artifact(data, s, a["id"], now=NOW)["ok"]


@darwin_only
def test_mac_inherited_allow_acl_refuses_new_root(tmp_path):
    data = make_data(tmp_path)
    _acl(data, "everyone allow read,file_inherit,directory_inherit,only_inherit")
    try:
        _refused(data, "unsafe_acl")                                 # created missions/ inherited the entry
        assert (data / "missions").is_dir()
    finally:
        _clear_acl(data)
        _clear_acl(data / "missions")


# ---------------------------------------------------------------- hard links (all platforms)

def test_hard_linked_ledger_refused_everywhere(tmp_path):
    data = make_data(tmp_path)
    run(data, settings(), [])
    os.link(data / "missions" / "ledger.db", tmp_path / "copy.db")
    _refused(data, "unsafe_links")


def test_hard_linked_artifact_refused_by_viewer(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    run(data, s, [event()])
    a = listed(data)[0]
    os.link(data / "missions" / "artifacts" / a["filename"], tmp_path / "extra")
    assert engine.read_artifact(data, s, a["id"], now=NOW)["reason"] == "artifact_unsafe"


# ---------------------------------------------------------------- retention with a locked file

def test_locked_file_is_retried_by_later_retention(tmp_path, monkeypatch):
    data = make_data(tmp_path)
    s = settings(retention={"cleanup_consent": True}, caps={"artifact_days": 1, "metadata_days": 2})
    run(data, s, [event()])
    files = {a["name"]: data / "missions" / "artifacts" / a["filename"] for a in listed(data)}
    real = os.unlink
    locked = {files["brief"]}

    def unlink(path, *a, **k):
        if Path(path) in locked:
            raise PermissionError(13, "sharing violation")          # Windows: open without FILE_SHARE_DELETE
        return real(path, *a, **k)

    monkeypatch.setattr(artifacts.os, "unlink", unlink)
    later = NOW + timedelta(days=1, hours=1)
    run(data, s, [event(now=later)], now=later)
    state = lambda: {r["name"]: r["state"] for r in rows(data, "SELECT * FROM artifacts")}
    assert state()["brief"] == "unlisted" and files["brief"].exists()
    assert all(state()[n] == "purged" for n in ("comparison", "intro1", "intro2"))
    locked.clear()
    run(data, s, [event(now=later)], now=later + timedelta(minutes=10))
    assert state()["brief"] == "purged" and not files["brief"].exists()


# ---------------------------------------------------------------- simultaneous visibility

def _visible(data, s, now):
    """What a concurrent reader can see: listed generations per occurrence and readable artifact ids."""
    seen = {}
    for r in rows(data, "SELECT a.id, m.occurrence_id, m.generation FROM artifacts a JOIN missions m "
                        "ON m.id = a.mission_id WHERE a.state = 'listed'"):
        seen.setdefault(r["occurrence_id"], set()).add(r["generation"])
    readable = {r["id"] for r in rows(data, "SELECT id FROM artifacts")
                if engine.read_artifact(data, s, r["id"], now=now)["ok"]}
    return seen, readable


def test_reader_never_sees_two_generations_or_unverified_files(tmp_path, monkeypatch):
    data = make_data(tmp_path)
    s = settings()
    snaps = []

    def checkpoint(name):
        if (data / "missions" / "ledger.db").exists():
            snaps.append((name, *_visible(data, s, NOW)))

    monkeypatch.setattr(engine, "_checkpoint", checkpoint)
    run(data, s, [event(), event("occ-2", kind="deadline", hours=30)])
    first = {r["id"] for r in listed(data)}
    run(data, s, [event(revision=2), event("occ-2", kind="deadline", hours=30)],
        now=NOW + timedelta(minutes=10))
    assert {n for n, *_ in snaps} >= {"staged", "written", "verified", "listed"}
    for name, seen, readable in snaps:
        assert all(len(gens) == 1 for gens in seen.values()), name
        listed_ids = {r["id"] for r in rows(data, "SELECT id FROM artifacts WHERE state IN ('listed', 'unlisted')")}
        assert readable <= listed_ids | first, name
    by_name = {}
    for name, seen, readable in snaps:
        by_name.setdefault(name, []).append(seen.get("occ-1", set()))
    assert by_name["staged"][-1] == set()               # old generation unlisted before the new one is staged
    final = rows(data, "SELECT m.generation FROM artifacts a JOIN missions m ON m.id = a.mission_id "
                       "WHERE a.state = 'listed' AND m.occurrence_id = 'occ-1'")
    assert {r["generation"] for r in final} == {2}


def test_staged_and_verified_outputs_are_not_readable(tmp_path, monkeypatch):
    data = make_data(tmp_path)
    s = settings()
    seen = {}

    def checkpoint(name):
        if name in ("staged", "written", "verified"):
            ids = [r["id"] for r in rows(data, "SELECT id FROM artifacts")]
            seen[name] = {engine.read_artifact(data, s, i, now=NOW)["reason"] for i in ids}

    monkeypatch.setattr(engine, "_checkpoint", checkpoint)
    run(data, s, [event()])
    assert seen and all(v == {"not_listed"} for v in seen.values()), seen


# ---------------------------------------------------------------- expiry edges

def test_artifact_expiry_boundary_is_exclusive(tmp_path):
    data = make_data(tmp_path)
    s = settings(caps={"artifact_days": 1})
    run(data, s, [event()])
    a = listed(data)[0]
    edge = store.parse_ts(a["expires_at"])
    assert engine.read_artifact(data, s, a["id"], now=edge - timedelta(microseconds=1))["ok"]
    assert engine.read_artifact(data, s, a["id"], now=edge)["reason"] == "expired"
    assert engine.undo(data, s, missions(data)[0]["id"], now=edge)["reason"] == "undo_expired"
    assert (data / "missions" / "artifacts" / a["filename"]).read_bytes() == \
        OUTPUTS["conference"][a["name"]].encode()
