"""Wake gate (spec §5). Code decides *whether* the model is asked; the model never does time arithmetic.

Wake when any holds (reasons are reported in this fixed order):
- ``first_run``           no successfully judged state yet;
- ``material_change``     the normalized decision hash (``snapshot._normalize``, stably ordered) differs;
- ``time_bucket``         an item entered a bucket it was not in at the last successful judgment:
                          event ≤ 2 h / ≤ 60 min, leave-by reached (travel ``depart_by``), task due today / overdue,
                          bill due ≤ 3 d / today / overdue (eligible register rows only);
- ``band_transition``     the band differs from the last judged band;
- ``not_before_reached``  a deferred item's ``not_before`` fell in (last judged, now];
- ``source_recovery``     a source that had failed at the last judgment is healthy again;
- ``profile_changed`` / ``rules_changed``  learned-profile hash or prompt/rules version differs;
- ``max_silence``         ≥ ``max_silence_s`` (default 3 h) real time since the last judgment, in an active band;
- ``real_change``         issue #24, only with ``real_only`` (the trusted Controls level is Max), where it replaces
                          ``material_change`` and ``profile_changed``: a new or changed record that can be a reason to
                          speak up (:func:`real_change`). Other changes are kept for the next judgment: the state is
                          not persisted, so none is lost, and ``max_silence`` picks them up;
- ``time_near``           also only with ``real_only``: a leave-by is reached, or an event or timed task starts or is due
                          within the hour. At every such check, so choosing another item first never loses it;
                          the tick drops it when every such item is held back (already covered).
Otherwise the tick is ``gated_silent`` with reason ``no_change``.

All elapsed-time comparisons run in UTC (``schedule.to_utc``); "today" is the local calendar date. The gate only
reads: the returned ``state`` is persisted by the tick **only after a successful judgment**, so a skipped or failed
tick never consumes eligibility (``last_evaluated_hash`` = ``state["hash"]``).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from . import snapshot
from .schedule import current_zone, to_local, to_utc
from .store import iso

MAX_SILENCE_S = 3 * 3600
SLOT_SLACK_S = 300          # the checks run on a 30 min grid; a judgment ends up to minutes after its own check began
BUCKETS = ("event_2h", "event_60m", "leave_by", "task_due_today", "task_overdue", "bill_due_3d", "bill_due_today",
           "bill_overdue")
TASK_SOURCES = ("todoist", "reminders", "session_scan")
# runtime6: a provider-neutral task source (``ruby.task_sources`` ``task_<16 hex>``) gets the same task buckets
NEUTRAL_TASK_SOURCE = re.compile(r"task_[0-9a-f]{16}", re.ASCII)


def is_task_source(src) -> bool:
    return src in TASK_SOURCES or (isinstance(src, str) and NEUTRAL_TASK_SOURCE.fullmatch(src) is not None)
TRAVEL_SOURCES = ("travel", "almanac_travel", "osrm_estimate")
REASONS = ("first_run", "material_change", "time_bucket", "band_transition", "not_before_reached", "source_recovery",
           "profile_changed", "rules_changed", "max_silence", "real_change",
           "time_near")


@dataclass
class Gate:
    wake: bool
    reasons: list
    state: dict
    changed: set = field(default_factory=set)


def parse_when(value) -> tuple[datetime | None, date | None]:
    """ISO text -> (aware datetime, None) for timed values, (None, date) for date-only; naive = local wall clock."""
    if value is None or value == "":
        return None, None
    text = str(value)
    try:
        if len(text) <= 10:
            return None, date.fromisoformat(text)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None, None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=current_zone())
    return dt, None


def _minutes(a: datetime, b: datetime) -> int:
    """Real minutes from ``b`` to ``a`` (UTC arithmetic, DST-safe)."""
    return int((to_utc(a) - to_utc(b)).total_seconds() // 60)


def item_time(rec: dict, by_ref: dict | None = None) -> datetime | None:
    """The instant an item is about (event start, travel's event start, timed due), for expiry and minutes."""
    src = rec.get("source")
    if src == "calendar" and not rec.get("all_day"):
        return parse_when(rec.get("start"))[0]
    if src in TRAVEL_SOURCES:
        ev = (by_ref or {}).get(rec.get("event_ref"))
        return parse_when(ev.get("start"))[0] if ev else None
    if is_task_source(src):
        return parse_when(rec.get("due"))[0]
    return None


def _buckets(rec: dict, now: datetime, today: date, by_ref: dict) -> list[str]:
    src = rec.get("source")
    out: list[str] = []
    if src == "calendar":
        start = None if rec.get("all_day") else parse_when(rec.get("start"))[0]
        if start is not None:
            m = (to_utc(start) - to_utc(now)).total_seconds() / 60
            if 0 < m <= 60:
                out.append("event_60m")
            elif 60 < m <= 120:
                out.append("event_2h")
    elif src in TRAVEL_SOURCES:
        depart = parse_when(rec.get("depart_by"))[0]
        start = item_time(rec, by_ref)
        if depart is not None and to_utc(depart) <= to_utc(now) and (start is None or to_utc(start) > to_utc(now)):
            out.append("leave_by")
    elif is_task_source(src):
        dt, d = parse_when(rec.get("due"))
        if dt is not None:
            if to_utc(dt) < to_utc(now) or rec.get("overdue"):
                out.append("task_overdue")
            elif to_local(dt).date() == today:
                out.append("task_due_today")
        elif d is not None:
            if d < today or rec.get("overdue"):
                out.append("task_overdue")
            elif d == today:
                out.append("task_due_today")
    elif src == "bills" and rec.get("eligible"):
        _, d = parse_when(rec.get("next_due"))
        if d is not None:
            if d < today:
                out.append("bill_overdue")
            elif d == today:
                out.append("bill_due_today")
            elif d <= today + timedelta(days=3):
                out.append("bill_due_3d")
    return out


def annotate(records: list, now: datetime) -> dict:
    """ref -> {"buckets": [...], "minutes_until": int|None} computed in code for every record."""
    today = to_local(now).date()
    by_ref = {r.get("ref"): r for r in records}
    out = {}
    for r in records:
        t = item_time(r, by_ref)
        out[r.get("ref")] = {"buckets": _buckets(r, now, today, by_ref),
                             "minutes_until": _minutes(t, now) if t is not None else None}
    return out


def time_critical(annotation: dict | None) -> bool:
    """Spec §7: a leave-by or an event within the hour (code-computed; the model's flag is ignored)."""
    return bool(annotation) and bool({"leave_by", "event_60m"} & set(annotation["buckets"]))


def record_hash(rec: dict) -> str:
    return hashlib.sha256(json.dumps(snapshot._normalize(rec), sort_keys=True, separators=(",", ":"),
                                     default=str).encode()).hexdigest()[:16]


def real_change(rec: dict) -> bool:
    """Issue #24: can this new or changed record be a reason to speak up at Max? Tasks, calendar events and bills; mail
    that is flagged or looks like it needs a reply; a noted commitment, idea or intake item only when it has a due date.
    Routine mail, notes, weather, travel times (a reached leave-by is a ``time_bucket``) and removed records are not."""
    src = rec.get("source")
    if src == "mail":
        return bool(rec.get("flagged") or rec.get("needs_reply") or rec.get("mail_check"))   # issue #28: a find
    if src in ("calendar", "bills") or (is_task_source(src) and src != "session_scan"):
        return True
    return src not in snapshot.DECISION_FIELDS and src not in TRAVEL_SOURCES and bool(rec.get("due"))


def near(annotations: dict) -> set:
    """Refs whose time is close: a reached leave-by, or an event or timed task within the next hour."""
    return {ref for ref, a in annotations.items() if "leave_by" in a["buckets"]
            or (a["minutes_until"] is not None and 0 <= a["minutes_until"] <= 60)}


def _failed(coverage) -> list[str]:
    return sorted(c["source"] for c in coverage or [] if isinstance(c, dict) and not c.get("ok"))


def evaluate(prev: dict | None, *, records: list, coverage, now: datetime, band: str | None, profile_hash: str,
             rules_version: str, deferred=(), max_silence_s: float = MAX_SILENCE_S, real_only: bool = False) -> Gate:
    ann = annotate(records, now)
    bucket_keys = sorted(f"{ref}|{b}" for ref, a in ann.items() for b in a["buckets"])
    rhashes = {r.get("ref"): record_hash(r) for r in records}
    state = {"hash": snapshot.decision_hash(records), "buckets": bucket_keys, "band": band,
             "profile_hash": profile_hash, "rules_version": rules_version, "failed_sources": _failed(coverage),
             "evaluated_at": iso(now), "record_hashes": rhashes}
    if prev is None:
        return Gate(True, ["first_run"], state, set(rhashes))
    old = prev.get("record_hashes") or {}
    changed = {ref for ref, h in rhashes.items() if old.get(ref) != h}
    last = datetime.fromisoformat(prev["evaluated_at"])
    reasons = []
    if state["hash"] != prev.get("hash") and not real_only:
        reasons.append("material_change")
    if set(bucket_keys) - set(prev.get("buckets") or []):
        reasons.append("time_bucket")
    if band != prev.get("band"):
        reasons.append("band_transition")
    if any(to_utc(last) < to_utc(nb) <= to_utc(now) for nb in deferred):
        reasons.append("not_before_reached")
    if set(prev.get("failed_sources") or []) - set(state["failed_sources"]):
        reasons.append("source_recovery")
    if profile_hash != prev.get("profile_hash") and not real_only:
        reasons.append("profile_changed")
    if rules_version != prev.get("rules_version"):
        reasons.append("rules_changed")
    slack = SLOT_SLACK_S if real_only else 0     # at Max a check a few seconds early must not wait for the next one
    if band is not None and (to_utc(now) - to_utc(last)).total_seconds() >= max_silence_s - slack:
        reasons.append("max_silence")
    if real_only and any(r.get("ref") in changed and real_change(r) for r in records):
        reasons.append("real_change")
    if real_only and near(ann):
        reasons.append("time_near")
    if not reasons:
        return Gate(False, ["no_change"], state, changed)
    return Gate(True, reasons, state, changed)
