"""Selective context guard: the model-facing packet and the decision it may return.

Observation-only, synthetic-only prototype lane. Stdlib only, no imports, no I/O, no state.

``packet(target, selected)`` turns an already validated, matched and selected target record plus
its selected support records into the minimal serializable packet the model sees: per item only
``slot``, ``source``, ``status`` and ``at``. No identifiers (account, entity, occurrence), no text,
no observation or revision data. Anything that does not have the exact record shape returns ``None``
(unknown); nothing is repaired, inferred or substituted.

``accepts(decision)`` is True only for the exact dicts ``{'decision': 'silent', 'slot': None}``,
``{'decision': 'offer', 'slot': 0}`` and ``{'decision': 'question', 'slot': 0}``. A decision may
point at the target (slot 0) only, never at a support slot.
"""

RECORD_KEYS = frozenset(
    ("source", "lane", "account", "entity", "occurrence", "status", "at", "observed", "revision", "coverage", "origin")
)
SOURCES = ("calendar", "reminders", "todoist")
STATUSES = ("open", "confirmed", "pending", "cancelled", "partial", "done")
INT_MAX = 2147483647
MAX_SUPPORT = len(SOURCES) - 1  # one per other source; selection already caps its input at 32
ITEM_KEYS = ("slot", "source", "status", "at")
DECISION_KEYS = frozenset(("decision", "slot"))
_TARGET_DECISIONS = ("offer", "question")


def _item(record, slot):
    """Minimal item for one record, or None when the record is not exactly record-shaped."""
    if type(record) is not dict or len(record) != len(RECORD_KEYS):
        return None
    if not all(type(k) is str for k in record) or frozenset(record) != RECORD_KEYS:
        return None
    source, status, at = record["source"], record["status"], record["at"]
    if type(source) is not str or source not in SOURCES:
        return None
    if type(status) is not str or status not in STATUSES:
        return None
    if type(at) is not int or not 1 <= at <= INT_MAX:
        return None
    return {"slot": slot, "source": source, "status": status, "at": at}


def packet(target, selected):
    """Return the model packet for ``target`` and ``selected`` (tuple or list), or None.

    Rejects (None): a malformed target or support record, a container other than a plain
    tuple/list, more than one support record per source, a support record from the target's own
    source, or support records not in lexical source order (the selection lane's output order).
    """
    if type(selected) not in (tuple, list) or len(selected) > MAX_SUPPORT:
        return None
    head = _item(target, 0)
    if head is None:
        return None
    support = []
    previous = head["source"]
    for slot, record in enumerate(selected, start=1):
        if record is target:
            return None
        item = _item(record, slot)
        if item is None or item["source"] == head["source"]:
            return None
        if slot > 1 and item["source"] <= previous:
            return None
        previous = item["source"]
        support.append(item)
    return {"target": head, "support": support}


def accepts(decision):
    """True only for an exact, target-only decision dict; never raises."""
    if type(decision) is not dict or len(decision) != 2:
        return False
    if not all(type(k) is str for k in decision) or frozenset(decision) != DECISION_KEYS:
        return False
    kind, slot = decision["decision"], decision["slot"]
    if type(kind) is not str:
        return False
    if kind == "silent":
        return slot is None
    if kind in _TARGET_DECISIONS:
        return type(slot) is int and slot == 0
    return False
