#!/usr/bin/env python3
"""Ruby handling markers (tick focus): the narrow interface Ruby's chat agent uses when the user says he is doing,
has done, or is postponing a task. Installed beside ``ruby_tick.py`` in the Ruby profile's scripts dir.

    python3 ruby_handling.py mark (--ref <item_ref> | --todoist <task id>) [--state doing|done|later]
                                  [--until HH:MM|+2h|<ISO with offset>] [--note "..."]
    python3 ruby_handling.py list
    python3 ruby_handling.py clear (--ref <item_ref> | --todoist <task id> | --all)

One JSON object on stdout; refusals are ``{"ok": false, "code": <fixed code>}`` with exit 0 (exit 2 on usage).
The store is always this profile's own ``workspace/ruby.db`` (the scripts dir's parent; ``RUBY_DATA`` for tests),
and it must already exist at the current schema: this entry never creates or migrates Ruby's store. A marker only
suppresses Ruby's nudges about the item until ``until`` (default: the end of today's hours); it never changes
Todoist, never sends anything, and never lifts STOP / HOLD / hours / caps.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ruby import controls, handling, store  # noqa: E402
from ruby import hours as H  # noqa: E402


def _now() -> datetime:
    raw = os.environ.get("RUBY_NOW")
    if raw:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            raise ValueError("RUBY_NOW must carry a UTC offset")
        return dt
    return datetime.now(timezone.utc)


def _data() -> Path:
    env = os.environ.get("RUBY_DATA")
    return Path(env) if env else Path(__file__).resolve().parent.parent / "workspace"


def _out(doc: dict, code: int = 0) -> int:
    sys.stdout.write(json.dumps(doc, sort_keys=True) + "\n")
    return code


def _hours(data: Path, now: datetime) -> dict:
    try:
        h = controls.effective(data, now).hours
        return h or H.legacy_hours()
    except Exception:  # noqa: BLE001 — unreadable settings: the legacy day shape
        return H.legacy_hours()


def _ref(a) -> str:
    return handling.normalize_ref(todoist=a.todoist) if a.todoist else handling.normalize_ref(a.ref)


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # a fixed refusal on stdout, never argparse's text on stderr
        raise SystemExit(2)


def run(argv: list[str]) -> dict:
    ap = _Parser(prog="ruby_handling.py", add_help=False)
    ap.add_argument("cmd", choices=("mark", "list", "clear"))
    ap.add_argument("--ref")
    ap.add_argument("--todoist")
    ap.add_argument("--state", default="doing")
    ap.add_argument("--until")
    ap.add_argument("--note")
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)
    now = _now()
    data = _data()
    if not store.db_path(data).is_file():
        return {"ok": False, "code": "no_store"}
    conn = store.open_existing(data)
    if conn is None:
        return {"ok": False, "code": "store_version"}
    try:
        h = _hours(data, now)
        if a.cmd == "list":
            rows = list(handling.active(conn, now).values())
            return {"ok": True, "markers": rows, "lines": [handling.describe(r, h.get("timezone")) for r in rows]}
        if a.cmd == "clear":
            if a.all:
                return {"ok": True, "cleared": handling.clear(conn, None, now=now, everything=True)}
            if not (a.ref or a.todoist):
                return {"ok": False, "code": "missing_ref"}
            return {"ok": True, "cleared": handling.clear(conn, _ref(a), now=now)}
        if not (a.ref or a.todoist):
            return {"ok": False, "code": "missing_ref"}
        row = handling.mark(conn, _ref(a), now=now, state=a.state, until=a.until, source="chat", note=a.note,
                            hours_doc=h)
        return {"ok": True, "marker": row, "line": handling.describe(row, h.get("timezone"))}
    finally:
        conn.close()


def main(argv: list[str]) -> int:
    try:
        return _out(run(argv))
    except SystemExit:
        return _out({"ok": False, "code": "usage"}, 2)
    except handling.HandlingError as exc:
        return _out({"ok": False, "code": exc.code})
    except Exception as exc:  # noqa: BLE001 — fixed code only, never a trace or a path
        return _out({"ok": False, "code": f"internal:{type(exc).__name__}"})


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
