"""An orphaned pause record must survive both lift paths until a matched restore."""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from ruby import hold_lock, phone, review_epoch
from test_spaces_pause_cycle import NO_TOKEN, SHORT, World


@pytest.mark.parametrize("expiry", [False, True], ids=["resume", "expiry"])
@pytest.mark.parametrize("kind", ["byte", "garbage", "header", "partial page", "lost page", "foreign",
                                  "other workspace", "empty", "directory", pytest.param(
    "symlink", marks=pytest.mark.skipif(os.name != "posix", reason="requires symlink privilege"))])
def test_placeholder_cannot_end_pause(tmp_path, monkeypatch, kind, expiry):
    w = World(tmp_path).enroll()
    token = w.review()
    w.hold("phone short")
    db = w.data / "spaces" / "state.sqlite3"
    saved = db.rename(tmp_path / "saved")
    if kind == "foreign":
        db.touch(mode=0o600)
        with sqlite3.connect(db) as conn:
            conn.execute("PRAGMA user_version = 1")
            conn.execute("CREATE TABLE unrelated(value BLOB)")
            conn.execute("INSERT INTO unrelated VALUES (zeroblob(131072))")
        conn.close()
    elif kind == "other workspace":
        other = World(tmp_path / "other").enroll()
        other.review()
        (other.data / "spaces" / db.name).rename(db)
    elif kind in ("byte", "garbage", "header", "partial page", "lost page"):
        raw = saved.read_bytes()
        page = int.from_bytes(raw[16:18], "big")
        db.touch(mode=0o600)
        db.write_bytes({"byte": b"x", "garbage": b"x" * len(raw), "header": raw[:100],
                        "partial page": raw[:-1], "lost page": raw[:-(65536 if page == 1 else page)]}[kind])
    elif kind == "empty":
        db.touch(mode=0o600)
    elif kind == "directory":
        db.mkdir(mode=0o700)
        (db / "keep").write_bytes(b"unrelated")
    else:
        db.symlink_to(saved)  # following this would see an intact, nonempty database
    before = w.files(), w.hold_file.read_bytes(), saved.read_bytes(), db.lstat().st_ino
    checked = []
    lstat = os.lstat

    def observe(path, **kwargs):
        if isinstance(path, (str, Path)) and Path(path) == db:
            owner = hold_lock._local.owner
            checked.append(owner.publishing and owner.data == w.data)
        return lstat(path, **kwargs)

    with monkeypatch.context() as m:
        connect = Mock(side_effect=AssertionError("no SQLite under HOLD"))
        m.setattr(sqlite3, "connect", connect)
        m.setattr(os, "lstat", observe)
        if expiry:
            w.now += SHORT
            assert phone.expire_hold(w.data, w.when) is False
        else:
            with pytest.raises(review_epoch.UnsafeEpoch):
                phone.lift_phone_hold(w.data, now=w.when)
        assert checked and all(checked)
        connect.assert_not_called()
    assert (w.files(), w.hold_file.read_bytes(), saved.read_bytes(), db.lstat().st_ino) == before
    if kind == "symlink":
        assert db.readlink() == saved
    db.rename(tmp_path / "placeholder")
    saved.rename(db)
    assert w.ok("status", "operator")["enabled"] is True
    if expiry:
        assert phone.expire_hold(w.data, w.when) is True
    else:
        w.lift("phone")
    assert not w.hold_file.exists()
    assert w.ask("confirm", token=token) == NO_TOKEN
    w.fresh_work_succeeds_once()


def test_first_install_and_resume(tmp_path):
    w = World(tmp_path)
    w.hold("phone short")
    w.lift("phone")
    assert not (w.data / "spaces").exists()
    w.enroll()
    w.hold("phone short")
    w.lift("phone")
    assert set(w.files()) == {"state.sqlite3"}
    w.fresh_work_succeeds_once()


@pytest.mark.parametrize("size", [512, 4096, 65536])
def test_lift_with_repacked_store(tmp_path, size):
    w = World(tmp_path).enroll()
    token = w.review()
    w.hold("phone short")
    db = w.data / "spaces" / "state.sqlite3"
    conn = sqlite3.connect(db)
    try:
        conn.execute(f"PRAGMA page_size = {size}")
        conn.execute("PRAGMA auto_vacuum = FULL")
        conn.execute("VACUUM")
    finally:
        conn.close()
    assert w.ok("status", "operator")["enabled"]
    original = db.read_bytes()
    w.lift("phone")
    assert db.read_bytes() == original
    assert w.ask("confirm", token=token) == NO_TOKEN


def test_lift_does_not_release_same_process_writer_lock(tmp_path):
    w = World(tmp_path).enroll()
    w.review()
    w.hold("phone short")
    db = w.data / "spaces" / "state.sqlite3"
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        w.lift("phone")
        code = """import sqlite3, sys
try:
    sqlite3.connect(sys.argv[1], timeout=0).execute('BEGIN IMMEDIATE')
except sqlite3.OperationalError as exc:
    if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
        sys.exit(0)
    raise
sys.exit('writer lock lost')
"""
        subprocess.run([sys.executable, "-IBS", "-c", code, str(db)], check=True, timeout=10)
    finally:
        conn.close()
