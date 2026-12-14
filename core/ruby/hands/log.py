"""Private SQLite action journal for Hands; stores pointers, inverses, and fixed codes only."""
from __future__ import annotations

import json
import sqlite3
import stat
from datetime import datetime, timezone
from pathlib import Path

MIGRATIONS = [
    """
    CREATE TABLE actions (
        id INTEGER PRIMARY KEY,
        request_id TEXT NOT NULL UNIQUE,
        action_type TEXT NOT NULL,
        level TEXT,
        origin_lane TEXT,
        why_ref TEXT,
        status TEXT NOT NULL CHECK (status IN
            ('started','executed','rejected','refused','failed','undone','interrupted')),
        code TEXT,
        task_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        finished_at TEXT,
        undo_token TEXT UNIQUE,
        undo_expires_at TEXT,
        inverse TEXT,
        response TEXT,
        undone_at TEXT,
        undo_request_id TEXT
    );
    CREATE INDEX actions_budget_idx ON actions(action_type, created_at, status);
    CREATE INDEX actions_token_idx ON actions(undo_token);
    """,
]


def _utc_iso(value) -> str:
    if isinstance(value, str):
        value = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware timestamp required")
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _json(value):
    return None if value is None else json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def open_log(data_dir) -> sqlite3.Connection:
    """Open or migrate the Hands-only database in its dedicated data directory."""
    directory = Path(data_dir)
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    path = directory / "hands.db"
    for candidate in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        try:
            mode = candidate.lstat().st_mode
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise RuntimeError("unsafe Hands database path") from exc
        if not stat.S_ISREG(mode):
            raise RuntimeError("unsafe Hands database path")
    conn = sqlite3.connect(path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > len(MIGRATIONS):
        conn.close()
        raise RuntimeError("unsupported Hands database version")
    for index in range(version, len(MIGRATIONS)):
        conn.executescript(MIGRATIONS[index])
        conn.execute(f"PRAGMA user_version={index + 1}")
        conn.commit()
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return conn


def get_by_request(conn: sqlite3.Connection, request_id: str):
    return conn.execute("SELECT * FROM actions WHERE request_id=?", (request_id,)).fetchone()


def get_by_token(conn: sqlite3.Connection, token: str):
    return conn.execute("SELECT * FROM actions WHERE undo_token=?", (token,)).fetchone()


def insert_started(conn: sqlite3.Connection, *, request_id: str, action_type: str,
                   level: str | None, origin_lane: str | None, why_ref: str | None,
                   task_count: int, created_at, inverse=None, undo_token=None,
                   undo_expires_at=None) -> None:
    conn.execute(
        """INSERT INTO actions(request_id, action_type, level, origin_lane, why_ref, status,
             task_count, created_at, inverse, undo_token, undo_expires_at)
           VALUES (?, ?, ?, ?, ?, 'started', ?, ?, ?, ?, ?)""",
        (request_id, action_type, level, origin_lane, why_ref, int(task_count), _utc_iso(created_at),
         _json(inverse if inverse is not None else []), undo_token,
         _utc_iso(undo_expires_at) if undo_expires_at is not None else None),
    )
    conn.commit()


def update_inverse(conn: sqlite3.Connection, request_id: str, inverse) -> None:
    conn.execute("UPDATE actions SET inverse=? WHERE request_id=? AND status='started'",
                 (_json(inverse), request_id))
    conn.commit()


def finish(conn: sqlite3.Connection, request_id: str, *, status: str, code: str | None,
           finished_at, response: dict, inverse=None, undo_token=None,
           undo_expires_at=None) -> None:
    conn.execute(
        """UPDATE actions SET status=?, code=?, finished_at=?, response=?,
             inverse=COALESCE(?, inverse), undo_token=COALESCE(?, undo_token),
             undo_expires_at=COALESCE(?, undo_expires_at)
           WHERE request_id=?""",
        (status, code, _utc_iso(finished_at), _json(response), _json(inverse), undo_token,
         _utc_iso(undo_expires_at) if undo_expires_at is not None else None, request_id),
    )
    conn.commit()


def record_terminal(conn: sqlite3.Connection, *, request_id: str, action_type: str,
                    level: str | None, origin_lane: str | None, why_ref: str | None,
                    status: str, code: str, task_count: int, created_at, finished_at,
                    response: dict) -> None:
    conn.execute(
        """INSERT INTO actions(request_id, action_type, level, origin_lane, why_ref, status,
             code, task_count, created_at, finished_at, response)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (request_id, action_type, level, origin_lane, why_ref, status, code, int(task_count),
         _utc_iso(created_at), _utc_iso(finished_at), _json(response)),
    )
    conn.commit()


def mark_undone(conn: sqlite3.Connection, request_id: str, undo_request_id: str, now) -> None:
    conn.execute("UPDATE actions SET status='undone', undone_at=?, undo_request_id=? WHERE request_id=?",
                 (_utc_iso(now), undo_request_id, request_id))
    conn.commit()


def mark_interrupted(conn: sqlite3.Connection, request_id: str, now, response: dict) -> None:
    conn.execute(
        """UPDATE actions SET status='interrupted', code='interrupted', finished_at=?, response=?
           WHERE request_id=? AND status='started'""",
        (_utc_iso(now), _json(response), request_id),
    )
    conn.commit()


def budget_used(conn: sqlite3.Connection, action_type: str, since_iso: str) -> tuple[int, int]:
    since = _utc_iso(since_iso)
    row = conn.execute(
        """SELECT COUNT(*) AS requests, COALESCE(SUM(task_count), 0) AS tasks
           FROM actions WHERE action_type=? AND created_at>=?
             AND status IN ('started','executed','undone','interrupted')""",
        (action_type, since),
    ).fetchone()
    return int(row["requests"]), int(row["tasks"])


def summary(conn: sqlite3.Connection, since_iso: str) -> dict:
    since = _utc_iso(since_iso)
    rows = conn.execute(
        "SELECT action_type, status, COUNT(*) AS count FROM actions WHERE created_at>=? "
        "GROUP BY action_type, status ORDER BY action_type, status", (since,)
    ).fetchall()
    result: dict[str, dict[str, int]] = {}
    for row in rows:
        result.setdefault(row["action_type"], {})[row["status"]] = int(row["count"])
    return result
