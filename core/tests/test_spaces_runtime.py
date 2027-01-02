"""Ruby Spaces in the real scheduled tick: refresh, pause and source withdrawal (docs/design/controls-spaces-v1.md).

``tick.run``, the Spaces service, its grants and the goals / research projection are the real ones.
Inside a tick ``ruby.db`` is open, so the projection reads through the production ``ruby.sqlite_observer``
worker with its native sandbox. Run without a second outer macOS sandbox. Reads outside a tick use the idle store and need no stand-in. All records are invented.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import timedelta
from types import SimpleNamespace

import pytest

from conftest import ET, et
from observer_probe import NOT_OBSERVED, OBSERVED
from ruby import controls, goal_offers, goals, phone, research_mode, research_worker, sqlite_observer, store, tick
from ruby.spaces import refresh, service
from ruby.spaces.contract import Context

START = et(2026, 11, 23, 9, 0)      # a Monday, inside Ruby's default hours
DEFINITION = {"schema": "ruby-spaces/v1", "title": "My week",
              "fields": [{"key": "name", "label": "Name", "type": "text"}],
              "widgets": [{"type": "table", "title": "Everything"}]}
observed = pytest.mark.skipif(not OBSERVED, reason=NOT_OBSERVED)


class World:
    def __init__(self, data):
        self.data, self.now, self.events = data, START, 0
        self.ticked = []        # the service's answer to each scheduled refresh
        self.workers = 0        # live-store reads through the observer
        self.projected = []     # sources read by a tick or a show

    # ---- the owner

    def call(self, op, actor="operator", **fields):
        self.events += 1
        ctx = Context(self.data, actor, "owner", "s1", f"event-{self.events}", lambda: int(self.now.timestamp()))
        return self.handle(ctx, {"op": op, **fields})

    def ok(self, op, **fields):
        out = self.call(op, **fields)
        assert out["ok"] is True, out
        return out

    def preview(self, kind, **fields):
        return self.ok("preview", actor="desktop", change={"kind": kind, **fields})["token"]

    def change(self, kind, **fields):
        return self.ok("confirm", actor="desktop", token=self.preview(kind, **fields))

    def show(self, sid):
        return self.ok("show", actor="desktop", id=sid)["space"]

    def titles(self, sid):
        got = self.show(sid)["projection"]
        return None if got is None else [i["title"] for i in got["items"]]

    def space(self, source=None):
        sid = self.change("create", definition=DEFINITION)["id"]
        if source:
            self.ok("grant", id=sid, rev=1, source=source)
        return sid

    def revoke(self, sid, source="goals"):
        return self.ok("revoke", id=sid, rev=self.show(sid)["rev"], source=source)

    # ---- Ruby's own sources

    def switch(self, mode):
        (self.data / "controls").mkdir(exist_ok=True)
        (self.data / "controls" / "goals.json").write_text(json.dumps({"schema": "ruby-goals/v1", "mode": mode}))

    def goals(self, act, *args, **kw):
        with closing(store.open_store(self.data)) as conn:
            return act(goals.Ctx(conn=conn, data=self.data, now=self.now, actor="controls", writable=True, tz=ET),
                       *args, **kw)

    def goal(self, title):
        return self.goals(goals.create, title=title, category="other")["goal"]["id"]

    # ---- the schedule

    def tick(self, minutes=30):
        """One scheduled run ``minutes`` later: ``(tick decision, Spaces answer or None when it was not asked)``."""
        self.now += timedelta(minutes=minutes)
        before = len(self.ticked)
        rec = tick.run(now=self.now, clock=lambda: 0.0)
        assert len(self.ticked) - before <= 1
        return rec["decision"], (self.ticked[-1] if len(self.ticked) > before else None)

    def db(self):
        return (self.data / "spaces" / "state.sqlite3").read_bytes()

    def rows(self, sql, name="spaces/state.sqlite3"):
        with closing(sqlite3.connect(self.data / name)) as conn:
            return conn.execute(sql).fetchall()

    def marker(self, sid):
        return dict(self.rows("SELECT space, marker FROM grants"))[sid]


def refreshed(n):
    return {"ok": True, "refreshed": n}


@pytest.fixture
def w(tmp_path, monkeypatch):
    data = tmp_path / "profiles" / "ruby" / "workspace"
    data.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(data))
    for name in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(name, raising=False)
    world = World(data)
    world.handle, project, command = service.handle, refresh.project, sqlite_observer._command

    def handle(ctx, request):
        assert (ctx.actor, request) == ("tick", {"op": "tick"})      # the tick asks for nothing else
        world.ticked.append(world.handle(ctx, request))
        return world.ticked[-1]

    def spy(data, source, now):
        world.projected.append(source)
        return project(data, source, now)

    def counted(*args):
        world.workers += 1
        return command(*args)
    monkeypatch.setattr(service, "handle", handle)
    monkeypatch.setattr(refresh, "project", spy)
    monkeypatch.setattr(sqlite_observer, "_command", counted)
    store.open_store(data).close()
    world.switch("on")
    return world


@pytest.fixture
def g(w):
    """Spaces on, one goal, one Space that may show goals, already refreshed once."""
    w.goal("Run a 10k")
    w.ok("enable")
    sid = w.space("goals")
    assert w.tick() == ("ran_noop", refreshed(1))
    return SimpleNamespace(w=w, sid=sid)


# ---------------------------------------------------------------- off and without a source

def test_never_enabled_costs_and_creates_nothing(w):
    w.goal("Run a 10k")
    assert w.tick() == ("ran_noop", None)
    assert not (w.data / "spaces").exists() and w.projected == [] and w.workers == 0


def test_disabled_or_without_a_grant_no_source_is_read(w):
    w.goal("Run a 10k")
    w.ok("enable")
    sid = w.space()
    before = w.db()
    assert w.tick() == ("ran_noop", refreshed(0))
    assert w.titles(sid) is None
    w.ok("disable")
    off = w.db()
    assert w.tick() == ("ran_noop", {"ok": False, "code": "disabled"})
    assert w.projected == [] and w.workers == 0
    assert w.db() == off != before


# ---------------------------------------------------------------- scheduled refresh

@observed
def test_a_tick_reads_the_live_store_and_counts_only_changes(g):
    w, shown = g.w, g.w.show(g.sid)
    assert w.workers == 1       # read while the tick had ruby.db open
    assert w.tick() == ("ran_noop", refreshed(0))
    assert w.tick(1) == ("interval_not_due", refreshed(0))
    w.goal("Read more fiction")
    assert w.tick() == ("ran_noop", refreshed(1))
    after = w.show(g.sid)
    assert [i["title"] for i in after["projection"]["items"]] == ["Run a 10k", "Read more fiction"]
    assert after["projection"]["as_of"] == int(w.now.timestamp())
    assert {k: v for k, v in after.items() if k != "projection"} == {k: v for k, v in shown.items() if k != "projection"}


@observed
def test_a_refresh_keeps_no_source_text_and_sends_nothing(g):
    w = g.w
    assert len(w.marker(g.sid)) == 64
    assert b"10k" not in w.db()
    assert w.rows("SELECT count(*) FROM send_ledger", "ruby.db") == [(0,)]
    assert w.rows("SELECT count(*) FROM ticks", "ruby.db") == [(1,)]


@observed
def test_a_review_survives_a_tick_and_an_expired_one_is_cleared_by_it(g):
    w = g.w
    rev = w.show(g.sid)["rev"]
    token = w.preview("add", id=g.sid, rev=rev, values={"name": "Shoes"})
    assert w.tick(1)[1] == refreshed(0)
    assert w.ok("confirm", actor="desktop", token=token)["rev"] == rev + 1
    late = w.preview("add", id=g.sid, rev=rev + 1, values={"name": "Socks"})
    assert w.tick(2)[1] == refreshed(0)
    assert w.rows("SELECT count(*) FROM pending") == [(0,)]
    assert w.call("confirm", actor="desktop", token=late) == {"ok": False, "code": "unknown_token"}
    assert [r["values"] for r in w.show(g.sid)["rows"]] == [{"name": "Shoes"}]


@observed
def test_an_unreadable_live_store_forgets_the_old_state_and_recovers(g, monkeypatch):
    w = g.w

    def unavailable(*_a, **_k):
        raise sqlite3.OperationalError("observer_unavailable")
    with monkeypatch.context() as m:
        m.setattr(sqlite_observer, "ReadOnlyConnection", unavailable)
        assert w.tick() == ("ran_noop", refreshed(0))
    assert w.marker(g.sid) is None
    assert w.titles(g.sid) == ["Run a 10k"]          # the idle store, read directly
    assert w.tick() == ("ran_noop", refreshed(1))


# ---------------------------------------------------------------- pause

@observed
def test_hold_stops_refresh_and_reading_until_it_is_lifted(g):
    w = g.w
    w.goal("Read more fiction")
    (w.data / "HOLD").write_text("")
    before, reads = w.db(), len(w.projected)
    assert w.tick() == ("held", None)
    assert w.call("show", actor="desktop", id=g.sid) == {"ok": False, "code": "held"}
    assert w.db() == before and len(w.projected) == reads
    (w.data / "HOLD").unlink()
    assert w.tick() == ("ran_noop", refreshed(1))
    assert w.titles(g.sid) == ["Run a 10k", "Read more fiction"]


@observed
def test_a_timed_pause_ends_with_the_first_tick_after_it(g):
    w = g.w
    w.goal("Read more fiction")
    assert phone.write_phone_hold(w.data, command="pause", now=w.now, expires_at=w.now + timedelta(minutes=45), source={})
    assert w.tick() == ("held", None)
    assert w.tick() == ("ran_noop", refreshed(1))
    assert not (w.data / "HOLD").exists()


@observed
def test_an_unreadable_stop_pauses_spaces_but_not_the_tick(g):
    w = g.w
    (w.data / "STOP").write_text("not json")
    before = w.db()
    assert w.tick() == ("ran_noop", {"ok": False, "code": "held"})
    assert w.db() == before


@observed
@pytest.mark.parametrize("why,minutes", [("overnight", 18 * 60), ("before the weekend hours", 119 * 60), ("dnd", 30)])
def test_quiet_time_does_not_refresh(g, why, minutes):
    w = g.w
    w.goal("Read more fiction")
    if why == "dnd":
        controls.save(w.data, {"schema": controls.SCHEMA, "profile": "ruby", "dnd": {
            "enabled": True, "timezone": "America/New_York", "weekday": {"start": "09:00", "end": "12:00"},
            "weekend": None}}, base_revision=controls.read_revision(w.data), now=w.now)
    before = w.db()
    assert w.tick(minutes) == ("off_hours" if why == "overnight" else "gated_off_band", None)
    assert w.db() == before


@observed
def test_access_can_be_taken_away_during_a_pause(g):
    w = g.w
    rev = w.show(g.sid)["rev"]
    (w.data / "HOLD").write_text("")
    w.ok("revoke", id=g.sid, rev=rev, source="goals")
    (w.data / "HOLD").unlink()
    reads = len(w.projected)
    assert w.tick() == ("ran_noop", refreshed(0))
    assert w.titles(g.sid) is None and len(w.projected) == reads


# ---------------------------------------------------------------- withdrawal and stale data

@observed
def test_a_finished_goal_is_gone_at_once_and_noted_by_the_next_tick(g):
    w = g.w
    w.goals(goals.complete, w.goal("Read more fiction"))
    assert w.titles(g.sid) == ["Run a 10k"]
    w.goals(goals.delete, 1)
    assert w.titles(g.sid) == []                     # before any tick
    assert w.tick() == ("ran_noop", refreshed(1))    # "nothing to show" is a change
    assert w.tick() == ("ran_noop", refreshed(0))


@observed
def test_switching_the_source_off_and_on(g):
    w = g.w
    w.switch("off")
    assert w.titles(g.sid) is None
    assert w.tick() == ("ran_noop", refreshed(0))
    assert w.marker(g.sid) is None
    w.switch("on")
    assert w.tick() == ("ran_noop", refreshed(1))
    assert w.titles(g.sid) == ["Run a 10k"]


@observed
@pytest.mark.parametrize("how", ["revoke", "archive", "disable"])
def test_withdrawn_access_is_not_read_again(g, how):
    w = g.w
    if how == "disable":
        w.ok("disable")
    elif how == "revoke":
        w.revoke(g.sid)
    else:
        w.change("archive", id=g.sid, rev=w.show(g.sid)["rev"])
    reads = len(w.projected)
    assert w.tick()[1] == ({"ok": False, "code": "disabled"} if how == "disable" else refreshed(0))
    if how == "disable":
        w.ok("enable")                               # turning Spaces on again gives no source back
        assert w.tick()[1] == refreshed(0)
    assert w.titles(g.sid) is None and len(w.projected) == reads


@observed
def test_a_stale_revision_cannot_grant_or_revoke(g):
    w = g.w
    rev = w.show(g.sid)["rev"]
    w.change("add", id=g.sid, rev=rev, values={"name": "Shoes"})
    for op in ("grant", "revoke"):
        assert w.call(op, id=g.sid, rev=rev, source="goals") == {"ok": False, "code": "stale"}
    assert w.titles(g.sid) == ["Run a 10k"]


@observed
@pytest.mark.parametrize("how", ["revoke", "regrant", "archive", "disable", "hold"])
def test_access_lost_while_the_tick_reads_saves_nothing(g, how, monkeypatch):
    w = g.w
    w.goal("Read more fiction")
    rev, real, fired = w.show(g.sid)["rev"], refresh.project, []

    def during(*args):
        out = real(*args)
        if not fired:
            fired.append(out)
            if how == "hold":
                (w.data / "HOLD").write_text("")
            elif how == "disable":
                w.ok("disable")
            elif how == "archive":
                w.change("archive", id=g.sid, rev=rev)
            else:
                w.ok("revoke", id=g.sid, rev=rev, source="goals")
                if how == "regrant":
                    w.ok("grant", id=g.sid, rev=rev + 1, source="goals")
        return out
    old = w.marker(g.sid)
    monkeypatch.setattr(refresh, "project", during)
    decision, answer = w.tick()
    assert decision == "ran_noop" and len(fired[0]["items"]) == 2
    assert answer == {"hold": {"ok": False, "code": "held"}, "disable": {"ok": False, "code": "disabled"}}.get(
        how, refreshed(0))
    assert w.rows("SELECT marker FROM grants") == {"regrant": [(None,)], "archive": [(old,)], "hold": [(old,)]}.get(
        how, [])


@observed
def test_the_first_tick_ties_the_store_to_the_firewall_and_another_policy_withdraws(w):
    def policy(environment):
        (w.data / "collectors.json").write_text(json.dumps(
            {"schema": "ruby-collectors/v1", "firewall": {"schema": "ruby-firewall/v1", "environment": environment}}))
    w.goal("Run a 10k")
    policy("production")
    w.ok("enable")
    sid = w.space()
    assert w.call("grant", id=sid, rev=1, source="goals") == {"ok": False, "code": "source_unavailable"}
    assert w.tick()[1] == refreshed(0)
    w.ok("grant", id=sid, rev=1, source="goals")
    assert w.tick()[1] == refreshed(1)
    assert w.titles(sid) == ["Run a 10k"]
    policy("demo")
    decision, answer = w.tick()
    assert (decision, answer) == ("held", None)
    assert w.titles(sid) is None


@observed
def test_research_is_refreshed_withdrawn_and_expires(w):
    def found(_job, _sources):
        return {"summary": "s", "rows": [{"Item": "x"}], "sources": ["https://example.org/a"], "cost_usd": 0.25}
    research_mode.save(w.data, "mode", "offer_only")
    research_mode.save(w.data, "max_budget_usd", 5.0)
    goal = w.goal("Learn to throw a bowl")
    assert research_worker.enqueue(w.data, topic="Compare pottery classes", goal_id=goal, now=w.now)["ok"]
    assert research_worker.run_pending(w.data, executor=found, now=w.now)["ran"][0]["ok"]
    w.ok("enable")
    sid = w.space("research")
    assert w.tick()[1] == refreshed(1)
    assert w.titles(sid) == ["Compare pottery classes"]
    research_mode.save(w.data, "mode", "off")
    assert w.tick()[1] == refreshed(0)
    assert w.titles(sid) is None and w.marker(sid) is None
    research_mode.save(w.data, "mode", "offer_only")
    assert w.tick()[1] == refreshed(1)
    assert w.tick(goal_offers.EXPIRY_DAYS * 24 * 60)[1] == refreshed(1)
    assert w.titles(sid) == []
