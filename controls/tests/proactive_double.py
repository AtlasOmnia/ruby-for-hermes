"""Test-only double of Ruby's mission command adapter ``scripts/ruby_mission_control.py`` for the personal-brief
approval ops (``proactive_state`` / ``proactive_review`` / ``proactive_apply``). The tests install it as the pinned
adapter of a synthetic core checkout, never in a real one; it is never shipped.

Faithful to the frozen CLI: ``python ruby_mission_control.py --data-dir ABS``, ONE JSON object ``{"op", "payload"}`` on
stdin, ONE JSON object on stdout, exit 0 on success and 1 on denial. Its state is one JSON file in the data dir
(missing = a new user: no Missions setup, proactive off). ``proactive_review`` binds enable to the full state and
disable to the grant; ``proactive_apply`` refuses a stamp that no longer matches, and acknowledgements that are not exactly
the ones the state requires. Each call is appended to a call log so tests can prove what ran.
``proactive_double_mode`` in the data dir selects a hostile or old behaviour."""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

SHAPES = {"proactive_state": (), "proactive_review": ("action",),
          "proactive_apply": ("action", "stamp", "ack_missions", "ack_stop")}


def _out(doc: dict, rc: int = 0) -> int:
    sys.stdout.write(json.dumps(doc))
    return rc


def _deny(code: str) -> int:
    return _out({"ok": False, "code": code}, 1)


def _default() -> dict:
    return {"state": "off", "setup_required": True, "enable_required": True, "stop_at": None, "expires_at": None,
            "reason": None, "hold": False}


def _view(st: dict) -> dict:
    on = st["state"] == "on"
    cleanup = st["state"] == "off" and bool(st.get("previews"))
    return {"ok": True, "state": st["state"], "setup_required": st["setup_required"],
            "enable_required": st["enable_required"], "stop_at": st["stop_at"], "expires_at": st["expires_at"],
            "can_enable": not on and not st["hold"] and st["state"] != "invalid",
            "can_disable": not st.get("blocked") and (on or cleanup or st["state"] in ("expired", "stopped")),
            "reason": st["reason"]}


def _stamp(st: dict, action: str) -> str:
    if action == "disable":
        st = {"grant": st.get("grant"), "expires_at": st["expires_at"], "cleanup": st["state"] == "off"}
    return hashlib.sha256(json.dumps({"st": st, "a": action}, sort_keys=True).encode()).hexdigest()


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] != "--data-dir" or not os.path.isabs(sys.argv[2]):
        return _deny("usage")
    data = Path(sys.argv[2])
    raw = sys.stdin.read()
    try:
        req = json.loads(raw)
    except ValueError:
        req = None
    with open(data / "proactive_double_calls.log", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"req": req, "argv": sys.argv[1:], "env": sorted(os.environ), "cwd": os.getcwd()}) + "\n")
    mode_file = data / "proactive_double_mode"
    mode = mode_file.read_text().strip() if mode_file.is_file() else ""
    if not isinstance(req, dict) or set(req) != {"op", "payload"} or not isinstance(req["payload"], dict):
        return _deny("bad_request")
    op, p = req["op"], req["payload"]
    if mode == "old_core" or op not in SHAPES:   # a core without the proactive ops (service.command's answer)
        return _deny("unknown_op")
    if set(p) != set(SHAPES[op]):
        return _deny("bad_payload")
    if mode == "crash":
        sys.stderr.write("Traceback: /Users/someone/private/path\n")
        return 2
    path = data / "proactive_double.json"
    st = json.loads(path.read_text()) if path.is_file() else _default()
    view = _view(st)

    honest = dict(view)
    if mode == "leak":   # hostile state views: the same for proactive_state and proactive_review
        view.update(title="SECRET-TITLE dinner with Dana", path="/Users/someone/brief.md")
    elif mode == "bad_state":
        view["state"] = "teleporting"
    elif mode == "missing_key":
        view.pop("reason")
    elif mode == "bad_ts":
        view["stop_at"] = "yesterday at noon"
    elif mode == "bool_as_int":
        view["can_enable"] = 1
    elif mode == "text_reason":
        view["reason"] = "STOP at /Users/someone"

    if op == "proactive_state":
        if mode == "flip_after_review" and (data / "reviewed").exists():
            view["expires_at"] = "2027-01-09T10:00:00+00:00"
        return _out(view)

    action = p["action"]
    if action not in ("enable", "disable"):
        return _deny("bad_action")
    if op == "proactive_review":
        if action == "enable" and not honest["can_enable"]:
            return _deny("cannot_enable")
        if action == "disable" and not honest["can_disable"]:
            return _deny("cannot_disable")
        fx = []
        if action == "enable":
            if st["setup_required"]:
                fx.append("First-time personal setup: Missions are set up for personal meeting briefs only.")
            if st["enable_required"]:
                fx.append("Missions are turned on. Existing modes stay as they are.")
            if st["stop_at"]:
                fx.append(f"A STOP is on record from {st['stop_at']}. Your approval resumes Missions from now; "
                          "the STOP itself stays on record.")
            fx.append("Personal meeting briefs for 7 days: 72 hours ahead, 3 previews a day, 12 local model calls "
                      "per run, no web, nothing sent or booked.")
        else:
            fx.append("Personal meeting briefs stop and their local previews are deleted. Missions stay on.")
        doc = {**view, "stamp": _stamp(st, action), "effects": fx}
        (data / "reviewed").write_text("1")
        if mode == "leak_review":
            doc["consent_path"] = "/Users/someone/consent.json"
        elif mode == "bad_stamp":
            doc["stamp"] = "ABC"
        elif mode == "no_effects":
            doc["effects"] = []
        elif mode == "ctl_effects":
            doc["effects"] = ["line one\nline two"]
        elif mode == "review_says_cannot":
            doc["can_enable"] = doc["can_disable"] = False
        return _out(doc)

    # proactive_apply
    if p["stamp"] != _stamp(st, action):
        return _deny("stale_stamp")
    need_m = action == "enable" and (st["setup_required"] or st["enable_required"])
    need_s = action == "enable" and st["stop_at"] is not None
    if p["ack_missions"] is not need_m or p["ack_stop"] is not need_s:
        return _deny("ack_required")
    if mode == "apply_fails":
        return _deny("grant_unavailable")
    if mode != "apply_noop":
        if action == "enable":
            st.update(state="on", setup_required=False, enable_required=False,
                      expires_at="2027-01-08T10:00:00+00:00", reason=None)
        else:
            st.update(state="off", expires_at=None, reason="disabled")
            if mode != "cleanup_pending":
                st.pop("previews", None)
        path.write_text(json.dumps(st))
        if action == "disable" and mode == "cleanup_pending":
            return _deny("partial_disable:cleanup_pending")
    if mode == "apply_bad_reply":
        return _out({"ok": True, "state": "on"})
    return _out(_view(st))


if __name__ == "__main__":
    sys.exit(main())
