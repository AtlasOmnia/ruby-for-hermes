"""Undo recovery: undo of an authenticated, executor-owned record survives a
collector-only config error but keeps every workspace / environment / binding refusal (with an actionable reason);
an authenticated but unverified ``executed`` answer keeps its undo token while a mismatched or malformed one never
does; and the Hands tick makes no discretionary reconcile reads under HOLD / STOP. Invented ids, temp dirs and a
loopback FakeTodoist only.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from acting_helpers import T0, incoming, queue_dirs, respond
from fake_todoist import FakeTodoist
from s17_helpers import NOW, TOKEN, grant_for, hands_env, posts, write_cli_hold
from ruby import acting, planning_boundary, store
from ruby.hands import executor, protocol, queue, todoist

TYPE = "todoist.reschedule"
TOK = "tok_" + "c" * 20
PLAN = [{"id": "101", "seen": "0123456789abcdef", "due_date": "2026-11-30"}]


class Crash(BaseException):
    """A runner dying between two steps; never caught by the executor's ``except Exception``."""


@pytest.fixture
def qroot(data_dir, tmp_path, monkeypatch):
    root = queue_dirs(tmp_path / "hands" / "workspace" / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    return root


@pytest.fixture
def prod(data_dir, qroot):
    """A provisioned workspace: strict production firewall block, store bound to it."""
    ok, lines = planning_boundary.provision(data_dir, T0)
    assert ok, lines
    assert planning_boundary.live_refusal(data_dir) is None
    return data_dir


def _cfg(data):
    return json.loads((data / "collectors.json").read_text())


def _write_cfg(data, doc):
    (data / "collectors.json").write_text(json.dumps(doc))


def _collector_only_error(data):
    """An undeclared operator path (a bills file) under strict production: a collector-level strict refusal."""
    doc = _cfg(data)
    doc["bills"] = {"path": str(data / "bills.md")}
    _write_cfg(data, doc)
    assert planning_boundary.live_refusal(data) == "firewall:firewall_config_invalid"


def _executed(conn, *, status="executed", code=None, token=TOK):
    pid = acting.create_proposal(conn, kind="judge", action_type=TYPE, level="ask", plan=PLAN,
                                 origin_lane="personal", offer_id=None, now=T0, reason_ref="todoist:101",
                                 evidence_sources=["todoist"])
    conn.execute("UPDATE proposals SET status = ?, code = ?, request_id = ?, undo_token = ?, undo_expires_at = ? "
                 "WHERE id = ?", (status, code, f"r{pid:06d}-000000000000", token,
                                  store.iso(T0 + timedelta(hours=24)), pid))
    return pid


# ---------- collector-only errors never block undo; workspace / environment checks still do ----------

def test_collector_only_config_error_does_not_block_undo_of_an_executor_owned_record(prod, qroot):
    conn = store.open_store(prod)
    pid = _executed(conn)
    _collector_only_error(prod)
    assert acting._live_denied(prod) == "boundary_denied"        # new writes keep the full collector-level guard
    out = acting.undo(conn, prod, proposal_id=pid, now=T0 + timedelta(hours=1))
    assert out["undo"] == "requested", out
    reqs = incoming(qroot)
    assert len(reqs) == 1 and reqs[0]["action_type"] == protocol.UNDO
    assert reqs[0]["params"] == {"undo_token": TOK}
    assert conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "undo_requested"


def _demo(data):
    doc = _cfg(data)
    doc["firewall"]["environment"] = "demo"
    _write_cfg(data, doc)


def _no_policy(data):
    doc = _cfg(data)
    del doc["firewall"]
    _write_cfg(data, doc)


def _downgrade(data):
    doc = _cfg(data)
    doc["firewall"]["strict"] = False
    _write_cfg(data, doc)


def _invalid_block(data):
    doc = _cfg(data)
    doc["firewall"]["environment"] = "staging"
    _write_cfg(data, doc)


def _unreadable(data):
    (data / "collectors.json").write_text("{")


def _demo_plus_collector_error(data):
    _collector_only_error(data)
    _demo(data)


@pytest.mark.parametrize("breaker, code", [
    (_demo, "nonproduction_workspace"),
    (_no_policy, "store_policy_missing"),
    (_downgrade, "store_strict_downgrade"),
    (_invalid_block, "policy_invalid"),
    (_unreadable, "workspace_unreadable"),
    (_demo_plus_collector_error, "nonproduction_workspace"),
])
def test_undo_keeps_strict_workspace_and_environment_refusals_with_an_actionable_reason(prod, qroot, breaker, code):
    conn = store.open_store(prod)
    pid = _executed(conn)
    breaker(prod)
    out = acting.undo(conn, prod, proposal_id=pid, now=T0 + timedelta(hours=1))
    assert (out["undo"], out["code"]) == ("blocked", code), out
    assert out["until"] == store.iso(T0 + timedelta(hours=24))          # how long a fixed retry stays possible
    assert code in out["fix"] and "Todoist" in out["fix"]                # what to do, content-free
    assert incoming(qroot) == []                                         # nothing queued
    assert conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "executed"


def test_undo_refuses_a_store_bound_to_another_environment(data_dir, qroot):
    conn = store.open_store(data_dir)
    pid = _executed(conn)
    _write_cfg(data_dir, {"schema": "ruby-collectors/v1", "firewall": {"schema": "ruby-firewall/v1",
                                                                      "environment": "demo", "strict": True}})
    pol = planning_boundary.policy(data_dir)
    planning_boundary.bind(conn, pol, T0)                                    # store bound to demo
    _write_cfg(data_dir, {"schema": "ruby-collectors/v1", "firewall": {"schema": "ruby-firewall/v1",
                                                                      "environment": "production", "strict": True}})
    out = acting.undo(conn, data_dir, proposal_id=pid, now=T0 + timedelta(hours=1))
    assert (out["undo"], out["code"]) == ("blocked", "nonproduction_workspace")
    assert incoming(qroot) == []


# ---------- an authenticated unverified answer keeps its token; a mismatched one never does ----------

def _requested(conn, data):
    pid = acting.create_proposal(conn, kind="judge", action_type=TYPE, level="ask", plan=PLAN,
                                 origin_lane="personal", offer_id=None, now=T0, reason_ref="todoist:101",
                                 evidence_sources=["todoist"])
    assert acting.request(conn, data, pid, T0) == "requested"
    return pid, conn.execute("SELECT request_id FROM proposals WHERE id = ?", (pid,)).fetchone()[0]


def _collect(conn, data):
    return acting.collect(conn, data, {"mode": "shadow"}, T0 + timedelta(minutes=5))


def test_unverified_executed_answer_keeps_its_authenticated_undo_token(prod, qroot):
    conn = store.open_store(prod)
    pid, rid = _requested(conn, prod)
    respond(qroot, rid, undo_token=TOK, counts={"tasks": 1})            # executed, but no ``written`` count
    _collect(conn, prod)
    row = conn.execute("SELECT * FROM proposals WHERE id = ?", (pid,)).fetchone()
    # still no recorded execution: no token on the proposal, the unsure "Not done" report
    assert (row["status"], row["code"], row["undo_token"]) == ("failed", "unverified", None)
    assert acting.report_text(row) == acting.NOT_DONE_UNSURE
    out = acting.undo(conn, prod, proposal_id=pid, now=T0 + timedelta(hours=1))   # reply "undo" / ↩️ path
    assert out["undo"] == "requested", out
    assert incoming(qroot)[-1]["params"] == {"undo_token": TOK}
    assert acting.undo(conn, prod, token=TOK, now=T0 + timedelta(hours=1))["undo"] == "already_requested"
    assert acting.undo(conn, prod, proposal_id=pid, now=T0 + timedelta(hours=30))["undo"] == "already_requested"


def test_kept_undo_token_works_by_token_and_expires(prod, qroot):
    conn = store.open_store(prod)
    pid, rid = _requested(conn, prod)
    respond(qroot, rid, undo_token=TOK, counts={"tasks": 1, "written": 0})
    _collect(conn, prod)
    assert acting.undo(conn, prod, token=TOK, now=T0 + timedelta(hours=30))["undo"] == "expired"
    out = acting.undo(conn, prod, token=TOK, now=T0 + timedelta(hours=1))
    assert (out["undo"], out["proposal"]) == ("requested", pid)


@pytest.mark.parametrize("tamper", ["request_id", "version", "token"])
def test_mismatched_or_malformed_answers_never_keep_an_undo_token(prod, qroot, tamper):
    conn = store.open_store(prod)
    pid, rid = _requested(conn, prod)
    doc = respond(qroot, rid, undo_token=TOK, counts={"tasks": 1})
    if tamper == "request_id":
        doc["request_id"] = "r999999-ffffffffffff"
    elif tamper == "version":
        doc["v"] = 1
    else:
        doc["undo_token"] = "bad token!"
    (qroot / "responses" / f"{rid}.json").write_text(json.dumps(doc))
    _collect(conn, prod)
    row = conn.execute("SELECT * FROM proposals WHERE id = ?", (pid,)).fetchone()
    assert row["undo_token"] is None
    if tamper == "request_id":                  # an answer naming another request is never even read
        assert row["status"] == "requested"
    else:
        assert row["status"] == "failed"
        assert row["code"] == ("unverified" if tamper == "token" else "response_mismatch")
        assert acting.report_text(row) == acting.NOT_DONE_UNSURE
    before = len(incoming(qroot))
    assert acting.undo(conn, prod, proposal_id=pid, now=T0 + timedelta(hours=1))["undo"] == "not_undoable"
    assert acting.undo(conn, prod, token=TOK, now=T0 + timedelta(hours=1))["undo"] == "unknown"
    assert len(incoming(qroot)) == before


def test_other_failed_rows_stay_not_undoable(prod, qroot):
    conn = store.open_store(prod)
    pid = _executed(conn, status="failed", code="timeout")
    assert acting.undo(conn, prod, proposal_id=pid, now=T0 + timedelta(hours=1))["undo"] == "not_undoable"
    # a failed / unverified row with a token planted on the proposal itself (no kept handle) is not undoable either
    planted = _executed(conn, status="failed", code="unverified", token="tok_" + "d" * 20)
    assert acting.undo(conn, prod, proposal_id=planted, now=T0 + timedelta(hours=1))["undo"] == "not_undoable"
    assert incoming(qroot) == []


# ---------- no discretionary reconcile reads under HOLD / STOP ----------

def _interrupted(fake, tmp_path, monkeypatch):
    """A runner that died after its first write leaves a ``started`` row; the next tick marks it interrupted."""
    monkeypatch.setenv("TODOIST_API_TOKEN", TOKEN)
    data, control = hands_env(tmp_path, fake.base_url)
    root = executor.queue_root(data)
    a = fake.add("task-001", due_date="2026-01-05")
    doc = protocol.build_request(TYPE, [{"id": a["id"], "seen": protocol.fingerprint(a), "due_date": "2026-02-03"}],
                                 request_id="request_0001", why_ref="proposal:1", origin_lane="personal",
                                 level="ask", now=NOW, evidence_sources=["todoist"])
    grant_for(data, doc)
    queue.enqueue(root, doc)

    class Dies(todoist.Adapter):
        def update_task(self, task_id, body):
            super().update_task(task_id, body)
            raise Crash()

    with pytest.raises(Crash):
        executor.run_once(now=NOW, data=data, adapter_factory=lambda c: Dies(c["todoist_base_url"], c.get("token")))
    return data, control


def _gets(fake):
    return [r for r in fake.requests if r[0] == "GET"]


def _phone_stop(control):
    (control / "HOLD").write_text(json.dumps({"v": 1, "by": "phone", "command": "stop", "set_at": NOW.isoformat(),
                                              "expires_at": None, "source": {}}))
    (control / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s0123456789abcd01", "at": NOW.isoformat(),
                                              "by": "phone", "command": "stop"}))


def _bad_stop(control):
    (control / "STOP").write_text("not a stop marker")


@pytest.mark.parametrize("pause", ["hold", "stop", "stop_invalid"])
def test_hands_tick_makes_no_reconcile_reads_under_hold_or_stop(tmp_path, monkeypatch, pause):
    with FakeTodoist() as fake:
        data, control = _interrupted(fake, tmp_path, monkeypatch)
        {"hold": write_cli_hold, "stop": _phone_stop, "stop_invalid": _bad_stop}[pause](control)
        gets, writes = len(_gets(fake)), len(posts(fake))
        out = executor.run_once(now=NOW + timedelta(minutes=1), data=data)
        assert out == {"failed": 1}                                     # answered from the journal, not reconciled
        assert len(_gets(fake)) == gets and len(posts(fake)) == writes   # no read, no write while paused
        assert executor.run_once(now=NOW + timedelta(minutes=2), data=data) == {}
        assert len(_gets(fake)) == gets
        # resumed (HOLD lifted; a valid STOP stays as the consent epoch): the pending read-only pass runs once
        (control / "HOLD").unlink(missing_ok=True)
        if pause == "stop_invalid":
            (control / "STOP").unlink()
        assert executor.run_once(now=NOW + timedelta(minutes=3), data=data) == {"reconciled": 1}
        assert len(_gets(fake)) == gets + 1 and len(posts(fake)) == writes
