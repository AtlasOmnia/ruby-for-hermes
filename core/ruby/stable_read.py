"""Stable read-only access to Ruby's store for Controls and Ideas."""
from __future__ import annotations

import contextlib
import os
import sqlite3
from pathlib import Path

from . import win_io


class ReadRefused(Exception):
    pass


def _safe_node(path: Path) -> None:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return
    if not win_io.is_reg_stat(st) or st.st_nlink != 1:
        raise ReadRefused("unsafe_path")


@contextlib.contextmanager
def stable_read(data: Path):
    """Plain mode=ro creates WAL/SHM on an idle Ruby DB. Use immutable only for a stable,
    sidecar-free read; never ignore a WAL (it may contain protected records)."""
    from . import store
    path = store.db_path(data)
    sidecars = [path.with_name(path.name + suffix) for suffix in ("-wal", "-shm", "-journal")]

    def stamp():
        for p in (path, *sidecars):
            _safe_node(p)
        if any(p.exists() for p in sidecars):
            return None
        st = path.stat()
        return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns

    if not path.exists() and not path.is_symlink() and not any(os.path.lexists(p) for p in sidecars):
        yield None
        return
    before = stamp()
    if before is None:
        from .sqlite_observer import ReadOnlyConnection
        if sidecars[-1].exists():
            raise ReadRefused("busy")
        conn = ReadOnlyConnection(path)
    else:
        conn = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=5)
    try:
        if before is not None:
            conn.execute("PRAGMA query_only = 1")
            conn.execute("PRAGMA temp_store = MEMORY")
        conn.row_factory = sqlite3.Row
        yield conn
        if before is not None and stamp() != before:
            raise ReadRefused("busy")
    finally:
        conn.close()
