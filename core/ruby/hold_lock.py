"""Serialize HOLD transitions on a stable, empty sibling, never on the replaced inode.

Order: existing Ruby store transaction -> HOLD -> relay ledger. Never open or
update the store, change mode, or send a confirmation while holding this lock.
"""
from __future__ import annotations

import os
import stat
import threading
from contextlib import contextmanager
from pathlib import Path

from . import win_io

_local = threading.local()


class _Owner:
    revision = 0
    publishing = False

    def __init__(self, data):
        self.data = data
        self.pid = os.getpid()

    @contextmanager
    def publish(self):
        # A callback *inside* replace/unlink cannot safely mutate this pathname.
        self.publishing = True
        self.revision += 1
        try:
            yield
        finally:
            self.publishing = False


@contextmanager
def locked(data):
    data = Path(data)
    owner = getattr(_local, "owner", None)
    if owner is not None and owner.pid == os.getpid():
        if owner.publishing or not data.samefile(owner.data):
            raise RuntimeError("nested_hold_conflict")
        yield owner
        return
    path = data / ".HOLD.lock"
    fd = win_io.open_file(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or (os.name == "posix" and st.st_mode & 0o077):
            raise OSError("unsafe_hold_lock")
        win_io.lock(fd, exclusive=True, blocking=True)
        try:
            if not win_io.same_file(fd, path):
                raise OSError("unsafe_hold_lock")
            _local.owner = _Owner(data)
            try:
                yield _local.owner
            finally:
                del _local.owner
        finally:
            win_io.unlock(fd)
    finally:
        os.close(fd)


@contextmanager
def writing(data):
    with locked(data) as owner, owner.publish():
        yield
