"""Regression cases derived from independent synthetic review."""
from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pytest

from ruby import controls, schedule, store
from ruby import hours as H
from ruby import planning_boundary, planning_dates, planning_drafts, planning_firewall, planning_gaps, planning_policy, planning_verify
from ruby.collectors import config as ccfg
from ruby.hands import authority

ET = ZoneInfo("America/New_York")


def et(*a):
    return datetime(*a, tzinfo=ET)


@pytest.fixture
def conn(tmp_path):
    schedule.set_shape(None)
    c = store.open_store(tmp_path)
    yield c
    c.close()


def _policy():
    return lambda t: NS(hours=H.legacy_hours(), v4=False, off_now=False, dnd_active=False,
                        interval=lambda band: controls.CHECKS["current"][band])


def _tick(conn, at, decision, reason):
    slot = schedule.slot_at(at)
    store.record_tick(conn, {"tick_id": f"t{at.timestamp()}{decision}", "started_at": store.iso(at),
                             "finished_at": store.iso(at), "local_date": at.date().isoformat(),
                             "slot_key": slot.key if slot else None, "decision": decision, "reason": reason,
                             "outcome": "held" if decision == "held" else "x", "coverage": None})


# ---- A broken config / firewall refusal is booked as an intentional HOLD, never as a gap -----------------
@pytest.mark.parametrize("reason", ["config_invalid", "firewall_store_policy_missing", "HOLD"])
def test_gaps_distinguishes_failures_from_owner_hold(conn, reason):
    pol = _policy()
    planning_gaps.scan(conn, et(2026, 12, 14, 8, 50), policy=pol)        # first scan: watermark only
    _tick(conn, et(2026, 12, 14, 9, 0), "ran_noop", "t")
    for hh, mm in ((9, 30), (10, 0), (10, 30), (11, 0), (11, 30), (12, 0), (12, 30), (13, 0), (13, 30)):
        _tick(conn, et(2026, 12, 14, hh, mm), "held", reason)
    planning_gaps.scan(conn, et(2026, 12, 14, 14, 0), policy=pol)
    rows = [dict(r) for r in conn.execute("SELECT status, cause FROM planning_gaps_slots")]
    held = [r for r in rows if r["status"] == "held"]
    if reason == 'HOLD':
        assert held and not planning_gaps.fault_line(conn, et(2026, 12, 14, 14, 0))
    else:
        assert not held and planning_gaps.fault_line(conn, et(2026, 12, 14, 14, 0))
        assert any(r['status'] == 'attempted' and r['cause'] == reason.split('_')[0] for r in rows)


def test_told_commitment_survives_when_linked_task_leaves_short_window(conn):
    now = et(2026, 12, 14, 9, 0)
    told = planning_dates.record(conn, ref="chat:club", owner="owner", kind="deadline", title="Club form",
                             due="2026-12-16", now=now)
    planning_dates.link(conn, told["key"], "todoist:123", now)
    rec = {"source": "todoist", "ref": "todoist:123", "due": "2026-12-16", "title": "Club form", "lane": "personal"}
    snap = {"records": [rec], "coverage": [{"source": "todoist", "ok": True, "n": 1}]}
    print(planning_policy.fresh_snapshot(conn, snap, now, ccfg=None))
    # next tick: task rescheduled to 2026-12-30 (outside Todoist's "next 3 days" server filter) -> simply absent
    snap2 = {"records": [], "coverage": [{"source": "todoist", "ok": True, "n": 0}]}
    print(planning_policy.fresh_snapshot(conn, snap2, et(2026, 12, 14, 9, 30), ccfg=None))
    it = planning_dates.get(conn, told["key"])
    print({k: it.get(k) for k in ("state", "close_reason", "due_date")})
    assert it['state'] == 'open'
    assert planning_dates.outlook(conn, et(2026, 12, 15, 7, 0))['lines']


def _ws(tmp_path, firewall=None):
    doc = {"schema": ccfg.SCHEMA, "mail": {"mail_home": str(tmp_path / "demo-mail"),
                                           "accounts_db": str(tmp_path / "demo-acc.db")}}
    if firewall is not None:
        doc["firewall"] = firewall
    (tmp_path / "collectors.json").write_text(json.dumps(doc))
    return doc


def test_provision_refuses_demo_mail_seam(tmp_path):
    _ws(tmp_path)
    ok, lines = planning_boundary.provision(tmp_path, et(2026, 12, 14, 9, 0), dry=True)
    print(ok, lines)
    assert ok is False


def test_demo_environment_blocks_live_and_hands(tmp_path):
    _ws(tmp_path, {"environment": "demo", "strict": True, "sources": {"mail": "demo"}})
    assert planning_boundary.live_refusal(tmp_path) == "firewall:non_production_environment"
    assert authority.workspace_live(tmp_path) == (False, "nonproduction_workspace")


# ---- Number words / signs pass the "no unsupported numbers" draft boundary ---------------------------
def test_draft_number_words_rejected():
    d = planning_drafts.Draft("probe", et(2026, 12, 14, 9, 0))
    with pytest.raises(planning_drafts.DraftError):
        d.line('Pay the twelve hundred dollar invoice by Friday')


def test_reconcile_recurring_timed_reschedule_lands():
    item = {"id": "1", "due_date": "2026-12-16", "seen": "fp-before"}
    landed = {"fp": "fp-after", "due": "2026-12-16T09:00:00", "due_has_time": True}
    assert planning_verify.classify("todoist.reschedule", item, landed) == "applied"
