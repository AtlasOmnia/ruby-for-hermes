"""Storage and local consent boundary, independent of the decision functions."""
from contextlib import closing
import sqlite3

import pytest
from ruby.preview_opportunities import Practice, Permit, Refused, decode


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as db:
        yield db


def permit(epoch=1):
    return Permit("demo", epoch, True, True, True)


def transition(previous, snapshot, now):
    return {"n": previous.get("n", 0)+1}, {"items": [snapshot["word"]]}


def test_no_read_without_authority(db):
    for grant in (None, True, permit(False), Permit("demo", 1, True, True, False),
                  Permit("demo", 1, True, False, True), Permit("demo", 1, 1, True, True)):
        host = Practice(db, lambda: grant, lambda: pytest.fail("unauthorized read"), lambda: 100)
        with pytest.raises(Refused):
            host._apply(transition)
    assert not db.total_changes


def test_committed_state_is_scoped_without_text_and_clock_cannot_reverse(db):
    now = [100]
    def run(epoch):
        return Practice(db, lambda: permit(epoch), lambda: {"word":"fictional"}, lambda: now[0])._apply(transition)
    assert run(1) == {"items":["fictional"]}
    now[0] += 1
    run(1)
    assert '"n":2' in ''.join(db.iterdump())
    now[0] += 1
    run(2)
    assert '"n":2' not in ''.join(db.iterdump())
    assert 'fictional' not in ''.join(db.iterdump())
    now[0] += 1
    with pytest.raises(Refused):
        run(1)
    now[0] = 99
    with pytest.raises(Refused):
        run(2)


@pytest.mark.parametrize("changed", ["time", "snapshot", "consent", "write", "error"])
def test_revalidate_before_commit(db, changed):
    values = dict(time=100, snapshot={"word":"first"}, consent=permit())
    host = Practice(db, lambda: values["consent"], lambda: values["snapshot"], lambda: values["time"])
    db.execute("create table scratch(x)")
    def mutate(*args):
        if changed == "time": values["time"] += 1
        if changed == "snapshot": values["snapshot"]["word"] = "other"
        if changed == "consent": values["consent"] = None
        if changed == "write": db.execute("insert into scratch values (1)")
        if changed == "error": raise ValueError("payload")
        return transition(*args)
    with pytest.raises(Refused) as exc:
        host._apply(mutate)
    assert 'payload' not in str(exc.value)
    assert not db.in_transaction and not db.execute("select * from scratch").fetchall()
    assert 'INSERT' not in ''.join(db.iterdump())


def test_outer_transaction_untouched(db):
    db.execute("BEGIN")
    with pytest.raises(Refused):
        Practice(db,permit,dict,lambda:100)._apply(transition)
    assert db.in_transaction


@pytest.mark.parametrize('bad', [b'{"x":true,"x":false}',b'{"x":NaN}',b'null',b'[]',pytest.param(b' '*1048577, id='oversize')])
def test_strict_json(bad):
    with pytest.raises(ValueError):
        decode(bad)
