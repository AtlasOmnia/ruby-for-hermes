"""PLAN-R3 T6 / RC6: the prep package's OWN tables in Ruby's store, created by this module on first use
(``CREATE TABLE IF NOT EXISTS``, the ``planning_dates`` pattern). No store migration: ``user_version`` is unchanged,
``grants_issued`` and ``issuer.py`` are untouched, and nothing creates these tables until a lookup is issued.
Undo = drop the five tables.

- ``prep_requests``: one row per request Ruby issued (the only source of "open request" and of the parameter hash
  a response must match). States ``open`` -> ``answered`` | ``rejected`` | ``expired``. ``notice``: the single
  "did not complete" notice (``none`` | ``due`` | ``sending`` | ``sent`` | ``unconfirmed`` | ``dropped`` |
  ``refused``); ``sending`` is set before the send, so a crash can never send it twice.
- ``prep_grants``: the grant ledger (one single-use grant per request, bound to request id, kind and parameter
  hash, with the authenticated reply's source).
- ``prep_results``: the typed fields of an accepted response (``date`` / ``venue`` / ``city``) and the domain code
  derived from the fetched URL. NEVER copied into ``offers``; ``delivery`` follows the same states as ``notice``.
- ``prep_log``: content-free refusal codes (never response text).
- ``prep_offers`` (T6b): one row per delivered ``event_lookup`` suggestion, keyed by its offer: the item it was
  checked against, the parameters shown word for word and their hash. ``offered`` -> ``accepted`` (with the request
  id) only from the authenticated reply; a refused acceptance leaves it ``offered``.
"""
from __future__ import annotations

from contextlib import contextmanager

TABLES = ("prep_requests", "prep_grants", "prep_results", "prep_log", "prep_offers")

DDL = """
CREATE TABLE IF NOT EXISTS prep_requests (
    request_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    params TEXT NOT NULL,
    params_sha256 TEXT NOT NULL,
    item_ref TEXT,
    grant_id TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'answered', 'rejected', 'expired')),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    local_date TEXT NOT NULL,
    closed_at TEXT,
    close_code TEXT,
    notice TEXT NOT NULL DEFAULT 'none',
    notice_at TEXT
);
CREATE INDEX IF NOT EXISTS prep_requests_state ON prep_requests(state, expires_at);
CREATE INDEX IF NOT EXISTS prep_requests_day ON prep_requests(local_date);
CREATE TABLE IF NOT EXISTS prep_grants (
    grant_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    params_sha256 TEXT NOT NULL,
    issued_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    chat_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    user_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS prep_results (
    id INTEGER PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('found', 'not_found', 'failed')),
    date TEXT,
    venue TEXT,
    city TEXT,
    domain TEXT,
    received_at TEXT NOT NULL,
    delivery TEXT NOT NULL DEFAULT 'pending',
    delivered_at TEXT,
    message_id TEXT
);
CREATE TABLE IF NOT EXISTS prep_log (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    request_id TEXT,
    code TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS prep_offers (
    offer_id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    item TEXT NOT NULL,
    params TEXT NOT NULL,
    params_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'offered' CHECK (state IN ('offered', 'accepted')),
    request_id TEXT,
    closed_at TEXT
)
"""


def ensure(conn) -> None:
    for stmt in DDL.split(";"):
        if stmt.strip():
            conn.execute(stmt)


def exists(conn) -> bool:
    """The prep tables were ever created (a lookup was issued on this store)."""
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'prep_requests'"
                        ).fetchone() is not None


@contextmanager
def tx(conn):
    """One write transaction (``BEGIN IMMEDIATE`` on Ruby's autocommit connection; a savepoint inside one)."""
    if conn.in_transaction:
        conn.execute("SAVEPOINT prep")
        try:
            ensure(conn)
            yield
        except BaseException:
            conn.execute("ROLLBACK TO prep")
            conn.execute("RELEASE prep")
            raise
        conn.execute("RELEASE prep")
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        ensure(conn)
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def log(conn, request_id, code: str, at: str) -> None:
    conn.execute("INSERT INTO prep_log(at, request_id, code) VALUES (?,?,?)", (at, request_id, str(code)[:40]))
