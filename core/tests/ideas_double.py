"""TEMPORARY contract double for Ruby's routine engine ``ruby/ideas.py`` (addendum ``ruby-controls/v5-ideas``), used
only by the bridge tests until the real engine is integrated. Installed by the tests as ``ruby/ideas.py`` inside a
throwaway copy of the scripts dir; never shipped. It schedules nothing: routines live in one JSON file under the
synthetic workspace. Faithful to the contract: ``view`` is read only, ``preview`` writes nothing, ``commit`` checks
the base revision and the digest (tests are the only writer, so no lock), and every call is appended to a call log
so the tests can prove which entry points ran. ``ideas_double_mode`` in the workspace selects a hostile behaviour."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

CAPS = {"morning-plan": "One short local plan for the day from your calendar and goals, shown here in Ideas.",
        "habit-nudge": "A dated check-in question for a goal habit, shown here in Ideas (no message is sent).",
        "custom": "Your own recurring check-in prompt, shown here in Ideas as written (never run as instructions)."}
DAYS = {"daily": "every day", "weekdays": "every weekday (Mon-Fri)"}


def _state_path(home) -> Path:
    return Path(home) / "workspace" / "ideas_double.json"


def _mode(home) -> str:
    p = Path(home) / "workspace" / "ideas_double_mode"
    return p.read_text().strip() if p.is_file() else ""


def _log(home, entry: str) -> None:
    with open(Path(home) / "workspace" / "ideas_double_calls.log", "a", encoding="utf-8") as fh:
        fh.write(entry + "\n")


def _load(home) -> dict:
    p = _state_path(home)
    return json.loads(p.read_text()) if p.is_file() else {"rev": 0, "next": 1, "routines": []}


def _rev(state) -> str:
    return f"r{state['rev']}"


def _digest(op, base) -> str:
    return hashlib.sha256(json.dumps({"op": op, "base": base}, sort_keys=True).encode()).hexdigest()


def view(home):
    _log(home, "view")
    mode = _mode(home)
    if mode == "raise":
        raise RuntimeError("engine exploded /Users/someone/private")
    if mode == "noisy":
        print("engine chatter on stdout")
        print("engine chatter on stderr", file=sys.stderr)
    if mode == "bad_shape":
        return {"engine": "v1", "revision": 7, "routines": "nope", "capabilities": {}}
    st = _load(home)
    routines = [dict(r) for r in st["routines"]]
    if mode == "secret_result" and routines:
        routines[0]["last_result"] = "token: sk-" + "Zq8" * 12
    if mode == "extra_keys" and routines:
        routines[0]["prompt"] = "run rm -rf"
    return {"engine": "v1", "revision": _rev(st), "routines": routines, "capabilities": dict(CAPS)}


def _schedule(op) -> str:
    days = op["days"]
    when = DAYS.get(days) or f"every {days.split(':', 1)[1].capitalize()}"
    return f"{when} at {op['time']} local time"


def _check(st, op):
    if op["action"] in ("create", "edit") and op["recipe"] not in CAPS:
        return "unsupported_recipe"
    if op["action"] != "create" and not any(r["id"] == op["id"] for r in st["routines"]):
        return "not_found"
    return None


def preview(home, op, base_revision):
    _log(home, f"preview {op['action']}")
    if _mode(home) == "no_effects":
        return {"ok": True, "digest": "d" * 64, "effects": []}
    st = _load(home)
    if base_revision != _rev(st):
        return {"ok": False, "code": "stale_revision"}
    bad = _check(st, op)
    if bad:
        return {"ok": False, "code": bad}
    a = op["action"]
    if a in ("create", "edit"):
        fx = [f"{'Schedule' if a == 'create' else 'Reschedule'} \u201c{op['title']}\u201d {_schedule(op)}.",
              f"Purpose: {CAPS[op['recipe']]}", "Destination: the result stays local and appears here in Ideas."]
    else:
        fx = [f"{a.capitalize()} routine {op['id']}."]
    return {"ok": True, "digest": _digest(op, base_revision), "effects": fx}


def commit(home, op, base_revision, digest):
    _log(home, f"commit {op['action']}")
    st = _load(home)
    if base_revision != _rev(st):
        return {"ok": False, "code": "stale_revision"}
    if digest != _digest(op, base_revision):
        return {"ok": False, "code": "digest_mismatch"}
    bad = _check(st, op)
    if bad:
        return {"ok": False, "code": bad}
    a = op["action"]
    fields = {k: op[k] for k in ("recipe", "title", "description", "time", "days") if k in op}
    if a == "create":
        st["routines"].append({"id": f"rt{st['next']}", **fields, "enabled": True})
        st["next"] += 1
    else:
        for r in st["routines"]:
            if r["id"] == op["id"]:
                if a == "edit":
                    r.update(fields)
                elif a in ("pause", "resume"):
                    r["enabled"] = a == "resume"
        if a == "remove":
            st["routines"] = [r for r in st["routines"] if r["id"] != op["id"]]
    st["rev"] += 1
    _state_path(home).write_text(json.dumps(st))
    return {"ok": True}


def run_once(home, rid, result, at):   # test helper only: what a run would leave behind (local result)
    st = _load(home)
    for r in st["routines"]:
        if r["id"] == rid:
            r["last_result"], r["last_run"] = result, at
    _state_path(home).write_text(json.dumps(st))
