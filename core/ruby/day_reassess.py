"""Ruby daytime reassess: free windows, freed time, newly due tasks and overload (pure, stdlib only).

``assess(previous, snapshot)`` takes the parent's already validated COMPLETE synthetic snapshots
(``{now, until, items}``, UTC epoch seconds) and returns exactly::

    {'gaps': [[start, end], ...], 'freed': [[start, end], ...], 'due': [task_id, ...], 'overloaded': bool}

No disk, clock, network, model, DB or account access; inputs are never mutated; record text is never read
into the output. Results are deterministic and independent of item order. Nothing is rescheduled.

- gaps: sorted maximal half-open free windows in [now, until); only ``active`` events block (their full
  interval). Tasks, resources, interests and cancelled events never block.
- freed: time released since ``previous`` by an event present in both snapshots that went active ->
  cancelled or active -> moved (old interval minus new interval). Clipped to the overlap of both horizons
  (so a horizon slide or elapsed time never frees anything), then every current blocker is subtracted
  (new blockers win). A previously active event that is absent now is not treated as released and keeps
  masking its old interval (no inference from missing records).
- due: open tasks whose start boundary crossed (previous.now < start <= now), that were present and open
  in ``previous`` with the same start, and whose deadline has not passed (now < end). Ordered by
  (start, id).
- overloaded: eligible (start <= now) open tasks due by ``until`` (end <= until, overdue included with an
  effective deadline of ``until``) cannot all fit in free capacity, by an earliest-deadline-first demand
  check. Assumes tasks may be split across gaps with no switch overhead, so ``True`` is definite while
  ``False`` does not promise a contiguous plan.
"""
from __future__ import annotations

SNAPSHOT_KEYS = frozenset({"now", "until", "items"})
MAX_ITEMS = 64
MAX_HORIZON = 86400


def _check(snapshot) -> None:
    if not isinstance(snapshot, dict) or set(snapshot) != SNAPSHOT_KEYS:
        raise ValueError("snapshot must be exactly {now, until, items}")
    now, until, items = snapshot["now"], snapshot["until"], snapshot["items"]
    if not all(type(v) is int for v in (now, until)) or not now < until <= now + MAX_HORIZON:
        raise ValueError("snapshot horizon must satisfy now < until <= now + 86400")
    if not isinstance(items, (list, tuple)) or len(items) > MAX_ITEMS:
        raise ValueError("snapshot items must be a list of at most 64")


def _merge(iv) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for s, e in sorted(iv):
        if e <= s:
            continue
        if out and s <= out[-1][1]:
            if e > out[-1][1]:
                out[-1] = (out[-1][0], e)
        else:
            out.append((s, e))
    return out


def _clip(iv, lo: int, hi: int) -> list[tuple[int, int]]:
    return _merge((max(s, lo), min(e, hi)) for s, e in iv)


def _subtract(base, cut) -> list[tuple[int, int]]:
    cut = _merge(cut)
    out: list[tuple[int, int]] = []
    for s, e in _merge(base):
        cur = s
        for cs, ce in cut:
            if ce <= cur or cs >= e:
                continue
            if cs > cur:
                out.append((cur, cs))
            cur = max(cur, ce)
            if cur >= e:
                break
        if cur < e:
            out.append((cur, e))
    return out


def _events(snapshot) -> dict:
    return {it["id"]: it for it in snapshot["items"] if it["kind"] == "event"}


def _busy(snapshot) -> list[tuple[int, int]]:
    return _merge((it["start"], it["end"]) for it in snapshot["items"]
                  if it["kind"] == "event" and it["status"] == "active")


def _free_seconds(gaps, deadline: int) -> int:
    return sum(min(e, deadline) - s for s, e in gaps if s < deadline)


def _freed(previous, snapshot, busy) -> list[tuple[int, int]]:
    lo, hi = snapshot["now"], min(previous["until"], snapshot["until"])
    if lo >= hi:
        return []
    prev_ev, cur_ev = _events(previous), _events(snapshot)
    released, masked = [], []
    for eid in sorted(prev_ev):
        old = prev_ev[eid]
        if old["status"] != "active":
            continue
        new = cur_ev.get(eid)
        if new is None:
            masked.append((old["start"], old["end"]))
        elif new["status"] == "cancelled":
            released.append((old["start"], old["end"]))
        elif (new["start"], new["end"]) != (old["start"], old["end"]):
            released.extend(_subtract([(old["start"], old["end"])], [(new["start"], new["end"])]))
    return _subtract(_clip(released, lo, hi), busy + masked)


def _due(previous, snapshot) -> list[str]:
    p_now, now = previous["now"], snapshot["now"]
    prev_tasks = {it["id"]: it for it in previous["items"] if it["kind"] == "task"}
    hits = []
    for it in snapshot["items"]:
        old = prev_tasks.get(it["id"])
        if (it["kind"] == "task" and it["status"] == "open" and old is not None and old["status"] == "open"
                and old["start"] == it["start"] and p_now < it["start"] <= now < it["end"]):
            hits.append((it["start"], it["id"]))
    return [tid for _, tid in sorted(hits)]


def _overloaded(snapshot, gaps) -> bool:
    now, until = snapshot["now"], snapshot["until"]
    demand = sorted(
        (until if it["end"] <= now else it["end"], it["minutes"] * 60)
        for it in snapshot["items"]
        if it["kind"] == "task" and it["status"] == "open" and it["start"] <= now and it["end"] <= until
    )
    need = 0
    for deadline, seconds in demand:
        need += seconds
        if need > _free_seconds(gaps, deadline):
            return True
    return False


def assess(previous, snapshot) -> dict:
    _check(snapshot)
    if previous is not None:
        _check(previous)
        if previous["now"] > snapshot["now"]:
            raise ValueError("previous snapshot is newer than current")
    now, until = snapshot["now"], snapshot["until"]
    busy = _busy(snapshot)
    gaps = _subtract([(now, until)], busy)
    freed = [] if previous is None else _freed(previous, snapshot, busy)
    due = [] if previous is None else _due(previous, snapshot)
    return {
        "gaps": [[s, e] for s, e in gaps],
        "freed": [[s, e] for s, e in freed],
        "due": due,
        "overloaded": _overloaded(snapshot, gaps),
    }
