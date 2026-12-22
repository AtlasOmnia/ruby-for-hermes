"""T7 remediation (issue #2): private store modes and observer-bounded source-store reads.

- Ruby's own store: under umask 022 the workspace is 0700 and ``ruby.db``/``-wal``/``-shm`` are 0600, at creation
  and on reopen of a store left broader by an older build (POSIX only).
- Source stores (Hermes session stores, Apple Mail's Envelope Index): a WAL store is read only through the approved
  ``ruby.sqlite_observer`` boundary. With a live writer and its SHM, the scan returns current committed
  (uncheckpointed WAL) rows and leaves the store's bytes and directory entries unchanged. A WAL without SHM, or a
  platform without the observer, is an explicit refusal: no stale DB-only rows, no created sidecar, no source write.

All stores are synthetic, created under the test's tmp directory.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import stat
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from collector_helpers import ACCOUNTS, NOW, build_mail_db
from observer_probe import NOT_OBSERVED, OBSERVED
from session_fixtures import db_for, make_root
from ruby import paths, scanner, store
from ruby.collectors import mail

H = timedelta(hours=1)
POSIX = pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
OBSERVER = pytest.mark.skipif(not OBSERVED, reason=NOT_OBSERVED)
MAIL_CFG = {"accounts": {"Home Mail Example": "personal", "me@biz.example": "business",
                         "Work Mail Example": "work"}, "unmapped_lane": "work", "since_h": 24, "limit": 100}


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


def fingerprint(directory: Path) -> dict:
    """Directory entries with each regular file's size and SHA-256."""
    out = {}
    for p in sorted(directory.iterdir()):
        st = os.lstat(p)
        out[p.name] = (stat.S_IFMT(st.st_mode), st.st_size,
                       hashlib.sha256(p.read_bytes()).hexdigest() if stat.S_ISREG(st.st_mode) else None)
    return out


# ---------- Ruby's own store ----------

@POSIX
def test_new_store_is_private_under_umask_022(tmp_path, umask022):
    data = tmp_path / "workspace"
    conn = store.open_store(data)
    try:
        assert store.acquire_lease(conn, "t7", "probe", 60, NOW)
        db = paths.db_path(data)
        assert all(p.exists() for p in sidecars(db)), "WAL and SHM exist while the store is open"
        assert mode(data) == 0o700
        assert {p.name: mode(p) for p in sidecars(db)} == {p.name: 0o600 for p in sidecars(db)}
    finally:
        conn.close()


@POSIX
def test_reopen_tightens_a_store_left_broad_by_an_older_build(tmp_path, umask022):
    data = tmp_path / "workspace"
    conn = store.open_store(data)
    store.acquire_lease(conn, "t7", "probe", 60, NOW)
    db = paths.db_path(data)
    # an older build's modes (0755 workspace, 0644 files) while the WAL/SHM exist
    os.chmod(data, 0o755)
    for p in sidecars(db):
        os.chmod(p, 0o644)
    conn.close()

    for opener in (store.open_existing, store.open_store):
        for p in sidecars(db):
            if p.exists():
                os.chmod(p, 0o644)
        os.chmod(data, 0o755)
        again = opener(data)
        assert again is not None
        try:
            assert again.execute("SELECT holder FROM leases WHERE name = 't7'").fetchone()[0] == "probe"
            assert mode(data) == 0o700, opener.__name__
            present = [p for p in sidecars(db) if p.exists()]
            assert db in present
            assert {p.name: mode(p) for p in present} == {p.name: 0o600 for p in present}, opener.__name__
        finally:
            again.close()


# ---------- synthetic WAL source stores ----------

def wal_session_store(root: Path, profile: str = "default"):
    """A live Hermes-like session store in WAL mode with committed, uncheckpointed rows."""
    s = db_for(root, profile)
    s.conn.execute("PRAGMA journal_mode = WAL")
    s.conn.execute("PRAGMA wal_autocheckpoint = 0")
    sid = s.session(started=NOW - 3 * H)
    s.msg(sid, "user", "invented wal question", NOW - 3 * H)
    s.msg(sid, "assistant", "invented wal answer", NOW - 3 * H + timedelta(minutes=1))
    return s


def scan_cfg(root: Path) -> dict:
    return scanner.parse_config({"schema": "ruby-scan/v1", "hermes_root": str(root)})


def default_store(cfg: dict) -> dict:
    return next(s for s in cfg["stores"] if s["profile"] == "default")


def wal_mail_store(path: Path) -> sqlite3.Connection:
    """The synthetic Envelope Index switched to WAL with a live writer and one committed uncheckpointed message."""
    build_mail_db(path)
    w = sqlite3.connect(path, isolation_level=None)
    assert w.execute("PRAGMA journal_mode = WAL").fetchone()[0] == "wal"
    w.execute("PRAGMA wal_autocheckpoint = 0")
    now = int(NOW.timestamp())
    w.execute("INSERT INTO messages (ROWID, sender, subject_prefix, subject, date_received, mailbox, read, flagged, "
              "deleted, list_id_hash, automated_conversation, summary) VALUES (20, 1, '', 1, ?, 1, 0, 0, 0, NULL, 0, "
              "999)", (now - 600,))
    return w


def copy_without_shm(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    shutil.copyfile(f"{src}-wal", f"{dst}-wal")
    assert Path(f"{dst}-wal").stat().st_size > 0 and not Path(f"{dst}-shm").exists()


@OBSERVER
def test_scan_of_live_wal_store_reads_current_rows_without_touching_it(tmp_path):
    root = make_root(tmp_path)
    live = wal_session_store(root)
    try:
        db = root / "state.db"
        assert all(p.exists() for p in sidecars(db))
        before = fingerprint(root)
        ex = scanner.read_store(default_store(scan_cfg(root)), None, NOW, scan_cfg(root))
        assert ex["error"] is None
        assert [m["text"] for m in ex["messages"]] == ["invented wal question", "invented wal answer"]
        assert fingerprint(root) == before, "a WAL scan must not write the DB, its WAL or its SHM"
    finally:
        live.close()


@OBSERVER
def test_scan_of_wal_without_shm_is_refused_and_creates_nothing(tmp_path):
    src = make_root(tmp_path / "src")
    live = wal_session_store(src)
    root = make_root(tmp_path / "copy")
    try:
        copy_without_shm(src / "state.db", root / "state.db")
    finally:
        live.close()
    before = fingerprint(root)
    ex = scanner.read_store(default_store(scan_cfg(root)), None, NOW, scan_cfg(root))
    assert ex["error"] == "db_error" and ex["messages"] == [] and ex["high_water"] is None
    assert fingerprint(root) == before, "no -shm may be created beside the source store"


@OBSERVER
def test_scan_of_cleanly_closed_wal_store_creates_nothing(tmp_path):
    """WAL header, writer gone, no sidecars: the observer refuses (missing SHM fails closed, SQLITE-OBSERVER.md);
    in-process mode=ro would create the WAL/SHM beside the source."""
    root = make_root(tmp_path)
    wal_session_store(root).close()
    for side in sidecars(root / "state.db")[1:]:
        if side.exists():  # an empty persistent WAL may survive on Apple SQLite; no writer is open
            assert side.name.endswith("-shm") or side.stat().st_size == 0
            side.unlink()
    assert (root / "state.db").read_bytes()[18:20] == b"\x02\x02"  # still a WAL-mode database
    before = fingerprint(root)
    ex = scanner.read_store(default_store(scan_cfg(root)), None, NOW, scan_cfg(root))
    assert fingerprint(root) == before
    assert ex["error"] == "db_error" and ex["messages"] == [] and ex["high_water"] is None


@OBSERVER
def test_scanner_connection_on_wal_store_is_observer_backed_and_cursor_compatible(tmp_path):
    root = make_root(tmp_path)
    live = wal_session_store(root)
    db = root / "state.db"
    try:
        before = fingerprint(root)
        conn = scanner.connect_ro(db, 2000)
        try:
            assert not isinstance(conn, sqlite3.Connection), "a WAL source store is never opened in-process"
            assert {r["name"] for r in conn.execute("PRAGMA table_info(messages)")} >= {"id", "content"}
            cur = conn.execute("SELECT id, content FROM messages ORDER BY id DESC")
            assert [r["content"] for r in cur.fetchmany(1)] == ["invented wal answer"]
            assert [r["content"] for r in cur.fetchmany(5)] == ["invented wal question"]
            assert cur.fetchmany(5) == []
            # each statement sees the latest committed state, as the in-process autocommit reader did
            live.msg(live.session(started=NOW - 2 * H), "user", "invented later row", NOW - 2 * H)
            assert conn.execute("SELECT count(*) FROM messages").fetchone()[0] == 3
            with pytest.raises(sqlite3.Error):
                conn.execute("DELETE FROM messages")
        finally:
            conn.close()
        after = fingerprint(root)
        changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
        assert set(before) == set(after) and changed <= {"state.db-wal", "state.db-shm"}  # only the writer's commit
    finally:
        live.close()


@OBSERVER
def test_mail_collect_on_live_wal_index_reads_current_rows_without_touching_it(tmp_path):
    index = tmp_path / "MailData" / "Envelope Index"
    index.parent.mkdir()
    live = wal_mail_store(index)
    try:
        assert all(p.exists() for p in sidecars(index))
        before = fingerprint(index.parent)
        res = mail.collect(MAIL_CFG, NOW, open_index=lambda: mail.connect_ro(index), accounts=lambda u: ACCOUNTS,
                           load_body=lambda r, u: None)
        assert res.coverage["ok"] is True, res.coverage
        assert "mail:20" in {r["ref"] for r in res.records}, "the committed WAL row is current data"
        assert fingerprint(index.parent) == before
    finally:
        live.close()


@OBSERVER
def test_mail_index_wal_without_shm_is_store_unavailable_and_creates_nothing(tmp_path):
    src = tmp_path / "src" / "Envelope Index"
    src.parent.mkdir()
    live = wal_mail_store(src)
    index = tmp_path / "MailData" / "Envelope Index"
    try:
        copy_without_shm(src, index)
    finally:
        live.close()
    before = fingerprint(index.parent)
    with pytest.raises(mail.base.CollectorError) as err:
        mail.connect_ro(index)
    assert str(err.value) == "store_unavailable"
    res = mail.collect(MAIL_CFG, NOW, open_index=lambda: mail.connect_ro(index), accounts=lambda u: ACCOUNTS,
                       load_body=lambda r, u: None)
    assert res.coverage["ok"] is False and res.coverage["error"] == "store_unavailable" and res.records == []
    assert fingerprint(index.parent) == before


@OBSERVER
def test_mail_connection_sees_each_new_commit(tmp_path):
    """mail_triage compares a before/after snapshot on one connection: a pinned snapshot would hide changes."""
    index = tmp_path / "MailData" / "Envelope Index"
    index.parent.mkdir()
    live = wal_mail_store(index)
    try:
        conn = mail.connect_ro(index)
        try:
            assert conn.execute("SELECT read FROM messages WHERE ROWID = 20").fetchone() == (0,)
            live.execute("UPDATE messages SET read = 1 WHERE ROWID = 20")
            assert conn.execute("SELECT read FROM messages WHERE ROWID = 20").fetchone() == (1,)
        finally:
            conn.close()
    finally:
        live.close()


@OBSERVER
def test_without_the_observer_a_wal_store_is_refused_not_read_in_process(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    live = wal_session_store(root)
    index = tmp_path / "MailData" / "Envelope Index"
    index.parent.mkdir()
    mlive = wal_mail_store(index)
    try:
        before = (fingerprint(root), fingerprint(index.parent))
        monkeypatch.setattr(sys, "platform", "unsupported")  # neither macOS nor Linux
        ex = scanner.read_store(default_store(scan_cfg(root)), None, NOW, scan_cfg(root))
        with pytest.raises(mail.base.CollectorError):
            mail.connect_ro(index)
        monkeypatch.undo()
        assert ex["error"] == "db_error" and ex["messages"] == []
        assert (fingerprint(root), fingerprint(index.parent)) == before
    finally:
        mlive.close()
        live.close()
