"""Is a prepared offer still about something open? A bounded, read-only look at the local store (``assess``).

Codes: ``current`` (the offer's own linked personal candidate is still open and unexpired), ``stale`` (that exact
candidate was settled done / dropped by a dated, message-referenced settle record written after the offer was drafted
and not after ``now``), ``unknown`` (everything else: no link, another lane, a mismatched ref or source, a close without
settle evidence, odd input, a store error). Missing or closed is never read as done.

No writes, no transactions, no logging, no model or network calls: two keyed SELECTs on the caller's connection.
"""
from __future__ import annotations

import json
from datetime import datetime

CODES = ("current", "stale", "unknown")
SETTLED = ("done", "dropped")   # ``extract.STATUSES``: written with ``payload.settled = {message_ref, at}``


def _aware(text) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None and dt.utcoffset() is not None else None


def _settled_at(payload) -> datetime | None:
    try:
        data = json.loads(payload) if isinstance(payload, str) else None
    except ValueError:
        return None
    settled = data.get("settled") if isinstance(data, dict) else None
    if not isinstance(settled, dict):
        return None
    ref = settled.get("message_ref")
    if not isinstance(ref, str) or not ref.strip():
        return None
    return _aware(settled.get("at"))


def _assess(conn, offer_id: int, now: datetime) -> str:
    offer = conn.execute("SELECT lane, item_ref, candidate_id, item_source, created_at FROM offers WHERE id = ?",
                         (offer_id,)).fetchone()
    if offer is None:
        return "unknown"
    lane, ref, cid, source, created = tuple(offer)
    drafted = _aware(created)
    if lane != "personal" or not ref or type(cid) is not int or drafted is None or now < drafted:
        return "unknown"
    cand = conn.execute("SELECT item_ref, lane, source, status, expires_at, payload FROM candidates WHERE id = ?",
                        (cid,)).fetchone()
    if cand is None:
        return "unknown"
    c_ref, c_lane, c_source, status, expires, payload = tuple(cand)
    if c_ref != ref or c_lane != "personal" or (source is not None and source != c_source):
        return "unknown"
    if status == "open":
        if expires is None:
            return "current"
        until = _aware(expires)
        return "current" if until is not None and until > now else "unknown"
    if status in SETTLED:
        at = _settled_at(payload)
        if at is not None and drafted < at <= now:
            return "stale"
    return "unknown"


def assess(conn, offer_id: int, now) -> str:
    """``current`` | ``stale`` | ``unknown`` for this offer from the local store as it is now. Never raises."""
    if type(offer_id) is not int or not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        return "unknown"
    try:
        code = _assess(conn, offer_id, now)
    except Exception:  # noqa: BLE001 — an unreadable store is not evidence either way
        return "unknown"
    return code if code in CODES else "unknown"
