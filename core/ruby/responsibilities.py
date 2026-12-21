"""Optional watch ledger on a Ruby store connection, following prepstore's lazy DDL.

Only opaque, caller-keyed digests cross this boundary. Scope binds the account,
provider and consent epoch; item binds the kind and reservation occurrence (not
an individual message). Times are UTC epoch seconds. A due row is a request to
recheck, never permission to fetch or send. Terminal keys outlive their payload
so delayed source replays cannot recreate a responsibility.
"""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Key:
    scope: str
    item: str
    shadow: bool


@dataclass(frozen=True)
class Signal:
    key: Key
    revision: int
    evidence: str
    checked_at: int
    next_check: int
    deadline: int


_TABLE = """CREATE TABLE IF NOT EXISTS responsibilities (
    scope TEXT NOT NULL, item TEXT NOT NULL, shadow INTEGER NOT NULL CHECK(shadow IN (0,1)),
    revision INTEGER, evidence TEXT, checked_at INTEGER, next_check INTEGER, deadline INTEGER,
    status TEXT NOT NULL CHECK(status IN ('watching','handled','dismissed','expired','forgotten')),
    PRIMARY KEY(scope,item,shadow),
    CHECK((status='watching' AND revision IS NOT NULL AND evidence IS NOT NULL
        AND checked_at IS NOT NULL AND next_check IS NOT NULL AND deadline IS NOT NULL
        AND checked_at<=next_check AND next_check<deadline) OR
        (status!='watching' AND revision IS NULL AND evidence IS NULL AND checked_at IS NULL
        AND next_check IS NULL AND deadline IS NULL))
) WITHOUT ROWID"""


def _digest(value):
    if type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("opaque reference required")
    return value


def _number(value):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("invalid integer")
    return value


def _mode(shadow):
    if type(shadow) is not bool:
        raise ValueError("explicit shadow mode required")
    return int(shadow)


def _identity(key):
    return _digest(key.scope), _digest(key.item), _mode(key.shadow)


def _exists(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='responsibilities'").fetchone()


def observe(conn, signal: Signal, *, now: int) -> bool:
    """Atomically admit a new watch or strictly newer, non-regressing observation."""
    values = (*_identity(signal.key), _number(signal.revision), _digest(signal.evidence),
              _number(signal.checked_at), _number(signal.next_check), _number(signal.deadline))
    if not (signal.checked_at <= _number(now) < signal.deadline
            and signal.checked_at <= signal.next_check < signal.deadline and signal.revision > 0):
        raise ValueError("invalid watch window or revision")
    conn.execute(_TABLE)
    return conn.execute("""
        INSERT INTO responsibilities(scope,item,shadow,revision,evidence,checked_at,next_check,deadline,status)
        VALUES(?,?,?,?,?,?,?,?,'watching')
        ON CONFLICT(scope,item,shadow) DO UPDATE SET
            revision=excluded.revision, evidence=excluded.evidence, checked_at=excluded.checked_at,
            next_check=excluded.next_check, deadline=excluded.deadline
        WHERE status='watching' AND revision<excluded.revision AND checked_at<=excluded.checked_at
          AND (deadline>? OR (deadline=? AND excluded.checked_at=?))
    """, (*values, now, now, now)).rowcount == 1


def tighten_shadow(conn, signal: Signal, *, now: int) -> bool:
    """Shorten only an active shadow generation; never admit or close one."""
    identity = _identity(signal.key)
    revision = _number(signal.revision)
    evidence = _digest(signal.evidence)
    checked = _number(signal.checked_at)
    deadline = _number(signal.deadline)
    if (not signal.key.shadow or not revision or _number(signal.next_check) != _number(now)
            or not checked <= now < deadline):
        raise ValueError("invalid shadow recheck")
    if not _exists(conn):
        return False
    return conn.execute("""UPDATE responsibilities SET evidence=?,checked_at=?,next_check=?,deadline=?
        WHERE scope=? AND item=? AND shadow=? AND status='watching' AND revision=?
        AND checked_at<? AND next_check<=? AND deadline>?""",
        (evidence, checked, now, deadline, *identity, revision, checked, now, deadline)).rowcount == 1


def due(conn, scope: str, *, shadow: bool, now: int) -> list[Signal]:
    params = (_digest(scope), _mode(shadow), _number(now), now)
    if not _exists(conn):
        return []
    rows = conn.execute("""SELECT item,revision,evidence,checked_at,next_check,deadline
        FROM responsibilities WHERE scope=? AND shadow=? AND status='watching'
        AND next_check<=? AND deadline>? ORDER BY deadline,next_check,item""", params)
    return [Signal(Key(scope, row[0], shadow), *row[1:]) for row in rows]


_CLEAR = "revision=NULL,evidence=NULL,checked_at=NULL,next_check=NULL,deadline=NULL"


def finish(conn, key: Key, *, revision: int, reason: str) -> bool:
    """Accept a resolution only for the observed generation."""
    if reason not in ("handled", "dismissed"):
        raise ValueError("invalid resolution")
    args = (reason, *_identity(key), _number(revision))
    if not _exists(conn):
        return False
    return conn.execute(f"""UPDATE responsibilities SET status=?,{_CLEAR}
        WHERE scope=? AND item=? AND shadow=? AND status='watching' AND revision=?""", args).rowcount == 1


def forget(conn, key: Key) -> None:
    """Fence even an in-flight first observation; retain only the suppression key."""
    args = _identity(key)
    conn.execute(_TABLE)
    conn.execute(f"""INSERT INTO responsibilities(scope,item,shadow,status) VALUES(?,?,?,'forgotten')
        ON CONFLICT(scope,item,shadow) DO UPDATE SET status='forgotten',{_CLEAR}""", args)


def purge(conn, scope: str, *, shadow: bool, now: int) -> int:
    """Clear expired payloads for one scope and mode without reopening their keys."""
    params = (_digest(scope), _mode(shadow), _number(now))
    if not _exists(conn):
        return 0
    return conn.execute(f"""UPDATE responsibilities SET status='expired',{_CLEAR}
        WHERE scope=? AND shadow=? AND status='watching' AND deadline<=?""", params).rowcount


def expire_revision(conn, key: Key, *, revision: int, deadline: int, now: int) -> bool:
    """Fence a confirmed expired occurrence, including before its first active snapshot."""
    if _number(revision) == 0 or _number(deadline) > _number(now):
        raise ValueError("expired revision required")
    args = (*_identity(key), revision, now)
    conn.execute(_TABLE)
    return conn.execute(f"""INSERT INTO responsibilities(scope,item,shadow,status) VALUES(?,?,?,'expired')
        ON CONFLICT(scope,item,shadow) DO UPDATE SET status='expired',{_CLEAR}
        WHERE status='watching' AND revision<? AND checked_at<=?""", args).rowcount == 1
