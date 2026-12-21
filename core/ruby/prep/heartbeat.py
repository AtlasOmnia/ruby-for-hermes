"""PLAN-R3 F4: the prep worker's heartbeat -- Ruby offers a web lookup only while the worker actually polls.

The worker entry (``scripts/ruby_prep.py``) calls :func:`write` on every poll, before the pipeline runs, so a busy
model or a held GPU lease never hides a running worker. The file ``<prep queue root>/worker-heartbeat`` holds only
an aware ISO-8601 UTC timestamp; it is written atomically (private temp file + ``os.replace``) with 0600
permissions, and only into an existing real queue directory (never created here). Ruby reads it with
:func:`fresh`: a missing, unreadable, symlinked, oversized, malformed, naive, future-dated or stale file means
"not running". Standard library only: this module ships to the worker profile.
"""
from __future__ import annotations

import os
import secrets
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path

NAME = "worker-heartbeat"
MAX_BYTES = 64
CLOCK_SKEW = timedelta(minutes=1)   # a poll a few seconds after Ruby's tick time is not "future-dated"
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


def _real_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def write(queue_dir, now: datetime) -> bool:
    """Record one poll at ``now`` (aware). -> True when written; False (nothing left behind) on any problem."""
    tmp = None
    try:
        if now.tzinfo is None:
            return False
        root = Path(queue_dir)
        if not _real_dir(root):
            return False
        data = now.astimezone(timezone.utc).isoformat().encode("ascii")
        tmp = root / f".{NAME}.{secrets.token_hex(8)}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, root / NAME)
        tmp = None
        return True
    except Exception:  # noqa: BLE001 -- a heartbeat problem never stops the poll
        return False
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def fresh(queue_dir, now: datetime, max_age: timedelta) -> bool:
    """The worker polled within ``max_age`` of ``now`` (aware). False on any doubt."""
    try:
        if now.tzinfo is None:
            return False
        root = Path(queue_dir)
        path = root / NAME
        if not _real_dir(root) or not stat.S_ISREG(os.lstat(path).st_mode):
            return False
        fd = os.open(path, os.O_RDONLY | _NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return False
            raw = os.read(fd, MAX_BYTES + 1)
        finally:
            os.close(fd)
        if len(raw) > MAX_BYTES:
            return False
        at = datetime.fromisoformat(raw.decode("ascii"))
        if at.tzinfo is None:
            return False
        age = now - at
        return -CLOCK_SKEW <= age <= max_age
    except Exception:  # noqa: BLE001 -- any doubt: not running
        return False
