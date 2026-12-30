"""Phase 2 tests: opt-in autonomous background research settings, worker, safety gates, and goal_offers integration."""
from __future__ import annotations

import csv
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import pytest

from ruby import goal_offers, research_mode, research_worker, store
import rubyctl

NOW = datetime(2026, 12, 30, 14, 0, tzinfo=timezone.utc)


def test_research_mode_defaults_and_fail_closed(tmp_path):
    assert research_mode.load(tmp_path) == {
        "mode": "off", "sources": ["web"], "daily_runs": 3, "max_budget_usd": 1.0, "auto_deliver": "off"
    }
    assert research_mode.save(tmp_path, "mode", "offer_only")["mode"] == "offer_only"
    assert research_mode.save(tmp_path, "sources", ["web", "local_docs"])["sources"] == ["web", "local_docs"]
    assert research_mode.save(tmp_path, "daily_runs", 5)["daily_runs"] == 5
    assert research_mode.save(tmp_path, "max_budget_usd", 2.5)["max_budget_usd"] == 2.5
    assert research_mode.save(tmp_path, "auto_deliver", "on")["auto_deliver"] == "on"

    # Reject invalid keys/values
    with pytest.raises(ValueError):
        research_mode.save(tmp_path, "mode", "god_mode")
    with pytest.raises(ValueError):
        research_mode.save(tmp_path, "sources", [])
    with pytest.raises(ValueError):
        research_mode.save(tmp_path, "sources", ["shell"])
    with pytest.raises(ValueError):
        research_mode.save(tmp_path, "daily_runs", 50)
    with pytest.raises(ValueError):
        research_mode.save(tmp_path, "max_budget_usd", 99.0)

    # Corrupt / symlink fails closed to mode="off"
    p = research_mode.path(tmp_path)
    p.write_text("not-json", encoding="utf-8")
    assert research_mode.load(tmp_path)["mode"] == "off"

    target = tmp_path / "other.json"
    target.write_text(json.dumps({"schema": research_mode.SCHEMA, "mode": "auto_prepare"}))
    p.unlink()
    os.symlink(target, p)
    assert research_mode.load(tmp_path)["mode"] == "off"


def test_worker_refuses_when_off_and_screens_unsafe_topics(tmp_path):
    # Off by default -> refuses enqueue
    r = research_worker.enqueue(tmp_path, topic="Compare local HVAC contractors", now=NOW)
    assert r == {"ok": False, "code": "research_off"}

    research_mode.save(tmp_path, "mode", "offer_only")

    # External actions & secrets are blocked in code
    for bad_topic in (
        "Email the top five contractors and book an appointment",
        "Buy the cheapest flight to Austin",
        "Sign in to my bank account and download statements",
        "Post this ad on Facebook Marketplace",
        "Check API key sk-proj-1234567890abcdefghijklmnop1234567890",
    ):
        res = research_worker.enqueue(tmp_path, topic=bad_topic, now=NOW)
        assert res["ok"] is False and res["code"] in ("forbidden_action", "contains_secret")

    # Disallowed source blocked
    res = research_worker.enqueue(tmp_path, topic="Compare lawn care quotes", sources=["mail"], now=NOW)
    assert res == {"ok": False, "code": "source_not_allowed"}


def test_worker_executes_deliverables_and_updates_goal_offer(tmp_path):
    research_mode.save(tmp_path, "mode", "offer_only")
    research_mode.save(tmp_path, "daily_runs", 2)
    research_mode.save(tmp_path, "max_budget_usd", 1.0)

    # Seed an accepted goal_offers row to verify automatic transition to result_in (no manual copy-paste!)
    conn = store.open_store(tmp_path)
    conn.execute(goal_offers.DDL)
    offer_id = "of112233445566"
    conn.execute(
        "INSERT INTO goal_offers (id, goal_id, record_sha, state, goal_title, task, returns, columns, needs, "
        "created_at, state_at) VALUES (?, 1, 'abc', 'accepted', 'Grow business', "
        "'Compile 5 local commercial prospects with website and service fit', 'table', ?, '[]', ?, ?)",
        (offer_id, json.dumps(["Company", "Fit", "Website"]), NOW.isoformat(), NOW.isoformat()),
    )
    conn.commit()
    conn.close()

    q = research_worker.enqueue_for_offer(tmp_path, offer_id, now=NOW)
    assert q["ok"] is True

    def fake_executor(job, sources):
        assert sources == ["web"]
        return {
            "summary": "Found 2 verified commercial prospects.",
            "rows": [
                {"Company": "Acme Logistics", "Fit": "High", "Website": "https://acme.example"},
                # Formula-injection attempt in cell must be neutralized
                {"Company": "=CMD|'/C calc'!A0", "Fit": "Medium", "Website": "https://beta.example"},
            ],
            "sources": ["https://acme.example", "https://beta.example"],
            "cost_usd": 0.45,
        }

    out = research_worker.run_pending(tmp_path, executor=fake_executor, now=NOW)
    assert out["ok"] is True and len(out["ran"]) == 1
    res = out["ran"][0]
    assert res["ok"] is True and res["state"] == "completed" and res["rows_count"] == 2

    # Deliverables written atomically under workspace/handoffs/<offer_id>/
    csv_path = tmp_path / "handoffs" / offer_id / "result.csv"
    md_path = tmp_path / "handoffs" / offer_id / "report.md"
    assert csv_path.is_file() and md_path.is_file()
    rows = list(csv.reader(csv_path.read_text(encoding="utf-8").splitlines()))
    assert rows[0] == ["Company", "Fit", "Website"]
    assert rows[1] == ["Acme Logistics", "High", "https://acme.example"]
    assert rows[2][0].startswith("'=CMD")  # formula injection neutralized!
    assert "https://acme.example" in md_path.read_text(encoding="utf-8")

    # Linked goal_offers row automatically moved to result_in
    conn = store.open_store(tmp_path)
    state = conn.execute("SELECT state FROM goal_offers WHERE id = ?", (offer_id,)).fetchone()[0]
    conn.close()
    assert state == "result_in"

    # Daily run cap enforced (daily_runs=2: 2nd succeeds, 3rd refused)
    q2 = research_worker.enqueue(tmp_path, topic="Compare cloud backup pricing", now=NOW)
    assert q2["ok"] is True
    r2 = research_worker.run_job(tmp_path, q2["job_id"], executor=fake_executor, now=NOW)
    assert r2["ok"] is True

    q3 = research_worker.enqueue(tmp_path, topic="Compare solar installers", now=NOW)
    assert q3 == {"ok": False, "code": "daily_cap_reached"}


def test_rubyctl_research_cli(tmp_path, capsys):
    assert rubyctl.research_cmd(["--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["research"]["mode"] == "off"

    assert rubyctl.research_cmd(["mode", "auto_prepare", "--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["research"]["mode"] == "auto_prepare"

    assert rubyctl.research_cmd(["sources", "web,local_docs", "--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["research"]["sources"] == ["web", "local_docs"]

    assert rubyctl.research_cmd(["daily-runs", "5", "--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["research"]["daily_runs"] == 5

    assert rubyctl.research_cmd(["max-budget", "2.5", "--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["research"]["max_budget_usd"] == 2.5

    assert rubyctl.research_cmd(["mode", "invalid", "--data-dir", str(tmp_path), "--json"]) == 2
