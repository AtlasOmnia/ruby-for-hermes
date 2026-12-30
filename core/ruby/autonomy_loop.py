"""Scheduled runtime loop hooks for Phases 2–4 (wired into ``tick.py`` and ``dream.py``).

All hooks fail closed and do **nothing** when every opt-in setting is at its default (``off``).
Never raises out of a tick or dream cycle.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import (
    adaptive_goals,
    adaptive_goals_mode,
    autonomy_engine,
    autonomy_mode,
    research_mode,
    research_worker,
    store,
)


def _now(now: datetime | None = None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _enqueue_accepted_offers(data: Path, now: datetime) -> int:
    """Queue background research jobs for accepted ``goal_offers`` that have no research job yet."""
    db_path = Path(data) / "ruby.db"
    if not db_path.exists():
        return 0
    conn = store.open_store(Path(data))
    try:
        has_offers = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='goal_offers'"
        ).fetchone()
        if not has_offers:
            return 0
        conn.execute(research_worker.DDL)
        rows = conn.execute(
            "SELECT o.id FROM goal_offers o "
            "WHERE o.state IN ('accepted', 'brief_ready') "
            "AND NOT EXISTS (SELECT 1 FROM research_jobs j WHERE j.offer_id = o.id)"
        ).fetchall()
        offer_ids = [r["id"] for r in rows]
    finally:
        conn.close()

    queued = 0
    for oid in offer_ids:
        res = research_worker.enqueue_for_offer(Path(data), oid, now=now)
        if res.get("ok"):
            queued += 1
        elif res.get("code") in ("daily_cap_reached", "budget_exceeded", "research_off"):
            break
    return queued


def _expire_adaptive_exceptions(data: Path, now: datetime) -> int:
    """Sweep active temporary exceptions so expired ones cleanly return to base schedule."""
    db_path = Path(data) / "ruby.db"
    if not db_path.exists():
        return 0
    conn = store.open_store(Path(data))
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='goal_adaptations'"
        ).fetchone()
        if not has_table:
            return 0
        goal_ids = [r[0] for r in conn.execute(
            "SELECT DISTINCT goal_id FROM goal_adaptations WHERE state = 'active'"
        ).fetchall()]
    finally:
        conn.close()
    checked = 0
    for gid in goal_ids:
        adaptive_goals.active_exception(Path(data), int(gid), now=now)
        checked += 1
    return checked


def tick_step(
    data: Path,
    *,
    records: list[dict] | None = None,
    now: datetime | None = None,
    research_executor=None,
    browser_fetcher=None,
) -> dict:
    """Non-fatal post-tick hook: runs opted-in research jobs, opportunity scans, and ready adapters."""
    ts = _now(now)
    rmode = research_mode.load(data)
    amode = autonomy_mode.load(data)
    gmode = adaptive_goals_mode.load(data)

    if (rmode["mode"] == "off" and amode["opportunity_scans"] == "off" and gmode["mode"] == "off"
            and amode["drafts"] == "off" and amode["tasks_calendar"] == "off" and amode["browser_legwork"] == "off"):
        return {"ran": False}

    summary: dict = {"ran": True}
    if rmode["mode"] in ("offer_only", "auto_prepare"):
        queued = _enqueue_accepted_offers(Path(data), ts)
        ran = research_worker.run_pending(Path(data), executor=research_executor, now=ts)
        summary["research"] = {"newly_queued": queued, "ran_count": len(ran.get("ran") or [])}

    if amode["opportunity_scans"] == "on" and records:
        found = 0
        for cat in amode["scan_categories"]:
            r = autonomy_engine.scan_opportunities(Path(data), records, category=cat, now=ts)
            found += len(r.get("findings") or [])
        summary["opportunities"] = {"found": found, "categories": list(amode["scan_categories"])}

    if gmode["mode"] != "off":
        summary["adaptive_swept"] = _expire_adaptive_exceptions(Path(data), ts)

    if any(amode[c] != "off" for c in ("drafts", "tasks_calendar", "browser_legwork")):
        exec_res = autonomy_engine.run_ready_actions(Path(data), now=ts, fetcher=browser_fetcher)
        summary["actions_executed"] = sum(1 for r in (exec_res.get("executed") or []) if r.get("ok"))

    return summary


def dream_step(
    data: Path,
    *,
    records: list[dict] | None = None,
    now: datetime | None = None,
    research_executor=None,
) -> dict:
    """Non-fatal overnight dream hook: runs auto_prepare research, opportunity scans, and expiry sweep."""
    ts = _now(now)
    rmode = research_mode.load(data)
    amode = autonomy_mode.load(data)
    gmode = adaptive_goals_mode.load(data)

    if rmode["mode"] == "off" and amode["opportunity_scans"] == "off" and gmode["mode"] == "off":
        return {"ran": False}

    summary: dict = {"ran": True}
    if rmode["mode"] in ("offer_only", "auto_prepare"):
        queued = _enqueue_accepted_offers(Path(data), ts)
        ran = research_worker.run_pending(Path(data), executor=research_executor, now=ts)
        summary["research"] = {"newly_queued": queued, "ran_count": len(ran.get("ran") or [])}

    if amode["opportunity_scans"] == "on" and records:
        found = 0
        for cat in amode["scan_categories"]:
            r = autonomy_engine.scan_opportunities(Path(data), records, category=cat, now=ts)
            found += len(r.get("findings") or [])
        summary["opportunities"] = {"found": found}

    if gmode["mode"] != "off":
        summary["adaptive_swept"] = _expire_adaptive_exceptions(Path(data), ts)

    return summary
