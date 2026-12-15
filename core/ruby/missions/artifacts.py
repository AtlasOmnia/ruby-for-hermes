"""Mission outputs: inert validation, exclusive immutable files and verified readback.

* Outputs arrive from the injected ``prepare`` as ``{logical name: text}``. Only :data:`policy.OUTPUT_NAMES` are
  accepted, never paths; each is UTF-8 text within :data:`MAX_OUTPUT_BYTES` (total :data:`MAX_TOTAL_BYTES`) and must
  be inert: no control or bidirectional-override characters, no raw HTML or comments, no Markdown images and no
  ``javascript:``/``data:``/``file:``/``vbscript:`` links. ``intro1`` and ``intro2`` must be distinct.
* Every file gets a fresh random immutable name under ``<data>/missions/artifacts`` and is created with
  ``O_CREAT | O_EXCL`` and no-follow: an existing entry is never opened, replaced or removed (competing bytes are
  preserved; the mission goes to needs-review). There is no rename and no replace, so no clobber on any platform.
* Visibility is ledger-gated: a file is shown only once the ledger lists it, and only while its bytes still match
  the recorded SHA-256 and size (:func:`read_verified`), and only while it is still an owner-only, single-link
  regular file (:func:`ruby.missions.permissions.check_fd`: POSIX mode, macOS extended ACL, Windows owner/DACL).
* A file another process holds open without delete sharing (Windows) is ``"locked"``: retention keeps its state
  and retries on a later run.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import stat
from pathlib import Path

from ruby import win_io
from ruby.missions import permissions, policy

MAX_OUTPUT_BYTES = 64 * 1024
MAX_TOTAL_BYTES = 256 * 1024
EXTENSIONS = {"brief": ".md", "comparison": ".md", "checklist": ".md", "intro1": ".txt", "intro2": ".txt"}

_BIDI = set("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_HTML = re.compile(r"<\s*(?:[/?]?\s*[A-Za-z]|!)")
_IMAGE = re.compile(r"!\[")
_SCHEME = re.compile(r"(?i)\b(?:javascript|vbscript|data|file)\s*:")
_FILENAME = re.compile(r"a-[0-9a-f]{32}\.(?:md|txt)")


class OutputError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inert_problem(text: str) -> str | None:
    """Content-free reason why ``text`` is not inert, or ``None``."""
    for ch in text:
        if ch in _BIDI:
            return "bidi_control"
        o = ord(ch)
        if (o < 0x20 and ch not in "\n\t") or 0x7f <= o < 0xa0 or 0xd800 <= o < 0xe000:
            return "control_character"
    if _HTML.search(text):
        return "active_markup"
    if _IMAGE.search(text):
        return "embedded_image"
    if _SCHEME.search(text):
        return "active_link"
    return None


def validate_outputs(outputs, *, allowed, required) -> tuple[dict, int]:
    """``prepare`` result -> ({name: utf-8 bytes}, withheld count). Raises :class:`OutputError`.

    Names in :data:`policy.OUTPUT_NAMES` that the plan does not allow are withheld (never stored or shown)."""
    if not isinstance(outputs, dict):
        raise OutputError("not_mapping")
    encoded, total, withheld = {}, 0, 0
    for name, text in outputs.items():
        if not isinstance(name, str) or name not in policy.OUTPUT_NAMES:
            raise OutputError("unknown_name")
        if not isinstance(text, str):
            raise OutputError("not_text")
        if name not in allowed:
            withheld += 1
            continue
        if not text.strip():
            raise OutputError("empty")
        try:
            data = text.encode("utf-8")
        except UnicodeEncodeError:
            raise OutputError("not_utf8") from None
        if len(data) > MAX_OUTPUT_BYTES:
            raise OutputError("too_large")
        problem = inert_problem(text)
        if problem:
            raise OutputError(problem)
        total += len(data)
        encoded[name] = data
    if total > MAX_TOTAL_BYTES:
        raise OutputError("too_large")
    if any(name not in encoded for name in required):
        raise OutputError("missing_required")
    if "intro1" in encoded and "intro2" in encoded and encoded["intro1"].strip() == encoded["intro2"].strip():
        raise OutputError("drafts_not_distinct")
    return encoded, withheld


def new_filename(name: str) -> tuple[str, str]:
    """(artifact id, file name) for a logical output name; random, immutable, never reused."""
    artifact_id = "a-" + secrets.token_hex(16)
    return artifact_id, artifact_id + EXTENSIONS[name]


def _path(directory: Path, filename: str) -> Path:
    if not _FILENAME.fullmatch(filename):
        raise OutputError("bad_filename")
    return Path(directory) / filename


def write_exclusive(directory: Path, filename: str, data: bytes) -> None:
    """Create ``filename`` exclusively and write ``data`` durably.

    ``FileExistsError`` means another creator got there first: nothing was touched. Any other ``OSError`` (disk
    full, I/O) removes only the file this call created (verified to be the same file) and re-raises."""
    path = _path(directory, filename)
    win_io.check_path_length(path)
    fd = win_io.open_file(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        view = memoryview(data)
        while view:
            n = os.write(fd, view)
            view = view[n:]
        os.fsync(fd)
    except OSError:
        try:
            if win_io.same_file(fd, path):
                os.close(fd)
                fd = -1
                os.unlink(path)
        except OSError:
            pass
        raise
    finally:
        if fd != -1:
            os.close(fd)
    win_io.sync_dir(directory, nofollow=True)


def read_verified(directory: Path, filename: str, digest: str, size: int) -> tuple[bytes | None, str]:
    """(bytes, "ok") when the file is a regular unlinked-safe file whose size and SHA-256 match; else (None, code)."""
    try:
        path = _path(directory, filename)
        fd = win_io.open_file(path, os.O_RDONLY)
    except FileNotFoundError:
        return None, "missing"
    except (OSError, OutputError):
        return None, "unsafe"
    try:
        try:
            st = permissions.check_fd(fd, private=True)   # owner-only single-link regular file on every platform
        except permissions.UnsafeStorage:
            return None, "unsafe"
        if not stat.S_ISREG(st.st_mode):
            return None, "unsafe"
        if st.st_size != size:
            return None, "changed"
        chunks, left = [], size + 1
        while left > 0:
            chunk = os.read(fd, min(65536, left))
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
        data = b"".join(chunks)
    except OSError:
        return None, "unreadable"
    finally:
        os.close(fd)
    if len(data) != size or sha256(data) != digest:
        return None, "changed"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, "changed"
    if inert_problem(text):
        return None, "not_inert"
    return data, "ok"


def remove_if_intact(directory: Path, filename: str, digest: str, size: int) -> str:
    """Retention cleanup: remove only an exact intact file. Returns "removed", "missing" or a refusal code;
    an edited, replaced or linked file is never removed."""
    data, code = read_verified(directory, filename, digest, size)
    if data is None:
        return code
    path = _path(directory, filename)
    try:
        fd = win_io.open_file(path, os.O_RDONLY)
    except OSError:
        return "unsafe"
    try:
        if not win_io.same_file(fd, path):
            return "unsafe"
    finally:
        os.close(fd)
    try:
        os.unlink(path)
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "locked"
    return "removed"
