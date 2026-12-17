"""Local practice coverage. The caller owns the transaction and publishes only after commit."""
from dataclasses import dataclass

from . import responsibilities as ledger


@dataclass(frozen=True)
class Health:
    warning: bool
    status: str
    last_verified: int | None


_TABLE = """CREATE TABLE IF NOT EXISTS practice_watch_health (
    scope TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK(status IN ('ok','lost','revoked')),
    reported_at INTEGER NOT NULL,
    last_verified INTEGER CHECK(last_verified <= reported_at),
    CHECK(status != 'ok' OR last_verified IS NOT NULL)
) WITHOUT ROWID"""


def revoked(conn, scope: str) -> bool:
    """Read before accessing the feed and again inside the admission transaction."""
    ledger._digest(scope)
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='practice_watch_health'").fetchone():
        return False
    return conn.execute("SELECT 1 FROM practice_watch_health WHERE scope=? AND status='revoked'",
                        (scope,)).fetchone() is not None


def _revoke(conn, scope):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='practice_replies'").fetchone():
        conn.execute("DELETE FROM practice_replies WHERE scope=?", (scope,))
    # Existing tombstones protect individual keys. Also fence first observations
    # (including in-flight inserts) for this grant, even on a brand-new store.
    conn.execute(ledger._TABLE)
    conn.execute("""CREATE TRIGGER IF NOT EXISTS practice_watch_fence
        BEFORE INSERT ON responsibilities
        WHEN NEW.shadow=1 AND NEW.status='watching' AND EXISTS (
            SELECT 1 FROM practice_watch_health WHERE scope=NEW.scope AND status='revoked')
        BEGIN SELECT RAISE(IGNORE); END""")
    conn.execute(f"""UPDATE responsibilities SET status='forgotten',{ledger._CLEAR}
        WHERE scope=? AND shadow=1 AND status='watching'""", (scope,))


def record(conn, scope: str, *, now: int, status: str, verified_at: int | None) -> Health:
    """Latch one warning per outage; recovery needs proof newer than the last loss.

    `verified_at` is authoritative only on success. Revocation overrides clock
    skew and is permanent for this scope (a new grant has a different scope).
    """
    ledger._digest(scope)
    ledger._number(now)
    if type(status) is not str or status not in ('ok', 'lost', 'revoked'):
        raise ValueError('invalid coverage status')
    if verified_at is not None and ledger._number(verified_at) > now:
        raise ValueError('future verification')
    if not conn.in_transaction:
        raise RuntimeError('practice coverage requires a caller transaction')
    conn.execute(_TABLE)
    row = conn.execute('SELECT status,reported_at,last_verified FROM practice_watch_health WHERE scope=?',
                       (scope,)).fetchone()
    previous, reported, last = row if row else (None, -1, None)
    if previous == 'revoked' or (status != 'revoked' and now < reported):
        return Health(False, previous, last)
    if status == 'ok':
        if verified_at is None or (previous == 'lost' and verified_at <= reported):
            if previous == 'lost':
                return Health(False, 'lost', last)
            status = 'lost'
        elif last is not None and verified_at < last:
            return Health(False, previous, last)
        else:
            last = verified_at
    conn.execute("""INSERT INTO practice_watch_health(scope,status,reported_at,last_verified)
        VALUES(?,?,?,?) ON CONFLICT(scope) DO UPDATE SET status=excluded.status,
        reported_at=excluded.reported_at,last_verified=excluded.last_verified""",
        (scope, status, max(now, reported), last))
    if status == 'revoked':
        _revoke(conn, scope)
    return Health(status == 'lost' and previous != 'lost', status, last)
