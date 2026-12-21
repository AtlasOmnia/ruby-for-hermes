"""Immediate offers are synthetic. Only the caller owns the mock display."""
from contextlib import closing
from dataclasses import replace
import sqlite3

import pytest

from ruby.preview_cycle import PreviewCycle
from test_preview_cycle import G, JOB, P, STAY, T, db, fire, install, prefer
from test_preview_receipts import NATIVE, states


def test_restart_lost_ack_and_durable_completion(db, data_dir):
    install(db)
    first = fire(db, immediate=True)
    token = first.result['offers']['stay']
    assert len(token) == 64 and states(db) == [(token, 'pending')]
    db.close()  # exit before mock display
    sink = set()
    for step in (1, 2, 3):
        with closing(sqlite3.connect(data_dir / 'private.db')) as fresh:
            feed = fire(fresh, immediate=True, step=step)
            assert feed.health == 'ok'
            if step == 3:
                assert not feed.result['ready'] and feed.result['offers'] == {}
                assert states(fresh) == [(token, 'completed')]
                assert fresh.execute('SELECT status FROM responsibilities').fetchone() == ('watching',)
                break
            assert [r['id'] for r in feed.result['ready']] == ['stay']
            assert feed.result['offers'] == {'stay': token}
            sink.add(token)  # step 1 loses its acknowledgement
            if step == 2:
                assert not feed.acknowledge('0'*64)
                assert feed.acknowledge(token) is True
                assert not feed.acknowledge(token)
    assert sink == {token}


@pytest.mark.parametrize('change', ['grant', 'rows', 'time', 'later', 'consent', 'policy', 'result'])
def test_ack_requires_current_offer(db, data_dir, change):
    from ruby import watch_controls
    watch_controls.command(data_dir, 'opt-in')
    install(db)
    rows, grants, times = [STAY], [G], [T]
    feed = fire(db, rows, personal=True, immediate=True, grant=lambda: grants[0], clock=lambda: times[0])
    token = feed.result['offers']['stay']
    if change == 'grant':
        grants[0] = replace(G, epoch=2)
    elif change == 'rows':
        rows.clear()
    elif change == 'time':
        times[0] += 1
    elif change == 'later':
        with closing(sqlite3.connect(data_dir / 'private.db')) as other:
            assert fire(other, [], personal=True, step=1, immediate=True).health == 'ok'
    elif change == 'consent':
        watch_controls.command(data_dir, 'pause')
    elif change == 'policy':
        prefer(db)
    else:
        feed.result['ready'].clear()
    assert not feed.acknowledge(token)
    assert states(db) == [(token, 'pending')]


@pytest.mark.parametrize('mode', [{}, {'receipts': True}, {'immediate': True, 'grant': replace(G, epoch=2)}])
def test_switch_fences_pending(db, mode):
    install(db)
    first = fire(db, immediate=True)
    token = first.result['offers']['stay']
    switched = fire(db, step=1, **mode)
    assert not switched.result['ready'] and not switched.result.get('pending')
    assert not first.acknowledge(token)
    assert states(db) == [(token, 'invalid')]
    assert not fire(db, step=2, immediate=True, grant=mode.get('grant', G)).result['ready']


def test_legacy_pending_never_becomes_offer(db):
    install(db)
    token, = fire(db, receipts=True).result['pending']
    assert not fire(db, step=1, immediate=True).result['ready']
    assert states(db) == [(token, 'invalid')]
    assert not fire(db, step=2, receipts=True, accept=(token,)).result['ready']


def test_recheck_before_publish_and_retry(db):
    rows = iter(([JOB], []))
    assert not fire(db, immediate=True, snapshot=lambda g: next(rows), **NATIVE).result
    first = fire(db, [JOB], immediate=True, step=1, **NATIVE)
    token = first.result['offers']['task']
    prefer(db, 'Defer routine work during family time')
    assert not fire(db, [JOB], immediate=True, step=2, **NATIVE).result['offers']
    updated = replace(JOB, contexts=('professional',), revision=2,
                      native=dict(JOB.native, observed=T+4000, cents=500))
    retry = fire(db, [updated], immediate=True, step=3, **NATIVE)
    assert retry.result['offers'] == {'task': token} and retry.result['ready'][0]['cents'] == 500
    done = replace(updated, native=dict(updated.native, observed=T+6000, status='resolved'))
    assert fire(db, [done], immediate=True, step=4, **NATIVE).result['resolved'] == ['task']
    assert not retry.acknowledge(token) and states(db) == [(token, 'invalid')]


def test_strict_mode_and_multiple_ack(db):
    for opts in [dict(immediate=1), dict(immediate=True, receipts=True)]:
        with pytest.raises(ValueError):
            PreviewCycle(db, P, **opts)
    rows = [JOB, replace(JOB, native=dict(JOB.native, id='extra'))]
    feed = fire(db, rows, immediate=True, **NATIVE)
    assert set(feed.result['offers']) == {'task', 'extra'}
    for token in feed.result['offers'].values():
        assert feed.acknowledge(token)
    assert all(state == 'completed' for _, state in states(db))

def test_no_stale_replay_or_ack_after_disable(db):
    from ruby import community
    install(db)
    token = fire(db, immediate=True).result['offers']['stay']
    stale = replace(STAY, fact=dict(STAY.fact, observed=T-86400))
    for step, rows in enumerate(([], [stale]), 1):
        quiet = fire(db, rows, step=step, immediate=True)
        assert quiet.result['offers'] == {} and not quiet.acknowledge(token)
    retry = fire(db, step=3, immediate=True)
    assert retry.result['offers'] == {'stay': token}
    community.manage(db, P, T+6000, dict(op='disable', id='travel-guardian'))
    db.commit()
    assert not retry.acknowledge(token)
    assert not fire(db, step=4, immediate=True).result['ready']
    assert states(db) == [(token, 'invalid')]

@pytest.mark.parametrize('when', ['refresh', 'ack'])
def test_reject_type_erasure(db, when):
    install(db)
    assert STAY.fact is not None
    malformed = replace(STAY, fact=dict(STAY.fact, evidence=tuple(STAY.fact['evidence'])))
    snapshots = iter([[STAY], [malformed if when == 'refresh' else STAY], [malformed]])
    feed = fire(db, immediate=True, snapshot=lambda g: next(snapshots))
    if when == 'refresh':
        assert feed.result is None and feed.health == 'refused'
    else:
        token = feed.result['offers']['stay']
        assert not feed.acknowledge(token)
        assert states(db) == [(token, 'pending')]
