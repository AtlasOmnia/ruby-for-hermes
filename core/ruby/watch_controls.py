"""Personal practice only. No provider, scheduler, send or live-mode entry point.

The opt-in and shadow ledger share the practice workspace's ruby.db transaction.
An injected PracticeFeed must check enabled(data, grant) again before release;
the grant changes on every permission transition, even pause then resume.
"""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import time

from . import watch_health

from . import responsibilities as ledger


_POLICY = {"schema": "ruby-collectors/v1", "firewall": {
    "environment": "synthetic", "strict": True, "sources": {}}}
_EMPTY = "0" * 64
_ERRORS = (ValueError, OSError, sqlite3.Error, RecursionError, OverflowError)


def _unique(pairs):
    doc = dict(pairs)
    if len(doc) != len(pairs):
        raise ValueError("duplicate setting")
    return doc


def _plain(path):
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or path.resolve() != path
            or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or os.name == "posix" and (st.st_uid != os.getuid() or st.st_mode & 0o022)):
        raise ValueError("unsafe file")
    return True


def _config(path):
    if not _plain(path):
        return {}
    with path.open("rb") as f:
        raw = f.read(65537)
    if len(raw) > 65536:
        raise ValueError("oversized")
    doc = json.loads(raw, object_pairs_hook=_unique)
    if type(doc) is not dict:
        raise ValueError("invalid config")
    return doc


def _checked(data):
    data = Path(data)
    if not data.is_absolute() or data.resolve(strict=True) != data or not data.is_dir():
        raise ValueError("unsafe workspace")
    if os.name == "posix" and (data.stat().st_uid != os.getuid() or data.stat().st_mode & 0o022):
        raise ValueError("unsafe workspace")
    policy = _config(data / "collectors.json")
    cfg = _config(data / "config.json")
    if (policy != _POLICY or policy["firewall"]["strict"] is not True
            or cfg.get("mode", "shadow") != "shadow" or cfg.get("ramp", "week1") not in ("week1", "ceiling")
            or os.environ.get("RUBY_MODE", "shadow") != "shadow"):
        raise ValueError("only strict synthetic shadow workspaces")
    for suffix in ("-journal", "-wal", "-shm"):
        _plain(data / ("ruby.db" + suffix))
    db = data / "ruby.db"
    return db, _plain(db)


def _state(conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='practice_consent'").fetchone():
        return "off", _EMPTY
    row, = conn.execute("SELECT * FROM practice_consent")
    schema, state, grant = row
    if schema != "synthetic-shadow/v1" or state not in ("on", "paused", "revoked") or grant == _EMPTY:
        raise ValueError("unknown settings")
    return state, ledger._digest(grant)


def enabled(data, grant=None):
    """Independent, fresh consent read. Missing, stale, unsafe or unknown means no."""
    try:
        db, exists = _checked(data)
        if not exists:
            return False
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
            state, current = _state(conn)
            return state == "on" and (grant is None or grant == current)
    except _ERRORS:
        return False


def _items(conn, grant):
    if not ledger._exists(conn):
        return
    rows = conn.execute("""SELECT scope,item,revision,evidence,checked_at,next_check,deadline
        FROM responsibilities WHERE shadow=1 AND status='watching' ORDER BY deadline,scope,item""")
    for scope, item, revision, evidence, checked, due, deadline in rows:
        key = ledger.Key(ledger._digest(scope), ledger._digest(item), True)
        for value in (revision, checked, due, deadline):
            ledger._number(value)
        if not revision or not checked <= due < deadline <= 253402300799:
            raise ValueError("invalid timeline")
        ref = ledger._digest(evidence)
        token = hashlib.sha256(f"{grant}:{scope}:{item}:{revision}:{ref}".encode()).hexdigest()
        yield key, revision, {"token": token, "evidence": ref, "checked_at": checked,
                              "next_check": due, "deadline": deadline}


def _view(conn, state, grant):
    watches = []
    if state in ("on", "paused"):
        from itertools import islice
        for _, _, row in islice(_items(conn, grant), 128):
            watches.append(row)
    return {"state": state, "grant": grant, "watches": watches}


def _change(conn, op, token, state, grant):
    if op in ("correct", "forget"):
        if state not in ("on", "paused"):
            raise ValueError("disabled")
        for key, revision, row in _items(conn, grant):
            if token != row["token"]:
                continue
            if op == "forget":
                ledger.forget(conn, key)
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='practice_replies'").fetchone():
                    conn.execute("DELETE FROM practice_replies WHERE scope=? AND item=?", (key.scope, key.item))
            elif not ledger.finish(conn, key, revision=revision, reason="dismissed"):
                raise ValueError("stale")
            return state, grant
        raise ValueError("stale")
    if op == "opt-in" and state in ("off", "paused", "revoked"):
        state = "on"
    elif op == "pause" and state == "on":
        state = "paused"
    elif op == "revoke" and state in ("on", "paused"):
        state = "revoked"
        conn.execute(watch_health._TABLE)
        scopes = {r[0] for r in conn.execute("SELECT scope FROM practice_watch_health WHERE status!='revoked'")}
        if ledger._exists(conn):
            scopes.update(r[0] for r in conn.execute("SELECT DISTINCT scope FROM responsibilities WHERE shadow=1"))
        now = int(time.time())
        for scope in scopes:
            watch_health.record(conn, scope, now=now, status="revoked", verified_at=None)
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='practice_replies'").fetchone():
            conn.execute("DELETE FROM practice_replies")
    else:
        raise ValueError("invalid transition")
    grant = secrets.token_hex(32)
    conn.execute("""CREATE TABLE IF NOT EXISTS practice_consent (
        schema TEXT PRIMARY KEY, state TEXT NOT NULL, grant TEXT NOT NULL) WITHOUT ROWID""")
    conn.execute("INSERT OR REPLACE INTO practice_consent VALUES('synthetic-shadow/v1',?,?)", (state, grant))
    return state, grant


def command(data, op="inspect", *, token=None, grant=None):
    """Both front ends supply only a verb and opaque selectors. Never return paths or raw records."""
    try:
        if op not in ("inspect", "opt-in", "pause", "correct", "forget", "revoke"):
            raise ValueError("unknown action")
        if op in ("correct", "forget"):
            ledger._digest(token)
        elif token is not None:
            raise ValueError("unexpected selector")
        db, exists = _checked(data)
        if not exists:
            if op == "inspect":
                return _view(None, "off", _EMPTY)
            if op != "opt-in" or grant not in (None, _EMPTY):
                raise ValueError("disabled")
            os.close(os.open(db, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        mode = "ro" if op == "inspect" else "rw"
        with closing(sqlite3.connect(db.as_uri() + "?mode=" + mode, uri=True, timeout=2)) as conn, conn:
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("BEGIN" if op == "inspect" else "BEGIN IMMEDIATE")
            state, current = _state(conn)
            if grant is not None and grant != current:
                raise ValueError("stale view")
            if op != "inspect":
                state, current = _change(conn, op, token, state, current)
            # A bad display row must never roll back a restrictive transition.
            if op in ("pause", "revoke"):
                conn.commit()
            view = _view(conn, state, current)
            _checked(data)
            return view
    except _ERRORS:
        return {"error": "practice_unavailable"}
