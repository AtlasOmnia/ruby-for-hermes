"""Obsidian vault collector (spec §4 notes rule): read-only ``.md`` files under a configured vault root.

Selects notes modified within ``since_h`` (default 24) plus up to ``recent`` most-recent, at most ``limit``.
Folder -> lane from ``folders`` (vault-relative folder paths, case-insensitive, longest prefix wins; ``"/"`` maps notes
directly in the vault root only); unmapped folders fall to ``unmapped_lane`` (default the strictest lane). ``exclude`` globs match the
vault-relative POSIX path; hidden folders (``.obsidian``, ``.trash``, …) are always skipped. Folder keys, globs and
paths are compared NFC-normalised. Symlinks are never followed out of the vault: directory links are not descended and
a file link is read only when its resolved target is inside the resolved vault root.

Aliases are classified by everything they are: every walked path that reaches the same file (symlinks and hard links,
grouped by device/inode) plus the target's own vault path must each be admissible (no hidden part, ``.md``, not
excluded, not an ``ignore`` lane) or the file is withheld; when those paths map to different lanes the record takes
the strict lane. One record is emitted per file, keyed by its target path. Bodies are opened without following a link
(``O_NOFOLLOW``; on Windows :func:`ruby.win_io.open_file`, which refuses every reparse point) and ``fstat``-compared
with the scanned file; a target swapped to a link or another file between scan and read is dropped.
Files over ``max_file_bytes`` are skipped unread. Bodies are stripped (``notes.strip_markdown``), capped per note and
per snapshot and marked untrusted; nothing is written.
"""
from __future__ import annotations

import errno
import fnmatch
import os
import stat as stat_mod
import unicodedata
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from .. import win_io
from . import base, notes

SOURCE = "notes_obsidian"
KIND = "obsidian"


def _nfc(value) -> str:
    return unicodedata.normalize("NFC", str(value))


def _lane(folder: str, mapping: dict, default: str) -> str:
    folded = {_nfc(k).strip("/").casefold(): v for k, v in (mapping or {}).items()}
    parts = [p for p in _nfc(folder).split("/") if p]
    if not parts:  # a note at the vault root: only the explicit "/" entry maps it
        return folded.get("", default)
    for i in range(len(parts), 0, -1):
        key = "/".join(parts[:i]).casefold()
        if key in folded:
            return folded[key]
    return default


def _excluded(rel: str, globs) -> bool:
    rel = _nfc(rel)
    return any(fnmatch.fnmatchcase(rel, _nfc(g)) or fnmatch.fnmatchcase(rel.casefold(), _nfc(g).casefold())
               for g in globs or ())


def _folder(rel: PurePosixPath) -> str:
    return str(rel.parent) if str(rel.parent) != "." else ""


def _admit(rel: PurePosixPath, cfg: dict, default: str) -> str | None:
    """Lane for one vault path, or None when that path may not be collected."""
    if any(p.startswith(".") for p in rel.parts) or not rel.name.lower().endswith(".md"):
        return None
    if _excluded(str(rel), cfg.get("exclude")):
        return None
    lane = _lane(_folder(rel), cfg.get("folders", {}), default)
    return None if lane == base.IGNORE else lane


def _candidates(root: Path, cfg: dict, default: str) -> list[dict]:
    max_bytes = int(cfg.get("max_file_bytes", 512_000))
    files: dict[tuple, dict] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and not os.path.islink(os.path.join(dirpath, d)))
        for name in filenames:
            if not name.lower().endswith(".md") or name.startswith("."):
                continue
            path = Path(dirpath) / name
            rel = PurePosixPath(path.relative_to(root).as_posix())
            try:
                real = path.resolve(strict=True)
                real_rel = PurePosixPath(real.relative_to(root).as_posix())  # symlink escape -> ValueError
                st = os.lstat(real)
            except (OSError, ValueError, RuntimeError):
                continue
            if not stat_mod.S_ISREG(st.st_mode) or st.st_size > max_bytes:
                continue
            entry = files.setdefault((st.st_dev, st.st_ino), {"paths": set(), "targets": set(), "mtime": st.st_mtime})
            entry["paths"].update((rel, real_rel))
            entry["targets"].add(real_rel)
    out = []
    for ident, entry in files.items():
        lanes = {_admit(rel, cfg, default) for rel in entry["paths"]}
        if None in lanes:  # any alias or the target itself is hidden, excluded, ignored or not a note
            continue
        rel = min(entry["targets"], key=str)
        lane = lanes.pop() if len(lanes) == 1 else base.STRICT_LANE
        out.append({"path": root / rel, "rel": str(rel), "mtime": entry["mtime"], "ident": ident,
                    "folder": _folder(rel), "lane": lane, "title": rel.stem})
    return out


_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0) | getattr(os, "O_BINARY", 0)


def _read(c: dict, max_bytes: int):
    """Body text of the scanned file, None when unreadable, or False when the target changed since the scan."""
    try:
        fd = win_io.open_file(c["path"], _OPEN_FLAGS)   # adds O_NOFOLLOW on POSIX
    except OSError as exc:
        return False if exc.errno in (errno.ELOOP, errno.EMLINK) else None
    try:
        st = os.fstat(fd)
        if not stat_mod.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) != c["ident"]:
            os.close(fd)
            return False
        with os.fdopen(fd, "r", encoding="utf-8", errors="replace") as fh:  # read-only
            return notes.strip_markdown(fh.read(max_bytes + 1))
    except OSError:
        return None


def collect(cfg: dict, now: datetime, **_) -> base.Result:
    def body() -> base.Result:
        base.admit(cfg)
        vault = cfg.get("vault")
        try:
            root = Path(str(vault)).expanduser().resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise base.CollectorError("vault_unavailable") from exc
        if not root.is_dir():
            raise base.CollectorError("vault_unavailable")
        default = cfg.get("unmapped_lane", base.STRICT_LANE)
        cands = _candidates(root, cfg, default)
        fetched = base.stamp(now)
        state = notes.budget(cfg)
        max_bytes = int(cfg.get("max_file_bytes", 512_000))
        records = []
        for c in notes.select(cands, now, cfg):
            text = _read(c, max_bytes)
            if text is False:  # swapped after classification: never read under the scanned lane
                continue
            records.append(notes.make_record(
                source=SOURCE, kind=KIND, key=c["rel"], lane=c["lane"], title=c["title"], folder=c["folder"] or None,
                modified=datetime.fromtimestamp(c["mtime"], timezone.utc), text=text, budget_state=state, cfg=cfg,
                fetched=fetched))
        records.sort(key=lambda r: r["ref"])
        return base.Result(records, base.coverage(SOURCE, True, None, len(records)))

    return base.guarded(SOURCE, body)
