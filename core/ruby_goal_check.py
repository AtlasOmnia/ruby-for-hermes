#!/usr/bin/env python3
"""Ruby's goal check at entry (``ruby.goal_check``), for the Ruby Controls route POST ``/goals/check``. Installed
beside ``ruby_controls_goals.py`` in the Ruby profile's scripts dir and called only by the plugin's backend, when a
goal is typed or renamed there. Never on a run: no job, tick or overnight stage starts this entry.

    python ruby_goal_check.py check

One JSON object on stdin, ``{"title": ..., "target": "YYYY-MM-DD" (optional), "why": ... (optional)}``, and one on
stdout: ``{"ok": true, "check": null, "outcome": <code>}`` when there is nothing to show (the switch is off, the goal is
clear, the model is busy or offline, or its reply was refused), else ``"check"`` is
``{"verdict": "rewrite", "title": ..., "target": ...}`` or ``{"verdict": "ask", "questions": [one or two]}``.
``outcome`` is a fixed code and never holds goal text. Refusals of the request itself are
``{"ok": false, "code": <fixed code>}`` with exit 0; nothing is printed to stderr.

It is a separate entry because ``ruby_controls_goals.py`` calls no model and answers within the plugin's short time
limit; this one may call Ruby's local model once (her own router, never a cloud route) and has its own limit. It uses
that bridge's profile and path fences and its protected-work tripwire, saves nothing and logs nothing. Off unless
``workspace/controls/goal_help.json`` says ``"check": "on"`` (``rubyctl.py goals help check on``).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ruby_controls_goals as bridge  # noqa: E402 — the fences and the work tripwire; it calls no model itself
from ruby import controls, goal_check  # noqa: E402

MAX_STDIN = 16384
FIELDS = ("title", "target", "why")
FIELD_MAX = 2000


def run(cmd: str, payload: dict) -> dict:
    if cmd != "check":
        return {"ok": False, "code": "unknown_command"}
    home = os.environ.get("HERMES_HOME")
    if not home:
        return {"ok": False, "code": "no_workspace"}
    home = Path(home)
    data = home / "workspace"
    if controls.profile_of(data) != "ruby" or home.parent.name != "profiles":
        return {"ok": False, "code": "wrong_profile"}
    unsafe = {"ok": False, "code": "unsafe_path"}
    if not home.is_absolute() or ".." in home.parts:
        return unsafe
    try:   # the same fences as the bridge's own entry, before anything is read
        for path in (*reversed(home.parents), home, data):
            if not bridge._real_dir(path.lstat()):
                return unsafe
        if not bridge._db_paths_ok(data):
            return unsafe
    except FileNotFoundError:
        return {"ok": False, "code": "no_workspace"}
    except OSError:
        return unsafe
    if set(payload) - set(FIELDS):
        return {"ok": False, "code": "invalid:field"}
    fields = {}
    for k in FIELDS:
        v = payload.get(k)
        if v is not None and (not isinstance(v, str) or len(v) > FIELD_MAX):
            return {"ok": False, "code": "invalid:field", "field": k}
        fields[k] = v
    import ruby_goals
    now = bridge._now()
    try:
        shown, outcome = goal_check.review(
            data, fields, now=now.astimezone(ruby_goals._tz(data, now)),
            work_check=lambda text: bridge._work_check(data, now, text))
    finally:
        bridge._drop_snapshots()
    return {"ok": True, "check": shown, "outcome": outcome}


def _out(doc: dict) -> int:
    sys.stdout.write(json.dumps(doc, sort_keys=True))
    sys.stdout.flush()
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        return _out({"ok": False, "code": "usage"})
    raw = sys.stdin.read(MAX_STDIN + 1)
    if len(raw) > MAX_STDIN:
        return _out({"ok": False, "code": "too_large"})
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return _out({"ok": False, "code": "bad_json"})
    if not isinstance(payload, dict):
        return _out({"ok": False, "code": "bad_json"})
    try:
        return _out(run(argv[1], payload))
    except Exception as exc:  # noqa: BLE001 — fixed code only, never a trace or a path
        return _out({"ok": False, "code": f"internal:{type(exc).__name__}"})


if __name__ == "__main__":
    sys.exit(main(sys.argv))
