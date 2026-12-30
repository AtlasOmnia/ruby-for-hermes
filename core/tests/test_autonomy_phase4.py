"""Phase 4 tests: opt-in scoped execution tiers, hard risk review, undo ledger, and opportunity scanners."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
import pytest

from ruby import autonomy_engine, autonomy_mode
import rubyctl

NOW = datetime(2026, 12, 30, 14, 0, tzinfo=timezone.utc)


def test_autonomy_mode_defaults_and_fail_closed(tmp_path):
    assert autonomy_mode.load(tmp_path) == {
        "drafts": "off", "tasks_calendar": "off", "browser_legwork": "off",
        "opportunity_scans": "off", "scan_categories": ["bills_renewals"],
        "require_risk_review": "on",
    }
    assert autonomy_mode.save(tmp_path, "drafts", "auto_draft")["drafts"] == "auto_draft"
    assert autonomy_mode.save(tmp_path, "tasks_calendar", "act_with_undo")["tasks_calendar"] == "act_with_undo"
    assert autonomy_mode.save(tmp_path, "browser_legwork", "read_only")["browser_legwork"] == "read_only"
    assert autonomy_mode.save(tmp_path, "opportunity_scans", "on")["opportunity_scans"] == "on"
    assert autonomy_mode.save(tmp_path, "scan_categories", ["bills_renewals", "price_watch"])["scan_categories"] == [
        "bills_renewals", "price_watch"
    ]

    with pytest.raises(ValueError):
        autonomy_mode.save(tmp_path, "drafts", "auto_send")
    with pytest.raises(ValueError):
        autonomy_mode.save(tmp_path, "scan_categories", ["passwords"])

    # Corrupt / symlink fails closed to all-off defaults
    p = autonomy_mode.path(tmp_path)
    p.write_text("{corrupt", encoding="utf-8")
    assert autonomy_mode.load(tmp_path)["drafts"] == "off"

    target = tmp_path / "other.json"
    target.write_text(json.dumps({"schema": autonomy_mode.SCHEMA, "drafts": "auto_draft"}))
    p.unlink()
    os.symlink(target, p)
    assert autonomy_mode.load(tmp_path)["drafts"] == "off"


def test_scoped_execution_gates_and_hard_safety_blocks(tmp_path):
    # Off by default -> refused
    r = autonomy_engine.stage_action(
        tmp_path, capability="drafts", operation="email.draft",
        target_summary="Draft renewal question to ISP", payload={"to": "support@isp.example"}, now=NOW,
    )
    assert r == {"ok": False, "code": "capability_off"}

    autonomy_mode.save(tmp_path, "drafts", "auto_draft")
    autonomy_mode.save(tmp_path, "tasks_calendar", "act_with_undo")
    autonomy_mode.save(tmp_path, "browser_legwork", "read_only")

    # Hard blocks STILL apply even when capabilities are enabled!
    for cap, op, lane, summary, payload in [
        ("drafts", "email.send", "personal", "Send email automatically", {}),
        ("drafts", "email.draft", "work", "Draft work reply", {}),
        ("drafts", "email.draft", "personal", "Draft with secret sk-proj-1234567890abcdefghijklmnop1234567890", {}),
        ("tasks_calendar", "payment.pay", "personal", "Pay water bill", {}),
        ("browser_legwork", "browser.click", "personal", "Click submit on checkout", {}),
    ]:
        blocked = autonomy_engine.stage_action(
            tmp_path, capability=cap, operation=op, lane=lane,
            target_summary=summary, payload=payload, now=NOW,
        )
        assert blocked["ok"] is False and blocked["code"] == "risk_blocked"

    # Reversible auto_draft stages honestly as 'staged', executes via adapter, and can be undone
    ok = autonomy_engine.stage_action(
        tmp_path, capability="drafts", operation="email.draft",
        target_summary="Draft ISP rate inquiry", payload={"subject": "Rate review"}, reversible=True, now=NOW,
    )
    assert ok["ok"] is True and ok["state"] == "staged"
    ex = autonomy_engine.execute_action(tmp_path, ok["action_id"], now=NOW)
    assert ex["ok"] is True and ex["state"] == "executed" and ex["undo_token"]
    undone = autonomy_engine.undo_action(tmp_path, ok["action_id"], now=NOW)
    assert undone["ok"] is True and undone["state"] == "undone"

    # Irreversible action escalates to awaiting_approval even in act_with_undo, and can be explicitly approved
    irrev = autonomy_engine.stage_action(
        tmp_path, capability="tasks_calendar", operation="calendar.delete",
        target_summary="Delete old dentist placeholder", reversible=False, now=NOW,
    )
    assert irrev["ok"] is True and irrev["state"] == "awaiting_approval"
    approved = autonomy_engine.approve_action(tmp_path, irrev["action_id"], now=NOW)
    assert approved["ok"] is True and approved["state"] == "staged"

    # Separate model risk reviewer can escalate a benign-looking action to awaiting_approval
    escalated = autonomy_engine.stage_action(
        tmp_path, capability="tasks_calendar", operation="todoist.move",
        target_summary="Move tax filing task", reversible=True,
        risk_reviewer=lambda a: {"verdict": "require_approval", "reasons": ["tax_deadline"]}, now=NOW,
    )
    assert escalated["ok"] is True and escalated["state"] == "awaiting_approval"


def test_opportunity_scanner_finds_spikes_and_suppresses_noise_and_work(tmp_path):
    records = [
        {"ref": "bill:1", "source": "bills", "lane": "personal", "payee": "Fiber Internet",
         "amount": 95.0, "prev_amount": 75.0, "autopay": True},
        {"ref": "bill:2", "source": "bills", "lane": "personal", "payee": "Cloud Storage",
         "amount": 10.0, "prev_amount": 10.0, "autopay": True},  # unchanged -> noise suppressed
        {"ref": "bill:3", "source": "bills", "lane": "personal", "payee": "Gym Membership",
         "amount": 60.0, "next_due": "2027-01-05", "autopay": False, "recurring": True},
        {"ref": "bill:4", "source": "bills", "lane": "work", "payee": "Corp AWS",
         "amount": 5000.0, "prev_amount": 1000.0},  # work lane -> never scanned
    ]

    # Off by default -> refused
    assert autonomy_engine.scan_opportunities(tmp_path, records, category="bills_renewals", now=NOW)["code"] == "scans_off"

    autonomy_mode.save(tmp_path, "opportunity_scans", "on")
    res = autonomy_engine.scan_opportunities(tmp_path, records, category="bills_renewals", now=NOW)
    assert res["ok"] is True
    refs = {f["item_ref"] for f in res["findings"]}
    assert refs == {"bill:1", "bill:3"}  # spike + upcoming renewal found; unchanged & work excluded!
    assert len(autonomy_engine.list_opportunities(tmp_path)) == 2


def test_rubyctl_autonomy_cli(tmp_path, capsys):
    assert rubyctl.autonomy_cmd(["--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["autonomy"]["drafts"] == "off"

    assert rubyctl.autonomy_cmd(["drafts", "auto_draft", "--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["autonomy"]["drafts"] == "auto_draft"

    assert rubyctl.autonomy_cmd(["scans", "on", "--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["autonomy"]["opportunity_scans"] == "on"

    assert rubyctl.autonomy_cmd(["drafts", "auto_send", "--data-dir", str(tmp_path), "--json"]) == 2
