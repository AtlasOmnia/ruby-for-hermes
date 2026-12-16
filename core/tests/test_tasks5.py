"""W5 tasks5: provider-neutral task intake through the public snapshot builder (``task_binding``) into planning.

Two synthetic non-Todoist workflows (the W4 ``boardly`` / ``listwise`` adapters) run ``snapshot.build(...,
task_binding=...)`` -> ``commitments.observe`` -> ``planning_policy.fresh_snapshot`` -> ``task_sources.sync_snapshot``
-> ledger / outlook / prompt, the same order as ``judge_tick._Snap.collect`` plus the one parent line. Failed, partial,
timed-out, revoked and firewall-refused reads never imply completion. One real Hermes tool mapping (``kanban_list``) is
read through the installed public Hermes registry against a disposable board (skipped when it is not importable).
Offline: no Todoist, provider account, credential or network.
"""
from __future__ import annotations

import functools
import json
import os
import sys
import time

import pytest

import test_tasks4 as t4
from ruby import (commitments, judge, judge_tick, planning_dates, planning_policy, prompt, provider_choices, snapshot,
                  store, task_sources, validate)
from ruby.collectors import base, task_adapter
from ruby.collectors import config as ccfg_mod
from ruby import planning_firewall as firewall

NOW, LATER = t4.NOW, t4.LATER
LABEL_A = task_sources.source_label("boardly", t4.ACCOUNT_A)
LABEL_B = task_sources.source_label("listwise", t4.ACCOUNT_B)


def binding(which="a", answer=None, inv=None, timeout_s=10):
    key, account, mapping, bind_name, doc = {
        "a": ("boardly", t4.ACCOUNT_A, t4.MAP_A, t4.BIND_A, t4.doc_a),
        "b": ("listwise", t4.ACCOUNT_B, t4.MAP_B, t4.BIND_B, t4.doc_b)}[which]
    read = t4.FakeRead({bind_name: doc() if answer is None else answer})
    b = task_sources.bind(adapter=key, account=account, inventory=t4.inventory() if inv is None else inv,
                          mapping=mapping, read=read, timeout_s=timeout_s)
    return b, read


def build(b, now=NOW, cfg=None, collectors=None):
    return snapshot.build({} if cfg is None else cfg, now, collectors={} if collectors is None else collectors,
                          task_binding=b)


def plan(conn, snap, now, ccfg=None):
    """``judge_tick._Snap.collect``'s planning order, plus the parent line (``task_sources.sync_snapshot``)."""
    commitments.observe(conn, snap["records"], snap["coverage"], now, False)
    planning_policy.fresh_snapshot(conn, snap, now, ccfg={} if ccfg is None else ccfg)
    return task_sources.sync_snapshot(conn, snap, now)


def cov(snap, label):
    return next(c for c in snap["coverage"] if c["source"] == label)


def refs(snap, label):
    return {r["item_id"]: r["ref"] for r in snap["records"] if r["source"] == label}


@pytest.fixture
def conn(data_dir):
    c = store.open_store(data_dir)
    yield c
    c.close()


# ---------------------------------------------------------------- legacy + interface


def test_legacy_snapshot_is_unchanged_and_binding_is_keyword_only():
    rec = base.record("personal", "todoist", "todoist:1", base.stamp(NOW), title="Pay rent", due="2026-12-15")
    fns = {"todoist": lambda sec, now: base.Result([rec], base.coverage("todoist", True, None, 1))}
    a = snapshot.build({"todoist": {}}, NOW, collectors=fns)
    assert snapshot.build({"todoist": {}}, NOW, collectors=fns, task_binding=None) == a
    assert all("task_contract" not in c and "complete" not in c for c in a["coverage"])
    assert task_sources.sync_snapshot(None, a, NOW) == {}
    with pytest.raises(TypeError):
        snapshot.build({"todoist": {}}, NOW, fns, None)      # noqa: too-many-positional — keyword-only by design


def test_binding_is_validated_and_never_shows_the_account():
    b, _ = binding()
    assert t4.ACCOUNT_A not in repr(b) and b.label == LABEL_A
    for bad in ({"read": None}, {"mapping": {}}, {"account": " "}, {"timeout_s": 0}, {"inventory": None}):
        kw = dict(adapter="boardly", account=t4.ACCOUNT_A, inventory=t4.inventory(), mapping=t4.MAP_A, read=lambda *a,
                  **k: {}, timeout_s=10)
        kw.update(bad)
        with pytest.raises(task_sources.SourceError):
            task_sources.bind(**kw)


def test_wrong_binding_object_is_a_failed_source_not_a_read(conn):
    snap = build({"adapter": "boardly", "account": t4.ACCOUNT_A})
    c = cov(snap, "tasks")
    assert (c["ok"], c["error"], c["complete"]) == (False, "bad_task_binding", False) and snap["records"] == []
    assert plan(conn, snap, NOW) == {"tasks": {"error": "not_a_task_source"}}


# ---------------------------------------------------------------- two workflows end to end


def test_two_providers_flow_from_snapshot_into_planning_prompt_and_commitments(conn):
    ba, read_a = binding("a")
    bb, read_b = binding("b")
    sa, sb = build(ba), build(bb)
    assert len(read_a.calls) == len(read_b.calls) == 1 and read_a.calls[0]["account"] == t4.ACCOUNT_A
    for snap, label, n in ((sa, LABEL_A, 4), (sb, LABEL_B, 3)):
        c = cov(snap, label)
        assert (c["ok"], c["complete"], c["n"], c["task_contract"]) == (True, True, n, task_sources.CONTRACT)
        assert label in snapshot.ok_ref_prefixes(snap["coverage"]) and snap["skip_tick"] is False
        assert snap["freshness"][label] and snapshot.summary(snap)["total"] == n
        blob = json.dumps(snap)
        for needle in (t4.ACCOUNT_A, t4.ACCOUNT_B, t4.SECRET, "board-private-3", "private-owner@example.invalid"):
            assert needle not in blob
    assert plan(conn, sa, NOW)[LABEL_A]["new"] == 3 and plan(conn, sb, NOW)[LABEL_B]["new"] == 3
    led = t4.ledger(conn)
    ra, rb = refs(sa, LABEL_A), refs(sb, LABEL_B)
    assert led[ra["c-1"]]["title"] == "Renew library card" and led[ra["c-1"]]["kind"] == "task"
    assert led[rb["101"]]["lane"] == "work" and led[rb["102"]]["due_at"] == "2026-12-14T20:30:00+00:00"
    lines = json.dumps([dict(e) for e in planning_dates.entries(conn, NOW)], default=str)
    assert "Renew library card" in lines and "Call plumber" in lines
    # the judge prompt renders them like task records: ranked with the task list, no bookkeeping fields
    p = prompt.build(sa["records"] + sb["records"], NOW, band="weekday", facts=[])
    text = json.dumps(p.messages)
    assert "Renew library card" in text and "File expense report" in text and ra["c-1"] in text
    for needle in ("account_ref", "task_contract", task_sources.account_ref(t4.ACCOUNT_A), t4.ACCOUNT_A):
        assert needle not in text
    view = validate.model_view(next(r for r in sa["records"] if r["item_id"] == "c-1"))
    assert "account_ref" not in view and view["provider"] == "boardly"
    # feedback: the user's "by 7pm tomorrow" on each provider's item, then each completes it in its own provider
    assert t4.ask(conn, ra["c-2"], "personal", "tomorrow at 7pm", "m-1")["state"] == "open"
    assert t4.ask(conn, rb["102"], "personal", "in 2 hours", "m-2")["state"] == "open"
    done_a = t4.doc_a([c if c["cardId"] != "c-2" else {**c, "state": "done"} for c in t4.doc_a()["cards"]])
    done_b = t4.doc_b([e for e in t4.doc_b()["result"]["entries"] if e["uid"] != 102])
    sa2, sb2 = build(binding("a", done_a)[0], LATER), build(binding("b", done_b)[0], LATER)
    assert plan(conn, sa2, LATER)[LABEL_A]["closed"] == 1 and plan(conn, sb2, LATER)[LABEL_B]["closed"] == 1
    assert t4.commitment(conn, ra["c-2"]) == "kept" and t4.commitment(conn, rb["102"]) == "done"
    led = t4.ledger(conn)
    assert led[ra["c-2"]]["state"] == "done" and led[ra["c-2"]]["close_reason"] == "gone"
    assert led[ra["c-1"]]["state"] == "open" and led[rb["101"]]["state"] == "open"
    assert snapshot.decision_hash(sa2["records"]) != snapshot.decision_hash(sa["records"])


def _failures():
    yield "raises", binding("a", RuntimeError(t4.SECRET))[0], "RuntimeError"
    yield "partial", binding("a", t4.doc_a(complete=False))[0], "incomplete"
    yield "listwise_truncated", binding("b", t4.doc_b(truncated=True))[0], "incomplete"
    yield "malformed", binding("a", t4.doc_a([t4.card("c-1", "", "2026-12-14")]))[0], "bad_result"
    yield "revoked", binding("a", inv=t4.inventory(tools=(t4.BIND_B,)))[0], "capability_unavailable"


@pytest.mark.parametrize("name", ["raises", "partial", "listwise_truncated", "malformed", "revoked"])
def test_failed_partial_or_revoked_snapshot_never_implies_completion(conn, name):
    sa, sb = build(binding("a")[0]), build(binding("b")[0])
    plan(conn, sa, NOW)
    plan(conn, sb, NOW)
    ra, rb = refs(sa, LABEL_A), refs(sb, LABEL_B)
    t4.ask(conn, ra["c-2"], "personal", "tomorrow at 7pm", "m-5")
    t4.ask(conn, rb["102"], "personal", "in 2 hours", "m-6")
    before = t4.ledger(conn)
    _, b, code = next(f for f in _failures() if f[0] == name)
    snap = build(b, LATER)
    label = b.label
    c = cov(snap, label)
    assert (c["ok"], c["complete"], c["error"]) == (False, False, code) and snap["records"] == []
    assert label not in snapshot.ok_ref_prefixes(snap["coverage"])
    assert plan(conn, snap, LATER)[label]["skipped"] == 1
    assert t4.ledger(conn) == before
    assert t4.commitment(conn, ra["c-2"]) == "open" and t4.commitment(conn, rb["102"]) == "open"
    row = conn.execute("SELECT last_error FROM planning_dates_sources WHERE source = ?", (label,)).fetchone()
    assert row["last_error"] == code.lower() and t4.SECRET not in json.dumps(snap)
    if name == "revoked":
        assert b.read.calls == []


def test_ok_but_incomplete_coverage_vouches_for_nothing():
    c = {"source": LABEL_A, "ok": True, "error": None, "n": 0, "task_contract": task_sources.CONTRACT, "complete": False}
    assert snapshot.ok_ref_prefixes([c]) == set()
    assert snapshot.ok_ref_prefixes([{**c, "complete": True}]) == {LABEL_A}


def test_slow_reader_times_out_inside_the_snapshot(conn):
    def slow(binding, arguments, *, account, timeout):
        time.sleep(3)
        return t4.doc_a()
    b = task_sources.bind(adapter="boardly", account=t4.ACCOUNT_A, inventory=t4.inventory(), mapping=t4.MAP_A,
                          read=slow, timeout_s=0.2)
    t0 = time.monotonic()
    snap = build(b)
    assert time.monotonic() - t0 < 2.5
    c = cov(snap, LABEL_A)
    assert (c["ok"], c["complete"], c["error"]) == (False, False, "timeout")
    assert plan(conn, snap, NOW)[LABEL_A]["skipped"] == 1


def test_firewall_admits_a_task_binding_only_by_declaration():
    def cfg(sources):
        return ccfg_mod.parse({"firewall": {"environment": "synthetic", "sources": sources}})
    b, read = binding("a")
    refused = build(b, cfg=cfg({}))
    assert cov(refused, LABEL_A)["error"] == "firewall_refused" and read.calls == []
    b, read = binding("a")
    ok = build(b, cfg=cfg({"tasks": "synthetic"}))
    assert cov(ok, LABEL_A)["ok"] is True and len(read.calls) == 1
    b, read = binding("a")
    assert cov(build(b, cfg=cfg({"tasks": "production"})), LABEL_A)["error"] == "firewall_refused"


def test_real_judge_tick_collect_consumes_the_bound_snapshot(conn, data_dir, monkeypatch):
    """``judge_tick._Snap.collect`` unchanged, with the parent's one-keyword change simulated on ``snapshot.build``."""
    b, read = binding("a")
    monkeypatch.setattr(snapshot, "build", functools.partial(snapshot.build, task_binding=b))
    jcfg = judge.load_config(data_dir)
    rec = {}
    snapper = judge_tick._Snap(conn, rec, {}, {}, jcfg, "weekday")
    records, gate = snapper.collect(NOW)
    assert {r["source"] for r in records} == {LABEL_A} and len(read.calls) == 1
    assert any(c["source"] == LABEL_A and c["ok"] for c in rec["coverage"]["sources"])
    assert gate.wake and rec["snapshot_hash"]
    assert t4.ACCOUNT_A not in json.dumps(rec, default=str)


# ---------------------------------------------------------------- a real Hermes tool: kanban_list


def _hermes_kanban(tmp_path, monkeypatch):
    root = os.environ.get("HERMES_AGENT_DIR")
    if not root or not os.path.isdir(root):
        return None
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes-home"))
    monkeypatch.setenv("HERMES_KANBAN_DB", str(tmp_path / "kanban.db"))
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    monkeypatch.delenv("HERMES_KANBAN_BOARD", raising=False)
    (tmp_path / "hermes-home").mkdir()
    if root not in sys.path:
        monkeypatch.syspath_prepend(root)
    try:
        from hermes_cli import kanban_db
        from hermes_cli.kanban_db_connect import connect
        import tools.kanban_tools  # noqa: F401 — registers kanban_list
        from tools.registry import registry
    except Exception:  # noqa: BLE001
        return None
    return kanban_db, connect, registry


def test_real_hermes_kanban_list_through_snapshot_and_commitments(conn, tmp_path, monkeypatch):
    got = _hermes_kanban(tmp_path, monkeypatch)
    if got is None:
        pytest.skip("HERMES_AGENT_DIR kanban source not importable")
    kb, connect, registry = got
    board = connect()
    a = kb.create_task(board, title="Draft release notes", priority=2, triage=True)
    b_ = kb.create_task(board, title="Fix flaky test")
    calls = []

    def host_read(binding_name, arguments, *, account, timeout):       # the host owns dispatch; reviewed binding only
        assert binding_name == "kanban_list" and account == "default"
        calls.append(dict(arguments))
        out = registry.dispatch(binding_name, dict(arguments))
        return json.loads(out) if isinstance(out, str) else out

    inv = provider_choices.discover(registry=registry, gateway=None, model_routes={},
                                    adapters=[task_sources.HERMES_KANBAN_ADAPTER])
    assert task_sources.HERMES_KANBAN_KEY in inv["tasks"]

    def bound():
        return task_sources.bind(adapter=task_sources.HERMES_KANBAN_KEY, account="default", inventory=inv,
                                 mapping=task_sources.HERMES_KANBAN_LIST, read=host_read, timeout_s=20)
    snap = build(bound())
    label = bound().label
    c = cov(snap, label)
    assert (c["ok"], c["complete"], c["n"]) == (True, True, 2), c
    assert calls == [{"include_archived": False, "limit": 200}]
    by = {r["item_id"]: r for r in snap["records"]}
    assert by[a]["title"] == "Draft release notes" and by[a]["lane"] == "work" and "priority" not in by[a]
    assert by[a]["due"] is None and plan(conn, snap, NOW)[label]["undated"] == 2      # no due: no ledger item
    t4.ask(conn, by[b_]["ref"], "work", "tomorrow at 7pm", "m-k1")
    kb.complete_task(board, b_, summary="fixed")
    snap2 = build(bound(), LATER)
    assert {r["item_id"] for r in snap2["records"]} == {a}
    plan(conn, snap2, LATER)
    assert t4.commitment(conn, by[b_]["ref"]) == "kept"
    # a custom workflow column is an unreviewed completion value: the whole answer fails closed, nothing completes
    board.execute("UPDATE tasks SET status = 'qa' WHERE id = ?", (a,))
    board.commit()
    snap3 = build(bound(), LATER)
    assert cov(snap3, label)["error"] == "bad_completion" and snap3["records"] == []
    # revoked: the tool left the registry inventory -> not read, no fallback
    calls.clear()
    gone = provider_choices.discover(registry=None, gateway=None, model_routes={},
                                     adapters=[task_sources.HERMES_KANBAN_ADAPTER])
    snap4 = build(task_sources.bind(adapter=task_sources.HERMES_KANBAN_KEY, account="default", inventory=gone,
                                    mapping=task_sources.HERMES_KANBAN_LIST, read=host_read))
    assert cov(snap4, label)["error"] == "capability_unavailable" and calls == []
    board.close()


def test_neutral_task_metadata_and_work_location_are_both_removed():
    rec = dict(task_contract=task_sources.CONTRACT, lane="work", location="PRIVATE-ROOM",
               item_id="PRIVATE-ID", account_ref="PRIVATE-ACCOUNT", title="Review notes")
    before = rec.copy()
    assert validate.model_view(rec) == {"lane": "work", "title": "Review notes"}
    assert rec == before
