"""Obsidian vault collector (spec §4 notes rule): read-only ``.md`` files under a configured vault root.

Selects notes modified within ``since_h`` (default 24) plus up to ``recent`` most-recent, at most ``limit``.
Folder -> lane from ``folders`` (vault-relative folder paths, case-insensitive, longest prefix wins; ``"/"`` maps notes
directly in the vault root only); unmapped folders fall to ``unmapped_lane`` (default the strictest lane). ``exclude`` globs match the
vault-relative POSIX path; hidden folders (``.obsidian``, ``.trash``, …) are always skipped. Symlinks are never
followed out of the vault: directory links are not descended and a file link is read only when its resolved target
is inside the resolved vault root. Files over ``max_file_bytes`` are skipped unread. Bodies are stripped
(``notes.strip_markdown``), capped per note and per snapshot and marked untrusted; nothing is written.
"""
from __future__ import annotations

import fnmatch
import os
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from . import base, notes

SOURCE = "notes_obsidian"
KIND = "obsidian"


def _lane(folder: str, mapping: dict, default: str) -> str:
    folded = {str(k).strip("/").casefold(): v for k, v in (mapping or {}).items()}
    parts = [p for p in folder.split("/") if p]
    if not parts:  # a note at the vault root: only the explicit "/" entry maps it
        return folded.get("", default)
    for i in range(len(parts), 0, -1):
        key = "/".join(parts[:i]).casefold()
        if key in folded:
            return folded[key]
    return default


def _excluded(rel: str, globs) -> bool:
    return any(fnmatch.fnmatchcase(rel, g) or fnmatch.fnmatchcase(rel.casefold(), str(g).casefold())
               for g in globs or ())


def _candidates(root: Path, cfg: dict) -> list[dict]:
    out = []
    max_bytes = int(cfg.get("max_file_bytes", 512_000))
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and not os.path.islink(os.path.join(dirpath, d)))
        for name in filenames:
            if not name.lower().endswith(".md") or name.startswith("."):
                continue
            path = Path(dirpath) / name
            rel = PurePosixPath(path.relative_to(root).as_posix())
            if _excluded(str(rel), cfg.get("exclude")):
                continue
            try:
                real = path.resolve(strict=True)
                real.relative_to(root)  # symlink escape -> ValueError
                st = real.stat()
            except (OSError, ValueError):
                continue
            if not real.is_file() or st.st_size > max_bytes:
                continue
            out.append({"path": real, "rel": str(rel), "mtime": st.st_mtime})
    return out


def collect(cfg: dict, now: datetime, **_) -> base.Result:
    def body() -> base.Result:
        vault = cfg.get("vault")
        try:
            root = Path(str(vault)).expanduser().resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise base.CollectorError("vault_unavailable") from exc
        if not root.is_dir():
            raise base.CollectorError("vault_unavailable")
        default = cfg.get("unmapped_lane", base.STRICT_LANE)
        cands = []
        for c in _candidates(root, cfg):
            rel = PurePosixPath(c["rel"])
            folder = str(rel.parent) if str(rel.parent) != "." else ""
            lane = _lane(folder, cfg.get("folders", {}), default)
            if lane != base.IGNORE:
                cands.append({**c, "folder": folder, "lane": lane, "title": rel.stem})
        fetched = base.stamp(now)
        state = notes.budget(cfg)
        records = []
        for c in notes.select(cands, now, cfg):
            folder, lane = c["folder"], c["lane"]
            try:
                with open(c["path"], "r", encoding="utf-8", errors="replace") as fh:  # read-only
                    raw = fh.read(int(cfg.get("max_file_bytes", 512_000)) + 1)
                text = notes.strip_markdown(raw)
            except OSError:
                text = None
            records.append(notes.make_record(
                source=SOURCE, kind=KIND, key=c["rel"], lane=lane, title=c["title"], folder=folder or None,
                modified=datetime.fromtimestamp(c["mtime"], timezone.utc), text=text, budget_state=state, cfg=cfg,
                fetched=fetched))
        records.sort(key=lambda r: r["ref"])
        return base.Result(records, base.coverage(SOURCE, True, None, len(records)))

    return base.guarded(SOURCE, body)
