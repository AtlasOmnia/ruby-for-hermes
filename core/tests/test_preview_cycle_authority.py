"""Restart and source-authority regressions through synthetic ticks."""
from contextlib import closing
from dataclasses import replace
import sqlite3

import pytest

from test_preview_cycle import G, JOB, STAY, T, db, fire, install, prefer


BOTH = replace(G, sources=('native', 'reservations'))
NATIVE = replace(STAY, fact=None, native=dict(JOB.native, id='stay', topic='travel',
                 due=T+86400, cents=30000, routine=False))


@pytest.mark.parametrize('owner', ['community', 'native'])
def test_only_original_owner_can_close_after_restart(db, data_dir, owner):
    install(db)
    first, other = (STAY, NATIVE) if owner == 'community' else (NATIVE, STAY)
    opts = dict(personal=True, grant=BOTH)
    assert fire(db, [first], **opts).result['ready']

    def done(row, stamp):
        if row.native:
            return replace(row, native=dict(row.native, status='resolved', observed=stamp))
        return replace(row, fact=dict(row.fact, evidence=['travelled'], observed=stamp))

    with closing(sqlite3.connect(data_dir / 'private.db')) as conn:
        mixed = fire(conn, [other, first, JOB], step=1, **opts)
        assert mixed.health == 'ok' and [x['id'] for x in mixed.result['ready']] == ['task']
        extra = replace(JOB, native=dict(JOB.native, id='extra'))
        wrong = fire(conn, [done(other, T+3600), extra], step=2, **opts)
        assert wrong.health == 'ok' and not wrong.result['resolved']
        assert [x['id'] for x in wrong.result['ready']] == ['extra']
        assert fire(conn, [done(first, T+5400)], step=3, **opts).result['resolved'] == ['stay']


def test_narrow_grant_retains_only_authorized_deferred_work(db, data_dir):
    install(db)
    prefer(db, 'Defer routine work during family time')
    first = fire(db, [STAY, JOB], personal=True, grant=BOTH)
    assert first.result['deferred'] == ['task'] and first.result['ready']
    narrow = replace(BOTH, epoch=2, sources=('native',))
    with closing(sqlite3.connect(data_dir / 'private.db')) as conn:
        assert fire(conn, [], step=1, personal=True, grant=narrow).health == 'ok'
        task = replace(JOB, contexts=('professional',), native=dict(JOB.native, observed=T+3600))
        forged = replace(NATIVE, native=dict(NATIVE.native, status='resolved', observed=T+3600))
        feed = fire(conn, [task, forged], step=2, personal=True, grant=narrow)
        assert not feed.result['resolved'] and [x['id'] for x in feed.result['ready']] == ['task']
        assert sorted(conn.execute('SELECT status FROM responsibilities')) == [('forgotten',), ('watching',)]
        restored = fire(conn, [task, STAY], step=3, personal=True, grant=replace(BOTH, epoch=3))
        assert not restored.result['ready']


def test_late_refund_receipt_and_fixed_cutoff(db, data_dir):
    sample = install(db, 'refund')
    grant = replace(G, sources=tuple(sample['grants']))
    fact = dict(sample['facts'][0], due=T-60)
    row = replace(STAY, fact=fact, hotels=())
    old = replace(row, fact=dict(fact, id='old', due=T-7*86400))
    item, = fire(db, [row, old], grant=grant).result['ready']
    assert item['due'] == T-60 and 'overdue' in item['evidence']
    with closing(sqlite3.connect(data_dir / 'private.db')) as conn:
        receipt = replace(row, fact=dict(fact, evidence=['refunded'], observed=T+1800))
        assert fire(conn, [receipt], step=1, grant=grant).result['resolved'] == [fact['id']]
        assert sorted(conn.execute('SELECT status FROM responsibilities')) == [('expired',), ('handled',)]


def test_waiting_rejects_older_completion_across_restart(db, data_dir):
    install(db)
    fact = dict(STAY.fact, due=T+10*86400, evidence=['reserved'])
    assert not fire(db, [replace(STAY, fact=fact)]).result['ready']
    stale = replace(STAY, fact=dict(fact, observed=T-1, evidence=['travelled']))
    assert not fire(db, [stale], step=1).result['resolved']
    with closing(sqlite3.connect(data_dir / 'private.db')) as conn:
        fresh = replace(STAY, revision=2, fact=dict(STAY.fact, observed=T+3600))
        assert [x['id'] for x in fire(conn, [fresh], step=2).result['ready']] == ['stay']
