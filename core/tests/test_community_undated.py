"""Undated comparisons through the offline community and personal engines."""
from contextlib import closing
from dataclasses import replace
import sqlite3

import pytest

from ruby import community
from test_preview_cycle import G, P, STAY, T, db, fire, install, prefer


@pytest.fixture(params=['price', 'subscription'])
def opportunity(db, request):
    topic = request.param
    sample = install(db, topic)
    grant = replace(G, sources=tuple(sample['grants']))

    def row(delta, due=None):
        price = topic == 'price'
        fact = dict(sample['facts'][0], due=due, previous=5000,
                    cents=5000-delta if price else 5000+delta,
                    evidence=['eligible', 'price_drop'] if price else ['active', 'increase'])
        return replace(STAY, hotels=(), contexts=(), fact=fact)

    return grant, row


@pytest.mark.parametrize('delta,due,personal,rank', [
    (999, None, True, None), (1000, None, True, 3), (1001, None, True, 3),
    (999, T+7200, True, 3), (999, None, False, 0),
])
def test_threshold_and_restart(db, data_dir, opportunity, delta, due, personal, rank):
    grant, row = opportunity
    if personal:
        prefer(db, "Prioritize savings, but keep amounts under $10 quiet unless there's a deadline")
    record = row(delta, due)
    first = fire(db, [record], grant=grant, personal=personal)
    assert first.health == 'ok'
    assert first.result['deferred'] == ([record.fact['id']] if rank is None else [])
    if rank is None:
        assert first.result['ready'] == []
    else:
        item, = first.result['ready']
        assert item['due'] == due and item['deadline'] is (due is not None)
        assert item['rank'] == rank and item['cents'] == delta
        assert item['preparation'].startswith(f'Verified difference: {delta} cents.')
    with closing(sqlite3.connect(data_dir / 'private.db')) as reopened:
        again = fire(reopened, [record], step=1, grant=grant, personal=personal)
        assert again.health == 'ok' and again.result['ready'] == []
        assert again.result['deferred'] == first.result['deferred']
        assert reopened.execute('SELECT status FROM responsibilities').fetchall() == [('watching',)]


def test_evidence_and_permissions(db, opportunity):
    grant, row = opportunity
    fact = row(1000).fact
    package = community.template('Watch ' + fact['topic'])

    def simulate(grants=grant.sources, minimum=1000, **changes):
        return community.manage(db, P, T, dict(op='simulate', package=package,
            facts=[dict(fact, **changes)], grants=list(grants),
            config=dict(days=7, min_cents=minimum)))['findings']

    for change in [dict(verified=False), dict(observed=T-86401), dict(due=T-1), dict(due=T),
                   dict(cents=None), dict(previous=None), dict(cents=5000), dict(cents=row(-1000).fact['cents']),
                   dict(evidence=fact['evidence'][1:]), dict(evidence=fact['evidence'][:1])]:
        assert not simulate(minimum=0, **change)
    for source in grant.sources:
        assert not simulate(grants=[s for s in grant.sources if s != source])
    if fact['topic'] == 'subscription':
        assert not simulate(evidence=['active', 'renewal'])
        item, = simulate(evidence=['active', 'renewal', 'increase'])
        assert item['evidence'] == ['active', 'increase'] and item['due'] is None
    assert not simulate(minimum=1001)
    item, = simulate()
    assert item['cents'] == 1000 and not item['deadline'] and item['due'] is None


@pytest.mark.parametrize('terminal', [False, True])
def test_conflict_and_terminal_fence(db, opportunity, terminal):
    grant, row = opportunity
    fact = row(1200).fact
    grants = list(grant.sources)
    with pytest.raises(ValueError, match='duplicate occurrence'):
        community.scan(db, P, T, [fact, dict(fact, verified=False)], grants)
    done = community.template('Watch ' + fact['topic'])['complete']
    first = dict(fact, evidence=[done]) if terminal else fact
    assert bool(community.scan(db, P, T, [first], grants)) is not terminal
    assert not community.scan(db, P, T+3600, [dict(fact, observed=T+3600)], grants)
