"""Handling markers: the user told Ruby in conversation that they are on a task (tick focus, Fix 2).

A marker says "the user is handling ``item_ref`` until ``until``": ``state`` is ``doing`` / ``done`` / ``later``,
``source`` is ``chat`` (Ruby's chat agent, through ``ruby_handling.py``) or ``reply`` (an exact "on it" / "done" reply
bound to one of Ruby's offer messages, ``ruby.feedback``). While a marker is active:

- the tick holds the item back from the judge (``judge_tick._held_back``: listed under NOT NOW, never offered),
- the delivery gate drops an offer whose topic includes it (reason ``handling``; after HOLD, before cooldown/caps),
- the Daily Rhythm leaves it out of the brief / midday inputs and the wrap's open ("slid") list
  (``rhythm._drop_handled``; never moved to the wrap's "done" list),
- follow-ups and Day Driver checks leave it alone (``followups.leave_alone`` -> ``handling``; a ``later`` marker only
  defers a waiting follow-up, it never closes it).

Default ``until``: the end of today's hours, except ``done``: 7 days, released earlier by the tick (:func:`settle`) as
soon as the item leaves its source (a completed Todoist task) or its due date moves (a completed recurring task).

A marker only ever adds suppression: it never lifts STOP / HOLD / Pause, the hours gate, the send floor or any cap.
"done" never completes anything in Todoist; it only marks the item handled.

The table is created lazily by the writer (``CREATE TABLE IF NOT EXISTS``); the store's ``user_version`` is unchanged,
so readers (the tick) see "no markers" until the first one is written and older code simply ignores the table.
Every function is deterministic given ``now``; nothing here reads text content of any record.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from . import hours as H
from . import store
from .schedule import to_utc

STATES = ("doing", "done", "later")
SOURCES = ("chat", "reply")
MAX_DAYS = 7
NOTE_MAX = 200
REF_MAX = 200
# a Ruby record ref: "<source>:<id>" with optional further ":" parts, as the collectors build them (todoist:<id>,
# cal:<hash>, travel:cal:<hash>, reminder:<id>, bill:<hash>, weather:<ISO time with offset> = 4 more ":" parts,
# note:<kind>:<hash>, mail:<rowid>, ext:<source>:<ref>). Spaces, quotes and angle brackets are never accepted.
REF_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}(?::[A-Za-z0-9_.@+/=%~-]{1,160}){1,6}$")
TODOIST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

DDL = """
CREATE TABLE IF NOT EXISTS handling (
    id INTEGER PRIMARY KEY,
    item_ref TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('doing','done','later')),
    set_at TEXT NOT NULL,
    until TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('chat','reply')),
    note TEXT,
    cleared_at TEXT,
    cleared_by TEXT
);
CREATE INDEX IF NOT EXISTS handling_ref ON handling(item_ref);
"""


class HandlingError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def ensure(conn) -> None:
    conn.executescript(DDL)


def present(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'handling'").fetchone() is not None


def normalize_ref(ref: str | None = None, *, todoist: str | None = None) -> str:
    if todoist is not None:
        tid = str(todoist).strip()
        if not TODOIST_ID_RE.match(tid):
            raise HandlingError("bad_ref")
        return f"todoist:{tid}"
    ref = str(ref or "").strip()
    if len(ref) > REF_MAX or not REF_RE.match(ref):
        raise HandlingError("bad_ref")
    return ref


def known_ref(conn, ref: str) -> bool:
    """The ref is something Ruby has seen: its latest tick snapshot, an offer, item history, a thread item, a candidate
    or an offer topic. A ref Ruby never saw is refused (a typo would otherwise silently suppress nothing)."""
    probes = (("SELECT 1 FROM offers WHERE item_ref = ? LIMIT 1", "offers"),
              ("SELECT 1 FROM item_history WHERE ref = ? LIMIT 1", "item_history"),
              ("SELECT 1 FROM thread_items WHERE ref = ? LIMIT 1", "thread_items"),
              ("SELECT 1 FROM candidates WHERE item_ref = ? LIMIT 1", "candidates"),
              ("SELECT 1 FROM offer_topics WHERE topic = ? LIMIT 1", "offer_topics"))
    for sql, _table in probes:
        try:
            if conn.execute(sql, (ref,)).fetchone() is not None:
                return True
        except Exception:  # noqa: BLE001 — an older store without the table: try the next probe
            continue
    try:
        row = conn.execute("SELECT records FROM tick_snapshots ORDER BY captured_at DESC LIMIT 1").fetchone()
    except Exception:  # noqa: BLE001
        row = None
    if row is not None:
        try:
            recs = json.loads(row[0])
        except (TypeError, ValueError):
            recs = []
        return any(isinstance(r, dict) and r.get("ref") == ref for r in recs if isinstance(recs, list))
    return False


def default_until(hours_doc: dict | None, now: datetime, state: str | None = None) -> datetime:
    """End of the user's day: today's v4 hours end while it is still ahead, else local midnight (the hours zone).
    ``done``: ``MAX_DAYS`` from now (the tick releases it once the item is completed or gone, :func:`settle`)."""
    if state == "done":
        return to_utc(now) + timedelta(days=MAX_DAYS)
    h = hours_doc or H.legacy_hours()
    end = H.today_end(h, now)
    if end is not None and to_utc(end) > to_utc(now):
        return end
    d = H.local(h, now).date() + timedelta(days=1)
    return H.instant(h["timezone"], d, 0)


_REL = re.compile(r"^\+(\d{1,3})(h|m)$")
_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def parse_until(text: str | None, now: datetime, hours_doc: dict | None, state: str | None = None) -> datetime:
    h = hours_doc or H.legacy_hours()
    if text is None or str(text).strip() == "":
        return default_until(h, now, state)
    t = str(text).strip()
    m = _REL.match(t)
    if m:
        n = int(m.group(1))
        return to_utc(now) + (timedelta(hours=n) if m.group(2) == "h" else timedelta(minutes=n))
    m = _HHMM.match(t)
    if m:
        return H.instant(h["timezone"], H.local(h, now).date(), int(m.group(1)) * 60 + int(m.group(2)))
    try:
        dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
    except ValueError:
        raise HandlingError("bad_until") from None
    if dt.tzinfo is None:
        raise HandlingError("bad_until")
    return dt


def _row(r) -> dict:
    return {k: r[k] for k in ("id", "item_ref", "state", "set_at", "until", "source", "note", "cleared_at",
                              "cleared_by")}


def mark(conn, ref: str, *, now: datetime, state: str = "doing", until=None, source: str = "chat",
         note: str | None = None, hours_doc: dict | None = None, require_known: bool = True) -> dict:
    """Write one active marker for ``ref`` (an earlier active one on the same ref is cleared ``replaced``)."""
    ref = normalize_ref(ref)
    if state not in STATES:
        raise HandlingError("bad_state")
    if source not in SOURCES:
        raise HandlingError("bad_source")
    if note is not None:
        note = " ".join(str(note).split())
        if len(note) > NOTE_MAX:
            raise HandlingError("note_too_long")
        note = note or None
    end = until if isinstance(until, datetime) else parse_until(until, now, hours_doc, state)
    if to_utc(end) <= to_utc(now):
        raise HandlingError("until_past")
    if to_utc(end) - to_utc(now) > timedelta(days=MAX_DAYS):
        raise HandlingError("until_too_far")
    if require_known and not known_ref(conn, ref):
        raise HandlingError("unknown_ref")
    ensure(conn)
    at = store.iso(to_utc(now))
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("UPDATE handling SET cleared_at = ?, cleared_by = 'replaced' WHERE item_ref = ? "
                     "AND cleared_at IS NULL AND julianday(until) > julianday(?)", (at, ref, at))
        cur = conn.execute("INSERT INTO handling(item_ref, state, set_at, until, source, note) VALUES (?,?,?,?,?,?)",
                           (ref, state, at, store.iso(to_utc(end)), source, note))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return _row(conn.execute("SELECT * FROM handling WHERE id = ?", (cur.lastrowid,)).fetchone())


def clear(conn, ref: str | None, *, now: datetime, everything: bool = False, by: str = "chat") -> int:
    if not present(conn):
        return 0
    at = store.iso(to_utc(now))
    if everything:
        return conn.execute("UPDATE handling SET cleared_at = ?, cleared_by = ? WHERE cleared_at IS NULL "
                            "AND julianday(until) > julianday(?)", (at, by, at)).rowcount
    ref = normalize_ref(ref)
    return conn.execute("UPDATE handling SET cleared_at = ?, cleared_by = ? WHERE item_ref = ? AND cleared_at IS NULL "
                        "AND julianday(until) > julianday(?)", (at, by, ref, at)).rowcount


def active(conn, now: datetime) -> dict:
    """ref -> marker row for every active marker (not cleared, until in the future). No table -> {}."""
    if not present(conn):
        return {}
    at = store.iso(to_utc(now))
    out = {}
    for r in conn.execute("SELECT * FROM handling WHERE cleared_at IS NULL AND julianday(until) > julianday(?) "
                          "ORDER BY id", (at,)):
        out[r["item_ref"]] = _row(r)
    return out


DUE_FIELDS = ("due", "next_due")


def _due(rec: dict | None):
    return tuple((rec or {}).get(k) for k in DUE_FIELDS)


def settle(conn, records: list, coverage, now: datetime) -> int:
    """Tick: release ``done`` markers whose item is completed. A marker is cleared (``cleared_by`` ``gone``) when its
    source reported successfully and the item is no longer in it, or (``moved``) when its due date differs from the
    last tick snapshot captured before the marker was set (a recurring task completed). Sources that failed or are not
    collected are left alone; the 7-day ``until`` still ends the marker. Never creates the table; returns the count."""
    if not present(conn):
        return 0
    at = store.iso(to_utc(now))
    done = [r for r in conn.execute("SELECT * FROM handling WHERE state = 'done' AND cleared_at IS NULL "
                                    "AND julianday(until) > julianday(?) ORDER BY id", (at,))]
    if not done:
        return 0
    ok = {c.get("source") for c in coverage or [] if isinstance(c, dict) and c.get("ok")}
    cur = {r.get("ref"): r for r in records or [] if isinstance(r, dict)}
    n = 0
    for m in done:
        ref, why = m["item_ref"], None
        if ref in cur:
            snap = conn.execute("SELECT records FROM tick_snapshots WHERE captured_at <= ? ORDER BY captured_at DESC "
                                "LIMIT 1", (m["set_at"],)).fetchone()
            try:
                then = next((r for r in json.loads(snap[0]) if isinstance(r, dict) and r.get("ref") == ref), None) \
                    if snap is not None else None
            except (TypeError, ValueError):
                then = None
            if then is not None and _due(then) != _due(cur[ref]):
                why = "moved"
        elif ref.split(":", 1)[0] in ok:
            why = "gone"
        if why:
            n += conn.execute("UPDATE handling SET cleared_at = ?, cleared_by = ? WHERE id = ? AND cleared_at IS NULL",
                              (at, why, m["id"])).rowcount
    return n


def active_for(conn, keys, now: datetime) -> dict | None:
    """The active marker on any of ``keys`` (an offer's topic keys), or None."""
    keys = [k for k in (keys or []) if isinstance(k, str)]
    if not keys:
        return None
    act = active(conn, now)
    return next((act[k] for k in keys if k in act), None)


def describe(row: dict, tz_name: str | None = None) -> str:
    """One plain-language line for a marker (for Ruby's chat and the operator)."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(tz_name) if tz_name else None
    until = datetime.fromisoformat(row["until"])
    until = until.astimezone(tz) if tz else until
    what = {"doing": "you're on it", "done": "you said it's done", "later": "you're doing it later"}[row["state"]]
    note = f" ({row['note']})" if row.get("note") else ""
    when = f"{until.strftime('%a')} {until.hour % 12 or 12}:{until.strftime('%M %p')}"  # no "%-I" (Windows CRT)
    if row["state"] == "done":
        return f"{row['item_ref']}: {what}; I won't bring it up until it's closed, or {when} at the latest{note}"
    return f"{row['item_ref']}: {what}; I won't bring it up until {when}{note}"
