"""Google Calendar collector (Beta 4): the primary calendar through the hosted ``EVENTS_LIST`` connector.

Same window, record shape and source name (``calendar``) as the Almanac collector (:mod:`.calendar`), so the snapshot
treats it as the first-class calendar: any failure, timeout, malformed page or partial answer is a coverage failure with
no records (the snapshot then skips the tick). ``read`` is injected (``hosted_read.read`` in production, a fake in
tests) and called only with :data:`TOOL`; this module never routes travel or calls any other tool.

Request: ``calendarId=primary``, recurring series expanded (``singleEvents``), cancelled events excluded
(``showDeleted`` false; any that still arrive are dropped), times rendered in the Ruby zone and normalised to local
ISO, a partial-response ``fields`` selector that never asks for descriptions, organizers, attachments or attendee
identities: attendees are requested only as ``attendees(self,responseStatus)`` and read only to find the account's own
answer. An event the account declined is dropped (never busy, never output); a malformed attendee list, or more than one
self entry, rejects the whole answer. No attendee data is kept in a record.
Every record takes the explicit ``connector_lane``. Transparent ("free") and all-day events are not busy. Only an
explicit ``visibility`` of ``default`` / ``public`` (or none) keeps the title and location; private, confidential or any
other value keeps only the time. "Private" therefore means the event's own visibility: an event left at ``default`` on a
calendar whose default is private is not detectable here (the API does not expose that default) and keeps its title.
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime, time as dtime
from typing import Callable

from ..schedule import current_zone, to_local, to_utc
from . import base
from .calendar import SOURCE, _confirmed, event_ref, is_virtual, window

TOOL = "connectors__googlecalendar__EVENTS_LIST"
PROVIDER = "hermes"
CALENDAR_LABEL = "primary"
MAX_PAGES = 10
PAGE_SIZE = 250
FIELDS = ("kind,nextPageToken,items(id,status,summary,location,start,end,transparency,visibility,"
          "recurringEventId,originalStartTime,attendees(self,responseStatus))")
VISIBLE = frozenset({"default", "public"})  # anything else (private, confidential, unknown) keeps only the time
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _settings(cfg) -> tuple[str, str, float, int, float]:
    if not isinstance(cfg, dict) or cfg.get("provider") != PROVIDER:
        raise base.CollectorError("bad_config")
    account, lane, timeout = cfg.get("account"), cfg.get("connector_lane"), cfg.get("timeout_s")
    limit, horizon = cfg.get("limit", 300), cfg.get("horizon_h", 24)
    if (not isinstance(account, str) or not account.strip() or lane not in base.LANES
            or not _num(timeout) or timeout <= 0 or isinstance(limit, bool) or not isinstance(limit, int)
            or limit < 1 or not _num(horizon) or horizon <= 0):
        raise base.CollectorError("bad_config")
    return account, lane, float(timeout), limit, float(horizon)


def _when(v) -> tuple[str, bool]:
    """Google ``{dateTime}`` / ``{date}`` -> (local ISO, all_day). Naive or unparseable values are malformed."""
    if not isinstance(v, dict):
        raise base.CollectorError("bad_result")
    if isinstance(v.get("dateTime"), str):
        try:
            parsed = datetime.fromisoformat(v["dateTime"])
        except ValueError:
            raise base.CollectorError("bad_result") from None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise base.CollectorError("bad_result")
        return to_local(parsed).isoformat(timespec="seconds"), False
    if isinstance(v.get("date"), str):
        try:
            d = date.fromisoformat(v["date"])
        except ValueError:
            raise base.CollectorError("bad_result") from None
        return datetime.combine(d, dtime(0, 0), tzinfo=current_zone()).isoformat(timespec="seconds"), True
    raise base.CollectorError("bad_result")


def _declined(attendees) -> bool:
    """True when the account's own (``self``) attendee entry declined. Malformed or ambiguous lists are rejected."""
    if attendees is None:
        return False
    if not isinstance(attendees, list):
        raise base.CollectorError("bad_result")
    own = []
    for a in attendees:
        if (not isinstance(a, dict) or not isinstance(a.get("self", False), bool)
                or not isinstance(a.get("responseStatus", ""), str)):
            raise base.CollectorError("bad_result")
        if a.get("self") is True:
            own.append(a.get("responseStatus"))
    if len(own) > 1:
        raise base.CollectorError("bad_result")
    return own == ["declined"]


def _record(e: dict, lane: str, fetched: str) -> dict | None:
    if not isinstance(e, dict) or not isinstance(e.get("id"), str) or not e["id"]:
        raise base.CollectorError("bad_result")
    if e.get("status") == "cancelled" or _declined(e.get("attendees")):
        return None
    start, all_day = _when(e.get("start"))
    end, end_all_day = _when(e.get("end"))
    if all_day != end_all_day or to_utc(datetime.fromisoformat(end)) < to_utc(datetime.fromisoformat(start)):
        raise base.CollectorError("bad_result")
    occurrence = start
    if e.get("originalStartTime") is not None:
        occurrence, _ = _when(e.get("originalStartTime"))
    vis = e.get("visibility")
    private = not (vis is None or (isinstance(vis, str) and vis in VISIBLE))
    title = None if private else base.clip(e.get("summary"))
    location = None if private else base.clip(e.get("location"))
    fields = {
        "event_id": e["id"], "occurrence": occurrence, "title": title, "start": start, "end": end,
        "all_day": all_day, "busy": not all_day and e.get("transparency") != "transparent",
        "location": location, "virtual": is_virtual(location),
    }
    # An unresolved invitation can hold busy time without confirming a booking.
    if (_confirmed(e) and e.get("status") == "confirmed"
            and all(a.get("responseStatus") == "accepted" for a in e.get("attendees") or [] if a.get("self"))):
        fields["confirmed"] = True
    if lane != "work":
        fields["calendar"] = CALENDAR_LABEL
        fields["recurring"] = bool(e.get("recurringEventId"))
    return base.record(lane, SOURCE, event_ref(e["id"], occurrence), fetched, **fields)


def collect(cfg: dict, now: datetime, *, read: Callable, clock: Callable[[], float] = time.monotonic) -> base.Result:
    def body() -> base.Result:
        base.admit(cfg)
        account, lane, timeout, limit, horizon = _settings(cfg)
        deadline = clock() + timeout
        start, end = window(now, horizon)
        args = {"calendarId": "primary", "timeMin": start, "timeMax": end, "singleEvents": True,
                "orderBy": "startTime", "showDeleted": False, "timeZone": current_zone().key,
                "maxResults": min(limit, PAGE_SIZE), "fields": FIELDS}
        items: list = []
        token, seen = None, set()
        for _ in range(MAX_PAGES):
            remaining = deadline - clock()
            if remaining <= 0:
                return base.failed(SOURCE, "timeout")
            request = dict(args, pageToken=token) if token else dict(args)
            try:
                doc = read(TOOL, request, account=account, timeout=remaining)
            except base.CollectorError as exc:
                code = exc.code if isinstance(exc.code, str) and _CODE.match(exc.code) else "read_failed"
                return base.failed(SOURCE, code)
            if not isinstance(doc, dict):
                return base.failed(SOURCE, "bad_result")
            page = doc.get("items")
            if page is None and doc.get("kind") == "calendar#events":
                page = []  # partial-response selectors omit an empty array
            if not isinstance(page, list):
                return base.failed(SOURCE, "bad_result")
            items.extend(page)
            if len(items) > limit:
                return base.failed(SOURCE, "truncated")
            token = doc.get("nextPageToken")
            if token is None:
                break
            if not isinstance(token, str) or not token or token in seen:
                return base.failed(SOURCE, "bad_result")
            seen.add(token)
        else:
            return base.failed(SOURCE, "truncated")
        fetched = base.stamp(now)
        records, refs = [], set()
        for e in items:
            rec = _record(e, lane, fetched)
            if rec is not None and rec["ref"] not in refs:
                refs.add(rec["ref"])
                records.append(rec)
        records.sort(key=lambda r: (r["start"] or "", r["ref"]))
        return base.Result(records, base.coverage(SOURCE, True, None, len(records)))

    return base.guarded(SOURCE, body)
