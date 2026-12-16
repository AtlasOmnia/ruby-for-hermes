"""Gmail collector (Beta 4): unread INBOX metadata through the hosted ``connectors__gmail__FETCH_EMAILS`` tool.

``collect(cfg, now, *, read)``: ``cfg`` is the ``mail`` section plus ``provider='hermes'``, ``account`` (explicit
non-empty string, passed to ``read`` and never kept in a record), ``connector_lane`` (one of :data:`base.LANES`; every
record of this account is in that lane) and ``timeout_s`` (positive seconds for the whole collection). ``read(tool,
arguments, *, account, timeout) -> dict`` is the hosted transport (``hosted_read``), injected so tests stay offline.

Request: ``label_ids`` INBOX + UNREAD, ``verbose`` false, ``include_payload`` false, ``ids_only`` false, no spam /
trash, a whole-UTC-day ``after:`` query one day wider than ``since_h``; the exact window is applied here. At most
:data:`MAX_PAGES` pages of :data:`PAGE_SIZE`; a list still paging after that is rejected (``incomplete_pages``), and
any malformed page, message or page token rejects the whole answer (``malformed``): nothing partial is returned.

A record keeps the Apple Mail record shape (``mail`` source): sender role and domain (never the name or address), the
subject (whitespace-collapsed, control / format characters removed, clipped to 160 as in ``mail``: the existing mail
policy carries the subject and its ``subject_hash``), received time, unread / flagged (STARRED), ``needs_reply``,
``pointer_only`` in the WORK lane and ``untrusted_content``. No body, preview, attachment, thread id, label list,
recipient or account value is kept: ``body`` is None with ``body_status`` ``disabled``. ``ref`` is
``mail:gmail:<16 hex>``, a SHA-256 of the account and the message id, so the raw provider id is not kept. Drafts, spam
and trash are dropped. Error codes are content-free (a transport code that is not a plain code becomes
``read_failed``).
"""
from __future__ import annotations

import hashlib
import math
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr

from ..schedule import current_zone, to_utc
from . import base, mail

SOURCE = mail.SOURCE
TOOL = "connectors__gmail__FETCH_EMAILS"
PROVIDER = "hermes"
LABELS = ["INBOX", "UNREAD"]
DROP_LABELS = {"DRAFT", "SPAM", "TRASH"}
AUTOMATED_LABELS = {"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_UPDATES"}
LIST_LABELS = {"CATEGORY_FORUMS"}
PAGE_SIZE = 100
MAX_PAGES = 5
MAX_TOKEN = 512
FUTURE_SKEW = timedelta(minutes=5)
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _check(cfg) -> tuple[str, str, float, float, int]:
    if not isinstance(cfg, dict) or cfg.get("provider") != PROVIDER:
        raise base.CollectorError("config_invalid")
    account, lane, timeout = cfg.get("account"), cfg.get("connector_lane"), cfg.get("timeout_s")
    since_h, limit = cfg.get("since_h", 24), cfg.get("limit", 200)
    if (not isinstance(account, str) or not account.strip() or lane not in base.LANES
            or not _num(timeout) or timeout <= 0 or not _num(since_h) or since_h <= 0
            or isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0):
        raise base.CollectorError("config_invalid")
    return account, lane, float(timeout), float(since_h), limit


def _malformed() -> base.CollectorError:
    return base.CollectorError("malformed")


def _received(m: dict) -> datetime:
    if "messageTimestamp" in m:
        value = m["messageTimestamp"]
        if not isinstance(value, str):
            raise _malformed()
        try:
            dt = datetime.fromisoformat(value)
        except ValueError as exc:
            raise _malformed() from exc
        if dt.tzinfo is None or dt.utcoffset() is None:
            raise _malformed()
        return dt
    value = m.get("internalDate")
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise _malformed()
    return datetime.fromtimestamp(value / 1000, timezone.utc)


def _message(m) -> dict:
    """One listed message -> its kept metadata, or ``malformed``."""
    if not isinstance(m, dict):
        raise _malformed()
    mid, labels = m.get("messageId"), m.get("labelIds")
    subject, sender = m.get("subject"), m.get("sender")
    if (not isinstance(mid, str) or not mid.strip() or not isinstance(labels, list)
            or not all(isinstance(x, str) for x in labels) or not set(LABELS) <= set(labels)
            or not isinstance(subject, (str, type(None))) or not isinstance(sender, (str, type(None)))):
        raise _malformed()
    return {"id": mid, "labels": set(labels), "subject": subject or "", "sender": sender, "received": _received(m)}


def _page(doc) -> tuple[list, str | None]:
    if not isinstance(doc, dict) or doc.get("error") or doc.get("successful") is False:
        raise _malformed()
    token = doc.get("nextPageToken")
    if token is not None and (not isinstance(token, str) or not token or len(token) > MAX_TOKEN):
        raise _malformed()
    if "messages" not in doc:
        if token is not None:
            raise _malformed()
        return [], None
    if not isinstance(doc["messages"], list):
        raise _malformed()
    return [_message(m) for m in doc["messages"]], token


def _clean(text: str) -> str:
    return "".join(" " if unicodedata.category(c) in ("Cc", "Cf") else c for c in text)


def collect(cfg: dict, now: datetime, *, read) -> base.Result:
    def body() -> base.Result:
        base.admit(cfg)
        account, lane, timeout, since_h, limit = _check(cfg)
        deadline = time.monotonic() + timeout
        cutoff = to_utc(now) - timedelta(hours=since_h)
        args = {"query": f"after:{(cutoff.date() - timedelta(days=1)):%Y/%m/%d}", "label_ids": list(LABELS),
                "max_results": PAGE_SIZE, "verbose": False, "include_payload": False, "ids_only": False,
                "include_spam_trash": False, "user_id": "me"}
        seen_tokens: set = set()
        found: dict = {}
        token = None
        for _ in range(MAX_PAGES):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise base.CollectorError("timeout")
            call = dict(args, page_token=token) if token else dict(args)
            try:
                doc = read(TOOL, call, account=account, timeout=remaining)
            except base.CollectorError as exc:
                code = exc.code if isinstance(exc.code, str) and _CODE.match(exc.code) else "read_failed"
                raise base.CollectorError(code) from None
            messages, token = _page(doc)
            for m in messages:
                found.setdefault(m["id"], m)
            if token is None:
                break
            if token in seen_tokens:
                raise _malformed()
            seen_tokens.add(token)
        else:
            raise base.CollectorError("incomplete_pages")

        upper = to_utc(now) + FUTURE_SKEW
        kept = [m for m in found.values()
                if not m["labels"] & DROP_LABELS and cutoff <= to_utc(m["received"]) <= upper]
        kept.sort(key=lambda m: (to_utc(m["received"]), m["id"]), reverse=True)
        fetched = base.stamp(now)
        records = []
        for m in kept[:limit]:
            _, address = parseaddr(m["sender"] or "")
            listed = bool(m["labels"] & LIST_LABELS)
            role = mail.sender_role(address, listed, bool(m["labels"] & AUTOMATED_LABELS))
            subject = base.clip(_clean(m["subject"]), 160) or ""
            needs_reply = role == "person" and ("STARRED" in m["labels"] or bool(mail._ASKS.search(subject))
                                                or bool(mail._PREFIX.match(subject)))
            domain = address.rsplit("@", 1)[-1].casefold() if "@" in address else None
            ref = "mail:gmail:" + hashlib.sha256(f"{account}\0{m['id']}".encode()).hexdigest()[:16]
            records.append(base.record(
                lane, SOURCE, ref, fetched, account=None, sender_role=role, sender_domain=base.clip(domain, 80),
                subject=subject, subject_hash=mail.subject_hash(_clean(m["subject"])),
                received=m["received"].astimezone(current_zone()).isoformat(timespec="seconds"), unread=True,
                flagged="STARRED" in m["labels"], needs_reply=needs_reply, pointer_only=lane == "work",
                untrusted_content=True, body=None, body_status="disabled", body_truncated=False, attachments=[]))
        records.sort(key=lambda r: r["ref"])
        return base.Result(records, base.coverage(SOURCE, True, None, len(records)))

    return base.guarded(SOURCE, body)
