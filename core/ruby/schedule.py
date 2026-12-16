"""Proactivity bands (spec §10) on the user's local wall clock (America/New_York by default).

W2 zones: the wall clock is the zone of the day shape in force (:func:`current_zone`): a v4 ``hours`` block set by
``controls.begin_tick`` / :func:`scoped` names an IANA zone; ``None`` (v1-v3, no settings, outside any scope) is the
legacy America/New_York clock. :data:`TZ` stays the legacy ``ZoneInfo`` constant. Functions that take an explicit
``hours`` argument use that block's zone (explicit hours win over the scope).

Bands are defined on the local wall clock. No band spans the 02:00 DST change (all bands lie
between 08:00 and 23:00), so wall-clock slot math inside a band is unambiguous.

Elapsed-time rules (spacing, lease/GPU-lease expiry, TTL arithmetic) must use real time: Python
subtracts, adds and compares aware datetimes that share a tzinfo by *wall clock*, ignoring
``fold``, which is wrong across DST. Every such computation converts with :func:`to_utc` first.

Cron coverage: the job fires ``*/30 8-22 * * *`` (every 30 minutes, 08:00-22:30 local). That grid
contains every slot start of every band (weekday 30 min from 08:00, evening 60 min from 19:00,
weekend 90 min from 09:00 -> 09:00, 10:30, ... 18:00); code decides whether a fire is due. Weekend
08:00/08:30 fires record ``gated_off_band``. Overnight has no fires at all.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from . import hours as _h

TZ_NAME = _h.LEGACY_TZ
TZ = ZoneInfo(TZ_NAME)
CRON_SCHEDULE = _h.CRON_TICK_V4             # v4 full-day grid; the hours gate decides (was _h.CRON_TICK_LEGACY)

WEEKDAYS = frozenset(range(0, 5))  # Mon-Fri (datetime.weekday)
WEEKEND = frozenset((5, 6))
ALL_DAYS = frozenset(range(7))


@dataclass(frozen=True)
class Band:
    name: str
    days: frozenset
    start: time
    end: time  # exclusive
    interval_min: int
    ceiling: int


BANDS = (
    Band("weekday", WEEKDAYS, *_h.WEEKDAY_BAND, 30, 10),
    Band("evening", ALL_DAYS, *_h.EVENING_BAND, 60, 2),
    Band("weekend", WEEKEND, *_h.WEEKEND_BAND, 90, 5),
)
BAND_NAMES = tuple(b.name for b in BANDS)
# S14.1: work-lane items (business, work) belong to the weekday band only (§10). One definition, used by the prompt's
# profile scoping, the candidate query and the delivery gate.
WEEKDAY_LANES = ("business", "work")
WEEKDAY_BANDS = ("weekday",)


def weekday_lane_ok(band_name: str | None) -> bool:
    """True when work-lane items may be offered in this band."""
    return band_name in WEEKDAY_BANDS


@dataclass(frozen=True)
class Slot:
    band: Band
    index: int
    start: datetime  # aware, local
    key: str          # "<local date>/<band>/<index>"


def to_utc(dt: datetime) -> datetime:
    """Aware datetime -> the same instant in UTC (fixed offset), for real elapsed-time math."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("naive datetime: pass an aware datetime")
    return dt.astimezone(timezone.utc)


def to_local(now: datetime) -> datetime:
    """``now`` on the wall clock of the day shape in force (:func:`current_zone`)."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("naive datetime: pass an aware datetime")
    return now.astimezone(current_zone())


def _in(now: datetime, tz: ZoneInfo) -> datetime:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("naive datetime: pass an aware datetime")
    return now.astimezone(tz)


# Controls v4 (P1.4): while a v4 settings file is in force the day shape is derived from its ``hours`` (one tick
# process = one profile; set by ``controls.begin_tick`` and cleared by ``end_tick``). ``None`` = the legacy BANDS.
_SHAPE: dict = {"hours": None}
_BY_NAME = {b.name: b for b in BANDS}


def set_shape(hours: dict | None) -> None:
    if hours is not None:
        zone_for(hours)              # a shape naming an unusable zone is refused before it is installed
    _SHAPE["hours"] = hours


def get_shape() -> dict | None:
    return _SHAPE["hours"]


def zone_for(hours: dict | None) -> ZoneInfo:
    """The wall-clock zone of an explicit day shape: ``None`` = the legacy clock (:data:`TZ`); a v4 ``hours`` block =
    its validated IANA ``timezone`` (``hours.HoursError`` ``invalid:hours_timezone`` otherwise, never a fallback)."""
    if hours is None:
        return TZ
    if not isinstance(hours, dict):
        raise _h.HoursError("invalid:hours_timezone")
    return _h.zone(hours.get("timezone"))


def current_zone() -> ZoneInfo:
    """The wall-clock zone of the day shape in force (set by ``controls.begin_tick`` / :func:`scoped`)."""
    return zone_for(_SHAPE["hours"])


@contextmanager
def scoped(hours: dict | None):
    """Install ``hours`` as the day shape for the ``with`` body and restore the previous one on exit (also on
    error), so nested scopes and standalone entry points never leak a zone into the next caller."""
    prev = _SHAPE["hours"]
    set_shape(hours)
    try:
        yield
    finally:
        _SHAPE["hours"] = prev


def _band_v4(h: dict, now: datetime) -> Band | None:
    local = _in(now, zone_for(h))
    t = local.hour * 60 + local.minute
    for name, s, e in _h.bands_for(h, local.date()):
        if s <= t < e:
            proto = _BY_NAME[name]
            end = _h.END_OF_DAY if e >= 1440 else time(e // 60, e % 60)
            return Band(name, frozenset((local.weekday(),)), time(s // 60, s % 60), end, proto.interval_min,
                        proto.ceiling)
    return None


def band_at(now: datetime) -> Band | None:
    return band_in(now, _SHAPE["hours"])


def band_in(now: datetime, hours: dict | None) -> Band | None:
    """:func:`band_at` for an explicit day shape (v4 ``hours`` or ``None`` = the legacy BANDS); no global state."""
    if hours is not None:
        return _band_v4(hours, now)
    local = _in(now, TZ)
    wall = local.time().replace(tzinfo=None)
    for band in BANDS:
        if local.weekday() in band.days and band.start <= wall < band.end:
            return band
    return None


def slot_at(now: datetime, interval_min: int | None = None) -> Slot | None:
    """Controls v0.1: ``interval_min`` (a Ruby Controls checks level) replaces the band's cadence; the installed
    cadence keeps the original slot key, any other cadence gets ``<date>/<band>@<min>/<index>`` so a cadence change
    mid-day never collides with slots already evaluated at another cadence."""
    return slot_in(now, interval_min, _SHAPE["hours"])


def slot_in(now: datetime, interval_min: int | None, hours: dict | None) -> Slot | None:
    """:func:`slot_at` for an explicit day shape (same keys); used to enumerate past slots without global state."""
    band = band_in(now, hours)
    if band is None:
        return None
    step = int(interval_min or band.interval_min)
    if step < 30 or step % 30:
        raise ValueError("interval must be a positive multiple of 30 minutes")
    tz = zone_for(hours)
    local = _in(now, tz)
    minutes = (local.hour * 60 + local.minute) - (band.start.hour * 60 + band.start.minute)
    index = minutes // step
    start_min = band.start.hour * 60 + band.start.minute + index * step
    start = datetime.combine(local.date(), time(start_min // 60, start_min % 60), tzinfo=tz)
    name = band.name if step == band.interval_min else f"{band.name}@{step}"
    return Slot(band, index, start, f"{local.date().isoformat()}/{name}/{index}")


def local_day_bounds(now: datetime) -> tuple[datetime, datetime]:
    """[start, end) of the local calendar day containing ``now`` (zone of the day shape in force), as aware
    datetimes. A midnight that does not exist (spring-forward at 00:00) is the first existing minute of that day."""
    tz = current_zone()
    d = _in(now, tz).date()
    return _h.instant(tz.key, d, 0), _h.instant(tz.key, d + timedelta(days=1), 0)
