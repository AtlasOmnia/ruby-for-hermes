"""Google Keep through a Google Takeout export folder (issue #40): a copy, not a live connection.

Google's Keep API is for the administrators of managed Google Workspace accounts, not for reading one's own notes with
a normal sign-in, and Hermes offers no Keep connection, so Ruby reads the copy Google Takeout makes. ``export_dir`` is the
unzipped ``Takeout`` folder or its ``Keep`` folder. Each note is one ``.json`` file there (Takeout writes an ``.html``
beside it, which is ignored). Read-only: nothing in the folder is changed, nothing is downloaded.

- id: the note's ``createdTimestampUsec`` (stays the same across exports), else its file name.
- title / text: ``title`` and ``textContent``; a checklist (``listContent``) becomes its lines, ticked ones marked.
- modified: ``userEditedTimestampUsec``. folder: the note's labels (``labels[].name``); a note without a label
  counts as work. Trashed notes are skipped.
- every record carries ``exported`` (the export's date: the newest file time in the folder), so the model is told
  this is a copy from that day.

Failures (never an empty list): ``export_unavailable`` (no such folder), ``no_export_files`` (no note files: probably
the wrong folder), ``bad_export_file`` (a note file that is not Takeout JSON), ``too_many_files``. Files are opened
without following links, regular files only, at most ``max_file_bytes`` each; links and other files are skipped.
"""
from __future__ import annotations

import errno
import json
import os
import stat as stat_mod
from datetime import datetime, timezone
from pathlib import Path

from .. import win_io
from . import base, notes_contract

KIND = "keep"
MAX_FILES = 5000
DECLARATION = notes_contract.Declaration(
    KIND, True, "note title and text from the export (checklists as lines)", "time the note was last edited",
    "time the note was created", "Keep labels",
    "a missing folder, a folder without note files or a damaged file fails the read")
_FLAGS = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0) | getattr(os, "O_BINARY", 0)


def _usec(value) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    try:
        return datetime.fromtimestamp(int(value) / 1_000_000, timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def _text(doc: dict) -> str | None:
    if isinstance(doc.get("listContent"), list):
        lines = []
        for row in doc["listContent"]:
            if isinstance(row, dict) and isinstance(row.get("text"), str):
                lines.append(("[x] " if row.get("isChecked") is True else "[ ] ") + row["text"])
        return "\n".join(lines)
    text = doc.get("textContent", "")
    return text if isinstance(text, str) else None


def _read_file(path: Path, max_bytes: int):
    try:
        fd = win_io.open_file(path, _FLAGS)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EMLINK):
            return None   # a link: never followed
        raise
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat_mod.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            return None
        return fh.read(max_bytes + 1), st.st_mtime


class KeepExport:
    declaration = DECLARATION

    def read(self, cfg: dict, now: datetime) -> list[dict]:
        root = cfg.get("export_dir")
        try:
            folder = Path(str(root))
            if not folder.is_absolute():
                raise base.CollectorError("export_unavailable")
            if (folder / "Keep").is_dir() and not (folder / "Keep").is_symlink():
                folder = folder / "Keep"
            names = sorted(e.name for e in os.scandir(folder) if e.name.lower().endswith(".json")
                           and not e.name.startswith(".") and e.is_file(follow_symlinks=False))
        except OSError:
            raise base.CollectorError("export_unavailable") from None
        if not names:
            raise base.CollectorError("no_export_files")
        if len(names) > MAX_FILES:
            raise base.CollectorError("too_many_files")
        max_bytes = int(cfg.get("max_file_bytes", 512_000))
        docs, newest = [], 0.0
        for name in names:
            try:
                got = _read_file(folder / name, max_bytes)
            except OSError:
                raise base.CollectorError("export_unavailable") from None
            if got is None:
                continue
            raw, mtime = got
            newest = max(newest, mtime)
            try:
                doc = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError, RecursionError):
                raise base.CollectorError("bad_export_file") from None
            if not isinstance(doc, dict):
                raise base.CollectorError("bad_export_file")
            docs.append((name, doc))
        exported = base.local_iso(datetime.fromtimestamp(newest, timezone.utc))[:10] if docs else None
        items = []
        for name, doc in docs:
            if doc.get("isTrashed") is True:
                continue
            mod = _usec(doc.get("userEditedTimestampUsec"))
            if mod is None:
                raise base.CollectorError("bad_export_file")
            created = doc.get("createdTimestampUsec")
            ident = f"created:{int(created)}" if _usec(created) is not None else f"file:{name}"
            labels = [x.get("name") for x in doc.get("labels") or [] if isinstance(x, dict)]
            items.append({"id": ident, "title": doc.get("title") if isinstance(doc.get("title"), str) else "",
                          "text": _text(doc), "modified": mod,
                          "folder": [x for x in labels if isinstance(x, str)] or None, "exported": exported})
        # two files for one note (Takeout renames duplicates): keep the newest edit
        newest_by_id: dict = {}
        for it in items:
            if it["id"] not in newest_by_id or it["modified"] > newest_by_id[it["id"]]["modified"]:
                newest_by_id[it["id"]] = it
        return list(newest_by_id.values())


def reader() -> KeepExport:
    return KeepExport()
