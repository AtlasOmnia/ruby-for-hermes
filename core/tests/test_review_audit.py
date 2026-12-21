"""Independent discovery contract probes. In-memory Practice only."""
from contextlib import closing
import sqlite3
import pytest
from ruby.preview_discovery import propose
from ruby.preview_opportunities import Practice, Permit

N = 1800000000

@pytest.fixture
def snap():
    span = dict(since=N-500, expires=N+50000)
    event = dict(occurrence='oak', artist='reed', region='vale', zone='UTC',
                 revision=4, seen=N, status='scheduled', registration=None,
                 opens=N-300, closes=N+9000, start=N+18000, end=N+22000)
    sources = dict(a=dict(role='organizer',owner='hall',region='vale'),
                   b=dict(role='seller',owner='box',region='vale'))
    d = dict(artists={'reed':'Amber Reed','other':'Paper Lane'}, travel=900,
             sources=sources, records=[dict(event,source=k) for k in sources], previous=[],
             favorites=[dict(span,artist='reed',state='stated')],
             interests=[dict(span,scope='favorites',artist=None,region='vale',state='granted')])
    return dict(observed=N, busy=[], zone='UTC', discovery=d, planning=None,
                feedback=[], review=dict(private_review=True, review_at=N,
                                         quiet=[5,6], budget=3, reserved=0))

@pytest.fixture
def review(snap):
    with closing(sqlite3.connect(':memory:')) as db:
        yield Practice(db, lambda: Permit('fixture',1,True,True,True),lambda:snap,lambda:N).review


def test_fresh_update_and_duplicate(snap,review):
    d=snap['discovery']
    d['previous']=[dict(r,revision=3,seen=N-1,closes=N+9700) for r in d['records']]
    d['records'].reverse()
    d['records'].extend([dict(r,artist='other',occurrence='ash') for r in d['records']])
    item,=review()['items']
    assert item['decision_by']==N+9000 and 'Amber Reed' in item['text']
    assert not review()['items']

@pytest.mark.parametrize('case',['veto','mention','ended','seller','third','tombstone',
                                'late','same_revision','travel','region','closed','stale','missing'])
def test_negative(snap,review,case):
    d=snap['discovery']; a,b=d['records']
    if case=='veto': d['interests'].append(dict(d['interests'][0],scope='specific',artist='reed',state='revoked'))
    if case=='mention': d['favorites'][0]['state']='mentioned'
    if case=='ended': d['interests'][0]['expires']=N
    if case=='seller': d['sources']['b']['owner']='hall'
    if case=='third':
        d['sources']['c']=dict(d['sources']['b'],owner='desk')
        d['records'].append(dict(b,source='c',registration=N-301))
    if case=='tombstone': d['previous']=[dict(a,revision=1,status='cancelled',seen=N-10)]
    if case=='late': d['previous']=[dict(a,revision=3,seen=N-1)]; b['seen']=N-1
    if case=='same_revision': d['previous']=[dict(b,seen=N-1,end=N+23000)]
    if case=='travel': snap['busy']=[[a['end']+899,a['end']+901]]
    if case=='region': d['interests'][0]['region']='hill'
    if case=='closed': a['closes']=b['closes']=N
    if case=='stale': a['seen']=N-21600
    if case=='missing': del d['previous']
    assert not review()['items']


def test_direct_registration(snap,review):
    d=snap['discovery']; d['favorites']=[]
    d['interests'][0].update(scope='specific',artist='reed')
    for r in d['records']: r.update(registration=N+301,opens=N+401)
    item,=review()['items']
    assert item['until']==item['decision_by']==N+301
    assert 'Registration closes' in item['text'] and 'Sale opens' in item['text']


def test_last_feasible_departure(snap,review):
    d=snap['discovery']; d['travel']=7200
    # Both sales open. Only the later-closing show requires leaving before cooldown ends.
    for r in d['records']: r.update(closes=N+7800,start=N+8100,end=N+12000)
    d['records'].extend([dict(r,occurrence='elm',closes=N+5400,start=N+90000,end=N+95000)
                         for r in d['records']])
    assert sorted(i['until'] for i in propose(dict(d,busy=[]),now=N,zone='UTC'))==[N+900,N+5400]
    item,=review()['items']
    assert item['until']==N+900, item


@pytest.mark.parametrize("size", [255, 256])
def test_catalog_boundary_preserves_due_work(snap,review,size):
    d=snap['discovery']
    d['records']=[dict(r,occurrence=f'o{k}',start=N+18000+k*86400,end=N+22000+k*86400)
                  for k in range(size) for r in d['records']]
    assert len(propose(dict(d,busy=[]),now=N,zone='UTC'))==size
    snap['planning']=dict(tasks=[dict(id='urgent',label='sort_notes',status='open',priority=3,
        minutes=[5,10],effort='light',hours='personal',place='any',supplies='ready',
        available_at=None,due=N+86400)],locations=[])
    item,=review()['items']
    assert item['kind']=='task'
