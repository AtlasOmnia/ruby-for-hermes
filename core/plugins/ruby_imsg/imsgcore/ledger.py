"""Durable send-intent journal, message-ownership registry and inbound dedup (one SQLite file, WAL). Stdlib only.

Never stores a message body: only a SHA-256 digest of ``owner | chat | exact sent text``, the correlation tag and
fixed reason codes.

Intent states (one attempt per intent, never re-sent)::

    claimed --> confirmed            (imsg returned the outgoing GUID and the row is iMessage)
            --> unconfirmed          (timeout / may_have_completed / no receipt / crash) --> confirmed | refused_service
            --> refused_service      (the observed row is not iMessage, e.g. SMS)  -- never falls back
            --> not_sent             (definitive not_started evidence only) --> fallback_claimed
    fallback_claimed --> fallback_confirmed | fallback_unconfirmed               (exactly once per intent)
"""
from __future__ import annotations

import hashlib
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

PENDING = ("claimed", "unconfirmed")
LOOP_GUARD_S = 90
TRANSITIONS = {
    "claimed": {"confirmed", "unconfirmed", "refused_service", "not_sent"},
    "unconfirmed": {"confirmed", "refused_service"},
    "not_sent": {"fallback_claimed"},
    "fallback_claimed": {"fallback_confirmed", "fallback_unconfirmed"},
    "confirmed": set(), "refused_service": set(), "fallback_confirmed": set(), "fallback_unconfirmed": set(),
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS intents (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, chat_guid TEXT NOT NULL, digest TEXT NOT NULL,
    correlation TEXT, ref TEXT, state TEXT NOT NULL, guid TEXT, reason TEXT, channel TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS intents_pending ON intents(owner, chat_guid, state);
CREATE TABLE IF NOT EXISTS owned (
    guid TEXT PRIMARY KEY, owner TEXT NOT NULL, chat_guid TEXT NOT NULL, intent_id TEXT, correlation TEXT,
    registered_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS inbound (
    guid TEXT PRIMARY KEY, rowid INTEGER, owner TEXT NOT NULL, state TEXT NOT NULL, reason TEXT, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cursor (owner TEXT PRIMARY KEY, rowid INTEGER NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS clarify (owner TEXT PRIMARY KEY, at TEXT NOT NULL);
"""


class LedgerError(RuntimeError):
    pass


def iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("aware datetime required")
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def digest(owner: str, chat_guid: str, text: str) -> str:
    return hashlib.sha256(f"{owner}\x1f{chat_guid}\x1f{text}".encode()).hexdigest()


def open_ledger(path: Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def _tx(conn):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def claim(conn, *, owner: str, chat_guid: str, text: str, correlation: str | None, ref: str | None,
          now: datetime, dup_window_s: int = 1800) -> str:
    """Write the durable send intent BEFORE any send. Raises :class:`LedgerError` (nothing written) when an intent
    for the same owner/chat is still in flight, or the same exact text is pending/unresolved inside the window
    (no duplicate, no loop, no blind retry)."""
    dig = digest(owner, chat_guid, text)
    since = iso(now - timedelta(seconds=dup_window_s))
    with _tx(conn):
        if conn.execute("SELECT 1 FROM intents WHERE owner = ? AND chat_guid = ? AND state IN ('claimed',"
                        "'fallback_claimed') LIMIT 1", (owner, chat_guid)).fetchone():
            raise LedgerError("in_flight")
        # an unresolved attempt of the same exact text blocks a re-send until reconciled (no blind retry); a
        # resolved delivery of it blocks only a fast repeat (loop guard)
        if conn.execute("SELECT 1 FROM intents WHERE owner = ? AND chat_guid = ? AND digest = ? AND ((created_at >= ? "
                        "AND state IN ('unconfirmed','fallback_unconfirmed')) OR (created_at >= ? AND state IN "
                        "('confirmed','refused_service','fallback_confirmed'))) LIMIT 1",
                        (owner, chat_guid, dig, since, iso(now - timedelta(seconds=LOOP_GUARD_S)))).fetchone():
            raise LedgerError("duplicate")
        iid = uuid.uuid4().hex
        conn.execute("INSERT INTO intents(id, owner, chat_guid, digest, correlation, ref, state, channel, created_at, "
                     "updated_at) VALUES (?,?,?,?,?,?,'claimed','imessage',?,?)",
                     (iid, owner, chat_guid, dig, correlation, ref, iso(now), iso(now)))
    return iid


def transition(conn, intent_id: str, new: str, now: datetime, *, guid: str | None = None,
               reason: str | None = None, channel: str | None = None) -> bool:
    """Compare-and-set; False when the transition is not allowed from the current state (no change)."""
    with _tx(conn):
        row = conn.execute("SELECT state FROM intents WHERE id = ?", (intent_id,)).fetchone()
        if row is None or new not in TRANSITIONS.get(row["state"], set()):
            return False
        conn.execute("UPDATE intents SET state = ?, guid = COALESCE(?, guid), reason = ?, "
                     "channel = COALESCE(?, channel), updated_at = ? WHERE id = ? AND state = ?",
                     (new, guid, (reason or None) and str(reason)[:60], channel, iso(now), intent_id, row["state"]))
    return True


def intent(conn, intent_id: str):
    return conn.execute("SELECT * FROM intents WHERE id = ?", (intent_id,)).fetchone()


def register_owned(conn, *, guid: str, owner: str, chat_guid: str, intent_id: str | None, correlation: str | None,
                   now: datetime) -> bool:
    """Bind an observed outgoing GUID to the profile that actually sent it. First writer wins; never re-assigned."""
    if not guid:
        return False
    with _tx(conn):
        cur = conn.execute("INSERT OR IGNORE INTO owned(guid, owner, chat_guid, intent_id, correlation, registered_at) "
                           "VALUES (?,?,?,?,?,?)", (guid, owner, chat_guid, intent_id, correlation, iso(now)))
    return cur.rowcount == 1


def owner_of(conn, guid: str):
    if not guid:
        return None
    return conn.execute("SELECT owner, chat_guid, intent_id, correlation FROM owned WHERE guid = ?",
                        (guid,)).fetchone()


def sweep_orphans(conn, now: datetime, orphan_after_s: int = 120) -> int:
    """A ``claimed`` intent whose process died never gets sent again: it becomes ``unconfirmed`` (claim_orphaned)."""
    stale = iso(now - timedelta(seconds=orphan_after_s))
    n = 0
    for r in conn.execute("SELECT id, state FROM intents WHERE state IN ('claimed','fallback_claimed') "
                          "AND updated_at <= ?", (stale,)).fetchall():
        new = "unconfirmed" if r["state"] == "claimed" else "fallback_unconfirmed"
        n += transition(conn, r["id"], new, now, reason="claim_orphaned")
    return n


def pending_unconfirmed(conn, owner: str, chat_guid: str, now: datetime, window_s: int):
    since = iso(now - timedelta(seconds=window_s))
    return conn.execute("SELECT * FROM intents WHERE owner = ? AND chat_guid = ? AND state = 'unconfirmed' "
                        "AND created_at >= ? ORDER BY created_at", (owner, chat_guid, since)).fetchall()


def first_seen(conn, *, guid: str, rowid, owner: str, now: datetime) -> bool:
    """Durable inbound dedup, recorded BEFORE dispatch (at-most-once: a crash never replays an event as consent)."""
    with _tx(conn):
        cur = conn.execute("INSERT OR IGNORE INTO inbound(guid, rowid, owner, state, at) VALUES (?,?,?,'received',?)",
                           (guid, rowid, owner, iso(now)))
    return cur.rowcount == 1


def mark_inbound(conn, guid: str, state: str, reason: str | None = None) -> None:
    conn.execute("UPDATE inbound SET state = ?, reason = ? WHERE guid = ?", (state, reason, guid))


def save_cursor(conn, owner: str, rowid: int, now: datetime) -> None:
    conn.execute("INSERT INTO cursor(owner, rowid, at) VALUES (?,?,?) ON CONFLICT(owner) DO UPDATE SET "
                 "rowid = MAX(rowid, excluded.rowid), at = excluded.at", (owner, int(rowid), iso(now)))


def clarify_allowed(conn, owner: str, now: datetime, every_s: int = 6 * 3600) -> bool:
    """At most one clarification per ``every_s`` per owner (claimed atomically; never a repeat loop)."""
    with _tx(conn):
        row = conn.execute("SELECT at FROM clarify WHERE owner = ?", (owner,)).fetchone()
        if row is not None and datetime.fromisoformat(row["at"]) > now - timedelta(seconds=every_s):
            return False
        conn.execute("INSERT INTO clarify(owner, at) VALUES (?,?) ON CONFLICT(owner) DO UPDATE SET at = excluded.at",
                     (owner, iso(now)))
    return True
