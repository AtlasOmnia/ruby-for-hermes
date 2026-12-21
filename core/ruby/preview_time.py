"""Preview-only deadline timing (Phase 2 time lane). Pure: no I/O, no clock, no stored state.

Used only by ``judge_tick._Snap.collect`` when a trusted synthetic preview is injected and the standard wake gate
(``wake.evaluate``) and ``preview.reconsider`` would both sleep. A verified timed scan deadline gets one earlier
reconsideration ``LEAD`` before it is due, when the last successful judgment came before that point. The wake only
asks the judge again: it renders nothing as changed, chooses nothing, and every hold, cooldown and delivery gate
still applies afterwards.

"Verified" matches Beta 10.5 ``schedule_evidence.candidate_due``: an open ``session_scan`` row whose payload
``confirmed_due`` equals its ``due`` text exactly. Missing, mismatched or unreadable proof, a date-only or naive due,
and every other source give no early wake (the old timing).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from .schedule import to_utc

LEAD = timedelta(hours=2)        # the same lead wake.py gives a calendar event (``event_2h``)
REASON = "deadline_approaching"  # gate reason; never a material change


def verified_due(row) -> datetime | None:
    """The aware due instant of an open session-scan candidate row with exact ``confirmed_due`` proof, else None."""
    try:
        due = row["due"]
        if row["source"] != "session_scan" or row["status"] != "open" or not isinstance(due, str) or len(due) <= 10:
            return None
        proof = json.loads(row["payload"] or "{}")
        if not isinstance(proof, dict) or proof.get("confirmed_due") != due:
            return None
        at = datetime.fromisoformat(due)
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return at if at.tzinfo is not None else None


def crossed(due: datetime, last: datetime, now: datetime) -> bool:
    """True when ``due - LEAD`` fell in (last, now] and the deadline is still ahead (UTC arithmetic)."""
    mark = to_utc(due) - LEAD
    return to_utc(last) < mark <= to_utc(now) < to_utc(due)
