"""Adaptive goals & living routines settings (Phase 3) — all off by default.

``<workspace>/controls/adaptive_goals.json``::

    {
      "schema": "ruby-adaptive-goals/v1",
      "mode": "off",
      "max_exception_days": 7,
      "allow_difficulty_step_down": "on",
      "spawn_prep_work": "off"
    }

* ``mode``:
  - ``off`` (default): static goals and routines (Beta 14 behavior).
  - ``suggest``: detects overload/slippage and proposes bounded temporary schedule exceptions + lighter restart
    steps for approval; never changes a routine without your yes.
  - ``auto_adjust_temp``: automatically applies bounded temporary exceptions (up to ``max_exception_days``) with
    full undo, while preserving the base routine for the following week.
* ``max_exception_days``: integer ``1..14`` (default ``7``) hard upper bound on temporary exception duration.
* ``allow_difficulty_step_down``: ``"on"`` (default) or ``"off"`` — allow lighter restart steps when a goal slips.
* ``spawn_prep_work``: ``"off"`` (default) or ``"on"`` — allow active goals to queue Phase 2 read-only research jobs.

Fail-closed: absent, symlinked, oversize, or invalid files resolve to ``DEFAULTS`` (``mode: "off"``).
Imports nothing that sends, schedules, or calls a model.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

SCHEMA = "ruby-adaptive-goals/v1"
DIR, FILE = "controls", "adaptive_goals.json"
MAX_BYTES = 4096

MODES = ("off", "suggest", "auto_adjust_temp")
TOGGLES = ("off", "on")
MIN_DAYS, MAX_DAYS = 1, 14

KEYS = ("mode", "max_exception_days", "allow_difficulty_step_down", "spawn_prep_work")
DEFAULTS = {
    "mode": "off",
    "max_exception_days": 7,
    "allow_difficulty_step_down": "on",
    "spawn_prep_work": "off",
}


def path(data) -> Path:
    return Path(data) / DIR / FILE


def _default() -> dict:
    return dict(DEFAULTS)


def valid(key: str, value) -> bool:
    if key == "mode":
        return isinstance(value, str) and value in MODES
    if key == "max_exception_days":
        return type(value) is int and MIN_DAYS <= value <= MAX_DAYS
    if key in ("allow_difficulty_step_down", "spawn_prep_work"):
        return isinstance(value, str) and value in TOGGLES
    return False


def load(data) -> dict:
    """Return validated adaptive_goals dict. Absent or invalid = fail-closed defaults (mode='off')."""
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
            out[k] = val
        return out
    except Exception:  # noqa: BLE001 — unreadable switch fails closed to off
        return _default()


def save(data, key: str, value) -> dict:
    """Set one key and preserve the others as :func:`load` reads them. Strict validation; atomic write."""
    if key not in KEYS:
        raise ValueError("adaptive_goals_key")
    if not valid(key, value):
        raise ValueError("adaptive_goals_value")
    from . import controls  # shared atomic writer with symlink refusal
    state = {**load(data), key: value}
    doc = {"schema": SCHEMA, **state}
    controls._atomic_write(controls._cdir(Path(data), create=True), FILE, doc)
    return load(data)
