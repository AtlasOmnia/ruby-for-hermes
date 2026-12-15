"""Proactive Gmail signals (Beta 4): four bounded integers from ID-only filtered Gmail list queries.

RESTRICTED. Every page is Google input read through the protected per-page handle ``hosted_read._CountRead`` (its one
tool, the section's account, at most ``hosted_read.COUNT_MAX_PAGES`` pages inside ``timeout_s``, and each page's
data-use set exactly empty or ``{"no_training"}``; every other set fails closed). All of it, and everything derived
from it, is ``no_training``: only the four integers leave this module, for the owner-only Google brief path. Nothing
is kept, logged, printed, stored or returned beyond them; message ids and thread ids live in local sets for the
duration of one call. There is no generic read surface: no injected transport, no caller callback, no raw page.

``signals(section, now) -> {"unread", "important", "reply", "urgent"}``: ``section`` is a dict with ``provider``
``'hermes'``, ``account`` (an explicit connector alias), ``connector_lane`` (one of :data:`base.LANES`, required, never
defaulted) and ``timeout_s`` (positive seconds for the whole call, at most ``hosted_read.MAX_TIMEOUT_S``); optional
``since_h`` (default 24, at most :data:`MAX_SINCE_H`) sets the window. ``now`` is an aware datetime. Checked in this
order before any read: ``base.admit`` (planning firewall), ``hosted_read._count_section``, ``now`` / ``since_h``,
``hosted_read._profile``.

Request, per query (minimal metadata): ``ids_only`` true (list API only, never a per-message fetch, so no subject,
sender, snippet, body or payload is requested), ``verbose`` / ``include_payload`` / ``include_spam_trash`` false,
``user_id`` ``me``, ``label_ids`` INBOX + UNREAD (+ the flag's system label), :data:`PAGE_SIZE` per page and at most
:data:`MAX_PAGES` pages. Every query is ``in:inbox is:unread -in:drafts -is:draft -in:spam -in:trash`` plus the
explicit whole-UTC-day window (``after:`` the UTC date of ``now - since_h``, ``before:`` the UTC day after ``now``, as
``private_inbox`` uses it) plus at most one independent flag, all fixed constants:

- ``starred`` ``is:starred`` (label STARRED): the owner's own mark.
- ``important`` ``is:important`` (label IMPORTANT): Gmail priority.
- ``direct`` ``to:me -from:me``: addressed to the owner, not sent by the owner.
- ``primary`` ``category:primary``: Gmail's person-to-person category.
- ``automated`` promotions / social / updates / forums categories.
- ``deadline`` a fixed subject phrase list (urgent, asap, deadline, due today, ...), matched by Gmail server-side.
- ``ask`` a fixed subject phrase list (question, can you, let me know, rsvp, following up, ...), matched server-side.

Subjects are never requested or seen here: the two subject criteria are Gmail search operators over untrusted text and
only ever contribute ids. Signals are reasoned locally over the intersected id sets (``U`` = the unread query's ids;
a flag id outside ``U`` never counts, so a message that arrived or was read between queries is dropped):

- ``human`` = direct and primary and not automated.
- ``important`` = U and (starred or (Gmail-important and not automated)).
- ``reply`` = U and human and (ask or starred): no reply is assumed without an ask or the owner's star.
- ``urgent`` = U and deadline and (starred or (Gmail-important and not automated) or human).

Each value is the distinct-id count saturated at :data:`SIGNAL_MAX` (so 500 means "500 or more"); each is a subset
count of ``U``, so each is ``<= unread``. With no unread message only the base query is read.

Fail closed, never a guess: a page that is not a dict, carries a field other than ``messages`` / ``nextPageToken`` /
``resultSizeEstimate``, lists more than :data:`PAGE_SIZE` messages, has a message item with any field beyond
``messageId`` / ``id`` / ``threadId`` / ``labelIds``, a bad id, thread id or token, a repeated token, ``labelIds``
(when present) that contradict the query (DRAFT / SPAM / TRASH, or a missing asked label), or one id under two thread
ids rejects the whole call (``malformed``). A terminal ``nextPageToken`` of ``""`` is accepted only with an integer
``resultSizeEstimate`` (the hosted ids-only end cursor); the estimate is never used as a count. A query still paging
after :data:`MAX_PAGES` is ``incomplete_pages``. Every failure is :class:`base.CollectorError` with a fixed
content-free code and no exception chain or context.
"""
from __future__ import annotations

import math
import re
import time
from datetime import datetime, timedelta

from .collectors import base, hosted_read
from .schedule import to_utc

TOOL = "connectors__gmail__FETCH_EMAILS"
PAGE_SIZE = 500
MAX_PAGES = 3
MAX_TOKEN = 512
MAX_ID = 256
SINCE_H = 24
MAX_SINCE_H = 168
SIGNAL_MAX = 500
KEYS = ("unread", "important", "reply", "urgent")
EXCLUDE = "-in:drafts -is:draft -in:spam -in:trash"
BASE = "in:inbox is:unread"
BASE_LABELS = ("INBOX", "UNREAD")
DROP_LABELS = frozenset({"DRAFT", "SPAM", "TRASH"})
PAGE_FIELDS = frozenset({"messages", "nextPageToken", "resultSizeEstimate"})
ITEM_FIELDS = frozenset({"messageId", "id", "threadId", "labelIds"})
_DEADLINE = ('subject:(urgent OR asap OR deadline OR "due today" OR "due tomorrow" OR overdue OR "action required" '
             'OR "time sensitive" OR eod)')
_ASK = ('subject:(question OR "can you" OR "could you" OR "would you" OR "please reply" OR "please respond" '
        'OR "let me know" OR "your thoughts" OR rsvp OR "following up" OR "follow up")')
# flag -> (extra system label, extra query terms). One independent flag per query; the base query has none.
FLAGS = (
    ("starred", ("STARRED",), "is:starred"),
    ("important", ("IMPORTANT",), "is:important"),
    ("direct", (), "to:me -from:me"),
    ("primary", (), "category:primary"),
    ("automated", (), "(category:promotions OR category:social OR category:updates OR category:forums)"),
    ("deadline", (), _DEADLINE),
    ("ask", (), _ASK),
)
_CODE = re.compile(r"[a-z][a-z0-9_]{0,39}")


def signals(section, now) -> dict:
    """``{"unread", "important", "reply", "urgent"}`` bounded integers, or :class:`base.CollectorError`."""
    out, code = _guarded(section, now)
    if code is not None:   # raised outside every handler: no cause, no context, no provider text
        raise base.CollectorError(code)
    return out


def _guarded(section, now) -> tuple:
    try:
        return _signals(section, now), None
    except base.CollectorError as exc:
        code = exc.code
    except Exception:  # noqa: BLE001 — any other failure: a fixed code, never its text
        code = None
    return None, code if isinstance(code, str) and _CODE.fullmatch(code) else "signals_failed"


def _signals(section, now) -> dict:
    base.admit(section)
    account, budget = hosted_read._count_section(section)
    since_h = section.get("since_h", SINCE_H)
    if (isinstance(since_h, bool) or not isinstance(since_h, (int, float)) or not math.isfinite(since_h)
            or not 0 < since_h <= MAX_SINCE_H):
        raise base.CollectorError("config_invalid")
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise base.CollectorError("config_invalid")
    hosted_read._profile()
    utc_now = to_utc(now)
    window = (f"after:{(utc_now - timedelta(hours=float(since_h))).date():%Y/%m/%d} "
              f"before:{(utc_now.date() + timedelta(days=1)):%Y/%m/%d}")
    page = hosted_read._CountRead(TOOL, account, budget)
    failed = sets = None
    try:
        sets = _collect(page, account, window)
    except base.CollectorError as exc:
        failed = exc.code
    except Exception:  # noqa: BLE001
        failed = "signals_failed"
    finally:
        page.closed = True
    if page.failure is not None:      # a refused page fails the whole call
        raise base.CollectorError(page.failure)
    if failed is not None:
        raise base.CollectorError(failed)
    if sets is None or page.pages == 0:
        raise base.CollectorError("no_pages")
    if time.monotonic() > page.deadline:
        raise base.CollectorError("timeout")
    return _derive(sets)


def _collect(page, account: str, window: str) -> dict:
    threads: dict = {}
    unread = _ids(page, account, BASE_LABELS, f"{BASE} {EXCLUDE} {window}", threads)
    sets = {"unread": unread}
    for name, labels, terms in FLAGS:
        if not unread:                 # nothing unread: every flag is empty, nothing more is read
            sets[name] = set()
            continue
        sets[name] = _ids(page, account, BASE_LABELS + labels, f"{BASE} {terms} {EXCLUDE} {window}", threads) & unread
    return sets


def _derive(sets: dict) -> dict:
    u = sets["unread"]
    automated = sets["automated"]
    priority = sets["starred"] | (sets["important"] - automated)
    human = (sets["direct"] & sets["primary"]) - automated
    found = {
        "unread": u,
        "important": u & priority,
        "reply": u & human & (sets["ask"] | sets["starred"]),
        "urgent": u & sets["deadline"] & (priority | human),
    }
    return {key: min(len(found[key]), SIGNAL_MAX) for key in KEYS}


def _ids(page, account: str, labels: tuple, query: str, threads: dict) -> set:
    """Distinct ids of one query over at most :data:`MAX_PAGES` pages, or a fixed-code failure."""
    args = {"query": query, "label_ids": list(labels), "max_results": PAGE_SIZE, "verbose": False,
            "include_payload": False, "ids_only": True, "include_spam_trash": False, "user_id": "me"}
    seen_tokens: set = set()
    found: set = set()
    token = None
    for _ in range(MAX_PAGES):
        remaining = page.deadline - time.monotonic()
        if remaining <= 0:
            raise base.CollectorError("timeout")
        call = dict(args, page_token=token) if token else dict(args)
        doc, code = _read(page, call, account, remaining)
        if code is not None:
            raise base.CollectorError(code)
        ids, token = _page(doc, labels, threads)
        found |= ids
        if token is None:
            return found
        if token in seen_tokens:
            raise base.CollectorError("malformed")
        seen_tokens.add(token)
    raise base.CollectorError("incomplete_pages")


def _read(page, call: dict, account: str, remaining: float) -> tuple:
    try:
        return page(TOOL, call, account=account, timeout=remaining), None
    except base.CollectorError as exc:
        code = exc.code
    except Exception:  # noqa: BLE001 — transport text may carry content
        code = None
    return None, code if isinstance(code, str) and _CODE.fullmatch(code) else "read_failed"


def _page(doc, labels: tuple, threads: dict) -> tuple:
    """One page -> (its ids, next token or None). Only id, thread and label fields are looked at."""
    if (isinstance(doc, dict) and isinstance(doc.get("composio_execution_message"), str)
            and doc.get("messages") == [] and doc.get("resultSizeEstimate") == 0
            and doc.get("nextPageToken") in (None, "")):
        # Provider's empty-result explanation is not input to reasoning.
        doc = {k: v for k, v in doc.items() if k != "composio_execution_message"}
    if not isinstance(doc, dict) or set(doc) - PAGE_FIELDS:
        raise base.CollectorError("malformed")
    estimate = doc.get("resultSizeEstimate", 0)
    if isinstance(estimate, bool) or not isinstance(estimate, int) or estimate < 0:
        raise base.CollectorError("malformed")
    token = doc.get("nextPageToken")
    if token == "" and "resultSizeEstimate" in doc:   # the hosted ids-only end cursor
        token = None
    if token is not None and (not isinstance(token, str) or not token or len(token) > MAX_TOKEN
                              or not token.isprintable()):
        raise base.CollectorError("malformed")
    if "messages" not in doc:
        if token is not None:
            raise base.CollectorError("malformed")
        return set(), None
    messages = doc["messages"]
    if not isinstance(messages, list) or len(messages) > PAGE_SIZE:
        raise base.CollectorError("malformed")
    return {_item(m, labels, threads) for m in messages}, token


def _item(m, labels: tuple, threads: dict) -> str:
    # The hosted ID-only adapter attaches a display URL. Never open, parse or retain it.
    if isinstance(m, dict) and isinstance(m.get("display_url"), str):
        m = {k: v for k, v in m.items() if k != "display_url"}
    if not isinstance(m, dict) or set(m) - ITEM_FIELDS:
        raise base.CollectorError("malformed")
    keys = [m[k] for k in ("messageId", "id") if k in m]
    if not keys or any(k != keys[0] for k in keys) or not _plain(keys[0]):
        raise base.CollectorError("malformed")
    mid = keys[0]
    if "threadId" in m:
        tid = m["threadId"]
        if not _plain(tid) or threads.setdefault(mid, tid) != tid:
            raise base.CollectorError("malformed")
    if "labelIds" in m:
        got = m["labelIds"]
        if (not isinstance(got, list) or not all(isinstance(x, str) for x in got)
                or set(got) & DROP_LABELS or not set(labels) <= set(got)):
            raise base.CollectorError("malformed")
    return mid


def _plain(value) -> bool:
    return (isinstance(value, str) and bool(value) and value == value.strip() and len(value) <= MAX_ID
            and value.isprintable())
