"""Fictional UTC unit checks for joint review boundaries only."""
from contextlib import closing
from datetime import datetime, timezone
import sqlite3
import pytest
from ruby.preview_opportunities import Permit, Practice


def hour(h, m=0):
    return int(datetime(2031, 4, 8, h, m, tzinfo=timezone.utc).timestamp())


def check(db, now, tasks, feedback, locations, discovery=None):
    snap = dict(zone='UTC', observed=now, busy=[], discovery=discovery,
                planning=dict(tasks=tasks, locations=locations), feedback=feedback,
                review=dict(private_review=True, review_at=now, quiet=[1320, 360], budget=3, reserved=0))
    return Practice(db, lambda: Permit('unit', 1, True, True, True), lambda: snap, lambda: now).review()


@pytest.mark.parametrize('dismiss_early', [True, False])
def test_only_remaining_placement(dismiss_early):
    with closing(sqlite3.connect(':memory:')) as db:
        old = dict(id='linen', label='fold_towels', status='open', priority=3, due=hour(10, 30))
        new = dict(id='cells', label='sort_batteries', status='open', priority=2, due=hour(10, 35))
        home = [[hour(10), hour(10, 15), 'home']]
        first, = check(db, hour(8, 45), [old], [], home)['items']
        event = [dict(id=first['id'], action='dismiss')]
        if dismiss_early:
            assert not check(db, hour(9), [old], event, home)['items']
        out = check(db, hour(9, 45), [old, new], [] if dismiss_early else event, home)
        assert out['items'] and out['items'][0]['decision_by'] == new['due'], out['counts']


def test_full_joint_bound():
    with closing(sqlite3.connect(':memory:')) as db:
        now = hour(9)
        sources = {k: dict(role=k, owner=k, region='north') for k in ('seller', 'organizer')}
        records = [dict(source=k, occurrence=f's{n}', artist='rill', region='north', zone='UTC',
                        revision=1, seen=now, status='scheduled', registration=None, opens=now-60,
                        closes=hour(15), start=hour(18)+n*86400, end=hour(19)+n*86400)
                   for n in range(512) for k in sources]
        discovery = dict(artists={'rill':'Rill'}, sources=sources, records=records, previous=[],
                         travel=600, favorites=[], interests=[dict(scope='specific', artist='rill',
                         region='north', since=now-60, expires=hour(20), state='granted')])
        tasks = [dict(id=f'p{n}', label='repot_basil', status='open', priority=1, due=None) for n in range(63)]
        tasks.append(dict(id='last', label='fold_towels', status='open', priority=1, due=hour(9, 40)))
        out = check(db, now, tasks, [], [[now, hour(12), 'home']], discovery)
        assert out['items'][0]['decision_by'] == hour(9, 40)
