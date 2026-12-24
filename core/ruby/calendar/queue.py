"""Optional Ruby calendar executor: queue. Adapted from the MIT calendar executor."""
from __future__ import annotations

import json
import os
import secrets
import stat
from datetime import datetime
from pathlib import Path

from . import protocol

MAX_FILE_BYTES = 64 * 1024
DIRS = ("incoming", "processing", "done", "responses")  # required by check()
AREAS = ("incoming", "processing", "done", "held", "voided", "responses")  # where a request id can already live
EXTRA_DIRS = ("held", "voided", "grants")  # created by ensure(); created lazily (0700) when first needed
PRUNE_DAYS = 7


def _replace(source, destination):
    # Defer the platform helper until an operation; importing the refusing worker needs no POSIX lock module.
    from .. import win_io
    win_io.replace(source, destination)


class QueueUnavailable(RuntimeError):
    """The queue root is missing, a symlink, or otherwise unusable."""


def _real_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(path.lstat().st_mode)
    except OSError:
        return False


def ensure(root) -> Path:
    """Create the queue layout with private permissions (installer/tests only)."""
    root = Path(root)
    try:
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        if not _real_dir(root):
            raise QueueUnavailable("queue root is not a real directory")
        for name in (*DIRS, *EXTRA_DIRS):
            directory = root / name
            directory.mkdir(mode=0o700, exist_ok=True)
            if not _real_dir(directory):
                raise QueueUnavailable("queue path is not a real directory")
            directory.chmod(0o700)
    except QueueUnavailable:
        raise
    except OSError as exc:
        raise QueueUnavailable("queue directories unavailable") from exc
    return root


def check(root) -> Path:
    root = Path(root)
    if not _real_dir(root) or any(not _real_dir(root / name) for name in DIRS):
        raise QueueUnavailable("queue directories unavailable")
    return root


def _path(root: Path, area: str, request_id: str) -> Path:
    return root / area / f"{request_id}.json"


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _atomic_bytes(directory: Path, name_stem: str, payload: bytes) -> Path:
    temp = directory / f".{name_stem}.{secrets.token_hex(8)}.tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    return temp


def _dump(doc) -> bytes:
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def exists_anywhere(root, request_id: str) -> bool:
    root = Path(root)
    return any(_path(root, area, request_id).exists() or _path(root, area, request_id).is_symlink()
               for area in AREAS)


def enqueue(root, doc) -> Path:
    """Publish a request atomically; idempotent by request_id (Ruby-side helper, used by tests)."""
    root = check(root)
    request_id = doc.get("request_id") if isinstance(doc, dict) else None
    if not isinstance(request_id, str) or protocol.REQUEST_ID_RE.fullmatch(request_id) is None:
        raise ValueError("invalid request_id")
    for area in AREAS:
        existing = _path(root, area, request_id)
        if existing.exists() or existing.is_symlink():
            return existing
    incoming = root / "incoming"
    final = _path(root, "incoming", request_id)
    temp = _atomic_bytes(incoming, request_id, _dump(doc))
    try:
        try:
            os.link(temp, final)
            _fsync_dir(incoming)
        except FileExistsError:
            pass
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
    return final


def _json_files(directory: Path) -> list[Path]:
    out = []
    try:
        entries = list(directory.iterdir())
    except OSError:
        return out
    for path in entries:
        if path.name.startswith(".") or path.suffix != ".json":
            continue
        try:
            if stat.S_ISREG(path.lstat().st_mode):
                out.append(path)
        except OSError:
            continue
    return out


def pending(root) -> bool:
    """True if anything waits in incoming/ or was left in processing/ (cheap; no credentials needed)."""
    root = Path(root)
    return bool(_json_files(root / "incoming") or _json_files(root / "processing"))


def claim(root) -> list[tuple[Path, str, bool]]:
    """Return (path, request_id, recovered) for crash leftovers in processing/ plus newly renamed incoming files."""
    root = check(root)
    processing = root / "processing"
    claimed: dict[str, tuple[Path, bool]] = {}
    for path in _json_files(processing):
        claimed[path.stem] = (path, True)
    for source in _json_files(root / "incoming"):
        destination = processing / source.name
        if destination.exists() or destination.is_symlink():
            continue
        try:
            _replace(source, destination)
        except OSError:
            continue
        claimed.setdefault(destination.stem, (destination, False))
    if claimed:
        _fsync_dir(processing)
    return [(claimed[name][0], name, claimed[name][1]) for name in sorted(claimed)]


def _bounded(path: Path) -> bytes | None:
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
                return None
            data = os.read(fd, MAX_FILE_BYTES + 1)
        finally:
            os.close(fd)
    except OSError:
        return None
    return data if len(data) <= MAX_FILE_BYTES else None


def load(path) -> dict | None:
    data = _bounded(Path(path))
    if data is None:
        return None
    try:
        value = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def write_response(root, request_id: str, doc) -> Path:
    root = Path(root)
    if not isinstance(request_id, str) or protocol.REQUEST_ID_RE.fullmatch(request_id) is None:
        raise ValueError("invalid request_id")
    if not isinstance(doc, dict) or doc.get("request_id") != request_id:
        raise ValueError("response request_id mismatch")
    directory = root / "responses"
    if not _real_dir(directory):
        raise QueueUnavailable("responses directory unavailable")
    path = _path(root, "responses", request_id)
    temp = _atomic_bytes(directory, request_id, _dump(doc))
    try:
        _replace(temp, path)
        _fsync_dir(directory)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
    return path


def read_response(root, request_id: str) -> dict | None:
    if not isinstance(request_id, str) or protocol.REQUEST_ID_RE.fullmatch(request_id) is None:
        return None
    value = load(_path(Path(root), "responses", request_id))
    return value if isinstance(value, dict) and value.get("request_id") == request_id else None


def _area_dir(root: Path, area: str) -> Path:
    directory = root / area
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError:
        pass
    except OSError as exc:
        raise QueueUnavailable("queue area unavailable") from exc
    if not _real_dir(directory):
        raise QueueUnavailable("queue area is not a real directory")
    return directory


def finish(root, path, area: str = "done") -> Path:
    root = Path(root)
    source = Path(path)
    if area not in ("done", "held", "voided"):
        raise ValueError("invalid finish area")
    if source.parent != root / "processing" or source.is_symlink():
        raise QueueUnavailable("claimed file is outside processing")
    destination = _area_dir(root, area) / source.name
    _replace(source, destination)
    _fsync_dir(destination.parent)
    return destination


def void_incoming(root) -> list[tuple[Path, str]]:
    """STOP: move every pending ``incoming/`` request to ``voided/`` once. Returns (new path, stem) pairs."""
    root = check(root)
    voided = _area_dir(root, "voided")
    moved = []
    for source in sorted(_json_files(root / "incoming")):
        if protocol.REQUEST_ID_RE.fullmatch(source.stem) is None:
            destination = voided / f"unroutable-{secrets.token_hex(8)}.json"
        else:
            destination = voided / source.name
        try:
            _replace(source, destination)
        except OSError:
            continue
        moved.append((destination, source.stem))
    if moved:
        _fsync_dir(voided)
    return moved


def discard(root, path) -> None:
    """Move an unroutable (bad-name) claimed file to done/ under a neutral name."""
    root = Path(root)
    source = Path(path)
    if source.parent != root / "processing":
        return
    _replace(source, root / "done" / f"unroutable-{secrets.token_hex(8)}.json")


def prune(root, now: datetime, days: int = PRUNE_DAYS) -> int:
    """Remove done/responses history older than ``days``; never touches incoming/processing."""
    protocol.require_aware(now)
    cutoff = now.timestamp() - days * 86400
    removed = 0
    root = Path(root)
    for area in ("done", "responses"):
        directory = root / area
        if not _real_dir(directory):
            continue
        for path in directory.iterdir():
            try:
                info = path.lstat()
                if stat.S_ISREG(info.st_mode) and info.st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
    return removed
