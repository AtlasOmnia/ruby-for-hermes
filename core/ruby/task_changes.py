"""Issue #37: changing a task's day in an app other than Todoist, from Ruby's side (``ruby-hands`` does the change).

Only Apple Reminders can change dates today (``reminders.reschedule``); TickTick and Hermes Kanban stay read-only.
Two switches, both off until the user turns them on, both written by one command (``rubyctl hands reminders on``):
Ruby's own (``config.json`` ``task_changes.reminders``, read here before anything is asked) and Hands' own
(``hands.json`` ``reminders``, checked again by the executor). Neither is Todoist's level, and neither lets Ruby read
anything new.

A request is made only from the user's verified reply (the day plan's ``tomorrow``): the reply is the grant
(``issuer``). Hands reads the reminder again, refuses drift, changes only the day, reads it back, and answers with an
undo token valid for 24 hours. Ruby reports "changed" only after that ``executed`` answer.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from . import paths

KEY = "task_changes"
APPS = ("reminders",)
ACTIONS = {"reminders": "reminders.reschedule"}
PREFIXES = {"reminder": "reminders"}        # ref prefix -> app


def app_of(ref) -> str | None:
    prefix, sep, rest = str(ref or "").partition(":")
    return PREFIXES.get(prefix) if sep and rest else None


def permitted(data, app: str) -> bool:
    """Ruby's own switch for ``app`` (absent, unreadable or anything but ``true`` = off)."""
    try:
        raw = paths._read_config(Path(data))
    except (paths.ConfigError, OSError):
        return False
    block = raw.get(KEY)
    return isinstance(block, dict) and block.get(app) is True


def set_permitted(data, app: str, on: bool, *, by: str, now: datetime) -> dict:
    if app not in APPS or type(on) is not bool or not str(by or "").strip() or now.tzinfo is None:
        raise ValueError("task changes switch needs an app, on/off, a non-empty 'by' and an aware time")
    d = Path(data)
    d.mkdir(parents=True, exist_ok=True)
    raw = paths._read_config(d)
    block = dict(raw.get(KEY) or {}) if isinstance(raw.get(KEY), dict) else {}
    at = now.isoformat(timespec="seconds")
    if on:
        block[app] = True
    else:
        block.pop(app, None)
    block.update(set_by=str(by).strip(), set_at=at)
    raw[KEY] = block
    paths._write_config(d, raw)
    paths._history(d, {"at": at, "task_changes": f"{app}:{'on' if on else 'off'}", "by": block["set_by"],
                       "via": "rubyctl"})
    return block


SUGGEST_KEY = "day_suggestions"     # config.json: {"on": bool, "set_by", "set_at"}; absent = off for other lists


def suggestions_on(data) -> bool:
    """#37: day suggestions for a list other than Todoist (``rubyctl suggestions on``). Todoist keeps its own rule."""
    try:
        raw = paths._read_config(Path(data))
    except (paths.ConfigError, OSError):
        return False
    block = raw.get(SUGGEST_KEY)
    return isinstance(block, dict) and block.get("on") is True


def set_suggestions(data, on: bool, *, by: str, now: datetime) -> dict:
    if type(on) is not bool or not str(by or "").strip() or now.tzinfo is None:
        raise ValueError("suggestions switch needs on/off, a non-empty 'by' and an aware time")
    d = Path(data)
    d.mkdir(parents=True, exist_ok=True)
    raw = paths._read_config(d)
    at = now.isoformat(timespec="seconds")
    raw[SUGGEST_KEY] = {"on": on, "set_by": str(by).strip(), "set_at": at}
    paths._write_config(d, raw)
    paths._history(d, {"at": at, "day_suggestions": "on" if on else "off", "by": raw[SUGGEST_KEY]["set_by"],
                       "via": "rubyctl"})
    return raw[SUGGEST_KEY]


def seen(record) -> str | None:
    """The drift fingerprint Hands compares for a collected reminder (title + due), or None."""
    from .hands import reminders
    if not isinstance(record, dict) or record.get("source") != "reminders" or not record.get("due"):
        return None
    try:
        return reminders.fingerprint(record.get("title"), record.get("due"))
    except (ValueError, reminders.AdapterError):
        return None


def request_day(conn, data, *, ref: str, seen_fp: str, day: str, origin_lane: str, evidence_sources: list,
                why_ref: str, request_id: str, grant_source, now: datetime) -> tuple[str, str]:
    """Queue one day change for Hands. -> ``("requested", request_id)`` or ``("blocked", code)``. Needs Ruby's switch,
    the user's reply (``grant_source``), no HOLD, a live workspace and the Hands queue. Never a WORK item."""
    from . import acting, issuer
    from .hands import protocol, queue as hqueue
    app = app_of(ref)
    if app is None:
        return "blocked", "read_only"
    if not permitted(data, app):
        return "blocked", "not_permitted"
    if origin_lane not in protocol.ORIGIN_LANES:
        return "blocked", "work_lane"
    if grant_source is None:
        return "blocked", "reply_required"
    if paths.hold_path(Path(data)).exists():
        return "blocked", "held"
    why = acting._live_denied(Path(data))
    if why:
        return "blocked", str(why)[:40]
    task_id = str(ref).partition(":")[2]
    try:
        doc = protocol.build_request(ACTIONS[app], [{"id": task_id, "seen": seen_fp, "due_date": day}],
                                     request_id=request_id, why_ref=why_ref, origin_lane=origin_lane, level="ask",
                                     now=now, evidence_sources=evidence_sources)
    except protocol.ProtocolError as exc:
        return "blocked", exc.code[:40]
    root = acting.queue_root(Path(data))
    if not root.is_dir():
        return "blocked", "hands_unavailable"
    try:
        issuer.issue(conn, root, doc, source=grant_source, now=now, queue="hands")
    except issuer.IssueError as exc:
        return "blocked", str(exc)[:40]
    try:
        hqueue.enqueue(root, doc)
    except hqueue.QueueUnavailable:
        return "blocked", "hands_unavailable"
    return "requested", request_id


def response(data, request_id: str) -> dict | None:
    """Hands' text-free answer for one request (None = none yet)."""
    from . import acting
    from .hands import queue as hqueue
    root = acting.queue_root(Path(data))
    try:
        return hqueue.read_response(root, request_id) if root.is_dir() else None
    except Exception:  # noqa: BLE001 — read again next tick
        return None
