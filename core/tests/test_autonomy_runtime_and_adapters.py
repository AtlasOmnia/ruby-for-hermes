"""End-to-end tests for runtime loop hooks (tick/dream/inbound reply) and live execution adapters."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

from ruby import (
    acting,
    adaptive_goals,
    adaptive_goals_mode,
    autonomy_engine,
    autonomy_loop,
    autonomy_mode,
    feedback,
    goal_offers,
    research_mode,
    store,
)

NOW = datetime(2026, 12, 30, 14, 0, tzinfo=timezone.utc)


def test_drafts_adapter_executes_and_undoes_cleanly(tmp_path):
    autonomy_mode.save(tmp_path, "drafts", "auto_draft")
    staged = autonomy_engine.stage_action(
        tmp_path, capability="drafts", operation="email.draft",
        target_summary="Ask ISP about renewal discount",
        payload={"to": "support@isp.example", "subject": "Renewal rate", "body": "Hi, can we review my rate?"},
        reversible=True, now=NOW,
    )
    assert staged["ok"] is True and staged["state"] == "staged"

    ex = autonomy_engine.execute_action(tmp_path, staged["action_id"], now=NOW)
    assert ex["ok"] is True and ex["receipt"]["sent"] is False
    draft_path = Path(ex["receipt"]["artifact_path"])
    assert draft_path.is_file()
    txt = draft_path.read_text(encoding="utf-8")
    assert "DRAFT ONLY — not sent" in txt and "Renewal rate" in txt

    # Idempotent re-execution does not duplicate
    ex2 = autonomy_engine.execute_action(tmp_path, staged["action_id"], now=NOW)
    assert ex2["already_executed"] is True

    # Undo removes the draft file cleanly
    undone = autonomy_engine.undo_action(tmp_path, staged["action_id"], now=NOW)
    assert undone["ok"] is True and undone["undo_receipt"]["removed"] is True
    assert not draft_path.exists()


def test_tasks_calendar_adapter_dispatches_to_hands_queue_and_enqueues_undo(tmp_path):
    autonomy_mode.save(tmp_path, "tasks_calendar", "act_with_undo")
    # Create a real ruby-hands incoming queue directory
    req_dir = acting.queue_root(tmp_path) / "incoming"
    req_dir.mkdir(parents=True, exist_ok=True)

    staged = autonomy_engine.stage_action(
        tmp_path, capability="tasks_calendar", operation="todoist.reschedule",
        target_summary="Move gutter cleaning to Saturday",
        payload={"task_id": "t123", "due_date": "2027-01-02"}, reversible=True, now=NOW,
    )
    ex = autonomy_engine.execute_action(tmp_path, staged["action_id"], now=NOW)
    assert ex["ok"] is True and ex["receipt"]["hands_dispatched"] is True
    assert (req_dir / f"{staged['action_id']}.json").is_file()
    assert Path(ex["receipt"]["artifact_path"]).is_file()

    # Undo refuses when Hands hasn't returned an undo token yet; succeeds once Hands issues a real token
    no_tok = autonomy_engine.undo_action(tmp_path, staged["action_id"], now=NOW)
    assert no_tok["ok"] is False and no_tok["code"] == "no_hands_undo_token"
    conn = store.open_store(tmp_path)
    conn.execute("UPDATE autonomy_actions SET undo_token = ? WHERE id = ?", ("hands_tok_1234567890", staged["action_id"]))
    conn.commit()
    conn.close()
    undone = autonomy_engine.undo_action(tmp_path, staged["action_id"], now=NOW)
    assert undone["ok"] is True and undone["undo_receipt"]["enqueued_undo"] is not None


def test_browser_read_adapter_writes_cited_notes(tmp_path):
    autonomy_mode.save(tmp_path, "browser_legwork", "read_only")
    staged = autonomy_engine.stage_action(
        tmp_path, capability="browser_legwork", operation="browser.read",
        target_summary="Check municipal leaf pickup schedule",
        payload={"query": "Springfield leaf pickup schedule 2027"}, reversible=True, now=NOW,
    )
    ex = autonomy_engine.execute_action(
        tmp_path, staged["action_id"], now=NOW,
        fetcher=lambda q: {"summary": "Pickup runs Nov 2-16.", "sources": ["https://city.example/leaves"]},
    )
    assert ex["ok"] is True and ex["receipt"]["sources_count"] == 1
    notes = Path(ex["receipt"]["artifact_path"]).read_text(encoding="utf-8")
    assert "Pickup runs Nov 2-16." in notes and "https://city.example/leaves" in notes


def test_inbound_reply_triggers_adaptive_goals_only_when_opted_in(tmp_path):
    conn = store.open_store(tmp_path)
    # Off by default -> overload reply does nothing
    out_off = feedback.record_text_feedback(
        conn, home_chat_id="1", chat_id="1", chat_type="private", from_bot=False,
        reply_to_message_id="99", text="Work has been overwhelming this week", now=NOW,
    )
    assert out_off is None
    assert adaptive_goals.list_adaptations(tmp_path) == []

    # Turn adaptive_goals on in suggest mode -> overload reply creates a proposed adaptation!
    adaptive_goals_mode.save(tmp_path, "mode", "suggest")
    out_on = feedback.record_text_feedback(
        conn, home_chat_id="1", chat_id="1", chat_type="private", from_bot=False,
        reply_to_message_id="99", text="Work has been overwhelming this week", now=NOW,
    )
    conn.close()
    assert out_on is not None and out_on["target"] == "adaptive_goals"
    assert len(out_on["adaptations"]) == 1 and out_on["adaptations"][0]["state"] == "proposed"


def test_autonomy_loop_tick_and_dream_end_to_end(tmp_path):
    # All off by default -> no-op
    assert autonomy_loop.tick_step(tmp_path, records=[], now=NOW) == {"ran": False}
    assert autonomy_loop.dream_step(tmp_path, records=[], now=NOW) == {"ran": False}

    # Opt into Phases 2, 3, 4
    research_mode.save(tmp_path, "mode", "offer_only")
    adaptive_goals_mode.save(tmp_path, "mode", "auto_adjust_temp")
    autonomy_mode.save(tmp_path, "opportunity_scans", "on")
    autonomy_mode.save(tmp_path, "drafts", "auto_draft")

    # Seed accepted goal_offer + active past-end adaptation + staged draft + bill spike record
    conn = store.open_store(tmp_path)
    conn.execute(goal_offers.DDL)
    conn.execute(
        "INSERT INTO goal_offers (id, goal_id, record_sha, state, goal_title, task, returns, columns, needs, "
        "created_at, state_at) VALUES ('of998877665544', 1, 'h1', 'accepted', 'Save on internet', "
        "'Compare 3 local fiber plans', 'table', ?, '[]', ?, ?)",
        (json.dumps(["Provider", "Price"]), NOW.isoformat(), NOW.isoformat()),
    )
    conn.commit()
    conn.close()

    adaptive_goals.evaluate_overload(
        tmp_path, goal_id=1, goal_title="Gym", base_cadence="daily",
        signals={"user_overwhelmed": True}, requested_days=2, now=NOW - timedelta(days=5),
    )
    autonomy_engine.stage_action(
        tmp_path, capability="drafts", operation="email.draft",
        target_summary="Draft ISP rate check", payload={"to": "isp@example.com", "body": "Hi"}, now=NOW,
    )
    records = [
        {"ref": "bill:9", "source": "bills", "lane": "personal", "payee": "Fiber ISP",
         "amount": 110.0, "prev_amount": 80.0, "autopay": True},
    ]

    summary = autonomy_loop.tick_step(
        tmp_path, records=records, now=NOW,
        research_executor=lambda job, srcs: {
            "summary": "Found 1 cheaper plan.", "rows": [{"Provider": "MetroFiber", "Price": "$65"}],
            "sources": ["https://metrofiber.example"], "cost_usd": 0.1,
        },
    )
    assert summary["ran"] is True
    assert summary["research"] == {"newly_queued": 1, "ran_count": 1}
    assert summary["opportunities"]["found"] == 1
    assert summary["actions_executed"] == 1
    # Expired adaptation was automatically swept back to expired
    assert adaptive_goals.active_exception(tmp_path, 1, now=NOW) is None
    # Linked goal_offer automatically transitioned to result_in
    conn = store.open_store(tmp_path)
    offer_state = conn.execute("SELECT state FROM goal_offers WHERE id = 'of998877665544'").fetchone()[0]
    conn.close()
    assert offer_state == "result_in"
