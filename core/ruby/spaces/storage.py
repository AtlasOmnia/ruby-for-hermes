"""The private Ruby Spaces file: ``<workspace>/spaces/state.sqlite3`` (SQLite, rollback journal).

Only ``enable`` or a confirmed desktop first creation creates it. Every open checks the workspace, folder, file
and journal with :mod:`ruby.missions.permissions`; an unsafe entry is left as found. Newer, altered or damaged stores are
refused, never repaired. The one exception is SQLite's own crash recovery: a journal left by a writer that died is
rolled back to the last completed change.

Lock order: this store's transaction, then HOLD (:mod:`ruby.hold_lock`). Nothing slow, and no reader of another
source, runs inside a transaction. The path checks open and close the file, which would drop this process's own SQLite
locks, so one process uses the store one call at a time.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path

from .. import hold_lock, win_io
from ..missions import permissions
from .policy import Refused

DIR_NAME, DB_NAME = "spaces", "state.sqlite3"
BRIEF_DIR = "briefs"
MAX_BRIEF = 16 * 1024
VERSION = 1
BUSY_MS = 5000
DDL = (
    "CREATE TABLE store(one INTEGER PRIMARY KEY CHECK (one = 1), enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)), "
    "generation INTEGER NOT NULL, store_id TEXT NOT NULL, workspace TEXT NOT NULL, owner TEXT)",
    "CREATE TABLE spaces(id TEXT PRIMARY KEY, seq INTEGER NOT NULL UNIQUE, title TEXT NOT NULL, "
    "definition TEXT NOT NULL, rev INTEGER NOT NULL CHECK (rev > 0), "
    "archived INTEGER NOT NULL CHECK (archived IN (0, 1)), "
    "pinned INTEGER NOT NULL CHECK (pinned IN (0, 1)), visibility TEXT NOT NULL, updated INTEGER NOT NULL)",
    "CREATE TABLE records(id TEXT PRIMARY KEY, space TEXT NOT NULL REFERENCES spaces(id) ON DELETE CASCADE, "
    "position INTEGER NOT NULL, vals TEXT NOT NULL, UNIQUE (space, position))",
    # how to reverse the latest manual change of a Space
    "CREATE TABLE undo(space TEXT PRIMARY KEY REFERENCES spaces(id) ON DELETE CASCADE, kind TEXT NOT NULL, "
    "inverse TEXT NOT NULL)",
    # epoch: a renewed grant is a different grant; marker: keyed digest of what the last tick saw, never its text
    "CREATE TABLE grants(space TEXT PRIMARY KEY REFERENCES spaces(id) ON DELETE CASCADE, source TEXT NOT NULL, "
    "epoch TEXT NOT NULL, marker TEXT)",
    "CREATE TABLE pending(token TEXT PRIMARY KEY, holder TEXT NOT NULL, event TEXT NOT NULL, "
    "generation INTEGER NOT NULL, stop TEXT NOT NULL, change TEXT NOT NULL, created INTEGER NOT NULL, "
    "expires INTEGER NOT NULL)",
    "CREATE TABLE receipts(token TEXT PRIMARY KEY, holder TEXT NOT NULL, outcome TEXT NOT NULL)",
)
_GUARD = threading.Lock()


def workspace_digest(data: Path) -> str:
    return hashlib.sha256(os.path.normcase(os.fspath(data)).encode("utf-8", "surrogateescape")).hexdigest()


def check_workspace(data: Path) -> None:
    """The physical workspace: no link anywhere in its path, owned by this user, writable by nobody else."""
    if os.path.normcase(os.path.realpath(data)) != os.path.normcase(os.fspath(data)):
        raise Refused("unsafe_storage")
    _safe(permissions.check_dir, data, private=False)


def _safe(check, *args, **kwargs):
    try:
        return check(*args, **kwargs)
    except (permissions.UnsafeStorage, OSError):
        raise Refused("unsafe_storage") from None


def _identity(path: Path) -> tuple:
    try:
        st = os.lstat(path)
    except OSError:
        raise Refused("unsafe_storage") from None
    if not win_io.is_reg_stat(st) or st.st_nlink != 1:
        raise Refused("unsafe_storage")
    return st.st_dev, st.st_ino


def _check_journal(path: Path) -> None:
    for wait in (0.01, 0.02, 0.05, None):       # another process's commit may remove it between two looks
        try:
            permissions.check_file(path)
            return
        except permissions.UnsafeStorage:
            if wait is None:
                raise Refused("unsafe_storage") from None
        time.sleep(wait)


def _header(path: Path) -> bytes:
    fd = _safe(win_io.open_file, path, os.O_RDONLY)
    try:
        return os.read(fd, 100)
    finally:
        os.close(fd)


def _locate(data: Path, *, create: bool) -> Path | None:
    """The checked database path; None when there is no store (or only the empty file of an unfinished enable)."""
    check_workspace(data)
    folder = data / DIR_NAME
    path = folder / DB_NAME
    if create and _safe(permissions.make_private_dir, folder):
        # Only the creator of this private directory may initialize a new file.
        _safe(os.close, _safe(win_io.open_file, path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600))
    elif create:
        # A genuine copy can be explicitly rebound by service._enable. Never
        # open an unknown file read/write or recover a foreign journal first.
        check_owned(data, allow_copy=True)
    elif not os.path.lexists(folder):
        return None
    _safe(permissions.check_dir, folder)
    if any(os.path.lexists(folder / (DB_NAME + suffix)) for suffix in ("-wal", "-shm")):
        raise Refused("unsafe_storage")
    _check_journal(folder / (DB_NAME + "-journal"))
    if not _safe(permissions.check_file, path):
        return None
    head = _header(path)
    if not head:
        return path if create else None
    if len(head) < 100 or not head.startswith(b"SQLite format 3\0"):
        raise Refused("store_corrupt")
    if head[18:20] != b"\1\1":                   # opening a WAL store would already create files
        raise Refused("unsupported_store")
    return path


def _check_children(folder: Path) -> None:
    """An owned database does not authorize moving arbitrary neighbors."""
    from .policy import checked_review_file
    from . import handoff, news

    for child in folder.iterdir():
        if child.name == DB_NAME:
            continue
        if checked_review_file(child):
            continue
        elif child.name == "news":
            if set(os.listdir(child)) != {"news.sqlite3"}:
                raise Refused("unsafe_storage")
            with news._db(folder.parent) as conn:
                if conn is None:
                    raise Refused("unsafe_storage")
        elif child.name in (handoff.DIR_NAME, BRIEF_DIR):
            for item in child.iterdir():
                if child.name == handoff.DIR_NAME:
                    if not handoff._FILE.fullmatch(item.name) or handoff._load(item) is None:
                        raise Refused("unsafe_storage")
                else:
                    if not re.fullmatch(r"spc_[0-9a-f]{12}\.json", item.name):
                        raise Refused("unsafe_storage")
                    raw = permissions.read_private_file(item, limit=MAX_BRIEF)
                    if not raw or not news._typed(json.loads(raw), {"bound": str, "day": str, "kept": int, "text": str}):
                        raise Refused("unsafe_storage")
        else:
            raise Refused("unsafe_storage")


def check_owned(data: Path, *, allow_copy: bool = False) -> None:
    """Quiescent lifecycle check. No creation, repair, journal replay or ownership by name alone."""
    check_workspace(data)
    folder = data / DIR_NAME
    try:
        permissions.check_tree(folder)
        path = _locate(data, create=False)
        if path is None:
            raise Refused("unsafe_storage")
        _check_children(folder)
        with closing(_begin(path, "ro")) as conn:
            if not _ready(conn) or not conn.execute("SELECT 1 FROM store WHERE one = 1").fetchone():
                raise Refused("unsafe_storage")
            if not allow_copy:
                _check_binding(conn, data)
    except (OSError, permissions.UnsafeStorage, ValueError, RecursionError):
        raise Refused("unsafe_storage") from None


def _connect(path: Path, mode: str) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, timeout=BUSY_MS / 1000, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def _begin(path: Path, mode: str) -> sqlite3.Connection:
    conn = _connect(path, mode)
    try:
        conn.execute("PRAGMA trusted_schema = OFF")
        conn.execute("PRAGMA temp_store = MEMORY")
        if mode == "rw":
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA synchronous = EXTRA")
            conn.execute("PRAGMA fullfsync = ON")
            conn.execute("PRAGMA secure_delete = ON")
        conn.execute("BEGIN" if mode == "ro" else "BEGIN IMMEDIATE")
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()     # takes the read lock now
        return conn
    except BaseException:
        conn.close()
        raise


def _recover(path: Path) -> None:
    """Let SQLite roll back what a dead writer left behind (a read-only connection may not)."""
    conn = _begin(path, "rw")
    try:
        conn.execute("ROLLBACK")
    finally:
        conn.close()


def _ready(conn: sqlite3.Connection) -> bool:
    """True for a store of exactly this layout, False for an empty file; anything else is refused."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    found = [row[0] for row in conn.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL")]
    if not version and not found:
        return False
    if version != VERSION or sorted(found) != sorted(DDL):
        raise Refused("unsupported_store")
    return True


def _check_binding(conn: sqlite3.Connection, data: Path) -> None:
    row = conn.execute("SELECT workspace FROM store").fetchone()
    if row is None:
        raise Refused("store_corrupt")
    if row["workspace"] != workspace_digest(data):
        raise Refused("wrong_profile")


@contextmanager
def reading(data: Path):
    """One consistent read-only view, or None when Spaces was never enabled. Never creates anything."""
    with _GUARD:
        path = _locate(data, create=False)
        if path is None:
            yield None
            return
        known = _identity(path)
        try:
            conn = _begin(path, "ro")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode & 0xFF not in (sqlite3.SQLITE_READONLY, sqlite3.SQLITE_CANTOPEN):
                raise
            _recover(path)
            conn = _begin(path, "ro")
        try:
            if _identity(path) != known:
                raise Refused("unsafe_storage")
            if not _ready(conn):
                yield None
                return
            _check_binding(conn, data)
            yield conn
        finally:
            conn.close()


def _generation(data: Path) -> int:
    """Darwin getattrlist(2): require an actual write generation, never a fallback timestamp."""
    import ctypes
    import struct
    # sys/attr.h: bitmapcount=5, ATTR_CMN_RETURNED_ATTRS | ATTR_CMN_GEN_COUNT;
    # FSOPT_NOFOLLOW | FSOPT_ATTR_CMN_EXTENDED (without EXTENDED this bit means something else).
    wanted = 0x80000000 | 0x00080000
    attrs = struct.pack("=HH5I", 5, 0, wanted, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(28)
    if ctypes.CDLL(None).getattrlist(os.fsencode(data), attrs, buf, len(buf), 0x21):
        raise Refused("unsafe_storage")
    size, returned, _, _, _, _, generation = struct.unpack("=7I", buf.raw)
    if size != len(buf) or returned != wanted or not generation:
        raise Refused("unsafe_storage")
    return generation


def _absent(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    return False


def first_site(data: Path) -> tuple:
    """A physical Ruby profile with no Spaces tree at all. Never adopt an empty or abandoned directory."""
    if sys.platform != "darwin":
        raise Refused("forbidden")
    if data.parts[-3:] != ("profiles", "ruby", "workspace"):
        raise Refused("wrong_profile")
    check_workspace(data)
    _safe(permissions.check_dir, data.parent, private=False)
    if not _absent(data / DIR_NAME):
        raise Refused("disabled")
    controls = data / "controls"
    if not _absent(controls):
        _safe(permissions.check_dir, controls, private=False)
        if not all(_absent(controls / name) for name in ("spaces_chat.json", "spaces_chat.json.part")):
            raise Refused("disabled")
    _safe(permissions.check_file, data / ".HOLD.lock")
    info = data.lstat()
    return workspace_digest(data), info.st_dev, info.st_ino, _generation(data), info.st_ctime_ns


def _publish(folder: Path, target: Path) -> None:
    """Atomic no-clobber directory publication, even against a concurrent operator enable."""
    import ctypes
    # Darwin renamex_np(2), RENAME_EXCL. A plain rename can replace an existing empty directory.
    if ctypes.CDLL(None).renamex_np(os.fsencode(folder), os.fsencode(target), 0x00000004):
        raise Refused("storage_error")
    try:
        win_io.sync_dir(target.parent, nofollow=True)
    except OSError:
        raise Refused("spaces_unavailable") from None  # publication occurred; durability uncertain


@contextmanager
def first_store(data: Path, verify):
    """Build privately beside the workspace, never under its watched directory. While holding HOLD only
    the new, unreachable database is opened; there is no existing store lock to wait on. Recheck the entire
    review both before staging and before publishing the closed, committed database.
    """
    import tempfile
    with _GUARD, hold_lock.locked(data):
        verify()
        with tempfile.TemporaryDirectory(dir=data.parent, prefix=".ruby-first-") as root:
            stage = Path(root)
            _safe(permissions.check_dir, stage)
            if not _safe(permissions.make_private_dir, stage / DIR_NAME):
                raise Refused("unsafe_storage")
            path = stage / DIR_NAME / DB_NAME
            _safe(os.close, _safe(win_io.open_file, path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600))
            _safe(permissions.check_file, path)
            known = _identity(path)
            with closing(_begin(path, "rw")) as conn:
                _initialize(conn)
                yield conn
                _finish(conn, path, known)
            if _identity(path) != known or os.listdir(path.parent) != [DB_NAME]:
                raise Refused("unsafe_storage")
            _safe(permissions.check_tree, path.parent)
            win_io.sync_dir(path.parent, nofollow=True)
            verify()
            _publish(path.parent, data / DIR_NAME)


def _initialize(conn: sqlite3.Connection) -> None:
    for statement in DDL:
        conn.execute(statement)
    conn.execute(f"PRAGMA user_version = {VERSION}")


def _commit(conn: sqlite3.Connection) -> None:
    conn.execute("COMMIT")


@contextmanager
def writing(data: Path, *, fenced: bool, create: bool = False):
    """One all-or-nothing change, or None when there is no store. ``fenced`` holds HOLD still until it is saved;
    the caller checks HOLD inside. ``create`` (enable only) lays out an empty store and leaves the workspace binding
    to the caller."""
    with _GUARD:
        path = _locate(data, create=create)
        if path is None:
            yield None
            return
        known = _identity(path)
        conn = _begin(path, "rw")
        try:
            if not _ready(conn):
                if not create:
                    yield None
                    return
                _initialize(conn)
            elif not create:
                _check_binding(conn, data)
            if fenced:
                with hold_lock.locked(data):
                    yield conn
                    _finish(conn, path, known)
            else:
                yield conn
                _finish(conn, path, known)
        finally:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            conn.close()


def _finish(conn: sqlite3.Connection, path: Path, known: tuple) -> None:
    if _identity(path) != known:                 # the file was replaced: a commit would go nowhere
        raise Refused("unsafe_storage")
    _commit(conn)
