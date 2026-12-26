"""Selective context — identity lane (observation-only, synthetic-only, stdlib).

Two bounded predicates over the shared synthetic record ABI:

* ``valid(record, now)`` — strict whole-schema check of one record against the
  caller-supplied ``now`` (integer UTC Unix seconds). Records must be exact
  plain dicts with exactly the ABI keys; anything else is rejected.
* ``relevant(target, record, now)`` — True only when both are valid, share the
  exact synthetic composite identity (account, entity, occurrence) and come from
  a DIFFERENT source. No title, text or fuzzy heuristics; reject, never infer.

Neither function stores, logs, mutates or returns record data.
"""

import re

__all__ = ("valid", "relevant")

MAX_INT = 2147483647
MAX_AGE = 900

_KEYS = frozenset((
    "source", "lane", "account", "entity", "occurrence", "status",
    "at", "observed", "revision", "coverage", "origin",
))
_SOURCES = frozenset(("calendar", "todoist", "reminders"))
_STATUSES = frozenset(("open", "confirmed", "pending", "cancelled", "partial", "done"))
_ID_RE = re.compile(r"[a-z0-9_]{1,32}", re.ASCII)
_ID_KEYS = ("account", "entity", "occurrence")
_INT_KEYS = ("at", "observed", "revision")


def _strict_int(value):
    return type(value) is int and 1 <= value <= MAX_INT


def _enum(value, allowed):
    return type(value) is str and value in allowed


def _ident(value):
    return type(value) is str and _ID_RE.fullmatch(value) is not None


def valid(record, now):
    """Return True only for a fully well-formed, fresh synthetic record."""
    if not _strict_int(now):
        return False
    if type(record) is not dict or len(record) != len(_KEYS) or set(record) != _KEYS:
        return False
    if not (_enum(record["source"], _SOURCES)
            and _enum(record["lane"], ("personal",))
            and _enum(record["status"], _STATUSES)
            and _enum(record["coverage"], ("complete",))
            and _enum(record["origin"], ("synthetic",))):
        return False
    if not all(_ident(record[k]) for k in _ID_KEYS):
        return False
    if not all(_strict_int(record[k]) for k in _INT_KEYS):
        return False
    return 0 <= now - record["observed"] <= MAX_AGE


def relevant(target, record, now):
    """Return True only if ``record`` corroborates ``target`` from another source."""
    if not (valid(target, now) and valid(record, now)):
        return False
    if record["source"] == target["source"]:
        return False
    return all(record[k] == target[k] for k in ("lane",) + _ID_KEYS)
