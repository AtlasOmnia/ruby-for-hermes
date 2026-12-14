"""Deterministic day placer (spec docs/design/s16-day-driver.md §4). Pure: no I/O, stdlib only.

Packs validated ``PlanItem``s into the free gaps of one day:

- the day band (weekday or weekend, wall-clock in ``tz``); never outside it;
- busy events expanded by a travel buffer (``travel_buffer_minutes``, per-event override); never inside them;
  events with ``busy=False`` do not block (kept blocks being re-planned around are passed as ``Busy`` with
  ``buffer_minutes=config.min_gap_minutes``);
- ``earliest`` / ``latest`` per item (a block must end by ``latest``);
- max block ``max_block_minutes`` (longer items are split into near-equal parts, all-or-nothing);
- ≥ ``min_gap_minutes`` between placed blocks; ≤ ``max_blocks`` blocks per day;
- learned productive windows as a *preference*: ``high`` energy prefers a slot fully inside one, ``low`` prefers a
  slot touching none, ``any`` takes the earliest slot;
- re-plan "from now": ``now`` (rounded up to the grid) replaces the band start when later.

Order: earliest ``latest`` first (no deadline last), then ``must_today``, then the model's order. Starts sit on a
``grid_minutes`` grid from the band start. Unplaceable items are reported with a reason code, never forced.
All arithmetic is in UTC so DST days stay wall-clock correct; output datetimes are in ``tz``.
Identical input → identical output (events are normalised, not order-sensitive).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo

from .schema import TITLE_POINTER_ONLY, TITLE_TASK, PlanItem, require_aware
from .. import hours as _h

UTC = timezone.utc

REASONS = ("day_over", "deadline_passed", "window_outside_band", "window_too_short", "no_free_slot", "block_cap")


@dataclass(frozen=True)
class PlacerConfig:
    weekday_band: tuple[time, time] = _h.PLACER_WEEKDAY
    weekend_band: tuple[time, time] = _h.PLACER_WEEKEND
    travel_buffer_minutes: int = 10
    max_block_minutes: int = 90
    min_gap_minutes: int = 10
    max_blocks: int = 8
    grid_minutes: int = 5

    def band_for(self, day: date) -> tuple[time, time]:
        return self.weekend_band if day.weekday() >= 5 else self.weekday_band


@dataclass(frozen=True)
class Busy:
    start: datetime
    end: datetime
    busy: bool = True
    buffer_minutes: int | None = None  # None → config.travel_buffer_minutes


@dataclass(frozen=True)
class Block:
    ref: str
    start: datetime
    end: datetime
    part: int = 1
    parts: int = 1
    energy: str = "any"
    must_today: bool = False
    pointer_only: bool = False

    @property
    def title_policy(self) -> str:
        return TITLE_POINTER_ONLY if self.pointer_only else TITLE_TASK


@dataclass(frozen=True)
class Unplaced:
    ref: str
    reason: str


@dataclass(frozen=True)
class PlacementResult:
    blocks: tuple[Block, ...] = ()
    unplaced: tuple[Unplaced, ...] = ()


# ---- intervals (UTC) -------------------------------------------------------------------------------------------

def _u(dt: datetime) -> datetime:
    return dt.astimezone(UTC)


def _merge(iv: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    out: list[tuple[datetime, datetime]] = []
    for s, e in sorted(iv):
        if e <= s:
            continue
        if out and s <= out[-1][1]:
            if e > out[-1][1]:
                out[-1] = (out[-1][0], e)
        else:
            out.append((s, e))
    return out


def _overlaps(s: datetime, e: datetime, busy: list[tuple[datetime, datetime]]) -> bool:
    return any(s < be and bs < e for bs, be in busy)


def _band(day: date, tz: tzinfo, config: PlacerConfig) -> tuple[datetime, datetime]:
    b0, b1 = config.band_for(day)
    return _u(datetime.combine(day, b0, tzinfo=tz)), _u(datetime.combine(day, b1, tzinfo=tz))


def _busy(events, config: PlacerConfig) -> list[tuple[datetime, datetime]]:
    iv = []
    for ev in events:
        require_aware(ev.start, "event start")
        require_aware(ev.end, "event end")
        if not ev.busy:
            continue
        buf = timedelta(minutes=config.travel_buffer_minutes if ev.buffer_minutes is None else ev.buffer_minutes)
        iv.append((_u(ev.start) - buf, _u(ev.end) + buf))
    return _merge(iv)


def _window_start(band_start: datetime, now: datetime | None, grid: timedelta) -> datetime:
    if now is None:
        return band_start
    n = _u(require_aware(now, "now"))
    if n <= band_start:
        return band_start
    steps = -((band_start - n) // grid)  # ceil((n - band_start) / grid)
    return band_start + steps * grid


def _split(est: int, max_block: int) -> list[int]:
    n = -(-est // max_block)
    q, r = divmod(est, n)
    return [q + 1] * r + [q] * (n - r)


def _tier(s: datetime, e: datetime, energy: str, windows: list[tuple[datetime, datetime]]) -> int:
    if not windows or energy == "any":
        return 0
    if energy == "high":
        return 0 if any(ws <= s and e <= we for ws, we in windows) else 1
    return 1 if _overlaps(s, e, windows) else 0  # low


def _windows(day: date, tz: tzinfo, productive_windows) -> list[tuple[datetime, datetime]]:
    iv = [(_u(datetime.combine(day, a, tzinfo=tz)), _u(datetime.combine(day, b, tzinfo=tz)))
          for a, b in productive_windows]
    return _merge(iv)


class _Day:
    """Shared free-time model for ``place`` and the re-plan helpers."""

    def __init__(self, *, day: date, tz: tzinfo, events, now, config: PlacerConfig, productive_windows=()):
        if tz is None:
            raise ValueError("tz is required (timezone-aware planning only)")
        self.tz, self.config = tz, config
        self.grid = timedelta(minutes=config.grid_minutes)
        self.gap = timedelta(minutes=config.min_gap_minutes)
        self.band_start, self.band_end = _band(day, tz, config)
        self.start = _window_start(self.band_start, now, self.grid)
        self.busy = _busy(events, config)
        self.windows = _windows(day, tz, productive_windows)
        self.placed: list[tuple[datetime, datetime]] = []  # placed blocks expanded by min gap

    def blocked(self) -> list[tuple[datetime, datetime]]:
        return _merge(self.busy + self.placed)

    def free(self, s: datetime, e: datetime) -> bool:
        return self.start <= s and e <= self.band_end and not _overlaps(s, e, self.blocked())

    def best(self, minutes: int, lo: datetime, hi: datetime, energy: str = "any") -> tuple[datetime, datetime] | None:
        """Lowest (preference tier, start) slot of ``minutes`` with ``lo <= start`` and ``end <= hi`` on the grid."""
        dur = timedelta(minutes=minutes)
        blocked = self.blocked()
        t = self.start
        if lo > t:
            t = self.start + (-((self.start - lo) // self.grid)) * self.grid
        best = None
        while t + dur <= hi:
            if not _overlaps(t, t + dur, blocked):
                tier = _tier(t, t + dur, energy, self.windows)
                if best is None or tier < best[0]:
                    best = (tier, t)
                    if tier == 0:
                        break
            t += self.grid
        return None if best is None else (best[1], best[1] + dur)

    def take(self, s: datetime, e: datetime) -> None:
        self.placed.append((s - self.gap, e + self.gap))

    def local(self, dt: datetime) -> datetime:
        return dt.astimezone(self.tz)


def _order(items) -> list[PlanItem]:
    far = datetime.max.replace(tzinfo=UTC)
    return sorted(items, key=lambda it: (it.latest is None, _u(it.latest) if it.latest else far,
                                         not it.must_today, it.index, it.ref))


def _prefilter(it: PlanItem, d: _Day) -> tuple[str | None, datetime, datetime]:
    lo = max(d.start, _u(require_aware(it.earliest, "earliest"))) if it.earliest else d.start
    hi = min(d.band_end, _u(require_aware(it.latest, "latest"))) if it.latest else d.band_end
    if d.start >= d.band_end:
        return "day_over", lo, hi
    if it.latest is not None and _u(it.latest) <= d.start:
        return "deadline_passed", lo, hi
    if (it.earliest is not None and _u(it.earliest) >= d.band_end) or \
            (it.latest is not None and _u(it.latest) <= d.band_start):
        return "window_outside_band", lo, hi
    if hi - lo < timedelta(minutes=it.est_minutes):
        return "window_too_short", lo, hi
    return None, lo, hi


def place(items, *, day: date, tz: tzinfo, events=(), now: datetime | None = None, productive_windows=(),
          config: PlacerConfig | None = None) -> PlacementResult:
    """Place ``items`` (validated ``PlanItem``s) on ``day``. See the module docstring for the rules."""
    config = config or PlacerConfig()
    d = _Day(day=day, tz=tz, events=events, now=now, config=config, productive_windows=productive_windows)
    blocks: list[Block] = []
    unplaced: list[Unplaced] = []
    for it in _order(items):
        reason, lo, hi = _prefilter(it, d)
        if reason:
            unplaced.append(Unplaced(it.ref, reason))
            continue
        chunks = _split(it.est_minutes, config.max_block_minutes)
        if len(blocks) + len(chunks) > config.max_blocks:
            unplaced.append(Unplaced(it.ref, "block_cap"))
            continue
        saved = list(d.placed)
        got: list[tuple[datetime, datetime]] = []
        for m in chunks:
            slot = d.best(m, lo, hi, it.energy)
            if slot is None:
                break
            d.take(*slot)
            got.append(slot)
            lo = slot[1] + d.gap  # parts stay in order
        if len(got) != len(chunks):
            d.placed = saved  # all-or-nothing
            unplaced.append(Unplaced(it.ref, "no_free_slot"))
            continue
        for k, (s, e) in enumerate(got, 1):
            blocks.append(Block(ref=it.ref, start=d.local(s), end=d.local(e), part=k, parts=len(got),
                                energy=it.energy, must_today=it.must_today, pointer_only=it.pointer_only))
    blocks.sort(key=lambda b: (_u(b.start), b.ref, b.part))
    return PlacementResult(blocks=tuple(blocks), unplaced=tuple(unplaced))


def next_free_slot(minutes: int, *, day: date, tz: tzinfo, events=(), now: datetime | None = None,
                   config: PlacerConfig | None = None) -> tuple[datetime, datetime] | None:
    """The earliest free ``minutes`` slot on ``day`` from ``now`` (same rules as ``place``), or None. Never
    spills past the band end (today only)."""
    d = _Day(day=day, tz=tz, events=events, now=now, config=config or PlacerConfig())
    slot = d.best(minutes, d.start, d.band_end)
    return None if slot is None else (d.local(slot[0]), d.local(slot[1]))


def is_free(start: datetime, end: datetime, *, day: date, tz: tzinfo, events=(), config: PlacerConfig | None = None) -> bool:
    """True when ``[start, end)`` lies inside the day band and clear of busy events + buffers."""
    d = _Day(day=day, tz=tz, events=events, now=None, config=config or PlacerConfig())
    return d.free(_u(require_aware(start, "start")), _u(require_aware(end, "end")))


def round_up(now: datetime, *, day: date, tz: tzinfo, config: PlacerConfig | None = None) -> datetime:
    """``now`` rounded up to the placer grid (anchored at the band start), in ``tz``."""
    config = config or PlacerConfig()
    band_start, _ = _band(day, tz, config)
    grid = timedelta(minutes=config.grid_minutes)
    n = _u(require_aware(now, "now"))
    steps = -((band_start - n) // grid)
    return (band_start + steps * grid).astimezone(tz)
