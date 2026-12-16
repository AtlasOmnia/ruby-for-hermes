"""Strict inert parser for external context payloads (``ruby-context/v1``).

This is deliberately separate from notification intake (``ruby.intake``). A
parsed payload is plain data: it carries no permissions, actions or delivery
rights, and no field is interpreted as an instruction. The parser performs no
IO; storage, preview, deletion, revocation, duplicate suppression and expiry
sweeps belong to the caller.

Errors are plain ``ValueError`` with fixed, content-free messages and no
chained exception, so rejected payload content never reaches logs.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

SCHEMA = "ruby-context/v1"
MAX_BYTES = 16 * 1024
MAX_TEXT_CHARS = 4000
MAX_TIMESTAMP_CHARS = 40
KINDS = frozenset({"conversation", "preference", "commitment", "development"})
FIELDS = frozenset({"schema", "source", "id", "kind", "text", "observed_at", "expires_at"})
SOURCE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
CONTEXT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


class _Reject(Exception):
    """Internal signal; converted to a content-free ValueError outside any handler."""


def _no_duplicates(pairs: list) -> dict:
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise _Reject
    return dict(pairs)


def _no_constants(_name: str) -> object:
    raise _Reject


def _decode(raw: bytes) -> object | None:
    """Return the decoded JSON value, or None when it is not strict UTF-8 JSON."""
    try:
        text = raw.decode("utf-8", errors="strict")
        return json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constants)
    except (_Reject, ValueError, RecursionError):
        return None


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not 0 < len(value) <= MAX_TIMESTAMP_CHARS:
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError:
        return None


def _has_lone_surrogate(text: str) -> bool:
    return any("\ud800" <= ch <= "\udfff" for ch in text)


def parse_context(raw: bytes, *, source: str, now: datetime) -> dict:
    """Validate one external context payload from the configured ``source``.

    Returns a new dict with exactly the seven schema fields as strings, with
    timestamps normalized to UTC ISO 8601. Raises ``ValueError`` otherwise.
    """
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("context check time must be timezone-aware")
    if not isinstance(source, str) or not SOURCE_NAME.fullmatch(source):
        raise ValueError("configured context source is invalid")
    if type(raw) is not bytes:
        raise ValueError("context payload must be bytes")
    if len(raw) > MAX_BYTES:
        raise ValueError("context payload exceeds size limit")

    doc = _decode(raw)
    if not isinstance(doc, dict):
        raise ValueError("context payload is not a strict UTF-8 JSON object")
    if set(doc) != FIELDS:
        raise ValueError("context payload has unexpected or missing fields")
    if doc["schema"] != SCHEMA:
        raise ValueError("context payload schema is unsupported")
    if doc["source"] != source:
        raise ValueError("context payload source does not match configured source")

    ident = doc["id"]
    if not isinstance(ident, str) or not CONTEXT_ID.fullmatch(ident):
        raise ValueError("context payload id is invalid")
    kind = doc["kind"]
    if not isinstance(kind, str) or kind not in KINDS:
        raise ValueError("context payload kind is unsupported")
    text = doc["text"]
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_CHARS:
        raise ValueError("context payload text is empty or too long")
    if _has_lone_surrogate(text):
        raise ValueError("context payload text is not valid Unicode")

    observed = _timestamp(doc["observed_at"])
    expires = _timestamp(doc["expires_at"])
    if observed is None or expires is None:
        raise ValueError("context payload timestamps must be timezone-aware ISO 8601")
    current = now.astimezone(timezone.utc)
    if observed > current:
        raise ValueError("context payload observation is in the future")
    if expires <= current:
        raise ValueError("context payload has expired")

    return {
        "schema": SCHEMA,
        "source": source,
        "id": ident,
        "kind": kind,
        "text": text,
        "observed_at": observed.isoformat(),
        "expires_at": expires.isoformat(),
    }
