"""Owner-told commitments: ``python -m ruby.planning_commitments [--data DIR] [--now ISO] <command>`` (``--help``).

A thin owner CLI over ``ruby.planning_dates`` (the persistent commitments ledger the morning brief reads through
``ruby.planning_outlook``). The owner tells Ruby about something they owe (``add``) or are waiting on from someone else
(``add --waiting``); telling it again with the same title is the same commitment (a new due is a reschedule), and
``done`` / ``dismiss`` / ``quiet`` / ``link`` / ``list`` / ``show`` manage it. ``forget`` deletes one commitment and
every row about it (a source that still has it brings it back on its next collection; ``dismiss --forever`` keeps it
closed instead); ``prune`` applies the ledger's retention limits now (``ruby.planning_dates`` module doc; every collected
tick applies them too). Ruby's own promises (``owner = ruby``) belong to ``ruby.followups`` and cannot be added here.
Prints JSON; writes only the ``planning_dates_*`` tables of Ruby's store (savepoints, no schema change); never sends, calls
a model or reads the network.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import planning_dates, store

OWNERS = ("owner", "other")
KINDS = ("task", "deadline", "event", "bill")
_SLUG = re.compile(r"[^a-z0-9]+")


def told_ref(title: str) -> str:
    """The stable ref of a told commitment: ``told:<slug of the title>`` (a hash when nothing is left of it)."""
    slug = _SLUG.sub("-", " ".join(str(title).split()).casefold()).strip("-")[:60].strip("-")
    return "told:" + (slug or hashlib.sha256(str(title).encode()).hexdigest()[:12])


def _view(it: dict) -> dict:
    return {k: it.get(k) for k in ("key", "kind", "owner", "lane", "title", "due_date", "due_at", "state", "refs",
                                   "reschedules", "dismissed_due", "quiet_until")}


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m ruby.planning_commitments",
                                 description="Commitments the owner told Ruby about (the morning brief's ledger). "
                                             "Prints JSON.")
    ap.add_argument("--data", help="Ruby data dir (default: RUBY_DATA / HERMES_HOME/workspace)")
    ap.add_argument("--now", help="aware ISO time, e.g. 2026-12-14T09:00:00-05:00 (default: the clock)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="tell Ruby about a commitment (again: same item; a new due reschedules it)")
    a.add_argument("title")
    a.add_argument("--due", required=True, help="YYYY-MM-DD or an aware ISO time")
    a.add_argument("--owner", choices=OWNERS, default="owner")
    a.add_argument("--waiting", action="store_true", help="someone else owes it (same as --owner other)")
    a.add_argument("--kind", choices=KINDS, default="task")
    a.add_argument("--lane", choices=planning_dates.LANES, default="personal")
    a.add_argument("--protected", action="store_true", help="store no title; the brief shows only a pointer")
    a.add_argument("--ref", help="a stable ref of your own (default: told:<title slug>)")
    sub.add_parser("list", help="open commitments")
    for name, text in (("show", "one commitment"), ("done", "mark it done"),
                       ("dismiss", "quiet for this due date (--forever: close it)"),
                       ("forget", "delete it and every row about it (a source that still has it re-adds it)")):
        p = sub.add_parser(name, help=text)
        p.add_argument("key", help="its key or any linked ref")
        if name == "dismiss":
            p.add_argument("--forever", action="store_true")
    qp = sub.add_parser("quiet", help="nothing about it until a time")
    qp.add_argument("key")
    qp.add_argument("--until", required=True, help="aware ISO time")
    lp = sub.add_parser("link", help="bind a source ref (e.g. todoist:123) to it")
    lp.add_argument("key")
    lp.add_argument("ref")
    sub.add_parser("prune", help="apply the retention limits now (expire stale, delete old closed rows)")
    return ap


def _aware(text: str) -> datetime:
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        raise planning_dates.DatesError("bad_time") from None
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise planning_dates.DatesError("naive_now")
    return dt


def run(conn, args, now: datetime) -> dict:
    if args.cmd == "add":
        owner = "other" if args.waiting else args.owner
        ref = args.ref or told_ref(args.title)
        return planning_dates.record(conn, ref=ref, owner=owner, kind=args.kind, title=args.title, due=args.due, now=now,
                                 lane=args.lane, protected=args.protected)
    if args.cmd == "list":
        planning_dates.ensure(conn)
        keys = [r[0] for r in conn.execute("SELECT key FROM planning_dates_items WHERE state = 'open' ORDER BY due_date, "
                                           "coalesce(due_at, ''), id")]
        return {"items": [_view(planning_dates.get(conn, k)) for k in keys]}
    if args.cmd == "forget":
        return planning_dates.forget(conn, args.key, now)
    if args.cmd == "prune":
        return planning_dates.prune(conn, now)
    if args.cmd == "done":
        planning_dates.complete(conn, args.key, now)
    elif args.cmd == "dismiss":
        planning_dates.dismiss(conn, args.key, now, scope="all" if args.forever else "date")
    elif args.cmd == "quiet":
        planning_dates.quiet(conn, args.key, until=_aware(args.until), now=now)
    elif args.cmd == "link":
        planning_dates.link(conn, args.key, args.ref, now)
    return _view(planning_dates.get(conn, args.key))


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        now = _aware(args.now) if args.now else datetime.now(timezone.utc)
        from . import paths
        data = Path(args.data).expanduser() if args.data else paths.data_dir()
        conn = store.open_store(data)
        try:
            out = run(conn, args, now)
        finally:
            conn.close()
    except planning_dates.DatesError as e:
        print(json.dumps({"ok": False, "code": e.code}))
        return 1
    print(json.dumps({"ok": True, **out}, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
