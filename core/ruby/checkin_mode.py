"""Check-in mode: opt-in settings for model-first check-in prose, length, and multi-item context.

``<workspace>/controls/checkin_mode.json``::

    {"schema": "ruby-checkin-mode/v1", "prose_mode": "strict", "max_chars": 320, "multi_item": "off"}

* ``prose_mode``:
  - ``strict`` (default): existing Beta 14 wording guard (sentence-level pressure stripping, schedule-evidence
    clause removal, and generic reminder replacement).
  - ``model_first``: bypasses sentence-stripping and pressure-rewriting for nameable personal items so strong models'
    clear prose (deadlines, safety instructions, context) reaches the user intact. Non-negotiable safety boundaries
    remain always on in code: ``validate.validate`` (privacy/work-lane/pointer_only/local_only/addresses/employee
    names/secrets), ``CLAIM_RE`` (never claim Ruby already acted), ``am_dates.due_conflict``, ``absence_unchecked``,
    action approval gates, cooldowns, caps, and final sender checks.
* ``max_chars``: ``320`` (default), ``600``, or ``800`` characters for a check-in message.
* ``multi_item``: ``off`` (default) or ``on`` (allows mentioning one closely related record listed in
  ``related_refs`` when it materially changes the decision; ``item_ref`` still binds the primary record).

An absent, unreadable, symlinked, or invalid file resolves to the safe defaults: :func:`load` never raises.
Only ``rubyctl checkins ...`` (or Controls) writes the file via :func:`save` (atomic write, link-checked).

Imports nothing that sends, schedules, or calls a model.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

SCHEMA = "ruby-checkin-mode/v1"
DIR, FILE = "controls", "checkin_mode.json"
MAX_BYTES = 4096

PROSE_MODES = ("strict", "model_first")
MAX_CHARS_OPTIONS = (320, 600, 800)
MULTI_ITEM_MODES = ("off", "on")

KEYS = ("prose_mode", "max_chars", "multi_item")
DEFAULTS = {"prose_mode": "strict", "max_chars": 320, "multi_item": "off"}


def path(data) -> Path:
    return Path(data) / DIR / FILE


def _default() -> dict:
    return dict(DEFAULTS)


def valid(key: str, value) -> bool:
    if key == "prose_mode":
        return isinstance(value, str) and value in PROSE_MODES
    if key == "max_chars":
        return type(value) is int and value in MAX_CHARS_OPTIONS
    if key == "multi_item":
        return isinstance(value, str) and value in MULTI_ITEM_MODES
    return False


def is_default(cfg: dict | None) -> bool:
    if not cfg:
        return True
    return (cfg.get("prose_mode", "strict") == "strict"
            and cfg.get("max_chars", 320) == 320
            and cfg.get("multi_item", "off") == "off")


def load(data) -> dict:
    """Return ``{'prose_mode': str, 'max_chars': int, 'multi_item': str}``. Absent or invalid = defaults."""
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
    except Exception:  # noqa: BLE001 — unreadable switch fails closed to strict defaults
        return _default()


def save(data, key: str, value) -> dict:
    """Set one key and preserve the others as :func:`load` reads them. Strict validation; atomic write."""
    if key not in KEYS:
        raise ValueError("checkin_mode_key")
    if not valid(key, value):
        raise ValueError("checkin_mode_value")
    from . import controls  # shared atomic writer with symlink refusal
    state = {**load(data), key: value}
    doc = {"schema": SCHEMA, **state}
    controls._atomic_write(controls._cdir(Path(data), create=True), FILE, doc)
    return load(data)
