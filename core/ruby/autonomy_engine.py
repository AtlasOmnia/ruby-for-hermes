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
    state TEXT NOT NULL CHECK (state IN ('awaiting_approval','staged','dispatched','executed','failed','undone','declined','blocked')),
    approved INTEGER NOT NULL DEFAULT 0,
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

BILL_HIST_DDL = """CREATE TABLE IF NOT EXISTS opportunity_bill_history (
    item_ref TEXT PRIMARY KEY,
    last_amount REAL NOT NULL,
    updated_at TEXT NOT NULL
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
        # Atomic migration (BEGIN IMMEDIATE ... COMMIT) + recovery of any stranded legacy table
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='autonomy_actions'"
        ).fetchone()
        legacy = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='autonomy_actions_legacy'"
        ).fetchone()
        needs_mig = (
            legacy is not None
            or (row is not None and (
                "'staged'" not in (row[0] or "")
                or "'dispatched'" not in (row[0] or "")
                or "approved INTEGER" not in (row[0] or "")
            ))
        )
        if needs_mig:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("DROP TABLE IF EXISTS autonomy_actions_new")
                conn.execute(ACTIONS_DDL.replace("CREATE TABLE IF NOT EXISTS autonomy_actions", "CREATE TABLE autonomy_actions_new", 1))
                # Merge current table first (wins on id clash), then any stranded legacy table
                for src_tbl in ("autonomy_actions", "autonomy_actions_legacy"):
                    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (src_tbl,)).fetchone():
                        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({src_tbl})").fetchall()}
                        app_expr = "approved" if "approved" in cols else "0"
                        conn.execute(
                            f"INSERT OR IGNORE INTO autonomy_actions_new "
                            f"(id, capability, operation, lane, target_summary, payload, reversible, "
                            f"risk_verdict, risk_reasons, state, approved, undo_token, created_at, updated_at) "
                            f"SELECT id, capability, operation, lane, target_summary, payload, reversible, "
                            f"risk_verdict, risk_reasons, state, {app_expr}, undo_token, created_at, updated_at "
                            f"FROM {src_tbl}"
                        )
                        conn.execute(f"DROP TABLE {src_tbl}")
                conn.execute("ALTER TABLE autonomy_actions_new RENAME TO autonomy_actions")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        else:
            conn.execute(ACTIONS_DDL)
        # Clear legacy Ruby-minted tasks_calendar undo tokens (exact `un` + 12/16 lowercase hex) regardless of prior schema
        conn.execute(
            "UPDATE autonomy_actions SET undo_token = NULL "
            "WHERE capability = 'tasks_calendar' AND undo_token IS NOT NULL "
            "AND length(undo_token) IN (14, 18) "
            "AND undo_token GLOB 'un[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]*' "
            "AND replace(replace(replace(replace(replace(replace(replace(replace(replace(replace("
            "replace(replace(replace(replace(replace(replace(substr(undo_token, 3),"
            "'0',''),'1',''),'2',''),'3',''),'4',''),'5',''),'6',''),'7',''),'8',''),'9',''),"
            "'a',''),'b',''),'c',''),'d',''),'e',''),'f','') = ''"
        )
        conn.execute(OPPS_DDL)
        conn.execute(BILL_HIST_DDL)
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
        state = "staged"  # honest status: becomes 'executed' only after execute_action() succeeds
        undo_token = None
    else:
        state = "awaiting_approval"
        undo_token = None

    # Never persist recognized secrets or caller-forged internal flags into autonomy_actions
    clean_payload = {k: v for k, v in (payload or {}).items() if not str(k).startswith("_")}
    stored_summary = "[REDACTED:secret]" if "contains_secret" in risk["reasons"] else target_summary[:240]
    stored_payload = {"redacted": True} if "contains_secret" in risk["reasons"] else clean_payload

    with _db(data) as conn:
        conn.execute(
            "INSERT INTO autonomy_actions (id, capability, operation, lane, target_summary, payload, reversible, "
            "risk_verdict, risk_reasons, state, approved, undo_token, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)",
            (aid, capability, operation, lane, stored_summary, json.dumps(stored_payload, sort_keys=True),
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
        conn.execute(
            "UPDATE autonomy_actions SET state = 'staged', approved = 1, updated_at = ? WHERE id = ?",
            (iso_utc, action_id),
        )
        conn.commit()
    return {"ok": True, "action_id": action_id, "state": "staged", "approved": True}


def undo_action(data: Path, action_id: str, *, now: datetime | None = None) -> dict:
    from . import autonomy_adapters
    ts = _now(now)
    iso_utc = to_utc(ts).isoformat()
    with _db(data) as conn:
        row = conn.execute("SELECT * FROM autonomy_actions WHERE id = ?", (action_id,)).fetchone()
        if row is None:
            return {"ok": False, "code": "not_found"}
        if row["state"] not in ("executed", "dispatched"):
            return {"ok": False, "code": f"invalid_state:{row['state']}"}
        if not row["reversible"]:
            return {"ok": False, "code": "not_reversible"}
        action_doc = dict(row)
        action_doc["payload"] = json.loads(action_doc["payload"] or "{}")
    if action_doc["capability"] == "tasks_calendar" and not action_doc.get("undo_token"):
        return {"ok": False, "code": "no_hands_undo_token"}
    undo_receipt = autonomy_adapters.undo(Path(data), action_doc, now=ts)
    if action_doc["capability"] == "tasks_calendar" and not undo_receipt.get("enqueued_undo"):
        return {"ok": False, "code": "hands_undo_not_enqueued", "undo_receipt": undo_receipt}
    with _db(data) as conn:
        conn.execute(
            "UPDATE autonomy_actions SET state = 'undone', updated_at = ? WHERE id = ?",
            (iso_utc, action_id),
        )
        conn.commit()
    return {"ok": True, "action_id": action_id, "state": "undone", "undo_receipt": undo_receipt}


def execute_action(data: Path, action_id: str, *, now: datetime | None = None, fetcher=None) -> dict:
    """Run the matching live adapter for a ``staged`` action; never blocks later actions on error."""
    from . import autonomy_adapters
    ts = _now(now)
    iso_utc = to_utc(ts).isoformat()
    cfg = autonomy_mode.load(data)
    with _db(data) as conn:
        row = conn.execute("SELECT * FROM autonomy_actions WHERE id = ?", (action_id,)).fetchone()
        if row is None:
            return {"ok": False, "code": "not_found"}
        action_doc = dict(row)
        payload = json.loads(action_doc["payload"] or "{}")
        if row["state"] in ("executed", "dispatched") and isinstance(payload, dict) and payload.get("_adapter_receipt"):
            return {"ok": True, "action_id": action_id, "already_executed": True, "state": row["state"],
                    "receipt": payload["_adapter_receipt"]}
        if row["state"] != "staged":
            return {"ok": False, "code": f"invalid_state:{row['state']}"}
        cur_mode = cfg.get(row["capability"])
        if cur_mode == "off":
            return {"ok": False, "code": "capability_off"}
        # Trusted column `approved` (set only by approve_action): blocks downgraded auto actions, permits approved `ask` actions
        if cur_mode in ("ask", "ask_interactive") and not bool(row["approved"]):
            return {"ok": False, "code": "capability_requires_approval"}
        action_doc["payload"] = payload

    try:
        receipt = autonomy_adapters.dispatch(Path(data), action_doc, now=ts, fetcher=fetcher)
    except Exception as exc:  # noqa: BLE001 — record failure cleanly so run_ready_actions never head-of-line blocks
        err_payload = {**(payload if isinstance(payload, dict) else {}), "_adapter_error": f"{type(exc).__name__}: {exc}"}
        with _db(data) as conn:
            conn.execute(
                "UPDATE autonomy_actions SET state = 'failed', payload = ?, updated_at = ? WHERE id = ?",
                (json.dumps(err_payload, sort_keys=True), iso_utc, action_id),
            )
            conn.commit()
        return {"ok": False, "code": "adapter_failed", "action_id": action_id, "error": str(exc)}

    # Honest terminal status: Hands queue drops are 'dispatched' (not 'executed') until Hands confirms
    new_state = "dispatched" if action_doc["capability"] == "tasks_calendar" else "executed"
    undo_token = _new_id("un", f"{action_id}|draft") if action_doc["capability"] == "drafts" and action_doc["reversible"] else None
    updated_payload = {**(payload if isinstance(payload, dict) else {}), "_adapter_receipt": receipt}
    with _db(data) as conn:
        conn.execute(
            "UPDATE autonomy_actions SET state = ?, undo_token = COALESCE(undo_token, ?), "
            "payload = ?, updated_at = ? WHERE id = ?",
            (new_state, undo_token, json.dumps(updated_payload, sort_keys=True), iso_utc, action_id),
        )
        conn.commit()
    return {"ok": True, "action_id": action_id, "state": new_state, "undo_token": undo_token, "receipt": receipt}


def run_ready_actions(data: Path, *, now: datetime | None = None, fetcher=None) -> dict:
    """Execute ``staged`` actions whose individual capability is currently enabled."""
    if not (Path(data) / "ruby.db").exists():
        return {"ok": True, "executed": []}
    cfg = autonomy_mode.load(data)
    with _db(data) as conn:
        rows = conn.execute(
            "SELECT id, capability FROM autonomy_actions WHERE state = 'staged' ORDER BY created_at ASC"
        ).fetchall()
    ran = []
    for r in rows:
        if cfg.get(r["capability"]) == "off":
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
            # Filter out one-off ('once'), proposed, or ineligible bills BEFORE recording history or spike/renewal alerts
            due_rule = str(rec.get("due_rule") or "").strip().lower()
            eligible = rec.get("eligible", True) is not False and str(rec.get("status") or "").lower() != "proposed"
            if not eligible or due_rule == "once":
                continue
            payee = str(rec.get("payee") or rec.get("title") or "Bill")
            amt = rec.get("amount")
            prev = rec.get("prev_amount")
            # Real collectors/bills.py records do not emit prev_amount; compare against SQLite history
            if prev is None and isinstance(amt, (int, float)):
                with _db(data) as conn:
                    hrow = conn.execute(
                        "SELECT last_amount FROM opportunity_bill_history WHERE item_ref = ?", (ref,)
                    ).fetchone()
                    if hrow is not None:
                        prev = float(hrow["last_amount"])
                    conn.execute(
                        "INSERT INTO opportunity_bill_history (item_ref, last_amount, updated_at) VALUES (?, ?, ?) "
                        "ON CONFLICT(item_ref) DO UPDATE SET last_amount = excluded.last_amount, updated_at = excluded.updated_at",
                        (ref, float(amt), iso_utc),
                    )
                    conn.commit()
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
            is_recurring = bool(rec.get("recurring") or (due_rule and due_rule != "once"))
            if isinstance(due_raw, str) and not rec.get("autopay") and is_recurring:
                try:
                    due_d = date.fromisoformat(due_raw[:10])
                    days_left = (due_d - today).days
                    if 0 <= days_left <= 14:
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
