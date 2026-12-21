"""Offline developer Controls only. The host provisions the empty private file.

The profile and synthetic root are supplied by the trusted launcher, never JSON.
No providers, source grants, account selection, scheduling or live store fallback.
"""
from contextlib import contextmanager, closing
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time

from . import win_io
from .missions import permissions

_POLICY = {"schema": "ruby-collectors/v1", "firewall": {
    "environment": "synthetic", "strict": True, "sources": {}}}
_READS = ("state", "propose", "simulate", "export")


def _require(ok):
    if not ok:
        raise permissions.UnsafeStorage("unavailable")


def _unique(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs))
    return obj


def _config(path):
    data = permissions.read_private_file(path, limit=65536)
    if data is None:
        return {}
    return json.loads(data.decode("utf8"), object_pairs_hook=_unique)


def _gate(root, home):
    _require(root.is_absolute() and root.name not in (".hermes", "profiles", "")
             and home == root / "profiles" / "ruby" and home.resolve(strict=True) == home)
    for folder in (root, root / "profiles", home, home / "workspace"):
        permissions.check_dir(folder, private=False)
    permissions.check_dir(home / "offline-preview")
    ws = home / "workspace"
    policy = _config(ws / "collectors.json")
    cfg = _config(ws / "config.json")
    _require(policy == _POLICY and policy["firewall"]["strict"] is True
             and isinstance(cfg, dict) and cfg.get("mode", "shadow") == "shadow"
             and cfg.get("ramp", "week1") in ("week1", "ceiling")
             and os.environ.get("RUBY_MODE", "shadow") == "shadow")
    return tuple((st.st_dev, st.st_ino) for st in (
        root.stat(), home.stat(), ws.stat(), (ws / "collectors.json").stat(),
        (home / "offline-preview").stat()))


@contextmanager
def private_db(root, home, *, readonly=False):
    """Yield (tuple connection, recheck). Caller owns transactions and must
    recheck before commit. Do not use the tick database or create missing files.
    """
    root, home = Path(root), Path(home)
    scope = _gate(root, home)
    path = home / "offline-preview" / "practice.sqlite3"
    _require(list(path.parent.iterdir()) == [path] and permissions.check_file(path))
    fd = win_io.open_file(path, os.O_RDONLY)
    try:
        def recheck():
            st = permissions.check_fd(fd)
            _require(scope == _gate(root, home) and win_io.same_file(fd, path))
            return (*scope, (st.st_dev, st.st_ino))

        recheck()
        header = os.read(fd, 100)
        # Never open a WAL database (even a read could create sidecars).
        _require(not header or (header.startswith(b"SQLite format 3\0") and header[18:20] == b"\1\1"))
        mode = "ro" if readonly else "rw"
        with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True,
                                     timeout=2, isolation_level=None)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA temp_store=MEMORY")
            recheck()
            yield db, recheck
    finally:
        os.close(fd)


def _revision(db, feature, scope, state):
    row = None
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='preview_versions'").fetchone():
        row = db.execute("SELECT nonce FROM preview_versions WHERE feature=?", (feature,)).fetchone()
    # Also invalidate on visible changes from a synthetic tick or preference expiry.
    material = json.dumps([scope, feature, row, state], sort_keys=True, allow_nan=False)
    return hashlib.sha256(material.encode()).hexdigest()


def command(root, home, feature, revision, request):
    if feature == "personal":
        from .personal import manage
    elif feature == "community":
        from .community import manage
    else:
        raise ValueError("invalid feature")
    op = request["op"]
    read = op in _READS
    with private_db(root, home, readonly=read) as (db, recheck):
        db.execute("BEGIN" if read else "BEGIN IMMEDIATE")
        now = int(time.time())
        scope = recheck()
        state = manage(db, "ruby", now, {"op": "state"})
        current = _revision(db, feature, scope, state)
        if revision != ("" if op == "state" else current):
            return {"ok": False, "error": "stale"}
        try:
            result = manage(db, "ruby", now, request)
        except (ValueError, TypeError, KeyError, OverflowError):
            return {"ok": False, "error": "invalid"}
        if not read:
            db.execute("CREATE TABLE IF NOT EXISTS preview_versions(feature TEXT PRIMARY KEY, nonce TEXT)")
            db.execute("INSERT OR REPLACE INTO preview_versions VALUES(?,?)", (feature, secrets.token_hex(32)))
            state = manage(db, "ruby", now, {"op": "state"})
            current = _revision(db, feature, scope, state)
        out = {"ok": True, "revision": current, "result": result}
        _require(len(json.dumps(out, allow_nan=False)) <= 262144)
        recheck()
        db.commit()
        return out
