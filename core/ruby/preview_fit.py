"""Offline suggestions for private review. No booking, task edits or provider calls."""
from datetime import datetime, time, timedelta
from hashlib import sha256
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


_LABELS = {
    "fold_towels": "fold the towels",
    "sort_batteries": "sort the spare batteries",
    "dryer_vent": "clean the dryer vent hose",
    "repot_basil": "repot the basil",
    "sort_notes": "sort your notes",
    "draft_outline": "draft the outline",
    "paint_shelf": "paint the shelf",
    "replace_filter": "replace the filter",
    "call_shop": "call the shop",
    "organize_drawer": "organize the drawer",
    "review_list": "review the checklist",
    "water_plants": "water the plants",
}
_FIELDS = {"id", "label", "status", "priority", "minutes", "effort", "hours", "place",
           "supplies", "available_at", "due"}
_GAP = 600
_LIMIT = 4102444800  # through 2100-01-01 UTC
_DAYS = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
_MONTHS = "January February March April May June July August September October November December".split()


def _require(ok):
    if not ok:
        raise ValueError("invalid planning input")


def _stamp(value):
    _require(type(value) is int and 0 <= value <= _LIMIT)


def _timezone(name):
    _require(type(name) is str and len(name) <= 100 and
             re.fullmatch(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*", name)
             and name.split("/")[0] not in ("localtime", "posix", "right", "posixrules"))
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, OSError, ValueError):
        raise ValueError("invalid planning input") from None


def _intervals(rows, location=False):
    _require(type(rows) is list and len(rows) <= 512)
    for row in rows:
        _require(type(row) is list and len(row) == (3 if location else 2))
        _stamp(row[0])
        _stamp(row[1])
        _require(row[0] < row[1])
        if location:
            _require(row[2] in ("home", "office"))
    merged = []
    for row in sorted(rows):
        if merged and row[0] <= merged[-1][1] and row[2:] == merged[-1][2:]:
            merged[-1][1] = max(row[1], merged[-1][1])
        else:
            _require(not merged or row[0] >= merged[-1][1])
            merged.append(row.copy())
    return merged


def _tasks(rows, now):
    _require(type(rows) is list and len(rows) <= 64)
    seen = set()
    eligible = []
    for t in rows:
        _require(type(t) is dict and t.keys() == _FIELDS)
        key = t["id"]
        _require(type(key) is str and re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", key) and key not in seen)
        seen.add(key)
        _require(type(t["label"]) is str and t["label"] in _LABELS)
        _require(t["status"] in ("open", "resolved", "held", "unknown"))
        _require(t["effort"] in ("light", "heavy"))
        _require(t["hours"] in ("business", "personal"))
        _require(t["place"] in ("any", "home", "office"))
        _require(type(t["priority"]) is int and 1 <= t["priority"] <= 3)
        m = t["minutes"]
        _require(type(m) is list and len(m) == 2 and all(type(v) is int for v in m)
                 and 2 <= m[0] <= m[1] <= 180)
        if t["due"] is not None:
            _stamp(t["due"])
        _require(t["supplies"] in ("ready", "unknown", "missing", "expected"))
        if t["supplies"] == "expected":
            _stamp(t["available_at"])
            if t["available_at"] <= now:
                continue  # elapsed ETA isn't confirmation
        else:
            _require(t["available_at"] is None)
        if t["status"] == "open" and (t["due"] is None or now < t["due"]):
            eligible.append(t)

    def rank(t):
        due = t["due"] if t["due"] is not None else _LIMIT + 1
        return (due > now + 86400, due if due <= now + 86400 else 0,
                -t["priority"], due, t["effort"] == "heavy", t["minutes"][1], t["id"])

    return sorted(eligible, key=rank)


def _wall(day, hour, tz):
    local = datetime.combine(day, time(hour), tz)
    stamp = int(local.timestamp())
    if local.utcoffset() == local.replace(fold=1).utcoffset() and datetime.fromtimestamp(stamp, tz) == local:
        return stamp
    return None


def _first(start, end, duration, blocks):
    # All bounds are absolute seconds. Round up again after every collision.
    start = (start + 299) // 300 * 300
    for left, right in blocks:
        if start + duration > end:
            return None
        if start + duration <= left - _GAP:
            break
        if start < right + _GAP:
            start = (right + _GAP + 299) // 300 * 300
    return start if start + duration <= end else None


def _slot(t, now, tz, blocks, locations):
    duration = t["minutes"][1] * 60
    earliest = max(now + _GAP, t["available_at"] or now)
    latest = t["due"] - _GAP if t["due"] is not None else _LIMIT
    windows = [(0, _LIMIT)] if t["place"] == "any" else [
        (a, b) for a, b, place in locations if place == t["place"]]
    business = t["hours"] == "business"
    today = datetime.fromtimestamp(now, tz).date()
    choices = []
    for delta in range(7):
        day = today + timedelta(days=delta)
        if business and day.weekday() >= 5:
            continue
        opening, late, close = (_wall(day, h, tz) for h in (9, 16, 17 if business else 21))
        if None in (opening, late, close) or close - opening != (8 if business else 12) * 3600:
            continue
        load = sum(max(0, min(b, close) - max(a, opening)) for a, b in blocks)
        pressured = load >= 4 * 3600
        heavy = t["effort"] == "heavy" or duration > 3600
        # Under pressure keep a fallback for tight deadlines, but prefer a later
        # light task or a quieter day for focused work.
        bands = [(opening, 0)]
        if pressured:
            bands = [(opening, 1)] if heavy else [(late, 0), (opening, 1)]
        for lower, penalty in bands:
            for a, b in windows:
                lo, hi = max(lower, a, earliest), min(close, b, latest)
                if lo + duration > hi:
                    continue
                start = _first(lo, hi, duration, blocks)
                if start is not None:
                    choices.append((penalty, start, pressured))
                    break
    if choices:
        _, start, pressured = min(choices)
        return start, start + duration, pressured
    return None


def _when(start, tz):
    d = datetime.fromtimestamp(start, tz)
    return (f"{_DAYS[d.weekday()]}, {_MONTHS[d.month-1]} {d.day}, {d.year} "
            f"at {d:%H:%M} (UTC{d:%z})")


def propose(data, *, now, zone):
    """Return fresh, nonbinding review candidates in allocation order."""
    return _propose(data, now, zone, set(), {})


def _propose(data, now, zone, skip, return_limits, last_chance=None):
    _stamp(now)
    _require(now < _LIMIT)
    tz = _timezone(zone)
    _require(type(data) is dict and data.keys() <= {"busy", "tasks", "locations"})
    tasks = _tasks(data.get("tasks", []), now)
    locations = _intervals(data.get("locations", []), location=True)
    if "busy" not in data:
        return []
    blocks = _intervals(data["busy"])
    result = []
    for t in tasks:
        key = sha256(("task:" + t["id"]).encode()).hexdigest()
        if key in skip:
            continue
        action = _LABELS[t["label"]]
        supplies = t["supplies"]
        until = min(now + 3600, t["due"] or _LIMIT)
        if supplies == "unknown":
            text = f"Do you have the supplies you need to {action}?"
            if t["label"] == "repot_basil":
                text = "Do you have a suitable pot and potting soil handy for the basil?"
            reasons = ["check_supplies"]
        elif supplies == "missing":
            text = f"Would you like help comparing supplies from Amazon or Walmart to {action}?"
            reasons = ["missing_supplies"]
        else:
            slot = _slot(t, now, tz, blocks, locations)
            if slot is None:
                continue
            start, end, pressured = slot
            if (last_chance is not None and t["due"] and start <= now + 4200
                    and _slot(t, now + 3600, tz, blocks, locations) is None):
                last_chance.add(key)
            blocks.append([start, end])
            blocks.sort()
            # A fresh snapshot must reproduce the same appointment at return.
            # Its review TTL is not the time at which that appointment ends.
            return_limits[key] = min(start, t["available_at"] or _LIMIT)
            until = min(until, start)
            low, high = t["minutes"]
            estimate = str(low) if low == high else f"{low}–{high}"
            prefix = ""
            reasons = ["buffered_slot", "busy_day" if pressured else "lighter_day"]
            if t["place"] != "any":
                reasons.append("location_window")
            if supplies == "expected":
                prefix = "If the supplies arrive as expected, "
                reasons.append("conditional_supplies")
                until = min(until, t["available_at"])
            elif not pressured and high <= 20 and t["effort"] == "light":
                prefix = "For a quick win, "
                reasons.append("quick_win")
            elif pressured:
                prefix = "With a busy day, "
            ask = "could" if prefix else "Could"
            text = (f"{prefix}{ask} you {action} on {_when(start, tz)}? "
                    f"Allow about {estimate} minutes, plus a little breathing room.")
        result.append(dict(id=key, kind="task",
                           text=text, until=until, priority=t["priority"], decision_by=t["due"],
                           evidence=reasons))
    return result