"""planning verify (brain side): the postcondition gate for Hands answers and read-only reconciliation of approved
Todoist actions whose outcome is unsure.

- :func:`response_verified` is the gate ``acting.collect`` applies before it records an ``executed`` outcome: the
  answer must name this request in protocol v2, say ``ok`` with an undo token, and count every planned task as
  written. Hands counts a task as written only after an independent read-back (``ruby.hands.executor``).
- :func:`reconcile_proposal` / :func:`reconcile_pending` compare the plan with Todoist records the caller already
  collected (``ruby.collectors.todoist``: ``fp``, ``due``, ``priority``). They never write to Todoist, never queue a
  request, never issue or read a grant and never change a proposal: the verdict is stored in the lazy table
  ``planning_verify_reconcile`` (uncommitted; the caller owns the transaction) and returned for the parent to word.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from . import store
from .actions import PRIORITY_API
from .hands import protocol
from .schedule import to_utc

UNSURE_CODES = frozenset({"partial_restored", "interrupted", "unverified", "response_mismatch"})
WINDOW = timedelta(hours=48)
VERDICTS = ("applied", "not_applied", "partial", "drift", "unknown")
VERDICT_TEXT = {
    "applied": "Checked Todoist: the change is in place.",
    "not_applied": "Checked Todoist: the change was not made, so nothing changed.",
    "partial": "Checked Todoist: only part of the change is in place. Please check the tasks in Todoist.",
    "drift": "Checked Todoist: the tasks changed since. Please check them in Todoist.",
    "unknown": "I could not confirm the Todoist change. Please check the task in Todoist.",
}


def response_verified(resp, row) -> tuple[bool, str]:
    """``(True, "ok")`` only for an executed, verified answer to exactly this proposal's request."""
    if (not isinstance(resp, dict) or resp.get("v") != protocol.PROTOCOL or
            resp.get("request_id") != row["request_id"]):
        return False, "response_mismatch"
    try:
        planned = len(json.loads(row["plan"]))
    except (TypeError, ValueError):
        planned = -1
    if (resp.get("status") != "executed" or resp.get("ok") is not True or not resp.get("undo_token") or
            not _all_written(resp.get("counts"), planned)):
        return False, "unverified"
    return True, "ok"


def _all_written(counts, planned: int) -> bool:
    """Hands counts a task as written only after its read-back: both counts must be present, integers and equal to
    the plan. A missing, partial or non-integer count is never read as success."""
    if not isinstance(counts, dict) or planned < 1:
        return False
    tasks, written = counts.get("tasks"), counts.get("written")
    return all(isinstance(v, int) and not isinstance(v, bool) and v == planned for v in (tasks, written))


def undo_verified(resp, row) -> tuple[bool, str]:
    """``(True, "ok")`` only for an ``undone`` answer to this proposal's undo request in protocol v2 that counts every
    planned task as restored (Hands verifies each restore by a read-back). ``undo_done`` (already undone) passes."""
    if (not isinstance(resp, dict) or resp.get("v") != protocol.PROTOCOL or
            resp.get("request_id") != row["undo_request_id"]):
        return False, "response_mismatch"
    if resp.get("code") == "undo_done" and resp.get("status") == "refused":
        return True, "ok"
    try:
        planned = len(json.loads(row["plan"]))
    except (TypeError, ValueError):
        planned = -1
    if resp.get("status") != "undone" or resp.get("ok") is not True or not _all_written(resp.get("counts"), planned):
        return False, "unverified"
    return True, "ok"


def classify(action_type: str, item: dict, record) -> str:
    """One planned task against its collected record: ``applied`` | ``not_applied`` | ``drift`` | ``unknown``."""
    if not isinstance(record, dict):
        return "unknown"
    if record.get("fp") and record.get("fp") == item.get("seen"):
        return "not_applied"
    if action_type == "todoist.reschedule":
        hit = (isinstance(record.get("due"), str) and
               record["due"][:10] == item.get("due_date"))
    elif action_type == "todoist.set_priority":
        hit = PRIORITY_API.get(record.get("priority")) == item.get("priority")
    else:
        return "unknown"
    return "applied" if hit else "drift"


def _verdict(counts: dict) -> str:
    n = sum(counts.values())
    if counts["unknown"] or not n:
        return "unknown"
    if counts["drift"]:
        return "drift"
    if counts["applied"] == n:
        return "applied"
    return "not_applied" if counts["not_applied"] == n else "partial"


def _ensure(conn) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS planning_verify_reconcile (proposal_id INTEGER PRIMARY KEY, "
                 "request_id TEXT, status TEXT NOT NULL, code TEXT, verdict TEXT NOT NULL, counts TEXT NOT NULL, "
                 "checked_at TEXT NOT NULL)")


def reconcile_proposal(conn, pid: int, records: dict, *, now: datetime, records_ok: bool = True) -> dict:
    """Classify one proposal's plan against ``records`` (``{"todoist:<id>": record}``); read-only for Todoist."""
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    row = conn.execute("SELECT * FROM proposals WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise KeyError(pid)
    plan = json.loads(row["plan"])
    counts = dict.fromkeys(("applied", "not_applied", "drift", "unknown"), 0)
    for item in plan:
        rec = records.get(f"todoist:{item.get('id')}") if records_ok and isinstance(records, dict) else None
        counts[classify(row["action_type"], item, rec)] += 1
    verdict = _verdict(counts)
    _ensure(conn)
    conn.execute("INSERT INTO planning_verify_reconcile(proposal_id, request_id, status, code, verdict, counts, "
                 "checked_at) VALUES (?,?,?,?,?,?,?) ON CONFLICT(proposal_id) DO UPDATE SET "
                 "request_id = excluded.request_id, status = excluded.status, code = excluded.code, "
                 "verdict = excluded.verdict, counts = excluded.counts, checked_at = excluded.checked_at",
                 (pid, row["request_id"], row["status"], row["code"], verdict, json.dumps(counts, sort_keys=True),
                  store.iso(now)))
    return {"proposal": pid, "request_id": row["request_id"], "verdict": verdict, "counts": counts}


def reconcile_pending(conn, records: dict, *, now: datetime, records_ok: bool = True) -> list[dict]:
    """Reconcile every proposal updated in the last 48 h that hands answered ``executed`` or with an unsure code."""
    lo = store.iso(to_utc(now) - WINDOW)
    marks = ",".join("?" * len(UNSURE_CODES))
    rows = conn.execute(f"SELECT id FROM proposals WHERE updated_at >= ? AND (status = 'executed' OR "
                        f"(status = 'failed' AND code IN ({marks}))) ORDER BY id",
                        (lo, *sorted(UNSURE_CODES))).fetchall()
    return [reconcile_proposal(conn, r["id"], records, now=now, records_ok=records_ok) for r in rows]
