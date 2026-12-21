"""Independent fictional component boundaries for the integrated review host."""
from contextlib import closing
from io import BytesIO, StringIO
import json
import sqlite3
import pytest
from examples.opportunity_review import main
from ruby.preview_opportunities import Practice, Permit, Refused
from test_r14_integration import feed, NOW


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as conn:
        yield conn


def grant(epoch=1, consent=True):
    return Permit("fictionalScope", epoch, True, True, consent)


def run(db, feed, delta=0, epoch=1, events=()):
    feed.update(observed=NOW+delta, feedback=list(events))
    feed["review"]["review_at"] = NOW+delta
    return Practice(db, lambda: grant(epoch), lambda: feed, lambda: NOW+delta).review()


def body(db):
    return db.execute("SELECT body FROM opportunity_state").fetchone()[0]


def test_preserve_last_review_before_cutoff(db, feed):
    for row in feed["discovery"]["records"]:
        row["registration"] = NOW+1800
    feed["planning"]["tasks"][0].update(priority=3, due=NOW+21600)
    chosen, = run(db, feed)["items"]
    assert chosen["decision_by"] == NOW+1800, chosen


@pytest.mark.parametrize("action", ["snooze", "follow_up"])
def test_request_for_stable_future_task(db, feed, action):
    feed["discovery"] = None
    feed["planning"]["locations"] = [[NOW+10800, NOW+21600, "home"]]
    first, = run(db, feed)["items"]
    assert "15:00" in first["text"]
    event = dict(id=first["id"], action=action, at=NOW+3600)
    assert not run(db, feed, 1, events=[event])["items"]
    again, = run(db, feed, 3600)["items"]
    assert again["text"] == first["text"]


@pytest.mark.parametrize("replacement", ["blank", "older"])
def test_existing_row_cannot_restart_budget(db, feed, replacement):
    feed["review"].update(private_review=False)
    assert not run(db, feed)["items"]
    prior = body(db)
    feed["review"].update(private_review=True)
    shown, = run(db, feed, 1)["items"]
    # Storage fault: preserve the newer epoch and checked watermark.
    with db:
        db.execute("UPDATE opportunity_state SET body=?", ("{}" if replacement == "blank" else prior,))
    with pytest.raises(Refused):
        assert not run(db, feed, 2)["items"], shown["kind"]


def pending(db, feed):
    feed["planning"] = None
    for row in feed["discovery"]["records"]:
        row["registration"] = NOW+14400
    first, = run(db, feed)["items"]
    request = dict(id=first["id"], action="follow_up", at=NOW+3600)
    assert not run(db, feed, 1, events=[request])["items"]
    return first


def test_generation_change_and_revocation(db, feed):
    pending(db, feed)
    saved = body(db)
    with pytest.raises(Refused):
        Practice(db, lambda: grant(2, False), lambda: pytest.fail("read"), lambda: NOW+2).review()
    assert saved == body(db)
    assert not run(db, feed, 3600, epoch=3)["items"]
    with pytest.raises(Refused):
        run(db, feed, 3601, epoch=1)


def test_requested_return_spends_capacity(db, feed):
    first = pending(db, feed)
    feed["review"].update(reserved=2)
    assert run(db, feed, 3600)["counts"]["budget"] == 1
    feed["review"].update(reserved=1)
    assert run(db, feed, 3601)["items"][0]["id"] == first["id"]
    assert run(db, feed, 7201)["counts"]["budget"] == 1
    feed["review"].update(reserved=0)
    assert not run(db, feed, 7202)["items"]
    dump = "".join(db.iterdump())
    assert all(x not in dump for x in ("Silver Tide", "fictionalScope", "band1", "gig1"))


def test_revoke_on_final_grant_read_rolls_back(db, feed):
    grants = iter([grant(), grant(), grant(2, False)])
    with pytest.raises(Refused):
        Practice(db, lambda: next(grants), lambda: feed, lambda: NOW).review()
    assert not db.in_transaction and not db.total_changes
    assert run(db, feed, epoch=3)["items"]


def test_commit_failure_does_not_consume_review(db, feed):
    def deny_commit(op, arg, *_):
        if op == sqlite3.SQLITE_TRANSACTION and arg == "COMMIT":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    db.set_authorizer(deny_commit)
    with pytest.raises(Refused):
        run(db, feed)
    db.set_authorizer(None)
    assert not db.in_transaction and run(db, feed)["items"]


def test_cli_rejects_duplicate_fields_without_echo(feed):
    raw = json.dumps(dict(snapshot=feed, now=NOW, generation=1)).encode()
    out = StringIO()
    assert main(["--fictional"], BytesIO(b'{"generation":"hidden",'+raw[1:]), out) == 1
    assert json.loads(out.getvalue()) == {"status":"refused"}


def test_missing_reply_rechecks_gate_and_is_single_use(db, feed):
    feed["discovery"] = None
    feed["planning"]["tasks"][0]["label"] = "repot_basil"
    question, = run(db, feed)["items"]
    event = dict(id=question["id"], action="missing")
    feed["review"]["private_review"] = False
    with pytest.raises(Refused):
        run(db, feed, 1, events=[event])
    feed["review"]["private_review"] = True
    result = run(db, feed, 2, events=[event])
    assert result["reply"] and not result["items"]
    with pytest.raises(Refused):
        run(db, feed, 3, events=[event])
