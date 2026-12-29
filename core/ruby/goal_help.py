"""Goal help: the one settings file of the three optional goal additions, all off by default.

``<workspace>/controls/goal_help.json``::

    {"schema": "ruby-goal-help/v1", "check": "off", "fact": "off", "offers": "off"}

* ``check``: when a goal is typed or renamed in Ruby Controls, Ruby's local model reads it once and may suggest a
  clearer wording or ask up to two questions (``ruby.goal_check``). Never on a run.
* ``fact``: at most one plain fact about a goal on the overnight run.
* ``offers``: an offer of legwork for a goal, which starts nothing without a yes.

An absent, unreadable or invalid file means all three are off: :func:`load` never raises and never reads a link, a
non-regular file or an oversize file as "on". Only ``rubyctl goals help check|fact|offers on|off`` writes the file
(:func:`save`); Ruby Controls shows the state and never sets it.

Imports nothing that sends, schedules or calls a model.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

SCHEMA = "ruby-goal-help/v1"
KEYS = ("check", "fact", "offers")
MODES = ("on", "off")
DIR, FILE = "controls", "goal_help.json"
MAX_BYTES = 4096


def path(data) -> Path:
    return Path(data) / DIR / FILE


def _off() -> dict:
    return {k: False for k in KEYS}


def load(data) -> dict:
    """``{'check': bool, 'fact': bool, 'offers': bool}``. Absent or invalid in any way = all ``False``."""
    try:
        p = path(data)
        st = os.lstat(p)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or os.path.islink(p.parent) \
                or st.st_size > MAX_BYTES:
            return _off()
        doc = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or set(doc) - {"schema", *KEYS} \
                or any(doc.get(k, "off") not in MODES for k in KEYS):
            return _off()
        return {k: doc.get(k, "off") == "on" for k in KEYS}
    except Exception:  # noqa: BLE001 — a switch that cannot be read is off, whatever the reason
        return _off()


def save(data, key: str, on: bool) -> dict:
    """Set one key and keep the other two as :func:`load` reads them (an invalid file is rewritten with the others
    off). Strict: a key that is not one of :data:`KEYS`, or an ``on`` that is not a ``bool``, is a ``ValueError`` and
    nothing is written. Written atomically, like Ruby's other switch files: a private temp file, then
    ``win_io.replace`` (inside ``controls._atomic_write``), so a link in the way is refused (``ControlsError``, a
    ``ValueError``). Returns the new state. Used by ``rubyctl`` only."""
    if key not in KEYS:
        raise ValueError("goal_help_key")
    if not isinstance(on, bool):
        raise ValueError("goal_help_value")
    from . import controls   # the switch files' own atomic writer and its link checks
    state = {**load(data), key: bool(on)}
    doc = {"schema": SCHEMA, **{k: "on" if state[k] else "off" for k in KEYS}}
    controls._atomic_write(controls._cdir(Path(data), create=True), FILE, doc)
    return load(data)
