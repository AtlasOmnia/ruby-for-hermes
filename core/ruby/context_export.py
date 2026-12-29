"""Opt-in import of sanitized conversation summaries (``ruby-conversation-summary/v1``) into the context store.

The input is one **summary** that the user exported on purpose, read from stdin by the caller: never a raw chat
database, transcript or message list. This module performs no IO, opens no file or database and starts no process.
It validates the export strictly and maps it, field by field, onto one inert ``ruby-context/v1`` ``conversation``
payload, which then goes through :func:`ruby.context_store.import_payload` (and so through the single
``ruby.context_input`` parser, allowlist, de-duplication, tombstones and revocation) like any other context item.

Accepted shape (exactly these keys, strict UTF-8 JSON, at most 16 KiB, no duplicate keys, no NaN/Infinity)::

    {"schema": "ruby-conversation-summary/v1", "source": "<allowed source>", "conversation_id": "<id>",
     "summary": "<1-4000 chars>", "started_at": "<ISO 8601 with offset>", "ended_at": "<ISO 8601 with offset>",
     "turns": <int 1-10000>, "expires_at": "<ISO 8601 with offset>"}

Mapping: ``id`` = ``conv:<conversation_id>``, ``kind`` = ``conversation``, ``text`` = ``summary``, ``observed_at`` =
``ended_at``, ``expires_at`` unchanged. ``started_at`` and ``turns`` are metadata: checked for shape and order, then
dropped. They are never stored, shown, ranked or read as instructions, and they are not part of the item identity.

Refusals are :class:`ruby.context_store.ContextError` with fixed ``invalid_export:<code>`` codes and no chained
exception, so rejected content never reaches output or logs.
"""
from __future__ import annotations

import json
import re

from . import context_input as ci
from . import context_store as cs

SCHEMA = "ruby-conversation-summary/v1"
FIELDS = frozenset({"schema", "source", "conversation_id", "summary", "started_at", "ended_at", "turns",
                    "expires_at"})
MAX_BYTES = ci.MAX_BYTES
MAX_SUMMARY_CHARS = ci.MAX_TEXT_CHARS
MAX_TURNS = 10_000
ID_PREFIX = "conv:"
KIND = "conversation"
CONVERSATION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")   # ID_PREFIX + this always fits ci.CONTEXT_ID


def _bad(code: str):
    raise cs.ContextError("invalid_export:" + code) from None


def to_context(raw: bytes, *, source: str, now) -> bytes:
    """Validate one export from ``source`` and return the equivalent ``ruby-context/v1`` payload bytes."""
    cs.check_source(source)
    t = cs._utc(now)
    if type(raw) is not bytes:
        _bad("bytes")
    if not raw:
        raise cs.ContextError("empty_input")
    if len(raw) > MAX_BYTES:
        raise cs.ContextError("too_large")
    doc = ci._decode(raw)
    if not isinstance(doc, dict):
        _bad("not_json")
    if set(doc) != FIELDS:
        _bad("fields")
    if doc["schema"] != SCHEMA:
        _bad("schema")
    if doc["source"] != source:
        _bad("source_mismatch")
    cid = doc["conversation_id"]
    if not isinstance(cid, str) or not CONVERSATION_ID.fullmatch(cid):
        _bad("id")
    summary = doc["summary"]
    if not isinstance(summary, str) or not summary.strip() or len(summary) > MAX_SUMMARY_CHARS \
            or ci._has_lone_surrogate(summary):
        _bad("summary")
    turns = doc["turns"]
    if type(turns) is not int or not 1 <= turns <= MAX_TURNS:
        _bad("turns")
    started, ended, expires = (ci._timestamp(doc[f]) for f in ("started_at", "ended_at", "expires_at"))
    if started is None or ended is None or expires is None:
        _bad("timestamp")
    if started > ended:
        _bad("order")
    if ended > t:
        _bad("future")
    if expires <= t:
        _bad("expired")
    mapped = {"schema": ci.SCHEMA, "source": source, "id": ID_PREFIX + cid, "kind": KIND, "text": summary,
              "observed_at": ended.isoformat(), "expires_at": expires.isoformat()}
    return json.dumps(mapped, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def import_conversation(state: dict, raw: bytes, *, source: str, now, max_items: int = cs.MAX_ITEMS) -> tuple:
    """Store one export as a ``conversation`` item. Returns ``(result, key)`` as :func:`context_store.import_payload`.

    The context switch and the source allowlist are checked before the export is parsed at all.
    """
    cs.check_source(source)
    t = cs._utc(now)
    if not state["enabled"]:
        raise cs.ContextError("context_off")
    if source not in state["sources"]:
        raise cs.ContextError("source_not_allowed")
    return cs.import_payload(state, to_context(raw, source=source, now=t), source=source, now=t,
                             max_items=max_items)
