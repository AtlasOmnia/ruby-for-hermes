"""Ruby Spaces source projections (docs/design/controls-spaces-v1.md): ``ruby.spaces.refresh.project``.

Sources are written by Ruby's own goal and research modules, then read back. All records are invented.
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
from contextlib import closing
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from ruby import goal_help, goal_offers, goals, planning_firewall, research_mode, research_worker, sqlite_observer
from ruby import store
from ruby.spaces import refresh

NOW = datetime(2026, 12, 30, 14, 0, tzinfo=timezone.utc)
TS = int(NOW.timestamp())
OFFER = "of112233445566"


# ---------------------------------------------------------------- helpers

def switch(data, mode="on"):
    (data / "controls").mkdir(exist_ok=True)
    (data / "controls" / "goals.json").write_text(json.dumps({"schema": "ruby-goals/v1", "mode": mode}))


def goal(data, title, **kw):
    with closing(store.open_store(data)) as conn:
        ctx = goals.Ctx(conn=conn, data=data, now=NOW, actor="controls", writable=True, tz=ZoneInfo("UTC"))
        return goals.create(ctx, title=title, category="other", **kw)["goal"]


def sql(data, statement, args=()):
    with closing(store.open_store(data)) as conn:
        conn.execute(statement, args)


def snapshot(data, records, tick="t1"):
    with closing(store.open_store(data)) as conn:
        store.save_snapshot(conn, tick, NOW, None, records, [])


def firewall(data, env="production", bind="production"):
    (data / "collectors.json").write_text(json.dumps(
        {"schema": "ruby-collectors/v1", "firewall": {"schema": "ruby-firewall/v1", "environment": env}}))
    if bind:
        with closing(store.open_store(data)) as conn:
            planning_firewall.bind_store(conn, planning_firewall.parse_policy({"environment": bind}), NOW)


def found(_job, _sources):
    return {"summary": "SUMMARY-CANARY", "rows": [{"Item": "ROW-CANARY"}], "sources": ["https://example.org/a"],
            "cost_usd": 0.25}


def research(data, goal_id, topic="Compare local pottery classes", *, run=True, at=NOW, **kw):
    got = research_worker.enqueue(data, topic=topic, goal_id=goal_id, now=at, **kw)
    assert got["ok"], got
    if run:
        assert research_worker.run_pending(data, executor=found, now=at)["ran"][0]["ok"]
    return got["job_id"]


def offer(data, goal_id, task="Collect opening hours of nearby studios"):
    sql(data, goal_offers.DDL)
    sql(data, "INSERT INTO goal_offers (id, goal_id, record_sha, state, goal_title, task, returns, columns, needs, "
              "created_at, state_at) VALUES (?,?,'abc','accepted','OLD-TITLE',?,'table','[\"Item\"]','[]',?,?)",
        (OFFER, goal_id, task, NOW.isoformat(), NOW.isoformat()))
    got = research_worker.enqueue_for_offer(data, OFFER, now=NOW)
    assert got["ok"], got
    assert research_worker.run_pending(data, executor=found, now=NOW)["ran"][0]["ok"]


def titles(data, source="goals", now=TS):
    doc = refresh.project(data, source, now)
    return None if doc is None else [i["title"] for i in doc["items"]]


def tree(data):
    return {str(p.relative_to(data)): (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in data.rglob("*")}


@pytest.fixture
def ws(data_dir):
    store.open_store(data_dir).close()
    switch(data_dir)
    return data_dir


@pytest.fixture
def rs(ws):
    research_mode.save(ws, "mode", "offer_only")
    research_mode.save(ws, "max_budget_usd", 5.0)
    return ws


# ---------------------------------------------------------------- goals

def test_goals_project_the_exact_shape_soonest_first(ws):
    goal(ws, "Read more fiction", why="WHY-CANARY")
    goal(ws, "Learn to throw a bowl", target="2027-03-01", lane="business", milestones=["STEP-CANARY@2027-01-05"])
    g = goal(ws, "Run a 10k", target="2027-02-01")
    sql(ws, "UPDATE goals SET momentum = 'on_track' WHERE id = ?", (g["id"],))
    doc = refresh.project(ws, "goals", TS)
    assert doc == {"source": "goals", "as_of": TS, "items": [
        {"title": "Run a 10k", "status": "on track, by 2027-02-01"},
        {"title": "Learn to throw a bowl", "status": "active, by 2027-03-01"},
        {"title": "Read more fiction", "status": "active"}]}
    assert "CANARY" not in json.dumps(doc)


def test_readable_but_empty_differs_from_unavailable(ws):
    assert titles(ws) == []
    (ws / "ruby.db").unlink()
    assert titles(ws) is None
    assert not (ws / "ruby.db").exists()


def test_items_are_bounded(ws):
    goal(ws, "Goal 0")
    with closing(store.open_store(ws)) as conn:
        conn.executemany("INSERT INTO goals(slug, title, category, created_at, updated_at) VALUES (?,?,'other',?,?)",
                         [(f"goal-n{i}", f"Goal {i}", NOW.isoformat(), NOW.isoformat()) for i in range(1, 70)])
    assert len(titles(ws)) == refresh.MAX_ITEMS == 50


@pytest.mark.parametrize("mode", ["off", "absent", "invalid", "link"])
def test_goals_switch_is_required(ws, mode):
    goal(ws, "Run a 10k")
    p = ws / "controls" / "goals.json"
    if mode == "off":
        switch(ws, "off")
    elif mode == "invalid":
        p.write_text("{")
    else:
        raw = p.read_text()
        p.unlink()
        if mode == "link":
            (ws / "elsewhere.json").write_text(raw)
            p.symlink_to(ws / "elsewhere.json")
    assert titles(ws) is None


def test_completed_and_deleted_goals_are_withdrawn_on_the_next_read(ws):
    a, b = goal(ws, "Run a 10k"), goal(ws, "Read more fiction")
    assert len(titles(ws)) == 2
    with closing(store.open_store(ws)) as conn:
        ctx = goals.Ctx(conn=conn, data=ws, now=NOW, actor="controls", writable=True, tz=ZoneInfo("UTC"))
        goals.complete(ctx, a["id"])
        assert titles(ws) in (None, ["Read more fiction"])      # a live WAL needs the observer (see below)
        goals.delete(ctx, b["id"])
    assert titles(ws) == []


# ---------------------------------------------------------------- work, secrets, pages

@pytest.mark.parametrize("record", [
    {"lane": "work", "title": "Re: Falcon launch review"},
    {"title": "Falcon launch review"},                                       # no lane = work
    {"lane": "personal", "local_only": True, "subject": "Falcon launch review"},
    {"lane": "business", "pointer_only": True, "location": "Falcon launch review"}])
def test_a_goal_that_carries_protected_text_is_left_out(ws, record):
    goal(ws, "Prepare Falcon launch review slides")
    goal(ws, "Run a 10k")
    snapshot(ws, [record])
    assert titles(ws) == ["Run a 10k"]


def test_an_unreadable_snapshot_refuses_instead_of_skipping_the_work_check(ws):
    goal(ws, "Prepare Falcon launch review slides")
    snapshot(ws, [{"lane": "work", "title": "Falcon launch review"}])
    for bad in ("{", "{}", "[1]"):
        sql(ws, "UPDATE tick_snapshots SET records = ?", (bad,))
        assert titles(ws) is None


def test_secret_titles_are_left_out(ws):
    g = goal(ws, "Run a 10k")
    sql(ws, "UPDATE goals SET title = 'password=Hunter2-synthetic-9' WHERE id = ?", (g["id"],))
    assert titles(ws) == []


@pytest.mark.parametrize("lane", ["work", "WORK", "day job"])
def test_a_page_marked_with_another_lane_withholds_the_goal_and_its_subgoals(ws, lane):
    g = goal(ws, "Run a 10k")
    goal(ws, "Buy running shoes", parent=g["id"])
    page = ws / "goals" / g["slug"] / "GOAL.md"
    page.write_text(page.read_text() + f"\nLane: {lane}\n")
    assert titles(ws) == []


def test_an_unsafe_page_withholds_only_its_goal(ws):
    g = goal(ws, "Run a 10k")
    goal(ws, "Read more fiction")
    page = ws / "goals" / g["slug"] / "GOAL.md"
    page.rename(ws / "moved.md")
    page.symlink_to(ws / "moved.md")
    assert titles(ws) == ["Read more fiction"]


# ---------------------------------------------------------------- firewall, HOLD, STOP

def test_a_bound_store_with_its_own_policy_projects(ws):
    goal(ws, "Run a 10k")
    firewall(ws)
    assert titles(ws) == ["Run a 10k"]


@pytest.mark.parametrize("case", ["unbound", "other_environment", "policy_removed", "invalid", "link", "downgrade"])
def test_firewall_uncertainty_refuses(ws, case):
    goal(ws, "Run a 10k")
    path = ws / "collectors.json"
    firewall(ws, env="demo" if case == "other_environment" else "production", bind=None if case == "unbound" else
             "production")
    if case == "policy_removed":
        path.unlink()
    elif case == "invalid":
        path.write_text("{")
    elif case == "link":
        path.rename(ws / "elsewhere.json")
        path.symlink_to(ws / "elsewhere.json")
    elif case == "downgrade":
        doc = json.loads(path.read_text())
        doc["firewall"]["strict"] = False
        path.write_text(json.dumps(doc))
    assert titles(ws) is None


def test_an_invalid_config_refuses_even_an_unbound_store(ws):
    goal(ws, "Run a 10k")
    assert titles(ws) == ["Run a 10k"]
    (ws / "collectors.json").write_text("{")
    assert titles(ws) is None


@pytest.mark.parametrize("name,text", [("HOLD", ""), ("HOLD", "{}"), ("STOP", "not json")])
def test_hold_and_an_unreadable_stop_refuse(ws, name, text):
    goal(ws, "Run a 10k")
    (ws / name).write_text(text)
    assert titles(ws) is None


# ---------------------------------------------------------------- research

def test_research_projects_topic_and_state_only(rs):
    g = goal(rs, "Learn to throw a bowl")
    research(rs, g["id"])
    research(rs, g["id"], "List glaze suppliers", run=False, at=NOW + timedelta(minutes=1))
    doc = refresh.project(rs, "research", TS + 120)
    assert doc == {"source": "research", "as_of": TS + 120, "items": [
        {"title": "List glaze suppliers", "status": "queued"},
        {"title": "Compare local pottery classes", "status": "completed 2026-12-30"}]}
    assert "CANARY" not in json.dumps(doc)


def test_research_without_a_known_goal_lane_is_left_out(rs):
    g = goal(rs, "Learn to throw a bowl")
    research(rs, None, "Standalone topic")
    research(rs, 999, "Unknown goal topic")
    assert titles(rs, "research") == []
    research(rs, g["id"])
    assert titles(rs, "research") == ["Compare local pottery classes"]


@pytest.mark.parametrize("source", ["mail", "local_docs"])
def test_research_from_sources_without_a_lane_is_left_out(rs, source):
    research_mode.save(rs, "sources", ["web", source])
    g = goal(rs, "Learn to throw a bowl")
    research(rs, g["id"], sources=["web", source])
    assert titles(rs, "research") == []


def test_research_withdrawal(rs):
    g = goal(rs, "Learn to throw a bowl")
    research(rs, g["id"])
    assert titles(rs, "research") == ["Compare local pottery classes"]
    research_mode.save(rs, "sources", ["mail"])
    assert titles(rs, "research") is None
    research_mode.save(rs, "sources", ["web"])
    research_mode.save(rs, "mode", "off")
    assert titles(rs, "research") is None
    research_mode.save(rs, "mode", "offer_only")
    switch(rs, "off")
    assert titles(rs, "research") is None
    switch(rs)
    assert len(titles(rs, "research")) == 1
    sql(rs, "UPDATE goals SET status = 'deleted'")
    assert titles(rs, "research") == []


def test_research_with_a_removed_or_linked_result_is_left_out(rs):
    g = goal(rs, "Learn to throw a bowl")
    job = research(rs, g["id"])
    result = rs / "handoffs" / job / "result.csv"
    result.rename(rs / "kept.csv")
    assert titles(rs, "research") == []
    result.symlink_to(rs / "kept.csv")
    assert titles(rs, "research") == []


def test_research_expires_and_never_comes_from_the_future(rs):
    g = goal(rs, "Learn to throw a bowl")
    research(rs, g["id"])
    limit = goal_offers.EXPIRY_DAYS * 86400
    assert len(titles(rs, "research", TS + limit - 1)) == 1
    assert titles(rs, "research", TS + limit) == []
    assert titles(rs, "research", TS - 1) == []


def test_a_run_that_never_finished_and_a_failed_run_are_left_out(rs):
    g = goal(rs, "Learn to throw a bowl")
    job = research(rs, g["id"], run=False)
    sql(rs, "UPDATE research_jobs SET state = 'running', started_at = ? WHERE id = ?", (NOW.isoformat(), job))
    assert refresh.project(rs, "research", TS + 60)["items"][0]["status"] == "running"
    assert titles(rs, "research", TS + 3600) == []
    sql(rs, "UPDATE research_jobs SET state = 'failed', finished_at = ?, error = 'ERROR-CANARY'", (NOW.isoformat(),))
    assert titles(rs, "research") == []


def test_research_with_protected_or_secret_topics_is_left_out(rs):
    g = goal(rs, "Learn to throw a bowl")
    job = research(rs, g["id"], "Background for Falcon launch review")
    snapshot(rs, [{"lane": "work", "title": "Falcon launch review"}])
    assert titles(rs, "research") == []
    sql(rs, "UPDATE research_jobs SET topic = 'password=Hunter2-synthetic-9' WHERE id = ?", (job,))
    assert titles(rs, "research") == []


def test_offer_research_uses_the_task_and_follows_the_offer(rs):
    g = goal(rs, "Learn to throw a bowl")
    offer(rs, g["id"])
    assert titles(rs, "research") == []                         # goal offers are switched off
    goal_help.save(rs, "offers", True)
    assert titles(rs, "research") == ["Collect opening hours of nearby studios"]     # never the stored goal title
    sql(rs, "UPDATE goal_offers SET state = 'declined'")
    assert titles(rs, "research") == []
    sql(rs, "UPDATE goal_offers SET state = 'result_in', goal_id = 999")
    assert titles(rs, "research") == []
    sql(rs, "DELETE FROM goal_offers")
    assert titles(rs, "research") == []


# ---------------------------------------------------------------- boundary

@pytest.mark.parametrize("source", ["", "Goals", "mail", "context", None, 1, ["goals"]])
def test_other_sources_are_refused(ws, source):
    assert refresh.project(ws, source, TS) is None


@pytest.mark.parametrize("now", [None, True, 0, -1, float(TS), str(TS), 10 ** 30])
def test_a_bad_clock_is_refused(ws, now):
    assert refresh.project(ws, "goals", now) is None


def test_only_a_physical_workspace_and_store_are_read(ws, tmp_path):
    goal(ws, "Run a 10k")
    link = tmp_path / "link"
    link.symlink_to(ws)
    assert titles(link) is None
    (tmp_path / "parent").symlink_to(tmp_path)
    assert titles(tmp_path / "parent" / ws.name) is None
    assert refresh.project(str(ws), "goals", TS) is None
    assert titles(tmp_path / "absent") is None
    os.link(ws / "ruby.db", tmp_path / "second-name")
    assert titles(ws) is None


def test_another_schema_version_is_refused(ws):
    goal(ws, "Run a 10k")
    sql(ws, "PRAGMA user_version = 999")
    assert titles(ws) is None


@pytest.mark.parametrize("source", ["goals", "research"])
def test_reading_changes_nothing_and_starts_nothing(rs, source, monkeypatch):
    research(rs, goal(rs, "Learn to throw a bowl")["id"])

    def refuse(*_a, **_k):
        raise AssertionError("a projection must not do this")
    for owner, name in ((subprocess, "Popen"), (socket, "socket"), (store, "open_store"), (store, "open_existing"),
                        (store, "connect"), (research_worker, "_db"), (research_worker, "run_job")):
        monkeypatch.setattr(owner, name, refuse)
    before = tree(rs)
    assert len(titles(rs, source)) == 1
    assert tree(rs) == before


@pytest.mark.parametrize("change", ["switch", "hold", "firewall"])
def test_permission_lost_during_the_read_publishes_nothing(ws, monkeypatch, change):
    goal(ws, "Run a 10k")
    real = refresh._goals

    def during(*args):
        out = real(*args)
        if change == "switch":
            switch(ws, "off")
        elif change == "hold":
            (ws / "HOLD").write_text("")
        else:
            firewall(ws, env="demo", bind=None)
        return out
    monkeypatch.setattr(refresh, "_goals", during)
    assert titles(ws) is None


def test_a_store_changed_during_the_read_publishes_nothing(ws, monkeypatch):
    g = goal(ws, "Run a 10k")
    real = refresh._goals

    def during(*args):
        out = real(*args)
        sql(ws, "UPDATE goals SET status = 'deleted' WHERE id = ?", (g["id"],))
        return out
    monkeypatch.setattr(refresh, "_goals", during)
    assert titles(ws) is None
    monkeypatch.undo()
    assert titles(ws) == []


def test_a_live_wal_is_read_through_the_observer_or_not_at_all(ws, monkeypatch):
    goal(ws, "Run a 10k")
    with closing(store.open_store(ws)) as conn:
        conn.execute("UPDATE goals SET title = 'Run a marathon'")
        assert (ws / "ruby.db-wal").stat().st_size

        def unavailable(_path):
            raise sqlite3.OperationalError("observer_unavailable")
        monkeypatch.setattr(sqlite_observer, "ReadOnlyConnection", unavailable)
        assert titles(ws) is None                               # never the stale main file
        # Stand-in: macOS refuses the observer's own sandbox inside the offline test sandbox.
        monkeypatch.setattr(sqlite_observer, "ReadOnlyConnection",
                            lambda path: sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))
        assert titles(ws) == ["Run a marathon"]
