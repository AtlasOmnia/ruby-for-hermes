"""Private mission ledger: ``<data>/missions/ledger.db`` (SQLite, versioned migrations).

Root safety (checked on every open, before SQLite touches anything; all checks are
:mod:`ruby.missions.permissions`, so they hold on POSIX, macOS extended ACLs and Windows NTFS ACLs alike):

* ``<data>`` must be a real directory (not a link/junction/reparse point), owned by this user and not writable
  by anyone else.
* ``<data>/missions`` and ``<data>/missions/artifacts`` are created owner-only (POSIX ``0700``; Windows a protected
  DACL for this user, SYSTEM and Administrators); an existing one must be a real directory owned by this user that
  nobody else can access. Nothing is ever "fixed up": an unsafe root is refused.
* ``ledger.db`` is created exclusively ``0600`` (no-follow) before SQLite opens it; an existing ledger and its
  ``-wal``/``-shm``/``-journal`` siblings must be owner-only regular files with one hard link (no links).

The ledger is bound to one profile/environment on first open; another binding is refused (``wrong_profile``).
It holds only identifiers, digests, codes and times: never titles, goals, outputs or any free text.

Concurrency: one worker lease row (``slot = 1``) with a monotonically increasing fencing token. Every worker commit
runs in a short ``BEGIN IMMEDIATE`` transaction that first re-checks the lease owner and fence
(:func:`fenced`); no transaction spans I/O.
"""
from __future__ import annotations

import os
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ruby import win_io
from ruby.missions import permissions

SCHEMA_VERSION = 1
ROOT_NAME = "missions"
LEDGER_NAME = "ledger.db"
ARTIFACTS_NAME = "artifacts"
_SIDECARS = ("-wal", "-shm", "-journal")

MIGRATIONS = (
    """
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE worker_lease (slot INTEGER PRIMARY KEY CHECK (slot = 1), owner TEXT, fence INTEGER NOT NULL,
                               expires_at TEXT);
    CREATE TABLE missions (
        id TEXT PRIMARY KEY, occurrence_id TEXT NOT NULL, lane TEXT NOT NULL, recipe TEXT NOT NULL,
        revision INTEGER NOT NULL, generation INTEGER NOT NULL, input_digest TEXT NOT NULL,
        catalog_id TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL, mode TEXT NOT NULL,
        capabilities TEXT NOT NULL, outputs TEXT NOT NULL, required TEXT NOT NULL, public INTEGER NOT NULL,
        policy_revision INTEGER NOT NULL, plan_digest TEXT NOT NULL, approved_digest TEXT, approved_at TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deadline TEXT NOT NULL, expires_at TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, retry_at TEXT, rank REAL NOT NULL DEFAULT 0,
        listed INTEGER NOT NULL DEFAULT 0, output_count INTEGER NOT NULL DEFAULT 0, withheld INTEGER NOT NULL DEFAULT 0,
        UNIQUE (occurrence_id, revision), UNIQUE (occurrence_id, generation));
    CREATE TABLE steps (mission_id TEXT NOT NULL REFERENCES missions(id) ON DELETE CASCADE, name TEXT NOT NULL,
                        status TEXT NOT NULL, fence INTEGER, updated_at TEXT NOT NULL, PRIMARY KEY (mission_id, name));
    CREATE TABLE attempts (mission_id TEXT NOT NULL REFERENCES missions(id) ON DELETE CASCADE, n INTEGER NOT NULL,
                           fence INTEGER NOT NULL, started_at TEXT NOT NULL, outcome TEXT,
                           PRIMARY KEY (mission_id, n));
    CREATE TABLE reservations (mission_id TEXT NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
                               kind TEXT NOT NULL, amount INTEGER NOT NULL, day TEXT NOT NULL,
                               created_at TEXT NOT NULL, PRIMARY KEY (mission_id, kind));
    CREATE INDEX reservations_day ON reservations (kind, day);
    CREATE TABLE artifacts (id TEXT PRIMARY KEY, mission_id TEXT NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
                            generation INTEGER NOT NULL, name TEXT NOT NULL, filename TEXT NOT NULL UNIQUE,
                            digest TEXT NOT NULL, size INTEGER NOT NULL, source_revision INTEGER NOT NULL,
                            state TEXT NOT NULL, fence INTEGER NOT NULL, created_at TEXT NOT NULL,
                            expires_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE UNIQUE INDEX artifacts_live ON artifacts (mission_id, name)
        WHERE state IN ('staged', 'verified', 'listed');
    CREATE TABLE transitions (seq INTEGER PRIMARY KEY AUTOINCREMENT, mission_id TEXT NOT NULL, from_status TEXT,
                              to_status TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL);
    CREATE TABLE feedback (mission_id TEXT PRIMARY KEY REFERENCES missions(id) ON DELETE CASCADE,
                           lane TEXT NOT NULL, recipe TEXT NOT NULL, generation INTEGER NOT NULL,
                           label TEXT NOT NULL, reversed INTEGER NOT NULL DEFAULT 0, at TEXT NOT NULL);
    CREATE TABLE proposals (id TEXT PRIMARY KEY, lane TEXT NOT NULL, recipe TEXT NOT NULL, kind TEXT NOT NULL,
                            status TEXT NOT NULL, evidence INTEGER NOT NULL, created_at TEXT NOT NULL,
                            decided_at TEXT);
    CREATE UNIQUE INDEX proposals_open ON proposals (lane, recipe) WHERE status = 'open';
    CREATE TABLE preferences (lane TEXT NOT NULL, recipe TEXT NOT NULL, kind TEXT NOT NULL,
                              proposal_id TEXT NOT NULL, evidence INTEGER NOT NULL, accepted_at TEXT NOT NULL,
                              PRIMARY KEY (lane, recipe));
    INSERT INTO worker_lease (slot, owner, fence, expires_at) VALUES (1, NULL, 0, NULL);
    """,
)


class LedgerError(Exception):
    """Ledger refused; ``code`` is stable and content-free."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class FenceLost(Exception):
    """The worker lease moved on (expired and taken over): no commit is allowed."""


@dataclass(frozen=True)
class Lease:
    owner: str
    fence: int
    expires_at: str


def ts(dt: datetime) -> str:
    """Fixed-width UTC timestamp (lexicographic order == time order)."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_ts(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- root safety

def root(data) -> Path:
    return Path(data) / ROOT_NAME


def artifacts_dir(data) -> Path:
    return root(data) / ARTIFACTS_NAME


def _guarded(check, *args, **kwargs):
    try:
        return check(*args, **kwargs)
    except permissions.UnsafeStorage as exc:
        raise LedgerError("root_missing" if exc.code == "missing" else exc.code) from None


def _check_dir(path: Path, *, private: bool) -> None:
    _guarded(permissions.check_dir, path, private=private)


def _check_file(path: Path) -> bool:
    """True if ``path`` exists and is a safe regular file; False if absent; raises if unsafe."""
    return _guarded(permissions.check_file, path, private=True)


def _mkdir_private(path: Path) -> None:
    _guarded(permissions.make_private_dir, path)


def ensure_root(data) -> Path:
    data = Path(data)
    _check_dir(data, private=False)
    base = root(data)
    _mkdir_private(base)
    _mkdir_private(base / ARTIFACTS_NAME)
    return base


def check_root(data) -> bool:
    """Read-only check: True when an existing safe ledger root is present, False when absent."""
    data = Path(data)
    _check_dir(data, private=False)
    base = root(data)
    try:
        os.lstat(base)
    except FileNotFoundError:
        return False
    _check_dir(base, private=True)
    _check_dir(base / ARTIFACTS_NAME, private=True)
    return _check_file(base / LEDGER_NAME)


# ---------------------------------------------------------------- connection and migration

def _connect(path: Path) -> sqlite3.Connection:
    for suffix in _SIDECARS:
        _check_file(Path(str(path) + suffix))
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current > SCHEMA_VERSION:
        raise LedgerError("schema_newer")
    for version in range(current + 1, SCHEMA_VERSION + 1):
        conn.execute("BEGIN IMMEDIATE")
        try:
            if conn.execute("PRAGMA user_version").fetchone()[0] >= version:
                conn.execute("ROLLBACK")
                continue
            for statement in MIGRATIONS[version - 1].split(";"):
                if statement.strip():
                    conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {version}")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise


def _bind(conn: sqlite3.Connection, profile: str, environment: str) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = dict(conn.execute("SELECT key, value FROM meta WHERE key IN ('profile', 'environment')").fetchall())
        if not rows:
            conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)",
                             [("profile", profile), ("environment", environment)])
        elif rows.get("profile") != profile or rows.get("environment") != environment:
            raise LedgerError("wrong_profile")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def open_ledger(data, profile: str, environment: str) -> sqlite3.Connection:
    """Create (if needed), migrate and bind the ledger. Raises :class:`LedgerError`."""
    base = ensure_root(data)
    path = base / LEDGER_NAME
    if not _check_file(path):
        try:
            os.close(win_io.open_file(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            pass
        except OSError:
            raise LedgerError("unsafe_link") from None
        _check_file(path)
    conn = _connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        migrate(conn)
        _bind(conn, profile, environment)
        for suffix in _SIDECARS:
            _check_file(Path(str(path) + suffix))
    except BaseException:
        conn.close()
        raise
    return conn


def open_existing(data, profile: str | None = None, environment: str | None = None) -> sqlite3.Connection | None:
    """Open an existing ledger without creating anything; ``None`` when absent. Binding checked when given."""
    if not check_root(data):
        return None
    conn = _connect(root(data) / LEDGER_NAME)
    try:
        if conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            raise LedgerError("schema_mismatch")
        if profile is not None:
            rows = dict(conn.execute("SELECT key, value FROM meta WHERE key IN ('profile', 'environment')"))
            if rows.get("profile") != profile or rows.get("environment") != environment:
                raise LedgerError("wrong_profile")
    except BaseException:
        conn.close()
        raise
    return conn


# ---------------------------------------------------------------- transactions, meta, lease

@contextmanager
def tx(conn: sqlite3.Connection):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


@contextmanager
def fenced(conn: sqlite3.Connection, lease: Lease):
    """Worker commit: only while ``lease`` is still the current owner and fence."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT owner, fence FROM worker_lease WHERE slot = 1").fetchone()
        if row is None or row["owner"] != lease.owner or row["fence"] != lease.fence:
            raise FenceLost()
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def lease_current(conn: sqlite3.Connection, lease: Lease) -> bool:
    try:
        row = conn.execute("SELECT owner, fence FROM worker_lease WHERE slot = 1").fetchone()
    except sqlite3.Error:
        return False
    return row is not None and row["owner"] == lease.owner and row["fence"] == lease.fence


def get_meta(conn: sqlite3.Connection, key: str, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return default if row is None else row["value"]


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (key, value))


def acquire_lease(conn: sqlite3.Connection, now: datetime, ttl: timedelta) -> Lease | None:
    """One active worker per profile: take the lease unless another live owner holds it. Bumps the fence."""
    with tx(conn):
        row = conn.execute("SELECT owner, fence, expires_at FROM worker_lease WHERE slot = 1").fetchone()
        if row["owner"] is not None and row["expires_at"] is not None and row["expires_at"] > ts(now):
            return None
        lease = Lease(secrets.token_hex(16), row["fence"] + 1, ts(now + ttl))
        conn.execute("UPDATE worker_lease SET owner = ?, fence = ?, expires_at = ? WHERE slot = 1",
                     (lease.owner, lease.fence, lease.expires_at))
    return lease


def release_lease(conn: sqlite3.Connection, lease: Lease) -> None:
    try:
        with tx(conn):
            conn.execute("UPDATE worker_lease SET owner = NULL, expires_at = NULL WHERE slot = 1 AND owner = ? "
                         "AND fence = ?", (lease.owner, lease.fence))
    except sqlite3.Error:
        pass                                  # an unreleased lease simply expires


def transition(conn: sqlite3.Connection, mission_id: str, old: str | None, new: str, reason: str, now: datetime,
               **fields) -> None:
    """Status change plus content-free history row (inside the caller's transaction)."""
    cols = {"status": new, "reason": reason, "updated_at": ts(now), **fields}
    sets = ", ".join(f"{k} = ?" for k in cols)
    conn.execute(f"UPDATE missions SET {sets} WHERE id = ?", (*cols.values(), mission_id))
    conn.execute("INSERT INTO transitions (mission_id, from_status, to_status, reason, at) VALUES (?, ?, ?, ?, ?)",
                 (mission_id, old, new, reason, ts(now)))


def mission(conn: sqlite3.Connection, mission_id: str):
    return conn.execute("SELECT * FROM missions WHERE id = ?", (mission_id,)).fetchone()
