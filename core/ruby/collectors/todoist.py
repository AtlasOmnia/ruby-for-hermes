"""Todoist collector: overdue + due today + next ``horizon_h`` (default 48 h), project -> lane from config.

The server filter (:func:`query_for`) covers every local day the window reaches: the default window keeps
:data:`QUERY` byte for byte; a longer one (the brief's 7-day lookahead) asks for ``next N days`` (N counts today, as
Todoist's filter does). A list still paging after :data:`MAX_PAGES` keeps its records but reports
``error`` :data:`INCOMPLETE` with ``ok`` true: what was fetched is real, its absences prove nothing.

REST API v1 (``/api/v1``) first; v2 (``/rest/v2``) when v1 answers 404/410. The token comes from the
profile env (``TODOIST_API_KEY`` by default) and is only ever sent as the Authorization header.
Descriptions and labels are never collected. WORK-lane tasks keep only title + due (spec §4).

S17 R6 provenance: every record carries ``evidence_sources`` derived (never copied) from the task as the API returns
it. A link in the content or description that points at mail, a web page or a note (as Todoist's mail / browser /
notes integrations write them) adds ``mail`` / ``web`` / ``notes``; a task whose content or description field is
absent adds ``unknown``. Only the source tokens are kept, never the text. Downstream, anything but a known internal
source is taint ``external`` (``ruby.hands.authority.taint_of``).

S18 FR06 deadline: non-WORK records carry ``deadline`` (``YYYY-MM-DD`` or None) and ``deadline_state``
(``date`` | ``none`` | ``unknown``). The public API v1 task view always has ``deadline``: ``null`` (no deadline) or
``{"date": "YYYY-MM-DD", "lang": ...}``. Anything else — the key missing (e.g. a v2 answer), a raw ``string``-only
value, a time, an unknown key, a non-string — is ``unknown``: no deadline is assumed, so nothing may be re-dated
against it (``ruby.reschedule``). The normalisation is ``hands.protocol.deadline_of`` and the same normalised deadline
is bound into hands' drift fingerprint (``fp``), so the executor refuses a write when it changed (S18 FR06 r1).
"""
from __future__ import annotations

import re
import urllib.parse
from datetime import date, datetime, timedelta

from ..hands import protocol
from ..schedule import current_zone, to_local, to_utc
from . import base

SOURCE = "todoist"
V1 = "https://api.todoist.com/api/v1/"
V2 = "https://api.todoist.com/rest/v2/"
QUERY = "overdue | today | next 3 days"  # broad server filter; the exact window is applied here
QUERY_DAYS = 2                           # local days after today that QUERY covers for certain
MAX_PAGES = 5
INCOMPLETE = "incomplete_pages"          # coverage error of an OK list cut off by MAX_PAGES


class _Gone(Exception):
    pass


_LINK = re.compile(r"(?i)\b(?:[a-z][a-z0-9+.-]{1,20}://|mailto:|message:|www\.)[^\s)\]>\"']*")
_MAIL = re.compile(r"(?i)^(?:mailto:|message:|[a-z+.-]*mail[a-z+.-]*://|https?://(?:[a-z0-9-]+\.)*(?:mail\.[a-z0-9.-]+|"
                   r"outlook\.(?:live|office|office365)\.com|[a-z0-9.-]*\.mail\.[a-z0-9.-]+)(?:[/:?#]|$))")
_NOTES = re.compile(r"(?i)^(?:obsidian|notes|applenotes|evernote|bear|onenote|notion)://")


def provenance(task: dict) -> list[str]:
    """``evidence_sources`` for one API task: ``todoist`` plus ``mail`` / ``web`` / ``notes`` for every link of that
    kind in its content / description, ``unknown`` when either field is absent or not text (fail closed)."""
    out = {SOURCE}
    for key in ("content", "description"):
        value = task.get(key)
        if not isinstance(value, str):
            out.add("unknown")
            continue
        for m in _LINK.finditer(value):
            link = m.group(0)
            out.add("mail" if _MAIL.match(link) else "notes" if _NOTES.match(link) else "web")
    return sorted(out)


def _get(http, url, headers, timeout):
    status, doc = http(url, headers, timeout)
    if status in (404, 410):
        raise _Gone()
    if status != 200:
        raise base.CollectorError(f"http_{status}")
    return doc


def server_days(now: datetime, horizon_h: float) -> int:
    """Local days after today the server filter for this window covers (never fewer than :data:`QUERY_DAYS`)."""
    end = to_local(to_utc(now) + timedelta(hours=float(horizon_h))).date()
    return max(QUERY_DAYS, (end - to_local(now).date()).days)


def query_for(now: datetime, horizon_h: float) -> str:
    days = server_days(now, horizon_h)
    return QUERY if days == QUERY_DAYS else f"overdue | today | next {days + 1} days"


def _paged(http, url, headers, timeout) -> tuple[list, bool]:
    """-> (items, complete): complete is False when a cursor was still pending after :data:`MAX_PAGES`."""
    out, cursor = [], None
    for _ in range(MAX_PAGES):
        u = url + (("&" if "?" in url else "?") + urllib.parse.urlencode({"cursor": cursor}) if cursor else "")
        doc = _get(http, u, headers, timeout)
        if isinstance(doc, list):  # v2 shape
            return doc, True
        if not isinstance(doc, dict):
            raise base.CollectorError("bad_result")
        out.extend(doc.get("results") or [])
        cursor = doc.get("next_cursor")
        if not cursor:
            break
    return out, not cursor


def _fetch(http, headers, timeout, base_url=None, query=QUERY):
    """-> (projects, tasks, complete)."""
    q = urllib.parse.urlencode({"query": query, "limit": 200})
    if base_url is None:
        v1, v2 = V1, V2
    else:
        root_url = str(base_url).rstrip("/") + "/"
        v1, v2 = root_url + "api/v1/", root_url + "rest/v2/"
    try:
        projects, p_ok = _paged(http, v1 + "projects?limit=200", headers, timeout)
        tasks, t_ok = _paged(http, v1 + "tasks/filter?" + q, headers, timeout)
    except _Gone:
        try:
            projects, p_ok = _paged(http, v2 + "projects", headers, timeout)
            tasks, t_ok = _paged(http, v2 + "tasks?" + urllib.parse.urlencode({"filter": query}), headers, timeout)
        except _Gone as exc:
            raise base.CollectorError("http_404") from exc
    return projects, tasks, p_ok and t_ok


def parse_due(due: dict | None):
    """-> (value, has_time) where value is an aware local datetime or a date; None if undated."""
    if not isinstance(due, dict):
        return None, False
    raw = due.get("datetime") or due.get("date")
    if not raw:
        return None, False
    raw = str(raw)
    if len(raw) <= 10:
        return date.fromisoformat(raw), False
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=current_zone())  # floating time = user's local wall clock
    return to_local(dt), True


parse_deadline = protocol.deadline_of   # ``(state, date)``; one normalisation for collector and executor


def in_window(value, has_time: bool, now: datetime, horizon_h: float) -> tuple[bool, bool]:
    """-> (include, overdue)."""
    local = to_local(now)
    end = to_utc(now) + timedelta(hours=horizon_h)
    if has_time:
        overdue = to_utc(value) < to_utc(now)
        return overdue or to_utc(value) <= end, overdue
    overdue = value < local.date()
    return overdue or value <= to_local(end).date(), overdue


def collect(cfg: dict, now: datetime, *, http, env=None, env_file=None) -> base.Result:
    def body() -> base.Result:
        base.admit(cfg)
        token = base.env_value(cfg.get("env_var", "TODOIST_API_KEY"), env=env, env_file=env_file)
        if not token:
            return base.failed(SOURCE, "no_api_key")
        headers = {"Authorization": f"Bearer {token}"}
        horizon = float(cfg.get("horizon_h", 48))
        projects, tasks, complete = _fetch(http, headers, float(cfg.get("timeout_s", 15)), cfg.get("base_url"),
                                           query_for(now, horizon))
        names = {str(p.get("id")): p.get("name") for p in projects if isinstance(p, dict)}
        fetched = base.stamp(now)
        default = cfg.get("unmapped_lane", base.STRICT_LANE)
        records = []
        for t in tasks:
            if not isinstance(t, dict) or t.get("checked") or t.get("is_completed"):
                continue
            value, has_time = parse_due(t.get("due"))
            if value is None:
                continue
            include, overdue = in_window(value, has_time, now, horizon)
            if not include:
                continue
            project = names.get(str(t.get("project_id")))
            lane = base.resolve_lane([project], cfg.get("projects", {}), default)
            if lane == base.IGNORE:
                continue
            fields = {"title": base.clip(t.get("content")),
                      "due": value.isoformat(timespec="seconds") if has_time else value.isoformat(),
                      "due_has_time": has_time, "overdue": overdue, "evidence_sources": provenance(t)}
            if lane != "work":
                p = t.get("priority")
                fields["priority"] = f"p{5 - int(p)}" if isinstance(p, int) and 1 <= p <= 4 else None
                fields["project"] = base.clip(project, 80)
                # S10: a hash of the task as fetched (hands refuses a write when the task changed since) + recurrence.
                fields["fp"] = protocol.fingerprint(t)
                fields["recurring"] = bool((t.get("due") or {}).get("is_recurring"))
                fields["deadline_state"], fields["deadline"] = parse_deadline(t)
            records.append(base.record(lane, SOURCE, f"todoist:{t.get('id')}", fetched, **fields))
        records.sort(key=lambda r: (r["due"], r["ref"]))
        records = records[: int(cfg.get("limit", 100))]
        return base.Result(records, base.coverage(SOURCE, True, None if complete else INCOMPLETE, len(records)))

    return base.guarded(SOURCE, body)
