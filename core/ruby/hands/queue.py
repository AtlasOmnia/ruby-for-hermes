"""Atomic file-drop queue; Ruby may enqueue only into pre-created Hands directories."""
from __future__ import annotations

import json
import os
import secrets
import stat
from datetime import datetime
from pathlib import Path

from . import protocol

MAX_FILE_BYTES = 64 * 1024
_DIRS = ("incoming", "processing", "done", "responses", "held", "voided", "grants", "grants/used", "grants/voided")
FINISH_AREAS = ("done", "held", "voided")


class QueueUnavailable(RuntimeError):
    """Hands' queue root is missing, a symlink, or otherwise unusable."""


def _real_dir(path: Path) -> bool:
    try:
        mode = path.lstat().st_mode
    except OSError:
        return False
    return stat.S_ISDIR(mode)


def ensure(root) -> None:
    """Create the Hands queue layout with private directory permissions."""
    root = Path(root)
    try:
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        if root.is_symlink() or not _real_dir(root):
            raise QueueUnavailable("queue root is not a real directory")
        for name in _DIRS:
            directory = root / name
            directory.mkdir(mode=0o700, exist_ok=True)
            if directory.is_symlink() or not _real_dir(directory):
                raise QueueUnavailable("queue path is not a real directory")
            directory.chmod(0o700)
    except QueueUnavailable:
        raise
    except OSError as exc:
        raise QueueUnavailable("queue directories unavailable") from exc


def _request_path(root: Path, area: str, request_id: str) -> Path:
    return root / area / f"{request_id}.json"


def _existing_request(root: Path, request_id: str) -> Path | None:
    for area in ("incoming", "processing", "done", "responses", "held", "voided"):
        candidate = _request_path(root, area, request_id)
        if candidate.exists() or candidate.is_symlink():
            return candidate
    return None


def _fsync_directory(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def enqueue(root, doc) -> Path:
    """Atomically publish a validated-ID request without creating Hands' queue."""
    root = Path(root)
    incoming = root / "incoming"
    if incoming.is_symlink() or not _real_dir(incoming):
        raise QueueUnavailable("incoming queue is unavailable")
    request_id = doc.get("request_id") if isinstance(doc, dict) else None
    if not isinstance(request_id, str) or protocol.REQUEST_ID_RE.fullmatch(request_id) is None:
        raise ValueError("invalid request_id")
    existing = _existing_request(root, request_id)
    if existing is not None:
        return existing
    final = _request_path(root, "incoming", request_id)
    temp = incoming / f".{request_id}.{secrets.token_hex(8)}.tmp"
    payload = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp, final)
            _fsync_directory(incoming)
        except FileExistsError:
            pass
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
    return final


def _regular_bounded(path: Path, max_bytes=MAX_FILE_BYTES) -> bytes | None:
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > max_bytes:
            return None
        flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) |
                 getattr(os, "O_NONBLOCK", 0))
        fd = os.open(path, flags)
        try:
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode) or opened.st_size > max_bytes:
                return None
            chunks = []
            remaining = max_bytes + 1
            while remaining:
                block = os.read(fd, min(8192, remaining))
                if not block:
                    break
                chunks.append(block)
                remaining -= len(block)
            data = b"".join(chunks)
        finally:
            os.close(fd)
        return data if len(data) <= max_bytes else None
    except OSError:
        return None


def read_response(root, request_id: str) -> dict | None:
    """Read only a bounded, regular response that names the requested ID."""
    if not isinstance(request_id, str) or protocol.REQUEST_ID_RE.fullmatch(request_id) is None:
        return None
    data = _regular_bounded(_request_path(Path(root), "responses", request_id))
    if data is None:
        return None
    try:
        value = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) and value.get("request_id") == request_id else None


def claim(root) -> list[tuple[Path, str]]:
    """Recover processing files, then atomically move incoming regular files."""
    root = Path(root)
    processing = root / "processing"
    incoming = root / "incoming"
    if not _real_dir(processing) or not _real_dir(incoming):
        raise QueueUnavailable("queue directories unavailable")
    claimed: dict[str, Path] = {}
    for path in processing.iterdir():
        if path.name.startswith(".") or path.suffix != ".json":
            continue
        try:
            if stat.S_ISREG(path.lstat().st_mode):
                claimed[path.stem] = path
        except OSError:
            continue
    for source in incoming.iterdir():
        if source.name.startswith(".") or source.suffix != ".json":
            continue
        try:
            if not stat.S_ISREG(source.lstat().st_mode):
                continue
        except OSError:
            continue
        destination = processing / source.name
        if destination.exists() or destination.is_symlink():
            continue
        try:
            os.rename(source, destination)
        except FileNotFoundError:
            continue
        except OSError:
            continue
        try:
            if stat.S_ISREG(destination.lstat().st_mode):
                claimed[destination.stem] = destination
        except OSError:
            continue
    return [(claimed[name], name) for name in sorted(claimed)]


def load(path) -> dict | None:
    """Load a bounded regular JSON object from a claimed queue file."""
    data = _regular_bounded(Path(path))
    if data is None:
        return None
    try:
        value = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def write_response(root, request_id: str, doc) -> Path:
    """Atomically replace a response after confirming its routing ID."""
    root = Path(root)
    if not isinstance(request_id, str) or protocol.REQUEST_ID_RE.fullmatch(request_id) is None:
        raise ValueError("invalid request_id")
    if not isinstance(doc, dict) or doc.get("request_id") != request_id:
        raise ValueError("response request_id mismatch")
    directory = root / "responses"
    if directory.is_symlink() or not _real_dir(directory):
        raise QueueUnavailable("responses directory unavailable")
    path = _request_path(root, "responses", request_id)
    temp = directory / f".{request_id}.{secrets.token_hex(8)}.tmp"
    payload = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        _fsync_directory(directory)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
    return path


def finish(root, path, area: str = "done") -> Path:
    """Move a processed file from processing to ``done`` (or ``held`` / ``voided``, S17)."""
    root = Path(root)
    source = Path(path)
    if area not in FINISH_AREAS:
        raise ValueError("unknown finish area")
    if source.parent not in (root / "processing", root / "incoming") or source.is_symlink():
        raise QueueUnavailable("claimed file is outside processing")
    destination = root / area / source.name
    if not _real_dir(destination.parent):
        raise QueueUnavailable("finish area unavailable")
    try:
        os.replace(source, destination)
        _fsync_directory(destination.parent)
    except OSError as exc:
        raise QueueUnavailable("cannot finish queue file") from exc
    return destination


def prune(root, now: datetime, days: int = 7) -> int:
    """Remove old regular history files; never prune active incoming/processing work."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("aware datetime required")
    cutoff = now.timestamp() - days * 86400
    removed = 0
    root = Path(root)
    for area in ("done", "responses"):
        directory = root / area
        if directory.is_symlink() or not _real_dir(directory):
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
