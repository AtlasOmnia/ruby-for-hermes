"""Autonomous background research settings (Phase 2) — all off by default.

``<workspace>/controls/research_mode.json``::

    {
      "schema": "ruby-research-mode/v1",
      "mode": "off",
      "sources": ["web"],
      "daily_runs": 3,
      "max_budget_usd": 1.0,
      "auto_deliver": "off"
    }

* ``mode``:
  - ``off`` (default): no autonomous background research runs (Beta 14 manual copy-paste briefs only).
  - ``offer_only``: Ruby prepares legwork offers and waits for your yes; on yes, the bounded research worker runs
    automatically and writes ``result.csv`` + ``report.md`` without manual copy-paste.
  - ``auto_prepare``: Ruby may automatically research eligible goals/topics overnight within ``daily_runs`` and
    ``max_budget_usd`` caps and present finished deliverables.
* ``sources``: read-only allowlist subset of ``["web", "local_docs", "mail"]`` (default ``["web"]``).
* ``daily_runs``: integer ``1..10`` (default ``3``) maximum research jobs per local day.
* ``max_budget_usd``: float ``0.25..10.0`` (default ``1.0``) maximum daily estimated spend.
* ``auto_deliver``: ``"off"`` (default — results appear in Ruby Controls) or ``"on"`` (send a short notice when done).

Fail-closed: absent, symlinked, oversize, or invalid files always resolve to ``DEFAULTS`` (``mode: "off"``).
Imports nothing that sends, schedules, or calls a model.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

SCHEMA = "ruby-research-mode/v1"
DIR, FILE = "controls", "research_mode.json"
MAX_BYTES = 4096

MODES = ("off", "offer_only", "auto_prepare")
ALLOWED_SOURCES = ("web", "local_docs", "mail")
AUTO_DELIVER_MODES = ("off", "on")
MIN_DAILY_RUNS, MAX_DAILY_RUNS = 1, 10
MIN_BUDGET_USD, MAX_BUDGET_USD = 0.25, 10.0

KEYS = ("mode", "sources", "daily_runs", "max_budget_usd", "auto_deliver")
DEFAULTS = {
    "mode": "off",
    "sources": ["web"],
    "daily_runs": 3,
    "max_budget_usd": 1.0,
    "auto_deliver": "off",
}


def path(data) -> Path:
    return Path(data) / DIR / FILE


def _default() -> dict:
    return {**DEFAULTS, "sources": list(DEFAULTS["sources"])}


def valid(key: str, value) -> bool:
    if key == "mode":
        return isinstance(value, str) and value in MODES
    if key == "sources":
        return (isinstance(value, list) and len(value) >= 1 and len(value) <= len(ALLOWED_SOURCES)
                and all(isinstance(s, str) and s in ALLOWED_SOURCES for s in value)
                and len(set(value)) == len(value))
    if key == "daily_runs":
        return type(value) is int and MIN_DAILY_RUNS <= value <= MAX_DAILY_RUNS
    if key == "max_budget_usd":
        return (isinstance(value, (int, float)) and type(value) is not bool
                and MIN_BUDGET_USD <= float(value) <= MAX_BUDGET_USD)
    if key == "auto_deliver":
        return isinstance(value, str) and value in AUTO_DELIVER_MODES
    return False


def load(data) -> dict:
    """Return validated research_mode dict. Absent or invalid = fail-closed defaults (mode='off')."""
    if data is None:
        return _default()
    try:
        p = path(data)
        st = os.lstat(p)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or os.path.islink(p.parent) \
                or st.st_size > MAX_BYTES:
            return _default()
        doc = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or set(doc) - {"schema", *KEYS}:
            return _default()
        out = {}
        for k in KEYS:
            val = doc.get(k, DEFAULTS[k])
            if not valid(k, val):
                return _default()
            out[k] = round(float(val), 2) if k == "max_budget_usd" else (list(val) if k == "sources" else val)
        return out
    except Exception:  # noqa: BLE001 — unreadable switch fails closed to off
        return _default()


def save(data, key: str, value) -> dict:
    """Set one key and preserve the others as :func:`load` reads them. Strict validation; atomic write."""
    if key not in KEYS:
        raise ValueError("research_mode_key")
    if not valid(key, value):
        raise ValueError("research_mode_value")
    from . import controls  # shared atomic writer with symlink refusal
    norm = round(float(value), 2) if key == "max_budget_usd" else (list(value) if key == "sources" else value)
    state = {**load(data), key: norm}
    doc = {"schema": SCHEMA, **state}
    controls._atomic_write(controls._cdir(Path(data), create=True), FILE, doc)
    return load(data)
