"""Deadlines: persistent unified commitments and progressive deadline protection (``ruby-planning-dates/v1``).

One ledger of dated obligations, kept in lazy ``planning_dates_*`` tables of the caller's store connection (no schema
version change; writes run in a SAVEPOINT, so a caller's open transaction is never committed here).

- **Items** (``planning_dates_items``): one commitment each, with a stable ``key``, ``kind`` (``event`` | ``task`` |
  ``deadline`` | ``bill`` | ``milestone`` | ``promise``) and ``owner`` (``owner``: the user owes it; ``other``: someone
  owes the user, "Waiting on"; ``ruby``: Ruby's own promise, shown only -- ``ruby.followups`` owns that reminder).
- **Links** (``planning_dates_links``): stable source refs bound to an item -- Todoist / Reminders tasks, calendar
  events (non-recurring: bound by event id, so a moved event is a reschedule, not a new item), bills, goal targets and
  milestones (``goal:<slug>``, ``goal-ms:<id>``), follow-ups (``followup:<id>``) and refs the caller gives for told
  commitments (``record``). :func:`link` binds another ref explicitly (never by name matching) and merges items.
- **Stages**: ``d7`` (4-7 days left), ``d3`` (2-3), ``d1`` (1), ``today`` (0), ``overdue`` (tasks / deadlines / bills /
  milestones only: an event passes quietly). Only the CURRENT stage can go out -- skipped stages are never replayed --
  each stage at most once per due date, at most one reminder per item per local day, and after a reschedule a stage no
  more urgent than one that went out in the last 72 h is held (moved nearer -> the more urgent stage goes out at once).
- **Quiet**: :func:`dismiss` (``date``: quiet for this due date, a reschedule re-arms it; ``all``: closed for good),
  :func:`quiet` (nothing until a time; missed stages are not replayed), :func:`complete`.
- **Persistence**: absence is completion only when the source reported OK this tick, the link was seen before and the
  due date lies inside that source's collection window (:func:`windows_for`: the parsed collectors config's real
  horizons, Todoist's server filter, :data:`WINDOWS` without a config); otherwise the item stays and keeps its
  protection through an outage. Never from a partial view: a record of an OK source counts as present even when its
  due cannot be read, and a list cut at its ``limit`` (coverage ``n``) proves absence only before its last due day. A reminder whose sources have not reported OK for :data:`STALE` is ``verified: False``
  and says "(not re-checked since ...)".
- **Protected data**: a ``local_only`` / ``pointer_only`` record (``validate.template_only``) stores no title and
  renders only the fixed pointer template; no place, description or body is ever stored; WORK-lane and protected
  items set ``imessage_only``. ``planning_dates_log`` holds item ids and codes only.
- **Retention** (:func:`prune`, run by every :func:`observe`; :func:`forget` for the owner): a collected title is kept
  only while its item is open and due within :data:`TITLE_DAYS` local days (every lane, WORK included; the source gives
  it again on the next collection); a closed / merged / expired item keeps no title; an open item past due by
  :data:`EXPIRE_AFTER` with no link seen and no change for as long expires; a closed item is deleted with its links,
  reminders, shown rows and log rows :data:`CLOSED_RETAIN` after closing unless a source still reports it (a dismissal
  or completion then sticks); shown rows older than :data:`SHOWN_DAYS` days go unless they are the latest of their
  kind; log rows go after :data:`LOG_RETAIN`. An open item's reminder history is never pruned.
- **Outlook** (:func:`outlook`): compact code-built morning lines (overdue, today, next 7 days); a date already
  mentioned on an earlier day with the same due and stage collapses into one count line. :func:`mark_shown` after
  delivery records it and consumes the shown stages (no double reminder the same day).
- **Readiness** (:func:`readiness`): blockers (``stale:<source>``, ``failed:<source>`` with open dependants),
  limitations (``short_horizon:<source>``, failed sources nothing depends on) and counts.

Nothing here sends, calls a model or reads the network. Integration points:
``observe(conn, snap, now, ccfg=ccfg)`` after ``commitments.observe`` in ``judge_tick`` collect; ``sync_goals`` / ``sync_followups`` +
``outlook`` / ``mark_shown`` in the morning brief; ``due_reminders`` / ``mark_reminded`` in the parent's delivery
pathway (validator, caps and sender unchanged); ``record`` / ``link`` / ``dismiss`` / ``quiet`` / ``complete`` from chat.
"""
from __future__ import annotations

import hashlib
import re
from contextlib import contextmanager
from datetime import date, datetime, timedelta

from . import store, validate
from .collectors import config as _ccfg
from .schedule import current_zone, to_local, to_utc

CONTRACT = "ruby-planning-dates/v1"
TABLES = ("planning_dates_items", "planning_dates_links", "planning_dates_reminders", "planning_dates_shown", "planning_dates_sources",
          "planning_dates_log")
STAGES = ("d7", "d3", "d1", "today", "overdue")
RANK = {s: i for i, s in enumerate(STAGES, 1)}
KINDS = ("event", "task", "deadline", "bill", "milestone", "promise")
QUIET_KINDS = ("event", "promise")             # never "overdue": they pass
OWNERS = ("owner", "other", "ruby")
LANES = ("personal", "business", "work")
DELIVERED = ("sent", "unconfirmed", "shadow", "shown")
SCOPES = ("date", "all")
HORIZON_DAYS = 7
REPEAT_GUARD = timedelta(hours=72)
STALE = timedelta(hours=26)
TITLE_MAX = 160
TITLE_DAYS = HORIZON_DAYS                       # a collected title is stored only while due within this many days
EXPIRE_AFTER = timedelta(days=30)               # open, past due and untouched this long -> expired (no title)
CLOSED_RETAIN = timedelta(days=14)              # closed / merged / expired rows deleted this long after closing
SHOWN_DAYS = HORIZON_DAYS + 1                   # shown rows kept per day; older ones only as the latest per sig
LOG_RETAIN = timedelta(days=30)                 # code-only log rows
REF_MAX = 120
MAX_LINES = 6
DATED_SOURCES = ("todoist", "reminders", "calendar", "bills")
TODOIST_SERVER_DAYS = 2      # ``todoist.QUERY`` ("overdue | today | next 3 days"): later than today + 2 is never certain
LOOKAHEAD_H = HORIZON_DAYS * 24
CUT_SORTED = ("todoist", "reminders", "bills")   # collectors that sort by due before cutting at ``limit``
# collection window per source: (days back from local today or None = any past (-1 = from tomorrow), hours ahead of
# now[, at most this many local days ahead]) -- the shipped collector defaults; :func:`windows_for` reads a config
WINDOWS = {"todoist": (None, 48, TODOIST_SERVER_DAYS), "reminders": (None, 48), "calendar": (0, 24), "bills": (14, 168)}
WHERE = {"todoist": "tasks", "reminders": "tasks", "calendar": "calendar", "bills": "tasks"}
_PREFIX_SOURCE = {"todoist": "todoist", "todoist_mcp": "todoist", "reminder": "reminders", "cal": "calendar", "calevent": "calendar",
                  "bill": "bills", "goal": "goals", "goal-ms": "goals", "followup": "followups"}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CODE = re.compile(r"[^a-z0-9_:-]+")

DDL = """
CREATE TABLE IF NOT EXISTS planning_dates_items (
    id INTEGER PRIMARY KEY,
    key TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    owner TEXT NOT NULL,
    lane TEXT NOT NULL,
    title TEXT,
    protected INTEGER NOT NULL DEFAULT 0,
    remind INTEGER NOT NULL DEFAULT 1,
    surface TEXT NOT NULL DEFAULT 'tasks',
    due_date TEXT NOT NULL,
    due_at TEXT,
    state TEXT NOT NULL DEFAULT 'open',
    close_reason TEXT,
    prev_due TEXT,
    reschedules INTEGER NOT NULL DEFAULT 0,
    dismissed_due TEXT,
    quiet_until TEXT,
    first_seen TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    closed_at TEXT
);
CREATE INDEX IF NOT EXISTS planning_dates_items_state ON planning_dates_items(state, due_date);
CREATE TABLE IF NOT EXISTS planning_dates_links (
    ref TEXT PRIMARY KEY,
    item_id INTEGER NOT NULL,
    source TEXT NOT NULL,
    due TEXT,
    last_seen TEXT,
    gone_at TEXT,
    linked_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS planning_dates_links_item ON planning_dates_links(item_id);
CREATE TABLE IF NOT EXISTS planning_dates_reminders (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL,
    stage TEXT NOT NULL,
    due_date TEXT NOT NULL,
    local_date TEXT NOT NULL,
    channel TEXT NOT NULL,
    outcome TEXT NOT NULL,
    at TEXT NOT NULL,
    UNIQUE (item_id, stage, due_date)
);
CREATE TABLE IF NOT EXISTS planning_dates_shown (
    item_id INTEGER NOT NULL,
    local_date TEXT NOT NULL,
    sig TEXT NOT NULL,
    PRIMARY KEY (item_id, local_date)
);
CREATE TABLE IF NOT EXISTS planning_dates_sources (
    source TEXT PRIMARY KEY,
    last_ok_at TEXT,
    last_fail_at TEXT,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS planning_dates_log (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    item_id INTEGER,
    code TEXT NOT NULL
)
"""


class DatesError(ValueError):
    """A refused input, with a short content-free code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------- plumbing

def ensure(conn) -> None:
    for stmt in DDL.split(";"):
        if stmt.strip():
            conn.execute(stmt)


@contextmanager
def _sp(conn):
    conn.execute("SAVEPOINT planning_dates")
    try:
        ensure(conn)
        yield
    except BaseException:
        conn.execute("ROLLBACK TO planning_dates")
        conn.execute("RELEASE planning_dates")
        raise
    conn.execute("RELEASE planning_dates")


def _now(now) -> datetime:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise DatesError("naive_now")
    return now


def _code(s) -> str:
    return _CODE.sub("_", str(s).lower())[:40] or "unknown"


def _log(conn, item_id, code: str, now: datetime) -> None:
    conn.execute("INSERT INTO planning_dates_log(at, item_id, code) VALUES (?,?,?)", (store.iso(now), item_id, _code(code)))


def _parse_due(raw, *, strict: bool):
    """-> (local due date ``YYYY-MM-DD``, UTC due instant or None); None (or DatesError when strict) if unusable."""
    def bad(code):
        if strict:
            raise DatesError(code)
        return None
    if isinstance(raw, datetime):
        dt = raw
    elif isinstance(raw, date):
        return raw.isoformat(), None
    elif isinstance(raw, str) and raw.strip():
        s = raw.strip()
        try:
            if _DATE.match(s):
                return date.fromisoformat(s).isoformat(), None
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return bad("bad_due")
    else:
        return bad("bad_due")
    if dt.tzinfo is None or dt.utcoffset() is None:
        if strict:
            raise DatesError("naive_due")
        dt = dt.replace(tzinfo=current_zone())            # a collector's floating time is the local wall clock
    return to_local(dt).date().isoformat(), store.iso(dt)


def _canon(due_date: str, due_at: str | None) -> str:
    return due_at or due_date


def _source_of(ref: str) -> str:
    return _PREFIX_SOURCE.get(str(ref).split(":", 1)[0], "told")


def _key(conn, seed: str) -> str:
    base = "d:" + hashlib.sha256(seed.encode()).hexdigest()[:16]
    key, n = base, 1
    while conn.execute("SELECT 1 FROM planning_dates_items WHERE key = ?", (key,)).fetchone():
        n += 1
        key = f"{base}-{n}"
    return key


def _item_row(conn, key_or_ref):
    row = conn.execute("SELECT * FROM planning_dates_items WHERE key = ?", (str(key_or_ref),)).fetchone()
    if row is None:
        row = conn.execute("SELECT i.* FROM planning_dates_items i JOIN planning_dates_links l ON l.item_id = i.id "
                           "WHERE l.ref = ?", (str(key_or_ref),)).fetchone()
    return row


def _must(conn, key_or_ref):
    row = _item_row(conn, key_or_ref)
    if row is None:
        raise DatesError("no_item")
    return row


def _refs(conn, item_id) -> list[str]:
    return [r[0] for r in conn.execute("SELECT ref FROM planning_dates_links WHERE item_id = ? ORDER BY linked_at, rowid",
                                       (item_id,))]


def get(conn, key_or_ref) -> dict:
    """The item for a key or any linked ref, with its ``refs``."""
    ensure(conn)
    row = _must(conn, key_or_ref)
    return {**dict(row), "refs": _refs(conn, row["id"])}


def log(conn, key_or_ref) -> list[tuple[str, str]]:
    ensure(conn)
    row = _must(conn, key_or_ref)
    return [(r[0], r[1]) for r in conn.execute("SELECT at, code FROM planning_dates_log WHERE item_id = ? ORDER BY id",
                                               (row["id"],))]


# ---------------------------------------------------------------- writes

def _new_item(conn, spec: dict, seed: str, now: datetime) -> int:
    at = store.iso(now)
    item_id = conn.execute(
        "INSERT INTO planning_dates_items(key, kind, owner, lane, title, protected, remind, surface, due_date, due_at, "
        "first_seen, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (_key(conn, seed), spec["kind"], spec["owner"], spec["lane"], None if spec["protected"] else spec["title"],
         int(spec["protected"]), int(spec["remind"]), spec["surface"], spec["due_date"], spec["due_at"], at,
         at)).lastrowid
    _log(conn, item_id, "created", now)
    return item_id


def _apply_due(conn, item, due_date: str, due_at: str | None, now: datetime) -> bool:
    if (item["due_date"], item["due_at"]) == (due_date, due_at):
        return False
    lift = item["dismissed_due"] is not None and item["dismissed_due"] != due_date
    state = "open" if item["state"] == "passed" else item["state"]
    conn.execute("UPDATE planning_dates_items SET due_date = ?, due_at = ?, prev_due = ?, reschedules = reschedules + 1, "
                 "dismissed_due = ?, state = ?, closed_at = CASE WHEN ? = 'open' THEN NULL ELSE closed_at END, "
                 "updated_at = ? WHERE id = ?",
                 (due_date, due_at, item["due_date"], None if lift else item["dismissed_due"], state, state,
                  store.iso(now), item["id"]))
    _log(conn, item["id"], "rescheduled", now)
    if lift:
        _log(conn, item["id"], "dismissal_lifted", now)
    return True


def _owned(conn, item_id) -> bool:
    """Has the item a link the collectors do not refresh (told, goals, follow-ups)? Its title is then kept."""
    return conn.execute("SELECT 1 FROM planning_dates_links WHERE item_id = ? AND source NOT IN (%s) LIMIT 1"
                        % ",".join("?" * len(DATED_SOURCES)), (item_id, *DATED_SOURCES)).fetchone() is not None


def _refresh(conn, item, spec: dict, now: datetime) -> None:
    """Title / lane / protection follow the source; a protected or closed item never keeps a title, and a collected
    title (``spec["collected"]``) is exactly the source's (gated by :data:`TITLE_DAYS`) unless the owner told it."""
    protected = bool(item["protected"]) or bool(spec["protected"])
    if protected or item["state"] != "open":
        title = None
    elif spec.get("collected"):
        title = spec["title"] or (item["title"] if _owned(conn, item["id"]) else None)
    else:
        title = spec["title"] or item["title"]
    if (title, int(protected), spec["lane"]) != (item["title"], item["protected"], item["lane"]):
        conn.execute("UPDATE planning_dates_items SET title = ?, protected = ?, lane = ?, updated_at = ? WHERE id = ?",
                     (title, int(protected), spec["lane"], store.iso(now), item["id"]))


def _upsert(conn, ref: str, source: str, spec: dict, now: datetime, counts: dict) -> int:
    at, due = store.iso(now), _canon(spec["due_date"], spec["due_at"])
    link = conn.execute("SELECT * FROM planning_dates_links WHERE ref = ?", (ref,)).fetchone()
    if link is None:
        item_id = _new_item(conn, spec, ref, now)
        conn.execute("INSERT INTO planning_dates_links(ref, item_id, source, due, last_seen, linked_at) VALUES "
                     "(?,?,?,?,?,?)", (ref, item_id, source, due, at, at))
        counts["new"] += 1
        return item_id
    item = conn.execute("SELECT * FROM planning_dates_items WHERE id = ?", (link["item_id"],)).fetchone()
    if item["state"] == "expired" or (link["gone_at"] and item["state"] in ("done", "cancelled")
                                      and item["close_reason"] == "gone"):
        conn.execute("UPDATE planning_dates_items SET state = 'open', close_reason = NULL, closed_at = NULL, "
                     "updated_at = ? WHERE id = ?", (at, item["id"]))
        _log(conn, item["id"], "reopened", now)
        counts["reopened"] += 1
        item = conn.execute("SELECT * FROM planning_dates_items WHERE id = ?", (item["id"],)).fetchone()
    if link["due"] != due and _apply_due(conn, item, spec["due_date"], spec["due_at"], now):
        counts["rescheduled"] += 1
        item = conn.execute("SELECT * FROM planning_dates_items WHERE id = ?", (item["id"],)).fetchone()
    _refresh(conn, item, spec, now)
    conn.execute("UPDATE planning_dates_links SET due = ?, last_seen = ?, gone_at = NULL WHERE ref = ?", (due, at, ref))
    return item["id"]


def _spec(*, kind, owner, lane, title, protected, remind, surface, due) -> dict:
    return {"kind": kind, "owner": owner, "lane": lane, "title": title, "protected": bool(protected),
            "remind": bool(remind), "surface": surface, "due_date": due[0], "due_at": due[1]}


def _title(v) -> str | None:
    if not isinstance(v, str):
        return None
    t = " ".join(v.split())
    return t[:TITLE_MAX] or None


def record(conn, *, ref, owner, kind, title, due, now, lane="personal", protected=False) -> dict:
    """A told commitment (chat / owner / someone else / Ruby) under the caller's stable ``ref``. Mentioned again
    unchanged: nothing changes (first_seen, stages kept). A new due: a reschedule. State is never reopened here, except
    an item retention expired (:func:`prune`): told again, it is open again."""
    now = _now(now)
    if not isinstance(ref, str) or not ref.strip() or len(ref) > REF_MAX or any(c.isspace() for c in ref):
        raise DatesError("bad_ref")
    if owner not in OWNERS:
        raise DatesError("bad_owner")
    if kind not in KINDS:
        raise DatesError("bad_kind")
    if lane not in LANES:
        raise DatesError("bad_lane")
    t = _title(title)
    if t is None or any(ord(c) < 32 or ord(c) == 127 for c in t):
        raise DatesError("bad_title")
    spec = _spec(kind=kind, owner=owner, lane=lane, title=t, protected=protected,
                 remind=owner != "ruby" and kind != "promise", surface="tasks", due=_parse_due(due, strict=True))
    counts = {"new": 0, "rescheduled": 0, "reopened": 0}
    with _sp(conn):
        item_id = _upsert(conn, ref, "told", spec, now, counts)
        key = conn.execute("SELECT key FROM planning_dates_items WHERE id = ?", (item_id,)).fetchone()[0]
    return {"key": key, "created": counts["new"] == 1, "rescheduled": counts["rescheduled"] == 1}


def link(conn, key, ref, now) -> str:
    """Bind ``ref`` to the item ``key`` (explicit; never by name). A ref of another item merges that item in."""
    now = _now(now)
    if not isinstance(ref, str) or not ref.strip() or len(ref) > REF_MAX:
        raise DatesError("bad_ref")
    with _sp(conn):
        item = _must(conn, key)
        if item["state"] == "merged":
            raise DatesError("merged")
        at = store.iso(now)
        row = conn.execute("SELECT * FROM planning_dates_links WHERE ref = ?", (ref,)).fetchone()
        if row is None:
            conn.execute("INSERT INTO planning_dates_links(ref, item_id, source, linked_at) VALUES (?,?,?,?)",
                         (ref, item["id"], _source_of(ref), at))
            _log(conn, item["id"], "linked", now)
        elif row["item_id"] != item["id"]:
            other = row["item_id"]
            conn.execute("UPDATE planning_dates_links SET item_id = ? WHERE item_id = ?", (item["id"], other))
            conn.execute("UPDATE OR IGNORE planning_dates_reminders SET item_id = ? WHERE item_id = ?", (item["id"], other))
            conn.execute("DELETE FROM planning_dates_reminders WHERE item_id = ?", (other,))
            conn.execute("DELETE FROM planning_dates_shown WHERE item_id = ?", (other,))
            conn.execute("UPDATE planning_dates_items SET state = 'merged', close_reason = 'merged', closed_at = ?, "
                         "title = NULL, updated_at = ? WHERE id = ?", (at, at, other))
            _log(conn, other, "merged_away", now)
            _log(conn, item["id"], "merged_in", now)
    return item["key"]


def _close(conn, item_id: int, state: str, reason: str, now: datetime) -> None:
    at = store.iso(now)
    conn.execute("UPDATE planning_dates_items SET state = ?, close_reason = ?, closed_at = ?, title = NULL, updated_at = ? "
                 "WHERE id = ?", (state, reason, at, at, item_id))
    _log(conn, item_id, f"closed_{reason}", now)


def complete(conn, key, now) -> None:
    now = _now(now)
    with _sp(conn):
        _close(conn, _must(conn, key)["id"], "done", "owner", now)


def dismiss(conn, key, now, *, scope: str = "date") -> None:
    """``date``: quiet for the current due date (a reschedule re-arms it); ``all``: closed for good."""
    now = _now(now)
    if scope not in SCOPES:
        raise DatesError("bad_scope")
    with _sp(conn):
        item = _must(conn, key)
        if scope == "all":
            _close(conn, item["id"], "dismissed", "owner_dismissed", now)
        else:
            conn.execute("UPDATE planning_dates_items SET dismissed_due = ?, updated_at = ? WHERE id = ?",
                         (item["due_date"], store.iso(now), item["id"]))
            _log(conn, item["id"], "dismissed_date", now)


def quiet(conn, key, *, until, now) -> None:
    now, until = _now(now), _now(until)
    if to_utc(until) <= to_utc(now):
        raise DatesError("bad_until")
    with _sp(conn):
        item = _must(conn, key)
        conn.execute("UPDATE planning_dates_items SET quiet_until = ?, updated_at = ? WHERE id = ?",
                     (store.iso(until), store.iso(now), item["id"]))
        _log(conn, item["id"], "quiet", now)


# ---------------------------------------------------------------- observation (collector records)

def _record_spec(r: dict):
    src = r.get("source")
    if src not in DATED_SOURCES:
        return None
    if src == "calendar":
        if r.get("recurring") is True:
            return None                                   # a recurring meeting is not a commitment
        raw = (r.get("start_date") or str(r.get("start") or "")[:10]) if r.get("all_day") else r.get("start")
        kind, title = "event", r.get("title")
    elif src == "bills":
        if not r.get("eligible"):
            return None
        raw, kind, title = r.get("next_due"), "bill", r.get("payee")
    else:
        raw, kind, title = r.get("due"), "task", r.get("title")
    due = _parse_due(raw, strict=False)
    if due is None:
        return None
    lane = r.get("lane") if r.get("lane") in LANES else "work"     # unknown lane -> strictest
    return _spec(kind=kind, owner="owner", lane=lane, title=_title(title), protected=validate.template_only(r),
                 remind=not (src == "bills" and r.get("autopay")), surface=WHERE[src], due=due)


def link_ref(r: dict) -> str:
    """The ledger ref a collected record is linked under (a non-recurring event: its event id, so a move is a
    reschedule)."""
    if r.get("source") == "calendar" and r.get("recurring") is False and r.get("event_id"):
        return "calevent:" + hashlib.sha256(str(r["event_id"]).encode()).hexdigest()[:16]
    return str(r.get("ref"))


_link_ref = link_ref


def _section(ccfg, source: str) -> dict:
    sec = (ccfg or {}).get(source)
    return {**_ccfg.DEFAULTS[source], **(sec if isinstance(sec, dict) else {})}


def windows_for(ccfg=None, *, lookahead: bool = False) -> dict:
    """The windows absence may be judged in: the parsed collectors config's own horizons (no config: :data:`WINDOWS`).
    ``lookahead``: the dedicated 7-day view, from tomorrow (``-1``) through :data:`HORIZON_DAYS` days ahead."""
    if lookahead:
        return {"todoist": (-1, LOOKAHEAD_H, TODOIST_SERVER_DAYS), "reminders": (-1, LOOKAHEAD_H),
                "calendar": (-1, LOOKAHEAD_H), "bills": (-1, LOOKAHEAD_H)}
    if ccfg is None:
        return dict(WINDOWS)
    td, rm, ca, bi = (_section(ccfg, s) for s in DATED_SOURCES)
    return {"todoist": (None, float(td["horizon_h"]), TODOIST_SERVER_DAYS), "reminders": (None, float(rm["horizon_h"])),
            "calendar": (0, float(ca["horizon_h"])), "bills": (int(bi["overdue_days"]), 24 * int(bi["horizon_days"]))}


def limits_for(ccfg=None) -> dict:
    return {s: int(_section(ccfg, s).get("limit") or 0) for s in DATED_SOURCES}


def _in_window(source: str, due: str, now: datetime, windows: dict) -> bool:
    if source not in windows:
        return False
    back, ahead_h, *most = windows[source]
    today = to_local(now).date()
    end = to_utc(now) + timedelta(hours=float(ahead_h))
    d, at = _parse_due(due, strict=False) or (None, None)
    if d is None:
        return False
    if at is not None:
        if to_utc(datetime.fromisoformat(at)) > end:
            return False
    elif date.fromisoformat(d) > to_local(end).date():
        return False
    if most and date.fromisoformat(d) > today + timedelta(days=int(most[0])):
        return False
    return back is None or date.fromisoformat(d) >= today - timedelta(days=int(back))


def _settle(conn, now: datetime) -> int:
    n = 0
    for it in conn.execute("SELECT * FROM planning_dates_items WHERE state = 'open' AND kind = 'event'").fetchall():
        if _stage(it, now) is None and _days(it, now) <= 0:
            _close(conn, it["id"], "passed", "passed", now)
            n += 1
    return n


def _cutoffs(records, cov, ok: set, limits: dict) -> dict:
    """Sources whose list hit its ``limit``: the last local due day returned (absence proves nothing from that day
    on), or None (no ordering to rely on: absence proves nothing at all)."""
    out = {}
    for c in cov:
        src = c["source"]
        if src in ok and limits.get(src) and int(c.get("n") or 0) >= limits[src]:
            days = [sp["due_date"] for r in records or () if isinstance(r, dict) and r.get("source") == src
                    for sp in [_record_spec(r)] if sp]
            out[src] = max(days) if days and src in CUT_SORTED else None
    return out


def _uncut(source: str, due: str, cut: dict) -> bool:
    if source not in cut:
        return True
    d = (_parse_due(due, strict=False) or (None, None))[0]
    return cut[source] is not None and d is not None and d < cut[source]


def observe(conn, records, coverage=None, now=None, *, windows=None, ccfg=None, lookahead: bool = False) -> dict:
    """One collected tick: upsert dated records, record source health, close items whose every observed link is gone
    from a source that reported OK inside its window, let past events pass. Codes and counts only.

    ``observe(conn, snap, now, ccfg=...)`` takes a ``snapshot.build`` result (its ``records`` / ``coverage``); the
    legacy ``observe(conn, records, coverage, now)`` is unchanged. ``ccfg`` (the parsed collectors config) gives the
    real horizons / limits (else the shipped defaults). ``lookahead``: a 7-day lookahead snapshot -- it never writes
    an item due today or earlier (those stay with the tick's own snapshot) and judges absence only from tomorrow on."""
    if isinstance(records, dict) and now is None:
        records, coverage, now = records.get("records"), records.get("coverage"), coverage
    now = _now(now)
    win = {**windows_for(ccfg, lookahead=lookahead), **(windows or {})}
    today = to_local(now).date().isoformat()
    title_until = (to_local(now).date() + timedelta(days=TITLE_DAYS)).isoformat()
    cov = [c for c in coverage or () if isinstance(c, dict) and c.get("source") in DATED_SOURCES]
    ok = {c["source"] for c in cov if c.get("ok")}
    cut = _cutoffs(records, cov, ok, limits_for(ccfg))
    counts = {"new": 0, "rescheduled": 0, "reopened": 0, "closed": 0, "passed": 0, "seen": 0}
    with _sp(conn):
        at = store.iso(now)
        for c in cov:
            if c.get("ok"):
                conn.execute("INSERT INTO planning_dates_sources(source, last_ok_at) VALUES (?, ?) ON CONFLICT(source) "
                             "DO UPDATE SET last_ok_at = excluded.last_ok_at", (c["source"], at))
            else:
                conn.execute("INSERT INTO planning_dates_sources(source, last_fail_at, last_error) VALUES (?,?,?) "
                             "ON CONFLICT(source) DO UPDATE SET last_fail_at = excluded.last_fail_at, "
                             "last_error = excluded.last_error", (c["source"], at, _code(c.get("error"))))
        present = set()
        for r in records or ():
            if not isinstance(r, dict) or r.get("source") not in ok:
                continue
            ref = _link_ref(r)
            present.add(ref)              # present, even when its due cannot be read: never "gone"
            spec = _record_spec(r)
            if spec is None or (lookahead and spec["due_date"] <= today):
                continue
            spec["collected"] = True
            if spec["due_date"] > title_until:      # never shown this far out: no title kept
                spec["title"] = None
            _upsert(conn, ref, r["source"], spec, now, counts)
            counts["seen"] += 1
        from .snapshot import ok_ref_prefixes
        prefixes = ok_ref_prefixes(cov)
        touched = set()
        for ln in conn.execute("SELECT l.*, i.due_date, i.due_at FROM planning_dates_links l JOIN planning_dates_items i ON "
                               "i.id = l.item_id WHERE l.gone_at IS NULL AND l.last_seen IS NOT NULL AND "
                               "i.state = 'open'").fetchall():
            if ln["source"] == "todoist" and ln["ref"].partition(":")[0] not in prefixes:
                continue
            due = ln["due"] or _canon(ln["due_date"], ln["due_at"])
            if ln["source"] in ok and ln["ref"] not in present and _in_window(ln["source"], due, now, win) and \
                    _uncut(ln["source"], due, cut):
                conn.execute("UPDATE planning_dates_links SET gone_at = ? WHERE ref = ?", (at, ln["ref"]))
                touched.add(ln["item_id"])
        for item_id in sorted(touched):
            left = conn.execute("SELECT count(*) FROM planning_dates_links WHERE item_id = ? AND source IN (%s) AND "
                                "gone_at IS NULL AND last_seen IS NOT NULL" % ",".join("?" * len(DATED_SOURCES)),
                                (item_id, *DATED_SOURCES)).fetchone()[0]
            # A collector's absence cannot release an obligation the owner recorded.
            told = conn.execute("SELECT 1 FROM planning_dates_links WHERE item_id=? AND source='told' LIMIT 1",
                                (item_id,)).fetchone()
            if left == 0 and not told:
                kind = conn.execute("SELECT kind FROM planning_dates_items WHERE id = ?", (item_id,)).fetchone()[0]
                _close(conn, item_id, "cancelled" if kind == "event" else "done", "gone", now)
                counts["closed"] += 1
        counts["passed"] = _settle(conn, now)
        counts.update(_prune(conn, now))
    return counts


def _sync(conn, source: str, specs: dict, now: datetime) -> dict:
    counts = {"new": 0, "rescheduled": 0, "reopened": 0, "closed": 0}
    with _sp(conn):
        for ref, spec in specs.items():
            _upsert(conn, ref, source, spec, now, counts)
        for ln in conn.execute("SELECT l.ref, l.item_id FROM planning_dates_links l JOIN planning_dates_items i ON "
                               "i.id = l.item_id WHERE l.source = ? AND i.state = 'open'", (source,)).fetchall():
            if ln["ref"] not in specs:
                conn.execute("UPDATE planning_dates_links SET gone_at = ? WHERE ref = ?", (store.iso(now), ln["ref"]))
                _close(conn, ln["item_id"], "done", source, now)
                counts["closed"] += 1
    counts["open"] = len(specs)
    return counts


def _table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def sync_goals(conn, now) -> dict:
    """Active goals' target dates (``goal:<slug>``) and open dated milestones (``goal-ms:<id>``), read-only from the
    goals tables. A completed / deleted goal or a done milestone closes its item."""
    now = _now(now)
    specs = {}
    if _table(conn, "goals"):
        for g in conn.execute("SELECT * FROM goals WHERE status = 'active'").fetchall():
            if g["target_date"]:
                specs[f"goal:{g['slug']}"] = _spec(kind="deadline", owner="owner", lane=g["lane"], title=g["title"],
                                                   protected=False, remind=True, surface="tasks",
                                                   due=_parse_due(g["target_date"], strict=False))
        for m in conn.execute("SELECT m.*, g.lane FROM goal_milestones m JOIN goals g ON g.id = m.goal_id WHERE "
                              "g.status = 'active' AND m.done_at IS NULL AND m.due IS NOT NULL").fetchall():
            specs[f"goal-ms:{m['id']}"] = _spec(kind="milestone", owner="owner", lane=m["lane"], title=m["title"],
                                                protected=False, remind=True, surface="tasks",
                                                due=_parse_due(m["due"], strict=False))
    return _sync(conn, "goals", {k: v for k, v in specs.items() if v["due_date"]}, now)


def sync_followups(conn, now) -> dict:
    """Ruby's own waiting promises (``followups`` agreed / deferred) as ``owner = ruby`` items: shown, never reminded
    here (``ruby.followups`` owns that one reminder)."""
    now = _now(now)
    specs = {}
    if _table(conn, "followups"):
        for f in conn.execute("SELECT * FROM followups WHERE state IN ('agreed', 'deferred')").fetchall():
            due = _parse_due(f["due_at"], strict=False)
            if due is None:
                continue
            lane = f["lane"] if f["lane"] in LANES else "personal"
            specs[f"followup:{f['id']}"] = _spec(kind="promise", owner="ruby", lane=lane,
                                                 title=None if lane == "work" else _title(f["title"]), protected=False,
                                                 remind=False, surface="tasks", due=due)
    return _sync(conn, "followups", specs, now)


# ---------------------------------------------------------------- retention

def _purge(conn, ids) -> None:
    ids = sorted(set(ids))
    if not ids:
        return
    marks = ",".join("?" * len(ids))
    for t in ("planning_dates_links", "planning_dates_reminders", "planning_dates_shown", "planning_dates_log"):
        conn.execute(f"DELETE FROM {t} WHERE item_id IN ({marks})", ids)
    conn.execute(f"DELETE FROM planning_dates_items WHERE id IN ({marks})", ids)


def _prune(conn, now: datetime) -> dict:
    local = to_local(now).date()
    dated = ",".join("?" * len(DATED_SOURCES))
    # titles a collector would give again (or nobody needs): closed rows; collected-only open rows past TITLE_DAYS
    scrubbed = conn.execute("UPDATE planning_dates_items SET title = NULL WHERE title IS NOT NULL AND state != 'open'"
                            ).rowcount
    scrubbed += conn.execute(
        "UPDATE planning_dates_items SET title = NULL WHERE title IS NOT NULL AND state = 'open' AND due_date > ? AND "
        "NOT EXISTS (SELECT 1 FROM planning_dates_links l WHERE l.item_id = planning_dates_items.id AND l.source NOT IN "
        f"({dated}))", ((local + timedelta(days=TITLE_DAYS)).isoformat(), *DATED_SOURCES)).rowcount
    stale = store.iso(to_utc(now) - EXPIRE_AFTER)
    expired = [r[0] for r in conn.execute(
        "SELECT id FROM planning_dates_items i WHERE state = 'open' AND due_date < ? AND updated_at < ? AND NOT EXISTS "
        "(SELECT 1 FROM planning_dates_links l WHERE l.item_id = i.id AND l.last_seen >= ?)",
        ((local - EXPIRE_AFTER).isoformat(), stale, stale))]
    for item_id in expired:
        _close(conn, item_id, "expired", "expired", now)
    cut = store.iso(to_utc(now) - CLOSED_RETAIN)
    gone = [r[0] for r in conn.execute(
        "SELECT id FROM planning_dates_items i WHERE state != 'open' AND coalesce(closed_at, updated_at) < ? AND NOT "
        "EXISTS (SELECT 1 FROM planning_dates_links l WHERE l.item_id = i.id AND l.last_seen >= ?)", (cut, cut))]
    _purge(conn, gone)
    shown = conn.execute(
        "DELETE FROM planning_dates_shown WHERE local_date < ? AND EXISTS (SELECT 1 FROM planning_dates_shown s WHERE "
        "s.item_id = planning_dates_shown.item_id AND s.sig = planning_dates_shown.sig AND s.local_date > "
        "planning_dates_shown.local_date)", ((local - timedelta(days=SHOWN_DAYS)).isoformat(),)).rowcount
    logs = conn.execute("DELETE FROM planning_dates_log WHERE at < ?", (store.iso(to_utc(now) - LOG_RETAIN),)).rowcount
    return {"expired": len(expired), "purged": len(gone), "scrubbed": scrubbed, "shown": shown, "log": logs}


def prune(conn, now) -> dict:
    """Apply the retention limits now (:func:`observe` runs this on every collected tick). Counts only."""
    now = _now(now)
    with _sp(conn):
        return _prune(conn, now)


def forget(conn, key, now) -> dict:
    """The owner's forget: delete the item for ``key`` (or any linked ref) with every link, reminder, shown and log row.
    A source that still reports it brings it back as a new item on the next collection (``dismiss`` with
    ``scope="all"`` keeps it closed instead). Leaves one content-free ``forgotten`` log row without an item id."""
    now = _now(now)
    with _sp(conn):
        item = _must(conn, key)
        refs = _refs(conn, item["id"])
        _purge(conn, [item["id"]])
        _log(conn, None, "forgotten", now)
    return {"forgotten": True, "refs": len(refs)}


# ---------------------------------------------------------------- stages and wording

def _days(it, now: datetime) -> int:
    return (date.fromisoformat(it["due_date"]) - to_local(now).date()).days


def _stage(it, now: datetime) -> str | None:
    n = _days(it, now)
    past = it["due_at"] is not None and to_utc(datetime.fromisoformat(it["due_at"])) <= to_utc(now)
    if it["kind"] in QUIET_KINDS:
        if n < 0 or past:
            return None
    elif n < 0 or past:
        return "overdue"
    return {0: "today", 1: "d1", 2: "d3", 3: "d3"}.get(n) or ("d7" if 4 <= n <= HORIZON_DAYS else None)


def _clock(dt: datetime) -> str:
    return f"{dt.hour % 12 or 12}{':%02d' % dt.minute if dt.minute else ''} {'AM' if dt.hour < 12 else 'PM'}"


def _day(d: date) -> str:
    return f"{d:%a %b} {d.day}"


def _phrase(it, stage: str, now: datetime) -> str:
    n, d = _days(it, now), date.fromisoformat(it["due_date"])
    at = _clock(to_local(datetime.fromisoformat(it["due_at"]))) if it["due_at"] else None
    t = f" at {at}" if at else ""
    if it["kind"] in QUIET_KINDS:
        return f"today{t}" if n == 0 else f"tomorrow{t}" if n == 1 else f"{_day(d)}{t} (in {n} days)"
    if stage == "overdue":
        return f"overdue since {at} today" if n == 0 and at else f"overdue since {_day(d)}"
    if n == 0:
        return f"due today{t}"
    if n == 1:
        return f"due tomorrow{t} ({_day(d)})"
    return f"due {_day(d)}{t} (in {n} days)"


def _verified(conn, it, now: datetime) -> tuple[bool, str | None]:
    srcs = [r[0] for r in conn.execute(
        "SELECT DISTINCT source FROM planning_dates_links WHERE item_id = ? AND gone_at IS NULL AND last_seen IS NOT NULL "
        "AND source IN (%s)" % ",".join("?" * len(DATED_SOURCES)), (it["id"], *DATED_SOURCES))]
    if not srcs:
        return True, None
    oks = [r[0] for r in conn.execute("SELECT last_ok_at FROM planning_dates_sources WHERE source IN (%s) AND last_ok_at "
                                      "IS NOT NULL" % ",".join("?" * len(srcs)), srcs)]
    last = max(oks) if oks else None
    return (last is not None and last >= store.iso(to_utc(now) - STALE)), last


def _text(it, stage: str, now: datetime, label: str, since: str | None) -> str:
    if it["protected"]:
        n = _days(it, now)
        when = "today" if stage in ("today", "overdue") else "tomorrow" if n == 1 else "soon"
        return f"A {label} item needs you {when} — check {label} {it['surface']}."
    prefix = {"other": "Waiting on: ", "ruby": "Ruby check-back"}.get(it["owner"], "")
    if it["owner"] == "ruby":
        head = f"{prefix}: {it['title']}" if it["title"] else prefix
    else:
        head = prefix + (it["title"] or "A to-do")
    tail = f" (not re-checked since {_day(to_local(datetime.fromisoformat(since)).date())})" if since else ""
    return f"{head} — {_phrase(it, stage, now)}{tail}."


def _view(conn, it, stage: str, now: datetime, label: str) -> dict:
    ok, last = _verified(conn, it, now)
    return {"contract": CONTRACT, "key": it["key"], "item_id": it["id"], "stage": stage, "due_date": it["due_date"],
            "due_at": it["due_at"], "kind": it["kind"], "owner": it["owner"], "lane": it["lane"],
            "protected": bool(it["protected"]), "imessage_only": it["lane"] == "work" or bool(it["protected"]),
            "verified": ok, "refs": _refs(conn, it["id"]),
            "text": _text(it, stage, now, label, None if ok else (last or it["first_seen"]))}


def _quiet_now(it, now: datetime) -> bool:
    return it["dismissed_due"] == it["due_date"] or bool(it["quiet_until"] and it["quiet_until"] > store.iso(now))


# ---------------------------------------------------------------- reminders, outlook, readiness

def due_reminders(conn, now, *, label: str = validate.DEFAULT_LANE_LABEL) -> list[dict]:
    """The stage reminders due now (read-only). Deliver each through the existing gated pathway, then
    :func:`mark_reminded`."""
    now = _now(now)
    ensure(conn)
    today, guard = to_local(now).date().isoformat(), store.iso(to_utc(now) - REPEAT_GUARD)
    out = []
    for it in conn.execute("SELECT * FROM planning_dates_items WHERE state = 'open' AND remind = 1").fetchall():
        stage = None if _quiet_now(it, now) else _stage(it, now)
        if stage is None:
            continue
        sent = conn.execute("SELECT stage, due_date, local_date, at FROM planning_dates_reminders WHERE item_id = ?",
                            (it["id"],)).fetchall()
        if any((s["stage"], s["due_date"]) == (stage, it["due_date"]) or s["local_date"] == today or (
                s["at"] >= guard and RANK[s["stage"]] >= RANK[stage]) for s in sent):
            continue
        out.append(_view(conn, it, stage, now, label))
    out.sort(key=lambda r: (-RANK[r["stage"]], r["due_date"], r["due_at"] or "", r["key"]))
    return out


def mark_reminded(conn, reminder: dict, now, outcome: str = "sent", *, channel: str = "reminder") -> bool:
    """Record a delivered reminder (idempotent). ``outcome`` outside :data:`DELIVERED` (refused / held) consumes
    nothing, so a later tick may try again. -> True when newly recorded."""
    now = _now(now)
    with _sp(conn):
        if outcome not in DELIVERED:
            _log(conn, reminder.get("item_id"), f"not_delivered:{outcome}", now)
            return False
        n = conn.execute("INSERT OR IGNORE INTO planning_dates_reminders(item_id, stage, due_date, local_date, channel, "
                         "outcome, at) VALUES (?,?,?,?,?,?,?)",
                         (reminder["item_id"], reminder["stage"], reminder["due_date"],
                          to_local(now).date().isoformat(), _code(channel), outcome, store.iso(now))).rowcount
        if n:
            _log(conn, reminder["item_id"], f"reminded:{reminder['stage']}", now)
    return bool(n)


def outlook(conn, now, *, label: str = validate.DEFAULT_LANE_LABEL, limit: int = MAX_LINES) -> dict:
    """Compact morning lines: overdue, today, the next 7 days. A date mentioned on an earlier day with the same due and
    stage collapses into one count line. Read-only; :func:`mark_shown` after delivery."""
    now = _now(now)
    ensure(conn)
    today = to_local(now).date().isoformat()
    entries, collapsed = [], 0
    for it in conn.execute("SELECT * FROM planning_dates_items WHERE state = 'open'").fetchall():
        stage = None if _quiet_now(it, now) else _stage(it, now)
        if stage is None:
            continue
        sig = f"{it['due_date']}|{it['due_at'] or ''}|{stage}"
        if conn.execute("SELECT 1 FROM planning_dates_shown WHERE item_id = ? AND sig = ? AND local_date < ?",
                        (it["id"], sig, today)).fetchone():
            collapsed += 1
            continue
        group = 0 if stage == "overdue" else 1 if stage == "today" else 2
        entries.append(((group, it["due_date"], it["due_at"] or "", it["id"]), it, stage, sig))
    entries.sort(key=lambda e: e[0])
    kept, overflow = entries[:max(0, int(limit))], max(0, len(entries) - max(0, int(limit)))
    views = [(_view(conn, it, stage, now, label), sig) for _, it, stage, sig in kept]
    lines = [v["text"] for v, _ in views]
    if collapsed:
        lines.append(f"Also {collapsed} date{'s' if collapsed > 1 else ''} already mentioned, unchanged.")
    if overflow:
        lines.append(f"Plus {overflow} more within a week.")
    return {"contract": CONTRACT, "lines": lines, "collapsed": collapsed, "overflow": overflow,
            "work": any(v["imessage_only"] for v, _ in views),
            "shown": [{"item_id": v["item_id"], "stage": v["stage"], "due_date": v["due_date"], "sig": sig}
                      for v, sig in views]}


def mark_shown(conn, result: dict, now) -> int:
    """After the outlook was delivered: remember what was shown and consume those stages (no double reminder)."""
    now = _now(now)
    today, at, n = to_local(now).date().isoformat(), store.iso(now), 0
    with _sp(conn):
        for s in result.get("shown") or ():
            conn.execute("INSERT OR REPLACE INTO planning_dates_shown(item_id, local_date, sig) VALUES (?,?,?)",
                         (s["item_id"], today, s["sig"]))
            n += conn.execute("INSERT OR IGNORE INTO planning_dates_reminders(item_id, stage, due_date, local_date, "
                              "channel, outcome, at) SELECT id, ?, ?, ?, 'outlook', 'shown', ? FROM planning_dates_items "
                              "WHERE id = ? AND remind = 1", (s["stage"], s["due_date"], today, at,
                                                              s["item_id"])).rowcount
    return n


def entries(conn, now) -> list[dict]:
    """Read-only, for a caller that renders its own lines (``ruby.planning_outlook``): every open item that is not quiet
    and has a current stage, soonest first. Each is the item row plus ``stage``, ``sig`` (for :func:`mark_shown`),
    ``days``, ``mentions`` (earlier local days it was shown with this same due and stage), ``sources`` (dated sources
    with a live, seen link), ``verified`` / ``since`` (last OK report when stale), ``imessage_only`` and ``refs``."""
    now = _now(now)
    ensure(conn)
    today, out = to_local(now).date().isoformat(), []
    for it in conn.execute("SELECT * FROM planning_dates_items WHERE state = 'open' ORDER BY due_date, coalesce(due_at, ''), "
                           "id").fetchall():
        stage = None if _quiet_now(it, now) else _stage(it, now)
        if stage is None:
            continue
        sig = f"{it['due_date']}|{it['due_at'] or ''}|{stage}"
        mentions = conn.execute("SELECT count(*) FROM planning_dates_shown WHERE item_id = ? AND sig = ? AND local_date < ?",
                                (it["id"], sig, today)).fetchone()[0]
        srcs = [r[0] for r in conn.execute(
            "SELECT DISTINCT source FROM planning_dates_links WHERE item_id = ? AND gone_at IS NULL AND last_seen IS NOT "
            "NULL AND source IN (%s) ORDER BY source" % ",".join("?" * len(DATED_SOURCES)), (it["id"], *DATED_SOURCES))]
        ok, last = _verified(conn, it, now)
        out.append({**dict(it), "stage": stage, "sig": sig, "days": _days(it, now), "mentions": mentions,
                    "sources": srcs, "verified": ok, "since": None if ok else (last or it["first_seen"]),
                    "imessage_only": it["lane"] == "work" or bool(it["protected"]), "refs": _refs(conn, it["id"])})
    return out


def readiness(conn, now, *, coverage=None, horizons=None) -> dict:
    """Can the dates logic be trusted now? Blockers: a source open items depend on is stale (no OK report for
    :data:`STALE`) or failed this tick. Limitations: short collector horizons (7- / 3-day stages then rely on the
    persisted ledger), failed sources nothing depends on. Read-only apart from the lazy tables."""
    now = _now(now)
    ensure(conn)
    items = conn.execute("SELECT * FROM planning_dates_items WHERE state = 'open'").fetchall()
    by_owner, by_kind, overdue, upcoming = {}, {}, 0, []
    for it in items:
        by_owner[it["owner"]] = by_owner.get(it["owner"], 0) + 1
        by_kind[it["kind"]] = by_kind.get(it["kind"], 0) + 1
        st = _stage(it, now)
        if st == "overdue":
            overdue += 1
        elif st is not None:
            upcoming.append((it["due_date"], it["due_at"] or "", st))
    dep = {r[0]: r[1] for r in conn.execute(
        "SELECT l.source, count(DISTINCT l.item_id) FROM planning_dates_links l JOIN planning_dates_items i ON i.id = l.item_id "
        "WHERE i.state = 'open' AND l.gone_at IS NULL GROUP BY l.source")}
    last = {r[0]: r[1] for r in conn.execute("SELECT source, last_ok_at FROM planning_dates_sources")}
    blockers, limits = set(), set()
    fresh = store.iso(to_utc(now) - STALE)
    for src in DATED_SOURCES:
        if dep.get(src) and (last.get(src) is None or last[src] < fresh):
            blockers.add(f"stale:{src}")
    for c in coverage or ():
        if isinstance(c, dict) and c.get("source") in DATED_SOURCES and not c.get("ok"):
            (blockers if dep.get(c["source"]) else limits).add(f"failed:{c['source']}")
    for src, h in (horizons or {}).items():
        if float(h) < HORIZON_DAYS * 24:
            limits.add(f"short_horizon:{_code(src)}")
    upcoming.sort()
    return {"contract": CONTRACT, "ready": not blockers, "blockers": sorted(blockers), "limitations": sorted(limits),
            "open": len(items), "by_owner": by_owner, "by_kind": by_kind, "overdue": overdue,
            "next": {"stage": upcoming[0][2], "due_date": upcoming[0][0]} if upcoming else None}
