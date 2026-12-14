"""S16b cadence caps for day-driver pings (docs/design/s16-dayplan-contract.md §5; design §6, §11a.3). Pure.

Hard caps, checked in this order (the first failing rule is the suppression reason):

- ``quiet``           local 22:30–08:00 (``quiet_start`` / ``quiet_end``);
- ``busy``            a busy calendar event is in progress;
- ``daily_cap``       ≥ ``weekday`` (10) / ``weekend`` (4) pings today;
- ``hourly_cap``      ≥ ``per_hour`` (2) pings in the last 60 min;
- ``spacing``         < ``min_spacing_min`` (20) since the last ping;
- ``backoff_cap``     back-off active (3 ignored questions in a row): ≥ ``backoff_budget`` pings since it started
                      (half of the day's remaining cap at that moment);
- ``backoff_spacing`` back-off active: < 2 × ``min_spacing_min`` since the last ping.

Counts day-driver pings only; the interrupt caps and the rhythm budget are separate and never read here.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from ..schedule import to_local
from .. import hours as _h

DEFAULT_CAPS = {"weekday": 10, "weekend": 4, "per_hour": 2, "min_spacing_min": 20, "quiet_start": _h.DAYPLAN_QUIET[0],
                "quiet_end": _h.DAYPLAN_QUIET[1], "backoff_after_ignored": 3}
# Config may tighten §6, never loosen it: (lo, hi) per integer cap.
LIMITS = {"weekday": (0, 10), "weekend": (0, 4), "per_hour": (1, 2), "min_spacing_min": (20, 240),
          "backoff_after_ignored": (1, 10)}
REASONS = ("quiet", "busy", "daily_cap", "hourly_cap", "spacing", "backoff_cap", "backoff_spacing")


def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def with_support_budget(caps: dict, active: bool) -> dict:
    """S18 Max: caps for an explicitly committed, unexpired support boost (``ruby.support_budget.DAYPLAN`` 14 / 6 /
    3, spacing 20). Only caps still at :data:`DEFAULT_CAPS` are raised; a tightened cap, spacing and quiet hours never
    move. Inactive -> an unchanged copy. ``LIMITS`` (what config may set) are unchanged."""
    from .. import support_budget
    return support_budget.dayplan_caps(caps, active)


def day_cap(now: datetime, caps: dict) -> int:
    return int(caps["weekend"] if to_local(now).weekday() >= 5 else caps["weekday"])


def in_quiet(now: datetime, caps: dict) -> bool:
    wall = to_local(now).time().replace(tzinfo=None)
    qs, qe = _hm(caps["quiet_start"]), _hm(caps["quiet_end"])
    return (wall >= qs or wall < qe) if qs > qe else (qs <= wall < qe)


def backoff_budget(now: datetime, *, pings: list, caps: dict) -> int:
    """Half of the day's remaining cap at ``now`` (rounded down)."""
    return max(0, day_cap(now, caps) - len(pings)) // 2


def check(now: datetime, *, pings: list, caps: dict, busy_now: bool, backoff_at: datetime | None = None,
          backoff_budget: int | None = None) -> str | None:
    """None when a would-ping at ``now`` is allowed, else the suppression reason. ``pings``: today's earlier
    (allowed) day-driver pings, aware datetimes."""
    if in_quiet(now, caps):
        return "quiet"
    if busy_now:
        return "busy"
    pings = sorted(p for p in pings if p <= now)
    if len(pings) >= day_cap(now, caps):
        return "daily_cap"
    if sum(1 for p in pings if now - p < timedelta(minutes=60)) >= int(caps["per_hour"]):
        return "hourly_cap"
    spacing = timedelta(minutes=int(caps["min_spacing_min"]))
    if pings and now - pings[-1] < spacing:
        return "spacing"
    if backoff_at is not None:
        if sum(1 for p in pings if p > backoff_at) >= int(backoff_budget or 0):
            return "backoff_cap"
        if pings and now - pings[-1] < 2 * spacing:
            return "backoff_spacing"
    return None
