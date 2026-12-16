"""Private agenda counts (restricted): how many busy events are ahead on the primary Google Calendar and how many whole
minutes until the next one starts, through the hosted ``connectors__googlecalendar__EVENTS_LIST`` tool.

``reduce(section, now, *, read) -> {"busy": int, "next_minutes": int}``. Even these counts are restricted data: this
is a built-in reducer for direct local deterministic use outside ordinary snapshots, not a collector, and nothing here
keeps, records or emits anything else. ``read(tool, arguments, *, account, timeout) -> dict`` is supplied by the
caller (the policed hosted path, which checks data-use policy on every page); this module never imports a transport,
calls only :data:`TOOL`, issues one ``read`` per page and exposes no raw read.

``section``: the parsed hosted ``calendar`` section, ``provider`` ``hermes``, ``account`` (explicit non-empty alias),
``connector_lane`` (one of :data:`base.LANES`), ``timeout_s`` (positive seconds for all pages together), optional
``enabled`` (False is refused with ``disabled``), ``horizon_h`` (default 24, at most 168) and ``limit`` (default 300,
at most 500 items over all pages). The planning firewall gate (:func:`base.admit`) runs first; no read happens on a
bad section.

Request: ``calendarId=primary``, recurring series expanded (``singleEvents``), ``showDeleted`` false, times rendered
in the Ruby zone, window ``[now, now + horizon_h)`` with ``now`` truncated to whole seconds, and a partial-response
``fields`` selector of only ``id``, ``status``, ``start``, ``end``, ``transparency``, ``recurrence`` and
``attendees(self,responseStatus)``: no title, location, description, organizer or attendee identity is requested.

Counting (instants compared in UTC, so any offset and DST changes are exact):
- ``busy``: distinct events that are not cancelled, not declined by the account's own (``self``) attendee entry, not
  ``transparent``, not all-day, have ``end > start`` and overlap the window. Tentative, unanswered, unknown status or
  unknown transparency stay busy.
- ``next_minutes``: floor of the minutes from ``now`` to the earliest busy start at or after ``now``; an event already
  in progress is counted in ``busy`` but is not a next start; ``-1`` when there is none.

Fail closed: any read error, policy refusal, malformed page, item, cursor or time (naive, unparseable, mixed all-day /
timed, end before start), an unexpanded recurring master (``recurrence`` present), a conflicting duplicate id, more
than ``limit`` items, a list still paging after :data:`MAX_PAGES` or a spent deadline raises
:class:`base.CollectorError` with a fixed code and no exception chain. Nothing partial is ever returned, so a broken
or incomplete answer is never read as free time.
"""
from __future__ import annotations

import math
import re
import time
from datetime import date, datetime, timedelta

from ..schedule import current_zone, to_local, to_utc
from . import base

TOOL = "connectors__googlecalendar__EVENTS_LIST"
PROVIDER = "hermes"
MAX_PAGES = 10
PAGE_SIZE = 250
DEFAULT_LIMIT, MAX_LIMIT = 300, 500
DEFAULT_HORIZON_H, MAX_HORIZON_H = 24, 168
MAX_ID = 1024
MAX_CURSOR = 2048
FIELDS = "kind,nextPageToken,items(id,status,start,end,transparency,recurrence,attendees(self,responseStatus))"
KIND = "calendar#events"
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_clock = time.monotonic


class _Bad(Exception):
    """Internal: a malformed answer (raised again as ``bad_result`` outside any handler)."""


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _settings(section) -> tuple[str, float, int, float]:
    if not isinstance(section, dict):
        raise base.CollectorError("bad_config")
    base.admit(section)
    account, lane, timeout = section.get("account"), section.get("connector_lane"), section.get("timeout_s")
    limit = section.get("limit", DEFAULT_LIMIT)
    horizon = section.get("horizon_h", DEFAULT_HORIZON_H)
    enabled = section.get("enabled", True)
    if (section.get("provider") != PROVIDER or not isinstance(account, str) or not account
            or account != account.strip() or lane not in base.LANES or not _num(timeout) or timeout <= 0
            or type(limit) is not int or not 1 <= limit <= MAX_LIMIT
            or not _num(horizon) or not 0 < horizon <= MAX_HORIZON_H or type(enabled) is not bool):
        raise base.CollectorError("bad_config")
    if not enabled:
        raise base.CollectorError("disabled")
    return account, float(timeout), limit, float(horizon)


def _instant(v) -> tuple[datetime | None, bool]:
    """Google ``{dateTime}`` -> (UTC instant, False); ``{date}`` -> (None, True). Anything else is malformed."""
    if not isinstance(v, dict):
        raise _Bad
    if isinstance(v.get("dateTime"), str):
        parsed = datetime.fromisoformat(v["dateTime"])
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise _Bad
        return to_utc(parsed), False
    if isinstance(v.get("date"), str):
        date.fromisoformat(v["date"])
        return None, True
    raise _Bad


def _declined(attendees) -> bool:
    if attendees is None:
        return False
    if not isinstance(attendees, list):
        raise _Bad
    own = []
    for a in attendees:
        if (not isinstance(a, dict) or not isinstance(a.get("self", False), bool)
                or not isinstance(a.get("responseStatus", ""), str)):
            raise _Bad
        if a.get("self") is True:
            own.append(a.get("responseStatus"))
    if len(own) > 1:
        raise _Bad
    return own == ["declined"]


def _interval(e) -> tuple[str, tuple | None]:
    """``(id, (start, end) or None)``: None for an item that is never busy. Raises :class:`_Bad` when malformed."""
    if not isinstance(e, dict) or not isinstance(e.get("id"), str) or not 0 < len(e["id"]) <= MAX_ID:
        raise _Bad
    status = e.get("status")
    if status is not None and not isinstance(status, str):
        raise _Bad
    if status == "cancelled":
        return e["id"], None
    if e.get("recurrence") is not None:
        raise _Bad  # an unexpanded series: its occurrences in the window are unknown
    transparency = e.get("transparency")
    if transparency is not None and not isinstance(transparency, str):
        raise _Bad
    declined = _declined(e.get("attendees"))
    start, start_day = _instant(e.get("start"))
    end, end_day = _instant(e.get("end"))
    if start_day != end_day:
        raise _Bad
    if start_day:
        if date.fromisoformat(e["end"]["date"]) < date.fromisoformat(e["start"]["date"]):
            raise _Bad
        return e["id"], None
    if end < start:
        raise _Bad
    if declined or transparency == "transparent" or end == start:
        return e["id"], None
    return e["id"], (start, end)


def _page(doc, seen: set) -> tuple[list, str | None]:
    if not isinstance(doc, dict):
        raise _Bad
    kind = doc.get("kind")
    if kind is not None and kind != KIND:
        raise _Bad
    items = doc.get("items")
    if items is None and kind == KIND:
        items = []  # partial-response selectors omit an empty array
    if not isinstance(items, list):
        raise _Bad
    cursor = doc.get("nextPageToken")
    if cursor is not None:
        if not isinstance(cursor, str) or not 0 < len(cursor) <= MAX_CURSOR or cursor in seen:
            raise _Bad
        seen.add(cursor)
    return items, cursor


def _read_code(exc: BaseException) -> str:
    code = getattr(exc, "code", None) if isinstance(exc, base.CollectorError) else None
    return code if isinstance(code, str) and _CODE.match(code) else "read_failed"


def _fetch(read, account: str, timeout: float, limit: int, start: datetime, end: datetime) -> list:
    args = {"calendarId": "primary", "timeMin": to_local(start).isoformat(timespec="seconds"),
            "timeMax": to_local(end).isoformat(timespec="seconds"), "singleEvents": True, "orderBy": "startTime",
            "showDeleted": False, "timeZone": current_zone().key, "maxResults": min(limit, PAGE_SIZE), "fields": FIELDS}
    deadline = _clock() + timeout
    items: list = []
    cursor, seen = None, set()
    for _ in range(MAX_PAGES):
        remaining = deadline - _clock()
        if remaining <= 0:
            raise base.CollectorError("timeout")
        request = dict(args, pageToken=cursor) if cursor else dict(args)
        code = doc = None
        try:
            doc = read(TOOL, request, account=account, timeout=remaining)
        except Exception as exc:  # noqa: BLE001 — every transport failure becomes a fixed code
            code = _read_code(exc)
        if code is not None:
            raise base.CollectorError(code)
        bad = False
        try:
            page, cursor = _page(doc, seen)
        except _Bad:
            bad = True
        if bad:
            raise base.CollectorError("bad_result")
        items.extend(page)
        if len(items) > limit:
            raise base.CollectorError("truncated")
        if cursor is None:
            return items
    raise base.CollectorError("truncated")


def _count(items: list, start: datetime, end: datetime) -> dict:
    intervals: dict = {}
    for e in items:
        eid, span = _interval(e)
        if eid in intervals and intervals[eid] != span:
            raise _Bad
        intervals[eid] = span
    busy, nxt = 0, None
    for span in intervals.values():
        if span is None or not (span[1] > start and span[0] < end):
            continue
        busy += 1
        if span[0] >= start and (nxt is None or span[0] < nxt):
            nxt = span[0]
    minutes = -1 if nxt is None else (nxt - start) // timedelta(minutes=1)
    return {"busy": int(busy), "next_minutes": int(minutes)}


def reduce(section, now, *, read) -> dict:
    """``{"busy": int, "next_minutes": int}`` for the primary calendar, or :class:`base.CollectorError`."""
    account, timeout, limit, horizon = _settings(section)
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise base.CollectorError("bad_now")
    if not callable(read):
        raise base.CollectorError("bad_read")
    start = to_utc(now).replace(microsecond=0)
    end = start + timedelta(hours=horizon)
    items = _fetch(read, account, timeout, limit, start, end)
    out = None
    try:
        out = _count(items, start, end)
    except (_Bad, TypeError, ValueError, KeyError, OverflowError):
        out = None
    if out is None:
        raise base.CollectorError("bad_result")
    if not 0 <= out["busy"] <= limit or not -1 <= out["next_minutes"] <= int(horizon * 60):
        raise base.CollectorError("bad_result")
    return out
