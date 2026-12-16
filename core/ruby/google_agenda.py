"""Proactive agenda signals (restricted, no_training): bounded integers and one fixed kind from the primary Google
Calendar for the next 24 hours, through the protected per-page hosted read.

``signals(section, now) -> {"busy", "next_minutes", "conflicts", "prep_minutes", "prep_kind"}`` or
:class:`~ruby.collectors.base.CollectorError` with a fixed code and no exception chain.

Everything read here is treated as ``no_training``: pages come only through
``hosted_read._CountRead(tool, account, budget)``, which accepts a page only when its data-use set is exactly empty or
``{"no_training"}`` (any other set, a missing or untyped set, another tool or another account fails the whole call).
The section passes :func:`base.admit` (planning firewall) and ``hosted_read._count_section`` before
``hosted_read._profile`` and before any read. There is no generic read surface: the only public function is
:func:`signals` and the only tool is :data:`TOOL`.

``section``: ``provider`` ``hermes``, ``account`` (explicit connector alias), ``connector_lane`` (one of
:data:`base.LANES`), ``timeout_s`` (seconds for all pages together), optional ``enabled`` (only ``True``) and the
firewall stamp. A parsed ``collectors.json`` calendar section is also accepted: its ``lanes`` / ``accounts`` /
``unmapped_lane`` are ignored, ``horizon_h`` must be 24 and ``limit`` an int in 1..500. Any other key is refused.

Request (as :mod:`ruby.collectors.private_agenda`): ``calendarId=primary``, recurring series expanded, deleted events
hidden, window ``[now, now + 24 h)`` with ``now`` truncated to whole seconds and rendered in the Ruby zone, and a
``fields`` selector of only ``id``, ``status``, ``start``, ``end``, ``transparency``, ``recurrence``, ``visibility``,
``summary`` and ``attendees(self,responseStatus)``: no location, description, organizer, attendee identity, link or
conference data is requested.

Signals (instants compared in UTC, so offsets and DST changes are exact; per-event busy rules are
``private_agenda``'s: not cancelled, not declined by the account's own attendee entry, not transparent, not all-day,
``end > start``; tentative / unanswered / unknown stay busy):
- ``busy`` (0..500): distinct busy events overlapping the window.
- ``next_minutes`` (-1..1440): floor minutes from ``now`` to the earliest busy start at or after ``now``; -1 if none.
- ``conflicts`` (0..500): busy events whose in-window time overlaps at least one other busy event (touching ends are
  not a conflict).
- ``prep_kind`` / ``prep_minutes``: the earliest upcoming (start at or after ``now``) busy event whose visibility is
  ``default`` / ``public`` (or unset) and whose summary matches a fixed keyword class -- ``interview``,
  ``presentation``, ``travel``, ``review``, ``meeting`` (highest first on ties) -- and the floor minutes until it
  starts; ``"none"`` / -1 when there is none. Private, confidential or unknown-visibility events are counted as busy
  but their summary is never examined.

The summary is classified transiently into one of those fixed kinds and dropped; no title, id, time, cursor, account
or provider text is kept, returned, logged or put on an exception. Nothing here prints, logs, stores or delivers.

Fail closed: a refused or failed page, a malformed page, item, cursor, summary, visibility or time, an unexpanded
recurring master, a conflicting duplicate id, more than the item limit, a list still paging after
``private_agenda.MAX_PAGES``, no page at all or a spent deadline raises :class:`base.CollectorError`. Nothing partial is
returned, so an incomplete calendar is never read as free time.
"""
from __future__ import annotations

import math
import re
import time
import unicodedata
from datetime import datetime, timedelta
from typing import NoReturn

from . import planning_firewall as firewall
from .collectors import base, hosted_read
from .collectors import private_agenda as _pa
from .schedule import TZ_NAME, to_local, to_utc  # noqa: F401 — TZ_NAME kept: import allowlist pinned by tests

TOOL = _pa.TOOL
HORIZON_H = 24
LIMIT = 500
MINUTES_MAX = HORIZON_H * 60
PREP_KINDS = ("none", "meeting", "review", "interview", "travel", "presentation")
KEYS = ("busy", "next_minutes", "conflicts", "prep_minutes", "prep_kind")
FIELDS = ("kind,nextPageToken,items(id,status,start,end,transparency,recurrence,visibility,summary,"
          "attendees(self,responseStatus))")
MAX_SUMMARY = 1024
VISIBLE = frozenset({"default", "public"})
_REQUIRED = frozenset({"provider", "account", "connector_lane", "timeout_s"})
_OPTIONAL = frozenset({"enabled", "horizon_h", "limit", "lanes", "accounts", "unmapped_lane", firewall.KEY})
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
# Fixed keyword classes, highest priority first. Matched on the NFKC-casefolded summary, whole words only.
_KINDS = (
    ("interview", re.compile(r"\binterview(?:s|ing)?\b")),
    ("presentation", re.compile(r"\b(?:presentation|presentations|presenting|demo|keynote|pitch|webinar)\b")),
    ("travel", re.compile(r"\b(?:flight|flights|airport|travel|travelling|traveling|trip|train|depart|departure)\b")),
    ("review", re.compile(r"\b(?:review|reviews|retro|retrospective|qbr)\b")),
    ("meeting", re.compile(r"\b(?:meeting|meetings|sync|standup|stand-up|1:1|one-on-one|check-in|call)\b")),
)
_RANK = {kind: i for i, (kind, _) in enumerate(_KINDS)}
_clock = time.monotonic


class _Bad(Exception):
    """Internal: malformed answer (raised again as ``bad_result`` outside any handler)."""


def _fail(code: str) -> NoReturn:
    raise base.CollectorError(code)


def _settings(section) -> tuple[str, float, int]:
    if not isinstance(section, dict) or any(not isinstance(k, str) for k in section):
        _fail("config_invalid")
    keys = set(section)
    if not _REQUIRED <= keys or keys - _REQUIRED - _OPTIONAL:
        _fail("config_invalid")
    horizon = section.get("horizon_h", HORIZON_H)
    limit = section.get("limit", LIMIT)
    if (isinstance(horizon, bool) or not isinstance(horizon, (int, float)) or not math.isfinite(horizon)
            or horizon != HORIZON_H or type(limit) is not int or not 1 <= limit <= LIMIT):
        _fail("config_invalid")
    account, budget = hosted_read._count_section(section)
    return account, budget, limit


def _window(now) -> tuple[datetime, datetime]:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        _fail("config_invalid")
    window = None
    try:
        start = to_utc(now).replace(microsecond=0)
        window = start, start + timedelta(hours=HORIZON_H)
        to_local(window[1])
    except (OverflowError, ValueError):
        window = None
    if window is None:
        _fail("config_invalid")
    return window


def _fetch(read, account: str, budget: float, limit: int, start: datetime, end: datetime) -> list:
    lo = to_local(start)                         # the user's zone (schedule.current_zone), also named in timeZone
    args = {"calendarId": "primary", "timeMin": lo.isoformat(timespec="seconds"),
            "timeMax": to_local(end).isoformat(timespec="seconds"), "singleEvents": True, "orderBy": "startTime",
            "showDeleted": False, "timeZone": lo.tzinfo.key, "maxResults": min(limit, _pa.PAGE_SIZE), "fields": FIELDS}
    deadline = _clock() + budget
    items: list = []
    cursor, seen = None, set()
    for _ in range(_pa.MAX_PAGES):
        remaining = deadline - _clock()
        if remaining <= 0:
            _fail("timeout")
        request = dict(args, pageToken=cursor) if cursor else dict(args)
        code = doc = None
        try:
            doc = read(TOOL, request, account=account, timeout=remaining)
        except Exception as exc:  # noqa: BLE001 — every read failure becomes a fixed code
            code = _pa._read_code(exc)
        if code is not None:
            _fail(code)
        bad = False
        try:
            page, cursor = _pa._page(doc, seen)
        except Exception:  # noqa: BLE001
            bad = True
        if bad:
            _fail("bad_result")
        items.extend(page)
        if len(items) > limit:
            _fail("truncated")
        if cursor is None:
            return items
    _fail("truncated")


def _shape(e: dict) -> None:
    """Type and size checks only (no content is looked at): every non-cancelled item, busy or not."""
    visibility, summary = e.get("visibility"), e.get("summary")
    if visibility is not None and not isinstance(visibility, str):
        raise _Bad
    if summary is not None and (not isinstance(summary, str) or len(summary) > MAX_SUMMARY):
        raise _Bad


def _kind(e: dict) -> str:
    """The fixed prep kind of one busy item; its summary is examined only when the event is visible."""
    visibility, summary = e.get("visibility"), e.get("summary")
    if (visibility or "default") not in VISIBLE or not summary:
        return "none"
    text = unicodedata.normalize("NFKC", summary).casefold()
    for kind, pattern in _KINDS:
        if pattern.search(text):
            return kind
    return "none"


def _derive(items: list, start: datetime, end: datetime) -> dict:
    events: dict = {}
    for e in items:
        eid, span = _pa._interval(e)
        if e.get("status") != "cancelled":
            _shape(e)
        entry = (span, None if span is None else _kind(e))
        if eid in events and events[eid] != entry:
            raise _Bad
        events[eid] = entry
    busy = []   # (in-window start, in-window end, real start, kind)
    for span, kind in events.values():
        if span is not None and span[1] > start and span[0] < end:
            busy.append((max(span[0], start), min(span[1], end), span[0], kind))
    nxt = None
    prep = None   # (start, rank, kind)
    for _, _, s, kind in busy:
        if s < start:
            continue
        if nxt is None or s < nxt:
            nxt = s
        if kind != "none":
            cand = (s, _RANK[kind], kind)
            if prep is None or cand[:2] < prep[:2]:
                prep = cand
    conflicts = sum(1 for i, (a0, a1, _, _) in enumerate(busy)
                    if any(j != i and a0 < b1 and b0 < a1 for j, (b0, b1, _, _) in enumerate(busy)))
    minute = timedelta(minutes=1)
    return {"busy": len(busy), "next_minutes": -1 if nxt is None else (nxt - start) // minute,
            "conflicts": conflicts, "prep_minutes": -1 if prep is None else (prep[0] - start) // minute,
            "prep_kind": "none" if prep is None else prep[2]}


def _checked(out, limit: int) -> dict:
    if not isinstance(out, dict) or tuple(sorted(out)) != tuple(sorted(KEYS)):
        _fail("bad_result")
    busy, nxt, conflicts, prep, kind = (out[k] for k in KEYS)
    if (any(type(v) is not int for v in (busy, nxt, conflicts, prep)) or not isinstance(kind, str)
            or kind not in PREP_KINDS or not 0 <= busy <= limit or not 0 <= conflicts <= busy
            or not -1 <= nxt < MINUTES_MAX or not -1 <= prep < MINUTES_MAX
            or (kind == "none") != (prep == -1) or (busy == 0 and nxt != -1)
            or (prep != -1 and not 0 <= nxt <= prep) or conflicts == 1):
        _fail("bad_result")
    return {"busy": busy, "next_minutes": nxt, "conflicts": conflicts, "prep_minutes": prep, "prep_kind": kind}


def signals(section, now) -> dict:
    """Bounded agenda signals for the next 24 hours of the primary calendar, or :class:`base.CollectorError`."""
    base.admit(section)
    account, budget, limit = _settings(section)
    start, end = _window(now)
    hosted_read._profile()
    page = hosted_read._CountRead(TOOL, account, budget)
    items, code = None, None
    try:
        items = _fetch(page, account, budget, limit, start, end)
    except Exception as exc:  # noqa: BLE001 — only a fixed code survives
        code = getattr(exc, "code", None) if isinstance(exc, base.CollectorError) else None
        code = code if isinstance(code, str) and _CODE.match(code) else "read_failed"
    finally:
        page.closed = True
    if page.failure is not None:   # a refused page fails the whole call
        _fail(page.failure if isinstance(page.failure, str) and _CODE.match(page.failure) else "read_failed")
    if code is not None:
        _fail(code)
    if page.pages == 0:
        _fail("no_pages")
    if time.monotonic() > page.deadline:
        _fail("timeout")
    out = None
    try:
        out = _derive(items, start, end)
    except Exception:  # noqa: BLE001 — malformed provider data; its text never leaves this frame
        out = None
    items = None
    if out is None:
        _fail("bad_result")
    return _checked(out, limit)
