"""Fictional strict-shadow journeys. No provider, transport, or fabricated delivery."""
import json
import re
import sqlite3
from contextlib import closing
from datetime import timedelta

import pytest

from judge_helpers import decision
from test_loop_ledger import at, choice, world
from ruby import paths, personal, store, tick, watch_controls
from ruby.router import RouterResult

NOW = at(1, 6)
STAMP = int(NOW.timestamp())
TRAVEL = dict(topic="travel", contexts=["solo"], cents=None, routine=True, deadline=False)
WORK = dict(TRAVEL, topic="work", contexts=["family"])
NORMAL = dict(TRAVEL, topic="warranty")


class Fixture:
    def __init__(self, change):
        self.change = change

    def wait_ready(self, *args, **kwargs):
        return RouterResult("ok")

    def complete(self, messages, *args, **kwargs):
        self.text = messages[-1]["content"]
        ref = re.findall(r'^<record ref="([^"]+)"', self.text, re.M)[0]
        self.change()
        return RouterResult("ok", decision("offer", ref, "Would you like help reviewing your checklist?"))


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as private:
        with private:
            for text in ("Defer routine work during family time",
                         "When traveling alone, prioritize convenience over hotel amenities"):
                personal.confirm(private, "ruby", STAMP, personal.propose(text))
        yield private


def fire(world, db, items, *, change=lambda: None, enabled=True, grant=lambda: "v1", due=None):
    with closing(store.open_store(world.data)) as conn, conn:
        for ref in items:
            # M1: a scan due date is shown only with its ``confirmed_due`` proof (Beta 10.5)
            when = (due or {}).get(ref)
            conn.execute("INSERT INTO candidates(item_ref,lane,source,status,kind,text,due,payload,created_at) "
                         "VALUES (?,'personal','session_scan','open','follow_up','Review checklist',?,?,?)",
                         (ref, when, json.dumps({"confirmed_due": when}) if when else None, store.iso(NOW)))
    judge = Fixture(change)
    kw = {}
    if enabled:
        from ruby.preview_judgment import PreviewJudgment
        kw["preview_judgment"] = PreviewJudgment(db, "ruby", judge,
                                                  lambda record: items[record["ref"]], grant)
    result = tick.run(now=NOW, judge_router=judge, clock=lambda: 0, **kw)
    with closing(store.open_store(world.data)) as conn:
        offers = list(map(tuple, conn.execute("SELECT item_ref,shadow FROM offers")))
        assert not conn.execute("SELECT 1 FROM deliveries").fetchone()
    return result, offers, getattr(judge, "text", "")


@pytest.mark.parametrize("enabled,pick", [(False, "scan:a"), (True, "scan:b")])
def test_current_tick(world, db, enabled, pick):
    result, offers, text = fire(world, db, {"scan:a": NORMAL, "scan:b": TRAVEL}, enabled=enabled)
    assert result["reason"] == "shadow_prepared", result
    assert offers == [(pick, 1)]
    assert "convenience" not in text and "solo_travel" not in text


def test_not_equal_priority(world, db):
    result, offers, _ = fire(world, db, {"scan:a": NORMAL, "scan:b": TRAVEL}, due={"scan:a": "2027-01-07"})
    assert offers == [("scan:a", 1)], result


@pytest.mark.parametrize("item,expected", [(WORK, "defer"), (dict(WORK, deadline=True), "shadow_prepared")])
def test_timing(world, db, item, expected):
    result, offers, _ = fire(world, db, {"scan:a": item})
    assert result["reason"] == expected, result
    assert bool(offers) == item["deadline"]


@pytest.mark.parametrize("what", ["policy", "grant", "hold", "memory", "closed", "priority"])
def test_revoked_during_selection(world, db, what):
    grants = ["v1"]

    def change():
        if what == "policy":
            (world.data / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1"}))
        elif what == "grant":
            grants[0] = "v2"
        elif what == "hold":
            paths.hold_path(world.data).touch()
        elif what == "priority":
            with closing(store.open_store(world.data)) as conn, conn:
                conn.execute("UPDATE candidates SET confidence=0.45 WHERE item_ref='scan:a'")
        elif what == "closed":
            with closing(store.open_store(world.data)) as conn, conn:
                conn.execute("UPDATE candidates SET status='closed'")
        else:
            with db:
                personal.manage(db, "ruby", STAMP, {"op": "delete", "id": "p2"})
    result, offers, text = fire(world, db, {"scan:a": NORMAL, "scan:b": TRAVEL}, change=change,
                                grant=lambda: grants[0])
    assert text and not offers and result["outcome"] == "dropped", result


def present(world, db):
    from ruby.preview_judgment import Presentation
    world.grant = watch_controls.command(world.data, "opt-in")["grant"]
    world.record("hotel")
    world.checkin(at(12, 16, y=2026), (world.item("hotel"),))
    key = world.key("hotel")
    binding = Presentation(db, "ruby", world.data, key, 1, NORMAL, NOW, lambda: world.grant)
    receipt = choice(world.checkin(NOW), key).receipt
    return binding, receipt


@pytest.mark.parametrize("label,vote", [("useful", "accepted"), ("irrelevant", "rejected"), ("correct", "corrected")])
def test_final_receipt(world, db, label, vote):
    binding, receipt = present(world, db)
    when = NOW + timedelta(minutes=1)
    assert not binding.finalize(receipt, "unknown", when)
    assert not binding.finalize("0" * 48, label, when)
    assert binding.finalize(receipt, label, when)
    assert not binding.finalize(receipt, label, when)
    assert not binding.finalize(receipt, "irrelevant", when)
    state = personal.manage(db, "ruby", STAMP + 60, {"op": "state"})
    assert state["preferences"][-1]["evidence"][vote] == 1


@pytest.mark.parametrize("what", ["delete", "pause", "changed", "late", "revision"])
def test_no_stale_feedback(world, db, what):
    binding, receipt = present(world, db)
    when = NOW + timedelta(minutes=1)
    if what == "delete":
        with db:
            personal.manage(db, "ruby", STAMP, {"op": "delete", "id": "p1"})
    elif what == "pause":
        watch_controls.command(world.data, "pause")
    elif what == "changed":
        assert world.respond(receipt, "handled", when)
    elif what == "revision":
        with closing(store.open_store(world.data)) as conn, conn:
            conn.execute("UPDATE responsibilities SET revision=2")
    else:
        when += timedelta(days=5)
    assert not binding.finalize(receipt, "useful", when)
    assert db.execute("SELECT count(*) FROM personal_seen").fetchone()[0] == 0


@pytest.mark.parametrize("what", ["no_grant", "not_strict", "held"])
def test_no_private_access(world, db, what):
    if what == "not_strict":
        (world.data / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1"}))
    if what == "held":
        paths.hold_path(world.data).touch()
    trace = []
    db.set_trace_callback(trace.append)
    _, offers, text = fire(world, db, {"scan:a": WORK}, grant=lambda: None if what == "no_grant" else "v1")
    assert not trace and not text and not offers


def test_no_rearm_after_delete(world, db):
    from ruby.preview_judgment import Presentation
    _, receipt = present(world, db)
    assert receipt
    with db:
        personal.manage(db, "ruby", STAMP, {"op": "delete", "id": "p1"})
    with pytest.raises(ValueError):
        Presentation(db, "ruby", world.data, world.key("hotel"), 1, NORMAL, NOW, lambda: world.grant)


def test_quiet_and_recheck(world, db):
    with db:
        personal.confirm(db, "ruby", STAMP,
                         personal.propose("Don't interrupt me with routine work matters during personal time"))
    result, offers, text = fire(world, db, {"scan:a": dict(WORK, contexts=["personal"])})
    assert text and not offers and result["reason"] == "quiet"


def test_private_rollback_after_final_receipt(world, db, monkeypatch):
    binding, receipt = present(world, db)
    observe = personal.observe

    def revoke(*args):
        result = observe(*args)
        watch_controls.command(world.data, "pause")
        return result

    monkeypatch.setattr(personal, "observe", revoke)
    assert not binding.finalize(receipt, "useful", NOW)
    assert not db.in_transaction and not db.execute("SELECT 1 FROM personal_seen").fetchone()
    with closing(store.open_store(world.data)) as conn:
        assert conn.execute("SELECT label FROM practice_replies").fetchone()[0] == "useful"

@pytest.mark.parametrize("op", ["pause", "revoke"])
def test_explicit_stop_before_private_sql(world, db, op):
    watch_controls.command(world.data, "opt-in")
    watch_controls.command(world.data, op)
    trace = []
    db.set_trace_callback(trace.append)
    _, offers, text = fire(world, db, {"scan:a": WORK})
    assert not trace and not offers and not text


def test_consent_rotates_during_selection(world, db):
    watch_controls.command(world.data, "opt-in")

    def rotate():
        watch_controls.command(world.data, "pause")
        watch_controls.command(world.data, "opt-in")

    result, offers, text = fire(world, db, {"scan:a": NORMAL}, change=rotate)
    assert text and not offers and result["reason"] == "practice_changed"


def test_stopped_feedback_does_not_touch_private_db(world, db):
    binding, receipt = present(world, db)
    watch_controls.command(world.data, "revoke")
    trace = []
    db.set_trace_callback(trace.append)
    assert not binding.finalize(receipt, "useful", NOW)
    assert not trace


@pytest.mark.parametrize("mutation", ["other", "delete", "disable_undo"])
def test_delayed_feedback_generation(world, db, mutation):
    binding, receipt = present(world, db)
    with db:
        if mutation == "other":
            personal.confirm(db, "other", STAMP, personal.propose("Defer routine work during family time"))
        else:
            personal.manage(db, "ruby", STAMP, {"op": mutation.split("_")[0], "id": "p1"})
            if mutation == "disable_undo":
                personal.manage(db, "ruby", STAMP, {"op": "undo"})
        db.execute("CREATE TABLE unrelated(id INTEGER)")
        db.execute("INSERT INTO unrelated VALUES(1)")
    when = NOW + timedelta(minutes=30)
    assert binding.finalize(receipt, "useful", when) is (mutation == "other")
    assert not binding.finalize(receipt, "useful", when)


@pytest.mark.parametrize("case", ["clear", "still_deferred", "missed", "rotated", "missing"])
def test_one_slot_only(world, db, case):
    from ruby.preview_judgment import PreviewJudgment
    watch_controls.command(world.data, "opt-in")
    result, offers, _ = fire(world, db, {"scan:a": WORK})
    assert not offers and result["reason"] == "defer"
    if case == "rotated":
        watch_controls.command(world.data, "pause")
        watch_controls.command(world.data, "opt-in")
    for n in ([2] if case == "missed" else [1, 2]):
        judge = Fixture(lambda: None)
        current = WORK if case == "still_deferred" else dict(WORK, contexts=["professional"])
        adapter = PreviewJudgment(db, "ruby", judge, lambda row: None if case == "missing" else current,
                                  lambda: "v2")
        result = tick.run(now=NOW + timedelta(minutes=30*n), judge_router=judge, clock=lambda: 0,
                          preview_judgment=adapter)
        if n == 1 and case in ("clear", "still_deferred"):
            assert result["reason"] == ("defer" if case == "still_deferred" else "shadow_prepared")
        else:
            assert not hasattr(judge, "text"), result
