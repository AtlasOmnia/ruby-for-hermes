"""``prep_needs``: the only table the P1 anticipation pass writes (plan review §9, P1 row).

Created lazily by the writer (``CREATE TABLE IF NOT EXISTS``) inside the same transaction that writes a night, as
``handling`` does: the store's ``user_version`` is unchanged (24), older code ignores the table, and nothing creates it
while ``controls/prep.json`` is absent. Undo = ``DROP TABLE prep_needs`` (the rollback's ``--drop-prep-table``).

Rows are text-free by design: record refs, closed-vocabulary codes, numbers, and a descriptor built by code from
closed vocabulary (commitment type, local weekday and time, lane, capability, evidence kinds). The model's own words
(``need`` / ``missing``) are never stored, only a 16-hex sha256 prefix and a length. No mail or note body, no title,
no place is ever stored here.

Row kinds: ``need`` (status ``accepted`` / ``rejected`` with a reason code) and one ``night`` row per night (status
``done`` / ``skipped`` / ``failed`` with a reason code and counts). R2 (review finding 8): every row
carries ``work_seen`` (1 when that night's model call was shown any work-lane record, so its output is WORK-derived
under the installed rule; 0 otherwise). A night is written in one transaction, at most
once: a second write for the same night is refused (returns False) and changes nothing.
"""
from __future__ import annotations

import json

TABLE = "prep_needs"
ROW_KINDS = ("need", "night")
NEED_STATUSES = ("accepted", "rejected")
NIGHT_STATUSES = ("done", "skipped", "failed")

DDL = """
CREATE TABLE IF NOT EXISTS prep_needs (
    id INTEGER PRIMARY KEY,
    night TEXT NOT NULL,
    row_kind TEXT NOT NULL CHECK (row_kind IN ('need','night')),
    status TEXT NOT NULL CHECK (status IN ('accepted','rejected','done','skipped','failed')),
    reason TEXT,
    commitment_key TEXT,
    commitment_type TEXT,
    commitment_start TEXT,
    lane TEXT CHECK (lane IS NULL OR lane IN ('personal','business','work')),
    capability TEXT,
    evidence TEXT,
    evidence_kinds TEXT,
    exists_refs TEXT,
    habit_refs TEXT,
    likelihood INTEGER,
    value INTEGER,
    value_capped INTEGER,
    cost REAL,
    p_hat REAL,
    score REAL,
    would_send INTEGER NOT NULL DEFAULT 0,
    need_sha TEXT,
    need_len INTEGER,
    missing_len INTEGER,
    descriptor TEXT,
    work_seen INTEGER,
    counts TEXT,
    prompt_version TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS prep_needs_night ON prep_needs(night, row_kind);
CREATE INDEX IF NOT EXISTS prep_needs_commitment ON prep_needs(commitment_key, capability)
"""
COLUMNS = ("night", "row_kind", "status", "reason", "commitment_key", "commitment_type", "commitment_start", "lane",
           "capability", "evidence", "evidence_kinds", "exists_refs", "habit_refs", "likelihood", "value",
           "value_capped", "cost", "p_hat", "score", "would_send", "need_sha", "need_len", "missing_len", "descriptor",
           "work_seen", "counts", "prompt_version", "created_at")
JSON_COLUMNS = ("evidence", "evidence_kinds", "exists_refs", "habit_refs", "counts")


def present(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (TABLE,)).fetchone() is not None


def night_logged(conn, night: str) -> bool:
    if not present(conn):
        return False
    return conn.execute("SELECT 1 FROM prep_needs WHERE night = ? AND row_kind = 'night' LIMIT 1",
                        (night,)).fetchone() is not None


def _value(col: str, v):
    if col in JSON_COLUMNS and v is not None:
        return json.dumps(v, sort_keys=True, ensure_ascii=True)
    if col == "would_send":
        return 1 if v else 0
    return v


def write_night(conn, night: str, needs: list[dict], night_row: dict) -> bool:
    """Create the table if needed and write every need row plus the one night row, in ONE transaction. False (nothing
    written) when the night already has a night row."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        for stmt in DDL.split(";"):
            if stmt.strip():
                conn.execute(stmt)
        if conn.execute("SELECT 1 FROM prep_needs WHERE night = ? AND row_kind = 'night' LIMIT 1",
                        (night,)).fetchone() is not None:
            conn.execute("ROLLBACK")
            return False
        q = f"INSERT INTO prep_needs({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})"
        for r in list(needs) + [night_row]:
            unknown = set(r) - set(COLUMNS)
            if unknown:
                raise ValueError(f"unknown prep_needs columns: {sorted(unknown)}")
            conn.execute(q, tuple(_value(c, r.get(c)) for c in COLUMNS))
        conn.execute("COMMIT")
        return True
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def accepted_since(conn, since_night: str, before_night: str) -> set[tuple[str, str]]:
    """(commitment_key, capability) accepted on nights in [since_night, before_night)."""
    if not present(conn):
        return set()
    return {(r[0], r[1]) for r in conn.execute(
        "SELECT commitment_key, capability FROM prep_needs WHERE row_kind = 'need' AND status = 'accepted' "
        "AND night >= ? AND night < ?", (since_night, before_night))}


def read(conn, *, since_night: str | None = None) -> list[dict]:
    if not present(conn):
        return []
    q, args = "SELECT * FROM prep_needs", ()
    if since_night:
        q, args = q + " WHERE night >= ?", (since_night,)
    out = []
    for r in conn.execute(q + " ORDER BY night, id", args):
        d = {k: r[k] for k in r.keys()}
        for c in JSON_COLUMNS:
            if d.get(c) is not None:
                d[c] = json.loads(d[c])
        out.append(d)
    return out
