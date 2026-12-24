"""S16c: text-free calendar requests for the optional assistant's calendar executor (``ruby-calendar-executor`` contract v1; design
§5a). Ruby never holds a Google credential and never writes a calendar: she drops validated JSON requests into the
executor's file queue (``<hermes>/state/ruby-requests/incoming``) and reads its text-free responses back.

Request keys: ``v, request_id, action_type, params, origin_lane, level, created_at, expires_at`` plus (S17 R6, executor
v0.2.0 optional fields) ``evidence_sources`` and the derived ``taint`` on every request.
``params = {calendar_id, blocks: [...]}``, 1–8 blocks:

- ``calendar.block.create``    ``{block_id, start, end, title_ref, title_policy}``
- ``calendar.block.move``      ``{block_id, start, end}``
- ``calendar.block.remove``    ``{block_id}``
- ``calendar.block.mark_done`` ``{block_id}`` (S16b's ``calendar.block.complete``; the executor renames "✓ <title>")

Strings are ASCII ids / timestamps / closed values only — no title or task text ever (the executor resolves titles
from ``title_ref`` itself, WORK blocks get the fixed pointer). ``calendar_id`` is never truncated (real Google ids are
92 chars). This module mirrors the executor's checks so a bad request is refused here, before it is written.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..hands import queue as hqueue
from ..schedule import to_local

PROTOCOL = 1
CREATE, MOVE, REMOVE, MARK_DONE = ("calendar.block.create", "calendar.block.move", "calendar.block.remove",
                                   "calendar.block.mark_done")
ACTIONS = (CREATE, MOVE, REMOVE, MARK_DONE)
MAP = {"calendar.block.create": CREATE, "calendar.block.move": MOVE, "calendar.block.remove": REMOVE,
       "calendar.block.complete": MARK_DONE}     # day_events action -> executor action
BLOCK_KEYS = {CREATE: {"block_id", "start", "end", "title_ref", "title_policy"}, MOVE: {"block_id", "start", "end"},
              REMOVE: {"block_id"}, MARK_DONE: {"block_id"}}
LEVEL = "ask"
LANES = ("personal", "business", "work")
POLICIES = ("task", "pointer_only")
MAX_BLOCKS = 8
MAX_SOURCES = 8                                  # executor v0.2.0: <= 8 unique [a-z][a-z0-9_]{0,23} tokens
MIN_MIN, MAX_MIN = 5, 180
TTL = timedelta(hours=6)                         # executor maximum is 24 h
QUEUE_ENV = "RUBY_CALENDAR_QUEUE"
CALENDAR_ID_RE = re.compile(r"[a-z0-9._-]{1,128}@group\.calendar\.google\.com", re.ASCII)
BLOCK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,39}", re.ASCII)
REQUEST_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", re.ASCII)
TITLE_REF_RE = re.compile(r"todoist:[A-Za-z0-9_-]{1,40}", re.ASCII)
# v2 adds opaque task-list references, never provider credentials or task text.
TASK_REF_RE = re.compile(r"[a-z][a-z0-9_]{0,31}:[A-Za-z0-9_.:-]{1,160}", re.ASCII)
RFC3339_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})", re.ASCII)


class RequestError(ValueError):
    pass


def valid_calendar_id(value) -> bool:
    return isinstance(value, str) and value.isascii() and CALENDAR_ID_RE.fullmatch(value) is not None


def queue_root(data: Path) -> Path:
    """``RUBY_CALENDAR_QUEUE`` (tests/ops) else ``<hermes root>/state/ruby-requests`` (Ruby's data dir is
    ``<root>/profiles/ruby/workspace``). Ruby never creates it; the optional assistant's executor install does."""
    env = os.environ.get(QUEUE_ENV)
    if env:
        return Path(env).expanduser()
    return Path(data).expanduser().parent.parent.parent / "state" / "ruby-requests"


def queue_health(data: Path) -> str:
    root = queue_root(data)
    try:
        if root.is_symlink() or not all((root / d).is_dir() and not (root / d).is_symlink()
                                        for d in ("incoming", "responses")):
            return "unavailable"
    except OSError:
        return "unavailable"
    return "ok"


def ts(value: datetime) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise RequestError("aware datetime required")
    return to_local(value).replace(microsecond=0).isoformat(timespec="seconds")   # local offset, e.g. -05:00


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def request_id(now: datetime, seq: int) -> str:
    """Sortable by emit time then sequence: the executor claims ``incoming/`` in name order, so a block's create is
    always processed before a later move / remove / mark-done of the same block."""
    u = now.astimezone(timezone.utc)
    return f"d{u:%Y%m%d%H%M%S}-{int(seq):08d}"


def _block(action: str, b: dict, lane: str, now: datetime) -> dict:
    if not isinstance(b, dict) or set(b) != BLOCK_KEYS[action]:
        raise RequestError("block_keys")
    out = {}
    bid = b["block_id"]
    if not isinstance(bid, str) or BLOCK_ID_RE.fullmatch(bid) is None:
        raise RequestError("block_id")
    out["block_id"] = bid
    if action in (CREATE, MOVE):
        s, e = (b[k] if isinstance(b[k], str) else ts(b[k]) for k in ("start", "end"))
        if RFC3339_RE.fullmatch(s) is None or RFC3339_RE.fullmatch(e) is None:
            raise RequestError("time")
        minutes = (parse_ts(e) - parse_ts(s)).total_seconds() / 60
        if not MIN_MIN <= minutes <= MAX_MIN:
            raise RequestError("duration")
        if parse_ts(e) <= now:
            raise RequestError("past_time")
        out.update(start=s, end=e)
    if action == CREATE:
        ref, policy = b["title_ref"], b["title_policy"]
        if not isinstance(ref, str) or TASK_REF_RE.fullmatch(ref) is None:
            raise RequestError("title_ref")
        if policy not in POLICIES or (lane == "work") != (policy == "pointer_only"):
            raise RequestError("title_policy")
        out.update(title_ref=ref, title_policy=policy)
    return out


def build(action: str, blocks: list, *, calendar_id: str, origin_lane: str, now: datetime, seq: int,
          evidence_sources=None) -> dict:
    """The one request shape the executor accepts; raises :class:`RequestError` (never writes a bad request).
    S17 R6: every request carries ``evidence_sources`` and the derived ``taint`` (executor v0.2.0 optional fields);
    missing / malformed provenance is ``unknown`` -> ``external`` (the executor's standing policy never applies)."""
    from ..hands import authority
    action = MAP.get(action, action)
    if action not in ACTIONS:
        raise RequestError("action")
    if not valid_calendar_id(calendar_id):
        raise RequestError("calendar_id")
    if origin_lane not in LANES:
        raise RequestError("origin_lane")
    if not isinstance(blocks, list) or not 1 <= len(blocks) <= MAX_BLOCKS:
        raise RequestError("blocks")
    if now.tzinfo is None:
        raise RequestError("naive now")
    body = [_block(action, b, origin_lane, now) for b in blocks]
    if len({b["block_id"] for b in body}) != len(body):
        raise RequestError("duplicate_block")
    sources = authority.clean_sources(evidence_sources) or ["unknown"]
    if len(sources) > MAX_SOURCES:
        raise RequestError("evidence_sources")
    rid = request_id(now, seq)
    version = 2 if action == CREATE and any(TITLE_REF_RE.fullmatch(b["title_ref"]) is None for b in body) else PROTOCOL
    return {"v": version, "request_id": rid, "action_type": action,
            "params": {"calendar_id": calendar_id, "blocks": body}, "origin_lane": origin_lane, "level": LEVEL,
            "created_at": ts(now), "expires_at": ts(now + TTL), "evidence_sources": sources,
            "taint": authority.taint_of(sources)}


def enqueue(data: Path, doc: dict) -> Path:
    """Atomic publish (temp file 0600 + fsync + link into ``incoming/``); never creates the queue. Raises
    ``hands.queue.QueueUnavailable`` when the executor queue is not installed."""
    return hqueue.enqueue(queue_root(data), doc)


def read_response(data: Path, rid: str) -> dict | None:
    root = queue_root(data)
    if not root.is_dir():
        return None
    return hqueue.read_response(root, rid)


NOTICE_TABLE = "calendar_result_notices"


def with_result_notice(conn, data, text, *, max_chars):
    """One plain result sentence on an already-planned message, never a new send.

    Only the optional profile opts into this. An old setup's text and store stay
    untouched. The caller keeps its existing send transaction and every gate.
    """
    if conn is None or data is None:
        return text, []
    installed = Path(data).parent.parent / "ruby-calendar" / "workspace" / "calendar-manifest.json"
    if not installed.is_file():
        return text, []
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='day_events'").fetchone() is None:
        return text, []
    has_notices = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (NOTICE_TABLE,)).fetchone()
    seen = {r[0] for r in conn.execute(f"SELECT event_id FROM {NOTICE_TABLE}")} if has_notices else set()
    ids, confirmed, unsure, refused = [], 0, 0, 0
    for row in conn.execute("SELECT id, request_id, status FROM day_events WHERE kind='request' AND shadow=0 "
                            "AND outcome='requested' AND action LIKE 'calendar.block.%' ORDER BY id"):
        if row[0] in seen:
            continue
        status = row[2]
        if status is None and row[1]:
            response = read_response(Path(data), row[1])
            status = response.get("status") if isinstance(response, dict) else None
        if status not in ("executed", "refused", "rejected", "failed"):
            continue
        ids.append(row[0])
        confirmed += status == "executed"
        unsure += status == "failed"
        refused += status in ("refused", "rejected")   # the calendar profile refused it: nothing changed
    if not ids:
        return text, []
    def plural(n):
        return f"{n} change" + ("" if n == 1 else "s")
    sentence = f"Calendar update: {plural(confirmed)} confirmed; {plural(unsure)} could not be confirmed"
    if refused:
        sentence += (f"; {plural(refused)} {'was' if refused == 1 else 'were'} refused, so nothing changed for "
                     f"{'it' if refused == 1 else 'them'}")
    sentence += "."
    if len(text) + 2 + len(sentence) > max_chars:
        return text, []  # leave it for the next ordinary message, never cut the user's text
    conn.execute(f"CREATE TABLE IF NOT EXISTS {NOTICE_TABLE}(event_id INTEGER PRIMARY KEY)")
    # Use the caller's transaction, just like its existing send claim. No store migration or hidden COMMIT.
    for event_id in ids:
        conn.execute(f"INSERT OR IGNORE INTO {NOTICE_TABLE}(event_id) VALUES (?)", (event_id,))
    return text + "\n\n" + sentence, ids


def release_result_notice(conn, ids, result):
    # A known no-send (or a non-text native handoff) leaves the sentence for the next real message.
    if ids and getattr(result, "state", None) in ("held", "refused", "not_sent", "native_pending"):
        conn.executemany(f"DELETE FROM {NOTICE_TABLE} WHERE event_id=?", ((i,) for i in ids))
