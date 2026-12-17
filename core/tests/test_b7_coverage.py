"""Practice coverage transitions with synthetic scopes and fixed clocks."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict
import sqlite3
from threading import Barrier

import pytest

from ruby import responsibilities as ledger
from ruby.watch_health import record, revoked


A, B = 'a' * 64, 'b' * 64


def report(db, now, status, verified=None, scope=A):
    db.execute('BEGIN IMMEDIATE')
    with db:
        result = record(db, scope, now=now, status=status, verified_at=verified)
        assert db.in_transaction
        return result


def watch(db, scope=A, shadow=True, item='c'):
    key = ledger.Key(scope, item * 64, shadow)
    return ledger.observe(db, ledger.Signal(key, 1, 'd' * 64, 1, 2, 100), now=10)


def test_restart_loss_recovery_and_next_outage(tmp_path):
    path = tmp_path / 'practice.db'
    with closing(sqlite3.connect(path)) as db:
        assert not revoked(db, A)
        assert not db.execute('SELECT name FROM sqlite_master').fetchall()
        assert not report(db, 10, 'ok', 9).warning
        assert asdict(report(db, 20, 'lost')) == dict(status='lost', warning=True, last_verified=9)
    with closing(sqlite3.connect(path)) as db:
        for t, status, stamp in [(21, 'lost', None), (22, 'ok', None), (23, 'ok', 19), (24, 'ok', 20)]:
            assert asdict(report(db, t, status, stamp)) == dict(status='lost', warning=False, last_verified=9)
        assert report(db, 24, 'lost', scope=B).warning
        assert asdict(report(db, 25, 'ok', 25)) == dict(status='ok', warning=False, last_verified=25)
        assert report(db, 26, 'lost').warning
        assert not report(db, 27, 'lost', scope=B).warning


def test_revocation_is_atomic_scoped_and_durable(tmp_path):
    path = tmp_path / 'practice.db'
    with closing(sqlite3.connect(path)) as db:
        with db:
            assert watch(db) and watch(db, B) and watch(db, shadow=False)
        report(db, 10, 'ok', 10)
        db.execute('BEGIN IMMEDIATE')
        record(db, A, now=11, status='revoked', verified_at=None)
        assert revoked(db, A) and not ledger.due(db, A, shadow=True, now=12)
        db.rollback()
        assert not revoked(db, A) and ledger.due(db, A, shadow=True, now=12)
        assert report(db, 12, 'revoked').status == 'revoked'
    with closing(sqlite3.connect(path)) as db:
        assert revoked(db, A) and not revoked(db, B)
        for status in ('ok', 'lost', 'revoked'):
            result = report(db, 14, status, 14 if status == 'ok' else None)
            assert result.status == 'revoked' and not result.warning and result.last_verified == 10
        assert db.execute('SELECT status, revision, evidence, checked_at, next_check, deadline '
                          'FROM responsibilities WHERE scope=? AND shadow=1', (A,)).fetchall() == [
                              ('forgotten', None, None, None, None, None)]
        assert not watch(db) and not watch(db, item='e')
        assert ledger.due(db, B, shadow=True, now=14) and ledger.due(db, A, shadow=False, now=14)
        assert watch(db, B, item='e') and watch(db, shadow=False, item='e')


def test_revoke_before_first_watch_and_restore():
    with closing(sqlite3.connect(':memory:')) as db, closing(sqlite3.connect(':memory:')) as copy:
        report(db, 10, 'revoked')
        db.backup(copy)
        assert revoked(copy, A) and not watch(copy) and watch(copy, B)


def test_concurrent_loss_warns_once(tmp_path):
    gate = Barrier(2)

    def lose(_):
        with closing(sqlite3.connect(tmp_path / 'practice.db')) as db:
            gate.wait(timeout=5)
            return report(db, 10, 'lost').warning

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lose, range(2))) == [False, True]


@pytest.mark.parametrize('scope,now,status,stamp', [
    ('raw', 1, 'lost', None), (A, True, 'lost', None), (A, -1, 'lost', None),
    (A, 1, 'unknown', None), (A, 1, 'ok', True), (A, 1, 'ok', 2), (A, 1, 'ok', -1),
])
def test_invalid_report(scope, now, status, stamp):
    with closing(sqlite3.connect(':memory:')) as db:
        with pytest.raises(ValueError):
            report(db, now, status, stamp, scope)
        assert not revoked(db, A)
