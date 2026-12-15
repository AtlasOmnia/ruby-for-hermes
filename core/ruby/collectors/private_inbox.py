"""Private inbox counts: unread INBOX and STARRED message counts through ``connectors__gmail__FETCH_EMAILS``.

RESTRICTED. Even these two counts are restricted Gmail data: this module is meant only for the direct, local,
deterministic count path (``hosted_read.google_counts``), never for ordinary snapshots, records, prompts, logs or
delivery. It is not registered as a collector and keeps nothing: no record, cache, file or log.

``reduce(section, now, *, read) -> {"unread": int, "starred": int}``: ``section`` is the parsed ``mail`` section plus
``provider='hermes'``, ``account`` (explicit non-empty string, only passed to ``read``), ``connector_lane`` (one of
:data:`base.LANES`) and ``timeout_s`` (positive seconds for the whole reduction); ``since_h`` (default 24, at most
:data:`MAX_SINCE_H`) sets the window. ``read(tool, arguments, *, account, timeout) -> dict`` is the policed transport,
called once per page (so its policy is checked on every page); this module exposes no other read surface.

Request (minimal metadata): ``ids_only`` true (list API only, no per-message detail fetch, so no subject, sender, body
or payload is requested and no detail fetch can be silently skipped), ``verbose`` / ``include_payload`` /
``include_spam_trash`` false, ``user_id`` ``me``, :data:`PAGE_SIZE` per page, at most :data:`MAX_PAGES` pages.

- unread: ``label_ids`` INBOX + UNREAD, query ``in:inbox is:unread`` + exclusions + window.
- starred: ``label_ids`` STARRED, query ``is:starred`` + exclusions + window (starred anywhere but drafts/spam/trash).

Exclusions are always ``-in:drafts -is:draft -in:spam -in:trash``. The window is explicit whole UTC days, as the
tool's ``after:`` / ``before:`` operators evaluate them: ``after:`` the UTC date of ``now - since_h`` and ``before:``
(exclusive) the UTC day after ``now``. It is not narrowed further, because ids carry no timestamp.

Counting: distinct message ids across all pages. Fail closed, never a guess: a page that is not a dict, reports an
error, has a malformed ``messages`` list, id or ``nextPageToken``, repeats a page token, or lists a message whose
``labelIds`` (when the provider includes them) contradict the asked count (a DRAFT / SPAM / TRASH label, or a missing
asked label) rejects the whole reduction (``malformed``); still paging after :data:`MAX_PAGES` is
``incomplete_pages``; the shared deadline is ``timeout``. Errors are :class:`base.CollectorError` with fixed content-free
codes and no exception chain (a transport code that is not a plain code becomes ``read_failed``). Subjects, bodies and
any other field of a listed message are never read.
"""
from __future__ import annotations

import math
import re
import time
from datetime import datetime, timedelta

from ..schedule import to_utc
from . import base

TOOL = "connectors__gmail__FETCH_EMAILS"
PROVIDER = "hermes"
PAGE_SIZE = 500
MAX_PAGES = 5
MAX_TOKEN = 512
MAX_ID = 256
MAX_SINCE_H = 24 * 31
EXCLUDE = "-in:drafts -is:draft -in:spam -in:trash"
DROP_LABELS = frozenset({"DRAFT", "SPAM", "TRASH"})
# count name -> (label_ids, positive query terms)
COUNTS = (
    ("unread", ("INBOX", "UNREAD"), "in:inbox is:unread"),
    ("starred", ("STARRED",), "is:starred"),
)
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _config() -> base.CollectorError:
    return base.CollectorError("config_invalid")


def _malformed() -> base.CollectorError:
    return base.CollectorError("malformed")


def _check(section, now, read) -> tuple[str, float, datetime, datetime]:
    if not isinstance(section, dict) or section.get("provider") != PROVIDER or not callable(read):
        raise _config()
    account, lane, timeout = section.get("account"), section.get("connector_lane"), section.get("timeout_s")
    since_h = section.get("since_h", 24)
    if (not isinstance(account, str) or not account.strip() or lane not in base.LANES
            or not _num(timeout) or timeout <= 0 or not _num(since_h) or not 0 < since_h <= MAX_SINCE_H):
        raise _config()
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise _config()
    utc_now = to_utc(now)
    return account, float(timeout), utc_now - timedelta(hours=float(since_h)), utc_now


def _ids(doc, labels: tuple) -> tuple[set, str | None]:
    """One page -> (its message ids, next page token), or ``malformed``. Only id and label fields are looked at."""
    if not isinstance(doc, dict) or doc.get("error") or doc.get("successful") is False:
        raise _malformed()
    token = doc.get("nextPageToken")
    # Hosted Gmail serializes an exhausted cursor as "" on list responses.
    estimate = doc.get("resultSizeEstimate")
    if token == "" and type(estimate) is int and estimate >= 0 and isinstance(doc.get("messages"), list):
        token = None
    if token is not None and (not isinstance(token, str) or not token or len(token) > MAX_TOKEN):
        raise _malformed()
    if "messages" not in doc:
        if token is not None:
            raise _malformed()
        return set(), None
    messages = doc["messages"]
    if not isinstance(messages, list):
        raise _malformed()
    found = set()
    for m in messages:
        if not isinstance(m, dict):
            raise _malformed()
        keys = [m[k] for k in ("messageId", "id") if k in m]
        if not keys or any(k != keys[0] for k in keys):
            raise _malformed()
        mid = keys[0]
        if (not isinstance(mid, str) or not mid or mid != mid.strip() or len(mid) > MAX_ID
                or not mid.isprintable()):
            raise _malformed()
        if "labelIds" in m:
            got = m["labelIds"]
            if (not isinstance(got, list) or not all(isinstance(x, str) for x in got)
                    or set(got) & DROP_LABELS or not set(labels) <= set(got)):
                raise _malformed()
        found.add(mid)
    return found, token


def _count(read, account: str, deadline: float, labels: tuple, positive: str, after: str, before: str) -> int:
    args = {"query": f"{positive} {EXCLUDE} after:{after} before:{before}", "label_ids": list(labels),
            "max_results": PAGE_SIZE, "verbose": False, "include_payload": False, "ids_only": True,
            "include_spam_trash": False, "user_id": "me"}
    seen_tokens: set = set()
    found: set = set()
    token = None
    for _ in range(MAX_PAGES):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise base.CollectorError("timeout")
        call = dict(args, page_token=token) if token else dict(args)
        code = None
        try:
            doc = read(TOOL, call, account=account, timeout=remaining)
        except base.CollectorError as exc:
            code = exc.code if isinstance(exc.code, str) and _CODE.match(exc.code) else "read_failed"
        except Exception:  # noqa: BLE001 — transport text may carry content; only a fixed code leaves
            code = "read_failed"
        if code is not None:
            raise base.CollectorError(code) from None
        page, token = _ids(doc, labels)
        found |= page
        if token is None:
            return len(found)
        if token in seen_tokens:
            raise _malformed()
        seen_tokens.add(token)
    raise base.CollectorError("incomplete_pages")


def reduce(section: dict, now: datetime, *, read) -> dict:
    """``{"unread": int, "starred": int}`` or :class:`base.CollectorError`. See the module docstring."""
    base.admit(section)
    account, timeout, cutoff, utc_now = _check(section, now, read)
    deadline = time.monotonic() + timeout
    after = f"{cutoff.date():%Y/%m/%d}"
    before = f"{(utc_now.date() + timedelta(days=1)):%Y/%m/%d}"
    out = {}
    for name, labels, positive in COUNTS:
        out[name] = _count(read, account, deadline, labels, positive, after, before)
    return {"unread": int(out["unread"]), "starred": int(out["starred"])}
