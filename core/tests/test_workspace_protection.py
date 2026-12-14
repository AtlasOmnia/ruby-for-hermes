"""The Hands-side direct workspace read agrees with the real boundary guard, before any external write.

- ``hands.authority.workspace_live`` (stdlib, no Ruby import) applies the real ``ruby-firewall/v1`` block schema and
  the real store binding (``(environment, strict)``, a pre-strict row counts as strict): a strict -> non-strict
  downgrade, a bound store that lost its policy and an invalid block are refused exactly where
  ``ruby.planning_boundary.require_live`` refuses them; it may only be stricter (an unreadable policy file);
- the brain fails closed when the boundary guard cannot be imported;
- a nonproduction workspace performs no external write, undo included (brain queue and Hands executor), while a
  production workspace under HOLD keeps its undo.

Synthetic ids and tokens only; Todoist is the in-memory double of ``test_planning_verify``.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import timedelta

import pytest

from test_action_outcomes import _answer, _control, _proposal, brain  # noqa: F401  (fixture)
from test_planning_verify import NOW, Memory, hands, req, run
from ruby import planning_boundary, planning_firewall as fw
from ruby.hands import authority, protocol

SOURCE = {"chat_id": "424242", "message_id": "901", "user_id": "424242"}


def _policy(workspace, block=None, **extra):
    doc = {"schema": "ruby-collectors/v1", **extra}
    if block is not None:
        doc["firewall"] = block
    (workspace / "collectors.json").write_text(json.dumps(doc), "utf-8")


def _bind(workspace, environment, strict=True):
    """The real binding writer (``planning_firewall.bind_store``) on ``<workspace>/ruby.db``."""
    conn = sqlite3.connect(workspace / ("ruby" + ".db"))
    try:
        fw.bind_store(conn, fw.Policy(environment=environment, strict=strict, sources={}), NOW)
        conn.commit()
    finally:
        conn.close()


def _bind_pre_strict(workspace, environment):
    """A binding row from before the ``strict`` column existed."""
    conn = sqlite3.connect(workspace / ("ruby" + ".db"))
    conn.execute("CREATE TABLE planning_firewall_binding (id INTEGER PRIMARY KEY CHECK (id = 1), "
                 "environment TEXT NOT NULL, bound_at TEXT NOT NULL)")
    conn.execute("INSERT INTO planning_firewall_binding VALUES (1, ?, '2026-01-01T00:00:00-05:00')", (environment,))
    conn.commit()
    conn.close()


def _real(workspace):
    try:
        return True, planning_boundary.require_live(workspace)
    except fw.FirewallError as exc:
        return False, exc.code


PROD = {"environment": "production", "strict": True}
LAX = {"environment": "production", "strict": False}

# (setup, real boundary code, hands code); ok-ness must agree
PARITY = [
    ("legacy", lambda w: None, "no_policy", "legacy"),
    ("strict_unbound", lambda w: _policy(w, PROD), "match", "production"),
    ("strict_bound", lambda w: (_policy(w, PROD), _bind(w, "production")), "match", "production"),
    ("lax_bound_lax", lambda w: (_policy(w, LAX), _bind(w, "production", strict=False)), "match", "production"),
    ("lax_bound_strict", lambda w: (_policy(w, LAX), _bind(w, "production")),
     "store_strict_downgrade", "store_strict_downgrade"),
    ("lax_bound_pre_strict", lambda w: (_policy(w, LAX), _bind_pre_strict(w, "production")),
     "store_strict_downgrade", "store_strict_downgrade"),
    ("bound_no_config", lambda w: _bind(w, "production"), "store_policy_missing", "store_policy_missing"),
    ("bound_no_block", lambda w: (_policy(w), _bind(w, "production")), "store_policy_missing",
     "store_policy_missing"),
    ("bound_demo", lambda w: (_policy(w, PROD), _bind(w, "demo")), "store_environment_mismatch",
     "nonproduction_workspace"),
    ("demo", lambda w: _policy(w, {"environment": "demo"}), "non_production_environment",
     "nonproduction_workspace"),
    ("strict_not_bool", lambda w: _policy(w, dict(PROD, strict="yes")), "firewall_config_invalid", "policy_invalid"),
    ("unknown_key", lambda w: _policy(w, dict(PROD, extra=1)), "firewall_config_invalid", "policy_invalid"),
    ("schema", lambda w: _policy(w, dict(PROD, schema="ruby-firewall/v0")), "firewall_config_invalid",
     "policy_invalid"),
    ("environment_case", lambda w: _policy(w, {"environment": "Production"}), "firewall_config_invalid",
     "policy_invalid"),
    ("sources", lambda w: _policy(w, dict(PROD, sources={"bills": "prod"})), "firewall_config_invalid",
     "policy_invalid"),
    ("block_null", lambda w: (w / "collectors.json").write_text(
        json.dumps({"schema": "ruby-collectors/v1", "firewall": None}), "utf-8"), "firewall_config_invalid",
     "policy_invalid"),
]


@pytest.mark.parametrize("name, setup, real_code, hands_code", PARITY, ids=[p[0] for p in PARITY])
def test_hands_direct_read_matches_the_real_boundary(tmp_path, name, setup, real_code, hands_code):
    workspace = tmp_path / "ruby-workspace"
    workspace.mkdir()
    setup(workspace)
    real_ok, code = _real(workspace)
    assert code == real_code
    assert authority.workspace_live(workspace) == (real_ok, hands_code)


def test_hands_direct_read_may_only_be_stricter_than_the_boundary(tmp_path):
    workspace = tmp_path / "ruby-workspace"
    workspace.mkdir()
    (workspace / "collectors.json").write_text("{not json", "utf-8")
    assert _real(workspace) == (True, "no_policy")                          # unbound: boundary treats it as legacy
    assert authority.workspace_live(workspace) == (False, "workspace_unreadable")


# ---------- brain: real guard, fail closed, no queue write ----------

def test_brain_fails_closed_when_the_boundary_guard_cannot_be_imported(brain, monkeypatch):
    import ruby
    from ruby import acting
    conn, data, root = brain
    monkeypatch.delattr(ruby, "planning_boundary")
    monkeypatch.setitem(sys.modules, "ruby.planning_boundary", None)            # import raises ImportError
    pid = _proposal(conn)
    assert acting.request(conn, data, pid, NOW, grant_source=SOURCE) == "blocked"
    assert conn.execute("SELECT code FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "boundary_denied"
    assert not [p for p in root.rglob("*") if p.is_file()]


def test_brain_strict_downgrade_blocks_before_any_request_or_grant(brain):
    from ruby import acting
    conn, data, root = brain
    _policy(data, PROD)
    assert planning_boundary.bind(conn, planning_boundary.policy(data), NOW) == "bound"   # real strict production binding
    _policy(data, LAX)
    pid = _proposal(conn)
    assert acting.request(conn, data, pid, NOW, grant_source=SOURCE) == "blocked"
    row = conn.execute("SELECT status, code, request_id FROM proposals WHERE id = ?", (pid,)).fetchone()
    assert tuple(row) == ("blocked", "store_strict_downgrade", None)
    assert not [p for p in root.rglob("*") if p.is_file()]
    _policy(data, PROD)
    assert acting.request(conn, data, pid, NOW) == "requested"              # real bound production: admitted


def _executed(conn, data, root):
    from ruby import acting, paths
    pid = _proposal(conn)
    assert acting.request(conn, data, pid, NOW) == "requested"
    rid = conn.execute("SELECT request_id FROM proposals WHERE id = ?", (pid,)).fetchone()[0]
    _answer(root, rid)
    from send_helpers import FakeTelegram
    acting.collect(conn, data, paths.load_config(data), NOW + timedelta(minutes=1), transport=FakeTelegram())
    assert conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "executed"
    return pid


def test_brain_never_queues_an_undo_for_a_nonproduction_workspace(brain):
    from ruby import acting
    conn, data, root = brain
    pid = _executed(conn, data, root)
    before = sorted(p.name for p in (root / "incoming").glob("*.json"))
    _policy(data, {"environment": "demo"})
    out = acting.undo(conn, data, proposal_id=pid, now=NOW + timedelta(minutes=2))
    from ruby import store
    from ruby.hands import protocol
    until = store.iso(NOW + timedelta(minutes=1, seconds=protocol.UNDO_WINDOW_S))
    assert out == {"undo": "blocked", "proposal": pid, "code": "nonproduction_workspace",
                   "until": until, "fix": acting.UNDO_FIX.format(code="nonproduction_workspace", until=until)}
    assert sorted(p.name for p in (root / "incoming").glob("*.json")) == before
    assert conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "executed"


def test_brain_production_undo_under_hold_is_still_queued(brain):
    from ruby import acting, paths
    conn, data, root = brain
    _policy(data, PROD)
    planning_boundary.bind(conn, planning_boundary.policy(data), NOW)
    pid = _executed(conn, data, root)
    paths.hold_path(data).write_text("held\n", "utf-8")
    out = acting.undo(conn, data, proposal_id=pid, now=NOW + timedelta(minutes=2))
    assert out["undo"] == "requested"
    assert (root / "incoming" / f"{out['request_id']}.json").is_file()


# ---------- hands: refused before any Todoist call; production HOLD undo kept ----------

def _done(tmp_path):
    data = hands(tmp_path)
    control = _control(data)
    _policy(control, PROD)
    _bind(control, "production")
    mem = Memory()
    a = mem.add("a", priority=1)
    done = run(data, req([a], action="todoist.set_priority"), mem)
    assert done["status"] == "executed"
    return data, control, mem, done


def _undo(done, minutes=1):
    return protocol.build_undo(done["undo_token"], request_id="request_0002", why_ref="proposal:1",
                               now=NOW + timedelta(minutes=minutes))


def test_hands_strict_downgrade_refuses_action_before_reading_or_consuming_the_grant(tmp_path):
    data = hands(tmp_path)
    control = _control(data)
    _policy(control, LAX)
    _bind(control, "production")
    mem = Memory()
    resp = run(data, req([mem.add("a")]), mem)
    assert (resp["status"], resp["code"]) == ("refused", "store_strict_downgrade")
    assert (mem.posts, mem.gets) == ([], 0)
    grants = data / "queue" / "grants"
    assert len(list(grants.glob("*.json"))) == 1 and not list((grants / "used").glob("*"))


def test_hands_rechecks_a_strict_downgrade_right_before_the_first_write(tmp_path):
    data = hands(tmp_path)
    control = _control(data)
    _policy(control, PROD)
    _bind(control, "production")

    class Downgrade(Memory):
        def get_task(self, tid):
            _policy(control, LAX)
            return super().get_task(tid)

    mem = Downgrade()
    resp = run(data, req([mem.add("a")]), mem)
    assert (resp["status"], resp["code"]) == ("refused", "store_strict_downgrade") and mem.posts == []


@pytest.mark.parametrize("flip, code", [
    (lambda c: _policy(c, LAX), "store_strict_downgrade"),
    (lambda c: (c / "collectors.json").unlink(), "store_policy_missing"),
    (lambda c: _policy(c, {"environment": "demo"}), "nonproduction_workspace"),
])
def test_hands_undo_is_refused_for_a_nonproduction_workspace_without_any_todoist_call(tmp_path, flip, code):
    data, control, mem, done = _done(tmp_path)
    flip(control)
    posts, gets = len(mem.posts), mem.gets
    resp = run(data, _undo(done), mem, now=NOW + timedelta(minutes=1))
    assert (resp["status"], resp["code"]) == ("refused", code)
    assert (len(mem.posts), mem.gets) == (posts, gets) and mem.tasks["a"]["priority"] == 4


def test_hands_undo_rechecks_the_workspace_right_before_the_first_write(tmp_path):
    data, control, mem, done = _done(tmp_path)
    posts = len(mem.posts)
    original = mem.get_task

    def get_task(tid):                                                      # provisioning changes mid-undo
        _policy(control, LAX)
        return original(tid)

    mem.get_task = get_task
    resp = run(data, _undo(done), mem, now=NOW + timedelta(minutes=1))
    assert (resp["status"], resp["code"]) == ("refused", "store_strict_downgrade")
    assert len(mem.posts) == posts and mem.tasks["a"]["priority"] == 4


def test_hands_production_undo_under_hold_still_restores(tmp_path):
    data, control, mem, done = _done(tmp_path)
    (control / authority.HOLD).write_text("held\n", "utf-8")
    assert authority.hold_state(control, NOW)[0] is True
    resp = run(data, _undo(done), mem, now=NOW + timedelta(minutes=1))
    assert (resp["status"], resp["code"]) == ("undone", "undone") and mem.tasks["a"]["priority"] == 1
