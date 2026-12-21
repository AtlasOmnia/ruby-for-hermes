"""Pure private concert discovery over a complete, host-attested snapshot."""
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


_KEYS = set("busy travel artists interests favorites sources records previous".split())
_TIMES = ("opens", "closes", "start", "end")
_IDENTITY = ("artist", "region", "zone")
_FACTS = (*_IDENTITY, *_TIMES, "registration", "status", "revision")
_FRESH = 6 * 3600
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def _require(condition):
    if not condition:
        raise ValueError("invalid discovery snapshot")


def _row(value, keys):
    _require(type(value) is dict and value.keys() == set(keys))


def _rows(value, limit=256):
    _require(type(value) is list and len(value) <= limit)
    return value


def _token(value):
    _require(type(value) is str and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value))
    return value


def _time(value):
    _require(type(value) is int and 0 <= value <= 32503680000)
    return value


def _zone(name):
    _require(type(name) is str and len(name) <= 64 and
             (name == "UTC" or re.fullmatch(r"[A-Za-z_]+(?:/[A-Za-z0-9_+-]+){1,2}", name))
             and not name.startswith(("right/", "posix/")))
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError("invalid discovery zone") from None


def _register(rows, now, *, favorites):
    # One current row per scope; duplicate or competing states are ambiguous.
    result = {}
    for row in _rows(rows):
        fields = ("artist", "state", "since", "expires")
        _row(row, fields if favorites else (*fields, "region", "scope"))
        since, expires = _time(row["since"]), _time(row["expires"])
        _require(0 < expires - since <= 90 * 86400)
        if favorites:
            key = _token(row["artist"])
            states = ("stated", "removed", "mentioned")
        else:
            region = _token(row["region"])
            if row["scope"] == "favorites":
                _require(row["artist"] is None)
            else:
                _require(row["scope"] == "specific")
                _token(row["artist"])
            key = (region, row["artist"])
            states = ("granted", "revoked", "mentioned")
        _require(key not in result and row["state"] in states)
        result[key] = expires if row["state"] == states[0] and since <= now < expires else 0
    return result


def _catalog(artists, sources):
    for table in (artists, sources):
        _require(type(table) is dict and len(table) <= 256)
        for key in table:
            _token(key)
    # Public stage names only, curated independently of all listing content.
    for name in artists.values():
        _require(type(name) is str and len(name) <= 40 and
                 re.fullmatch(r"[A-Z][a-z]{0,15}(?: [A-Z][a-z]{0,15}){0,3}", name))
    for source in sources.values():
        _row(source, ("role", "owner", "region"))
        _require(source["role"] in ("organizer", "seller"))
        _token(source["owner"])
        _token(source["region"])


def _group(records, sources):
    groups = defaultdict(list)
    for row in _rows(records, 1024):
        _row(row, (*_FACTS, "source", "occurrence", "seen"))
        for field in ("source", "occurrence", "artist", "region"):
            _token(row[field])
        for field in (*_TIMES, "seen"):
            _time(row[field])
        if row["registration"] is not None:
            _time(row["registration"])
        _require(type(row["revision"]) is int and 1 <= row["revision"] <= 2147483647)
        _require(type(row["zone"]) is str and len(row["zone"]) <= 64)
        _require(row["status"] in ("scheduled", "cancelled", "sold_out", "postponed"))
        if row["source"] in sources:
            groups[row["occurrence"]].append(row)
    return groups


def _consensus(rows, sources, now):
    first = rows[0]
    owners = {"organizer": set(), "seller": set()}
    for row in rows:
        source = sources[row["source"]]
        if (source["region"] != row["region"] or row["status"] != "scheduled"
                or not 0 <= now - row["seen"] < _FRESH
                or any(row[k] != first[k] for k in _FACTS)):
            return False
        owners[source["role"]].add(source["owner"])
    return bool(owners["organizer"] and owners["seller"] and
                owners["organizer"].isdisjoint(owners["seller"]))


def _consistent(rows, history):
    # A withdrawal is terminal for this occurrence. A change needs a strictly
    # newer shared revision and a newer observation from both parties.
    current = rows[0]
    earliest = min(r["seen"] for r in rows)
    for old in history:
        if (old["status"] == "cancelled" or old["revision"] > current["revision"]
                or any(old[k] != current[k] for k in _IDENTITY)):
            return False
        if old["revision"] == current["revision"]:
            if any(old[k] != current[k] for k in _FACTS):
                return False
            if not any(r["source"] == old["source"] and r["seen"] >= old["seen"] for r in rows):
                return False
        elif earliest <= old["seen"]:
            return False
    return True


def _display(stamp, tz):
    local = datetime.fromtimestamp(stamp, tz)
    if local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset():
        return None
    clock = local.strftime("%H:%M:%S" if local.second else "%H:%M")
    return f"{_MONTHS[local.month-1]} {local.day}, {local.year} {clock} {local:%z}"


def _candidate(row, name, tz, now, busy, travel, until):
    opens, closes, start, end = (row[k] for k in _TIMES)
    registration = row["registration"]
    cutoff = closes if registration is None else registration
    if not (opens < closes <= start < end and now < cutoff and now < start - travel):
        return None
    if registration is not None and registration > opens:
        return None
    if any(a < end + travel and b > start - travel for a, b in busy):
        return None
    dates = {k: _display(row[k], tz) for k in _TIMES}
    if None in dates.values():
        return None
    details = ""
    if registration is not None:
        deadline = _display(registration, tz)
        if not deadline:
            return None
        details = f"Registration closes {deadline}. "
    if opens > now:
        details += f"Sale opens {dates['opens']}. "
        until = min(until, opens)
    text = (f"{name} concert: {dates['start']} to {dates['end']}. {details}"
            f"Sale closes {dates['closes']}. The organizer and seller agree. "
            "Your calendar looks clear with travel time included.")
    return dict(id=sha256(("concert:" + row["occurrence"]).encode()).hexdigest(),
                kind="concert", text=text, until=min(until, cutoff, start - travel),
                priority=2, decision_by=min(cutoff, start - travel),
                evidence=["explicit_interest", "independent_sources", "calendar_fit"])


def propose(data, *, now, zone):
    """Return fresh review candidates; never write back or renew a grant."""
    _time(now)
    tz = _zone(zone)
    _require(type(data) is dict and data.keys() <= _KEYS)
    if data.keys() != _KEYS:
        return []
    travel = data["travel"]
    _require(type(travel) is int and 1 <= travel <= 86400)
    busy = _rows(data["busy"], 4096)
    for span in busy:
        _require(type(span) is list and len(span) == 2 and _time(span[0]) < _time(span[1]))
    artists, sources = data["artists"], data["sources"]
    _catalog(artists, sources)
    grants = _register(data["interests"], now, favorites=False)
    favorites = _register(data["favorites"], now, favorites=True)
    history = _group(data["previous"], sources)
    results = []
    for occurrence, rows in _group(data["records"], sources).items():
        row = rows[0]
        artist, region = row["artist"], row["region"]
        if artist not in artists or row["zone"] != zone:
            continue
        # A specific entry takes precedence, including an explicit opt-out.
        category = min(grants.get((region, None), 0), favorites.get(artist, 0))
        expires = grants.get((region, artist), category)
        if not expires or not _consensus(rows, sources, now):
            continue
        if not _consistent(rows, history[occurrence]):
            continue
        until = min(expires, min(r["seen"] for r in rows) + _FRESH)
        item = _candidate(row, artists[artist], tz, now, busy, travel, until)
        if item:
            results.append(item)
    return sorted(results, key=lambda item: (item["decision_by"], item["id"]))