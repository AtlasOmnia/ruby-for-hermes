"""Verified-channel preview -> confirm chat commands for Ruby settings and goals.

Only messages from the verified owner on a bound communication channel (Telegram, iMessage, Nous iOS app,
Discord DM, etc.) may prepare or confirm changes. Every mutating command goes through a 2-step flow:
1. ``set <section> <key> <value>`` or ``add goal <title>`` -> validates inputs strictly and stores a short-lived
   preview (10-minute TTL) bound to ``(channel, sender_id)`` in ``chat_control_previews``.
2. ``confirm [id]`` (or ``cancel [id]``) -> applies the exact previewed change atomically via Ruby's own
   fail-closed settings modules or canonical ``ruby.goals`` service (respecting ``goals.load_switch``).

Ordinary messages (such as ``Set a reminder to call mom`` or bare ``confirm`` with nothing pending) return
``None`` so they pass through cleanly to the normal chat turn.
"""
from __future__ import annotations

import hashlib
import json
import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import (
    adaptive_goals_mode,
    autonomy_mode,
    checkin_mode,
    goals as ruby_goals,
    research_mode,
    secrets,
    store,
    triage_mode,
)
from .schedule import current_zone, to_utc

PREVIEW_DDL = """CREATE TABLE IF NOT EXISTS chat_control_previews (
    id TEXT PRIMARY KEY,
    channel TEXT NOT NULL,
    sender_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    section TEXT NOT NULL,
    key TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT NOT NULL,
    summary TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending','applied','cancelled','expired')),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    resolved_at TEXT
)"""

TTL_MINUTES = 10

_SECTIONS = {
    "checkins": checkin_mode,
    "checkin": checkin_mode,
    "research": research_mode,
    "adaptive_goals": adaptive_goals_mode,
    "adaptive-goals": adaptive_goals_mode,
    "autonomy": autonomy_mode,
    "triage": triage_mode,
}

_SET_RE = re.compile(r"^(?:ruby\s+)?set\s+([a-z0-9_-]+)\s+([a-z0-9_-]+)\s+(.+?)\s*$", re.I)
_ADD_GOAL_RE = re.compile(r"^(?:ruby\s+)?(?:add|create|new)\s+goal\s+(.+?)\s*$", re.I)
_DEL_GOAL_RE = re.compile(r"^(?:ruby\s+)?(?:remove|delete)\s+goal\s+(\d+)\s*$", re.I)
_LIST_GOALS_RE = re.compile(r"^(?:ruby\s+)?(?:list|show)\s+goals\s*$", re.I)
_CONFIRM_RE = re.compile(r"^confirm(?:\s+(cc_[a-f0-9]{8,16}))?\s*$", re.I)
_CANCEL_RE = re.compile(r"^cancel(?:\s+(cc_[a-f0-9]{8,16}))?\s*$", re.I)


def _now(now: datetime | None = None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _new_id(seed: str) -> str:
    return "cc_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:10]


@contextmanager
def _db(data: Path):
    conn = store.open_store(Path(data))
    try:
        conn.execute(PREVIEW_DDL)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(chat_control_previews)").fetchall()}
        if "sender_id" not in cols:
            conn.execute("ALTER TABLE chat_control_previews ADD COLUMN sender_id TEXT NOT NULL DEFAULT ''")
        conn.executescript(ruby_goals.DDL)
        conn.commit()
        yield conn
    finally:
        conn.close()


def _coerce_value(mod, key: str, raw: str):
    raw = raw.strip()
    if key in ("max_chars", "daily_runs", "max_exception_days"):
        return int(raw)
    if key in ("max_budget_usd", "threshold"):
        return float(raw)
    if key in ("sources", "scan_categories"):
        return [s.strip() for s in raw.split(",") if s.strip()]
    return raw


def _apply_preview(data: Path, row: dict, ts: datetime) -> str:
    kind = row["kind"]
    val = json.loads(row["new_value"])
    if kind == "setting":
        mod = _SECTIONS[row["section"]]
        mod.save(data, row["key"], val)
        return f"Applied: {row['section']}.{row['key']} = {val}"
    if kind in ("goal_add", "goal_remove"):
        if ruby_goals.load_switch(Path(data)) != "on":
            raise ValueError("goals_off")
        with _db(data) as conn:
            ctx = ruby_goals.Ctx(conn=conn, data=Path(data), now=ts, actor="chat", writable=True, tz=current_zone())
            if kind == "goal_add":
                created = ruby_goals.create(ctx, title=str(val), category="other", lane="personal", provenance="told")
                gid = created["goal"]["id"]
                return f"Goal added (#{gid}): {created['goal']['title']}"
            deleted = ruby_goals.delete(ctx, str(int(val)), provenance="told")
            return str(deleted.get("line") or f"Goal #{val} removed.")
    raise ValueError(f"unknown_preview_kind:{kind}")


def handle_message(
    data: Path,
    text: str,
    *,
    verified_owner: bool,
    channel: str = "home",
    sender_id: str | None = None,
    now: datetime | None = None,
) -> dict | None:
    """Parse and handle verified-owner preview/confirm chat commands. Returns ``None`` for ordinary messages."""
    if not isinstance(text, str) or not text.strip():
        return None
    s = text.strip()
    m_set = _SET_RE.match(s)
    m_add = _ADD_GOAL_RE.match(s)
    m_del = _DEL_GOAL_RE.match(s)
    m_list = _LIST_GOALS_RE.match(s)
    m_conf = _CONFIRM_RE.match(s)
    m_canc = _CANCEL_RE.match(s)

    # Ordinary messages like "Set a reminder to call mom" or "Set research aside for this week" pass through untouched
    if m_set:
        sec_chk = m_set.group(1).lower()
        key_chk = m_set.group(2).lower().replace("-", "_")
        if sec_chk not in _SECTIONS or key_chk not in _SECTIONS[sec_chk].KEYS:
            m_set = None
    if not any((m_set, m_add, m_del, m_list, m_conf, m_canc)):
        return None

    if not verified_owner:
        return {"ok": False, "action": "refused", "code": "unverified_sender",
                "reply": "Only the verified owner on a bound channel can change Ruby settings or goals."}

    ts = _now(now)
    iso_now = to_utc(ts).isoformat()
    sid = str(sender_id or "")

    if m_list:
        with _db(data) as conn:
            rows = conn.execute("SELECT id, title FROM goals WHERE status = 'active' ORDER BY id ASC").fetchall()
        if not rows:
            return {"ok": True, "action": "list_goals", "goals": [], "reply": "No active goals."}
        lines = [f"#{r['id']}: {r['title']}" for r in rows]
        return {"ok": True, "action": "list_goals", "goals": [dict(r) for r in rows], "reply": "Goals: " + "; ".join(lines)}

    if m_conf or m_canc:
        target_id = (m_conf or m_canc).group(1)
        is_confirm = m_conf is not None
        with _db(data) as conn:
            if target_id:
                row = conn.execute(
                    "SELECT * FROM chat_control_previews WHERE id = ? AND channel = ? AND sender_id = ?",
                    (target_id.lower(), channel, sid),
                ).fetchone()
            else:
                pending = conn.execute(
                    "SELECT * FROM chat_control_previews WHERE state = 'pending' AND channel = ? AND sender_id = ? "
                    "ORDER BY created_at DESC LIMIT 2",
                    (channel, sid),
                ).fetchall()
                if len(pending) == 0:
                    # Bare "confirm" / "cancel" with nothing pending passes through to normal chat
                    return None
                if len(pending) > 1:
                    ids = ", ".join(r["id"] for r in pending)
                    return {"ok": False, "action": "refused", "code": "ambiguous_preview",
                            "reply": f"Multiple pending changes ({ids}). Reply 'confirm <id>'."}
                row = pending[0]
            if row is None:
                return {"ok": False, "action": "refused", "code": "preview_not_found",
                        "reply": "That change preview was not found."}
            if row["state"] != "pending":
                return {"ok": False, "action": "refused", "code": f"preview_{row['state']}",
                        "reply": f"That change is already {row['state']}."}
            if datetime.fromisoformat(row["expires_at"]) <= to_utc(ts):
                conn.execute("UPDATE chat_control_previews SET state = 'expired', resolved_at = ? WHERE id = ?",
                             (iso_now, row["id"]))
                conn.commit()
                return {"ok": False, "action": "refused", "code": "preview_expired",
                        "reply": "That change preview expired. Send the command again to create a fresh preview."}
            if not is_confirm:
                conn.execute("UPDATE chat_control_previews SET state = 'cancelled', resolved_at = ? WHERE id = ?",
                             (iso_now, row["id"]))
                conn.commit()
                return {"ok": True, "action": "cancelled", "preview_id": row["id"],
                        "reply": f"Cancelled {row['id']}: {row['summary']}"}
            # Claim single-use atomically before applying
            cur = conn.execute(
                "UPDATE chat_control_previews SET state = 'applied', resolved_at = ? "
                "WHERE id = ? AND state = 'pending'",
                (iso_now, row["id"]),
            )
            if cur.rowcount != 1:
                return {"ok": False, "action": "refused", "code": "preview_already_resolved",
                        "reply": "That change preview was already handled."}
            conn.commit()
            row_dict = dict(row)

        try:
            applied_msg = _apply_preview(Path(data), row_dict, ts)
        except Exception as exc:  # noqa: BLE001
            # Failed apply must not remain marked 'applied'
            with _db(data) as conn:
                conn.execute("UPDATE chat_control_previews SET state = 'cancelled', resolved_at = ? WHERE id = ?",
                             (iso_now, row_dict["id"]))
                conn.commit()
            code = getattr(exc, "code", None) or str(exc)
            return {"ok": False, "action": "refused", "code": str(code), "reply": f"Could not apply: {code}"}
        return {"ok": True, "action": "applied", "preview_id": row_dict["id"], "reply": applied_msg}

    # Prepare a new preview (never mutates until confirmed!)
    if m_set:
        sec_raw, key_raw, val_raw = m_set.group(1).lower(), m_set.group(2).lower().replace("-", "_"), m_set.group(3)
        mod = _SECTIONS[sec_raw]
        try:
            coerced = _coerce_value(mod, key_raw, val_raw)
        except ValueError:
            return {"ok": False, "action": "refused", "code": "invalid_value",
                    "reply": f"Invalid value '{val_raw}' for {sec_raw}.{key_raw}."}
        if not mod.valid(key_raw, coerced):
            return {"ok": False, "action": "refused", "code": "invalid_value",
                    "reply": f"Value '{val_raw}' is not allowed for {sec_raw}.{key_raw}."}
        old_val = mod.load(data).get(key_raw)
        kind, section, key = "setting", sec_raw, key_raw
        summary = f"Set {sec_raw}.{key_raw}: {old_val} -> {coerced}"
        new_val = coerced
    elif m_add:
        if ruby_goals.load_switch(Path(data)) != "on":
            return {"ok": False, "action": "refused", "code": "goals_off",
                    "reply": "Goals are turned off. Enable goals first before adding one from chat."}
        title = m_add.group(1).strip()
        if not title or len(title) > 120 or secrets.contains(title):
            return {"ok": False, "action": "refused", "code": "invalid_goal",
                    "reply": "Goal title must be 1–120 characters and contain no secrets."}
        kind, section, key, old_val, new_val = "goal_add", "goals", "add", None, title
        summary = f"Add goal: {title}"
    else:
        if ruby_goals.load_switch(Path(data)) != "on":
            return {"ok": False, "action": "refused", "code": "goals_off",
                    "reply": "Goals are turned off. Enable goals first before removing one from chat."}
        gid = int(m_del.group(1))
        kind, section, key, old_val, new_val = "goal_remove", "goals", "remove", None, gid
        summary = f"Remove goal #{gid}"

    pid = _new_id(f"{iso_now}|{channel}|{sid}|{kind}|{section}|{key}|{new_val}")
    exp = to_utc(ts + timedelta(minutes=TTL_MINUTES)).isoformat()
    with _db(data) as conn:
        conn.execute(
            "INSERT INTO chat_control_previews (id, channel, sender_id, kind, section, key, old_value, new_value, "
            "summary, state, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
            (pid, channel, sid, kind, section, key, json.dumps(old_val), json.dumps(new_val), summary, iso_now, exp),
        )
        conn.commit()
    return {
        "ok": True,
        "action": "preview",
        "preview_id": pid,
        "summary": summary,
        "expires_at": exp,
        "reply": f"Preview [{pid}]: {summary}. Reply 'confirm {pid}' within {TTL_MINUTES}m to apply, or 'cancel {pid}'.",
    }
