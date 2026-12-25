"""Quote comparisons a person creates in Controls (docs/design/assignments-v1.md). Every vendor and price is invented."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from zoneinfo import ZoneInfo

import pytest

from ruby import goals, phone, store
from ruby.assignments import lifecycle, worker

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
    ({"max_checks": 1, "quotes": [quote(), quote(id="b")]}, "max_checks"),
    ({"max_checks": 2}, "max_checks"),                                       # one fee is missing: read, read again, compare
    ({"max_checks": 2, "quotes": [quote(), quote(id="b", currency="EUR")]}, "max_checks"),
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


# ---------------------------------------------------------------- scheduled steps (ruby/assignments/worker.py)

CORE = Path(__file__).resolve().parents[1]
TEN = timedelta(minutes=10)
FEE = {"id": "birch", "vendor": "Birch Works", "revision": 2, "as_of": "2027-01-06", "delivery_fee": "95.50"}
STATED = [quote(), quote(id="birch", vendor="Birch Works", delivery_fee="95.50")]


def started(data, now=NOW, **over):
    row = create(data, **over)
    return items(run(data, op="start", id=row["id"], revision=1, now=now))[0]


def wake(data, now):
    return worker.step(data, lambda: now)


def steps(data):
    """(comparison, step, state) of every check on record, in order."""
    conn = sqlite3.connect(data / "ruby.db")
    try:
        return conn.execute("SELECT assignment_id, step, state FROM assignment_steps ORDER BY id").fetchall()
    finally:
        conn.close()


def output(data):
    conn = sqlite3.connect(data / "ruby.db")
    try:
        return json.loads(conn.execute("SELECT output FROM assignment_steps ORDER BY id DESC").fetchone()[0])
    finally:
        conn.close()


def item(data, key, now=NOW):
    return next(x for x in listed(data, now) if x["id"] == key)


def test_worker_waits_for_a_missing_fee_and_resumes_with_the_answer(ws):
    key = started(ws)["id"]
    assert wake(ws, NOW) == "done"
    row = item(ws, key)
    assert row["state"] == "waiting" and row["needs"] == [{"quote": "birch", "field": "delivery_fee"}]
    for n in range(1, 4):                                       # waiting costs nothing: no work, no check, no change
        before = dump(ws)
        assert wake(ws, NOW + n * TEN) == "idle" and dump(ws) == before
    assert item(ws, key)["checks_used"] == 1

    answer = {"op": "answer", "id": key, "revision": row["revision"], "quotes": [quote(**FEE)]}
    row, = items(run(ws, **answer))
    assert (row["state"], row["needs"], row["revision"]) == ("active", [], 3)
    assert row["quotes"][1]["delivery_fee"] == "95.50" and row["quotes"][0] == quote(delivery_fee="60.00", tax="75.60")
    assert run(ws, **answer) == {"ok": False, "code": "stale_revision"}
    assert [wake(ws, NOW + n * TEN) for n in (5, 6, 7)] == ["done", "done", "idle"]     # one step per wake
    assert steps(ws) == [(key, "terms", "done"), (key, "terms", "done"), (key, "compare", "done")]
    row = item(ws, key)
    assert row["state"] == "compared" and row["checks_used"] == 3
    out = output(ws)
    assert out["totals"] == {"alder": "1335.60", "birch": "1371.10"} and out["ranking"] == ["alder", "birch"]
    assert out["sources"]["birch"] == {"revision": 2, "as_of": "2027-01-06"}


@pytest.mark.parametrize("change, code", [
    ({"quotes": [quote(**{**FEE, "revision": 1})]}, "stale_quote"), ({"quotes": [quote(**{**FEE, "id": "elm"})]}, "invalid:quotes"),
    ({"quotes": [quote(**{**FEE, "vendor": "Elm"})]}, "invalid:vendor"), ({"quotes": []}, "invalid:quotes"),
    ({"quotes": [quote(**FEE)] * 2}, "invalid:quotes"), ({"quotes": [quote(**{**FEE, "delivery_fee": "free"})]}, "invalid:delivery_fee"),
    ({"revision": 1}, "stale_revision"), ({"extra": 1}, "invalid:payload")])
def test_worker_answer_is_refused_without_a_change(ws, change, code):
    key = started(ws)["id"]
    wake(ws, NOW)
    before = dump(ws)
    req = {"op": "answer", "id": key, "revision": 2, "quotes": [quote(**FEE)], **change}
    assert run(ws, **req) == {"ok": False, "code": code} and dump(ws) == before


def test_worker_answer_is_only_for_a_waiting_comparison(ws):
    key = started(ws)["id"]
    before = dump(ws)
    assert run(ws, op="answer", id=key, revision=2, quotes=[quote(**FEE)]) == {"ok": False, "code": "bad_state"}
    assert dump(ws) == before


def test_worker_partial_answer_and_foreign_currency_keep_waiting(ws):
    key = started(ws, quotes=[quote(tax=None, delivers_by=None), quote(id="birch", vendor="Birch Works", currency="EUR")])["id"]
    wake(ws, NOW)
    row = item(ws, key)
    assert row["needs"] == [{"quote": "alder", "field": "tax"}, {"quote": "alder", "field": "delivers_by"},
                            {"quote": "birch", "field": "currency"}]
    run(ws, op="answer", id=key, revision=2, quotes=[quote(revision=2)])
    assert wake(ws, NOW + TEN) == "done"
    row = item(ws, key)
    assert row["state"] == "waiting" and row["needs"] == [{"quote": "birch", "field": "currency"}]


def test_worker_ranks_by_total_then_arrival_then_id_and_says_why_others_are_out(ws):
    started(ws, quotes=[
        quote(id="d", goods="1300", delivery_fee="0", tax="0", delivers_by="2027-01-20"),
        quote(id="c", goods="1300", delivery_fee="0", tax="0", delivers_by="2027-01-20"),
        quote(id="b", goods="1300", delivery_fee="0", tax="0", delivers_by="2027-01-19"),
        quote(id="edge", goods="1500", delivery_fee="0", tax="0", delivers_by="2027-01-22"),
        quote(id="over", goods="1500", delivery_fee="0", tax="0.01", delivers_by="2027-01-23")])
    assert [wake(ws, NOW), wake(ws, NOW + TEN)] == ["done", "done"]
    out = output(ws)
    assert out["ranking"] == ["b", "c", "d", "edge"] and out["excluded"] == {"over": ["over_budget", "late"]}


def press(data, key, what):
    if what in ("pause", "cancel"):
        items(run(data, op=what, id=key))
    elif what == "restart":
        items(run(data, op="pause", id=key))
        items(run(data, op="start", id=key, revision=3))
    elif what == "hold":
        (data / "HOLD").write_text("operator hold")
    else:
        phone.write_stop(data, command="stop", now=NOW + timedelta(minutes=1), source={})


@pytest.mark.parametrize("what", ["pause", "cancel", "restart", "hold", "stop"])
def test_worker_drops_what_it_read_when_the_person_steps_in(ws, monkeypatch, what):
    key = started(ws)["id"]
    monkeypatch.setattr(worker, "_checkpoint", lambda name: press(ws, key, what))
    assert wake(ws, NOW + 2 * timedelta(minutes=1)) == "dropped"
    monkeypatch.undo()
    row = item(ws, key)
    assert row["state"] == {"pause": "paused", "cancel": "cancelled"}.get(what, "active") and row["needs"] == []
    assert steps(ws) == [(key, "terms", "dropped")] and row["checks_used"] == 1      # the attempt still counts


def test_worker_stops_for_hold_stop_and_closed_hours(ws):
    key = started(ws)["id"]
    before = dump(ws)
    (ws / "HOLD").write_text("operator hold")
    assert wake(ws, NOW) == "held" and dump(ws) == before
    (ws / "HOLD").unlink()
    assert wake(ws, NOW.replace(hour=9)) == "outside_hours" and dump(ws) == before               # 04:00 in New York
    phone.write_stop(ws, command="stop", now=NOW + TEN, source={})
    assert wake(ws, NOW + 2 * TEN) == "idle" and steps(ws) == []
    row = item(ws, key)
    assert row["state"] == "paused"                             # a STOP needs a new Start, and Controls shows it
    items(run(ws, op="start", id=key, revision=row["revision"], now=NOW + 3 * TEN))
    assert wake(ws, NOW + 3 * TEN) == "done"


def test_worker_overlapping_fire_does_not_repeat_a_step(ws, monkeypatch):
    started(ws)
    seen = []

    def overlap(name):
        monkeypatch.setattr(worker, "_checkpoint", lambda name: None)
        seen.append(wake(ws, NOW + timedelta(minutes=1)))
    monkeypatch.setattr(worker, "_checkpoint", overlap)
    assert wake(ws, NOW) == "done" and seen == ["idle"]
    assert len(steps(ws)) == 1


PROCESS = """
import sys, time
from datetime import datetime
from pathlib import Path
from ruby.assignments import worker
data = Path(sys.argv[1])
Path(sys.argv[3]).touch()
while not (data / "go").exists():
    time.sleep(0.002)
print(worker.step(data, lambda: datetime.fromisoformat(sys.argv[2])))
"""


def test_worker_processes_started_together_do_one_step(ws, tmp_path):
    started(ws)
    ready = [tmp_path / f"ready{n}" for n in range(6)]
    kids = [subprocess.Popen([sys.executable, "-B", "-c", PROCESS, str(ws), NOW.isoformat(), str(r)], cwd=CORE,
                             stdout=subprocess.PIPE, text=True) for r in ready]
    while not all(r.exists() for r in ready):
        assert all(k.poll() is None for k in kids)
    (ws / "go").touch()
    said = sorted(k.communicate(timeout=60)[0].strip() for k in kids)
    assert said == ["done"] + ["idle"] * 5 and len(steps(ws)) == 1


def test_worker_killed_step_is_taken_again_once_and_its_late_result_is_ignored(ws, monkeypatch):
    key = started(ws, quotes=STATED)["id"]

    def late(name):                                             # the first run is stuck for a whole period
        monkeypatch.setattr(worker, "_checkpoint", lambda name: None)
        assert wake(ws, NOW + timedelta(minutes=5)) == "idle"    # its claim is still good
        assert wake(ws, NOW + TEN) == "done"
    monkeypatch.setattr(worker, "_checkpoint", late)
    assert wake(ws, NOW) == "dropped"
    assert steps(ws) == [(key, "terms", "lost"), (key, "terms", "done")] and item(ws, key)["checks_used"] == 2


def killed(data, monkeypatch, now):
    """One fire that dies after its claim: the check is used, nothing is saved."""
    def die(name):
        raise SystemExit
    with monkeypatch.context() as m:
        m.setattr(worker, "_checkpoint", die)
        with pytest.raises(SystemExit):
            wake(data, now)


def set_limit(data, key, checks):
    """A comparison an earlier Ruby saved with a limit that is too low."""
    conn = sqlite3.connect(data / "ruby.db")
    with conn:
        conn.execute("UPDATE assignments SET max_checks = ? WHERE id = ?", (checks, key))
    conn.close()


def test_worker_limit_is_a_total_that_no_clock_change_refills(ws, monkeypatch):
    key = started(ws, max_checks=3, quotes=STATED, stop_on="2099-01-01", deadline="2099-01-01")["id"]
    wake(ws, NOW)
    for n in (1, 2):                                             # the second and last check
        killed(ws, monkeypatch, NOW + n * TEN)
    for now in (NOW + 3 * TEN, NOW + timedelta(days=1), NOW + timedelta(days=400), NOW - timedelta(days=400)):
        assert wake(ws, now.replace(hour=16)) == "idle"
    row = item(ws, key)
    assert row["checks_used"] == 3 == len(steps(ws)) and row["state"] == "active"
    items(run(ws, op="pause", id=key))
    assert run(ws, op="start", id=key, revision=3) == {"ok": False, "code": "limit_reached"}
    other = started(ws, max_checks=3)["id"]                       # another comparison has its own limit
    assert wake(ws, NOW + 3 * TEN) == "done" and steps(ws)[-1] == (other, "terms", "done")


def test_worker_answer_is_taken_only_when_the_checks_left_can_give_a_result(ws):
    foreign = quote(id="cedar", vendor="Cedar Depot", currency="EUR")
    key = started(ws, max_checks=3, quotes=[*request()["quotes"], foreign])["id"]
    wake(ws, NOW)
    row = item(ws, key)
    assert (row["state"], row["checks_used"], row["checks_needed"]) == ("waiting", 1, 2)
    before = dump(ws)
    fee, usd = quote(**FEE), {**foreign, "revision": 2, "currency": "USD"}
    for part in ([fee], [usd], [fee, {**usd, "currency": "EUR"}], [{**fee, "delivery_fee": None}, usd]):
        assert run(ws, op="answer", id=key, revision=2, quotes=part) == {"ok": False, "code": "limit_reached"}
    full = {"op": "answer", "id": key, "revision": 2, "quotes": [fee, usd]}
    assert run(ws, **full, now=LATER) == {"ok": False, "code": "past_stop"} and dump(ws) == before
    items(run(ws, **full))
    assert [wake(ws, NOW + n * TEN) for n in (1, 2)] == ["done", "done"]
    row = item(ws, key)
    assert row["state"] == "compared" and row["checks_used"] == 3


def test_worker_answer_with_one_check_left_is_refused(ws):
    key = started(ws)["id"]
    wake(ws, NOW)
    set_limit(ws, key, 2)
    before = dump(ws)
    assert run(ws, op="answer", id=key, revision=2, quotes=[quote(**FEE)]) == {"ok": False, "code": "limit_reached"}
    assert dump(ws) == before and items(run(ws, op="cancel", id=key))[0]["state"] == "cancelled"


def test_worker_continues_with_one_check_left_only_for_the_last_step(ws, monkeypatch):
    key = started(ws, max_checks=2, quotes=STATED)["id"]          # two checks are enough for complete quotes
    assert wake(ws, NOW) == "done" and item(ws, key)["checks_needed"] == 1
    items(run(ws, op="pause", id=key))
    items(run(ws, op="start", id=key, revision=3))
    assert wake(ws, NOW + TEN) == "done" and item(ws, key)["state"] == "compared"

    key = started(ws, max_checks=2, quotes=STATED)["id"]
    killed(ws, monkeypatch, NOW + 2 * TEN)
    row, before = item(ws, key), dump(ws)
    assert (row["checks_used"], row["checks_needed"]) == (1, 2)
    assert wake(ws, NOW + 3 * TEN) == "idle" and dump(ws) == before      # the last check is not spent on half the work
    items(run(ws, op="pause", id=key))
    assert run(ws, op="start", id=key, revision=3) == {"ok": False, "code": "limit_reached"}


def test_worker_saved_comparison_with_too_low_a_limit_is_kept_but_not_started(ws):
    for start in (False, True):                                  # a missing fee: two checks can only end in a question
        key = create(ws)["id"]
        if start:
            items(run(ws, op="start", id=key, revision=1))
        set_limit(ws, key, 2)
        row, before = item(ws, key), dump(ws)
        assert (row["state"], row["checks_needed"]) == ("active" if start else "draft", 3)
        if start:
            assert wake(ws, NOW) == "idle"
            assert run(ws, op="revise", id=key, revision=2, quotes=[quote(**{**FEE, "delivery_fee": None})])["code"] == "limit_reached"
            assert dump(ws) == before
            items(run(ws, op="revise", id=key, revision=2, quotes=[quote(**FEE)]))       # the stated fee makes two enough
            assert [wake(ws, NOW + n * TEN) for n in (1, 2)] == ["done", "done"] and item(ws, key)["state"] == "compared"
        else:
            assert run(ws, op="start", id=key, revision=1) == {"ok": False, "code": "limit_reached"} and dump(ws) == before


def test_worker_stop_date_ends_the_work_and_a_clock_set_back_does_not_strand_it(ws):
    key = started(ws)["id"]
    before = dump(ws)
    assert wake(ws, LATER) == "idle" and dump(ws) == before
    times = iter([NOW, NOW, LATER])                              # the date passes while the step runs
    assert worker.step(ws, lambda: next(times)) == "dropped"
    conn = sqlite3.connect(ws / "ruby.db")
    with conn:
        conn.execute("UPDATE assignment_steps SET state = 'claimed'")    # killed, and then the clock was set back
    conn.close()
    assert wake(ws, NOW - timedelta(days=2)) == "done"
    assert steps(ws) == [(key, "terms", "lost"), (key, "terms", "done")] and item(ws, key)["checks_used"] == 2


def test_worker_takes_turns_between_comparisons(ws):
    a, b, c = (started(ws, now=NOW + timedelta(seconds=n), quotes=STATED)["id"] for n in range(3))
    for n in range(1, 7):
        assert wake(ws, NOW + n * TEN) == "done"
    assert [s[:2] for s in steps(ws)] == [(k, step) for step in ("terms", "compare") for k in (a, b, c)]


def test_worker_without_a_started_comparison_touches_nothing(ws):
    before = dump(ws)
    assert wake(ws, NOW) == "idle" and dump(ws) == before          # an upgrade, or an enabled prep job: no authority
    create(ws)
    before = dump(ws)
    assert wake(ws, NOW) == "idle" and dump(ws) == before          # a draft is not consent
    (ws / "ruby.db").unlink()
    assert wake(ws, NOW) == "idle" and not (ws / "ruby.db").exists()


def test_worker_reply_says_whether_the_scheduled_job_is_on(ws):
    assert run(ws, op="list")["scheduled"] is False
    (ws / "mission_job").mkdir()
    for text, on in (('{"state": "enabled"}', True), ('{"state": "disabled"}', False), ("{", False), ("[]", False)):
        (ws / "mission_job" / "job.json").write_text(text)
        assert run(ws, op="list")["scheduled"] is on


@pytest.fixture
def missions_path(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent / "missions"))


def test_worker_leaves_prep_output_unchanged(tmp_path, missions_path, monkeypatch, capsys):
    """The scheduled entry point on the same enrolled prep, without and with a comparison, and with one that fails."""
    from ruby.missions import engine, worker as missions
    import test_runtime_support as support
    got = {}
    for name in ("without", "with", "broken"):
        data = support.make_ws(tmp_path, name=name)
        support.enroll(data)
        store.open_store(data).close()
        if name != "without":
            started(data, now=support.NOW, deadline="2027-03-22", stop_on="2027-03-15")
        monkeypatch.setattr(missions, "_home", lambda: data.parent)
        monkeypatch.setattr(missions, "_now", lambda: support.NOW)
        if name == "broken":
            conn = sqlite3.connect(data / "ruby.db")
            with conn:
                conn.execute("UPDATE assignments SET quotes = '{Zebra'")
            conn.close()
        rc = missions.main()
        said = capsys.readouterr().out.splitlines()
        mission, = engine.status(data)["missions"]
        files = {a["name"]: engine.read_artifact(data, support.C.engine_settings(support.C.load(data)), a["artifact_id"],
                                                 now=support.NOW)["text"]
                 for a in engine.inspect(data, mission["mission_id"])["artifacts"]}
        got[name] = rc, said, mission["status"], files
        if name == "with":
            assert listed(data, support.NOW)[0]["state"] == "waiting"
    assert got["with"] == got["without"] and got["without"][0] == 0 and len(got["without"][3]) == 4
    rc, said, *rest = got["broken"]
    assert rc == 1 and rest == list(got["without"][2:])
    assert said == [*got["without"][1], "ruby missions: comparison check failed (internal:JSONDecodeError)"]

    data = support.make_ws(tmp_path, name="prep-refused")
    store.open_store(data).close()
    started(data, now=support.NOW, deadline="2027-03-22", stop_on="2027-03-15")
    support.enroll(data)
    (data / "missions" / "runtime" / "config.json").write_text("{")
    assert missions.main() == 1 and "ruby missions: not run (" in capsys.readouterr().out
    assert listed(data, support.NOW)[0]["state"] == "waiting"      # each side keeps its own trouble


def test_worker_through_the_real_scheduler(tmp_path, missions_path):
    """Hermes' own cron store and runner start the fixed entry in a disposable profile; each fire is a new process."""
    import test_runtime_scheduler as real
    if not (real.AGENT / "cron" / "jobs.py").exists():
        pytest.skip("installed Hermes not present")
    home = real.make_home(tmp_path)
    ws, sched = home / "workspace", real.Sched(home, tmp_path)
    store.open_store(ws).close()
    jid = sched("enable")["job_id"]
    first = real.daytime_slot()
    sched("set_next", id=jid, at=first.isoformat())
    due = 0                                                       # fires that had a step to do

    def fire(expect):
        nonlocal due
        out = sched.fire(jid)
        due += expect is not None
        assert out["ok"] is (expect != "killed") and "Alder" not in json.dumps(out), out
        assert len(steps(ws)) == due and (expect is None or steps(ws)[-1][1:] == expect_row[expect])
        return listed(ws, datetime.fromisoformat(out["slot"]))
    expect_row = {"terms": ("terms", "done"), "compare": ("compare", "done"), "killed": ("terms", "claimed")}

    key = create(ws, stop_on="2099-01-15", deadline="2099-01-22")["id"]
    fire(None)                                                    # a draft
    assert run(ws, op="list")["scheduled"] is True
    items(run(ws, op="start", id=key, revision=1, now=first))
    row, = fire("terms")
    assert row["state"] == "waiting" and row["needs"] == [{"quote": "birch", "field": "delivery_fee"}]
    fire(None)                                                    # waiting
    items(run(ws, op="answer", id=key, revision=2, quotes=[quote(**FEE)], now=first))

    installed = home / "scripts" / "ruby" / "assignments" / "worker.py"
    code = installed.read_text()
    installed.write_text(code + "\n\ndef _checkpoint(name):\n    import os\n    os._exit(9)\n")
    row, = fire("killed")                                         # the process dies after it took the step
    installed.write_text(code)
    assert row["state"] == "active"
    again = subprocess.run([sys.executable, "-B", str(home / "scripts" / "ruby_missions.py")], env=sched.env, cwd=home,
                           capture_output=True, text=True, timeout=120)
    assert again.returncode == 1 and "already_started" in again.stdout and len(steps(ws)) == due    # the same slot again
    fire("terms")                                                 # the next slot takes it up
    row, = fire("compare")
    assert row["state"] == "compared" and row["checks_used"] == due == 4
    fire(None)
    assert not (ws / "missions").exists()                         # prep was never set up, and still is not


# ---------------------------------------------------------------- the result (sourced, dated, one current version)

def offer(key, goods, fee, tax, by, revision=1, as_of="2027-01-04", **over):
    vendor = {"alder": "Alder Supply", "birch": "Birch Works", "cedar": "Cedar Depot"}[key]
    return quote(id=key, vendor=vendor, revision=revision, as_of=as_of, goods=goods, delivery_fee=fee, tax=tax,
                 delivers_by=f"2027-01-{by}", **over)


ALDER = offer("alder", "1200.00", "60.00", "75.60", 19)
BIRCH = offer("birch", "1150.00", "95.50", "74.73", 22)
CEDAR = offer("cedar", "1335.00", "80.00", "85.00", 20)
ALDER_2 = offer("alder", "1120.00", "60.00", "70.80", 19, revision=2, as_of="2027-01-06")


def finished(data, quotes=(ALDER, BIRCH, CEDAR), **over):
    """A started comparison after its two steps, at NOW and ten minutes later."""
    key = started(data, quotes=list(quotes), **over)["id"]
    assert [wake(data, NOW), wake(data, NOW + TEN)] == ["done", "done"]
    return item(data, key)


# Totals, order and reasons were worked out by hand, not with Ruby's code.
@pytest.mark.parametrize("quotes, totals, ranking, excluded", [
    ([ALDER, BIRCH, offer("cedar", "1090.00", "45.25", "68.11", 28)],
     {"alder": "1335.60", "birch": "1320.23", "cedar": "1203.36"}, ["birch", "alder"], {"cedar": ["late"]}),
    ([ALDER, BIRCH, CEDAR],                                                    # Cedar is exactly the budget
     {"alder": "1335.60", "birch": "1320.23", "cedar": "1500.00"}, ["birch", "alder", "cedar"], {}),
    ([BIRCH, offer("alder", "899.50", "20.00", "30.50", 21)],                  # by amount, not as text
     {"birch": "1320.23", "alder": "950.00"}, ["alder", "birch"], {}),
    ([ALDER_2, BIRCH, CEDAR],
     {"alder": "1250.80", "birch": "1320.23", "cedar": "1500.00"}, ["alder", "birch", "cedar"], {}),
    ([offer("alder", "1480.00", "60.00", "92.40", 19), {**BIRCH, "delivers_by": "2027-01-25"},
      offer("cedar", "1600.00", "0.00", "96.00", 29)],
     {"alder": "1632.40", "birch": "1320.23", "cedar": "1696.00"}, [],
     {"alder": ["over_budget"], "birch": ["late"], "cedar": ["over_budget", "late"]}),
])
def test_result_matches_the_ranking_worked_out_by_hand(ws, quotes, totals, ranking, excluded):
    row = finished(ws, quotes)
    assert row["state"] == "compared"
    got = row["result"]
    assert (got["totals"], got["ranking"], got["excluded"]) == (totals, ranking, excluded)
    assert got["decision"] == ("choose" if ranking else "no_match")
    assert got["at"] == store.iso(NOW + TEN)                                   # dated, and every figure has its source
    assert got["sources"] == {q["id"]: {"revision": q["revision"], "as_of": q["as_of"]} for q in quotes}
    assert got["checked"] == dict.fromkeys(totals, store.iso(NOW))


def test_result_is_withheld_while_a_fee_is_missing_or_a_currency_differs(ws):
    for quotes, need in (([ALDER, {**BIRCH, "delivery_fee": None}, CEDAR], "delivery_fee"),
                         ([ALDER, {**BIRCH, "currency": "EUR"}, CEDAR], "currency")):
        key = started(ws, quotes=quotes)["id"]
        assert item(ws, key)["result"] is None
        assert wake(ws, NOW) == "done" and wake(ws, NOW + TEN) == "idle"
        row = item(ws, key)
        assert (row["state"], row["result"], row["needs"]) == ("waiting", None, [{"quote": "birch", "field": need}])
        items(run(ws, op="answer", id=key, revision=2, quotes=[{**BIRCH, "revision": 2}]))
        assert [wake(ws, NOW + n * TEN) for n in (2, 3)] == ["done", "done"]
        assert item(ws, key)["result"]["ranking"] == ["birch", "alder", "cedar"]


def test_result_revised_quote_takes_it_back_and_only_that_quote_is_worked_out_again(ws):
    other = finished(ws)
    row = finished(ws)
    key = row["id"]
    row, = [x for x in items(run(ws, op="revise", id=key, revision=2, quotes=[ALDER_2])) if x["id"] == key]
    assert (row["state"], row["revision"], row["result"]) == ("active", 3, None)       # the old one no longer counts
    assert wake(ws, NOW + 5 * TEN) == "done" and item(ws, key)["result"] is None
    assert wake(ws, NOW + 6 * TEN) == "done"
    got = item(ws, key)["result"]
    assert got["ranking"] == ["alder", "birch", "cedar"] and got["totals"]["alder"] == "1250.80"
    assert got["sources"]["alder"] == {"revision": 2, "as_of": "2027-01-06"} and got["at"] == store.iso(NOW + 6 * TEN)
    assert got["checked"] == {"alder": store.iso(NOW + 5 * TEN), "birch": store.iso(NOW), "cedar": store.iso(NOW)}
    assert item(ws, other["id"]) == other


def test_result_revised_quote_in_another_currency_waits_until_it_is_corrected(ws):
    key = finished(ws, max_checks=6)["id"]
    items(run(ws, op="revise", id=key, revision=2, quotes=[{**ALDER_2, "currency": "EUR"}]))
    assert wake(ws, NOW + 2 * TEN) == "done"
    row = item(ws, key)
    assert (row["state"], row["result"], row["needs"]) == ("waiting", None, [{"quote": "alder", "field": "currency"}])
    assert "alder" not in output(ws)["totals"]                                 # a EUR amount is never added up as USD
    items(run(ws, op="answer", id=key, revision=3, quotes=[{**ALDER_2, "revision": 3}]))
    assert [wake(ws, NOW + n * TEN) for n in (3, 4)] == ["done", "done"]
    row = item(ws, key)
    assert row["result"]["ranking"] == ["alder", "birch", "cedar"] and row["checks_used"] == 5


def test_result_revised_quote_with_a_missing_amount_waits_again(ws):
    key = finished(ws, max_checks=4)["id"]
    before = dump(ws)                                           # two checks left: enough for a complete version only
    assert run(ws, op="revise", id=key, revision=2, quotes=[{**ALDER_2, "tax": None}]) == {"ok": False, "code": "limit_reached"}
    assert dump(ws) == before
    key = finished(ws)["id"]
    items(run(ws, op="revise", id=key, revision=2, quotes=[{**ALDER_2, "tax": None}]))
    assert wake(ws, NOW + 2 * TEN) == "done"
    row = item(ws, key)
    assert (row["state"], row["result"], row["needs"]) == ("waiting", None, [{"quote": "alder", "field": "tax"}])


@pytest.mark.parametrize("fires", [0, 1])
def test_result_uses_a_quote_revised_while_ruby_works(ws, monkeypatch, fires):
    key = started(ws, quotes=[ALDER, BIRCH, CEDAR])["id"]
    for n in range(fires):
        assert wake(ws, NOW + n * TEN) == "done"
    monkeypatch.setattr(worker, "_checkpoint",
                        lambda name: items(run(ws, op="revise", id=key, revision=2, quotes=[ALDER_2])))
    assert wake(ws, NOW + 2 * TEN) == "dropped" and item(ws, key)["result"] is None
    monkeypatch.undo()
    assert [wake(ws, NOW + n * TEN) for n in (3, 4, 5)] == ["done", "done", "idle"]
    assert item(ws, key)["result"]["ranking"] == ["alder", "birch", "cedar"]


@pytest.mark.parametrize("change, code", [
    ({"quotes": [ALDER]}, "stale_quote"), ({"revision": 1}, "stale_revision"), ({"quotes": []}, "invalid:quotes"),
    ({"quotes": [{**ALDER_2, "vendor": "Elm"}]}, "invalid:vendor")])
def test_result_stays_when_a_stale_or_wrong_revision_arrives(ws, change, code):
    key = finished(ws, [{**ALDER, "revision": 2}, BIRCH, CEDAR])["id"]
    before = dump(ws)
    req = {"op": "revise", "id": key, "revision": 2, "quotes": [{**ALDER_2, "revision": 3}], **change}
    assert run(ws, **req) == {"ok": False, "code": code} and dump(ws) == before


def test_result_is_not_taken_back_without_the_checks_or_time_to_replace_it(ws):
    key = finished(ws, max_checks=3)["id"]
    before = dump(ws)
    req = {"op": "revise", "id": key, "revision": 2, "quotes": [ALDER_2]}
    assert run(ws, **req) == {"ok": False, "code": "limit_reached"}
    assert run(ws, **req, now=LATER) == {"ok": False, "code": "past_stop"} and dump(ws) == before


def test_result_is_delivered_once(ws, monkeypatch):
    key = started(ws, quotes=[ALDER, BIRCH, CEDAR])["id"]
    wake(ws, NOW)

    def late(name):                                             # stuck on the last step while a later fire finishes it
        monkeypatch.setattr(worker, "_checkpoint", lambda name: None)
        assert wake(ws, NOW + 2 * TEN) == "done"
    monkeypatch.setattr(worker, "_checkpoint", late)
    assert wake(ws, NOW + TEN) == "dropped"
    assert steps(ws)[1:] == [(key, "compare", "lost"), (key, "compare", "done")]
    before = dump(ws)
    assert wake(ws, NOW + 3 * TEN) == "idle" and dump(ws) == before
    assert item(ws, key)["result"]["at"] == store.iso(NOW + 2 * TEN)


def test_result_is_closed_only_by_the_person_and_no_goal_changes(ws):
    ctx, gid, _ = goal(ws)
    goals_before = [tuple(r) for table in ("goals", "goal_entries") for r in ctx.conn.execute(f"SELECT * FROM {table}")]
    row = finished(ws, goal_id=gid)
    key = row["id"]
    for n in range(2, 5):                                       # Ruby never closes it herself, however long it takes
        assert wake(ws, NOW + n * TEN) == "idle"
    assert item(ws, key, LATER)["state"] == "compared"
    assert run(ws, op="close", id=key, revision=1) == {"ok": False, "code": "stale_revision"}
    closed, = items(run(ws, op="close", id=key, revision=2, now=LATER))        # also after the stop date
    assert closed["state"] == "closed" and closed["result"] == row["result"]
    before = dump(ws)
    assert items(run(ws, op="close", id=key, revision=2)) == [{**closed, "past_stop": False}] and dump(ws) == before
    for req in ({"op": "revise", "revision": 3, "quotes": [ALDER_2]}, {"op": "start", "revision": 3}, {"op": "cancel"}):
        assert run(ws, id=key, **req) == {"ok": False, "code": "bad_state"}
    assert wake(ws, NOW + 9 * TEN) == "idle" and dump(ws) == before
    assert [tuple(r) for table in ("goals", "goal_entries")
            for r in ctx.conn.execute(f"SELECT * FROM {table}")] == goals_before
    ctx.conn.close()


def test_result_must_exist_before_a_close_and_a_closed_one_frees_its_place(ws, monkeypatch):
    key = started(ws, quotes=[ALDER, BIRCH, CEDAR])["id"]
    assert run(ws, op="close", id=key, revision=2) == {"ok": False, "code": "bad_state"}
    assert [wake(ws, NOW), wake(ws, NOW + TEN)] == ["done", "done"]
    monkeypatch.setattr(lifecycle, "OPEN_MAX", 1)
    assert lifecycle.command(ws, request(), now=NOW) == {"ok": False, "code": "too_many"}
    items(run(ws, op="close", id=key, revision=2))
    assert [x["state"] for x in items(lifecycle.command(ws, request(), now=NOW))] == ["draft", "closed"]
