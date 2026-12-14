"""Action verification: independent postconditions for approved Todoist actions (Hands executor + Ruby brain side).

Every write is judged by a separate read-back, never by the provider's write answer; an unknown outcome is reported
as unverified and left untouched (no blind retry, no blind rollback); reconciliation is read-only and needs no grant.
All tasks, ids and tokens are synthetic; the Todoist doubles are in-memory or 127.0.0.1 only.
"""
from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from send_helpers import FakeTelegram

from fake_todoist import FakeTodoist
from ruby.hands import authority, executor, log, protocol, queue as hqueue
from ruby.hands.todoist import AdapterError

NOW = datetime(2026, 1, 2, 15, 0, tzinfo=timezone.utc)
TOKEN = "synthetic-test-token-not-a-credential"
SOURCE = {"chat_id": "424242", "user_ids": ["424242"]}


# ---------- in-memory Todoist double with scripted faults ----------

class Memory:
    """Task GET/POST double. ``faults`` maps a write ordinal (1-based) to a fault name; ``get_down`` fails reads."""

    def __init__(self, faults=None):
        self.tasks: dict[str, dict] = {}
        self.posts: list[tuple[str, dict]] = []
        self.gets = 0
        self.get_down = False
        self.faults = dict(faults or {})
        self._n = 0

    def add(self, tid, *, due="2026-01-05", priority=1, recurring=False):
        string = f"every monday starting {due}" if recurring else due
        self.tasks[tid] = {"id": tid, "content": "Synthetic task", "description": "", "priority": priority,
                           "checked": False, "deadline": None, "updated_at": "2026-01-01T00:00:00Z",
                           "due": {"date": due, "string": string, "is_recurring": recurring, "timezone": None,
                                   "lang": "en"}}
        return copy.deepcopy(self.tasks[tid])

    def _bump(self, task):
        self._n += 1
        task["updated_at"] = f"2026-01-02T00:00:{self._n:02d}Z"

    def _applied(self, tid, body):
        task = copy.deepcopy(self.tasks[tid])
        if "priority" in body:
            task["priority"] = body["priority"]
        elif "due_date" in body:
            task["due"] = {"date": body["due_date"], "string": body["due_date"], "is_recurring": False,
                           "timezone": None, "lang": "en"}
        elif "due_string" in body:
            value = body["due_string"]
            day = value[value.rfind(" starting ") + 10:][:10] if " starting " in value else None
            task["due"] = None if value == "no date" else {"date": day, "string": value, "is_recurring": True,
                                                            "timezone": None, "lang": "en"}
        self._bump(task)
        return task

    def get_task(self, tid):
        self.gets += 1
        if self.get_down:
            raise AdapterError("timeout")
        if tid not in self.tasks:
            raise AdapterError("http_404")
        return copy.deepcopy(self.tasks[tid])

    def update_task(self, tid, body):
        self.posts.append((tid, dict(body)))
        fault = self.faults.get(len(self.posts))
        if fault == "silent_drop":                 # claims success, nothing stored
            return self._applied(tid, body)
        if fault == "lie_restore":                 # claims restored, nothing stored
            return self._applied(tid, body)
        if fault == "fail_unapplied":              # 502 before anything changed
            raise AdapterError("http_502")
        if fault == "edit_first_then_fail":        # a user edit to task a lands, then this write is rejected
            self.tasks["a"]["content"] = "Edited elsewhere"
            self._bump(self.tasks["a"])
            raise AdapterError("http_502")
        if fault == "other_edit_timeout":          # someone else moved the date; our answer is lost
            self.tasks[tid]["due"] = dict(self.tasks[tid]["due"], date="2026-03-03", string="2026-03-03")
            self._bump(self.tasks[tid])
            raise AdapterError("timeout")
        self.tasks[tid] = self._applied(tid, body)
        if fault == "partial":                     # landed; the answer is a fragment
            return {"id": tid}
        if fault == "timeout_after_apply":
            raise AdapterError("timeout")
        if fault == "outage_after_apply":          # landed; answer and every later read are lost
            self.get_down = True
            raise AdapterError("timeout")
        if fault == "concurrent_content":          # landed together with an unrelated user edit
            self.tasks[tid]["content"] = "Edited elsewhere"
        return copy.deepcopy(self.tasks[tid])

    def forward_posts(self, tid, body):
        return sum(1 for t, b in self.posts if t == tid and b == body)


def hands(tmp_path: Path, budgets=None) -> Path:
    data = tmp_path / "profiles" / "ruby-hands" / "workspace"
    control = tmp_path / "profiles" / "ruby" / "workspace"
    data.mkdir(parents=True, exist_ok=True)
    control.mkdir(parents=True, exist_ok=True)
    (data / "hands.json").write_text(json.dumps({"todoist_base_url": "http://127.0.0.1:9/api/v1/",
                                                 "grant_source": SOURCE, "budgets": budgets or {}}), "utf-8")
    hqueue.ensure(executor.queue_root(data))
    return data


def req(tasks, *, action="todoist.reschedule", rid="request_0001", due="2026-02-03", priority=4, now=NOW):
    key = {"todoist.reschedule": ("due_date", due), "todoist.set_priority": ("priority", priority)}[action]
    items = [{"id": t["id"], "seen": protocol.fingerprint(t), key[0]: key[1]} for t in tasks]
    return protocol.build_request(action, items, request_id=rid, why_ref="proposal:1", origin_lane="personal",
                                  level="ask", now=now, evidence_sources=["todoist"])


def grant(data, doc, now=NOW):
    g = authority.build_grant(request_id=doc["request_id"], action_type=doc["action_type"], params=doc["params"],
                              source={"chat_id": "424242", "message_id": "901", "user_id": "424242"}, now=now)
    authority.write_grant(executor.queue_root(data), g)


def run(data, doc, mem, *, now=NOW, with_grant=True):
    if with_grant and doc["action_type"] in protocol.ALLOWLIST:
        grant(data, doc, now)
    conn = log.open_log(data)
    cfg = dict(executor.load_config(data), token=TOKEN)
    try:
        return executor.process(conn, doc, now=now, adapter_factory=lambda _c: mem, config=cfg)
    finally:
        conn.close()


def checks(data, rid):
    conn = log.open_log(data)
    try:
        return [tuple(r) for r in conn.execute("SELECT task_id, phase, verdict FROM planning_verify_checks "
                                               "WHERE request_id = ? ORDER BY id", (rid,))]
    finally:
        conn.close()


# ---------- executor: forward writes ----------

def test_success_needs_an_independent_readback_not_the_write_answer(tmp_path):
    data = hands(tmp_path)
    mem = Memory({1: "silent_drop"})
    a = mem.add("a")
    resp = run(data, req([a]), mem)
    assert resp["status"] == "failed" and resp["ok"] is False and resp["undo_token"] is None
    assert resp["code"] == "write_mismatch"
    assert mem.forward_posts("a", {"due_date": "2026-02-03"}) == 1          # never re-sent
    assert mem.tasks["a"]["due"]["date"] == "2026-01-05"


def test_verified_success_records_a_readback_check_per_task(tmp_path):
    data = hands(tmp_path)
    mem = Memory()
    a, b = mem.add("a"), mem.add("b", due="2026-01-06")
    resp = run(data, req([a, b]), mem)
    assert (resp["status"], resp["code"], resp["counts"]) == ("executed", "ok", {"tasks": 2, "written": 2})
    assert checks(data, "request_0001") == [("a", "write", "verified"), ("b", "write", "verified")]
    assert mem.gets >= 4                                                      # fresh read + read-back per task


def test_partial_write_answer_is_settled_by_readback(tmp_path):
    data = hands(tmp_path)
    mem = Memory({1: "partial"})
    a = mem.add("a", priority=1)
    resp = run(data, req([a], action="todoist.set_priority"), mem)
    assert (resp["status"], resp["code"]) == ("executed", "ok")
    assert mem.tasks["a"]["priority"] == 4 and len(mem.posts) == 1


def test_unrelated_edit_landing_with_the_write_fails_and_restores_only_the_target(tmp_path):
    data = hands(tmp_path)
    mem = Memory({1: "concurrent_content"})
    a = mem.add("a")
    resp = run(data, req([a]), mem)
    assert (resp["status"], resp["code"]) == ("failed", "concurrent_edit")
    assert mem.tasks["a"]["due"]["date"] == "2026-01-05"
    assert mem.tasks["a"]["content"] == "Edited elsewhere"                    # the user's edit survives
    assert [b for _, b in mem.posts] == [{"due_date": "2026-02-03"}, {"due_date": "2026-01-05"}]


def test_lost_answer_for_a_landed_write_is_reconciled_by_readback_without_retry(tmp_path):
    data = hands(tmp_path)
    mem = Memory({1: "timeout_after_apply"})
    a = mem.add("a")
    resp = run(data, req([a]), mem)
    assert (resp["status"], resp["code"]) == ("failed", "timeout")
    assert mem.forward_posts("a", {"due_date": "2026-02-03"}) == 1
    assert mem.tasks["a"]["due"]["date"] == "2026-01-05"                      # verified restore
    assert checks(data, "request_0001") == [("a", "write", "applied"), ("a", "rollback", "restored")]


def test_outage_after_write_is_unverified_and_never_blindly_rolled_back(tmp_path):
    data = hands(tmp_path)
    mem = Memory({1: "outage_after_apply"})
    a = mem.add("a")
    resp = run(data, req([a]), mem)
    assert (resp["status"], resp["code"], resp["ok"]) == ("failed", "unverified", False)
    assert resp["counts"] == {"tasks": 1, "written": 0, "unverified": 1}
    assert len(mem.posts) == 1                                                # no retry, no unguarded restore
    assert checks(data, "request_0001") == [("a", "write", "unknown")]


def test_ambiguous_state_after_a_lost_answer_is_left_alone(tmp_path):
    data = hands(tmp_path)
    mem = Memory({1: "other_edit_timeout"})
    a = mem.add("a")
    resp = run(data, req([a]), mem)
    assert (resp["status"], resp["code"]) == ("failed", "unverified")
    assert len(mem.posts) == 1 and mem.tasks["a"]["due"]["date"] == "2026-03-03"


def test_rollback_never_overwrites_a_task_edited_after_its_readback(tmp_path):
    data = hands(tmp_path)
    mem = Memory({2: "edit_first_then_fail"})
    a, b = mem.add("a"), mem.add("b", due="2026-01-06")
    resp = run(data, req([a, b]), mem)
    assert (resp["status"], resp["code"]) == ("failed", "unverified")
    assert [t for t, _ in mem.posts].count("a") == 1                          # forward write only
    assert mem.tasks["a"]["content"] == "Edited elsewhere"
    assert ("a", "rollback", "skipped_drift") in checks(data, "request_0001")


def test_rejected_write_rolls_back_verified_tasks_and_keeps_the_provider_code(tmp_path):
    data = hands(tmp_path)
    mem = Memory({2: "fail_unapplied"})
    a, b = mem.add("a"), mem.add("b", due="2026-01-06")
    resp = run(data, req([a, b]), mem)
    assert (resp["status"], resp["code"]) == ("failed", "http_502")
    assert mem.tasks["a"]["due"]["date"] == "2026-01-05" and mem.tasks["b"]["due"]["date"] == "2026-01-06"
    assert mem.forward_posts("b", {"due_date": "2026-02-03"}) == 1


def test_unverified_request_is_answered_once_and_needs_a_new_grant(tmp_path):
    data = hands(tmp_path)
    mem = Memory({1: "outage_after_apply"})
    a = mem.add("a")
    doc = req([a])
    first = run(data, doc, mem)
    mem.get_down = False
    again = run(data, doc, mem, with_grant=False)
    assert again == first and len(mem.posts) == 1                            # stored answer, no second attempt
    fresh = req([mem.tasks["a"]], rid="request_0002")
    refused = run(data, fresh, mem, with_grant=False)
    assert (refused["status"], refused["code"]) == ("refused", "no_grant") and len(mem.posts) == 1


def test_unverified_writes_still_count_against_the_budget(tmp_path):
    data = hands(tmp_path, {"todoist.reschedule": {"requests_per_day": 1, "tasks_per_day": 5}})
    mem = Memory({1: "outage_after_apply"})
    a = mem.add("a")
    assert run(data, req([a]), mem)["code"] == "unverified"
    mem.get_down = False
    b = mem.add("b")
    second = run(data, req([b], rid="request_0002"), mem)
    assert (second["status"], second["code"]) == ("rejected", "budget") and len(mem.posts) == 1


# ---------- executor: undo ----------

def _executed(tmp_path, faults):
    data = hands(tmp_path)
    mem = Memory()
    a = mem.add("a", priority=1)
    done = run(data, req([a], action="todoist.set_priority"), mem)
    assert done["status"] == "executed"
    mem.faults = {len(mem.posts) + k: v for k, v in faults.items()}
    later = NOW + timedelta(minutes=5)
    undo = protocol.build_undo(done["undo_token"], request_id="request_0009", why_ref="proposal:1", now=later)
    return data, mem, done, run(data, undo, mem, now=later)


def test_undo_is_undone_only_after_a_readback_shows_the_prior_value(tmp_path):
    data, mem, done, resp = _executed(tmp_path, {1: "lie_restore"})
    assert resp["status"] == "failed" and resp["code"] == "write_mismatch"
    assert mem.tasks["a"]["priority"] == 4
    conn = log.open_log(data)
    assert log.get_by_request(conn, "request_0001")["status"] == "executed"   # still undoable, not "undone"
    conn.close()


def test_undo_outage_is_unverified_without_retry(tmp_path):
    data, mem, done, resp = _executed(tmp_path, {1: "outage_after_apply"})
    assert (resp["status"], resp["code"]) == ("failed", "unverified")
    assert mem.forward_posts("a", {"priority": 1}) == 1


def test_verified_undo_still_marks_the_original_undone(tmp_path):
    data, mem, done, resp = _executed(tmp_path, {1: "partial"})
    assert (resp["status"], resp["code"]) == ("undone", "undone") and mem.tasks["a"]["priority"] == 1
    assert ("a", "undo", "verified") in checks(data, "request_0009")


# ---------- executor: read-only reconciliation for the parent ----------

def test_reconcile_request_reads_only_and_classifies_each_task(tmp_path):
    data = hands(tmp_path)
    mem = Memory({1: "outage_after_apply"})
    a = mem.add("a")
    resp = run(data, req([a]), mem)
    assert resp["code"] == "unverified"
    mem.get_down = False
    posts, grants = len(mem.posts), sorted((executor.queue_root(data) / "grants").rglob("*.json"))
    conn = log.open_log(data)
    try:
        cfg = dict(executor.load_config(data), token=TOKEN)
        out = executor.reconcile_request(conn, "request_0001", now=NOW + timedelta(minutes=1),
                                         adapter_factory=lambda _c: mem, config=cfg)
        assert out == {"request_id": "request_0001", "status": "failed", "code": "unverified",
                       "counts": {"tasks": 1, "prior": 0, "changed": 1, "unknown": 0}, "settled": False}
        mem.tasks["a"]["due"] = dict(mem.tasks["a"]["due"], date="2026-01-05", string="2026-01-05")
        out2 = executor.reconcile_request(conn, "request_0001", now=NOW + timedelta(minutes=2),
                                          adapter_factory=lambda _c: mem, config=cfg)
        assert out2["counts"]["prior"] == 1 and out2["settled"] is True
        assert executor.reconcile_request(conn, "nope_00000", now=NOW, adapter_factory=lambda _c: mem,
                                          config=cfg) == {"request_id": "nope_00000", "reconcile": "unknown_request"}
    finally:
        conn.close()
    assert len(mem.posts) == posts
    assert sorted((executor.queue_root(data) / "grants").rglob("*.json")) == grants


def test_loopback_executor_end_to_end_with_readback(tmp_path):
    data = hands(tmp_path)
    with FakeTodoist() as fake:
        (data / "hands.json").write_text(json.dumps({"todoist_base_url": fake.base_url, "grant_source": SOURCE}),
                                         "utf-8")
        task = fake.add("t1", due_date="2026-01-05")
        doc = req([task])
        grant(data, doc)
        conn = log.open_log(data)
        try:
            from ruby.hands import todoist
            cfg = dict(executor.load_config(data), token=fake.token)
            resp = executor.process(conn, doc, now=NOW, config=cfg,
                                    adapter_factory=lambda c: todoist.Adapter(c["todoist_base_url"], c["token"]))
        finally:
            conn.close()
        assert resp["status"] == "executed"
        methods = [m for m, _, _ in fake.requests]
        assert methods == ["GET", "POST", "GET"]                              # fresh read, write, read-back


# ---------- brain side ----------

@pytest.fixture
def brain(data_dir, tmp_path, monkeypatch):
    from acting_helpers import queue_dirs
    from ruby import paths, store
    from send_helpers import write_env
    root = queue_dirs(tmp_path / "hands" / "workspace" / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    paths.set_mode(data_dir, "pilot", by="t", now=NOW - timedelta(days=30))
    write_env(data_dir.parent)
    return store.open_store(data_dir), data_dir, root


def _requested(conn, data, plan=None, level="act", action="todoist.reschedule"):
    from ruby import acting
    plan = plan or [{"id": "101", "seen": "0123456789abcdef", "due_date": "2026-11-30"}]
    pid = acting.create_proposal(conn, kind="judge", action_type=action, level=level, plan=plan,
                                 origin_lane="personal", offer_id=None, now=NOW, reason_ref="todoist:101",
                                 evidence_sources=["todoist"])
    assert acting.request(conn, data, pid, NOW) == "requested"
    return pid, conn.execute("SELECT request_id FROM proposals WHERE id = ?", (pid,)).fetchone()[0]


def _respond(root, rid, **kw):
    doc = protocol.response(rid, status=kw.pop("status", "executed"), code=kw.pop("code", "ok"),
                            ok=kw.pop("ok", True), undo_token=kw.pop("undo_token", "tok_" + "a" * 20),
                            undo_expires_at=None, counts=kw.pop("counts", {"tasks": 1, "written": 1}), now=NOW)
    doc.update(kw)
    hqueue.write_response(root, rid, doc)


def test_brain_refuses_an_executed_claim_without_full_verified_counts(brain):
    from ruby import acting, paths
    conn, data, root = brain
    pid, rid = _requested(conn, data)
    _respond(root, rid, counts={"tasks": 1, "written": 0})
    out = acting.collect(conn, data, paths.load_config(data), NOW + timedelta(minutes=1), transport=FakeTelegram())
    row = conn.execute("SELECT * FROM proposals WHERE id = ?", (pid,)).fetchone()
    assert out["executed"] == 0 and (row["status"], row["code"]) == ("failed", "unverified")
    assert row["undo_token"] is None
    assert acting.report_text(row) == acting.NOT_DONE_UNSURE


def test_response_check_binds_request_version_and_counts():
    from ruby import planning_verify
    row = {"request_id": "r000001-abcdefabcdef", "plan": json.dumps([{"id": "101"}, {"id": "102"}])}
    good = protocol.response(row["request_id"], status="executed", code="ok", ok=True, undo_token="t" * 20,
                             counts={"tasks": 2, "written": 2}, now=NOW)
    assert planning_verify.response_verified(good, row) == (True, "ok")
    assert planning_verify.response_verified(dict(good, request_id="r999999-forged00000"), row) == \
        (False, "response_mismatch")
    assert planning_verify.response_verified(dict(good, v=1), row) == (False, "response_mismatch")
    assert planning_verify.response_verified(dict(good, counts={"tasks": 1, "written": 1}), row) == (False, "unverified")
    assert planning_verify.response_verified(dict(good, undo_token=None), row) == (False, "unverified")
    assert planning_verify.response_verified(dict(good, ok=False), row) == (False, "unverified")


def test_hands_unverified_code_is_reported_as_unsure(brain):
    from ruby import acting, paths
    conn, data, root = brain
    pid, rid = _requested(conn, data)
    _respond(root, rid, status="failed", code="unverified", ok=False, undo_token=None,
             counts={"tasks": 1, "written": 0, "unverified": 1})
    acting.collect(conn, data, paths.load_config(data), NOW + timedelta(minutes=1), transport=FakeTelegram())
    row = conn.execute("SELECT * FROM proposals WHERE id = ?", (pid,)).fetchone()
    assert row["code"] == "unverified" and acting.report_text(row) == acting.NOT_DONE_UNSURE


def test_brain_verified_executed_response_still_executes(brain):
    from ruby import acting, paths
    conn, data, root = brain
    pid, rid = _requested(conn, data)
    _respond(root, rid)
    out = acting.collect(conn, data, paths.load_config(data), NOW + timedelta(minutes=1), transport=FakeTelegram())
    assert out["executed"] == 1
    assert conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "executed"


def _record(tid, due, fp, priority="p4"):
    return {"ref": f"todoist:{tid}", "due": due, "due_has_time": False, "fp": fp, "priority": priority}


def test_reconcile_proposal_classifies_from_collector_records_read_only(brain):
    from ruby import planning_verify
    conn, data, root = brain
    plan = [{"id": "101", "seen": "0123456789abcdef", "due_date": "2026-11-30"},
            {"id": "102", "seen": "fedcba9876543210", "due_date": "2026-11-30"}]
    pid, rid = _requested(conn, data, plan=plan)
    conn.execute("UPDATE proposals SET status = 'failed', code = 'unverified' WHERE id = ?", (pid,))
    before = sorted(p.name for p in root.rglob("*") if p.is_file())
    recs = {"todoist:101": _record("101", "2026-11-30", "1111111111111111"),
            "todoist:102": _record("102", "2026-11-20", "fedcba9876543210")}
    out = planning_verify.reconcile_proposal(conn, pid, recs, now=NOW)
    assert out == {"proposal": pid, "request_id": rid, "verdict": "partial",
                   "counts": {"applied": 1, "not_applied": 1, "drift": 0, "unknown": 0}}
    assert planning_verify.reconcile_proposal(conn, pid, recs, now=NOW) == out          # idempotent
    assert conn.execute("SELECT count(*) FROM planning_verify_reconcile").fetchone()[0] == 1
    assert planning_verify.reconcile_proposal(conn, pid, {}, now=NOW)["verdict"] == "unknown"
    assert planning_verify.reconcile_proposal(conn, pid, recs, now=NOW, records_ok=False)["verdict"] == "unknown"
    drift = dict(recs, **{"todoist:102": _record("102", "2026-12-09", "2222222222222222")})
    assert planning_verify.reconcile_proposal(conn, pid, drift, now=NOW)["verdict"] == "drift"
    assert sorted(p.name for p in root.rglob("*") if p.is_file()) == before        # nothing queued, no grant


def test_reconcile_pending_covers_unsure_and_executed_and_never_commits(brain):
    from ruby import planning_verify
    conn, data, root = brain
    p1, _ = _requested(conn, data)
    conn.execute("UPDATE proposals SET status = 'failed', code = 'partial_restored' WHERE id = ?", (p1,))
    p2, _ = _requested(conn, data, plan=[{"id": "103", "seen": "0123456789abcdef", "priority": 4}],
                       action="todoist.set_priority")
    conn.execute("UPDATE proposals SET status = 'executed' WHERE id = ?", (p2,))
    p3, _ = _requested(conn, data, plan=[{"id": "104", "seen": "0123456789abcdef", "due_date": "2026-11-30"}])
    conn.execute("UPDATE proposals SET status = 'failed', code = 'http_502' WHERE id = ?", (p3,))
    recs = {"todoist:101": _record("101", "2026-11-20", "0123456789abcdef"),
            "todoist:103": _record("103", "2026-11-20", "3333333333333333", priority="p1")}
    conn.execute("BEGIN")
    out = planning_verify.reconcile_pending(conn, recs, now=NOW + timedelta(hours=1))
    assert {o["proposal"]: o["verdict"] for o in out} == {p1: "not_applied", p2: "applied"}
    assert planning_verify.VERDICT_TEXT["unknown"].startswith("I could not confirm")
    assert conn.in_transaction                         # the caller owns the transaction: nothing was committed
    conn.execute("ROLLBACK")
    assert conn.execute("SELECT count(*) FROM sqlite_master WHERE name = 'planning_verify_reconcile'").fetchone()[0] == 0
    assert planning_verify.reconcile_pending(conn, recs, now=NOW + timedelta(days=3)) == []   # outside the window
