"""Selective context, day lane: decide whether a validated target's current picture is new, held, due or repeated.

Observation-only offline prototype. Synthetic records only; no I/O, no clock, no storage, no imports from other lanes.

    transition(previous, target, selected, now, not_before) -> (reason, state)

reason is one of:
    'changed'   - the fingerprint is new (or there was no previous state) and now >= not_before (or not_before is None)
    'deferred'  - the picture is not yet surfaced and now < not_before (returned on every call before the boundary)
    'due'       - a deferred picture with the same fingerprint reached now >= not_before; returned exactly once
    'unchanged' - the same picture was already surfaced as 'changed' or 'due'

The fingerprint covers every record field except ``observed`` and ``revision`` (so status, source, account, entity,
occurrence and at are material) for the target and all selected records (order-insensitive), plus not_before.
State is ``{'v': 1, 'fp': <sha256 hex>, 'pending': bool}``: JSON-roundtrippable and free of plaintext identifiers.
It holds the current decision only. Monotonic time, revision order and uncertainty gating belong to the caller.

Inputs are expected to be validated already; anything outside the shared ABI raises ValueError (reject, never infer).
"""
from __future__ import annotations

import hashlib
import json
import re

__all__ = ["transition"]

_FIELDS = frozenset({"source", "lane", "account", "entity", "occurrence", "status", "at", "observed", "revision",
                     "coverage", "origin"})
_ENUMS = {
    "source": frozenset({"calendar", "todoist", "reminders"}),
    "lane": frozenset({"personal"}),
    "status": frozenset({"open", "confirmed", "pending", "cancelled", "partial", "done"}),
    "coverage": frozenset({"complete"}),
    "origin": frozenset({"synthetic"}),
}
_OPAQUE = ("account", "entity", "occurrence")
_INTS = ("at", "observed", "revision")
_CHURN = ("observed", "revision")
_TOKEN = re.compile(r"[a-z0-9_]{1,32}\Z")
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_MAX_SELECTED = 32
_INT_MAX = 2_147_483_647
_DOMAIN = "ruby.selective.day.v1"


def _is_int(value) -> bool:
    return type(value) is int and 1 <= value <= _INT_MAX


def _material(record) -> dict:
    """Return the fingerprint material of one ABI record, or raise ValueError."""
    if type(record) is not dict or set(record) != _FIELDS:
        raise ValueError("record must be a plain dict with exactly the ABI fields")
    for key, allowed in _ENUMS.items():
        if type(record[key]) is not str or record[key] not in allowed:
            raise ValueError(f"record.{key} outside ABI")
    for key in _OPAQUE:
        if type(record[key]) is not str or not _TOKEN.match(record[key]):
            raise ValueError(f"record.{key} outside ABI")
    for key in _INTS:
        if not _is_int(record[key]):
            raise ValueError(f"record.{key} outside ABI")
    return {k: v for k, v in record.items() if k not in _CHURN}


def _canon(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _fingerprint(target, selected, not_before) -> str:
    if type(selected) not in (tuple, list) or len(selected) > _MAX_SELECTED:
        raise ValueError(f"selected must be a tuple or list of at most {_MAX_SELECTED} records")
    support = sorted(_canon(_material(r)) for r in selected)
    payload = _canon({"d": _DOMAIN, "target": _canon(_material(target)), "support": support, "not_before": not_before})
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def _check_previous(previous) -> None:
    if previous is None:
        return
    if (type(previous) is not dict or set(previous) != {"v", "fp", "pending"} or type(previous["v"]) is not int
            or previous["v"] != 1 or type(previous["fp"]) is not str or not _HEX.match(previous["fp"])
            or type(previous["pending"]) is not bool):
        raise ValueError("previous must be None or a state returned by transition")


def transition(previous, target, selected, now, not_before):
    """Return (reason, state) for the current decision; see module docstring. Raises ValueError on malformed input."""
    _check_previous(previous)
    if not _is_int(now):
        raise ValueError("now must be an int in 1..2147483647")
    if not_before is not None and not _is_int(not_before):
        raise ValueError("not_before must be None or an int in 1..2147483647")
    fp = _fingerprint(target, selected, not_before)
    eligible = not_before is None or now >= not_before
    if previous is None or previous["fp"] != fp:
        reason = "changed" if eligible else "deferred"
    elif previous["pending"]:
        reason = "due" if eligible else "deferred"
    else:
        reason = "unchanged"
    return reason, {"v": 1, "fp": fp, "pending": reason == "deferred"}
