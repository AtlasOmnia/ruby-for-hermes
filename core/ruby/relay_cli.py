"""#43: the entry the ``ruby_relay`` plugin (in the user's main assistant) runs to reach Ruby.

    HERMES_HOME=<ruby profile> python -B -m ruby.relay_cli <poll|check|confirm|decline|unknown|reply>  # cwd: scripts

One JSON object on stdin and on stdout. The data dir is always ``$HERMES_HOME/workspace`` of the ``ruby`` profile;
the plugin never passes a path. Refusals are ``{"error": <fixed code>}`` (exit 0): the plugin must read the result,
never retry a send because of one. Nothing is printed to stderr. Standard library only.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

MAX_STDIN = 16384


def _now() -> datetime:
    raw = os.environ.get("RUBY_NOW")
    if raw:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            raise ValueError("bad_clock")
        return dt.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def _data() -> Path | None:
    home = os.environ.get("HERMES_HOME")
    if not home or os.environ.get("RUBY_DATA"):
        return None
    data = Path(home) / "workspace"
    if Path(home).name != "ruby" or not data.is_dir() or data.is_symlink():
        return None
    return data


def run(op: str, req: dict) -> dict:
    """``poll`` / ``check`` / ``confirm`` / ``decline`` / ``unknown`` / ``reply``. Every request names the calling
    assistant's own profile; only the one chosen in Ruby Controls is answered (any other gets ``other_profile``, or for
    ``poll`` mode ``other`` with nothing handed over)."""
    from . import relay_assistant
    data = _data()
    if data is None:
        return {"error": "not_ruby"}
    now = _now()
    profile = relay_assistant._check_profile(req.get("profile"))
    if op != "poll" and relay_assistant.owner_profile(data) != profile:
        return {"error": "other_profile"}
    out = _settle(op, req, data, now, profile)
    if op == "decline" and "error" not in out:       # the plugin's own refusal before a send: Controls says why
        relay_assistant.note_refusal(data, reason=req.get("reason"), now=now)
    elif op == "confirm" and "error" not in out:     # delivered again: an earlier refusal is over
        relay_assistant.clear_refusal(data)
    return out


def _settle(op: str, req: dict, data: Path, now: datetime, profile: str) -> dict:
    from . import host_relay, relay_assistant, store
    ids = req.get("message_ids")
    if op == "check":                # the plugin's last question before one send (after its destination proof)
        conn = store.open_existing(data)
        try:
            return relay_assistant.check(conn, data=data, now=now, profile=profile, ref=req.get("ref"))
        finally:
            if conn is not None:
                conn.close()
    if op in ("confirm", "decline", "unknown") and str(req.get("ref", "")).startswith("text:"):
        if op == "confirm":
            return relay_assistant.confirm_text(data, now=now, ref=req.get("ref"), message_ids=ids)
        if op == "unknown":
            return relay_assistant.record_unknown(data, now=now, ref=req.get("ref"), message_ids=ids)
        return relay_assistant.decline_text(data, now=now, ref=req.get("ref"), reason=req.get("reason"))
    if op == "unknown":
        return relay_assistant.record_unknown(data, now=now, ref=req.get("ref"), message_ids=ids)
    conn = store.open_existing(data)
    try:
        if op == "poll":
            return relay_assistant.poll(conn, data=data, now=now, profile=profile)
        if conn is None:
            return {"error": "store_unavailable"}
        if op == "confirm":
            mids = relay_assistant._ids(ids)
            # cleared by ``check`` in time: lateness is judged by that clearance (this plugin only; a HOLD is still
            # judged by the receipt)
            return host_relay.confirm(conn, data=data, now=now, ref=req.get("ref"), message_ids=mids,
                                      evidence="message_id",
                                      cleared_at=relay_assistant.cleared_at(data, req.get("ref")))
        if op == "decline":
            return host_relay.decline(conn, data=data, now=now, ref=req.get("ref"), reason=req.get("reason"))
        if op == "reply":
            return relay_assistant.reply(conn, data=data, now=now, msg=req)
        return {"error": "unknown_command"}
    finally:
        if conn is not None:
            conn.close()

def main(argv: list[str]) -> int:
    def out(doc: dict) -> int:
        sys.stdout.write(json.dumps(doc, sort_keys=True, ensure_ascii=True))
        sys.stdout.flush()
        return 0
    if len(argv) != 2:
        return out({"error": "usage"})
    raw = sys.stdin.read(MAX_STDIN + 1)
    if len(raw) > MAX_STDIN:
        return out({"error": "too_large"})
    try:
        req = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return out({"error": "bad_json"})
    if not isinstance(req, dict):
        return out({"error": "bad_json"})
    from . import host_relay
    try:
        return out(run(argv[1], req))
    except host_relay.RelayError as exc:
        return out({"error": str(exc.args[0]) if exc.args else "refused"})
    except Exception as exc:  # noqa: BLE001 — a fixed code only, never a trace, a path or a text
        return out({"error": f"internal:{type(exc).__name__}"})


if __name__ == "__main__":
    sys.exit(main(sys.argv))
