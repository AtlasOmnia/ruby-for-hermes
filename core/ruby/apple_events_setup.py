"""``rubyctl.py apple status | setup [calendar] [reminders] [--ask]`` (issue #39): the built-in Apple reader.

``status`` reads settings and the newest tick's coverage (read-only store open) and says, for Calendar and Reminders,
which reader is set, whether it is on, and what the last scheduled check got; a missing permission comes with where to
turn it on. ``setup`` without ``--ask`` only explains; with ``--ask`` it asks macOS once (``apple_events.request_access``)
and reports the answer. Nothing here reads an event or reminder, and nothing writes Ruby's settings.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

from .collectors import apple_events, config

SOURCES = ("calendar", "reminders")
EXPLAIN = ("Ruby asks macOS for access once. macOS shows the question for osascript, the Apple program Hermes runs "
           "its background checks under, so the answer also covers Ruby's scheduled checks. Ruby only reads; it never "
           "changes an event or reminder.")


def _last_check(data: Path) -> dict:
    db = data / "ruby.db"
    if not db.is_file():
        return {}
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        try:
            row = conn.execute("SELECT coverage FROM ticks WHERE coverage IS NOT NULL "
                               "ORDER BY started_at DESC LIMIT 1").fetchone()
        finally:
            conn.close()
        sources = json.loads(row[0]).get("sources") if row else None
    except (sqlite3.Error, ValueError, TypeError, AttributeError):
        return {}
    out = {}
    for c in sources if isinstance(sources, list) else []:
        if isinstance(c, dict) and c.get("source") in SOURCES:
            out[c["source"]] = "ok" if c.get("ok") and not c.get("error") else str(c.get("error") or "failed")[:40]
    return out


def status(data: Path) -> dict:
    try:
        cfg = config.load(Path(data))
    except config.ConfigError:
        return {"settings": "invalid", "help": ["Check collectors.json; Ruby cannot read it."]}
    reader = (cfg or {}).get("apple_reader", "almanac")
    last = _last_check(Path(data))
    rows, help_lines = {}, []
    for s in SOURCES:
        on = cfg is not None and config.enabled(cfg, s) and cfg[s].get("provider") != "hermes"
        rows[s] = {"enabled": on, "last_check": last.get(s)}
        if on and last.get(s) == "no_access":
            help_lines.append(f"The last scheduled check could not read {s}: macOS has not allowed it. "
                              + (apple_events.help_text(s) if reader == apple_events.READER
                                 else "Open Almanac on the Mac and allow access."))
    return {"reader": reader, "sources": rows, "help": help_lines}


def setup(sources, ask: bool, *, request=apple_events.request_access) -> dict:
    names = [s for s in SOURCES if s in sources] or list(SOURCES)
    if sys.platform != "darwin":
        return {"result": "unsupported", "help": ["The built-in reader runs on a Mac only."]}
    if not ask:
        return {"result": "preview", "sources": names, "explain": EXPLAIN,
                "next": "rubyctl.py apple setup " + " ".join(names) + " --ask"}
    states = request(names)
    help_lines = []
    for s in names:
        state = states.get(s, "unknown")
        if state in ("denied", "restricted", "add_only"):
            help_lines.append(f"{s}: macOS did not allow full access ({state}). " + apple_events.help_text(s))
        elif state != "allowed":
            help_lines.append(f"{s}: Ruby could not get an answer from macOS. Try again while logged in to the Mac.")
    return {"result": "asked", "access": {s: states.get(s, "unknown") for s in names}, "help": help_lines}
