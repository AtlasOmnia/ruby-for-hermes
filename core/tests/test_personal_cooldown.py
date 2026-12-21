"""Synthetic practice ticks and isolated feedback boundaries."""
from contextlib import closing
from dataclasses import replace
import sqlite3

import pytest

from ruby import personal as p
from test_preview_cycle import G, JOB, P, T, db, fire

WORK = dict(topic='work', contexts=['family'], routine=True, deadline=False, cents=None)
NORMAL = dict(timing='normal', rank=0, priorities=[])
PAUSE = dict(NORMAL, timing='defer')
DAY = 86400


def vote(db, stamp, outcome, item=WORK):
    with db:
        assert p.observe(db, P, stamp, item, f'event-{stamp}', outcome)['recorded']


def test_window_scope_and_replay(db):
    item = dict(WORK, contexts=['travel', 'solo'])
    vote(db, T-1, 'ignored', item)
    assert p.decide(db, P, T, item) == NORMAL
    vote(db, T, 'rejected', item)
    assert p.decide(db, P, T-1, item) == NORMAL
    assert p.decide(db, P, T, item) == NORMAL
    assert p.decide(db, P, T+1, dict(item, contexts=['solo', 'travel'])) == PAUSE
    assert p.decide(db, 'other', T+1, item) == NORMAL
    for change in (dict(contexts=['solo']), dict(topic='meeting'), dict(routine=False), dict(deadline=True)):
        assert p.decide(db, P, T+1, dict(item, **change)) == NORMAL
    vote(db, T+60, 'ignored', item)
    assert not p.observe(db, P, T+120, item, f'event-{T}', 'rejected')['recorded']
    assert p.decide(db, P, T+DAY-1, item) == PAUSE
    assert p.decide(db, P, T+DAY, item) == NORMAL
    row, = p.manage(db, P, T+60, {'op': 'state'})['preferences']
    assert row['confidence'] == 0 and not row['active'] and row['evidence']['rejected'] == 1


@pytest.mark.parametrize('change', [dict(deadline=True), dict(routine=False), dict(contexts=[]),
                                    dict(contexts=['family', 'solo'])])
def test_ineligible_rejection(db, change):
    item = dict(WORK, **change)
    vote(db, T, 'rejected', item)
    assert p.decide(db, P, T+1, item) == NORMAL


def test_mixed_votes_and_threshold(db):
    vote(db, T, 'accepted')
    vote(db, T+1, 'rejected')
    assert p.decide(db, P, T+2, WORK) == NORMAL
    vote(db, T+3, 'corrected')
    vote(db, T+4, 'rejected')
    vote(db, T+5, 'rejected')
    assert p.decide(db, P, T+6, WORK) == PAUSE
    vote(db, T+6, 'rejected')
    assert p.decide(db, P, T+DAY+6, WORK) == dict(PAUSE, rank=-1)


def test_disable_undo_delete_and_priority(db):
    item = dict(WORK, contexts=['professional'])
    vote(db, T, 'rejected', item)
    row, = p.manage(db, P, T, {'op': 'state'})['preferences']
    p.manage(db, P, T+1, dict(op='disable', id=row['id']))
    assert p.decide(db, P, T+1, item) == NORMAL
    p.manage(db, P, T+2, dict(op='undo'))
    assert p.decide(db, P, T+2, item) == PAUSE
    p.manage(db, P, T+3, dict(op='delete', id=row['id']))
    vote(db, T+2, 'rejected', item)
    assert p.decide(db, P, T+4, item) == NORMAL
    vote(db, T+5, 'rejected', item)
    p.confirm(db, P, T+6, p.propose('Prioritize routine work during professional time'))
    vote(db, T+7, 'rejected', item)
    assert p.decide(db, P, T+7, item) == dict(NORMAL, rank=2)


@pytest.mark.parametrize('reverse', ['accepted', 'corrected'])
def test_tick_reopen_and_reverse(db, data_dir, reverse):
    opts = dict(personal=True, community=False, grant=replace(G, sources=('native',)))
    def check(conn, step, rows, ready, deferred):
        feed = fire(conn, rows, step=step, **opts)
        assert feed.health == 'ok'
        ids = [entry['id'] for entry in feed.result['ready']]
        print(reverse, step, 'ready', ids, 'deferred', feed.result['deferred'])
        assert ids == ready and feed.result['deferred'] == deferred

    check(db, 0, [JOB], ['task'], [])
    vote(db, T+1, 'rejected')
    assert JOB.native is not None
    repeat = replace(JOB, native=dict(JOB.native, id='repeat'))
    due = replace(JOB, native=dict(JOB.native, id='urgent', due=T+7200))
    other = replace(JOB, native=dict(JOB.native, id='trip', topic='travel'))
    with closing(sqlite3.connect(data_dir / 'private.db')) as reopened:
        check(reopened, 1, [repeat, due], ['urgent'], ['repeat'])
        check(reopened, 2, [repeat, other], ['trip'], ['repeat'])
        vote(reopened, T+3601, reverse)
        check(reopened, 3, [repeat, other], ['repeat'], [])
        check(reopened, 4, [repeat, other], [], [])

def test_pause_view_tracks_rejection_not_review_or_read_time(db):
    def state(now, **request):
        row, = p.manage(db, P, now, request or {'op': 'state'})['preferences']
        assert 'votes' not in row
        return row

    vote(db, T, 'rejected')
    assert state(T).get('pause_until') is None
    row = state(T+1)
    assert row.get('pause_until') == T+DAY != row['review_at']
    assert not row['active'] and row['confidence'] == 0
    assert state(T+2, op='disable', id=row['id']).get('pause_until') is None
    assert state(T+3, op='undo')['pause_until'] == T+DAY
    assert state(T+DAY-1)['pause_until'] == T+DAY
    assert state(T+DAY).get('pause_until') is None
    vote(db, T+DAY+1, 'rejected')
    assert state(T+DAY+2)['pause_until'] == T+2*DAY+1
    vote(db, T+DAY+3, 'rejected')
    trend = state(T+DAY+4)
    assert trend['active'] and trend['confidence'] > 0 and trend.get('pause_until') is None
