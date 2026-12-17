from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from threading import Barrier

import pytest

from ruby import responsibilities as w, store

KEY = w.Key("a" * 64, "b" * 64, True)
SIGNAL = w.Signal(KEY, 1, "c" * 64, 100, 120, 200)


@pytest.fixture
def db(tmp_path):
    with closing(store.connect(tmp_path / "test.db")) as conn:
        store.migrate(conn)
        yield conn


def test_extension_rollback_and_restart(db, tmp_path):
    v = store.schema_version(db)
    assert w.due(db, KEY.scope, shadow=True, now=120) == []
    db.execute("BEGIN")
    assert w.observe(db, SIGNAL, now=100)
    db.rollback()
    assert not db.execute("SELECT name FROM sqlite_master WHERE name='responsibilities'").fetchall()
    assert w.observe(db, SIGNAL, now=100)
    db.close()
    with closing(store.connect(tmp_path / "test.db")) as reopened:
        assert store.migrate(reopened) == v
        assert not w.observe(reopened, SIGNAL, now=110)
        assert not w.due(reopened, KEY.scope, shadow=True, now=119)
        assert w.due(reopened, KEY.scope, shadow=True, now=120) == [SIGNAL]
        assert not w.due(reopened, KEY.scope, shadow=True, now=200)


def test_parallel_duplicates_and_revisions(db, tmp_path):
    barrier = Barrier(6)

    def write(i):
        with closing(store.connect(tmp_path / "test.db")) as conn:
            barrier.wait(timeout=10)
            return w.observe(conn, replace(SIGNAL, revision=i), now=100)

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert sum(pool.map(write, [1]*6)) == 1
        list(pool.map(write, [3, 5, 4, 2, 4, 2]))
    assert w.due(db, KEY.scope, shadow=True, now=130) == [replace(SIGNAL, revision=5)]


def test_scoped_closure_and_forget(db):
    for key in [KEY, replace(KEY, shadow=False), replace(KEY, scope="d"*64)]:
        assert w.observe(db, replace(SIGNAL, key=key), now=100)
    assert w.observe(db, replace(SIGNAL, revision=2), now=110)
    assert not w.finish(db, KEY, revision=1, reason="handled")
    assert w.finish(db, KEY, revision=2, reason="handled")
    assert not w.observe(db, replace(SIGNAL, revision=3), now=111)
    assert not w.due(db, KEY.scope, shadow=True, now=120)
    assert len(w.due(db, KEY.scope, shadow=False, now=120)) == 1
    assert len(w.due(db, "d"*64, shadow=True, now=120)) == 1
    w.forget(db, KEY)
    assert not w.observe(db, SIGNAL, now=130)
    row = db.execute("SELECT * FROM responsibilities WHERE shadow=1 AND scope=?", (KEY.scope,)).fetchone()
    assert row["evidence"] is None and row["deadline"] is None and row["status"] == "forgotten"


def test_expiry_and_purge(db):
    w.observe(db, SIGNAL, now=100)
    assert w.purge(db, KEY.scope, shadow=True, now=199) == 0
    assert w.purge(db, KEY.scope, shadow=True, now=200) == 1
    assert not w.observe(db, replace(SIGNAL, revision=2, deadline=500), now=201)
    assert not w.due(db, KEY.scope, shadow=True, now=130)


@pytest.mark.parametrize("changes", [dict(revision=True), dict(revision=-1), dict(evidence="raw message"),
    dict(checked_at=101), dict(next_check=200), dict(next_check=99), dict(deadline=100),
    dict(key=replace(KEY, shadow=1)), dict(key=replace(KEY, scope="account"))])
def test_invalid_input(db, changes):
    with pytest.raises(ValueError):
        w.observe(db, replace(SIGNAL, **changes), now=100)


def test_purge_is_scoped(db):
    for key in [KEY, replace(KEY, shadow=False), replace(KEY, scope="f"*64)]:
        w.observe(db, replace(SIGNAL, key=key), now=100)
    assert w.purge(db, KEY.scope, shadow=True, now=200) == 1
    assert db.execute("SELECT count(*) FROM responsibilities WHERE status='watching'").fetchone()[0] == 2


def test_forget_before_first_write_and_stale_clock(db):
    w.forget(db, KEY)
    assert not w.observe(db, SIGNAL, now=100)
    other = replace(SIGNAL, key=replace(KEY, item="d"*64))
    assert w.observe(db, other, now=100)
    assert not w.observe(db, replace(other, revision=2, checked_at=90), now=110)
    assert not w.observe(db, replace(other, revision=2, deadline=300), now=200)


def test_restore_snapshot(db, tmp_path):
    assert w.observe(db, SIGNAL, now=100)
    with closing(store.connect(tmp_path / "backup.db")) as backup:
        db.backup(backup)
        w.finish(db, KEY, revision=1, reason="dismissed")
        assert not w.due(db, KEY.scope, shadow=True, now=120)
        backup.backup(db)
        assert w.due(db, KEY.scope, shadow=True, now=120) == [SIGNAL]
