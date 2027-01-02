"""The pause epoch of Ruby Spaces reviews and tickets: ``<workspace>/spaces/.review-epoch``.

A review or ticket made before a HOLD must not work after it, even when nothing of Ruby's ran during the pause. An
absent HOLD file leaves no trace, so whoever lifts a HOLD first changes this private random value (:func:`advance`), and
every review and ticket is bound to it (:func:`binding`). Entering a HOLD writes nothing here.

The file exists only once a review or ticket was issued; a workspace without one has nothing to cancel. It holds the
epoch and the last expired HOLD already counted in it. An expired HOLD that is still on disk ended a pause too: until it
is removed the epoch in force is derived from the stored one and that HOLD, and removing it stores that same value, so
work made after the expiry stays good. Any other lift stores a fresh random value.

The caller holds the HOLD lock (:mod:`ruby.hold_lock`) for :func:`advance` and for a :func:`binding` that issues or
uses up something; this module takes no lock and opens no store. An unlocked ``binding`` only reads: a lift at that
moment can make it refuse, never return the value from before the pause. Nothing unsafe is ever repaired or replaced,
and neither exception carries any text.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import stat
from datetime import datetime, timezone
from pathlib import Path

from . import win_io
from .hands import authority
from .missions import permissions

DIR_NAME, FILE_NAME = "spaces", ".review-epoch"
_FORMAT = re.compile(rb"ruby-review-epoch/1 ([0-9a-f]{64}) ([0-9a-f]{64})\n")
_SIZE = 150
_NO_HOLD = "0" * 64
_MAX_HOLD = 4096                 # as ``authority`` reads it: a longer HOLD never expires


class ActiveHold(Exception):
    """A HOLD is in force, or it cannot be shown that none is."""


class UnsafeEpoch(Exception):
    """The stored epoch, or a folder it depends on, is unsafe, damaged, unreadable or could not be saved."""


def binding(data: Path, at: int, stop: str, *, issue: bool = False) -> str | None:
    """What a review or ticket made now is bound to: an opaque digest of ``stop`` (from ``policy.gate``) and the epoch.
    None when no epoch was ever stored: nothing can match then. Only ``issue`` stores a first one."""
    hold = _hold(Path(data), at)       # before the epoch: a pause between the two reads then shows in the epoch
    if authority.hold_state(data, datetime.fromtimestamp(at, timezone.utc))[0]:
        raise ActiveHold
    with _refusing():
        folder = _folder(data)
        state = _load(folder) if folder else None
        if state is None:
            if not issue:
                return None
            if folder is None:
                raise UnsafeEpoch
            state = _save(folder, secrets.token_hex(32), _NO_HOLD)
    return "review1-" + _digest("binding", stop, _in_force(state, hold))


def advance(data: Path, at: int) -> None:
    """End every review and ticket from before the HOLD that the caller is about to remove. Returns only once that is on
    disk, or when there is nothing to end; after :class:`UnsafeEpoch` the HOLD must stay."""
    with _refusing():
        folder = _folder(data)
        state = _load(folder) if folder else None
        if state is None:
            return
        _check_store(folder)
        try:
            hold = _hold(Path(data), at)
        except ActiveHold:
            state, hold = (secrets.token_hex(32), _NO_HOLD), _NO_HOLD
        if hold is not None:
            _save(folder, _in_force(state, hold), hold)


# ---------- the HOLD file ----------

def require_unheld(data: Path, at: int) -> None:
    """Check retained pauses too, without reading or creating review state."""
    _hold(data, at)


def _hold(data: Path, at: int) -> str | None:
    """Which expired HOLD is still on disk (its content and file identity), or None without a HOLD. One that is in
    force, keeps a stronger one in force (``phone.kept_hold``) or cannot be read is :class:`ActiveHold`."""
    now = datetime.fromtimestamp(at, timezone.utc)
    try:
        found = _read(data / authority.HOLD, _MAX_HOLD, private=False)
        if found is None:
            return None
        raw, st = found
        doc = json.loads(raw.decode("utf-8"))
        over = authority.phone_hold_expired(doc, now)
    except (OSError, ValueError, RecursionError, UnsafeEpoch):
        over = False
    if not over:
        raise ActiveHold
    # No st_dev: it can change with a remount, and the path is fixed.
    return _digest("hold", st.st_ino, st.st_mtime_ns, hashlib.sha256(raw).hexdigest())


# ---------- the epoch file ----------

def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(["ruby-review-epoch/1", *parts]).encode("utf-8")).hexdigest()


def _in_force(state: tuple[str, str], hold: str | None) -> str:
    epoch, counted = state
    return epoch if hold in (None, counted) else _digest("expired", epoch, hold)


@contextlib.contextmanager
def _refusing():
    try:
        yield
    except (OSError, permissions.UnsafeStorage):
        raise UnsafeEpoch from None


# On POSIX even closing a second, read-only fd in this process can silently
# drop a concurrent Spaces transaction's byte-range locks. Only a separate
# process opens that inode. Isolated stdlib, no site hooks, profile imports,
# inherited secrets or path on argv. Never take the Spaces guard under HOLD.
_PREFIX = 3 * 65536
_POSIX_PREFIX = """
import os, stat, sys
fd = os.open(sys.stdin.buffer.read(), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
s = os.fstat(fd)
if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077
        or s.st_nlink != 1 or (s.st_dev, s.st_ino, s.st_size) != tuple(map(int, sys.argv[2:]))):
    sys.exit(1)
sys.stdout.buffer.write(os.read(fd, int(sys.argv[1])))
"""


def _prefix(path: Path, info: os.stat_result) -> bytes:
    if win_io.IS_WINDOWS:
        fd = win_io.open_file(path, os.O_RDONLY)
        try:
            permissions.check_fd(fd)
            if not win_io.same_file(fd, path):
                raise UnsafeEpoch
            return os.read(fd, _PREFIX)
        finally:
            os.close(fd)
    import subprocess
    import sys
    try:
        result = subprocess.run(
            [sys.executable, "-IBS", "-c", _POSIX_PREFIX, str(_PREFIX), str(info.st_dev),
             str(info.st_ino), str(info.st_size)], env={}, input=os.fsencode(path),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, check=True)
    except subprocess.SubprocessError:
        raise UnsafeEpoch from None
    return result.stdout


def _check_store(folder: Path) -> None:
    """Lift-only screen for obvious substitutions, not integrity or backup provenance.

    Spaces v1 creates `store` first (page 2, or 3 after the auto-vacuum
    pointer map). Its one row holds adjacent 64-byte store and workspace
    identifiers. The schema itself can spill beyond page one on small pages.
    """
    path = folder / "state.sqlite3"
    info = os.lstat(path)
    if not win_io.is_reg_stat(info) or info.st_nlink != 1 or info.st_size < 512:
        raise UnsafeEpoch
    raw = _prefix(path, info)
    after = os.lstat(path)
    if (not os.path.samestat(info, after) or info.st_size != after.st_size or info.st_mtime_ns != after.st_mtime_ns
            or len(raw) != min(_PREFIX, info.st_size) or not raw.startswith(b"SQLite format 3\0")
            or raw[18:20] != b"\x01\x01" or raw[60:64] != b"\0\0\0\1"):
        raise UnsafeEpoch
    size = int.from_bytes(raw[16:18], "big")
    size = 65536 if size == 1 else size
    if (size < 512 or size & (size - 1) or raw[24:28] != raw[92:96]
            or int.from_bytes(raw[28:32], "big") * size != info.st_size):
        raise UnsafeEpoch
    schema = re.search(rb"tablestorestore([\x02\x03])CREATE TABLE store\(one INTEGER PRIMARY KEY CHECK \(one = 1\),", raw)
    if not schema:
        raise UnsafeEpoch
    end = schema[1][0] * size
    page = raw[end - size:end]
    # One table leaf cell, at its live offset (not a deleted row elsewhere).
    cell = int.from_bytes(page[8:10], "big")
    workspace = hashlib.sha256(os.fsencode(os.path.normcase(str(folder.parent)))).hexdigest().encode()
    if (len(page) != size or page[:1] != b"\r" or page[3:5] != b"\0\1" or cell < 10
            or not re.search(rb"[0-9a-f]{64}" + workspace, page[cell:cell + 160])):
        raise UnsafeEpoch


def _folder(data) -> Path | None:
    """The checked private Spaces folder of the physical workspace; None when there is none."""
    root = Path(os.path.realpath(data))
    folder = root / DIR_NAME
    try:
        info = os.lstat(folder)
    except FileNotFoundError:
        return None
    if not win_io.is_dir_stat(info):
        if win_io.is_reg_stat(info):
            return None
        raise UnsafeEpoch
    # An unrelated directory in this shared workspace need not be private.
    # Never follow a link or treat a failed lookup as proof of absence.
    try:
        db = os.lstat(folder / "state.sqlite3")
    except FileNotFoundError:
        db = None
    else:
        permissions.check_dir(root, private=False)
        permissions.check_dir(folder)
    # Binding can run inside a transaction: metadata only here. Advance
    # additionally screens the file contents before changing a surviving epoch.
    if db is None or not win_io.is_reg_stat(db) or db.st_size == 0:
        try:
            os.lstat(folder / FILE_NAME)
        except FileNotFoundError:
            return None
        raise UnsafeEpoch from None  # orphaned review record: do not overwrite it
    return folder


def _read(path: Path, limit: int, *, private: bool) -> tuple[bytes, os.stat_result] | None:
    """A whole regular file, never through a link and never waiting for a FIFO's writer; None when absent."""
    try:
        fd = win_io.open_file(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return None
    try:
        st = permissions.check_fd(fd) if private else os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or not win_io.same_file(fd, path):
            raise UnsafeEpoch
        with os.fdopen(fd, "rb", closefd=False) as f:
            raw = f.read(limit + 1)
    finally:
        os.close(fd)
    if len(raw) > limit:
        raise UnsafeEpoch
    return raw, st


def _load(folder: Path) -> tuple[str, str] | None:
    found = _read(folder / FILE_NAME, _SIZE, private=True)
    if found is None:
        return None
    match = _FORMAT.fullmatch(found[0])
    if not match:
        raise UnsafeEpoch
    return match[1].decode(), match[2].decode()


def _save(folder: Path, epoch: str, hold: str) -> tuple[str, str]:
    path = folder / FILE_NAME
    temp = folder / f"{FILE_NAME}.{secrets.token_hex(8)}.tmp"
    fd = win_io.open_file(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            permissions.check_fd(fd)
            f.write(f"ruby-review-epoch/1 {epoch} {hold}\n".encode())
            f.flush()
            os.fsync(fd)
        win_io.replace(temp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise
    win_io.sync_dir(folder, nofollow=True)
    if _load(folder) != (epoch, hold):
        raise UnsafeEpoch
    return epoch, hold
