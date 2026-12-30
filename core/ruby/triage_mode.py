"""Opt-in GLiDE 9B local triage tier settings — off by default.

``<workspace>/controls/triage_mode.json``::

    {
      "schema": "ruby-triage-mode/v1",
      "mode": "off",
      "threshold": 0.2,
      "endpoint": "127.0.0.1:31825",
      "fail_open": "on"
    }

* ``mode``:
  - ``off`` (default): existing Ruby check-in path; no triage worker is contacted.
  - ``glide9_triage``: calls the local GLiDE 9B (8-bit) decision worker first (~230 ms on RTX 5070 Ti); if
    ``p_escalate < threshold``, short-circuits to silent without calling the main/cloud model.
* ``threshold``: float ``0.05..0.80`` (default ``0.20``, benchmarked sweet spot: 18/20 accuracy, 0 unwanted sends).
* ``endpoint``: ``host:port`` for the local/LAN GLiDE 9B worker (default ``127.0.0.1:31825``).
* ``fail_open``: ``on`` (default — if the GLiDE worker is unavailable, fall through to the main judge so urgent
  items are never missed) or ``off``.

Fail-closed: absent, symlinked, oversize, or invalid files resolve to ``DEFAULTS`` (``mode: "off"``).
Imports nothing that sends, schedules, or calls a model.
"""
from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path

SCHEMA = "ruby-triage-mode/v1"
DIR, FILE = "controls", "triage_mode.json"
MAX_BYTES = 4096

MODES = ("off", "glide9_triage")
TOGGLES = ("off", "on")
MIN_THRESH, MAX_THRESH = 0.05, 0.80
_ENDPOINT_RE = re.compile(r"^(?:localhost|127\.0\.0\.1|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}):(\d{2,5})$")

KEYS = ("mode", "threshold", "endpoint", "fail_open")
DEFAULTS = {
    "mode": "off",
    "threshold": 0.20,
    "endpoint": "127.0.0.1:31825",
    "fail_open": "on",
}


def path(data) -> Path:
    return Path(data) / DIR / FILE


def _default() -> dict:
    return dict(DEFAULTS)


def valid(key: str, value) -> bool:
    if key == "mode":
        return isinstance(value, str) and value in MODES
    if key == "threshold":
        return (isinstance(value, (int, float)) and type(value) is not bool
                and MIN_THRESH <= float(value) <= MAX_THRESH)
    if key == "endpoint":
        if not isinstance(value, str):
            return False
        m = _ENDPOINT_RE.fullmatch(value.strip())
        return bool(m) and 1024 <= int(m.group(1)) <= 65535
    if key == "fail_open":
        return isinstance(value, str) and value in TOGGLES
    return False


def load(data) -> dict:
    """Return validated triage_mode dict. Absent or invalid = fail-closed defaults (mode='off')."""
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
            out[k] = round(float(val), 2) if k == "threshold" else (val.strip() if k == "endpoint" else val)
        return out
    except Exception:  # noqa: BLE001 — unreadable switch fails closed to off
        return _default()


def save(data, key: str, value) -> dict:
    """Set one key and preserve the others as :func:`load` reads them. Strict validation; atomic write."""
    if key not in KEYS:
        raise ValueError("triage_mode_key")
    if not valid(key, value):
        raise ValueError("triage_mode_value")
    from . import controls  # shared atomic writer with symlink refusal
    norm = round(float(value), 2) if key == "threshold" else (value.strip() if key == "endpoint" else value)
    state = {**load(data), key: norm}
    doc = {"schema": SCHEMA, **state}
    controls._atomic_write(controls._cdir(Path(data), create=True), FILE, doc)
    return load(data)
