"""F1 (follow-up to T7, issue #2): ``store._private`` only tightens what is Ruby's own.

T7 made the workspace 0700 and ``ruby.db``/``-wal``/``-shm`` 0600. These tests pin the containment around that:

- An unrelated, pre-existing user directory passed as the data dir (it holds non-Ruby entries) keeps its mode; Ruby's
  own DB files in it are still private. A workspace holding only Ruby state (including the empty one a Hermes
  profile pre-creates) is still tightened.
- A ``ruby.db``/``-wal``/``-shm`` with more than one hard link is left alone, so the other name's file keeps its mode.
- A path swapped for a symlink between the check and the chmod is never followed: neither the target directory nor the
  target file changes mode.

POSIX only; every path is a synthetic fixture under the test's tmp directory.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from collector_helpers import NOW
from ruby import paths, store

POSIX = pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")


@pytest.fixture
def umask022():
    old = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(old)


def mode(p: Path) -> int:
    return stat.S_IMODE(os.lstat(p).st_mode)


def sidecars(db: Path) -> list[Path]:
    return [db, Path(f"{db}-wal"), Path(f"{db}-shm")]


def make_store(data: Path) -> Path:
    conn = store.open_store(data)
    store.acquire_lease(conn, "f1", "probe", 60, NOW)
    conn.close()
    return paths.db_path(data)


# ---------- unrelated pre-existing directories ----------

@POSIX
def test_unrelated_user_dir_keeps_its_mode_but_ruby_files_are_private(tmp_path, umask022):
    docs = tmp_path / "Documents"
    docs.mkdir()
    os.chmod(docs, 0o755)
    (docs / "notes.txt").write_text("synthetic user file\n")
    os.chmod(docs / "notes.txt", 0o644)
    (docs / "Projects").mkdir()
    os.chmod(docs / "Projects", 0o755)

    conn = store.open_store(docs)
    try:
        store.acquire_lease(conn, "f1", "probe", 60, NOW)
        assert mode(docs) == 0o755, "an unrelated directory passed as data_dir must keep its mode"
        assert mode(docs / "notes.txt") == 0o644
        assert mode(docs / "Projects") == 0o755
        db = paths.db_path(docs)
        assert {p.name: mode(p) for p in sidecars(db)} == {p.name: 0o600 for p in sidecars(db)}
    finally:
        conn.close()

    # reopen of a store an older build left broad in that directory: the files tighten, the directory does not
    db = paths.db_path(docs)
    for opener in (store.open_existing, store.open_store):
        for p in sidecars(db):
            if p.exists():
                os.chmod(p, 0o644)
        again = opener(docs)
        assert again is not None
        try:
            assert again.execute("SELECT holder FROM leases WHERE name = 'f1'").fetchone()[0] == "probe"
            assert mode(docs) == 0o755, opener.__name__
            assert mode(docs / "notes.txt") == 0o644, opener.__name__
            present = [p for p in sidecars(db) if p.exists()]
            assert {p.name: mode(p) for p in present} == {p.name: 0o600 for p in present}, opener.__name__
        finally:
            again.close()


@POSIX
def test_hermes_precreated_empty_workspace_is_still_tightened(tmp_path, umask022):
    data = tmp_path / "profiles" / "ruby" / "workspace"
    data.mkdir(parents=True)  # Hermes creates the profile's workspace (0755 under umask 022) before Ruby installs
    assert mode(data) == 0o755
    conn = store.open_store(data)
    try:
        assert mode(data) == 0o700
        assert mode(paths.db_path(data)) == 0o600
    finally:
        conn.close()


@POSIX
def test_existing_ruby_workspace_with_only_ruby_state_is_still_tightened(tmp_path, umask022):
    data = tmp_path / "workspace"
    db = make_store(data)
    (data / "HOLD").write_text("")
    (data / "config.json").write_text("{}")
    (data / "metrics").mkdir()
    os.chmod(data, 0o755)
    for p in sidecars(db):
        if p.exists():
            os.chmod(p, 0o644)
    for opener in (store.open_existing, store.open_store):
        os.chmod(data, 0o755)
        conn = opener(data)
        assert conn is not None
        try:
            assert mode(data) == 0o700, opener.__name__
            assert mode(db) == 0o600, opener.__name__
        finally:
            conn.close()


# ---------- hard links ----------

@POSIX
def test_hardlinked_db_is_not_chmodded(tmp_path, umask022):
    data = tmp_path / "workspace"
    db = make_store(data)
    os.chmod(db, 0o644)
    shared = tmp_path / "elsewhere" / "shared-copy.db"
    shared.parent.mkdir()
    os.link(db, shared)
    for opener in (store.open_existing, store.open_store):
        conn = opener(data)
        assert conn is not None
        try:
            assert conn.execute("SELECT holder FROM leases WHERE name = 'f1'").fetchone()[0] == "probe"
            assert mode(shared) == 0o644, f"{opener.__name__} changed a file reachable through another hard link"
            assert mode(data) == 0o700, opener.__name__
        finally:
            conn.close()


@POSIX
@pytest.mark.parametrize("name", ["ruby.db-wal", "ruby.db-shm"])
def test_hardlinked_sidecar_is_not_chmodded(tmp_path, umask022, name):
    data = tmp_path / "workspace"
    data.mkdir()
    (data / "ruby.db").write_bytes(b"")
    victim = tmp_path / "user-file.txt"
    victim.write_text("synthetic user file\n")
    os.chmod(victim, 0o644)
    os.link(victim, data / name)
    store._private(data)
    assert mode(victim) == 0o644
    assert mode(data) == 0o700


# ---------- symlinks swapped in between check and chmod ----------

def _swap_after_stat(monkeypatch, match, swap):
    """Run ``swap`` right after the first no-follow stat of a path matching ``match`` (a check-then-chmod race)."""
    state = {"swapped": False}
    real_lstat, real_stat = os.lstat, os.stat

    def fire(p):
        if not state["swapped"] and match(os.fspath(p)):
            state["swapped"] = True
            swap()

    def lstat(p, *a, **k):
        r = real_lstat(p, *a, **k)
        fire(p)
        return r

    def stat_(p, *a, **k):
        r = real_stat(p, *a, **k)
        if k.get("follow_symlinks", True) is False:
            fire(p)
        return r

    monkeypatch.setattr(os, "lstat", lstat)
    monkeypatch.setattr(os, "stat", stat_)
    return state


@POSIX
def test_data_dir_swapped_for_symlink_does_not_chmod_the_target(tmp_path, umask022, monkeypatch):
    data = tmp_path / "workspace"
    data.mkdir()
    (data / "ruby.db").write_bytes(b"")
    os.chmod(data, 0o755)
    victim = tmp_path / "Shared"
    victim.mkdir()
    os.chmod(victim, 0o755)
    (victim / "readme.txt").write_text("synthetic\n")
    moved = tmp_path / "workspace.moved"

    def swap():
        os.rename(data, moved)
        os.symlink(victim, data)

    state = _swap_after_stat(monkeypatch, lambda s: s == str(data), swap)
    store._private(data)
    monkeypatch.undo()
    assert state["swapped"], "the race was not exercised"
    assert mode(victim) == 0o755, "chmod followed a symlink swapped in for the data dir"
    assert mode(victim / "readme.txt") == 0o644


@POSIX
@pytest.mark.parametrize("name", ["ruby.db", "ruby.db-wal", "ruby.db-shm"])
def test_store_file_swapped_for_symlink_does_not_chmod_the_target(tmp_path, umask022, monkeypatch, name):
    data = tmp_path / "workspace"
    data.mkdir(mode=0o700)
    for n in ("ruby.db", "ruby.db-wal", "ruby.db-shm"):
        (data / n).write_bytes(b"")
        os.chmod(data / n, 0o644)
    victim = tmp_path / "user-file.txt"
    victim.write_text("synthetic user file\n")
    os.chmod(victim, 0o644)
    target = data / name

    def swap():
        os.unlink(target)
        os.symlink(victim, target)

    state = _swap_after_stat(monkeypatch, lambda s: os.path.basename(s) == name, swap)
    store._private(data)
    monkeypatch.undo()
    assert state["swapped"], "the race was not exercised"
    assert mode(victim) == 0o644, f"chmod followed a symlink swapped in for {name}"
