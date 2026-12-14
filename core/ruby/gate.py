"""Shared scoring gate (plan review §3 "Scoring"; minimal piece built by P1, Phase E is not installed).

Send rule, used by later phases: ``p̂ × V − (1 − p̂) × C ≥ θ(level)``.

- ``p̂`` comes from a reliability table per capability and likelihood value. Every cell starts from a prior centred on
  40 % worth 5 pseudo-labels, so early real labels move it quickly. P1 has no labels (nothing is shown to anyone), so
  every cell is the prior.
- ``V`` is the model's value (1-5), capped by code: an item with no deadline, no priority and under 45 minutes cannot
  score above 3.
- ``C`` is set by code: base 2; +1 for a deck outline; +1 for a second suggestion on the same day. The model cannot
  lower it.
- Bars: Quiet +1.0, Balanced +0.5, Active 0, Close −0.5; ``current`` (and anything unknown) uses Balanced.

Pure functions; no I/O, no imports from the rest of Ruby. In P1 the score is only logged.
"""
from __future__ import annotations

PRIOR_P = 0.4
PRIOR_N = 5
BARS = {"quiet": 1.0, "balanced": 0.5, "active": 0.0, "close": -0.5}
SHORT_MIN = 45
VALUE_CAP_SHORT = 3
BASE_COST = 2
DECK_CAPABILITIES = ("deck_outline",)
DAILY_LIMIT_DEFAULT = 1


def reliability(helpful: int = 0, labelled: int = 0) -> float:
    """p̂ for one (capability, likelihood) cell: Beta prior (mean PRIOR_P, PRIOR_N pseudo-labels) + real labels."""
    helpful, labelled = max(0, int(helpful)), max(0, int(labelled))
    helpful = min(helpful, labelled)
    return (PRIOR_P * PRIOR_N + helpful) / (PRIOR_N + labelled)


def capped_value(value: int, *, deadline: bool, priority: bool, minutes: float | None) -> int:
    v = max(1, min(5, int(value)))
    if not deadline and not priority and (minutes is None or minutes < SHORT_MIN):
        return min(v, VALUE_CAP_SHORT)
    return v


def cost(capability: str, nth_same_day: int) -> int:
    return BASE_COST + (1 if capability in DECK_CAPABILITIES else 0) + (1 if nth_same_day >= 2 else 0)


def score(p: float, value: float, c: float) -> float:
    return round(p * value - (1 - p) * c, 6)


def bar(level: str | None) -> float:
    return BARS.get(level or "balanced", BARS["balanced"])
