"""Shared synthetic fixtures for the mission engine suites (no tests here; synthetic data only, offline)."""
from __future__ import annotations

import copy
import json
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 15, 9, 0, tzinfo=ET)
CORE = Path(__file__).resolve().parents[2]
TITLE_CANARY = "Canary Expo ZQX-7731"
GOAL_CANARY = "goal canary KLM-4402"

BASE_SETTINGS = {
    "schema": "ruby.missions.settings/1",
    "revision": 1,
    "enabled": True,
    "profile": "ruby",
    "environment": "test",
    "lanes": ["personal", "business"],
    "capabilities": {"local_brief": {"mode": "auto"}, "local_drafts": {"mode": "auto"},
                     "deadline_check": {"mode": "auto"}},
    "catalogs": {"cat-local": {"source": "local"}, "cat-pub": {"source": "public"}},
}

OUTPUTS = {
    "conference": {"brief": "# Synthetic Expo brief\n\nAgenda (2026-12-01, https://example.org/agenda).\n",
                   "comparison": "Session A vs Session B: overlap on vendors; pick A.\n",
                   "intro1": "Hello Ada, I enjoyed your synthetic talk.\n",
                   "intro2": "Hello Bo, your synthetic panel matched my goals.\n"},
    "meeting": {"brief": "# Meeting brief\n", "checklist": "# Agenda\n"},
    "deadline": {"brief": "# Deadline brief\n", "checklist": "- [ ] step one\n"},
    "comparison": {"brief": "# Options\n", "comparison": "Option A vs B\n"},
}


def settings(**over) -> dict:
    s = copy.deepcopy(BASE_SETTINGS)
    s.update(over)
    return s


def event(ident: str = "occ-1", *, revision: int = 1, kind: str = "conference", lane: str = "personal",
          hours: float = 24, now: datetime = NOW, title: str = TITLE_CANARY, goals=None,
          catalog_id: str = "cat-local") -> dict:
    return {"id": ident, "revision": revision, "lane": lane, "kind": kind, "title": title,
            "deadline": (now + timedelta(hours=hours)).isoformat(), "goals": list(goals or [GOAL_CANARY]),
            "catalog_id": catalog_id}


class Prep:
    """Injected offline ``prepare``: records calls, returns synthetic outputs, optional hooks."""

    def __init__(self, outputs=None, *, raises=None, hook=None, counter: Path | None = None):
        self.calls = []
        self.outputs = outputs
        self.raises = list(raises or [])
        self.hook = hook
        self.counter = counter

    def __call__(self, ev, *, gate, now):
        assert callable(gate) and now.tzinfo is not None
        self.calls.append(dict(ev))
        if self.counter is not None:
            with open(self.counter, "a", encoding="utf-8") as f:
                f.write(ev["id"] + "\n")
        if self.hook:
            self.hook(ev, gate)
        if self.raises:
            exc = self.raises.pop(0)
            if exc is not None:
                raise exc
        if self.outputs is not None:
            return dict(self.outputs)
        return dict(OUTPUTS[ev["kind"]])


def make_data(tmp_path: Path) -> Path:
    d = tmp_path / "ruby data ü"                  # spaces and non-ASCII in the path on purpose
    d.mkdir(mode=0o700)
    os.chmod(d, 0o700)
    return d


def run(data, s, events, *, now=NOW, gate=lambda: True, prepare=None):
    from ruby.missions import engine
    return engine.run_once(Path(data), s, events, now=now, gate=gate, prepare=prepare or Prep())


def ledger(data) -> sqlite3.Connection:
    conn = sqlite3.connect(str(Path(data) / "missions" / "ledger.db"))
    conn.row_factory = sqlite3.Row
    return conn


def rows(data, sql, args=()):
    conn = ledger(data)
    try:
        return [dict(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


def missions(data):
    return rows(data, "SELECT * FROM missions ORDER BY created_at, id")


def listed(data):
    return rows(data, "SELECT * FROM artifacts WHERE state = 'listed' ORDER BY name")


def ledger_bytes(data) -> bytes:
    root = Path(data) / "missions"
    return b"".join(p.read_bytes() for p in sorted(root.glob("ledger.db*")) if p.is_file())


def all_files(base: Path) -> dict:
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}


def dumps(obj) -> str:
    return json.dumps(obj, sort_keys=True, default=str)
