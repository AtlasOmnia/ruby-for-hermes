"""Controls v4 intensity model (review P0.2 / P0.3 / P1.1): one resolver answers "what level applies now, and why",
with Max as the fifth level. Pure policy, no I/O (HOLD / STOP are passed in as callables, read only when a Max
candidate needs them).

Levels: ``quiet < balanced < active < close < max``. ``current`` (the installed behaviour) stays a legal default so
v1-v3 files upgrade exactly; ``custom`` takes ``{checks, nudges}`` from ``intensity.custom``; ``off`` exists only in
schedule rules (the hour strip's bottom step) and means quiet for that time, like off-hours.

Precedence, strongest first (review section 2, design decisions 2026-12-04):
  hours floor (send boundary) > STOP / HOLD / Pause > hours and ``off`` rules (tick gate) > quiet_extra / busy >
  override > schedule rule > default.
A Max candidate is void while any HOLD is on; an override Max is void after a STOP at/after its ``set_at`` (the v2
boost rule); a schedule or default Max is void for the rest of a local day that saw a STOP (the v3 rule). A void
candidate falls through to the next source, so a Stop never leaves anything above Close that day.

v1-v3 documents are upgraded in memory (:func:`upgrade`) and resolved by the same code; ``legacy`` keeps two v1-v3
rules exactly: Max inherits the base check cadence, and the hours are the legacy grid. Nothing is rewritten on disk.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import hours as H

LEVELS = ("quiet", "balanced", "active", "close", "max")
BASE_LEVELS = LEVELS[:-1]
DIMS = ("current",) + BASE_LEVELS                  # a checks / nudges table key
DEFAULT_LEVELS = ("current",) + LEVELS + ("custom",)
RULE_LEVELS = ("off",) + LEVELS
STRIP_LEVELS = RULE_LEVELS                          # the hour strip's steps, bottom to top
MAX = "max"
OFF = "off"
MAX_CHECKS = {"weekday": 30, "evening": 30, "weekend": 30}   # v4 Max looks every 30 min (owner agreed)
MAX_RULES = 48
ABOVE_CLOSE = (MAX,)
FALLBACK = "close"                                  # a void Max default falls back here (never above Close)


class IntensityError(ValueError):
    def __init__(self, code: str = "invalid:intensity"):
        super().__init__(code)
        self.code = code


def _ts(v) -> datetime:
    return datetime.fromisoformat(v)


def _utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc)


# ---------------------------------------------------------------- validation (v4 documents)

def validate_rules(rules, hours: dict) -> list:
    """Schedule rules ``{days, start, end, level}``: 30-min grid, start < end (end may be ``24:00``), inside every
    listed day's hours (refused, never clipped), no overlap on any day."""
    code = "invalid:intensity_schedule"
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise IntensityError(code)
    out, used = [], {d: [] for d in H.DAYS}
    for r in rules:
        if not isinstance(r, dict) or set(r) != {"days", "start", "end", "level"} or r["level"] not in RULE_LEVELS:
            raise IntensityError(code)
        ds = r["days"]
        if not isinstance(ds, list) or not ds or len(set(ds)) != len(ds) or any(x not in H.DAYS for x in ds):
            raise IntensityError(code)
        try:
            s, e = H._clock(r["start"]), H._clock(r["end"], end=True)
        except H.HoursError:
            raise IntensityError(code) from None
        if s >= e:
            raise IntensityError(code)
        for d in ds:
            v = hours["days"][d]
            if v == "off" or s < H.mins(v["start"]) or e > H.mins(v["end"]):
                raise IntensityError("invalid:intensity_outside_hours")
            if any(s < ue and us < e for us, ue in used[d]):
                raise IntensityError(code)
            used[d].append((s, e))
        out.append({"days": [d for d in H.DAYS if d in ds], "start": r["start"], "end": r["end"], "level": r["level"]})
    return out


def validate(block, hours: dict) -> dict:
    if not isinstance(block, dict) or set(block) != {"default", "schedule", "custom"}:
        raise IntensityError()
    dflt, custom = block["default"], block["custom"]
    if dflt not in DEFAULT_LEVELS:
        raise IntensityError()
    if dflt == "custom":
        if not isinstance(custom, dict) or set(custom) != {"checks", "nudges"} or custom["checks"] not in DIMS \
                or custom["nudges"] not in DIMS:
            raise IntensityError()
        custom = {"checks": custom["checks"], "nudges": custom["nudges"]}
    elif custom is not None:
        raise IntensityError()
    return {"default": dflt, "schedule": validate_rules(block["schedule"], hours), "custom": custom}


def uses_above_close(model: dict) -> bool:
    """Any Max anywhere (default, a rule, the override): the save needs the previewed digest."""
    i = model["intensity"]
    return i["default"] == MAX or any(r["level"] == MAX for r in i["schedule"]) or \
        bool(model.get("override") and model["override"]["level"] == MAX)


# ---------------------------------------------------------------- upgrade (v1-v3 -> v4 shape, in memory only)

def upgrade(norm: dict) -> dict:
    """A normalized v1 / v2 / v3 document as the v4 model. ``support`` -> ``intensity.default`` (+ ``custom``);
    ``support_schedule`` -> one every-day Max rule; ``support_boost`` -> a Max ``override``; ``override`` as is (the
    two never coexist); hours = the legacy grid; DND stays the legacy DND (kept beside, own zone)."""
    sup = norm["support"]
    custom = {"checks": sup["checks"], "nudges": sup["nudges"]} if sup["preset"] == "custom" else None
    rules = []
    sched = norm.get("support_schedule")
    if sched is not None:
        rules.append({"days": list(H.DAYS), "start": sched["start"], "end": sched["end"], "level": MAX})
    ovr = norm["override"]
    if norm.get("support_boost") is not None:
        b = norm["support_boost"]
        ovr = {"level": MAX, "set_at": b["set_at"], "expires_at": b["expires_at"]}
    return {"intensity": {"default": sup["preset"], "schedule": rules, "custom": custom}, "override": ovr,
            "hours": H.legacy_hours(norm["busy_suppression"]), "follow_through": norm["follow_through"],
            "legacy": True, "dnd": norm["dnd"]}


def from_v4(norm: dict) -> dict:
    return {"intensity": norm["intensity"], "override": norm["override"], "hours": norm["hours"],
            "follow_through": norm["follow_through"], "legacy": False, "dnd": None}


# ---------------------------------------------------------------- resolver

@dataclass
class Resolved:
    level: str                 # off | current | quiet..close | custom | max
    source: str                # hours | override | schedule | default
    checks_level: str          # a CHECKS key, or "max" (v4 Max: every 30 min)
    nudges_level: str          # a NUDGES key; what Max restores to
    max_on: bool
    max_source: str | None
    until: datetime | None     # when the source of ``level`` ends (None = no end today)
    off: bool                  # quiet now because of an ``off`` rule


def _dims(level: str, custom: dict | None) -> tuple[str, str]:
    if level == "custom":
        return custom["checks"], custom["nudges"]
    return level, level


def active_rule(model: dict, now: datetime) -> tuple[dict, datetime] | None:
    """The schedule rule covering ``now`` (wall clock in the hours zone) and the instant it ends today."""
    h = model["hours"]
    loc = H.local(h, now)
    t = loc.hour * 60 + loc.minute
    d = H.day_key(loc.date())
    for r in model["intensity"]["schedule"]:
        if d in r["days"] and H.mins(r["start"]) <= t < H.mins(r["end"]):
            return r, H.instant(h["timezone"], loc.date(), H.mins(r["end"]))
    return None


def _stopped_today(stop: datetime | None, now: datetime, h: dict) -> bool:
    return stop is not None and H.local(h, stop).date() == H.local(h, now).date()


def resolve(model: dict, now: datetime, *, held, stopped_at) -> Resolved:
    """``held()`` -> bool and ``stopped_at()`` -> datetime | None are called only for a Max candidate."""
    h = model["hours"]
    intens = model["intensity"]
    custom = intens["custom"]
    cache: dict = {}

    def is_held() -> bool:
        if "held" not in cache:
            cache["held"] = bool(held())
        return cache["held"]

    def stop() -> datetime | None:
        if "stop" not in cache:
            cache["stop"] = stopped_at()
        return cache["stop"]

    cands = []
    ovr = model.get("override")
    if ovr is not None and _utc(now) < _utc(_ts(ovr["expires_at"])):
        cands.append(("override", ovr["level"], _ts(ovr["expires_at"])))
    ar = active_rule(model, now)
    if ar is not None:
        if ar[0]["level"] == OFF:     # an off rule is quiet like off-hours: nothing below it applies
            dc, dn = _dims(intens["default"] if intens["default"] != MAX else FALLBACK, custom)
            return Resolved(OFF, "schedule", dc, dn, False, None, ar[1], True)
        cands.append(("schedule", ar[0]["level"], ar[1]))
    cands.append(("default", intens["default"], None))

    chosen = base = None
    for src, lvl, until in cands:
        if lvl == MAX:
            if chosen is None and not is_held():
                s = stop()
                if src == "override":
                    void = s is not None and _utc(s) >= _utc(_ts(ovr["set_at"]))
                else:
                    void = _stopped_today(s, now, h)
                if not void:
                    chosen = (src, lvl, until)
            continue
        if chosen is None:
            chosen = (src, lvl, until)
        base = lvl
        break
    if base is None:
        base = FALLBACK
    if chosen is None:
        chosen = ("default", base, None)
    src, lvl, until = chosen
    bc, bn = _dims(base, custom)
    if lvl == MAX:
        checks = bc if model["legacy"] else MAX
        if src == "default" and not model["legacy"]:
            until = H.today_end(h, now)
        return Resolved(MAX, src, checks, bn, True, src, until, False)
    return Resolved(lvl, src, bc, bn, False, None, until, False)


def max_until(model: dict, now: datetime, first: Resolved) -> datetime | None:
    """End of the continuous Max stretch starting now (override then a Max rule, and so on), v4 only."""
    if not first.max_on:
        return None
    end = first.until
    for _ in range(8):
        if end is None or _utc(end) <= _utc(now):
            return end
        nxt = resolve(model, end, held=lambda: False, stopped_at=lambda: None)
        if not nxt.max_on or nxt.until is None or _utc(nxt.until) <= _utc(end):
            return end
        end = nxt.until
    return end


# ---------------------------------------------------------------- plain-language day plan (preview / page)

def day_segments(model: dict, d) -> list:
    """Per local date ``d``: ordered ``(start_min, end_min, level)`` covering the day's hours, from the rules and
    the default (no override, no HOLD): what the hour strip shows. Off-hours are not listed."""
    w = H.day_window(model["hours"], d)
    if w is None:
        return []
    key = H.day_key(d)
    out = []
    for m in range(w[0], w[1], H.STEP_MIN):
        lvl = model["intensity"]["default"]
        for r in model["intensity"]["schedule"]:
            if key in r["days"] and H.mins(r["start"]) <= m < H.mins(r["end"]):
                lvl = r["level"]
        if out and out[-1][2] == lvl and out[-1][1] == m:
            out[-1] = (out[-1][0], m + H.STEP_MIN, lvl)
        else:
            out.append((m, m + H.STEP_MIN, lvl))
    return out


NAMES = {"off": "Off", "current": "Installed", "quiet": "Quiet", "balanced": "Balanced", "active": "Active",
         "close": "Close", "max": "Max", "custom": "Custom"}


def clock12(m: int) -> str:
    h, mm = (m // 60) % 24, m % 60
    suf = "am" if h < 12 else "pm"
    h12 = h % 12 or 12
    return f"{h12}{':%02d' % mm if mm else ''} {suf}" if m != 1440 else "midnight"


def summary(model: dict, d) -> list:
    """``["8 am–5 pm: Max", "5–7 pm: Balanced", ...]`` for the preview."""
    out = []
    for s, e, lvl in day_segments(model, d):
        a, b = clock12(s), clock12(e)
        if a.split(" ")[-1] == b.split(" ")[-1] and e != 1440:
            a = a.rsplit(" ", 1)[0]
        out.append(f"{a}\u2013{b}: {NAMES[lvl]}")
    return out
