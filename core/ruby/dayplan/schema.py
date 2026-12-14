"""Day-plan item schema + strict validator (spec docs/design/s16-day-driver.md §4).

The model chooses *what* to plan; each planned item must be exactly
``{ref, why, est_minutes, earliest, latest, energy, must_today}``:

- ``ref``          a ref Ruby showed the model this run (``shown_refs``); anything else is rejected.
- ``why``          short non-empty string (≤ ``MAX_WHY`` chars) — kept for the plan record, never sent to executors.
- ``est_minutes``  int in ``[MIN_EST, MAX_EST]`` (bools refused).
- ``earliest`` / ``latest``  ``"HH:MM"`` local wall-clock on the plan day, or null; ``earliest < latest``.
- ``energy``       ``high`` | ``low`` | ``any``.
- ``must_today``   bool.

Structural failures (not a list, more than ``MAX_ITEMS``) fail the whole plan; per-item failures drop that item
and are reported as ``(index, code)``. Lane: an item whose shown record is pointer-only (WORK lane, ``local_only``
or ``pointer_only``; same rule as ``ruby.validate.pointer_only``) carries ``pointer_only=True`` so every downstream
intent gets ``title_policy="pointer_only"``.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, tzinfo

from ..validate import pointer_only as _record_pointer_only

KEYS = frozenset({"ref", "why", "est_minutes", "earliest", "latest", "energy", "must_today"})
ENERGIES = ("high", "low", "any")
MAX_ITEMS = 8  # spec §5: a batch "apply plan" is ≤ 8 creates
MIN_EST = 5
MAX_EST = 480
MAX_WHY = 200
_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

TITLE_POINTER_ONLY = "pointer_only"
TITLE_TASK = "task_title"


@dataclass(frozen=True)
class PlanItem:
    ref: str
    why: str
    est_minutes: int
    earliest: datetime | None
    latest: datetime | None
    energy: str
    must_today: bool
    index: int = 0  # position in the model's output (stable tie-break)
    pointer_only: bool = False

    @property
    def title_policy(self) -> str:
        return TITLE_POINTER_ONLY if self.pointer_only else TITLE_TASK


@dataclass(frozen=True)
class ValidationResult:
    items: tuple[PlanItem, ...] = ()
    rejects: tuple[tuple[int, str], ...] = ()
    error: str | None = None  # whole-plan failure code

    @property
    def ok(self) -> bool:
        return self.error is None and not self.rejects


def require_aware(dt: datetime, name: str) -> datetime:
    if not isinstance(dt, datetime) or dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware datetime")
    return dt


def _hhmm(v, day: date, tz: tzinfo) -> tuple[bool, datetime | None]:
    """(ok, value): None → (True, None); valid "HH:MM" → (True, aware datetime on ``day``); else (False, None)."""
    if v is None:
        return True, None
    m = _HHMM.match(v) if isinstance(v, str) else None
    if not m:
        return False, None
    return True, datetime.combine(day, time(int(m.group(1)), int(m.group(2))), tzinfo=tz)


def _pointer(shown_refs, ref: str) -> bool:
    if isinstance(shown_refs, Mapping):
        rec = shown_refs.get(ref)
        return _record_pointer_only(dict(rec) if isinstance(rec, Mapping) else None)
    return False


def _check(i: int, raw, shown_refs, seen: set, day: date, tz: tzinfo) -> PlanItem | str:
    if not isinstance(raw, Mapping):
        return "not_an_object"
    if set(raw.keys()) != KEYS:
        return "bad_keys"
    ref = raw["ref"]
    if not isinstance(ref, str) or ref not in shown_refs:
        return "ref_not_shown"
    if ref in seen:
        return "duplicate_ref"
    why = raw["why"]
    if not isinstance(why, str) or not why.strip() or len(why) > MAX_WHY:
        return "bad_why"
    est = raw["est_minutes"]
    if isinstance(est, bool) or not isinstance(est, int) or not MIN_EST <= est <= MAX_EST:
        return "bad_est_minutes"
    ok, earliest = _hhmm(raw["earliest"], day, tz)
    if not ok:
        return "bad_earliest"
    ok, latest = _hhmm(raw["latest"], day, tz)
    if not ok:
        return "bad_latest"
    if earliest is not None and latest is not None and not earliest < latest:
        return "bad_window"
    if raw["energy"] not in ENERGIES:
        return "bad_energy"
    if not isinstance(raw["must_today"], bool):
        return "bad_must_today"
    return PlanItem(ref=ref, why=why, est_minutes=est, earliest=earliest, latest=latest, energy=raw["energy"],
                    must_today=raw["must_today"], index=i, pointer_only=_pointer(shown_refs, ref))


def validate_plan(raw, *, shown_refs, day: date, tz: tzinfo) -> ValidationResult:
    """Strictly validate the model's plan list. ``shown_refs``: a set of refs, or a mapping ref → shown record
    (``lane`` / ``local_only`` / ``pointer_only`` decide the title policy)."""
    if tz is None:
        raise ValueError("tz is required (timezone-aware planning only)")
    if not isinstance(raw, list):
        return ValidationResult(error="not_a_list")
    if len(raw) > MAX_ITEMS:
        return ValidationResult(error="too_many_items")
    items: list[PlanItem] = []
    rejects: list[tuple[int, str]] = []
    seen: set[str] = set()
    for i, entry in enumerate(raw):
        got = _check(i, entry, shown_refs, seen, day, tz)
        if isinstance(got, str):
            rejects.append((i, got))
        else:
            seen.add(got.ref)
            items.append(got)
    return ValidationResult(items=tuple(items), rejects=tuple(rejects))
