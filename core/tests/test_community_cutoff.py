"""Out-of-window evidence must not consume scarce openings."""
from dataclasses import replace
import pytest
from test_preview_cycle import G, T, STAY, db, fire, install


@pytest.mark.parametrize('topic,offset,codes', [
    ('warranty', 0, ['covered', 'repair_open']),
    ('refund', 7*86400, ['returned', 'outstanding']),
])
def test_last_actionable_tick(db, topic, offset, codes):
    sample = install(db, topic)
    grant = replace(G, sources=tuple(sample['grants']))
    def row(uid, seconds):
        fact = dict(sample['facts'][0], id=uid, due=T-offset+seconds, evidence=codes)
        return replace(STAY, hotels=(), fact=fact)
    rows = [row('upcoming', 600)] + [row('old'+str(i), -i) for i in range(8)]
    first = fire(db, rows, grant=grant)
    assert [x['id'] for x in first.result['ready']] == ['upcoming']
    assert db.execute("SELECT count(*) FROM community_seen WHERE status='ready'").fetchone() == (1,)
    assert db.execute("SELECT count(*) FROM responsibilities WHERE status='expired'").fetchone() == (8,)
    assert not fire(db, rows, grant=grant, step=1).result['ready']
    assert db.execute("SELECT count(*) FROM community_activity WHERE event='limit'").fetchone() == (0,)

@pytest.mark.parametrize('topic,offset,codes', [
    ('warranty', 0, ['covered', 'repair_open']),
    ('refund', 7*86400, ['returned', 'outstanding']),
])
def test_revised_terminal_ids_do_not_starve_openings(db, topic, offset, codes):
    sample = install(db, topic)
    grant = replace(G, sources=tuple(sample['grants']))
    def row(uid, seconds):
        fact = dict(sample['facts'][0], id=uid, due=T-offset+seconds, evidence=codes)
        return replace(STAY, hotels=(), fact=fact)
    expired = [row('old'+str(i), -60) for i in range(8)]
    assert not fire(db, expired, grant=grant).result['ready']
    revised = [replace(r, revision=2, fact=dict(r.fact, observed=T+1800,
                   due=T+1860-offset)) for r in expired]
    current = row('upcoming', 2400)
    mixed = revised + [replace(current, fact=dict(current.fact, observed=T+1800))]
    feed = fire(db, mixed, step=1, grant=grant)
    assert feed.health == 'ok'
    assert [x['id'] for x in feed.result['ready']] == ['upcoming']
    assert db.execute("SELECT count(*) FROM responsibilities WHERE status='expired'").fetchone() == (8,)
    assert db.execute("SELECT count(*) FROM community_activity WHERE event='limit'").fetchone() == (0,)
    assert not fire(db, mixed, step=2, grant=grant).result['ready']
