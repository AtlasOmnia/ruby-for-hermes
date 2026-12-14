"""S16 Day Driver (docs/design/s16-day-driver.md; S16b contract docs/design/s16-dayplan-contract.md).

Core (S16a, pure, stdlib-only, no I/O):
- ``schema``  — the model's per-item plan output and its strict validator (refs must be refs Ruby showed).
- ``placer``  — deterministic packer of validated items into today's free gaps; also re-plans "from now".
- ``replan``  — end-check reply handling → next placement decision as text-free action intents.

Runtime (S16b shadow, S16c live at level ask):
- ``cadence`` — hard caps on day-driver pings (pure).
- ``calq``    — text-free requests for the optional assistant's calendar executor (contract v1) + its file queue.
- ``driver``  — plan at the brief slot, sends (live), 👍 / reply handling, per-tick loop, store rows, digest line, rubyctl views, the harness seam.

Harness seam (``ruby-dayplan/v1``): ``CONTRACT``, ``set_mode``, ``actions_since``, ``record_reply``.
"""
from __future__ import annotations

from . import cadence, calq, placer, replan, schema
from .driver import CONTRACT, actions_since, record_reply, set_calendar, set_mode

__all__ = ["CONTRACT", "actions_since", "cadence", "calq", "placer", "record_reply", "replan", "schema",
           "set_calendar", "set_mode"]
