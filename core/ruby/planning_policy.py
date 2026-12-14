"""Snapshot policy: the fresh-snapshot hooks of a judged tick, and their status.

Learned rules are applied in code by ``ruby.judge_tick`` through ``ruby.steering`` (the single importer of
``ruby.planning_learn``, and one of the two allowed readers of the steering module): ``steering.learned_hold`` (read-only
``{ref: "learned:quiet_source" | "learned:quiet_before"}``) joins the pre-judge held-back set (records stay in the
prompt under NOT NOW; all held -> no model call) and is checked again for a pick at refocus and at the delivery gate
(``learned:<kind>`` drop reason); ``steering.learned_flag`` gives the fixed flag_incomplete note for a statement made
while an applied rule's source could not be fully checked (failed collector or records omitted for length) -- the tick
appends it after validation and re-validates, and a flagged text that is too long or refused is dropped
(``learned_flag_unfit``), never sent unflagged; ``steering.learned_expose`` marks today for the applied rules.

This module:

- :func:`fresh_snapshot` -- right after ``commitments.observe`` in ``judge_tick._Snap.collect``: the collected
  snapshot's own records (before candidates, change annotation, held-back or any other filter) feed
  ``planning_dates.observe`` and ``planning_verify.reconcile_pending``. Trusted only: with a firewall policy a source counts
  only when its admission is an exact ``match`` (``unknown_permitted`` / refused sources are dropped and reported as
  not ok). Positive evidence only: dates may close an item on absence only inside the source's *configured*
  collection horizon and only when the source answered ok and uncapped (``n < limit``); a capped source keeps
  updating items but closes none. Verify runs only on a trusted, ok, uncapped Todoist answer; otherwise it is skipped
  (never an ``unknown`` written over an earlier verdict from a partial read). Each hook runs in its own SAVEPOINT
  (joins the caller's transaction, never commits it; a failing hook is rolled back alone) and leaves a content-free
  receipt in the lazy table ``planning_policy_hooks``.
- :func:`status` -- read-only hook receipts (also printed by ``python -m ruby.planning_learn status`` with the learned
  rules' status).

Codes and counts only: no record text is stored or printed here.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime

from . import planning_firewall, store
from .collectors import config as _ccfg

CONTRACT = "ruby-planning-policy/v1"
DATED = ("todoist", "reminders", "calendar", "bills")
NO_CLOSE = (0, -48.0)   # a planning_dates window no due date can fall inside: update items, close none
DDL = ("CREATE TABLE IF NOT EXISTS planning_policy_hooks (hook TEXT PRIMARY KEY, at TEXT NOT NULL, outcome TEXT NOT NULL, "
       "counts TEXT NOT NULL)")


def _aware(now) -> datetime:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("naive_now")
    return now


# ---------------------------------------------------------------- fresh snapshot hooks

def _admitted(ccfg, source) -> bool:
    gate = ((ccfg or {}).get(source) or {}).get(planning_firewall.KEY) if isinstance(ccfg, dict) else None
    return isinstance(gate, planning_firewall.Admission) and bool(gate["admitted"]) and gate["reason"] == "match"


def trusted(ccfg, snap: dict) -> tuple[list, list, list]:
    """-> (records, coverage, untrusted sources). No firewall policy: the snapshot as collected (legacy)."""
    cov = [dict(c) for c in snap.get("coverage") or () if isinstance(c, dict) and c.get("source")]
    recs = [r for r in snap.get("records") or () if isinstance(r, dict)]
    if planning_firewall.policy_of(ccfg) is None:
        return recs, cov, []
    bad = sorted({c["source"] for c in cov if not _admitted(ccfg, c["source"])})
    for c in cov:
        if c["source"] in bad:
            c.update(ok=False, error="untrusted")
    good = {c["source"] for c in cov if c["source"] not in bad}
    return [r for r in recs if r.get("source") in good], cov, bad


def _capped(ccfg, c: dict) -> bool:
    """The answer may have been cut: ``n`` reached the limit the collector really applied (the configured one, else
    the shipped collector default -- a missing limit never makes a list look complete)."""
    if c.get("error"):
        return True
    sec = (ccfg or {}).get(c["source"]) if isinstance(ccfg, dict) else None
    lim = sec.get("limit") if isinstance(sec, dict) else None
    if not isinstance(lim, int) or isinstance(lim, bool):
        lim = (_ccfg.DEFAULTS.get(c["source"]) or {}).get("limit")
    return isinstance(lim, int) and int(c.get("n") or 0) >= lim


def windows(ccfg, coverage) -> dict:
    """planning_dates close windows narrowed to what each source really covered this run."""
    from . import planning_dates
    out = {}
    for c in coverage:
        s = c["source"]
        if s not in DATED or s not in planning_dates.WINDOWS:
            continue
        if _capped(ccfg, c):
            out[s] = NO_CLOSE
            continue
        sec = ((ccfg or {}).get(s) or {}) if isinstance(ccfg, dict) else {}
        # the tick's own (normal) window: extra bounds such as Todoist's server-filter day cap are kept as they are;
        # a wider server query of the dedicated lookahead never widens what this snapshot may close
        back, ahead, *most = planning_dates.WINDOWS[s]
        try:
            if s == "bills":
                back = min(back, int(sec.get("overdue_days", back)))
                ahead = min(float(ahead), 24.0 * float(sec.get("horizon_days", ahead / 24.0)))
            else:
                ahead = min(float(ahead), float(sec.get("horizon_h", ahead)))
        except (TypeError, ValueError):
            out[s] = NO_CLOSE
            continue
        out[s] = (back, ahead, *most)
    return out


@contextmanager
def _sp(conn, name: str):
    conn.execute(f"SAVEPOINT {name}")
    try:
        yield
    except BaseException:
        conn.execute(f"ROLLBACK TO {name}")
        conn.execute(f"RELEASE {name}")
        raise
    conn.execute(f"RELEASE {name}")


def _receipt(conn, hook: str, now: datetime, outcome: str, counts) -> None:
    conn.execute(DDL)
    conn.execute("INSERT INTO planning_policy_hooks(hook, at, outcome, counts) VALUES (?,?,?,?) ON CONFLICT(hook) DO "
                 "UPDATE SET at = excluded.at, outcome = excluded.outcome, counts = excluded.counts",
                 (hook, store.iso(now), outcome, json.dumps(counts, sort_keys=True)))


def _run(conn, hook: str, now: datetime, fn) -> str:
    try:
        with _sp(conn, f"planning_policy_{hook}"):
            outcome, counts = fn()
            _receipt(conn, hook, now, outcome, counts)
        return outcome
    except Exception as exc:  # noqa: BLE001 — a ledger hook never breaks a tick; its writes are rolled back alone
        outcome = f"error:{type(exc).__name__}"
        try:
            with _sp(conn, f"planning_policy_{hook}_r"):
                _receipt(conn, hook, now, outcome, {})
        except Exception:  # noqa: BLE001
            pass
        return outcome


def fresh_snapshot(conn, snap: dict, now, *, ccfg) -> dict:
    """The fresh-snapshot hooks (see the module doc). -> {"dates": outcome, "verify": outcome, "untrusted": [...]}.
    Never raises."""
    try:
        now = _aware(now)
        recs, cov, bad = trusted(ccfg, snap or {})
    except Exception as exc:  # noqa: BLE001
        return {"dates": f"error:{type(exc).__name__}", "verify": "skipped:no_snapshot", "untrusted": []}

    def dates():
        from . import planning_dates
        counts = planning_dates.observe(conn, recs, cov, now, windows=windows(ccfg, cov))
        return "ok", counts

    def verify():
        from . import planning_verify
        todo = next((c for c in cov if c["source"] == "todoist"), None)
        if todo is None:
            return "skipped:none", {}
        if "todoist" in bad:
            return "skipped:todoist_untrusted", {}
        if not todo.get("ok") or _capped(ccfg, todo):
            return "skipped:todoist_incomplete", {}
        by_ref = {r["ref"]: r for r in recs if r.get("source") == "todoist" and isinstance(r.get("ref"), str)}
        out = planning_verify.reconcile_pending(conn, by_ref, now=now, records_ok=True)
        tally: dict = {}
        for o in out:
            tally[o["verdict"]] = tally.get(o["verdict"], 0) + 1
        return "ok", tally

    return {"dates": _run(conn, "dates", now, dates), "verify": _run(conn, "verify", now, verify), "untrusted": bad}


# ---------------------------------------------------------------- status

def status(conn) -> dict:
    """Read-only: the last receipt of each fresh-snapshot hook (``{}`` before the first one)."""
    hooks = {}
    try:
        rows = conn.execute("SELECT hook, at, outcome, counts FROM planning_policy_hooks ORDER BY hook").fetchall()
    except Exception:  # noqa: BLE001 — no receipts table yet
        rows = []
    for r in rows:
        try:
            counts = json.loads(r[3] or "{}")
        except ValueError:
            counts = {}
        hooks[r[0]] = {"at": r[1], "outcome": r[2], "counts": counts}
    return {"contract": CONTRACT, "hooks": hooks}
