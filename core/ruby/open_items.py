"""Which conversation-scan items still count as open (issues #34 and #36). One rule, used by every reader.

``BACKGROUND_KINDS`` are kept in the learned profile and have nothing to act on, so they are never open items.
An item without a due date stops being offered ``UNDATED_DAYS`` days after it was said. The row is not changed. A date
that the message did not confirm (no equal ``confirmed_due`` in the payload, ``schedule_evidence.candidate_due``) is a
guess of the model and keeps an item only until that day is over.
``said_at`` is the time of the message an item came from (payload key ``said_at``, UTC ISO text). Rows saved before that
key existed fall back to ``created_at``, the time of the scan; so does a value that is not such a time.
"""
from __future__ import annotations

import json
from datetime import datetime

BACKGROUND_KINDS = ("preference", "routine", "person_context", "energy")
UNDATED_DAYS = 30
SAID_KEY = "said_at"


def said_at(row) -> str | None:
    """``row`` needs ``payload`` and ``created_at``."""
    try:
        value = json.loads(row["payload"]).get(SAID_KEY) if row["payload"] else None
    except (TypeError, ValueError, AttributeError):
        value = None
    try:
        ok = isinstance(value, str) and value[4:5] == "-" and datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        ok = False
    return value if ok else row["created_at"]


def background_sql(p: str = "") -> str:
    """SQL condition: a background fact. ``p``: the prefix of the ``candidates`` columns (``"c."``); no parameters."""
    kinds = ", ".join(f"'{kind}'" for kind in BACKGROUND_KINDS)
    return f"({p}source = 'session_scan' AND coalesce({p}kind, '') IN ({kinds}))"


def open_sql(p: str = "") -> str:
    """SQL condition: the row is still an open item (its ``status`` and ``expires_at`` are the caller's). One
    parameter: the time to judge at, as ISO text. Only conversation-scan rows are ever left out. For use before a
    ``LIMIT``: a payload that is not JSON never fails the query."""
    said = f"CASE WHEN json_valid({p}payload) THEN json_extract({p}payload, '$.{SAID_KEY}') END"
    # the pattern first: ``julianday`` also reads a bare number and the word "now" as a time
    said = f"CASE WHEN {said} GLOB '[0-9][0-9][0-9][0-9]-*' THEN julianday({said}) END"
    sure = f"coalesce(CASE WHEN json_valid({p}payload) THEN json_extract({p}payload, '$.confirmed_due') END = {p}due, 0)"
    # 36 hours after its start in UTC the day is over in every time zone
    guess = (f"coalesce(CASE WHEN {p}due GLOB '[0-9][0-9][0-9][0-9]-*' "
             f"THEN julianday(substr({p}due, 1, 10), '+36 hours') END, 0)")
    ended = (f"({p}source = 'session_scan' AND (coalesce({p}due, '') = '' OR NOT {sure}) AND "
             f"coalesce(max(coalesce({said}, julianday({p}created_at)) + {UNDATED_DAYS}, {guess}) <= julianday(?), 0))")
    return f"(NOT {background_sql(p)} AND NOT {ended})"
