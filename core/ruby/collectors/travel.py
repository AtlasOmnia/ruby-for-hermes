"""Travel time to located events: Almanac ``travel`` (Apple Maps) first, OSRM marked estimate second, else
``minutes: null`` with a reason. Bounded by one total time budget.

Privacy: the home address is never sent anywhere — Almanac resolves "home" itself and returns only the
label. The OSRM fallback geocodes event locations only, and only for lanes in ``osrm.lanes`` (default
personal + business; WORK locations never go to a public geocoder). A home origin for OSRM exists only if the
user configured ``osrm.home_coords``, and is rounded to ``coord_decimals`` (default 2 ≈ 1 km) before use.
Origin rule (spec §12.3): previous in-person event the same day ending at most 3 h before, else home.
"""
from __future__ import annotations

import math
import time
import urllib.parse
from datetime import datetime, timedelta

from ..schedule import to_local, to_utc
from . import base
from .almanac import AlmanacError

SOURCE = "travel"
PREV_WINDOW = timedelta(hours=3)
FALLBACK_REASONS = {"eta_error", "not_estimated"}
NOMINATIM = "https://nominatim.openstreetmap.org/search"
OSRM = "https://router.project-osrm.org/route/v1"
OSRM_PROFILES = {"driving": "driving", "walking": "foot", "cycling": "bike"}


def _dt(s) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(s))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else None


def _in_person(e: dict) -> bool:
    return (not e.get("all_day")) and bool(e.get("location")) and not e.get("virtual") and _dt(e.get("start")) is not None


def _previous(ev: dict, events: list) -> dict | None:
    start = to_utc(_dt(ev["start"]))
    best = None
    for e in events:
        if e is ev or not _in_person(e):
            continue
        end = _dt(e.get("end"))
        if end is None or to_local(end).date() != to_local(start).date():
            continue
        end = to_utc(end)
        if start - PREV_WINDOW <= end <= start and (best is None or end > to_utc(_dt(best["end"]))):
            best = e
    return best


def collect(cfg: dict, now: datetime, events: list, *, almanac, geocode, route, clock=time.monotonic) -> base.Result:
    def body() -> base.Result:
        base.admit(cfg)
        deadline = clock() + float(cfg.get("budget_s", 25))
        fetched = base.stamp(now)
        now_utc = to_utc(now)
        cands = sorted((e for e in events if _in_person(e) and to_utc(_dt(e["start"])) > now_utc),
                       key=lambda e: (to_utc(_dt(e["start"])), e["ref"]))[: int(cfg.get("max_events", 8))]
        if not cands:
            return base.Result([], base.coverage(SOURCE, True, None, 0))

        items, primary_error, truncated = {}, None, False
        try:
            horizon = float(cfg.get("horizon_h", 24))
            if not 0 < horizon <= 192:
                return base.failed(SOURCE, "invalid_window")
            end = to_utc(now) + timedelta(hours=horizon)
            doc = almanac({"op": "travel", "start": base.local_iso(now), "end": base.local_iso(end), "limit": 25},
                          timeout=max(1.0, min(25.0, deadline - clock())))
            truncated = bool(doc.get("truncated"))
            for it in doc.get("items") or []:
                ev = (it or {}).get("event") or {}
                items[(str(ev.get("id")), str(ev.get("occurrence")))] = it
        except AlmanacError as exc:
            if exc.code in ("no_access", "denied", "permission_denied"):
                return base.failed(SOURCE, f"almanac_{exc.code}")
            primary_error = "almanac_unsupported" if exc.unsupported else f"almanac_{exc.code}"

        osrm = cfg.get("osrm") or {}
        geo_cache: dict = {}
        records = []

        def rec(ev, src, minutes=None, depart_by=None, provider=None, origin_kind=None, reason=None):
            records.append(base.record(ev["lane"], src, "travel:" + ev["ref"], fetched, event_id=ev["event_id"],
                                       event_ref=ev["ref"], minutes=minutes, depart_by=depart_by,
                                       provider=provider, origin_kind=origin_kind, reason=reason))

        def geo(query):
            if query not in geo_cache:
                geo_cache[query] = geocode(query, timeout=max(1.0, min(10.0, deadline - clock())))
            return geo_cache[query]

        def fallback(ev, why):
            if not isinstance(osrm, dict) or osrm.get("enabled") is not True:
                return rec(ev, SOURCE, reason=why)
            lanes = set(osrm.get("lanes", ["personal", "business"])) & {"personal", "business"}
            if ev["lane"] not in lanes:
                return rec(ev, SOURCE, reason="osrm_lane_disallowed")
            prev = _previous(ev, events)
            if prev is not None and prev["lane"] in lanes:
                if str(prev["location"]).casefold() == str(ev["location"]).casefold():
                    return rec(ev, SOURCE, reason="already_there")
                origin_kind, origin_query, origin = "previous_event", prev["location"], None
            elif osrm.get("home_coords"):
                d = int(osrm.get("coord_decimals", 2))
                hc = osrm["home_coords"]
                origin_kind, origin_query, origin = "home", None, (round(hc["lat"], d), round(hc["lon"], d))
            else:
                return rec(ev, SOURCE, reason="no_origin")
            try:
                if clock() >= deadline:
                    return rec(ev, SOURCE, reason="budget_exhausted")
                if origin is None:
                    origin = geo(origin_query)
                if clock() >= deadline:
                    return rec(ev, SOURCE, reason="budget_exhausted")
                dest = geo(ev["location"])
                if origin is None or dest is None:
                    return rec(ev, SOURCE, reason="osrm_no_geocode")
                if clock() >= deadline:
                    return rec(ev, SOURCE, reason="budget_exhausted")
                seconds = route(origin, dest, osrm.get("mode", "driving"),
                                timeout=max(1.0, min(10.0, deadline - clock())))
            except Exception:  # noqa: BLE001 — network/geocoder failures become a reason
                return rec(ev, SOURCE, reason="osrm_error")
            if seconds is None:
                return rec(ev, SOURCE, reason="osrm_no_route")
            minutes = max(1, math.ceil(float(seconds) / 60))
            depart = base.local_iso(to_utc(_dt(ev["start"])) - timedelta(minutes=minutes))
            return rec(ev, "osrm_estimate", minutes, depart, "osrm_estimate", origin_kind)

        for ev in cands:
            if primary_error:
                fallback(ev, primary_error)
                continue
            it = items.get((ev["event_id"], ev["occurrence"]))
            if it is None:
                # Missing is not consent to geocode a filtered or out-of-window event.
                rec(ev, SOURCE, reason="truncated" if truncated else "not_estimated")
                continue
            tr = it.get("travel")
            if isinstance(tr, dict) and tr.get("minutes") is not None:
                rec(ev, "almanac_travel", int(tr["minutes"]), tr.get("depart_by"), base.clip(tr.get("source"), 30),
                    base.clip(tr.get("origin_kind"), 30))
            elif it.get("reason") in FALLBACK_REASONS:
                fallback(ev, str(it.get("reason")))
            else:
                rec(ev, SOURCE, reason=base.clip(it.get("reason"), 40) or "no_estimate")

        error = "truncated" if truncated else primary_error
        return base.Result(records, base.coverage(SOURCE, error is None, error, len(records)))

    return base.guarded(SOURCE, body)


# ---------- default network providers (OSRM fallback only) ----------

class Nominatim:
    """Event-location geocoder honouring Nominatim's 1 request/second policy."""

    def __init__(self, http):
        self.http, self.last = http, 0.0

    def __call__(self, query: str, timeout: float):
        wait = 1.0 - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.monotonic()
        url = NOMINATIM + "?" + urllib.parse.urlencode({"q": query, "format": "jsonv2", "limit": 1})
        status, doc = self.http(url, {}, timeout)
        if status != 200 or not doc:
            return None
        return float(doc[0]["lat"]), float(doc[0]["lon"])


def make_osrm_route(http):
    def route(origin, dest, mode: str, timeout: float):
        profile = OSRM_PROFILES.get(mode, "driving")
        url = f"{OSRM}/{profile}/{origin[1]},{origin[0]};{dest[1]},{dest[0]}?overview=false&steps=false"
        status, doc = http(url, {}, timeout)
        if status != 200 or not doc or doc.get("code") != "Ok" or not doc.get("routes"):
            return None
        return float(doc["routes"][0]["duration"])
    return route
