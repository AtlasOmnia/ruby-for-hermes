#!/usr/bin/env python3
"""Ruby goals (Slice 1): the narrow interface Ruby's chat agent uses for the user's goals. Installed beside
``ruby_handling.py`` in the Ruby profile's scripts dir.

    python3 ruby_goals.py list [--status active|completed|all]
    python3 ruby_goals.py show --goal <slug|id>
    python3 ruby_goals.py create --title "..." --category <health|finance|relationships|career|interests|productivity|other>
                                 [--why "..."] [--target YYYY-MM-DD] [--slug s] [--parent <slug|id>]
                                 [--lane personal|business] [--milestone "title[@YYYY-MM-DD]"]... --provenance told
    python3 ruby_goals.py update --goal G [--title] [--why] [--target] [--category] [--momentum] --provenance told
    python3 ruby_goals.py progress --goal G [--goal G2] --text "..." --provenance told|inferred [--ref R] [--at D]
    python3 ruby_goals.py note --goal G --text "..." --provenance told|inferred      (a dated line in GOAL.md)
    python3 ruby_goals.py milestone-add --goal G --title "..." [--due YYYY-MM-DD] --provenance told
    python3 ruby_goals.py milestone-done --goal G --milestone <id> --provenance told
    python3 ruby_goals.py complete|delete --goal G --provenance told
    (``add`` = create, ``log`` = progress)

One JSON object on stdout; refusals are ``{"ok": false, "code": <fixed code>}`` with exit 0 (exit 2 on usage). The
store is always this profile's own ``workspace/ruby.db`` (the scripts dir's parent; ``RUBY_DATA`` for tests) and must
already exist at the current schema: this entry never creates or migrates Ruby's store. Writes need
``workspace/controls/goals.json`` ``{"schema": "ruby-goals/v1", "mode": "on"}``. Ruby may *infer* progress and notes
(``--provenance inferred``); every goal change, milestone, completion or deletion needs the user's word (``told``).
Nothing here sends, schedules or calls a model. ``import`` (P0 files) is the operator's (``rubyctl goals import``).
``--goal`` takes a slug or an id: all digits always means the id (a slug is never all digits). Send one write at a
time where you can; concurrent writes are serialised on the store's write lock. Runs on the Mac's ``/usr/bin/python3``
(3.9) like ``ruby_handling.py``.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ruby import controls, goals, store  # noqa: E402
from ruby import hours as H  # noqa: E402

ALIASES = {"add": "create", "log": "progress"}
VERBS = ("list", "show", "create", "update", "progress", "note", "milestone-add", "milestone-done", "complete",
         "delete", "import", *ALIASES)
READS = ("list", "show")
STRUCTURAL = ("create", "update", "milestone-add", "milestone-done", "complete", "delete")
TAGGED = ("progress", "note")              # told or inferred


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


def _tz(data: Path, now: datetime) -> ZoneInfo:
    try:
        h = controls.effective(data, now).hours or H.legacy_hours()
    except Exception:  # noqa: BLE001 — unreadable settings: the legacy day shape
        h = H.legacy_hours()
    return ZoneInfo(h["timezone"])


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # a fixed refusal on stdout, never argparse's text on stderr
        raise SystemExit(2)


def _parse(argv: list[str]):
    ap = _Parser(prog="ruby_goals.py", add_help=False, allow_abbrev=False)
    ap.add_argument("cmd", choices=VERBS)
    for opt in ("--title", "--category", "--why", "--target", "--slug", "--parent", "--lane", "--provenance",
                "--text", "--ref", "--at", "--momentum", "--due", "--status"):
        ap.add_argument(opt)
    ap.add_argument("--goal", action="append")
    ap.add_argument("--milestone", action="append")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    a.cmd = ALIASES.get(a.cmd, a.cmd)
    return a


def _one(a) -> str:
    if not a.goal:
        raise goals.GoalError("missing_goal")
    if len(a.goal) != 1:
        raise SystemExit(2)
    return a.goal[0]


def _provenance(a, actor: str) -> str:
    """chat: structural writes need ``told``; progress / note take ``told`` or ``inferred``. The operator (controls)
    is the human, so only ``told``."""
    p = a.provenance
    if actor != "chat":
        if p not in (None, "told"):
            raise goals.GoalError("operator_told_only")
        return "told"
    if p is None:
        raise goals.GoalError("missing_provenance")
    if p not in goals.PROVENANCE:
        raise goals.GoalError("bad_provenance")
    if a.cmd in STRUCTURAL and p != "told":
        raise goals.GoalError("needs_told")
    return p


def run(argv: list[str], *, actor: str = "chat", data: Path | None = None) -> dict:
    a = _parse(argv)
    now = _now()
    data = Path(data) if data is not None else _data()
    if a.cmd == "import" and actor == "chat":
        return {"ok": False, "code": "operator_only"}
    if not store.db_path(data).is_file():
        return {"ok": False, "code": "no_store"}
    conn = store.open_existing(data)
    if conn is None:
        return {"ok": False, "code": "store_version"}
    try:
        writable = goals.load_switch(data) == "on"
        writes = a.cmd not in READS and not (a.cmd == "import" and not a.apply)
        if writes and not writable:
            return {"ok": False, "code": "goals_off"}
        ctx = goals.Ctx(conn=conn, data=data, now=now, actor=actor, writable=writable, tz=_tz(data, now))
        if a.cmd == "list":
            return {"ok": True, **goals.list_goals(ctx, a.status or "active")}
        if a.cmd == "import":
            return {"ok": True, **goals.import_p0(ctx, apply=a.apply)}
        if a.cmd == "show":
            return {"ok": True, **goals.show(ctx, _one(a))}
        prov = _provenance(a, actor)
        if a.cmd == "create":
            return {"ok": True, **goals.create(ctx, title=a.title, category=a.category, why=a.why, target=a.target,
                                               slug=a.slug, parent=a.parent, lane=a.lane,
                                               milestones=a.milestone or (), provenance=prov)}
        if a.cmd == "update":
            return {"ok": True, **goals.update(ctx, _one(a), title=a.title, why=a.why, target=a.target,
                                               category=a.category, momentum=a.momentum, provenance=prov)}
        if a.cmd == "progress":
            if not a.goal:
                raise goals.GoalError("missing_goal")
            return {"ok": True, **goals.progress(ctx, a.goal, text=a.text, provenance=prov, ref=a.ref, at=a.at)}
        if a.cmd == "note":
            return {"ok": True, **goals.note(ctx, _one(a), text=a.text, provenance=prov)}
        if a.cmd == "milestone-add":
            return {"ok": True, **goals.milestone_add(ctx, _one(a), title=a.title, due=a.due, provenance=prov)}
        if a.cmd == "milestone-done":
            if not a.milestone or len(a.milestone) != 1:
                raise goals.GoalError("no_milestone")
            return {"ok": True, **goals.milestone_done(ctx, _one(a), milestone=a.milestone[0], provenance=prov)}
        if a.cmd == "complete":
            return {"ok": True, **goals.complete(ctx, _one(a), provenance=prov)}
        return {"ok": True, **goals.delete(ctx, _one(a), provenance=prov)}
    finally:
        conn.close()


def run_safe(argv: list[str], *, actor: str = "chat", data: Path | None = None) -> tuple[dict, int]:
    """(document, exit code): refusals and internal errors become fixed codes, never a trace or a path."""
    try:
        return run(argv, actor=actor, data=data), 0
    except SystemExit:
        return {"ok": False, "code": "usage"}, 2
    except goals.GoalError as exc:
        return {"ok": False, "code": exc.code}, 0
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "code": f"internal:{type(exc).__name__}"}, 0


def main(argv: list[str]) -> int:
    doc, rc = run_safe(argv)
    sys.stdout.write(json.dumps(doc, sort_keys=True) + "\n")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
