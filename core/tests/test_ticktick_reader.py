"""Offline scheduled TickTick reader, with only MCP and payload decoding replaced."""
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from conftest import et
from ruby import hermes_host, provider_setup as ps, snapshot, store, task_sources, tick
from ruby.collectors import base
from ruby.missions import permissions
from test_tick_snapshot import last_row, write_cfg

NOW = et(2026, 11, 23, 9)
OFF = dict(enabled=False, server=None, lane=None, configured=False)
ON = dict(enabled=True, server="tick-home", lane="personal", configured=True)
ITEM = dict(id="a1", title="Book checkup", due="2026-11-23", priority="p1", lane="personal")


@pytest.fixture
def setup(monkeypatch):
    from ruby import ticktick_setup
    mcp = SimpleNamespace(configured=Mock(return_value=True), read_today=Mock(return_value={"raw": []}))
    payload = SimpleNamespace(tasks=Mock(return_value=[ITEM]))
    monkeypatch.setitem(sys.modules, "ruby.ticktick_mcp", mcp)
    monkeypatch.setitem(sys.modules, "ruby.ticktick_payload", payload)
    return ticktick_setup, mcp, payload


def enable(api, data):
    return api.apply(data, enabled=True, server="tick-home", lane="personal", expected=OFF)


def test_hosted_todoist_cannot_replace_ticktick(data_dir, setup):
    from ruby import integrations
    api, _, _ = setup
    enable(api, data_dir)
    with pytest.raises(integrations.Refused, match="Another task reader"):
        integrations.plan(data_dir, ["todoist", "daily", "personal"])
    assert api.status(data_dir) == ON


def test_cli_status_and_stale(data_dir, setup, capsys):
    api, mcp, _ = setup
    assert api.main(["status"]) == 0 and json.loads(capsys.readouterr().out) == OFF
    assert not list(data_dir.iterdir()) and not mcp.configured.called
    with pytest.raises(SystemExit):
        api.main(["enable", "tick-home", "personal"])
    assert api.main(["enable", "tick-home", "personal", "--apply"]) == 0
    assert json.loads(capsys.readouterr().out) == ON == api.status(data_dir)
    permissions.check_file(data_dir / api.FILE_NAME)
    with pytest.raises(ps.SetupError, match="stale"):
        enable(api, data_dir)
    mcp.configured.return_value = False
    assert api.status(data_dir) == {**ON, "configured": False}
    assert api.main(["disable", "--apply"]) == 0 and json.loads(capsys.readouterr().out) == OFF
    assert not mcp.read_today.called
    with pytest.raises(ps.SetupError):
        enable(api, data_dir)


def test_scheduled_entrypoint_and_empty_window(data_dir, setup, monkeypatch, capsys):
    api, mcp, payload = setup
    enable(api, data_dir)
    built = []
    real = snapshot.build

    def capture(*args, **kw):
        assert isinstance(kw["task_binding"], task_sources.TaskBinding)
        built.append(real(*args, **kw))
        return built[-1]

    monkeypatch.setattr(snapshot, "build", capture)
    monkeypatch.setenv("RUBY_NOW", NOW.isoformat())
    assert hermes_host.main() == 0 and capsys.readouterr().out == ""
    mcp.read_today.assert_called_once_with("tick-home")
    payload.tasks.assert_called_once_with({"raw": []}, lane="personal", now=NOW)
    row = last_row(data_dir)
    assert json.loads(row["coverage"])["total"] == 1
    assert "Book checkup" not in str(row) and "tick-home" not in str(row)
    rec, = built[0]["records"]
    assert rec["provider"] == "ticktick" and rec["priority"] == "p1" and "fp" not in rec
    assert rec["ref"].startswith("task_") and not snapshot.ok_ref_prefixes(built[0]["coverage"])
    from ruby import actions
    proposal = {"action_type": "todoist.set_priority", "params": {"tasks": [{"ref": rec["ref"], "priority": "p2"}]}}
    assert not actions.check(proposal, refs={rec["ref"]: rec}, item=rec, today=NOW.date()).ok
    payload.tasks.return_value = []
    later = et(2026, 11, 23, 11)
    tick.run(now=later)
    assert built[1]["coverage"][0]["ok"] and not snapshot.ok_ref_prefixes(built[1]["coverage"])
    conn = store.open_store(data_dir)
    try:
        assert task_sources.sync_snapshot(conn, built[0], NOW)[rec["source"]]["seen"] == 1
        assert task_sources.sync_snapshot(conn, built[1], later)[rec["source"]]["closed"] == 0
        assert conn.execute("SELECT state FROM planning_dates_items").fetchone()[0] == "open"
    finally:
        conn.close()


@pytest.mark.parametrize("name", ["todoist", "reminders", "selected"])
def test_conflicts_in_both_orders(data_dir, setup, name):
    api, mcp, _ = setup
    if name == "selected":
        a = task_sources.HERMES_KANBAN_ADAPTER
        inv = {"tasks": {a.key: a}, "model": {}, "messages": {}}
        ps.select(data_dir, inv, "tasks", a.key, now=NOW)
    else:
        write_cfg(data_dir, {name: {}})
    with pytest.raises(ps.SetupError, match="tasks_conflict"):
        enable(api, data_dir)
    if name == "selected":
        (data_dir / ps.FILE_NAME).unlink()
    else:
        write_cfg(data_dir, {})
    enable(api, data_dir)
    if name == "selected":
        with pytest.raises(ps.SetupError, match="tasks_conflict"):
            ps.select(data_dir, inv, "tasks", a.key, now=NOW)
    else:
        write_cfg(data_dir, {name: {}})
        legacy = Mock()
        assert tick.run(now=NOW, collectors={name: legacy})["decision"] == "held"
        legacy.assert_not_called()
    mcp.read_today.assert_not_called()


@pytest.mark.parametrize("env,source", [("synthetic", "synthetic"), ("demo", "demo"), ("production", None)])
def test_firewall(data_dir, setup, env, source):
    api, mcp, _ = setup
    enable(api, data_dir)
    write_cfg(data_dir, {"firewall": {"environment": env, "sources": {"tasks": source} if source else {}}})
    tick.run(now=NOW)
    mcp.read_today.assert_not_called()


def test_failure_keeps_other_sources(data_dir, setup):
    api, mcp, _ = setup
    enable(api, data_dir)
    write_cfg(data_dir, {"weather": {}, "todoist": {"enabled": False}})
    mcp.read_today.side_effect = ValueError("sensitive")
    w = Mock(return_value=base.Result([], base.coverage("weather", True, None, 0)))
    rec = tick.run(now=NOW, collectors={"weather": w})
    w.assert_called_once()
    task, weather = rec["coverage"]["sources"]
    assert weather["ok"] and not task["ok"] and "sensitive" not in str(rec)


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes")
def test_unsafe_settings(data_dir, setup):
    api, mcp, _ = setup
    enable(api, data_dir)
    (data_dir / api.FILE_NAME).chmod(0o644)
    with pytest.raises(ps.SetupError):
        api.status(data_dir)
    assert tick.run(now=NOW)["decision"] == "held"
    mcp.read_today.assert_not_called()


@pytest.mark.parametrize("role", ["tasks", "all"])
def test_generic_disconnect_and_legacy_holds(data_dir, setup, role):
    from ruby import almanac_setup
    api, mcp, _ = setup
    write_cfg(data_dir, {"todoist": {}})
    ps._write_bytes(data_dir, "todoist-disconnected", b"held\n")
    enable(api, data_dir)
    with pytest.raises(ps.SetupError, match="tasks_conflict"):
        almanac_setup.resume_collector(data_dir, "todoist")
    assert ps.disconnect(data_dir, role)["removed"] == ["tasks"]
    assert api.status(data_dir) == OFF
    legacy = Mock()
    tick.run(now=NOW, collectors={"todoist": legacy})
    legacy.assert_not_called()
    mcp.read_today.assert_not_called()


def test_judged_window_is_positive_evidence_only(data_dir, setup):
    from judge_helpers import make_router, ready_script
    api, mcp, payload = setup
    write_cfg(data_dir, {"firewall": {"environment": "production", "sources": {"tasks": "production"}}})
    enable(api, data_dir)
    for hour, items in [(9, [ITEM]), (11, [])]:
        payload.tasks.return_value = items
        router, _, clock = make_router(ready_script())
        rec = tick.run(now=NOW.replace(hour=hour), judge_router=router, clock=clock.monotonic)
        assert rec["coverage"]["sources"][0]["n"] == len(items)
        conn = store.open_store(data_dir)
        try:
            assert conn.execute("SELECT state FROM planning_dates_items").fetchone()[0] == "open"
        finally:
            conn.close()
    assert mcp.read_today.call_count == 2


def test_mid_read_revoke_discards_answer(data_dir, setup):
    api, mcp, _ = setup
    enable(api, data_dir)

    def revoke(server):
        api.apply(data_dir, enabled=False, server="", lane="", expected=ON)
        return []

    mcp.read_today.side_effect = revoke
    rec = tick.run(now=NOW)
    assert not rec["coverage"]["sources"][0]["ok"] and rec["coverage"]["total"] == 0
    assert api.status(data_dir) == OFF


def test_unconfigured_never_reads(data_dir, setup):
    api, mcp, _ = setup
    enable(api, data_dir)
    mcp.configured.return_value = False
    rec = tick.run(now=NOW)
    assert not rec["coverage"]["sources"][0]["ok"]
    mcp.read_today.assert_not_called()


def test_partial_coverage_is_not_a_clean_empty_list(data_dir):
    label = task_sources.source_label("ticktick", "tick-home")
    cov = task_sources.coverage(label, True, None, 1)
    record = dict(source=label, task_contract=task_sources.CONTRACT, ref=label + ":a", **ITEM)
    conn = store.open_store(data_dir)
    try:
        task_sources.sync(conn, base.Result([record], cov), NOW)
        counts = task_sources.sync(conn, base.Result([], dict(cov, complete=False, n=0)), NOW)
        assert counts["closed"] == 0 and counts["skipped"] == 1
    finally:
        conn.close()


@pytest.mark.parametrize("doc", [b"{}", b'{"schema":"ruby-ticktick/v1","server":"a","server":"b","lane":"work"}',
                                 b"x" * 1025], ids=["invalid", "duplicate", "oversize"])
def test_malformed_selection_never_falls_back(data_dir, setup, doc):
    api, mcp, _ = setup
    ps._write_bytes(data_dir, api.FILE_NAME, doc)
    write_cfg(data_dir, {"todoist": {}})
    legacy = Mock()
    assert tick.run(now=NOW, collectors={"todoist": legacy})["decision"] == "held"
    legacy.assert_not_called()
    mcp.configured.assert_not_called()
    mcp.read_today.assert_not_called()


def test_mixed_host_and_ticktick_settings_hold_at_runtime(data_dir, setup):
    api, mcp, _ = setup
    a = task_sources.HERMES_KANBAN_ADAPTER
    inv = {"tasks": {a.key: a}, "model": {}, "messages": {}}
    ps.select(data_dir, inv, "tasks", a.key, now=NOW)
    saved = (data_dir / ps.FILE_NAME).read_bytes()
    (data_dir / ps.FILE_NAME).unlink()
    enable(api, data_dir)
    ps._write_bytes(data_dir, ps.FILE_NAME, saved)
    assert tick.run(now=NOW)["decision"] == "held"
    mcp.read_today.assert_not_called()


def test_revoked_during_discovery_never_reads(data_dir, setup):
    api, mcp, _ = setup
    enable(api, data_dir)

    def disconnect(server):
        ps.disconnect(data_dir, "tasks")
        return True

    mcp.configured.side_effect = disconnect
    assert not tick.run(now=NOW)["coverage"]["sources"][0]["ok"]
    mcp.read_today.assert_not_called()


def test_old_workspace_never_discovers_ticktick(data_dir, setup):
    api, mcp, _ = setup
    assert tick.run(now=NOW)["reason"] == "s1_skeleton"
    assert not (data_dir / api.FILE_NAME).exists()
    mcp.configured.assert_not_called()
    mcp.read_today.assert_not_called()
