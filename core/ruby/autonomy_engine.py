"""Scoped execution gate, pre-action risk review, and opportunity discovery scanner (Phase 4).

All capabilities are off by default (:mod:`ruby.autonomy_mode`). Even when enabled, hard safety invariants remain
enforced in code:
- Never auto-send external emails/messages, never execute payments/purchases/transfers, never touch credentials
  or secrets (:func:`ruby.secrets.contains`), and never act on ``work``, ``local_only``, or ``pointer_only`` items.
- Reversible actions executed under ``act_with_undo`` or ``auto_draft`` always record an explicit ``undo_token``
  and can be reverted via :func:`undo_action`.
- Opportunity scans investigate personal records before surfacing concrete, evidence-backed findings and suppress
  low-signal noise.
"""
from __future__ import annotations

import hashlib
import json
import re
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from . import autonomy_mode, secrets, store
from .schedule import to_local, to_utc

ACTIONS_DDL = """CREATE TABLE IF NOT EXISTS autonomy_actions (
    id TEXT PRIMARY KEY,
    capability TEXT NOT NULL,
    operation TEXT NOT NULL,
    lane TEXT NOT NULL,
    target_summary TEXT NOT NULL,
    payload TEXT NOT NULL,
    reversible INTEGER NOT NULL,
    risk_verdict TEXT NOT NULL,
    risk_reasons TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('awaiting_approval','executed','undone','declined','blocked')),
    undo_token TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)"""

OPPS_DDL = """CREATE TABLE IF NOT EXISTS opportunity_findings (
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    item_ref TEXT NOT NULL,
    headline TEXT NOT NULL,
    evidence TEXT NOT NULL,
    suggested_next TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('open','dismissed','acted')),
    created_at TEXT NOT NULL
)"""

_FORBIDDEN_OPS = frozenset({
    "email.send", "message.send", "sms.send", "social.post",
    "payment.pay", "payment.transfer", "commerce.buy", "commerce.checkout",
    "auth.login", "auth.password",
})
_FORBIDDEN_TEXT_RE = re.compile(
    r"\b(?:wire\s+transfer|credit\s+card|cvv|password|passcode|otp|2fa|auto[- ]?send|purchase\s+now)\b",
    re.I,
)
_CAPABILITIES = ("drafts", "tasks_calendar", "browser_legwork")


def _now(now: datetime | None = None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _new_id(prefix: str, seed: str) -> str:
    return prefix + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


@contextmanager
def _db(data: Path):
    conn = store.open_store(Path(data))
    try:
        conn.execute(ACTIONS_DDL)
        conn.execute(OPPS_DDL)
        conn.commit()
        yield conn
    finally:
        conn.close()


def review_risk(action: dict) -> dict:
    """Deterministic hard risk-review gate (runs even before any optional model reviewer)."""
    reasons = []
    op = str(action.get("operation") or "").strip().lower()
    lane = str(action.get("lane") or "personal").strip().lower()
    summary = str(action.get("target_summary") or "")
    payload_str = json.dumps(action.get("payload") or {}, sort_keys=True)

    if op in _FORBIDDEN_OPS:
        reasons.append(f"forbidden_operation:{op}")
    if lane == "work" or action.get("local_only") or action.get("pointer_only"):
        reasons.append("restricted_lane")
    if secrets.contains(summary) or secrets.contains(payload_str):
        reasons.append("contains_secret")
    if _FORBIDDEN_TEXT_RE.search(summary) or _FORBIDDEN_TEXT_RE.search(payload_str):
        reasons.append("forbidden_content")
    if reasons:
        return {"verdict": "block", "reasons": reasons}

    if not action.get("reversible", True):
        return {"verdict": "require_approval", "reasons": ["irreversible_action"]}
    if action.get("capability") == "browser_legwork" and op != "browser.read":
        return {"verdict": "require_approval", "reasons": ["interactive_browser_step"]}
    return {"verdict": "allow", "reasons": []}


def stage_action(
    data: Path,
    *,
    capability: str,
    operation: str,
    lane: str = "personal",
    target_summary: str,
    payload: dict | None = None,
    reversible: bool = True,
    local_only: bool = False,
    pointer_only: bool = False,
    risk_reviewer=None,
    now: datetime | None = None,
) -> dict:
    """Gate and stage a scoped action according to ``autonomy_mode`` and hard risk review."""
    if capability not in _CAPABILITIES:
        return {"ok": False, "code": "unknown_capability"}
    cfg = autonomy_mode.load(data)
    mode = cfg[capability]
    if mode == "off":
        return {"ok": False, "code": "capability_off"}

    action_doc = {
        "capability": capability, "operation": operation, "lane": lane,
        "target_summary": target_summary, "payload": payload or {},
        "reversible": bool(reversible), "local_only": bool(local_only), "pointer_only": bool(pointer_only),
    }
    risk = review_risk(action_doc)
    if risk["verdict"] != "block" and cfg["require_risk_review"] == "on" and risk_reviewer is not None:
        ext = risk_reviewer(action_doc)
        if isinstance(ext, dict) and ext.get("verdict") in ("block", "require_approval"):
            risk = {"verdict": ext["verdict"], "reasons": [*risk["reasons"], *(ext.get("reasons") or [])]}

    ts = _now(now)
    iso_utc = to_utc(ts).isoformat()
    aid = _new_id("ac", f"{iso_utc}|{capability}|{operation}|{target_summary}")

    if risk["verdict"] == "block":
        state = "blocked"
        undo_token = None
    elif capability == "browser_legwork" and mode == "read_only" and operation != "browser.read":
        state = "blocked"
        risk = {"verdict": "block", "reasons": [*risk["reasons"], "browser_read_only"]}
        undo_token = None
    elif risk["verdict"] == "require_approval" or mode in ("ask", "ask_interactive"):
        state = "awaiting_approval"
        undo_token = None
    elif mode in ("auto_draft", "act_with_undo", "read_only"):
        state = "executed"
        undo_token = _new_id("un", f"{aid}|undo") if reversible else None
    else:
        state = "awaiting_approval"
        undo_token = None

    with _db(data) as conn:
        conn.execute(
            "INSERT INTO autonomy_actions (id, capability, operation, lane, target_summary, payload, reversible, "
            "risk_verdict, risk_reasons, state, undo_token, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (aid, capability, operation, lane, target_summary[:240], json.dumps(payload or {}, sort_keys=True),
             int(bool(reversible)), risk["verdict"], json.dumps(risk["reasons"]), state, undo_token, iso_utc, iso_utc),
        )
        conn.commit()
    if state == "blocked":
        return {"ok": False, "code": "risk_blocked", "action_id": aid, "reasons": risk["reasons"]}
    return {"ok": True, "action_id": aid, "state": state, "undo_token": undo_token, "risk": risk}


def approve_action(data: Path, action_id: str, *, now: datetime | None = None) -> dict:
    ts = _now(now)
    iso_utc = to_utc(ts).isoformat()
    with _db(data) as conn:
        row = conn.execute("SELECT state, reversible FROM autonomy_actions WHERE id = ?", (action_id,)).fetchone()
        if row is None:
            return {"ok": False, "code": "not_found"}
        if row["state"] != "awaiting_approval":
            return {"ok": False, "code": f"invalid_state:{row['state']}"}
        undo_token = _new_id("un", f"{action_id}|approved|{iso_utc}") if row["reversible"] else None
        conn.execute(
            "UPDATE autonomy_actions SET state = 'executed', undo_token = ?, updated_at = ? WHERE id = ?",
            (undo_token, iso_utc, action_id),
        )
        conn.commit()
    return {"ok": True, "action_id": action_id, "state": "executed", "undo_token": undo_token}


def undo_action(data: Path, action_id: str, *, now: datetime | None = None) -> dict:
    from . import autonomy_adapters
    ts = _now(now)
    iso_utc = to_utc(ts).isoformat()
    with _db(data) as conn:
        row = conn.execute("SELECT * FROM autonomy_actions WHERE id = ?", (action_id,)).fetchone()
        if row is None:
            return {"ok": False, "code": "not_found"}
        if row["state"] != "executed":
            return {"ok": False, "code": f"invalid_state:{row['state']}"}
        if not row["reversible"]:
            return {"ok": False, "code": "not_reversible"}
        action_doc = dict(row)
        action_doc["payload"] = json.loads(action_doc["payload"] or "{}")
    undo_receipt = autonomy_adapters.undo(Path(data), action_doc, now=ts)
    with _db(data) as conn:
        conn.execute(
            "UPDATE autonomy_actions SET state = 'undone', updated_at = ? WHERE id = ?",
            (iso_utc, action_id),
        )
        conn.commit()
    return {"ok": True, "action_id": action_id, "state": "undone", "undo_receipt": undo_receipt}


def execute_action(data: Path, action_id: str, *, now: datetime | None = None, fetcher=None) -> dict:
    """Run the matching live adapter for an ``executed`` (staged/approved) action and store its receipt."""
    from . import autonomy_adapters
    ts = _now(now)
    iso_utc = to_utc(ts).isoformat()
    with _db(data) as conn:
        row = conn.execute("SELECT * FROM autonomy_actions WHERE id = ?", (action_id,)).fetchone()
        if row is None:
            return {"ok": False, "code": "not_found"}
        if row["state"] != "executed":
            return {"ok": False, "code": f"invalid_state:{row['state']}"}
        action_doc = dict(row)
        payload = json.loads(action_doc["payload"] or "{}")
        if isinstance(payload, dict) and payload.get("_adapter_receipt"):
            return {"ok": True, "action_id": action_id, "already_executed": True,
                    "receipt": payload["_adapter_receipt"]}
        action_doc["payload"] = payload

    receipt = autonomy_adapters.dispatch(Path(data), action_doc, now=ts, fetcher=fetcher)
    updated_payload = {**(payload if isinstance(payload, dict) else {}), "_adapter_receipt": receipt}
    with _db(data) as conn:
        conn.execute(
            "UPDATE autonomy_actions SET payload = ?, updated_at = ? WHERE id = ?",
            (json.dumps(updated_payload, sort_keys=True), iso_utc, action_id),
        )
        conn.commit()
    return {"ok": True, "action_id": action_id, "receipt": receipt}


def run_ready_actions(data: Path, *, now: datetime | None = None, fetcher=None) -> dict:
    """Execute any ``executed`` actions that do not yet have an adapter receipt."""
    if not (Path(data) / "ruby.db").exists():
        return {"ok": True, "executed": []}
    with _db(data) as conn:
        rows = conn.execute(
            "SELECT id, payload FROM autonomy_actions WHERE state = 'executed' ORDER BY created_at ASC"
        ).fetchall()
    ran = []
    for r in rows:
        payload = json.loads(r["payload"] or "{}")
        if isinstance(payload, dict) and payload.get("_adapter_receipt"):
            continue
        ran.append(execute_action(Path(data), r["id"], now=now, fetcher=fetcher))
    return {"ok": True, "executed": ran}


def list_actions(data: Path, *, limit: int = 20) -> list[dict]:
    if not (Path(data) / "ruby.db").exists():
        return []
    with _db(data) as conn:
        rows = conn.execute(
            "SELECT * FROM autonomy_actions ORDER BY created_at DESC LIMIT ?",
            (max(1, min(100, int(limit))),),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["payload"] = json.loads(d["payload"] or "{}")
        d["risk_reasons"] = json.loads(d["risk_reasons"] or "[]")
        d["reversible"] = bool(d["reversible"])
        out.append(d)
    return out


def scan_opportunities(data: Path, records: list[dict], *, category: str = "bills_renewals",
                       now: datetime | None = None) -> dict:
    """Dots-style background scanner: investigates personal records and surfaces only concrete findings."""
    cfg = autonomy_mode.load(data)
    if cfg["opportunity_scans"] != "on":
        return {"ok": False, "code": "scans_off", "findings": []}
    if category not in cfg["scan_categories"]:
        return {"ok": False, "code": "category_not_allowed", "findings": []}

    ts = _now(now)
    today = to_local(ts).date()
    iso_utc = to_utc(ts).isoformat()
    found = []

    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        if rec.get("lane") == "work" or rec.get("local_only") or rec.get("pointer_only"):
            continue
        ref = str(rec.get("ref") or "")
        if not ref:
            continue

        if category == "bills_renewals" and rec.get("source") == "bills":
            payee = str(rec.get("payee") or rec.get("title") or "Bill")
            amt = rec.get("amount")
            prev = rec.get("prev_amount")
            if isinstance(amt, (int, float)) and isinstance(prev, (int, float)) and prev > 0 and amt >= prev * 1.15:
                pct = round(((amt - prev) / prev) * 100)
                fid = _new_id("op", f"{category}|{ref}|spike|{amt}|{prev}")
                found.append({
                    "id": fid, "category": category, "item_ref": ref,
                    "headline": f"{payee} increased by {pct}% (${prev:.2f} -> ${amt:.2f})",
                    "evidence": f"Current amount ${amt:.2f} vs previous ${prev:.2f}.",
                    "suggested_next": f"Compare alternatives or review recent changes for {payee}.",
                })
                continue
            due_raw = rec.get("next_due") or rec.get("due")
            if isinstance(due_raw, str) and not rec.get("autopay"):
                try:
                    due_d = date.fromisoformat(due_raw[:10])
                    days_left = (due_d - today).days
                    if 0 <= days_left <= 14 and rec.get("recurring"):
                        fid = _new_id("op", f"{category}|{ref}|renewal|{due_d.isoformat()}")
                        found.append({
                            "id": fid, "category": category, "item_ref": ref,
                            "headline": f"{payee} renews in {days_left} days ({due_d.isoformat()})",
                            "evidence": f"Recurring non-autopay renewal due {due_d.isoformat()}.",
                            "suggested_next": f"Decide whether to keep, renegotiate, or cancel {payee} before {due_d.isoformat()}.",
                        })
                except ValueError:
                    pass

        elif category == "price_watch" and rec.get("target_price") is not None and rec.get("current_price") is not None:
            cur_p, tgt_p = float(rec["current_price"]), float(rec["target_price"])
            if cur_p <= tgt_p:
                title = str(rec.get("title") or ref)
                fid = _new_id("op", f"{category}|{ref}|{cur_p}")
                found.append({
                    "id": fid, "category": category, "item_ref": ref,
                    "headline": f"{title} hit target price (${cur_p:.2f} <= ${tgt_p:.2f})",
                    "evidence": f"Observed ${cur_p:.2f} against target ${tgt_p:.2f}.",
                    "suggested_next": f"Review {title} listing before deciding.",
                })

    if found:
        with _db(data) as conn:
            for f in found:
                conn.execute(
                    "INSERT OR IGNORE INTO opportunity_findings (id, category, item_ref, headline, evidence, "
                    "suggested_next, state, created_at) VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
                    (f["id"], f["category"], f["item_ref"], f["headline"], f["evidence"], f["suggested_next"], iso_utc),
                )
            conn.commit()
    return {"ok": True, "category": category, "findings": found}


def list_opportunities(data: Path, *, limit: int = 20) -> list[dict]:
    if not (Path(data) / "ruby.db").exists():
        return []
    with _db(data) as conn:
        rows = conn.execute(
            "SELECT * FROM opportunity_findings ORDER BY created_at DESC LIMIT ?",
            (max(1, min(100, int(limit))),),
        ).fetchall()
    return [dict(r) for r in rows]
