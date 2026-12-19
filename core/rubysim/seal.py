"""Admission seals (stdlib only). Simulation only.

A :class:`rubysim.contract.Decision` is a plain value: anything can build ``Decision.allow(...)``. Authority must not
come from a value anyone can construct, so every allowing decision that ``autonomy.admit`` returns is *sealed* here,
by object identity, and the two commit paths (``flows.execute`` and ``transactions.book``/``cancel``) *take* the seal
before they act. A taken seal is gone: one admitted decision authorises one commit attempt.

* ``issue`` is called only by ``autonomy.admit`` (an AST test enforces that no other ``rubysim`` module calls it).
* ``take`` returns ``True`` exactly once for a sealed decision, and ``False`` for anything else: a hand-built
  ``Decision.allow``, the advisory ``autonomy.decide``, a value-equal copy, or a decision already used.

Seals live in this process only (identity, never equality). This protects the commit paths against fabricated or
reused decisions; it does not protect against code running in the same process that patches modules (see the
"Trust limits" section of ``docs/design/beta9-simulation.md``).
"""
from __future__ import annotations

import threading

MAX_OPEN = 256            # unused seals kept at most; the oldest is dropped first (its decision then fails closed)

_LOCK = threading.Lock()
_OPEN: dict = {}          # id(decision) -> decision (a strong reference, so the id cannot be reused while sealed)


def issue(decision):
    """Seal ``decision`` (autonomy.admit only) and return it unchanged."""
    with _LOCK:
        while len(_OPEN) >= MAX_OPEN:
            _OPEN.pop(next(iter(_OPEN)))
        _OPEN[id(decision)] = decision
    return decision


def take(decision) -> bool:
    """Consume the seal of exactly this object. ``False`` when it was never sealed or was already taken."""
    with _LOCK:
        if _OPEN.get(id(decision)) is not decision:
            return False
        del _OPEN[id(decision)]
        return True
