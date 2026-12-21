"""Receipt identities across real synthetic ticks and private-store restarts."""
from contextlib import closing
from dataclasses import replace
import sqlite3

import pytest

from test_preview_cycle import JOB, T, db, fire
from test_preview_receipts import NATIVE, states


def run(conn, step, rows, mode, token=None, epoch=1):
    opts = dict(NATIVE, grant=replace(NATIVE['grant'], epoch=epoch))
    if token and mode == 'receipts':
        opts['accept'] = (token,)
    return fire(conn, rows, step=step, **opts, **{mode: True})


def ids(feed):
    assert feed.health == 'ok'
    r = feed.result
    return list(r['offers'].values()) if 'offers' in r else r['pending']


@pytest.mark.parametrize('mode', ['receipts', 'immediate'])
@pytest.mark.parametrize('empty', [False, True])
def test_rotation_keeps_fence_and_allows_new_work(db, data_dir, mode, empty):
    first = run(db, 0, [JOB], mode)
    old, = ids(first)
    db.close()
    with closing(sqlite3.connect(data_dir / 'private.db')) as c:
        changed = run(c, 1, [] if empty else [JOB], mode, old, epoch=2)
        assert not ids(changed) and not changed.result['ready']
        assert states(c) == [(old, 'invalid')]
        other = replace(JOB, native=dict(JOB.native, id='other'))
        fresh = run(c, 2, [JOB, other], mode, old, epoch=2)
        new, = ids(fresh)
        assert dict(states(c)) == {old: 'invalid', new: 'pending'}
        assert not fresh.acknowledge(old)
        again = run(c, 3, [JOB, other], mode, new, epoch=2)
        assert [r['id'] for r in again.result['ready']] == ['other']
        if mode == 'immediate':
            assert again.acknowledge(new) and not again.acknowledge(new)
        else:
            assert again.result['received'] == [new]
    with closing(sqlite3.connect(data_dir / 'private.db')) as c:
        final = run(c, 4, [JOB, other], mode, new, epoch=3)
        assert not ids(final) and not final.result['ready']
        assert dict(states(c))[new] == ('completed' if mode == 'immediate' else 'retired')


@pytest.mark.parametrize('mode', ['receipts', 'immediate'])
@pytest.mark.parametrize('refresh', [False, True])
def test_same_observation_conflict_is_local(db, data_dir, mode, refresh):
    token, = ids(run(db, 0, [JOB], mode))
    current = JOB
    if refresh:
        current = replace(JOB, native=dict(JOB.native, observed=T+1700, cents=500))
        assert ids(run(db, 1, [current], mode)) == [token]
    db.close()
    with closing(sqlite3.connect(data_dir / 'private.db')) as c:
        conflict = replace(current, native=dict(current.native, cents=600))
        other = replace(JOB, native=dict(JOB.native, id='other'))
        mixed = run(c, 2, [conflict, other], mode, token)
        assert token not in ids(mixed) and len(ids(mixed)) == 1
        assert not mixed.acknowledge(token)
        assert all(r['id'] != 'task' for r in mixed.result['ready'])
        assert dict(states(c))[token] == 'pending'
        newer = replace(conflict, native=dict(conflict.native, observed=T+5200))
        accepted = run(c, 3, [newer], mode, token)
        assert accepted.result['ready'][0]['cents'] == 600
        if mode == 'immediate':
            assert accepted.acknowledge(token)
        else:
            assert accepted.result['received'] == [token]


@pytest.mark.parametrize('mode', ['receipts', 'immediate'])
def test_reconsent_does_not_revive_pending(db, data_dir, mode):
    from ruby import watch_controls
    watch_controls.command(data_dir, 'opt-in')
    first = run(db, 0, [JOB], mode)
    old, = ids(first)
    watch_controls.command(data_dir, 'pause')
    assert not first.acknowledge(old)
    assert not run(db, 1, [JOB], mode, old).result
    watch_controls.command(data_dir, 'opt-in')
    fresh = run(db, 2, [JOB], mode, old)
    assert not ids(fresh) and not fresh.result['ready']
    assert not fresh.acknowledge(old) and states(db) == [(old, 'invalid')]


@pytest.mark.parametrize('mode', ['receipts', 'immediate', 'ordinary'])
def test_legacy_invalid_open_watch_stays_fenced(db, mode):
    token, = ids(run(db, 0, [JOB], 'receipts'))
    # Old build after a grant rotation with an empty snapshot.
    db.execute("UPDATE preview_receipts SET state='invalid'")
    db.execute('UPDATE preview_watch SET presented=0')
    db.execute('DROP TABLE IF EXISTS preview_receipt_proof')
    db.commit()
    feed = (fire(db, [JOB], step=1, **NATIVE) if mode == 'ordinary'
            else run(db, 1, [JOB], mode, token))
    assert feed.health == 'ok' and not feed.result['ready']
    assert not feed.result.get('pending') and not feed.result.get('offers')
    assert states(db) == [(token, 'invalid')]
    assert db.execute('SELECT presented FROM preview_watch').fetchone() == (1,)


@pytest.mark.parametrize('mode', ['receipts', 'immediate'])
def test_legacy_pending_requires_original_fact(db, mode):
    token, = ids(run(db, 0, [JOB], mode))
    db.execute('DROP TABLE IF EXISTS preview_receipt_proof')
    db.commit()
    conflict = replace(JOB, native=dict(JOB.native, cents=600))
    mixed = run(db, 1, [conflict], mode, token)
    assert not ids(mixed) and not mixed.result['ready']
    # Once a timestamp conflicts, neither variant is authoritative. A newer
    # verified observation must restore the original occurrence's stable token.
    assert not ids(run(db, 2, [JOB], mode))
    assert JOB.native is not None
    fresh = replace(JOB, native=dict(JOB.native, observed=T+5400))
    assert ids(run(db, 3, [fresh], mode)) == [token]
