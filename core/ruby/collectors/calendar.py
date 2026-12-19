"""Calendar collector: Almanac ``find`` from local midnight today through now + horizon (default 24 h).

Lane per event from config (calendar title, then account title); ``ignore`` drops a calendar. All-day
events are markers (``busy`` False). Per-lane field policy (spec §4): WORK events keep only
time/place/title (+ ids for travel lookup and a derived ``virtual`` flag); the PHI scrub of those
fields happens before any output in S4.

R6 r4 (review R3 finding 2): :func:`collect_places` is a place-only pass for the validator's place
denylist (``ruby.validate.place_denylist``): the same Almanac ``find`` and lane mapping over a wider window (local
midnight 7 days back to now + 30 days), keeping ONLY the location string of each WORK-lane event -- no title, time, id
or any other field is returned. Never part of a snapshot or a prompt.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta

from ..schedule import local_day_bounds, to_local, to_utc
from . import base
from .almanac import AlmanacError

SOURCE = "calendar"
PLACES_SOURCE = "calendar_places"
PLACES_PAST_DAYS, PLACES_AHEAD_DAYS, PLACES_LIMIT = 7, 30, 2000
_VIRTUAL = re.compile(r"https?://|zoom|teams|meet\.google|webex|facetime|online|virtual|remote", re.I)


def is_virtual(location: str | None) -> bool:
    return bool(location) and bool(_VIRTUAL.search(location))


def event_ref(event_id: str, occurrence: str) -> str:
    return "cal:" + hashlib.sha256(f"{event_id}|{occurrence}".encode()).hexdigest()[:16]


def window(now: datetime, horizon_h: float) -> tuple[str, str]:
    start, _ = local_day_bounds(now)
    end = to_utc(now) + timedelta(hours=horizon_h)  # real hours (DST-safe), shown in local time
    return to_local(start).isoformat(timespec="seconds"), to_local(end).isoformat(timespec="seconds")


def _confirmed(event: dict) -> bool:
    """Positive provider evidence only; busy is a separate availability signal."""
    return ((event.get("status") == "confirmed" or event.get("confirmed") is True)
            and ("status" not in event or event["status"] == "confirmed")
            and ("confirmed" not in event or event["confirmed"] is True)
            and not event.get("cancelled") and not event.get("canceled") and not event.get("tentative"))


def _record(e: dict, lane: str, fetched: str) -> dict:
    eid, occ = str(e.get("id") or ""), str(e.get("occurrence") or e.get("start") or "")
    all_day = bool(e.get("allDay"))
    location = base.clip(e.get("location"))
    fields = {
        "event_id": eid, "occurrence": occ, "title": base.clip(e.get("title")),
        "start": e.get("start"), "end": e.get("end"), "all_day": all_day, "busy": not all_day,
        "location": location, "virtual": is_virtual(location),
    }
    if _confirmed(e) and e.get("busy", True) is True and e.get("availability") not in ("free", "tentative"):
        fields["confirmed"] = True
    if all_day:
        # Preserve the Mac's inclusive calendar days independently of occurrence identity.
        for key, field in (("startDate", "start_date"), ("endDate", "end_date")):
            day = e.get(key)
            if isinstance(day, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
                fields[field] = day
    if lane != "work":
        fields["calendar"] = base.clip(e.get("calendar"), 80)
        fields["recurring"] = bool(e.get("recurring"))
    return base.record(lane, SOURCE, event_ref(eid, occ), fetched, **fields)


def collect(cfg: dict, now: datetime, *, almanac) -> base.Result:
    def body() -> base.Result:
        base.admit(cfg)
        start, end = window(now, cfg.get("horizon_h", 24))
        try:
            doc = almanac({"op": "find", "start": start, "end": end, "limit": int(cfg.get("limit", 300))},
                          timeout=float(cfg.get("timeout_s", 30)))
        except AlmanacError as exc:
            return base.failed(SOURCE, exc.code)
        events = doc.get("events")
        if not isinstance(events, list):
            return base.failed(SOURCE, "bad_result")
        fetched = base.stamp(now)
        default = cfg.get("unmapped_lane", base.STRICT_LANE)
        records = []
        for e in events:
            if not isinstance(e, dict):
                continue
            lane = base.resolve_lane([e.get("calendar")], cfg.get("lanes", {}), "")
            if not lane:
                lane = base.resolve_lane([e.get("account")], cfg.get("accounts", {}), default)
            if lane == base.IGNORE:
                continue
            records.append(_record(e, lane, fetched))
        records.sort(key=lambda r: (r["start"] or "", r["ref"]))
        if doc.get("truncated"):
            return base.Result(records, base.coverage(SOURCE, False, "truncated", len(records)))
        return base.Result(records, base.coverage(SOURCE, True, None, len(records)))

    return base.guarded(SOURCE, body)


def places_window(now: datetime) -> tuple[str, str]:
    start, _ = local_day_bounds(now)
    start = to_utc(start) - timedelta(days=PLACES_PAST_DAYS)
    end = to_utc(now) + timedelta(days=PLACES_AHEAD_DAYS)
    return to_local(start).isoformat(timespec="seconds"), to_local(end).isoformat(timespec="seconds")


def collect_places(cfg: dict, now: datetime, *, almanac) -> base.Result:
    """R6 r4: the location strings of the WORK-lane events in :func:`places_window` (records ``{"place": str}``, unique,
    nothing else). Same lane mapping as :func:`collect`; ``ignore`` calendars are skipped."""
    def body() -> base.Result:
        base.admit(cfg)
        start, end = places_window(now)
        try:
            doc = almanac({"op": "find", "start": start, "end": end, "limit": PLACES_LIMIT},
                          timeout=float(cfg.get("timeout_s", 30)))
        except AlmanacError as exc:
            return base.failed(PLACES_SOURCE, exc.code)
        events = doc.get("events")
        if not isinstance(events, list):
            return base.failed(PLACES_SOURCE, "bad_result")
        default = cfg.get("unmapped_lane", base.STRICT_LANE)
        places: list[str] = []
        for e in events:
            if not isinstance(e, dict):
                continue
            lane = base.resolve_lane([e.get("calendar")], cfg.get("lanes", {}), "")
            if not lane:
                lane = base.resolve_lane([e.get("account")], cfg.get("accounts", {}), default)
            if lane != "work":
                continue
            loc = base.clip(e.get("location"))
            if isinstance(loc, str) and loc.strip() and loc not in places:
                places.append(loc)
        out = [{"place": p} for p in places]
        if doc.get("truncated"):
            return base.Result(out, base.coverage(PLACES_SOURCE, False, "truncated", len(out)))
        return base.Result(out, base.coverage(PLACES_SOURCE, True, None, len(out)))

    return base.guarded(PLACES_SOURCE, body)
