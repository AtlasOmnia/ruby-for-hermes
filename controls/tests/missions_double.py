"""TEMPORARY contract double for Ruby's mission command adapter ``core/scripts/ruby_mission_control.py`` (frozen W2
dashboard interface), used only by the Controls bridge tests until the runtime's real adapter is integrated. The
tests install it as ``scripts/ruby_mission_control.py`` in a synthetic core checkout, never in a real one; it is
never shipped.

Faithful to the frozen CLI: ``python ruby_mission_control.py --data-dir ABS``, ONE JSON object ``{"op", "payload"}``
on stdin, ONE JSON object on stdout, exit 0 on success and 1 on denial. Its state is one JSON file in the data dir
(missing = disabled, as for Ruby: "missing settings mean disabled"). Every mutation checks the revision and bumps it.
Each call is appended to a call log (op, payload, argv, environment keys, cwd) so tests can prove what ran.
``missions_double_mode`` in the data dir selects a hostile behaviour."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

CAPS = ("local_brief", "local_drafts", "deadline_check", "public_research")
MODES = ("off", "ask", "auto")
LABELS = ("useful", "not_useful", "too_late", "incorrect")
TERMINAL = ("cancelled", "expired", "failed", "superseded", "undone")
SHAPES = {"summary": (), "configure": ("revision", "enabled", "capabilities"), "cancel": ("revision", "id"),
          "undo": ("revision", "id"), "feedback": ("revision", "id", "label"),
          "decide": ("revision", "id", "accept"), "reset": ("revision",)}


def _out(doc: dict, rc: int = 0) -> int:
    sys.stdout.write(json.dumps(doc))
    return rc


def _deny(code: str) -> int:
    return _out({"ok": False, "code": code}, 1)


def _default() -> dict:
    return {"revision": 0, "enabled": False, "capabilities": {k: "off" for k in CAPS}, "missions": [],
            "proposals": [], "feedback": {}, "decided": {}, "disclosure": False}


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] != "--data-dir" or not os.path.isabs(sys.argv[2]):
        return _deny("usage")
    data = Path(sys.argv[2])
    raw = sys.stdin.read()
    with open(data / "missions_double_calls.log", "a", encoding="utf-8") as fh:
        try:
            req = json.loads(raw)
        except ValueError:
            req = None
        fh.write(json.dumps({"req": req, "argv": sys.argv[1:], "env": sorted(os.environ),
                             "cwd": os.getcwd(), "file": os.path.abspath(__file__)}) + "\n")
    mode_file = data / "missions_double_mode"
    mode = mode_file.read_text().strip() if mode_file.is_file() else ""
    if not isinstance(req, dict) or set(req) != {"op", "payload"} or not isinstance(req["payload"], dict):
        return _deny("bad_request")
    op, p = req["op"], req["payload"]
    if op not in SHAPES or set(p) != set(SHAPES[op]):
        return _deny("bad_request")
    if mode == "crash":
        sys.stderr.write("Traceback: /Users/someone/private/path\n")
        return 2
    if mode == "slow":
        time.sleep(5)
    if mode == "bad_json":
        sys.stdout.write("not json /Users/someone/private")
        return 0
    if mode == "huge":
        sys.stdout.write(json.dumps({"ok": True, "pad": "x" * 300000}))
        return 0
    if mode == "text_code":
        return _out({"ok": False, "code": "Could not read /Users/someone/Conference notes.md"}, 1)
    path = data / "missions_double.json"
    st = json.loads(path.read_text()) if path.is_file() else _default()

    if op == "summary":
        doc = {"ok": True, "revision": st["revision"], "enabled": st["enabled"], "capabilities": st["capabilities"],
               "missions": [{k: m[k] for k in ("id", "state", "kind", "reason") if k in m} for m in st["missions"]],
               "proposals": [{"id": q["id"], "kind": q["kind"]} for q in st["proposals"]]}
        if mode == "leak":
            doc["title"] = "SECRET-TITLE Acme Expo with Dana"
            doc["artifact_path"] = "/Users/someone/ruby/workspace/missions/artifacts/brief.md"
            for m in doc["missions"]:
                m.update(title="SECRET-TITLE Acme Expo", text="SECRET-TEXT draft intro", path="/Users/someone/x",
                         state="teleporting" if m["state"] == "ready" else m["state"])
            for q in doc["proposals"]:
                q["evidence"] = "SECRET-TEXT feedback note"
        elif mode == "bad_caps":
            doc["capabilities"] = {**st["capabilities"], "send": "auto"}
        elif mode == "bad_mode":
            doc["capabilities"] = {**st["capabilities"], "local_brief": "always"}
        elif mode == "bad_id":
            doc["missions"] = [{"id": "Acme Expo / Dana", "state": "ready", "kind": "conference"}]
        elif mode == "dup_id":
            doc["missions"] = [{"id": "m-1", "state": "ready", "kind": "conference"}] * 2
        elif mode == "bool_revision":
            doc["revision"] = True
        elif mode == "not_ok":
            doc = {"ok": False, "code": "ledger_error"}
        elif mode.startswith("gate_"):   # Ruby's own gate report (a proposed summary field): gate_<code> / gate_open
            doc["gate"] = None if mode == "gate_open" else ("Stopped at /Users/x" if mode == "gate_text"
                                                            else mode[len("gate_"):])
        elif mode in ("pending", "pending_false", "pending_bad"):   # W4 optional ``revocations_pending``
            doc["revocations_pending"] = {"pending": True, "pending_false": False}.get(mode, "maybe")
        return _out(doc)

    if p["revision"] != st["revision"]:
        return _deny("stale_revision")
    if op == "configure":
        caps = p["capabilities"]
        if type(p["enabled"]) is not bool or not isinstance(caps, dict) or set(caps) != set(CAPS) \
                or not all(caps[k] in MODES for k in CAPS):
            return _deny("bad_request")
        if caps["public_research"] == "auto" and not st["disclosure"]:
            return _deny("disclosure_required")
        st["enabled"], st["capabilities"] = p["enabled"], dict(caps)
    elif op == "reset":
        st["feedback"], st["decided"] = {}, {}
    elif op == "decide":
        q = next((x for x in st["proposals"] if x["id"] == p["id"]), None)
        if q is None or type(p["accept"]) is not bool:
            return _deny("not_found")
        st["proposals"].remove(q)
        st["decided"][q["id"]] = p["accept"]
    else:
        m = next((x for x in st["missions"] if x["id"] == p["id"]), None)
        if m is None:
            return _deny("not_found")
        if op == "cancel":
            if m["state"] in TERMINAL or m["state"] == "complete":
                return _deny("not_cancellable")
            m["state"] = "cancelled"
        elif op == "undo":
            if m["state"] != "complete":
                return _deny("not_undoable")
            m["state"] = "undone"
        elif op == "feedback":
            if m["state"] != "complete" or p["label"] not in LABELS:
                return _deny("not_complete")
            st["feedback"][m["id"]] = p["label"]
    st["revision"] += 1
    path.write_text(json.dumps(st))
    if mode in ("pending", "pending_odd"):   # the op's reply: done locally, Hands withdrawal not yet confirmed
        return _out({"ok": True, "revocations_pending": True if mode == "pending" else "maybe"})
    return _out({"ok": True})


if __name__ == "__main__":
    sys.exit(main())
