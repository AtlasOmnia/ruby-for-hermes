"""Optional Ruby calendar executor: journal. Adapted from the MIT calendar executor."""
from __future__ import annotations

import json
import sqlite3
import stat
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
 id INTEGER PRIMARY KEY, request_id TEXT NOT NULL UNIQUE, action_type TEXT NOT NULL,
 level TEXT, origin_lane TEXT, status TEXT NOT NULL CHECK (status IN
 ('started','executed','rejected','refused','failed','undone','interrupted')), code TEXT,
 block_count INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL, finished_at TEXT, undo_token TEXT UNIQUE, undo_expires_at TEXT,
 inverse TEXT, response TEXT, undone_at TEXT, undo_ref TEXT, auth TEXT
);
CREATE INDEX IF NOT EXISTS actions_budget_idx ON actions(action_type, created_at, status);
CREATE TABLE IF NOT EXISTS blocks (
 block_id TEXT PRIMARY KEY, event_id TEXT NOT NULL, lane TEXT NOT NULL, etag TEXT,
 state TEXT NOT NULL CHECK (state IN ('active','removed')), created_request TEXT NOT NULL,
 updated_at TEXT NOT NULL, origin_day TEXT
);
CREATE TABLE IF NOT EXISTS grants (
 grant_id TEXT PRIMARY KEY, request_id TEXT NOT NULL, consumed_at TEXT NOT NULL, expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stops (marker TEXT PRIMARY KEY, epoch TEXT NOT NULL, observed_at TEXT NOT NULL);
"""

BUDGET_STATUSES = ("started", "executed", "undone", "interrupted")


def utc_iso(value) -> str:
    if isinstance(value, str):
        value = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware timestamp required")
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _json(value):
    return None if value is None else json.dumps(value, ensure_ascii=False, sort_keys=True,
                                                 separators=(",", ":"))


def open_journal(data_dir) -> sqlite3.Connection:
    from ..missions import permissions
    directory = Path(data_dir)
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    permissions.check_dir(directory, private=True)
    path = directory / "executor.db"
    if not path.exists() and not path.is_symlink():
        import os
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
    permissions.check_file(path, private=True)
    for candidate in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        try:
            mode = candidate.lstat().st_mode
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(mode):
            raise RuntimeError("unsafe journal path")
    conn = sqlite3.connect(path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def get_by_request(conn, request_id):
    return conn.execute("SELECT * FROM actions WHERE request_id=?", (request_id,)).fetchone()


def get_by_token(conn, token):
    return conn.execute("SELECT * FROM actions WHERE undo_token=?", (token,)).fetchone()


def started_rows(conn):
    return conn.execute("SELECT request_id FROM actions WHERE status='started'").fetchall()


def insert_started(conn, *, request_id, action_type, level, origin_lane, block_count, created_at,
                   inverse, undo_token, undo_expires_at, auth=None):
    """The undo log: written and committed before the first external write."""
    conn.execute(
        """INSERT INTO actions(request_id, action_type, level, origin_lane, status, block_count,
             created_at, inverse, undo_token, undo_expires_at, auth)
           VALUES (?, ?, ?, ?, 'started', ?, ?, ?, ?, ?, ?)""",
        (request_id, action_type, level, origin_lane, int(block_count), utc_iso(created_at),
         _json(inverse), undo_token, utc_iso(undo_expires_at) if undo_expires_at else None, auth),
    )
    conn.commit()


def update_inverse(conn, request_id, inverse):
    conn.execute("UPDATE actions SET inverse=? WHERE request_id=?", (_json(inverse), request_id))
    conn.commit()


def finish(conn, request_id, *, status, code, finished_at, response, keep_token=True):
    if keep_token:
        conn.execute("UPDATE actions SET status=?, code=?, finished_at=?, response=? WHERE request_id=?",
                     (status, code, utc_iso(finished_at), _json(response), request_id))
    else:
        conn.execute("""UPDATE actions SET status=?, code=?, finished_at=?, response=?, undo_token=NULL,
                          undo_expires_at=NULL WHERE request_id=?""",
                     (status, code, utc_iso(finished_at), _json(response), request_id))
    conn.commit()


def record_terminal(conn, *, request_id, action_type, level, origin_lane, status, code, block_count,
                    created_at, finished_at, response, auth=None):
    conn.execute(
        """INSERT INTO actions(request_id, action_type, level, origin_lane, status, code, block_count,
             created_at, finished_at, response, auth)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (request_id, action_type, level, origin_lane, status, code, int(block_count),
         utc_iso(created_at), utc_iso(finished_at), _json(response), auth),
    )
    conn.commit()


def mark_interrupted(conn, request_id, now, response):
    conn.execute(
        """UPDATE actions SET status='interrupted', code='interrupted', finished_at=?, response=?,
             undo_token=NULL, undo_expires_at=NULL WHERE request_id=? AND status='started'""",
        (utc_iso(now), _json(response), request_id),
    )
    conn.commit()


def mark_undone(conn, request_id, undo_ref, now):
    conn.execute("UPDATE actions SET status='undone', undone_at=?, undo_ref=? WHERE request_id=?",
                 (utc_iso(now), undo_ref, request_id))
    conn.commit()


def budget_used(conn, action_type, since) -> int:
    row = conn.execute(
        f"""SELECT COALESCE(SUM(block_count), 0) AS n FROM actions
           WHERE action_type=? AND created_at>=? AND
           (status IN ({",".join("?" * len(BUDGET_STATUSES))}) OR (status='failed' AND inverse IS NOT NULL))""",
        (action_type, utc_iso(since), *BUDGET_STATUSES),
    ).fetchone()
    return int(row["n"])


def get_block(conn, block_id):
    return conn.execute("SELECT * FROM blocks WHERE block_id=?", (block_id,)).fetchone()


def put_block(conn, *, block_id, event_id, lane, etag, state, created_request, now, origin_day=None):
    """Upsert a registry row. ``origin_day`` is set only when the row is first inserted, never updated."""
    conn.execute(
        """INSERT INTO blocks(block_id, event_id, lane, etag, state, created_request, updated_at, origin_day)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(block_id) DO UPDATE SET event_id=excluded.event_id, lane=excluded.lane,
             etag=excluded.etag, state=excluded.state, updated_at=excluded.updated_at""",
        (block_id, event_id, lane, etag, state, created_request, utc_iso(now), origin_day),
    )
    conn.commit()


def grant_used(conn, grant_id) -> bool:
    return conn.execute("SELECT 1 FROM grants WHERE grant_id=?", (grant_id,)).fetchone() is not None


def record_grant(conn, *, grant_id, request_id, consumed_at, expires_at) -> bool:
    """Replay fence: False if this grant id was already consumed (UNIQUE)."""
    try:
        conn.execute("INSERT INTO grants(grant_id, request_id, consumed_at, expires_at) VALUES (?, ?, ?, ?)",
                     (grant_id, request_id, utc_iso(consumed_at), utc_iso(expires_at)))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        return False
    return True


def record_stop(conn, marker, epoch, now) -> bool:
    """Record an observed STOP marker once; False if this marker was already seen."""
    try:
        conn.execute("INSERT INTO stops(marker, epoch, observed_at) VALUES (?, ?, ?)",
                     (marker, utc_iso(epoch), utc_iso(now)))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        return False
    return True


def stop_epoch(conn):
    row = conn.execute("SELECT MAX(epoch) AS e FROM stops").fetchone()
    return datetime.fromisoformat(row["e"]) if row and row["e"] else None


def summary(conn, since) -> dict:
    rows = conn.execute(
        "SELECT action_type, status, COUNT(*) AS n FROM actions WHERE created_at>=? "
        "GROUP BY action_type, status ORDER BY action_type, status", (utc_iso(since),)).fetchall()
    out: dict[str, dict[str, int]] = {}
    for row in rows:
        out.setdefault(row["action_type"], {})[row["status"]] = int(row["n"])
    return out
