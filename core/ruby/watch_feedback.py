"""Practice-only receipt ledger. No raw replies, profile writes or implicit learning.

Caller authenticates the actor and supplies the current authorized scope separately.
A postponement consumes the receipt, not the budget. A later preview needs new
observations under the normal gates. No reply is unknown, never positive.
"""
import hashlib
import secrets
from . import watch_controls
from . import controls, paths, planning_boundary, responsibilities as watches
from datetime import datetime, timezone


_SCHEMA = """CREATE TABLE IF NOT EXISTS practice_replies(
    receipt TEXT PRIMARY KEY, scope TEXT NOT NULL, item TEXT NOT NULL, revision INTEGER NOT NULL,
    evidence TEXT NOT NULL, issued INTEGER NOT NULL, expires INTEGER NOT NULL,
    label TEXT NOT NULL DEFAULT 'unknown', until_at INTEGER, at TEXT NOT NULL, local_date TEXT NOT NULL
) WITHOUT ROWID"""


def _exists(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='practice_replies'").fetchone()


def _bound(conn, token):
    state, grant = watch_controls._state(conn)
    if state not in ("off", "on"):
        return None
    return hashlib.sha256((grant + ":" + token).encode()).hexdigest()


def issue(conn, signal, now, expires, at, local_date):
    if not conn.in_transaction or signal.key.shadow is not True:
        raise ValueError("shadow transaction required")
    conn.execute(_SCHEMA)
    receipt = secrets.token_hex(24)
    conn.execute("""INSERT INTO practice_replies(receipt,scope,item,revision,evidence,issued,expires,at,local_date)
        VALUES(?,?,?,?,?,?,?,?,?)""", (_bound(conn, receipt), signal.key.scope, signal.key.item, signal.revision,
        signal.evidence, int(now.timestamp()), int(expires.timestamp()), at, local_date))
    return receipt


def outcomes(conn, scope):
    if not _exists(conn):
        return {}
    return dict(conn.execute("SELECT label,count(*) FROM practice_replies WHERE scope=? GROUP BY label", (scope,)))


def _allowed(conn, now):
    data = controls._data_of(conn)
    try:
        return (data is not None and planning_boundary.policy(data) == {
            "environment": "synthetic", "strict": True, "sources": {}}
            and paths.load_config(data)["mode"] == "shadow"
            and not controls._held(data, datetime.fromtimestamp(now, timezone.utc))
            and controls._last_stop(data) is None)
    except (OSError, ValueError, OverflowError, paths.ConfigError, planning_boundary.FirewallError):
        return False


def ready(conn, signal, now):
    if not _exists(conn):
        return True
    return not conn.execute("""SELECT 1 FROM practice_replies WHERE scope=? AND item=?
        AND label='later' AND until_at>? LIMIT 1""", (signal.key.scope, signal.key.item, now)).fetchone()


def apply(conn, receipt, label, *, scope, now, until=None):
    """Reply once to a still-current preview. Refuse expired, cross-scope or replaced evidence."""
    if (type(label) is not str or label not in ("later", "mute", "correct", "irrelevant", "handled", "useful")
            or type(receipt) is not str or len(receipt) != 48 or type(now) is not int or not 0 <= now < 2**63
            or type(scope) is not str or (until is not None and label != "later") or not _exists(conn) or not _allowed(conn, now)):
        return False
    conn.execute("BEGIN IMMEDIATE")
    try:
        receipt = _bound(conn, receipt)
        if receipt is None:
            return False
        row = conn.execute("""SELECT r.item,r.revision,w.deadline FROM practice_replies r
            JOIN responsibilities w ON w.scope=r.scope AND w.item=r.item AND w.shadow=1
            AND w.status='watching' AND w.evidence=r.evidence AND w.revision=r.revision
            JOIN practice_previews p ON p.scope=r.scope AND p.item=r.item AND p.at=r.at
            WHERE r.receipt=? AND r.scope=? AND r.label='unknown' AND r.issued<=? AND r.expires>?
            AND w.deadline>?""", (receipt, scope, now, now, now)).fetchone()
        if not row:
            return False
        item, revision, deadline = row
        if label == "later":
            if type(until) is not int or not now < until < deadline:
                return False
            conn.execute("UPDATE responsibilities SET next_check=? WHERE scope=? AND item=? AND shadow=1",
                         (until, scope, item))
            conn.execute("DELETE FROM practice_previews WHERE scope=? AND item=?", (scope, item))
        elif label != "useful":
            reason = "handled" if label == "handled" else "dismissed"
            if not watches.finish(conn, watches.Key(scope, item, True), revision=revision, reason=reason):
                return False
        conn.execute("UPDATE practice_replies SET label=?,until_at=? WHERE receipt=?", (label, until, receipt))
        if not _allowed(conn, now):
            return False
        conn.commit()
        return True
    finally:
        if conn.in_transaction:
            conn.rollback()