"""Synthetic ticks against a durable, private shadow ledger."""
from contextlib import closing
from dataclasses import replace
import sqlite3

import pytest

from test_preview_cycle import G, JOB, T, db, fire, prefer


OPTS = dict(personal=True, community=False, grant=replace(G, sources=('native',)))


def task(**changes):
    assert JOB.native is not None
    return replace(JOB, native={**JOB.native, **changes})


def state(conn):
    row, = conn.execute('SELECT scope,item,shadow,revision,evidence,checked_at,next_check,deadline,status '
                        'FROM responsibilities')
    return row


def defer(conn):
    prefer(conn, 'Defer routine work during family time')
    assert fire(conn, [JOB], **OPTS).result['deferred'] == ['task']
    return state(conn)


def test_family_defer_then_verified_deadline_once_and_real_cutoff(db, data_dir):
    before = defer(db)
    urgent = task(observed=T+1790, due=T+5400)
    with closing(sqlite3.connect(data_dir / 'private.db')) as conn:
        feed = fire(conn, [urgent], step=1, **OPTS)
        assert feed.health == 'ok'
        item, = feed.result['ready']
        assert (item['id'], item['deadline'], item['due']) == ('task', True, T+5400)
        assert not feed.result['resolved'] and not feed.result['deferred']
        after = state(conn)
        assert after[:4] == before[:4] and after[4] != before[4]
        assert after[5:] == (T+1790, T+1800, T+5400, 'watching')
    with closing(sqlite3.connect(data_dir / 'private.db')) as conn:
        assert not fire(conn, [urgent], step=2, **OPTS).result['ready']
        assert not fire(conn, [urgent], step=3, **OPTS).result['ready']
        assert state(conn)[-1] == 'expired'
        assert not fire(conn, [task(observed=T+7200, due=T+9000)], step=4, **OPTS).result['ready']
        assert state(conn)[-1] == 'expired'


@pytest.mark.parametrize('rows', [
    [task(observed=T-1, due=T+3600)],
    [task(observed=T+1801, due=T+3600)],
    [task(observed=T+1800, due=T+3600, verified=False)],
    [task(observed=T+1800, due=T+1800)],

    [task(observed=T+1800, due=T+3600), task(observed=T+1800, due=T+4500)],
    [replace(task(observed=T+1800, due=T+3600), account='other')],
    [task(observed=T+1800, due=T+3600, topic='meeting')],
], ids=['older', 'future', 'unverified', 'elapsed', 'conflict', 'account', 'topic'])
def test_invalid_change_cannot_present_or_close(db, rows):
    before = defer(db)
    feed = fire(db, rows, step=1, **OPTS)
    assert feed.health in ('ok', 'refused')
    assert not feed.result or not any(feed.result.values())
    assert state(db) == before
    stamp = T+1800 if rows[0].native['due'] == T+1800 else T
    assert db.execute('SELECT observed,presented FROM preview_watch').fetchone() == (stamp, 0)


def test_latest_defer_watermark_and_generation_bound_closure(db):
    defer(db)
    assert fire(db, [task(observed=T+1800)], step=1, **OPTS).result['deferred']
    before = state(db)
    replay = task(observed=T+1800, due=T+7200)
    assert fire(db, [replay], step=2, **OPTS).result == dict(ready=[], resolved=[], deferred=[])
    assert state(db) == before
    urgent = task(observed=T+5400, due=T+18000)
    assert fire(db, [urgent], step=3, **OPTS).result['ready']
    after = state(db)
    shown = fire(db, [task(observed=T+7200, due=T+9000)], step=4, **OPTS)
    assert shown.result == dict(ready=[], resolved=[], deferred=[])
    assert state(db) == after
    proof = task(observed=T+9000, due=T+18000, status='resolved')
    assert fire(db, [replace(proof, revision=2)], step=5, **OPTS).health == 'refused'
    assert state(db) == after
    assert fire(db, [proof], step=6, **OPTS).result['resolved'] == ['task']
    assert not fire(db, [task(observed=T+12600, due=T+15000)], step=7, **OPTS).result['ready']
    assert state(db)[-1] == 'handled'


def test_shadow_update_is_not_general_observe(db):
    from ruby import responsibilities as ledger

    before = defer(db)
    key = ledger.Key(before[0], before[1], True)
    signal = ledger.Signal(key, JOB.revision, 'a'*64, T+1, T+2, T+3600)
    assert not ledger.observe(db, signal, now=T+2)
    for bad in (replace(signal, revision=2), replace(signal, checked_at=T),
                replace(signal, deadline=before[7]+1), replace(signal, key=replace(key, item='b'*64))):
        assert not ledger.tighten_shadow(db, bad, now=T+2)
    with pytest.raises(ValueError):
        ledger.tighten_shadow(db, replace(signal, key=replace(key, shadow=False)), now=T+2)
    assert state(db) == before
    assert ledger.finish(db, key, revision=JOB.revision, reason='dismissed')
    assert not ledger.tighten_shadow(db, signal, now=T+2)
    assert state(db)[-1] == 'dismissed'