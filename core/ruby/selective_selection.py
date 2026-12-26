"""Selective context, selection lane (observation-only, offline prototype).

``select(target, evidence)`` reduces an already-validated, already-matched evidence list for one target to the latest
record per source. It never reads providers, stores anything, or compares the target's status with the evidence.

Return value:
  * ``()``     -- no evidence supplied.
  * ``tuple``  -- one record per source (the caller's own dict objects, not copies), lexical source order.
  * ``None``   -- unknown: malformed input, more than ``MAX_EVIDENCE`` entries, a same-revision conflict, a higher
                  revision observed earlier than a lower one of the same source, or differing latest statuses across
                  sources.

Within one source, records with the same revision must agree on every field except ``observed``; such identical
repeats resolve to the latest observation (first one wins on an exact tie). A higher revision observed at the same
second as a lower one is accepted. The ``target`` argument is accepted for the shared ABI and is not inspected.
"""
from __future__ import annotations

MAX_EVIDENCE = 32
_SOURCES = ("calendar", "reminders", "todoist")


def _int(v) -> bool:
    return type(v) is int and 1 <= v <= 2147483647


def select(target, evidence):
    """Latest record per source as a tuple in lexical source order, ``()`` for none, ``None`` for unknown."""
    if type(evidence) not in (list, tuple) or len(evidence) > MAX_EVIDENCE:
        return None
    by_source: dict[str, list[dict]] = {}
    for r in evidence:
        if type(r) is not dict or r.get("source") not in _SOURCES:
            return None
        if not (_int(r.get("revision")) and _int(r.get("observed"))):
            return None
        by_source.setdefault(r["source"], []).append(r)

    chosen = []
    for source in sorted(by_source):
        recs = by_source[source]
        for a in recs:
            for b in recs:
                if a["revision"] > b["revision"] and a["observed"] < b["observed"]:
                    return None  # higher revision observed earlier
                if a["revision"] == b["revision"] and \
                        {k: v for k, v in a.items() if k != "observed"} != {k: v for k, v in b.items() if k != "observed"}:
                    return None  # same revision, different content
        top = max(r["revision"] for r in recs)
        best = None
        for r in recs:
            if r["revision"] == top and (best is None or r["observed"] > best["observed"]):
                best = r
        chosen.append(best)

    if len({r.get("status") for r in chosen}) > 1:
        return None  # mixed latest statuses across sources
    return tuple(chosen)
