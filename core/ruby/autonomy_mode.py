"""Scoped execution & opportunity discovery settings (Phase 4) — all off by default.

``<workspace>/controls/autonomy_mode.json``::

    {
      "schema": "ruby-autonomy-mode/v1",
      "drafts": "off",
      "tasks_calendar": "off",
      "browser_legwork": "off",
      "opportunity_scans": "off",
      "scan_categories": ["bills_renewals"],
      "require_risk_review": "on"
    }

* ``drafts``: ``off`` (default) | ``ask`` | ``auto_draft`` (prepares drafts only — never auto-sends external messages).
* ``tasks_calendar``: ``off`` (default) | ``ask`` | ``act_with_undo`` (reversible edits with mandatory undo record).
* ``browser_legwork``: ``off`` (default) | ``read_only`` | ``ask_interactive`` (interactive steps always ask first).
* ``opportunity_scans``: ``off`` (default) | ``on`` (background scanners that investigate before surfacing an offer).
* ``scan_categories``: subset of ``["bills_renewals", "business_leads", "meeting_prep", "price_watch"]``.
* ``require_risk_review``: ``on`` (default) | ``off`` (separate pre-execution risk gate before staging actions).

Fail-closed: absent, symlinked, oversize, or invalid files resolve to ``DEFAULTS`` (all execution capabilities off).
Imports nothing that sends, schedules, or calls a model.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

SCHEMA = "ruby-autonomy-mode/v1"
DIR, FILE = "controls", "autonomy_mode.json"
MAX_BYTES = 4096

DRAFTS_MODES = ("off", "ask", "auto_draft")
TASKS_CAL_MODES = ("off", "ask", "act_with_undo")
BROWSER_MODES = ("off", "read_only", "ask_interactive")
TOGGLES = ("off", "on")
SCAN_CATEGORIES = ("bills_renewals", "price_watch")
_LEGACY_REMOVED_CATS = frozenset({"business_leads", "meeting_prep"})

KEYS = ("drafts", "tasks_calendar", "browser_legwork", "opportunity_scans", "scan_categories", "require_risk_review")
DEFAULTS = {
    "drafts": "off",
    "tasks_calendar": "off",
    "browser_legwork": "off",
    "opportunity_scans": "off",
    "scan_categories": ["bills_renewals"],
    "require_risk_review": "on",
}


def path(data) -> Path:
    return Path(data) / DIR / FILE


def _default() -> dict:
    return {**DEFAULTS, "scan_categories": list(DEFAULTS["scan_categories"])}


def valid(key: str, value) -> bool:
    if key == "drafts":
        return isinstance(value, str) and value in DRAFTS_MODES
    if key == "tasks_calendar":
        return isinstance(value, str) and value in TASKS_CAL_MODES
    if key == "browser_legwork":
        return isinstance(value, str) and value in BROWSER_MODES
    if key in ("opportunity_scans", "require_risk_review"):
        return isinstance(value, str) and value in TOGGLES
    if key == "scan_categories":
        return (isinstance(value, list) and 1 <= len(value) <= len(SCAN_CATEGORIES)
                and all(isinstance(c, str) and c in SCAN_CATEGORIES for c in value)
                and len(set(value)) == len(value))
    return False


def load(data) -> dict:
    """Return validated autonomy_mode dict. Absent or invalid = fail-closed defaults (all capabilities off)."""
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
        disable_scans = False
        for k in KEYS:
            val = doc.get(k, DEFAULTS[k])
            if k == "scan_categories" and isinstance(val, list):
                # Gracefully drop removed legacy categories; if none survive, disable scans (never silently enable another category)
                if all(isinstance(c, str) and (c in SCAN_CATEGORIES or c in _LEGACY_REMOVED_CATS) for c in val):
                    filtered = [c for c in val if c in SCAN_CATEGORIES]
                    if filtered:
                        val = filtered
                    else:
                        val = list(DEFAULTS["scan_categories"])
                        disable_scans = True
            if not valid(k, val):
                return _default()
            out[k] = list(val) if k == "scan_categories" else val
        if disable_scans:
            out["opportunity_scans"] = "off"
        return out
    except Exception:  # noqa: BLE001 — unreadable switch fails closed to off
        return _default()


def save(data, key: str, value) -> dict:
    """Set one key and preserve the others as :func:`load` reads them. Strict validation; atomic write."""
    if key not in KEYS:
        raise ValueError("autonomy_mode_key")
    if not valid(key, value):
        raise ValueError("autonomy_mode_value")
    from . import controls  # shared atomic writer with symlink refusal
    norm = list(value) if key == "scan_categories" else value
    state = {**load(data), key: norm}
    doc = {"schema": SCHEMA, **state}
    controls._atomic_write(controls._cdir(Path(data), create=True), FILE, doc)
    return load(data)
