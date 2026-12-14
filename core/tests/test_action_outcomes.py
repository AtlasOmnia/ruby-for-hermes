"""Action verification: close the edit-verification and reconciliation gaps of approved Todoist actions.

- a success receipt must carry complete counts (missing / partial / non-integer counts are refused), undo included;
- a write the provider rejected and the read-back shows unchanged is never "restored" with a same-value write;
- reconciliation after an unsure or interrupted request is read-only, proves the requested value from the journal,
  runs once from the hands tick, never consumes a grant, and never replaces a definitive verdict with missing evidence;
- queue write (Ruby side) and execute (Hands side) refuse a nonproduction Ruby workspace by direct config / sqlite
  read (Hands imports no Ruby module), before any grant is consumed;
- the hands profile package closure imports standalone, and the Ruby package ships the brain-side gate.

All tasks, ids and tokens are synthetic; Todoist is the in-memory double of ``test_planning_verify`` or 127.0.0.1 only.
"""
from __future__ import annotations

import ast
import inspect
import json
import shutil
import sqlite3
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from send_helpers import FakeTelegram

from fake_todoist import FakeTodoist
from test_planning_verify import NOW, TOKEN, Memory, checks, grant, hands, req, run
from ruby.hands import authority, executor, log, protocol, queue as hqueue

REPO = Path(__file__).resolve().parents[1]


class Crash(BaseException):
    """The executor process dies after a write landed (not an ``Exception``: nothing in the executor catches it)."""


def _firewall(workspace: Path, environment: str) -> None:
    (workspace / "collectors.json").write_text(json.dumps(
        {"schema": "ruby-collectors/v1", "firewall": {"environment": environment, "strict": True}}), "utf-8")


def _bind(workspace: Path, environment: str) -> None:
    conn = sqlite3.connect(workspace / ("ruby" + ".db"))
    conn.execute("CREATE TABLE planning_firewall_binding (id INTEGER PRIMARY KEY CHECK (id = 1), "
                 "environment TEXT NOT NULL, bound_at TEXT NOT NULL)")
    conn.execute("INSERT INTO planning_firewall_binding VALUES (1, ?, '2026-01-01T00:00:00-05:00')", (environment,))
    conn.commit()
    conn.close()


def _control(data: Path) -> Path:
    return executor.load_config(data)["control_dir"]


# ---------- 1. success receipts need complete, independent counts ----------

def test_executed_answer_with_missing_or_partial_write_counts_is_refused():
    from ruby import planning_verify
    row = {"request_id": "r000001-abcdefabcdef", "plan": json.dumps([{"id": "101"}, {"id": "102"}])}

    def answer(counts):
        return protocol.response(row["request_id"], status="executed", code="ok", ok=True, undo_token="t" * 20,
                                 counts=counts, now=NOW)

    assert planning_verify.response_verified(answer({"tasks": 2, "written": 2}), row) == (True, "ok")
    for counts in ({"tasks": 2}, {}, None, {"written": 2}, {"tasks": 2, "written": 1},
                   {"tasks": 2, "written": "2"}, {"tasks": True, "written": True}):
        assert planning_verify.response_verified(answer(counts), row) == (False, "unverified"), counts
    assert planning_verify.response_verified(dict(answer({"tasks": 2, "written": 2}), counts="2/2"), row) == \
        (False, "unverified")


@pytest.fixture
def brain(data_dir, tmp_path, monkeypatch):
    from acting_helpers import queue_dirs
    from ruby import paths, store
    from send_helpers import write_env
    root = queue_dirs(tmp_path / "hands" / "workspace" / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    paths.set_mode(data_dir, "pilot", by="t", now=NOW - timedelta(days=30))
    write_env(data_dir.parent)
    conn = store.open_store(data_dir)
    yield conn, data_dir, root
    conn.close()


def _proposal(conn, plan=None, action="todoist.reschedule"):
    from ruby import acting
    plan = plan or [{"id": "101", "seen": "0123456789abcdef", "due_date": "2026-11-30"}]
    return acting.create_proposal(conn, kind="judge", action_type=action, level="ask", plan=plan,
                                  origin_lane="personal", offer_id=None, now=NOW, reason_ref="todoist:101",
                                  evidence_sources=["todoist"])


def _answer(root, rid, status="executed", code="ok", ok=True, undo_token="tok_" + "a" * 20, counts=None):
    doc = protocol.response(rid, status=status, code=code, ok=ok, undo_token=undo_token, undo_expires_at=None,
                            counts={"tasks": 1, "written": 1} if counts is None else counts, now=NOW)
    hqueue.write_response(root, rid, doc)


def test_brain_records_no_execution_from_a_receipt_without_a_written_count(brain):
    from ruby import acting, paths
    conn, data, root = brain
    pid = _proposal(conn)
    assert acting.request(conn, data, pid, NOW) == "requested"
    rid = conn.execute("SELECT request_id FROM proposals WHERE id = ?", (pid,)).fetchone()[0]
    _answer(root, rid, counts={"tasks": 1})
    out = acting.collect(conn, data, paths.load_config(data), NOW + timedelta(minutes=1), transport=FakeTelegram())
    row = conn.execute("SELECT * FROM proposals WHERE id = ?", (pid,)).fetchone()
    assert out["executed"] == 0 and (row["status"], row["code"], row["undo_token"]) == ("failed", "unverified", None)
    assert acting.report_text(row) == acting.NOT_DONE_UNSURE


def test_undo_is_recorded_only_from_a_complete_receipt(brain):
    from ruby import acting, paths
    conn, data, root = brain
    cfg = paths.load_config(data)
    states = []
    for counts in ({"tasks": 1, "written": 0}, {"tasks": 1}, {"tasks": 1, "written": 1}):
        pid = _proposal(conn, plan=[{"id": str(200 + len(states)), "seen": "0123456789abcdef",
                                     "due_date": "2026-11-30"}])
        assert acting.request(conn, data, pid, NOW) == "requested"
        rid = conn.execute("SELECT request_id FROM proposals WHERE id = ?", (pid,)).fetchone()[0]
        _answer(root, rid, undo_token="tok_" + str(len(states)) * 20)
        acting.collect(conn, data, cfg, NOW + timedelta(minutes=1), transport=FakeTelegram())
        undo = acting.undo(conn, data, proposal_id=pid, now=NOW + timedelta(minutes=2))
        assert undo["undo"] == "requested"
        _answer(root, undo["request_id"], status="undone", code="undone", undo_token=None, counts=counts)
        acting.collect(conn, data, cfg, NOW + timedelta(minutes=3), transport=FakeTelegram())
        row = conn.execute("SELECT status, code FROM proposals WHERE id = ?", (pid,)).fetchone()
        states.append(tuple(row))
    assert states[0] == ("undo_refused", "unverified")
    assert states[1] == ("undo_refused", "unverified")
    assert states[2][0] == "undone"


# ---------- 2. no same-value restore of a rejected write ----------

def test_rejected_unchanged_write_is_not_restored_with_a_same_value_write(tmp_path):
    data = hands(tmp_path)
    mem = Memory({2: "fail_unapplied"})
    a, b = mem.add("a"), mem.add("b", due="2026-01-06")
    resp = run(data, req([a, b]), mem)
    assert (resp["status"], resp["code"]) == ("failed", "http_502")
    assert [tid for tid, _ in mem.posts] == ["a", "b", "a"]                 # forward a, forward b, restore a only
    assert mem.posts[2] == ("a", {"due_date": "2026-01-05"})
    assert mem.tasks["a"]["due"]["date"] == "2026-01-05" and mem.tasks["b"]["due"]["date"] == "2026-01-06"
    assert ("b", "rollback", "unchanged") in checks(data, "request_0001")
    assert ("a", "rollback", "restored") in checks(data, "request_0001")


def test_rejected_write_over_loopback_posts_once_per_task_plus_one_restore(tmp_path, monkeypatch):
    from ruby.hands import todoist
    data = hands(tmp_path)
    with FakeTodoist() as fake:
        (data / "hands.json").write_text(json.dumps({"todoist_base_url": fake.base_url,
                                                     "grant_source": {"chat_id": "424242",
                                                                      "user_ids": ["424242"]}}), "utf-8")
        first, second = fake.add("t1", due_date="2026-01-05"), fake.add("t2", due_date="2026-01-06")
        original = todoist.Adapter.update_task
        calls = []

        def fail_second(self, task_id, body):
            calls.append(task_id)
            if len(calls) == 2:
                fake.fail_next(502)
            return original(self, task_id, body)

        monkeypatch.setattr(todoist.Adapter, "update_task", fail_second)
        doc = req([first, second])
        grant(data, doc)
        conn = log.open_log(data)
        try:
            cfg = dict(executor.load_config(data), token=fake.token)
            resp = executor.process(conn, doc, now=NOW, config=cfg,
                                    adapter_factory=lambda c: todoist.Adapter(c["todoist_base_url"], c["token"]))
        finally:
            conn.close()
        assert (resp["status"], resp["code"]) == ("failed", "http_502")
        posts = [path.rsplit("/", 1)[-1] for method, path, _ in fake.requests if method == "POST"]
        assert posts == ["t1", "t2", "t1"]
        assert fake.tasks["t1"]["due"]["date"] == "2026-01-05" and fake.tasks["t2"]["due"]["date"] == "2026-01-06"


def test_landed_write_with_a_lost_answer_is_still_rolled_back(tmp_path):
    data = hands(tmp_path)
    mem = Memory({2: "timeout_after_apply"})
    a, b = mem.add("a"), mem.add("b", due="2026-01-06")
    resp = run(data, req([a, b]), mem)
    assert (resp["status"], resp["code"]) == ("failed", "timeout")
    assert [tid for tid, _ in mem.posts] == ["a", "b", "b", "a"]           # both landed: both are put back
    assert mem.tasks["a"]["due"]["date"] == "2026-01-05" and mem.tasks["b"]["due"]["date"] == "2026-01-06"


# ---------- 3. reconciliation after unsure / interrupted ----------

class CrashAfterFirstWrite(Memory):
    def update_task(self, tid, body):
        super().update_task(tid, body)
        raise Crash()


def test_interrupted_request_is_reconciled_read_only_against_the_requested_values(tmp_path):
    data = hands(tmp_path)
    mem = CrashAfterFirstWrite()
    a, b = mem.add("a"), mem.add("b", due="2026-01-06")
    doc = req([a, b])
    with pytest.raises(Crash):
        run(data, doc, mem)
    conn = log.open_log(data)
    cfg = dict(executor.load_config(data), token=TOKEN)
    try:
        assert log.get_by_request(conn, "request_0001")["status"] == "started"
        posts, gets = len(mem.posts), mem.gets
        assert executor.reconcile_request(conn, "request_0001", now=NOW, adapter_factory=lambda _c: mem,
                                          config=cfg) == {"request_id": "request_0001", "reconcile": "in_flight"}
        assert mem.gets == gets                                             # a started row is never read against
        resp = executor.process(conn, doc, now=NOW, adapter_factory=lambda _c: mem, config=cfg)
        assert (resp["status"], resp["code"]) == ("failed", "interrupted")
        out = executor.reconcile_request(conn, "request_0001", now=NOW, adapter_factory=lambda _c: mem, config=cfg)
        conn.commit()
    finally:
        conn.close()
    assert out["counts"] == {"tasks": 2, "prior": 1, "changed": 1, "unknown": 0}   # the answer shape is kept
    assert out["settled"] is False and len(mem.posts) == posts             # read-only: nothing re-sent or restored
    assert checks(data, "request_0001")[-2:] == [("a", "reconcile", "applied"), ("b", "reconcile", "prior")]


def test_hands_tick_reconciles_an_unsure_request_once_without_writes_or_grants(tmp_path, monkeypatch):
    data = hands(tmp_path)
    mem = Memory({1: "outage_after_apply"})
    a = mem.add("a")
    resp = run(data, req([a]), mem)
    assert (resp["status"], resp["code"]) == ("failed", "unverified")
    mem.get_down = False
    monkeypatch.setenv("TODOIST_API_TOKEN", TOKEN)
    grants = sorted((executor.queue_root(data) / "grants").rglob("*.json"))
    posts = len(mem.posts)
    executor.run_once(now=NOW + timedelta(minutes=1), data=data, adapter_factory=lambda _c: mem)
    assert ("a", "reconcile", "applied") in checks(data, "request_0001")   # committed by the tick
    gets = mem.gets
    executor.run_once(now=NOW + timedelta(minutes=2), data=data, adapter_factory=lambda _c: mem)
    assert mem.gets == gets                                                 # a complete pass is not repeated
    assert len(mem.posts) == posts
    assert sorted((executor.queue_root(data) / "grants").rglob("*.json")) == grants
    conn = log.open_log(data)
    try:
        assert tuple(conn.execute("SELECT status, code FROM actions WHERE request_id = 'request_0001'").fetchone()) \
            == ("failed", "unverified")                                     # the journal row itself is unchanged
    finally:
        conn.close()


def _record(tid, due, fp):
    return {"ref": f"todoist:{tid}", "due": due, "due_has_time": False, "fp": fp, "priority": "p4"}


def test_reconcile_pending_keeps_its_api_and_needs_every_planned_record_for_a_verdict(brain):
    from ruby import acting, planning_verify
    conn, data, _root = brain
    assert str(inspect.signature(planning_verify.reconcile_pending)) == "(conn, records: 'dict', *, now: 'datetime', " \
        "records_ok: 'bool' = True) -> 'list[dict]'"                       # policy logic calls this exact API
    plan = [{"id": "101", "seen": "0123456789abcdef", "due_date": "2026-11-30"},
            {"id": "102", "seen": "fedcba9876543210", "due_date": "2026-11-30"}]
    pid = _proposal(conn, plan=plan)
    assert acting.request(conn, data, pid, NOW) == "requested"
    conn.execute("UPDATE proposals SET status = 'failed', code = 'interrupted' WHERE id = ?", (pid,))
    one = {"todoist:101": _record("101", "2026-11-30", "1111111111111111")}  # a filtered / capped snapshot
    assert [o["verdict"] for o in planning_verify.reconcile_pending(conn, one, now=NOW)] == ["unknown"]
    both = dict(one, **{"todoist:102": _record("102", "2026-11-30", "2222222222222222")})
    assert [o["verdict"] for o in planning_verify.reconcile_pending(conn, both, now=NOW)] == ["applied"]
    assert [o["verdict"] for o in planning_verify.reconcile_pending(conn, both, now=NOW, records_ok=False)] == \
        ["unknown"]


# ---------- 4. nonproduction Ruby workspace: no queue write, no execution ----------

@pytest.mark.parametrize("setup, code", [
    (lambda w: _firewall(w, "demo"), "nonproduction_workspace"),
    (lambda w: _firewall(w, "synthetic"), "nonproduction_workspace"),
    (lambda w: _bind(w, "demo"), "nonproduction_workspace"),
    (lambda w: _bind(w, "production"), "store_policy_missing"),
    (lambda w: (w / "collectors.json").write_text("{not json", "utf-8"), "workspace_unreadable"),
])
def test_workspace_guard_reads_policy_and_binding_directly(tmp_path, setup, code):
    workspace = tmp_path / "ruby-workspace"
    workspace.mkdir()
    assert authority.workspace_live(workspace) == (True, "legacy")
    setup(workspace)
    assert authority.workspace_live(workspace) == (False, code)


def test_workspace_guard_admits_a_bound_production_workspace(tmp_path):
    workspace = tmp_path / "ruby-workspace"
    workspace.mkdir()
    _firewall(workspace, "production")
    _bind(workspace, "production")
    assert authority.workspace_live(workspace) == (True, "production")


def test_ruby_never_queues_or_grants_for_a_nonproduction_workspace(brain):
    from ruby import acting
    conn, data, root = brain
    _firewall(data, "demo")
    pid = _proposal(conn)
    source = {"chat_id": "424242", "message_id": "901", "user_id": "424242"}
    assert acting.request(conn, data, pid, NOW, grant_source=source) == "blocked"
    row = conn.execute("SELECT status, code, request_id FROM proposals WHERE id = ?", (pid,)).fetchone()
    assert tuple(row) == ("blocked", "nonproduction_workspace", None)
    assert not [p for p in root.rglob("*") if p.is_file()]                  # no request and no grant written
    (data / "collectors.json").unlink()
    assert acting.request(conn, data, pid, NOW) == "requested"              # legacy workspace: unchanged path


def test_ruby_queue_write_also_obeys_the_boundary_require_live_hook(brain, monkeypatch):
    """The real ``ruby.planning_boundary.require_live(data)`` runs on every queue write: a strict production policy whose
    collector config the boundary refuses (an undeclared harness seam) passes the Hands-side direct read, so only
    the actual boundary guard can block it — before any request or grant file is written."""
    from ruby import acting, planning_boundary
    conn, data, root = brain
    seen = []
    real = planning_boundary.require_live

    def spy(where):
        seen.append(where)
        return real(where)

    monkeypatch.setattr(planning_boundary, "require_live", spy)
    seam = {"schema": "ruby-collectors/v1", "todoist": {"base_url": "http://127.0.0.1:9/api/v1/"},
            "firewall": {"environment": "production", "strict": True}}
    (data / "collectors.json").write_text(json.dumps(seam), "utf-8")
    assert authority.workspace_live(data) == (True, "production")          # the direct read alone would admit it
    pid = _proposal(conn)
    source = {"chat_id": "424242", "message_id": "901", "user_id": "424242"}
    assert acting.request(conn, data, pid, NOW, grant_source=source) == "blocked"
    assert seen == [data] and not [p for p in root.rglob("*") if p.is_file()]   # no request, no grant
    assert conn.execute("SELECT code FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "boundary_denied"
    seam["todoist"] = {}                                                    # the live endpoint: boundary admits
    (data / "collectors.json").write_text(json.dumps(seam), "utf-8")
    assert acting.request(conn, data, pid, NOW) == "requested"
    assert seen == [data, data]


def test_hands_refuses_to_execute_for_a_nonproduction_workspace_before_consuming_the_grant(tmp_path):
    data = hands(tmp_path)
    _firewall(_control(data), "demo")
    mem = Memory()
    a = mem.add("a")
    resp = run(data, req([a]), mem)
    assert (resp["status"], resp["code"]) == ("refused", "nonproduction_workspace")
    assert mem.posts == [] and mem.gets == 0
    root = executor.queue_root(data)
    assert len(list((root / "grants").glob("*.json"))) == 1 and not list((root / "grants" / "used").glob("*"))


def test_hands_rechecks_the_workspace_right_before_the_first_write(tmp_path):
    data = hands(tmp_path)
    control = _control(data)

    class FlipOnRead(Memory):
        def get_task(self, tid):
            _firewall(control, "demo")                                      # provisioning changes mid-request
            return super().get_task(tid)

    mem = FlipOnRead()
    a = mem.add("a")
    resp = run(data, req([a]), mem)
    assert (resp["status"], resp["code"]) == ("refused", "nonproduction_workspace")
    assert mem.posts == []


def test_undo_of_an_executed_write_is_refused_for_a_nonproduction_workspace(tmp_path):
    """An undo is an external write too: a nonproduction workspace gets no Todoist read or write at all."""
    data = hands(tmp_path)
    mem = Memory()
    a = mem.add("a", priority=1)
    done = run(data, req([a], action="todoist.set_priority"), mem)
    assert done["status"] == "executed"
    _firewall(_control(data), "demo")
    posts, gets = len(mem.posts), mem.gets
    undo = protocol.build_undo(done["undo_token"], request_id="request_0002", why_ref="proposal:1",
                               now=NOW + timedelta(minutes=1))
    resp = run(data, undo, mem, now=NOW + timedelta(minutes=1))
    assert (resp["status"], resp["code"]) == ("refused", "nonproduction_workspace")
    assert (len(mem.posts), mem.gets) == (posts, gets) and mem.tasks["a"]["priority"] == 4


# ---------- 5. packaging ----------

def _imports(path: Path, rel: str) -> set[str]:
    """Absolute ``ruby.*`` modules a source file imports (relative imports resolved; lazy imports included)."""
    package = rel[:-3].replace("/", ".")
    if not rel.endswith("__init__.py"):
        package = package.rsplit(".", 1)[0]
    else:
        package = package[: -len(".__init__")]
    out = set()
    for node in ast.walk(ast.parse(path.read_text("utf-8"))):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".")
                parts = parts[: len(parts) - node.level + 1]
                base = ".".join(parts + ([node.module] if node.module else []))
            out.add(base)
            out |= {f"{base}.{a.name}" for a in node.names}
    return {m for m in out if m == "ruby" or m.startswith("ruby.")}


def _missing_closure(shipped: dict[str, Path]) -> set[str]:
    missing = set()
    for rel, path in shipped.items():
        if not rel.endswith(".py"):
            continue
        for module in _imports(path, rel):
            parts = module.replace(".", "/")
            candidates = (f"{parts}.py", f"{parts}/__init__.py")
            if any((REPO / c).is_file() for c in candidates) and not any(c in shipped for c in candidates):
                missing.add(f"{rel} -> {module}")
    return missing


def test_hands_profile_package_closure_is_complete_and_imports_standalone(tmp_path):
    import handsctl
    shipped = handsctl.sources()
    assert _missing_closure(shipped) == set()
    scripts = tmp_path / "scripts"
    for rel, src in shipped.items():
        (scripts / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, scripts / rel)
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from ruby.hands import executor, todoist, log; "
            "import ruby; print(ruby.__file__)")
    out = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(scripts)], cwd=tmp_path, capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-400:]
    assert out.stdout.strip().startswith(str(scripts))


def test_ruby_package_ships_the_brain_side_gate_and_needs_no_hands_only_module():
    import rubyctl
    shipped = rubyctl.sources()
    assert {"ruby/planning_verify.py", "ruby/acting.py", "ruby/hands/authority.py", "ruby/hands/protocol.py",
            "ruby/hands/queue.py"} <= set(shipped)
    hands_only = {m[:-3].replace("/", ".") for m in rubyctl.HANDS_ONLY}
    needs = {(rel, m) for rel, p in shipped.items() if rel.endswith(".py") for m in _imports(p, rel)}
    assert {(rel, m) for rel, m in needs if m in hands_only} == set()
