"""Pure arbitration of fresh, trusted preview producer outputs. Never dispatches."""
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_DAY = 86400
_MEMORY = 30 * _DAY
_MAX = 253402214399
_DEFAULT = object()


def _require(ok):
    if not ok:
        raise ValueError("invalid review input")


def _shape(obj, fields):
    _require(type(obj) is dict and obj.keys() == set(fields.split()))


def _number(n, low=0, high=_MAX):
    _require(type(n) is int and low <= n <= high)


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _hex(value):
    _require(type(value) is str and re.fullmatch("[0-9a-f]{64}", value))


def _policy(p, now):
    _shape(p, "generation consent private_review review_at zone quiet budget reserved")
    _number(p["generation"], 1)
    _number(p["review_at"])
    _number(p["budget"], 0, 3)
    _number(p["reserved"], 0, 3)
    _require(type(p["consent"]) is bool and type(p["private_review"]) is bool)
    hours = p["quiet"]
    _require(type(hours) is list and len(hours) == 2 and hours[0] != hours[1])
    start, end = hours
    _number(start, 0, 1439)
    _number(end, 0, 1439)
    zone = p["zone"]
    _require(type(zone) is str and len(zone) <= 96 and
             re.fullmatch(r"UTC|[A-Za-z_]+(?:/[A-Za-z0-9_+-]+){1,2}", zone))
    try:
        local = datetime.fromtimestamp(now, ZoneInfo(zone))
    except (ValueError, ZoneInfoNotFoundError, OverflowError, OSError):
        raise ValueError("invalid review input") from None
    minute = local.hour * 60 + local.minute
    return (minute - start) % 1440 < (end - start) % 1440


def _validate(item):
    _shape(item, "id kind text priority until decision_by evidence")
    _hex(item["id"])
    _require(item["kind"] in ("concert", "task"))
    _number(item["priority"], 1, 3)
    _number(item["until"])
    if item["decision_by"] is not None:
        _number(item["decision_by"])
    text = item["text"]
    _require(type(text) is str and 0 < len(text) <= 400 and text.strip() and text.isprintable())
    _require(not re.search(r"@|://|www\.|[a-f0-9]{64}|(?:javascript|data|mailto|file):|`|\$\(", text, re.I))
    codes = item["evidence"]
    _require(type(codes) is list and 1 <= len(codes) <= 6)
    for code in codes:
        _require(type(code) is str and len(code) <= 64 and
                 re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", code))


def _load(state, now):
    _require(type(state) is dict)
    if not state:
        return {"generation": 0, "revoked": False, "last": now, "rows": {}}
    _shape(state, "generation revoked last rows checksum")
    _hex(state["checksum"])
    _number(state["generation"], 1)
    _require(type(state["revoked"]) is bool)
    last = state["last"]
    _number(last, max(0, now - _MEMORY + 1), now)
    rows = state["rows"]
    _require(type(rows) is dict and len(rows) <= 96)
    for key, row in rows.items():
        _hex(key)
        _shape(row, "first end context copy status due returned")
        _hex(row["context"])
        _hex(row["copy"])
        first = row["first"]
        _number(first, max(0, last - _MEMORY + 1), last)
        _number(row["end"], first + 1, min(_MAX, first + 7 * _DAY))
        _require(row["status"] in ("open", "waiting", "closed"))
        if row["status"] != "closed":
            _require(not state["revoked"] and last < row["end"])
        if row["status"] == "waiting":
            _number(row["due"], first + 1, row["end"] - 1)
        else:
            _require(row["due"] is None)
        if row["returned"] is not None:
            _require(row["status"] == "closed")
            _number(row["returned"], first + 3600, min(last, row["end"] - 1))
    body = dict(state)
    _require(body.pop("checksum") == _digest(body))
    body["rows"] = {k: dict(r) for k, r in rows.items() if now - r["first"] < _MEMORY}
    return body


def _current(candidates, now, counts, limit):
    _require(type(candidates) is list and len(candidates) <= limit)
    unique = {}
    for item in candidates:
        _validate(item)
        key = item["id"]
        if key in unique:
            counts["duplicate"] += 1
            if unique[key] != item:
                unique[key] = None  # inconsistent snapshots: never choose either
        else:
            unique[key] = item
    current = {}
    for key, item in unique.items():
        if item is None:
            counts["conflict"] += 1
        elif now >= _end(item):
            counts["expired"] += 1
        else:
            current[key] = item
    return current


def _end(item):
    cutoff = item["decision_by"]
    return item["until"] if cutoff is None else min(item["until"], cutoff)


def _context(item):
    return _digest({k: v for k, v in item.items() if k != "until"})


def _copy(item):
    return _digest(" ".join(item["text"].casefold().split()))


def _close(row):
    row.update(status="closed", due=None)


def _feedback(events, rows, now, counts):
    _require(type(events) is list and len(events) <= 96)
    seen = set()
    for event in events:
        _require(type(event) is dict)
        action = event.get("action")
        _require(action in ("dismiss", "snooze", "follow_up"))
        _shape(event, "id action" if action == "dismiss" else "id action at")
        key = event["id"]
        _hex(key)
        _require(key not in seen and key in rows)
        seen.add(key)
        row = rows[key]
        if action == "dismiss":
            _close(row)
        else:
            _require(row["status"] == "open")
            _number(event["at"], max(now+1, row["first"]+3600), row["end"]-1)
            row.update(status="waiting", due=event["at"])
        counts[action] += 1


def _rank(item, now, rows, last_chance):
    deadline = item["decision_by"]
    imminent = deadline is not None and (deadline <= now + 3600 or item["id"] in last_chance)
    return (not imminent, deadline if imminent else 0,
            deadline is None or deadline > now + _DAY, -item["priority"],
            deadline if deadline is not None else _MAX + 1,
            item["id"] not in rows, "quick_win" not in item["evidence"], item["id"])


def advance(state, candidates, *, now, policy, feedback=_DEFAULT):
    """Return at most one private review item. Pass a complete new snapshot each time."""
    return _advance(state, candidates, now, policy, feedback, 256)


def _advance(state, candidates, now, policy, feedback, limit, last_chance=()):
    _number(now)
    body = _load(state, now)
    rows = body["rows"]
    counts = Counter()
    current = _current(candidates, now, counts, limit)
    _require(type(policy) is dict)
    quiet = _policy(policy, now) if policy else True
    generation = policy.get("generation", body["generation"])
    _require(generation >= body["generation"])
    changed = generation != body["generation"]
    revoked = not policy.get("consent") or (not changed and body["revoked"])
    body.update(generation=generation, revoked=revoked, last=now)

    def finish(reason, items=None):
        counts[reason] += 1
        result = dict(body, checksum=_digest(body)) if generation else {}
        return {"state": result, "items": items or [], "counts": dict(counts)}

    for key, row in rows.items():
        if row["status"] == "closed":
            continue
        item = current.get(key)
        if revoked or changed or not item or _context(item) != row["context"]:
            _close(row)
            continue
        row["end"] = min(row["end"], _end(item))
        due = row["due"]
        if now >= row["end"] or (due is not None and (due >= row["end"] or now >= due + _DAY)):
            _close(row)
    _feedback([] if feedback is _DEFAULT else feedback, rows, now, counts)
    if revoked:
        return finish("off")
    if not policy["private_review"]:
        return finish("not_private_review")
    if quiet:
        return finish("quiet")
    review = policy["review_at"]
    if not 0 <= now - review < 900:
        return finish("not_due")
    recent = [stamp for row in rows.values() for stamp in (row["first"], row["returned"])
              if stamp is not None and now - stamp < _DAY]
    if recent and now - max(recent) < 3600:
        return finish("cooldown")
    if len(recent) + policy["reserved"] >= policy["budget"]:
        return finish("budget")

    copies = {row["copy"] for row in rows.values()}
    for item in sorted(current.values(), key=lambda c: _rank(c, now, rows, last_chance)):
        key = item["id"]
        if key in rows:
            row = rows[key]
            if row["status"] != "waiting" or now < row["due"]:
                counts["seen"] += 1
                continue
            _close(row)
            row["returned"] = now
            return finish("returned", [item])
        if _copy(item) in copies:
            counts["duplicate"] += 1
            continue
        if len(rows) >= 96:
            return finish("full")
        rows[key] = dict(first=now, end=min(_end(item), now + 7 * _DAY),
                         context=_context(item), copy=_copy(item), status="open",
                         due=None, returned=None)
        return finish("shown", [item])
    return finish("empty")