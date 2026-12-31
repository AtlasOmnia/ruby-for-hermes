"""Pure, all-or-nothing decoder for bounded TickTick undone-task results.

The public Task schema is from Open API; the MCP envelopes are compatibility
assumptions. Never infer that an unrecognized answer means no open tasks.
"""
from __future__ import annotations

from datetime import date, datetime
import json
import math
import re
import unicodedata
from zoneinfo import ZoneInfo

_PRIORITY = {5: "p1", 3: "p2", 1: "p3", 0: "p4"}
_FIELDS = frozenset("""
    id projectId title content desc isAllDay startDate dueDate timeZone reminders
    repeatFlag repeatFrom priority status completedTime sortOrder items tags kind
    parentId assigneeUsername focusSummaries
""".split())
_DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
_STAMP = re.compile(_DATE + r"T[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?"
                    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):?[0-5][0-9])")


def _unique(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError
    return obj


def _finite(raw):
    number = float(raw)
    if not math.isfinite(number):
        raise ValueError
    return number


def _json(text):
    if not isinstance(text, str) or len(text) > 1_048_576:
        raise ValueError
    return json.loads(text, object_pairs_hook=_unique, parse_constant=_finite, parse_float=_finite)


def _rows(value):
    if isinstance(value, dict) and value.keys() == {"tasks"}:
        value = value["tasks"]
    if not isinstance(value, list) or len(value) > 200:
        raise ValueError
    return value


def _text_rows(blocks):
    decoded = []
    remaining = 1_048_576
    for block in blocks:
        if not isinstance(block, dict) or block.keys() != {"type", "text"} or block["type"] != "text":
            raise ValueError
        text = block["text"]
        if not isinstance(text, str) or len(text) > remaining:
            raise ValueError
        remaining -= len(text)
        decoded.append(_json(text))
    # A single block may contain the whole batch. Never concatenate pages.
    if len(decoded) == 1 and (isinstance(decoded[0], list) or
                              isinstance(decoded[0], dict) and "tasks" in decoded[0]):
        return _rows(decoded[0])
    if not all(isinstance(row, dict) and "id" in row for row in decoded):
        raise ValueError
    return decoded


def _unwrap(payload):
    if isinstance(payload, dict) and "result" in payload:
        if payload.keys() != {"result"} and not (
            payload.keys() == {"jsonrpc", "id", "result"} and payload["jsonrpc"] == "2.0"
            and type(payload["id"]) in (int, str)
        ):
            raise ValueError
        payload = payload["result"]
        if isinstance(payload, str):
            payload = _json(payload)
    if not isinstance(payload, dict) or "tasks" in payload:
        return _rows(payload)
    # MCP result metadata is opaque; never use it as task data.
    if (payload.keys() - {"content", "structuredContent", "isError", "_meta"}
            or ("_meta" in payload and not isinstance(payload["_meta"], dict))
            or payload.get("isError", False) is not False):
        raise ValueError
    blocks = payload.get("content", [])
    if not isinstance(blocks, list) or len(blocks) > 200:
        raise ValueError
    if "structuredContent" not in payload:
        if not blocks:
            raise ValueError
        return _text_rows(blocks)
    structured = payload["structuredContent"]
    if not isinstance(structured, dict):
        raise ValueError
    if structured.keys() == {"result"} and isinstance(structured["result"], list):
        structured = structured["result"]
    rows = _rows(structured)
    if blocks:
        # Compare all fields in order, before projection. Python equates false with 0.
        if json.dumps(rows, sort_keys=True, allow_nan=False) != json.dumps(
                _text_rows(blocks), sort_keys=True, allow_nan=False):
            raise ValueError
    return rows


def _due(row, now):
    raw = row["dueDate"]
    all_day = row.get("isAllDay")
    if not isinstance(raw, str) or ("isAllDay" in row and type(all_day) is not bool):
        raise ValueError
    if re.fullmatch(_DATE, raw) and all_day is not False:
        return date.fromisoformat(raw).isoformat()
    if not _STAMP.fullmatch(raw):
        raise ValueError
    stamp = datetime.fromisoformat(raw)
    if not all_day:
        return stamp.isoformat()
    zone = now.tzinfo
    if "timeZone" in row:
        name = row["timeZone"]
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_+/-]{1,100}", name):
            raise ValueError
        zone = ZoneInfo(name)
    return stamp.astimezone(zone).date().isoformat()


# Only aliases of known fields, never a general key conversion.
_ALIASES = {re.sub(r"[A-Z]", lambda m: "_" + m[0].lower(), key): key for key in _FIELDS}


_ALIASES["timezone"] = "timeZone"
# Extra MCP fields observed in #50. Check types but never project them into tasks.
_MCP_FIELDS = {"column_id": str, "column_name": str, "created_time": str, "modified_time": str,
               "etag": str, "is_floating": bool, "progress": int}


def _task(row, lane, now):
    if not isinstance(row, dict):
        raise ValueError
    canonical = {_ALIASES.get(key, key): value for key, value in row.items()}
    if len(canonical) != len(row):
        raise ValueError
    for key in canonical.keys() - _FIELDS:
        if type(canonical[key]) is not _MCP_FIELDS.get(key):
            raise ValueError
    row = canonical
    status = row.get("status", 0)  # The query itself selects undone tasks.
    if (type(status) is not int or status != 0 or row.get("completedTime") is not None
            or row.get("kind", "TEXT") not in ("TEXT", "CHECKLIST")):
        raise ValueError
    tid, title, priority = row["id"], row["title"], row["priority"]
    if not isinstance(tid, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", tid):
        raise ValueError
    if type(priority) is not int or priority not in _PRIORITY:
        raise ValueError
    if not isinstance(title, str) or len(title) > 4096:
        raise ValueError
    title = "".join(" " if unicodedata.category(c).startswith("C") else c for c in title)
    title = " ".join(unicodedata.normalize("NFC", title).split())
    if not title:
        raise ValueError
    return {"id": tid, "title": title, "due": _due(row, now),
            "priority": _PRIORITY[priority], "lane": lane}


def tasks(payload, *, lane: str, now: datetime) -> list[dict[str, str]]:
    """Return canonical tasks or raise content-free ValueError for the entire batch."""
    try:
        if lane not in ("personal", "business", "work") or not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError
        result = [_task(row, lane, now) for row in _unwrap(payload)]
        for task in result:
            due = task["due"]
            day = (date.fromisoformat(due) if len(due) == 10 else
                   datetime.fromisoformat(due).astimezone(now.tzinfo).date())
            if day != now.date():
                raise ValueError
        if len({task["id"] for task in result}) == len(result):
            return result
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError, OSError):
        # Raise outside the handler: even __context__ must not retain decoder input.
        pass
    raise ValueError("bad_result")
