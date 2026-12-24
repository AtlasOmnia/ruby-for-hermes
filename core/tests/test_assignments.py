"""Quote comparisons a person creates in Controls (docs/design/assignments-v1.md). Every vendor and price is invented."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import sqlite3
from zoneinfo import ZoneInfo

import pytest

from ruby import goals, store
from ruby.assignments import lifecycle

NOW = datetime(2027, 1, 7, 15, 0, tzinfo=timezone.utc)
LATER = datetime(2027, 3, 1, 15, 0, tzinfo=timezone.utc)
SECRET_NOTE = "Zebra-only private note"


def quote(**over):
    return {"id": "alder", "vendor": "Alder Supply", "revision": 1, "as_of": "2027-01-04", "currency": "USD",
            "goods": "1200.00", "delivery_fee": "60", "tax": "75.6", "delivers_by": "2027-01-19", **over}


def request(**over):
    return {"op": "create", "title": "Twelve task chairs", "goal_id": None, "currency": "USD", "budget": "1500",
            "deadline": "2027-01-22", "stop_on": "2027-01-15", "max_checks": 10,
            "quotes": [quote(), quote(id="birch", vendor="Birch Works", delivery_fee=None)], **over}


@pytest.fixture
def ws(data_dir):
    store.open_store(data_dir).close()
    return data_dir


def run(data, now=NOW, **req):
    return lifecycle.command(data, req, now=now)


def items(reply):
    assert reply["ok"] is True, reply
    return reply["items"]


def listed(data, now=NOW):
    return items(run(data, op="list", now=now))


def create(data, **over):
    return items(lifecycle.command(data, request(**over), now=NOW))[0]


def dump(data):
    """Schema and every row of the store."""
    conn = sqlite3.connect(data / "ruby.db")
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


def goal(data):
    conn = store.open_existing(data)
    ctx = goals.Ctx(conn=conn, data=data, now=NOW, actor="controls", writable=True, tz=ZoneInfo("America/New_York"))
    goals.create(ctx, title="Furnish the studio", category="other", why="Zebra-only private reason")
    row, = conn.execute("SELECT id, slug FROM goals")
    goals.note(ctx, row["slug"], text=SECRET_NOTE, provenance="told")
    return ctx, row["id"], row["slug"]


def test_lifecycle_survives_reopening_and_a_cancel_is_final(ws):
    draft = create(ws)
    assert (draft["state"], draft["revision"], draft["goal"], draft["past_stop"]) == ("draft", 1, None, False)
    assert draft["budget"] == "1500.00" and draft["quotes"][0]["tax"] == "75.60"
    assert draft["quotes"][1]["delivery_fee"] is None                        # not stated is never zero
    assert listed(ws) == [draft]                                              # a new connection reads the same
    key = draft["id"]
    active, = items(run(ws, op="start", id=key, revision=1))
    assert active["state"] == "active" and active["revision"] == 2
    paused, = items(run(ws, op="pause", id=key))
    assert paused["state"] == "paused"
    assert items(run(ws, op="pause", id=key)) == [paused]                     # a repeated press changes nothing
    active, = items(run(ws, op="start", id=key, revision=paused["revision"]))
    cancelled, = items(run(ws, op="cancel", id=key))
    assert cancelled["state"] == "cancelled" and listed(ws) == [cancelled]
    for req in ({"op": "start", "id": key, "revision": cancelled["revision"]}, {"op": "pause", "id": key}):
        assert run(ws, **req) == {"ok": False, "code": "bad_state"}
    assert items(run(ws, op="cancel", id=key)) == [cancelled]


def test_lifecycle_only_an_active_comparison_has_a_next_check(ws):
    def due():
        conn = sqlite3.connect(ws / "ruby.db")
        try:
            return conn.execute("SELECT next_wake FROM assignments").fetchone()[0]
        finally:
            conn.close()
    key = create(ws)["id"]
    assert due() is None
    run(ws, op="start", id=key, revision=1)
    assert due() == store.iso(NOW)
    run(ws, op="pause", id=key)
    assert due() is None
    run(ws, op="start", id=key, revision=3)
    run(ws, op="cancel", id=key)
    assert due() is None


def test_lifecycle_start_needs_the_reviewed_revision(ws):
    key = create(ws)["id"]
    before = dump(ws)
    assert run(ws, op="start", id=key, revision=2) == {"ok": False, "code": "stale_revision"}
    assert run(ws, op="start", id=key + 1, revision=1) == {"ok": False, "code": "not_found"}
    assert run(ws, op="pause", id=key) == {"ok": False, "code": "bad_state"}
    assert dump(ws) == before


def test_lifecycle_upgrade_reads_nothing_writes_nothing_and_starts_nothing(ws, data_dir):
    before = dump(ws)
    assert listed(ws) == [] and dump(ws) == before
    assert not any("assignments" in line for line in before)
    (ws / "ruby.db").unlink()
    assert listed(ws) == [] and not (ws / "ruby.db").exists()
    assert lifecycle.command(ws, request(), now=NOW) == {"ok": False, "code": "no_store"}
    assert not (ws / "ruby.db").exists()


def test_lifecycle_keeps_the_store_version_older_ruby_reads(ws):
    create(ws)
    conn = store.open_existing(ws)                                            # None for any other user_version
    assert conn is not None and store.schema_version(conn) == store.SCHEMA_VERSION
    conn.close()


@pytest.mark.parametrize("mode", ["off", "invalid"])
def test_lifecycle_works_with_goals_off(ws, mode):
    ctx, gid, _ = goal(ws)
    ctx.conn.close()
    goals.switch_path(ws).parent.mkdir(exist_ok=True)
    goals.switch_path(ws).write_text(json.dumps({"schema": goals.SCHEMA_ID, "mode": mode}))
    row = create(ws, goal_id=gid)
    assert row["goal"] == {"id": gid, "state": "linked"}
    assert items(run(ws, op="start", id=row["id"], revision=1))[0]["state"] == "active"


def test_lifecycle_deleted_goal_keeps_the_comparison_and_reveals_nothing(ws):
    ctx, gid, slug = goal(ws)
    row = create(ws, goal_id=gid)
    before = [tuple(r) for r in ctx.conn.execute("SELECT * FROM goals")]
    items(run(ws, op="start", id=row["id"], revision=1))
    assert [tuple(r) for r in ctx.conn.execute("SELECT * FROM goals")] == before    # a link never changes a goal
    goals.delete(ctx, slug)
    ctx.conn.close()
    now = listed(ws)
    assert now[0]["goal"] == {"id": gid, "state": "missing"} and now[0]["state"] == "active"
    text = json.dumps(now)
    assert "Zebra" not in text and "Furnish" not in text and slug not in text
    paused, = items(run(ws, op="pause", id=row["id"]))
    assert items(run(ws, op="start", id=row["id"], revision=paused["revision"]))[0]["state"] == "active"
    assert lifecycle.command(ws, request(goal_id=gid), now=NOW) == {"ok": False, "code": "goal_not_found"}


def test_lifecycle_missing_goal_is_refused_before_anything_is_saved(ws):
    before = dump(ws)
    assert lifecycle.command(ws, request(goal_id=7), now=NOW) == {"ok": False, "code": "goal_not_found"}
    assert dump(ws) == before


def test_lifecycle_stop_date_blocks_start_but_not_cancel(ws):
    key = create(ws)["id"]
    assert listed(ws, now=LATER)[0]["past_stop"] is True
    assert run(ws, op="start", id=key, revision=1, now=LATER) == {"ok": False, "code": "past_stop"}
    assert items(run(ws, op="cancel", id=key, now=LATER))[0]["state"] == "cancelled"


@pytest.mark.parametrize("over, code", [
    ({"title": " "}, "title"), ({"title": "x" * 121}, "title"), ({"title": "a\x1bb"}, "title"),
    ({"goal_id": True}, "goal_id"), ({"currency": "usd"}, "currency"),
    ({"budget": 1500}, "budget"), ({"budget": "0"}, "budget"), ({"budget": "1,335.60"}, "budget"),
    ({"budget": "NaN"}, "budget"), ({"deadline": "2027-02-30"}, "deadline"), ({"deadline": "2027-01-01"}, "deadline"),
    ({"stop_on": "2027-01-01"}, "stop_on"), ({"stop_on": None}, "stop_on"),
    ({"max_checks": 0}, "max_checks"), ({"max_checks": 101}, "max_checks"), ({"max_checks": True}, "max_checks"),
    ({"quotes": [quote()]}, "quotes"), ({"quotes": [quote(), quote()]}, "quotes"),
    ({"quotes": [quote(id=f"q{i}") for i in range(11)]}, "quotes"),
    ({"quotes": [quote(), quote(id="b", note="x")]}, "quotes"),
    ({"quotes": [quote(), quote(id="b", vendor="")]}, "vendor"),
    ({"quotes": [quote(), quote(id="b", as_of="soon")]}, "as_of"),
    ({"quotes": [quote(), quote(id="b", goods="1.234")]}, "goods"),
    ({"quotes": [quote(), quote(id="b", delivers_by="")]}, "delivers_by"),
    ({"quotes": [quote(), quote(id="b", revision=0)]}, "revision"),
    ({"extra": 1}, "payload"),
])
def test_lifecycle_refuses_bad_input_without_saving(ws, over, code):
    before = dump(ws)
    assert lifecycle.command(ws, request(**over), now=NOW) == {"ok": False, "code": f"invalid:{code}"}
    assert dump(ws) == before


def test_lifecycle_open_comparisons_are_bounded_and_listed_first(ws):
    first = create(ws)["id"]
    run(ws, op="cancel", id=first)
    for _ in range(lifecycle.OPEN_MAX):
        create(ws)
    assert lifecycle.command(ws, request(), now=NOW) == {"ok": False, "code": "too_many"}
    rows = listed(ws)
    assert [r["state"] for r in rows] == ["draft"] * lifecycle.OPEN_MAX + ["cancelled"]


def test_lifecycle_busy_store_is_reported_and_unchanged(ws, monkeypatch):
    key = create(ws)["id"]
    monkeypatch.setattr(lifecycle, "BUSY_S", 0)
    held = sqlite3.connect(ws / "ruby.db", isolation_level=None)
    held.execute("BEGIN IMMEDIATE")
    try:
        assert run(ws, op="cancel", id=key) == {"ok": False, "code": "store_busy"}
    finally:
        held.close()
    assert listed(ws)[0]["state"] == "draft"
