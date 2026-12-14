"""Shared building blocks for the notes collectors (``notes_obsidian``, ``notes_apple``; spec §4 notes rule).

A note record carries a pointer ``ref`` (``note:<kind>:<sha12 of the vault path / note id>``), its lane, the title
(in memory, clipped) plus ``title_hash``, folder, modification time and the cleaned body — capped per note and per
source snapshot, marked ``untrusted_content``. Body, title and folder live only in the in-memory snapshot for one
tick: ``store.save_snapshot`` drops them, so only the pointer, the title hash and the modification time persist.
WORK-lane notes carry ``pointer_only=true`` (offers derived from them are pointer text only).
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime

from . import base

SOURCES = ("notes_obsidian", "notes_apple")
PERSIST_DROP = ("body", "title", "folder")  # spec §4: note text never persisted; pointer + title hash only

_FRONT = re.compile(r"\A\ufeff?---[ \t]*\r?\n.*?^(?:---|\.\.\.)[ \t]*$\r?\n?", re.S | re.M)
_FENCE = re.compile(r"^[ \t]*(```|~~~)")
_EMBED = re.compile(r"!\[\[[^\]]*\]\]")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_OBS_COMMENT = re.compile(r"%%.*?%%", re.S)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_WIKI_ALIAS = re.compile(r"\[\[[^\]|]*\|([^\]]*)\]\]")
_WIKI = re.compile(r"\[\[([^\]]*)\]\]")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_BARE_URL = re.compile(r"\bhttps?://\S+")


def strip_markdown(text: str) -> str:
    """Front-matter, fenced code (an unclosed fence drops the rest), embeds/images, Obsidian and HTML comments
    removed; wiki/markdown links reduced to their text (no link is ever followed); whitespace collapsed."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _FRONT.sub("", text, count=1)
    kept, fence = [], None
    for line in text.split("\n"):
        m = _FENCE.match(line)
        if fence:
            if m and m.group(1) == fence:
                fence = None
            continue
        if m:
            fence = m.group(1)
            continue
        kept.append(line)
    text = "\n".join(kept)
    text = _HTML_COMMENT.sub(" ", _OBS_COMMENT.sub(" ", text))
    text = _IMAGE.sub(" ", _EMBED.sub(" ", text))
    text = _LINK.sub(r"\1", _WIKI.sub(r"\1", _WIKI_ALIAS.sub(r"\1", text)))
    text = _BARE_URL.sub(" ", text)
    return " ".join(text.split())


def key_hash(value: str) -> str:
    return hashlib.sha256(str(value).encode()).hexdigest()[:12]


def title_hash(title: str) -> str:
    return hashlib.sha256(" ".join((title or "").split()).casefold().encode()).hexdigest()[:12]


def budget(cfg: dict) -> dict:
    return {"left": int(cfg.get("total_chars", 12000))}


def select(items: list, now: datetime, cfg: dict, when=lambda x: x["mtime"]) -> list:
    """Items modified within ``since_h`` plus up to ``recent`` more of the most recent older ones (so a quiet day
    still shows context), newest first, at most ``limit``."""
    since = now.timestamp() - float(cfg.get("since_h", 24)) * 3600
    ordered = sorted(items, key=when, reverse=True)
    window = [x for x in ordered if when(x) >= since]
    older = [x for x in ordered if when(x) < since][: max(0, int(cfg.get("recent", 10)))]
    return (window + older)[: int(cfg.get("limit", 50))]


def make_record(*, source: str, kind: str, key: str, lane: str, title: str, folder: str | None, modified: datetime,
                text: str | None, budget_state: dict, cfg: dict, fetched: str) -> dict:
    body, status, truncated = None, "ok", False
    if budget_state["left"] <= 0:
        status = "budget_exhausted"
    elif text is None:
        status = "unavailable"
    else:
        cap = min(int(cfg.get("per_note_chars", 1500)), budget_state["left"])
        truncated = len(text) > cap
        body = text[:cap]
        budget_state["left"] -= len(body)
    return base.record(lane, source, f"note:{kind}:{key_hash(key)}", fetched, title=base.clip(title, 160),
                       title_hash=title_hash(title), folder=base.clip(folder, 120), modified=base.local_iso(modified),
                       body=body, body_status=status, body_truncated=truncated, pointer_only=lane == "work",
                       untrusted_content=True)


SCAN_KEYS = {"since_h": "scan_since_h", "limit": "scan_limit", "total_chars": "scan_total_chars",
             "timeout_s": "scan_timeout_s"}


def scan_section(ccfg: dict, source: str) -> dict:
    """The section the learned-profile scan reads: the tick section with the scan window and budget swapped in
    (``scan_since_h`` -> ``since_h``, ``scan_limit``, ``scan_total_chars``, ``scan_timeout_s``). Ticks keep
    ``since_h`` and the tick timeout; the caller's config is not changed."""
    sec = dict(ccfg[source])
    for key, skey in SCAN_KEYS.items():
        if skey in sec:
            sec[key] = sec[skey]
    sec.setdefault("timeout_s", float((ccfg.get("timeouts_s") or {}).get(source, 20)))
    return sec


def memory_records(ccfg: dict | None, now: datetime) -> list[dict]:
    """Note records for the learned-profile memory pass (``scan.json memory.notes``): both enabled notes
    sources over the scan window (:func:`scan_section`), each contained (a failure yields no records). Never
    persisted; the caller hashes refs only."""
    from . import config as cconfig, notes_apple, notes_obsidian  # local: avoid an import cycle
    if not ccfg:
        return []
    out: list[dict] = []
    for source, mod in (("notes_obsidian", notes_obsidian), ("notes_apple", notes_apple)):
        if cconfig.enabled(ccfg, source):
            sec = scan_section(ccfg, source)
            out += base.guarded(source, lambda: mod.collect(sec, now)).records
    return out
