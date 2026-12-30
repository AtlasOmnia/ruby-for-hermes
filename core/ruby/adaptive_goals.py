"""Adaptive goals & temporary routine exceptions (Phase 3).

Off by default unless ``workspace/controls/adaptive_goals.json`` sets ``mode`` to ``suggest`` or
``auto_adjust_temp`` (:mod:`ruby.adaptive_goals_mode`).

Core guarantees enforced in code:
- Base routines are NEVER permanently overwritten: every adaptation is a bounded temporary exception with an
  explicit ``expires_on`` date capped at ``max_exception_days`` (1..14 days).
- Once ``local_today > expires_on``, :func:`active_exception` automatically expires the exception and returns
  ``None``, restoring the base routine without manual cleanup.
- Every active exception is immediately reversible via :func:`revert`.
- Optional ``spawn_goal_prep`` only runs when ``spawn_prep_work == "on"`` AND delegates through Phase 2's
  :mod:`ruby.research_worker` (preserving read-only screening, source allowlists, and daily caps).
"""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import adaptive_goals_mode, research_worker, store
from .schedule import to_local, to_utc

TABLE = "goal_adaptations"
STATES = ("proposed", "active", "expired", "reverted", "declined")

DDL = """CREATE TABLE IF NOT EXISTS goal_adaptations (
    id TEXT PRIMARY KEY,
    goal_id INTEGER NOT NULL,
    goal_title TEXT NOT NULL,
    base_cadence TEXT NOT NULL,
    temp_cadence TEXT NOT NULL,
    restart_step TEXT,
    reason TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('proposed','active','expired','reverted','declined')),
    starts_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)"""


def _now(now: datetime | None = None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _new_id(seed: str) -> str:
    return "ga" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]


@contextmanager
def _db(data: Path):
    conn = store.open_store(Path(data))
    try:
        conn.execute(DDL)
        conn.commit()
        yield conn
    finally:
        conn.close()


def _overload_reason(signals: dict) -> str | None:
    if not isinstance(signals, dict):
        return None
    if signals.get("user_overwhelmed") is True:
        return "user_overwhelmed"
    if int(signals.get("missed_count") or 0) >= 2:
        return "repeated_misses"
    if int(signals.get("deferrals") or 0) >= 3:
        return "repeated_deferrals"
    if signals.get("work_load") == "high" and int(signals.get("missed_count") or 0) >= 1:
        return "high_workload_slip"
    return None


def _lighter_cadence(base_cadence: str, reason: str) -> str:
    low = (base_cadence or "").strip().lower()
    if reason == "user_overwhelmed":
        return "light_check_once"
    if "daily" in low:
        return "every_other_day"
    if "weekday" in low:
        return "twice_this_week"
    return "light_version"


def evaluate_overload(
    data: Path,
    *,
    goal_id: int,
    goal_title: str,
    base_cadence: str,
    signals: dict,
    requested_days: int = 5,
    now: datetime | None = None,
) -> dict:
    """Evaluate overload/slippage signals for a goal and propose or apply a bounded temporary exception."""
    cfg = adaptive_goals_mode.load(data)
    if cfg["mode"] == "off":
        return {"ok": False, "code": "adaptive_goals_off"}

    reason = _overload_reason(signals)
    if reason is None:
        return {"ok": True, "action": "none", "reason": "no_overload_signal"}

    ts = _now(now)
    today = to_local(ts).date()
    days = max(1, min(int(requested_days), int(cfg["max_exception_days"])))
    expires = today + timedelta(days=max(0, days - 1))  # inclusive span of exactly `days` local dates
    temp_cadence = _lighter_cadence(base_cadence, reason)
    restart_step = (
        f"One 5-minute restart step on '{goal_title}' before returning to {base_cadence} after {expires.isoformat()}."
        if cfg["allow_difficulty_step_down"] == "on"
        else None
    )
    state = "active" if cfg["mode"] == "auto_adjust_temp" else "proposed"
    iso_utc = to_utc(ts).isoformat()

    with _db(data) as conn:
        # Dedupe: if this goal already has an open proposed/active exception, return it cleanly
        existing = conn.execute(
            "SELECT * FROM goal_adaptations WHERE goal_id = ? AND state IN ('proposed','active') "
            "ORDER BY created_at DESC LIMIT 1",
            (int(goal_id),),
        ).fetchone()
        if existing is not None and date.fromisoformat(existing["expires_on"]) >= today:
            return {
                "ok": True, "action": "existing_temp_exception", "adaptation_id": existing["id"],
                "state": existing["state"], "base_cadence": existing["base_cadence"],
                "temp_cadence": existing["temp_cadence"], "restart_step": existing["restart_step"],
                "starts_on": existing["starts_on"], "expires_on": existing["expires_on"],
                "reason": existing["reason"],
            }
        aid = _new_id(f"{iso_utc}|{goal_id}|{reason}|{expires.isoformat()}")
        conn.execute(
            "INSERT INTO goal_adaptations (id, goal_id, goal_title, base_cadence, temp_cadence, restart_step, "
            "reason, state, starts_on, expires_on, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (aid, int(goal_id), str(goal_title)[:120], str(base_cadence)[:60], temp_cadence, restart_step,
             reason, state, today.isoformat(), expires.isoformat(), iso_utc, iso_utc),
        )
        conn.commit()
    return {
        "ok": True,
        "action": "applied_temp_exception" if state == "active" else "proposed_temp_exception",
        "adaptation_id": aid,
        "state": state,
        "base_cadence": base_cadence,
        "temp_cadence": temp_cadence,
        "restart_step": restart_step,
        "starts_on": today.isoformat(),
        "expires_on": expires.isoformat(),
        "reason": reason,
    }


def active_exception(data: Path, goal_id: int, *, now: datetime | None = None) -> dict | None:
    """Return the active temporary exception for ``goal_id``, automatically expiring past-end exceptions."""
    if not (Path(data) / "ruby.db").exists():
        return None
    ts = _now(now)
    today = to_local(ts).date()
    iso_utc = to_utc(ts).isoformat()
    with _db(data) as conn:
        rows = conn.execute(
            "SELECT * FROM goal_adaptations WHERE goal_id = ? AND state = 'active' ORDER BY created_at DESC",
            (int(goal_id),),
        ).fetchall()
        active = None
        for r in rows:
            exp = date.fromisoformat(r["expires_on"])
            if today > exp:
                conn.execute(
                    "UPDATE goal_adaptations SET state = 'expired', updated_at = ? WHERE id = ?",
                    (iso_utc, r["id"]),
                )
            elif active is None:
                active = dict(r)
        conn.commit()
    return active


def active_exceptions_summary(data: Path, *, now: datetime | None = None) -> list[dict]:
    """Return all currently active (non-expired) temporary goal exceptions for prompt/scheduler use."""
    if not (Path(data) / "ruby.db").exists():
        return []
    with _db(data) as conn:
        gids = [r[0] for r in conn.execute(
            "SELECT DISTINCT goal_id FROM goal_adaptations WHERE state = 'active'"
        ).fetchall()]
    out = []
    for gid in gids:
        ex = active_exception(Path(data), int(gid), now=now)
        if ex is not None:
            out.append(ex)
    return out


def _transition(data: Path, adaptation_id: str, *, allowed_from: tuple[str, ...], target: str,
                now: datetime | None = None) -> dict:
    ts = _now(now)
    iso_utc = to_utc(ts).isoformat()
    with _db(data) as conn:
        row = conn.execute("SELECT state FROM goal_adaptations WHERE id = ?", (adaptation_id,)).fetchone()
        if row is None:
            return {"ok": False, "code": "not_found"}
        if row["state"] not in allowed_from:
            return {"ok": False, "code": f"invalid_state:{row['state']}"}
        conn.execute(
            "UPDATE goal_adaptations SET state = ?, updated_at = ? WHERE id = ?",
            (target, iso_utc, adaptation_id),
        )
        conn.commit()
    return {"ok": True, "adaptation_id": adaptation_id, "state": target}


def approve(data: Path, adaptation_id: str, *, now: datetime | None = None) -> dict:
    ts = _now(now)
    today = to_local(ts).date()
    with _db(data) as conn:
        row = conn.execute("SELECT state, expires_on FROM goal_adaptations WHERE id = ?", (adaptation_id,)).fetchone()
        if row is not None and row["state"] == "proposed" and date.fromisoformat(row["expires_on"]) < today:
            conn.execute("UPDATE goal_adaptations SET state = 'expired', updated_at = ? WHERE id = ?",
                         (to_utc(ts).isoformat(), adaptation_id))
            conn.commit()
            return {"ok": False, "code": "proposal_expired"}
    return _transition(data, adaptation_id, allowed_from=("proposed",), target="active", now=now)


def decline(data: Path, adaptation_id: str, *, now: datetime | None = None) -> dict:
    return _transition(data, adaptation_id, allowed_from=("proposed",), target="declined", now=now)


def revert(data: Path, adaptation_id: str, *, now: datetime | None = None) -> dict:
    return _transition(data, adaptation_id, allowed_from=("active",), target="reverted", now=now)


def list_adaptations(data: Path, *, limit: int = 20) -> list[dict]:
    if not (Path(data) / "ruby.db").exists():
        return []
    with _db(data) as conn:
        rows = conn.execute(
            "SELECT * FROM goal_adaptations ORDER BY created_at DESC LIMIT ?",
            (max(1, min(100, int(limit))),),
        ).fetchall()
    return [dict(r) for r in rows]


def spawn_goal_prep(
    data: Path,
    *,
    goal_id: int,
    topic: str,
    columns: list[str] | None = None,
    now: datetime | None = None,
) -> dict:
    """Queue read-only Phase 2 research prep for an active goal when both adaptive prep and research are on."""
    cfg = adaptive_goals_mode.load(data)
    if cfg["mode"] == "off":
        return {"ok": False, "code": "adaptive_goals_off"}
    if cfg["spawn_prep_work"] != "on":
        return {"ok": False, "code": "spawn_prep_off"}
    return research_worker.enqueue(data, topic=topic, columns=columns, goal_id=goal_id, now=now)


_OVERLOAD_REPLY_RE = __import__("re").compile(
    r"\b(?:overwhelmed|swamped|buried|burnt\s*out|burned\s*out|too\s+much\s+going\s+on|"
    r"work\s+has\s+been\s+(?:crazy|insane|brutal|heavy|overwhelming)|falling\s+behind|"
    r"need\s+a\s+lighter\s+week|crazy\s+week)\b",
    __import__("re").I,
)


def detect_overload_text(text: str) -> dict | None:
    """Detect natural-language overload cues in an inbound user reply."""
    if not isinstance(text, str) or not text.strip():
        return None
    if _OVERLOAD_REPLY_RE.search(text):
        return {"user_overwhelmed": True, "work_load": "high"}
    return None


def on_user_reply(data: Path, text: str, *, now: datetime | None = None) -> dict | None:
    """Inbound reply hook: when adaptive goals are opted in and the user signals overload, adapt active goals."""
    cfg = adaptive_goals_mode.load(data)
    if cfg["mode"] == "off":
        return None
    signals = detect_overload_text(text)
    if signals is None:
        return None

    ts = _now(now)
    goals_list: list[tuple[int, str, str]] = []
    if (Path(data) / "ruby.db").exists():
        with _db(data) as conn:
            has_goals = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='goals'"
            ).fetchone()
            if has_goals:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(goals)").fetchall()}
                title_col = "title" if "title" in cols else ("name" if "name" in cols else None)
                state_filter = "WHERE status = 'active'" if "status" in cols else (
                    "WHERE state = 'active'" if "state" in cols else ""
                )
                if title_col:
                    for r in conn.execute(f"SELECT id, {title_col} FROM goals {state_filter} LIMIT 5").fetchall():
                        goals_list.append((int(r[0]), str(r[1]), "daily"))
    if not goals_list:
        goals_list = [(0, "Active routine", "daily")]

    results = []
    for gid, title, cadence in goals_list:
        res = evaluate_overload(
            Path(data), goal_id=gid, goal_title=title, base_cadence=cadence,
            signals=signals, requested_days=min(5, cfg["max_exception_days"]), now=ts,
        )
        if res.get("ok") and res.get("adaptation_id"):
            results.append(res)
    if not results:
        return None
    return {"target": "adaptive_goals", "mode": cfg["mode"], "adaptations": results}
