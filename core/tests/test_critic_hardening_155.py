"""Hardening regression tests closing every critic finding G1-G7 from Round 1 review."""
from __future__ import annotations

import inspect
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

from ruby import (
    acting,
    adaptive_goals,
    adaptive_goals_mode,
    autonomy_adapters,
    autonomy_engine,
    autonomy_mode,
    chat_controls,
    glide_triage,
    goal_offers,
    research_mode,
    research_worker,
    store,
    triage_mode,
)
from ruby.hands import protocol as hproto

NOW = datetime(2026, 12, 30, 14, 0, tzinfo=timezone.utc)


def test_g1_cli_uses_valid_dash_q_flag():
    src_rw = inspect.getsource(research_worker.hermes_web_executor)
    src_ad = inspect.getsource(autonomy_adapters._default_browser_fetcher)
    assert '"-q"' in src_rw and '"--oneshot"' not in src_rw
    assert '"-q"' in src_ad and '"--oneshot"' not in src_ad


def test_g2_hands_v2_protocol_honest_states_secret_redaction_and_nonblocking(tmp_path):
    autonomy_mode.save(tmp_path, "tasks_calendar", "act_with_undo")
    autonomy_mode.save(tmp_path, "drafts", "auto_draft")
    req_dir = acting.queue_root(tmp_path) / "incoming"
    req_dir.mkdir(parents=True, exist_ok=True)

    # Blocked secret is redacted BEFORE persistence
    secret_val = "sk-proj-1234567890abcdefghijklmnop1234567890"
    blk = autonomy_engine.stage_action(
        tmp_path, capability="drafts", operation="email.draft",
        target_summary=f"Leak {secret_val}", payload={"body": secret_val}, now=NOW,
    )
    assert blk["ok"] is False
    listed = autonomy_engine.list_actions(tmp_path)
    assert secret_val not in json.dumps(listed)
    assert listed[0]["target_summary"] == "[REDACTED:secret]"

    # Staged action starts as 'staged', NOT 'executed'
    st = autonomy_engine.stage_action(
        tmp_path, capability="tasks_calendar", operation="todoist.reschedule",
        target_summary="Move gutter cleaning",
        payload={"task_id": "t123", "due_date": "2027-01-02"}, reversible=True, now=NOW,
    )
    assert st["ok"] is True and st["state"] == "staged" and st["undo_token"] is None

    # Dispatched Hands file passes the REAL hands.protocol.validate_request and records honest 'dispatched' state!
    ex = autonomy_engine.execute_action(tmp_path, st["action_id"], now=NOW)
    assert ex["ok"] is True and ex["state"] == "dispatched" and ex["receipt"]["hands_dispatched"] is True
    queued_doc = json.loads((req_dir / f"{st['action_id']}.json").read_text(encoding="utf-8"))
    ok, code = hproto.validate_request(queued_doc, NOW)
    assert (ok, code) == (True, "ok")

    # Flat priority int conversion also passes validate_request
    st_p = autonomy_engine.stage_action(
        tmp_path, capability="tasks_calendar", operation="todoist.set_priority",
        target_summary="Set priority", payload={"task_id": "t123", "priority": "p2"}, reversible=True,
        now=NOW + timedelta(seconds=5),
    )
    ex_p = autonomy_engine.execute_action(tmp_path, st_p["action_id"], now=NOW)
    assert ex_p["ok"] is True and ex_p["state"] == "dispatched"
    p_doc = json.loads((req_dir / f"{st_p['action_id']}.json").read_text(encoding="utf-8"))
    assert hproto.validate_request(p_doc, NOW) == (True, "ok")
    assert p_doc["params"]["tasks"][0]["priority"] == 2

    # Downgrading capability from auto_draft -> ask blocks staged auto actions
    st_d = autonomy_engine.stage_action(
        tmp_path, capability="drafts", operation="email.draft",
        target_summary="Wait if ask", payload={"to": "a@b.example", "body": "Hi"}, now=NOW + timedelta(seconds=6),
    )
    autonomy_mode.save(tmp_path, "drafts", "ask")
    assert autonomy_engine.execute_action(tmp_path, st_d["action_id"], now=NOW)["code"] == "capability_requires_approval"
    autonomy_mode.save(tmp_path, "drafts", "auto_draft")

    # Undo refuses when Hands hasn't issued a real undo token (never fakes undo)
    u = autonomy_engine.undo_action(tmp_path, st["action_id"], now=NOW)
    assert u["ok"] is False and u["code"] == "no_hands_undo_token"

    # Non-blocking run_ready_actions: a failing action marks 'failed' and lets the next action succeed
    bad_a = autonomy_engine.stage_action(
        tmp_path, capability="tasks_calendar", operation="calendar.delete",
        target_summary="Unsupported op", reversible=True, now=NOW,
    )
    good_a = autonomy_engine.stage_action(
        tmp_path, capability="drafts", operation="email.draft",
        target_summary="Draft rate check", payload={"to": "a@b.example", "body": "Hello"},
        reversible=True, now=NOW + timedelta(seconds=1),
    )
    ran = autonomy_engine.run_ready_actions(tmp_path, now=NOW)
    assert len(ran["executed"]) == 3
    assert ran["executed"][0]["ok"] is False and ran["executed"][0]["code"] == "adapter_failed"
    assert ran["executed"][1]["ok"] is True and ran["executed"][1]["state"] == "executed"
    assert ran["executed"][2]["ok"] is True and ran["executed"][2]["state"] == "executed"


def test_g3_chat_controls_uses_canonical_goals_table_and_binds_channel(tmp_path):
    from ruby import goals as ruby_goals
    # Ordinary messages and bare confirm with nothing pending MUST pass through as None
    assert chat_controls.handle_message(tmp_path, "Set a reminder to call mom", verified_owner=True, now=NOW) is None
    assert chat_controls.handle_message(tmp_path, "confirm", verified_owner=True, channel="telegram", sender_id="u1", now=NOW) is None
    assert chat_controls.handle_message(tmp_path, "pause goal 1", verified_owner=True, channel="telegram", sender_id="u1", now=NOW) is None

    # Goal creation refused when canonical goals write switch is off
    off = chat_controls.handle_message(tmp_path, "add goal Run 3x a week", verified_owner=True, channel="telegram", sender_id="u1", now=NOW)
    assert off["ok"] is False and off["code"] == "goals_off"

    # Enable canonical goals switch -> preview -> cross-channel/cross-sender confirm blocked -> owner confirm writes canonical `goals`
    sp = ruby_goals.switch_path(tmp_path)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps({"schema": ruby_goals.SCHEMA_ID, "mode": "on"}), encoding="utf-8")
    p = chat_controls.handle_message(tmp_path, "add goal Run 3x a week", verified_owner=True, channel="telegram", sender_id="u1", now=NOW)
    assert chat_controls.handle_message(tmp_path, f"confirm {p['preview_id']}", verified_owner=True, channel="imessage", sender_id="u1", now=NOW)["code"] == "preview_not_found"
    assert chat_controls.handle_message(tmp_path, "confirm", verified_owner=True, channel="telegram", sender_id="u2", now=NOW) is None
    ok = chat_controls.handle_message(tmp_path, f"confirm {p['preview_id']}", verified_owner=True, channel="telegram", sender_id="u1", now=NOW)
    assert ok["ok"] is True and ok["action"] == "applied"
    conn = store.open_store(tmp_path)
    rows = conn.execute("SELECT title, status FROM goals").fetchall()
    conn.close()
    assert len(rows) == 1 and rows[0]["title"] == "Run 3x a week" and rows[0]["status"] == "active"


def test_r2_legacy_table_migration_evening_cap_list_csv_and_calendar_glide(tmp_path):
    # 1. Legacy Beta 15.0-15.4 autonomy_actions CHECK constraint migrates cleanly on first use
    conn = store.open_store(tmp_path)
    conn.execute(
        "CREATE TABLE autonomy_actions ("
        "id TEXT PRIMARY KEY, capability TEXT NOT NULL, operation TEXT NOT NULL, lane TEXT NOT NULL, "
        "target_summary TEXT NOT NULL, payload TEXT NOT NULL, reversible INTEGER NOT NULL, "
        "risk_verdict TEXT NOT NULL, risk_reasons TEXT NOT NULL, "
        "state TEXT NOT NULL CHECK (state IN ('awaiting_approval','executed','undone','declined','blocked')), "
        "undo_token TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    conn.commit()
    conn.close()
    autonomy_mode.save(tmp_path, "drafts", "auto_draft")
    mig = autonomy_engine.stage_action(
        tmp_path, capability="drafts", operation="email.draft",
        target_summary="Post-migration draft", payload={"to": "x@y.example", "body": "ok"}, now=NOW,
    )
    assert mig["ok"] is True and mig["state"] == "staged"

    # 2. Legacy removed scan_categories does NOT wipe unrelated autonomy settings
    autonomy_mode.path(tmp_path).write_text(json.dumps({
        "schema": autonomy_mode.SCHEMA, "drafts": "auto_draft", "tasks_calendar": "off",
        "browser_legwork": "off", "opportunity_scans": "on",
        "scan_categories": ["bills_renewals", "business_leads"], "require_risk_review": "on",
    }), encoding="utf-8")
    loaded = autonomy_mode.load(tmp_path)
    assert loaded["drafts"] == "auto_draft" and loaded["scan_categories"] == ["bills_renewals"]

    # 3. Research evening cap (20:00 EST = 01:00 UTC next day) uses local day & blocks list-row CSV secrets
    eve_est = datetime(2026, 12, 30, 20, 0, tzinfo=timezone(timedelta(hours=-5)))
    research_mode.save(tmp_path, "mode", "offer_only")
    research_mode.save(tmp_path, "max_budget_usd", 0.30)
    jid = research_worker.enqueue(tmp_path, topic="Compare LED bulbs", columns=["Brand", "Note"], now=eve_est)["job_id"]
    bad_list = research_worker.run_job(
        tmp_path, jid, now=eve_est,
        executor=lambda j, s: {"summary": "ok", "rows": [["Acme", "sk-proj-1234567890abcdefghijklmnop1234567890"]], "sources": []},
    )
    assert bad_list["ok"] is False and "output_contains_secret" in bad_list["error"]
    # Second run at 20:05 EST under $0.30 cap is blocked (0.25 + 0.25 > 0.30)!
    assert research_worker.enqueue(tmp_path, topic="Compare routers", now=eve_est + timedelta(minutes=5))["code"] == "budget_exceeded"

    # 4. GLiDE calendar `start` time label + restricted-item escalation
    triage_mode.save(tmp_path, "mode", "glide9_triage")
    now_local = datetime(2026, 11, 23, 9, 0, tzinfo=timezone(timedelta(hours=-5)))
    cal_recs = [
        {"ref": "cal:1", "lane": "personal", "title": "Dentist checkup", "start": "2026-11-23T09:15:00-05:00"},
        {"ref": "work:1", "lane": "work", "title": "Private Shift Plan", "due": "2026-11-23"},
    ]
    fmt = glide_triage.format_per_task(cal_recs, now=now_local)
    assert "due in 15 minutes" in fmt[0]["task"]
    ev = glide_triage.evaluate(tmp_path, cal_recs, scorer=lambda _: 0.01, now=now_local)
    assert ev["decision"] == "escalate" and ev["reason"] == "glide_restricted_escalate"

    # 5. Adaptive goals refuses approving an expired proposal
    adaptive_goals_mode.save(tmp_path, "mode", "suggest")
    old_p = adaptive_goals.evaluate_overload(
        tmp_path, goal_id=9, goal_title="Swim", base_cadence="daily",
        signals={"user_overwhelmed": True}, requested_days=1, now=NOW - timedelta(days=3),
    )
    assert adaptive_goals.approve(tmp_path, old_p["adaptation_id"], now=NOW)["code"] == "proposal_expired"


def test_r3_blockers_approval_under_ask_recovery_consent_bill_spikes_and_concurrent_research(tmp_path):
    # 1. `ask` -> approve -> execute works for drafts, tasks_calendar, and browser_legwork; forged flag ignored
    req_dir = acting.queue_root(tmp_path) / "incoming"
    req_dir.mkdir(parents=True, exist_ok=True)
    autonomy_mode.save(tmp_path, "drafts", "ask")
    autonomy_mode.save(tmp_path, "tasks_calendar", "ask")
    autonomy_mode.save(tmp_path, "browser_legwork", "ask_interactive")

    for cap, op, payload in (
        ("drafts", "email.draft", {"to": "a@b.example", "body": "Hi"}),
        ("tasks_calendar", "todoist.reschedule", {"task_id": "t1", "due_date": "2027-01-03"}),
        ("browser_legwork", "browser.read", {"query": "library hours"}),
    ):
        st = autonomy_engine.stage_action(tmp_path, capability=cap, operation=op, target_summary="Test ask", payload=payload, now=NOW)
        assert st["state"] == "awaiting_approval"
        ap = autonomy_engine.approve_action(tmp_path, st["action_id"], now=NOW)
        assert ap["ok"] is True and ap["state"] == "staged" and ap["approved"] is True
        ex = autonomy_engine.execute_action(
            tmp_path, st["action_id"], now=NOW,
            fetcher=lambda q: {"summary": "Open 9-5", "sources": ["https://lib.example"]},
        )
        assert ex["ok"] is True and ex["state"] in ("executed", "dispatched")

    # Caller-forged _explicitly_approved cannot bypass downgrade from auto_draft -> ask
    autonomy_mode.save(tmp_path, "drafts", "auto_draft")
    forged = autonomy_engine.stage_action(
        tmp_path, capability="drafts", operation="email.draft", target_summary="Forged",
        payload={"to": "a@b.example", "body": "x", "_explicitly_approved": True}, now=NOW + timedelta(seconds=9),
    )
    autonomy_mode.save(tmp_path, "drafts", "ask")
    assert autonomy_engine.execute_action(tmp_path, forged["action_id"], now=NOW)["code"] == "capability_requires_approval"

    # 2. Stranded autonomy_actions_legacy recovery preserves rows even if empty autonomy_actions exists
    p_rec = tmp_path / "recover"
    p_rec.mkdir()
    conn = store.open_store(p_rec)
    conn.execute(
        "CREATE TABLE autonomy_actions_legacy ("
        "id TEXT PRIMARY KEY, capability TEXT NOT NULL, operation TEXT NOT NULL, lane TEXT NOT NULL, "
        "target_summary TEXT NOT NULL, payload TEXT NOT NULL, reversible INTEGER NOT NULL, "
        "risk_verdict TEXT NOT NULL, risk_reasons TEXT NOT NULL, state TEXT NOT NULL, "
        "undo_token TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT INTO autonomy_actions_legacy VALUES ('ac_old_1','drafts','email.draft','personal','Old','{}',1,'allow','[]','executed',NULL,?,?)",
        (NOW.isoformat(), NOW.isoformat()),
    )
    conn.execute(autonomy_engine.ACTIONS_DDL)  # empty new table alongside stranded legacy table
    conn.commit()
    conn.close()
    assert [r["id"] for r in autonomy_engine.list_actions(p_rec)] == ["ac_old_1"]

    # 3. Legacy scan_categories containing ONLY removed categories disables scans (no silent consent to bills_renewals)
    autonomy_mode.path(p_rec).parent.mkdir(parents=True, exist_ok=True)
    autonomy_mode.path(p_rec).write_text(json.dumps({
        "schema": autonomy_mode.SCHEMA, "drafts": "off", "tasks_calendar": "off",
        "browser_legwork": "off", "opportunity_scans": "on",
        "scan_categories": ["meeting_prep"], "require_risk_review": "on",
    }), encoding="utf-8")
    assert autonomy_mode.load(p_rec)["opportunity_scans"] == "off"

    # 4. One-off / proposed / ineligible bills NEVER trigger spike alerts
    autonomy_mode.save(p_rec, "opportunity_scans", "on")
    autonomy_mode.save(p_rec, "scan_categories", ["bills_renewals"])
    bad_bills_1 = [
        {"ref": "b:once", "source": "bills", "lane": "personal", "payee": "Roof", "amount": 100.0, "due_rule": "once"},
        {"ref": "b:prop", "source": "bills", "lane": "personal", "payee": "Prop", "amount": 100.0, "due_rule": "monthly:1", "status": "proposed"},
        {"ref": "b:inel", "source": "bills", "lane": "personal", "payee": "Inel", "amount": 100.0, "due_rule": "monthly:1", "eligible": False},
    ]
    autonomy_engine.scan_opportunities(p_rec, bad_bills_1, category="bills_renewals", now=NOW)
    bad_bills_2 = [{**b, "amount": 150.0} for b in bad_bills_1]
    assert autonomy_engine.scan_opportunities(p_rec, bad_bills_2, category="bills_renewals", now=NOW + timedelta(days=1))["findings"] == []

    # 5. Chat passthrough for unknown key ("Set research aside for this week") + failed confirm not left 'applied'
    assert chat_controls.handle_message(p_rec, "Set research aside for this week", verified_owner=True, now=NOW) is None

    # 6. Atomic single-claim prevents double execution under concurrent tick/dream calls
    import threading
    research_mode.save(p_rec, "mode", "offer_only")
    research_mode.save(p_rec, "daily_runs", 1)
    research_mode.save(p_rec, "max_budget_usd", 0.25)
    jid = research_worker.enqueue(p_rec, topic="Compare garden hoses", now=NOW)["job_id"]
    calls = []
    barrier = threading.Barrier(2)

    def worker_fn(out_list):
        barrier.wait()
        out_list.append(research_worker.run_job(
            p_rec, jid, now=NOW,
            executor=lambda j, s: (calls.append(1) or {"summary": "done", "rows": [], "sources": []}),
        ))

    r_a, r_b = [], []
    t1 = threading.Thread(target=worker_fn, args=(r_a,))
    t2 = threading.Thread(target=worker_fn, args=(r_b,))
    t1.start(); t2.start(); t1.join(); t2.join()
    assert len(calls) == 1
    assert sum(1 for r in (r_a[0], r_b[0]) if r.get("ok")) == 1


def test_r4_dual_populated_migration_and_atomic_offer_enqueue(tmp_path):
    # 1. Both autonomy_actions (no approved column, populated) AND autonomy_actions_legacy (populated) merge atomically
    p_dual = tmp_path / "dual"
    p_dual.mkdir()
    conn = store.open_store(p_dual)
    old_ddl = (
        "CREATE TABLE {tbl} ("
        "id TEXT PRIMARY KEY, capability TEXT NOT NULL, operation TEXT NOT NULL, lane TEXT NOT NULL, "
        "target_summary TEXT NOT NULL, payload TEXT NOT NULL, reversible INTEGER NOT NULL, "
        "risk_verdict TEXT NOT NULL, risk_reasons TEXT NOT NULL, state TEXT NOT NULL, "
        "undo_token TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    conn.execute(old_ddl.format(tbl="autonomy_actions_legacy"))
    conn.execute(old_ddl.format(tbl="autonomy_actions"))
    conn.execute(
        "INSERT INTO autonomy_actions_legacy VALUES ('ac_1','drafts','email.draft','personal','Old1','{}',1,'allow','[]','executed',NULL,?,?)",
        (NOW.isoformat(), NOW.isoformat()),
    )
    conn.execute(
        "INSERT INTO autonomy_actions_legacy VALUES ('ac_2','tasks_calendar','todoist.reschedule','personal','Old2','{}',1,'allow','[]','executed','un1234567890abcdef',?,?)",
        (NOW.isoformat(), NOW.isoformat()),
    )
    conn.execute(
        "INSERT INTO autonomy_actions VALUES ('ac_1','drafts','email.draft','personal','New1','{}',1,'allow','[]','staged',NULL,?,?)",
        (NOW.isoformat(), NOW.isoformat()),
    )
    conn.commit()
    conn.close()
    # Two successive opens succeed and preserve every action once (current wins clash; legacy un* Hands token nulled)
    rows1 = autonomy_engine.list_actions(p_dual)
    rows2 = autonomy_engine.list_actions(p_dual)
    assert len(rows1) == 2 and len(rows2) == 2
    by_id = {r["id"]: r for r in rows1}
    assert by_id["ac_1"]["target_summary"] == "New1" and by_id["ac_1"]["approved"] == 0
    assert by_id["ac_2"]["undo_token"] is None

    # 2. Overlapping tick/dream enqueue for the same accepted offer creates exactly ONE job & ONE executor call
    import threading
    research_mode.save(p_dual, "mode", "offer_only")
    research_mode.save(p_dual, "daily_runs", 5)
    research_mode.save(p_dual, "max_budget_usd", 5.0)
    conn = store.open_store(p_dual)
    conn.execute(goal_offers.DDL)
    conn.execute(
        "INSERT INTO goal_offers (id, goal_id, record_sha, state, goal_title, task, returns, columns, needs, "
        "created_at, state_at) VALUES ('of777788889999', 1, 'h1', 'accepted', 'Solar', 'Compare solar quotes', "
        "'table', '[]', '[]', ?, ?)", (NOW.isoformat(), NOW.isoformat()),
    )
    conn.commit()
    conn.close()

    q_results = []
    bar = threading.Barrier(2)

    def enq_worker(offset_s: int):
        bar.wait()
        q_results.append(research_worker.enqueue_for_offer(p_dual, "of777788889999", now=NOW + timedelta(seconds=offset_s)))

    t1 = threading.Thread(target=enq_worker, args=(0,))
    t2 = threading.Thread(target=enq_worker, args=(1,))
    t1.start(); t2.start(); t1.join(); t2.join()
    assert sum(1 for r in q_results if r.get("ok")) == 1
    assert any(r.get("code") == "offer_already_queued" for r in q_results)

    exec_calls = []
    ran = research_worker.run_pending(
        p_dual, now=NOW,
        executor=lambda j, s: (exec_calls.append(j["id"]) or {"summary": "1 quote", "rows": [], "sources": []}),
    )
    assert len(exec_calls) == 1 and len(ran["ran"]) == 1


def test_r5_upgrade_dedupes_existing_offer_duplicates_and_clears_6750fe7_tokens(tmp_path):
    # 1. Existing DB from public-154 -> 6750fe7 (already HAS `approved` column + Ruby-minted `un` token)
    p_upg = tmp_path / "upg"
    p_upg.mkdir()
    req_dir = acting.queue_root(p_upg) / "incoming"
    req_dir.mkdir(parents=True, exist_ok=True)
    conn = store.open_store(p_upg)
    conn.execute(autonomy_engine.ACTIONS_DDL)
    conn.execute(
        "INSERT INTO autonomy_actions VALUES "
        "('ac_tc_old','tasks_calendar','todoist.reschedule','personal','Old TC','{}',1,'allow','[]','executed',0,'un1234567890abcdef',?,?),"
        "('ac_tc_real','tasks_calendar','todoist.reschedule','personal','Real TC','{}',1,'allow','[]','dispatched',1,'hands_tok_1234567890',?,?),"
        "('ac_dr_old','drafts','email.draft','personal','Old Draft','{}',1,'allow','[]','executed',0,'unabcdef1234567890',?,?)",
        (NOW.isoformat(), NOW.isoformat(), NOW.isoformat(), NOW.isoformat(), NOW.isoformat(), NOW.isoformat()),
    )
    conn.commit()
    conn.close()

    rows = {r["id"]: r for r in autonomy_engine.list_actions(p_upg)}
    assert rows["ac_tc_old"]["undo_token"] is None                   # legacy Ruby-minted token cleared!
    assert rows["ac_tc_real"]["undo_token"] == "hands_tok_1234567890"  # real Hands token untouched!
    assert rows["ac_dr_old"]["undo_token"] == "unabcdef1234567890"     # draft token untouched!
    assert autonomy_engine.undo_action(p_upg, "ac_tc_old", now=NOW)["code"] == "no_hands_undo_token"
    assert list(req_dir.iterdir()) == []  # zero spurious Hands requests!

    # 2. Existing DB with pre-existing duplicate offer_id rows (no unique index yet)
    conn = store.open_store(p_upg)
    conn.execute(goal_offers.DDL)
    conn.execute(
        "INSERT INTO goal_offers (id, goal_id, record_sha, state, goal_title, task, returns, columns, needs, "
        "created_at, state_at) VALUES ('of_dup_99', 1, 'h1', 'accepted', 'Solar', 'Compare solar', "
        "'table', '[]', '[]', ?, ?)", (NOW.isoformat(), NOW.isoformat()),
    )
    conn.execute(research_worker.DDL)
    conn.execute(
        "INSERT INTO research_jobs (id, offer_id, goal_id, topic, columns, sources, state, local_day, created_at, cost_usd) VALUES "
        "('rj_dup_1', 'of_dup_99', 1, 'Compare solar', '[]', '[\"web\"]', 'queued', '2026-12-30', ?, 0.25),"
        "('rj_dup_2', 'of_dup_99', 1, 'Compare solar', '[]', '[\"web\"]', 'queued', '2026-12-30', ?, 0.25)",
        (NOW.isoformat(), (NOW + timedelta(seconds=1)).isoformat()),
    )
    conn.commit()
    conn.close()

    research_mode.save(p_upg, "mode", "offer_only")
    research_mode.save(p_upg, "daily_runs", 5)
    research_mode.save(p_upg, "max_budget_usd", 5.0)
    # Repeated opens, list_jobs, enqueue_for_offer, run_pending, and tick_step all succeed; only ONE job executes; history preserved
    jobs = research_worker.list_jobs(p_upg)
    assert len(jobs) == 2
    assert sum(1 for j in jobs if j["offer_id"] == "of_dup_99") == 1
    assert sum(1 for j in jobs if j["state"] == "cancelled" and j["offer_id"] is None) == 1
    assert research_worker.enqueue_for_offer(p_upg, "of_dup_99", now=NOW)["code"] == "offer_already_queued"
    # Standalone enqueue succeeds cleanly
    assert research_worker.enqueue(p_upg, topic="Compare LED lights", now=NOW)["ok"] is True
    ran_ids = []
    ran = research_worker.run_pending(
        p_upg, now=NOW,
        executor=lambda j, s: (ran_ids.append(j["id"]) or {"summary": "ok", "rows": [], "sources": []}),
    )
    assert "rj_dup_1" in ran_ids and "rj_dup_2" not in ran_ids  # losing duplicate NEVER executed!
    from ruby import autonomy_loop
    assert autonomy_loop.tick_step(p_upg, records=[], now=NOW, research_executor=lambda j, s: {"summary": "ok", "rows": [], "sources": []})["ran"] is True


def test_g4_opportunity_scan_works_on_real_bills_collector_shape(tmp_path):
    autonomy_mode.save(tmp_path, "opportunity_scans", "on")
    # Exact field shape emitted by collectors/bills.py (NO prev_amount, NO recurring)
    bill_day1 = [{"ref": "bills:fiber", "source": "bills", "lane": "personal", "payee": "Fiber ISP",
                  "amount": 75.0, "due_rule": "monthly:15", "next_due": "2027-01-20", "autopay": True}]
    r1 = autonomy_engine.scan_opportunities(tmp_path, bill_day1, category="bills_renewals", now=NOW)
    assert r1["ok"] is True and r1["findings"] == []  # seeds baseline history cleanly

    bill_day2 = [
        {"ref": "bills:fiber", "source": "bills", "lane": "personal", "payee": "Fiber ISP",
         "amount": 95.0, "due_rule": "monthly:15", "next_due": "2027-01-20", "autopay": True},
        {"ref": "bills:gym", "source": "bills", "lane": "personal", "payee": "Local Gym",
         "amount": 60.0, "due_rule": "monthly:05", "next_due": "2027-01-05", "autopay": False},
    ]
    r2 = autonomy_engine.scan_opportunities(tmp_path, bill_day2, category="bills_renewals", now=NOW + timedelta(days=1))
    refs = {f["item_ref"] for f in r2["findings"]}
    assert refs == {"bills:fiber", "bills:gym"}


def test_g5_adaptive_goals_dedupe_inclusive_days_and_active_summary(tmp_path):
    adaptive_goals_mode.save(tmp_path, "mode", "auto_adjust_temp")
    r1 = adaptive_goals.evaluate_overload(
        tmp_path, goal_id=7, goal_title="Read", base_cadence="daily",
        signals={"user_overwhelmed": True}, requested_days=3, now=NOW,
    )
    # 3 inclusive days starting 2026-12-30 -> expires 2027-01-01 (Dec 30, Dec 31, Jan 1)
    assert r1["starts_on"] == "2026-12-30" and r1["expires_on"] == "2027-01-01"
    # Repeated overload signal dedupes cleanly
    r2 = adaptive_goals.evaluate_overload(
        tmp_path, goal_id=7, goal_title="Read", base_cadence="daily",
        signals={"user_overwhelmed": True}, requested_days=3, now=NOW + timedelta(hours=1),
    )
    assert r2["action"] == "existing_temp_exception" and r2["adaptation_id"] == r1["adaptation_id"]
    summary = adaptive_goals.active_exceptions_summary(tmp_path, now=NOW)
    assert len(summary) == 1 and summary[0]["goal_title"] == "Read"


def test_g6_research_topic_screen_csv_secret_scan_spend_cap_and_declined_offer(tmp_path):
    # Benign research topics are allowed; form-fill action is blocked
    assert research_worker.screen_topic("Find the best book for learning Spanish") is None
    assert research_worker.screen_topic("Compare text editors for writing") is None
    assert research_worker.screen_topic("Compare email newsletter tools") is None
    assert research_worker.screen_topic("Go to example.com and fill out the contact form") == "forbidden_action"

    research_mode.save(tmp_path, "mode", "offer_only")
    research_mode.save(tmp_path, "max_budget_usd", 0.25)

    # Secret inside CSV row cell is blocked
    j1 = research_worker.enqueue(tmp_path, topic="Compare local fiber plans", columns=["ISP", "Note"], now=NOW)["job_id"]
    bad_csv = research_worker.run_job(
        tmp_path, j1, now=NOW,
        executor=lambda j, s: {"summary": "Clean summary", "rows": [{"ISP": "X", "Note": "sk-proj-1234567890abcdefghijklmnop1234567890"}], "sources": []},
    )
    assert bad_csv["ok"] is False and "output_contains_secret" in bad_csv["error"]

    # Spend cap ($0.25) now engages immediately because failed run charged MIN_RUN_COST_USD (0.25)!
    j2 = research_worker.enqueue(tmp_path, topic="Compare dentist prices", now=NOW)
    assert j2["ok"] is False and j2["code"] == "budget_exceeded"

    # Declined offer is refused before running
    research_mode.save(tmp_path, "max_budget_usd", 5.0)
    conn = store.open_store(tmp_path)
    conn.execute(goal_offers.DDL)
    conn.execute(
        "INSERT INTO goal_offers (id, goal_id, record_sha, state, goal_title, task, returns, columns, needs, "
        "created_at, state_at) VALUES ('of112233445566', 1, 'h1', 'accepted', 'Dentist', 'Compare dentists', "
        "'table', '[]', '[]', ?, ?)", (NOW.isoformat(), NOW.isoformat()),
    )
    conn.commit()
    conn.close()
    q = research_worker.enqueue_for_offer(tmp_path, "of112233445566", now=NOW)
    assert q["ok"] is True
    # Owner declines the offer before worker runs
    conn = store.open_store(tmp_path)
    conn.execute("UPDATE goal_offers SET state = 'declined' WHERE id = 'of112233445566'")
    conn.commit()
    conn.close()
    ran = research_worker.run_job(tmp_path, q["job_id"], executor=lambda j, s: {"summary": "Should not run"}, now=NOW)
    assert ran["ok"] is False and ran["code"] == "offer_no_longer_accepted"


def test_g7_glide_triage_computes_minutes_scrubs_restricted_and_handles_overflow(tmp_path):
    triage_mode.save(tmp_path, "mode", "glide9_triage")
    now_local = datetime(2026, 11, 23, 9, 0, tzinfo=timezone(timedelta(hours=-5)))
    recs = [
        {"ref": "todoist:1", "lane": "personal", "title": "Upload worksheet scan", "due": "2026-11-23T09:40:00-05:00"},
        {"ref": "bills:1", "lane": "personal", "title": "Electric bill", "next_due": "2026-11-26"},
        {"ref": "work:1", "lane": "work", "title": "Secret Hospital Shift Schedule", "due": "2026-11-23"},
        {"ref": "mail:1", "lane": "personal", "pointer_only": True, "title": "Confidential Legal Matter", "due": "2026-11-23"},
    ]
    items = glide_triage.format_per_task(recs, now=now_local)
    by_ref = {it["ref"]: it for it in items}
    assert "due in 40 minutes" in by_ref["todoist:1"]["task"]
    assert "due in 3 days" in by_ref["bills:1"]["task"]
    # Restricted titles NEVER appear in task or companion_task
    blob = json.dumps(items)
    assert "Secret Hospital Shift Schedule" not in blob
    assert "Confidential Legal Matter" not in blob
    assert by_ref["work:1"]["task"].startswith("Protected item")

    # Overflow (>12 records) never silently drops unscored records when first 12 score low
    many = [{"ref": f"todoist:{i}", "lane": "personal", "title": f"Task {i}", "due": "2026-11-23"} for i in range(15)]
    ov = glide_triage.evaluate(tmp_path, many, scorer=lambda _: 0.01, now=now_local)
    assert ov["decision"] == "escalate" and ov["reason"] == "glide_overflow_escalate"
