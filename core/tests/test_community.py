"""Offline host-contract exercises; no provider or scheduler."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from ruby import community as c

T = 1700000000


@pytest.fixture
def db():
    with sqlite3.connect(':memory:') as conn:
        yield conn
    conn.close()


def call(db, op, at=T, who='demo', **kw):
    return c.manage(db, who, at, dict(op=op, **kw))


def package(db, i=0):
    return call(db, 'state')['catalog'][i]


def install(db, p, op='install'):
    r = call(db, 'preview', package=p)
    assert r['action'] == op
    result = call(db, op, package=p, review=r['review'])
    assert not next(x for x in result['installed'] if x['package'] == p)['enabled']
    call(db, 'enable', id=p['id'])


def scan(db, s, at=T):
    return c.scan(db, 'demo', at, s['facts'], s['grants'])


CASES = [
    ('refund', ['returns'], ['returned', 'outstanding'], 'refunded'),
    ('travel', ['reservations'], ['reserved', 'disruption'], 'travelled'),
    ('subscription', ['billing'], ['active', 'renewal'], 'cancelled'),
    ('meeting', ['calendar', 'documents'], ['meeting', 'research', 'documents', 'talking_points'], 'prepared'),
    ('warranty', ['warranties'], ['covered', 'repair_open'], 'repaired'),
    ('family', ['family_calendar'], ['family_event', 'conflict'], 'coordinated'),
    ('price', ['purchases', 'prices'], ['eligible', 'price_drop'], 'adjusted'),
]


@pytest.mark.parametrize('i', range(len(CASES)))
def test_contract(db, i):
    topic, grants, codes, end = CASES[i]
    p = package(db, i)
    assert c.template('Watch ' + topic + 's') == p
    s = call(db, 'simulate', package=p)
    assert len(s['findings']) == 1
    assert not db.execute('select * from sqlite_master').fetchall()
    f = dict(id='case-1', topic=topic, observed=T, due=T+86400, cents=3000,
             previous=4200 if i == 6 else None, verified=True, evidence=codes)
    s.update(facts=[f], grants=grants)
    assert not scan(db, s)
    install(db, p)
    assert not c.scan(db, 'other', T, [f], grants)
    assert not c.scan(db, 'demo', T, [f], grants[:-1])
    assert call(db, 'state')['installed'][0]['status'] == 'missing_grants'
    result, = scan(db, s)
    assert set(result) == set('id topic cents deadline routine due evidence status'.split())
    assert result['status'] == 'ready' and result['id'] == 'case-1'
    assert result['topic'] == topic and set(result['evidence']) >= set(codes)
    assert result['cents'] == (1200 if i == 6 else 3000)
    assert not scan(db, s, T+3600)
    f.update(evidence=[end], observed=T+3601)
    closed, = scan(db, s, T+3601)
    assert closed['status'] == 'resolved' and closed['id'] == result['id']
    f.update(evidence=codes, observed=T+7200)
    assert not scan(db, s, T+7200)
    assert not call(db, 'state', who='other')['installed']


@pytest.mark.parametrize('patch', [dict(schema=True), dict(engine=2), dict(approval='auto'),
    dict(stop='never'), dict(complete='returned'), dict(version=1.0), dict(interval=0),
    dict(id='../private'), dict(id='a'*65), dict(id='ａ'), dict(limit=True),
    dict(require=[]), dict(triggers=['near']*100), dict(triggers=['send']),
    dict(permissions=['documents']), dict(permissions=['returns','prices']),
    dict(defaults=dict(days=91,min_cents=0)), dict(script='secret'), dict(topic=[]),
    dict(permissions=[{}]), dict(require=['outstanding']), dict(triggers=['refunded'])])
def test_untrusted(db, patch):
    p = {**package(db), **patch}
    for op in ('simulate', 'preview'):
        with pytest.raises(ValueError) as exc:
            call(db, op, package=p)
        assert 'secret' not in str(exc.value)
    assert not db.execute('select * from sqlite_master').fetchall()


def test_review(db):
    p = package(db)
    r = call(db, 'preview', package=p)['review']
    for args in [dict(review='forged'), dict(who='other'), dict(at=T+901),
                 dict(package=dict(p, version=2)), dict(grants=['returns'])]:
        with pytest.raises(ValueError):
            call(db, 'install', **{'package':p, 'review':r, **args})
    call(db, 'install', package=p, review=r)
    s = call(db, 'simulate', package=p)
    assert not scan(db, s)
    with pytest.raises(ValueError):
        call(db, 'install', package=p, review=r)
    with pytest.raises(ValueError):
        call(db, 'preview', package=dict(p, id='other'))
    assert call(db, 'export', id=p['id']) == {'package': p}
    call(db, 'uninstall', id=p['id'])
    with pytest.raises(ValueError):
        call(db, 'install', package=p, review=r)


def test_renewed_review(db):
    full = package(db, 3)
    small = dict(full, permissions=['calendar'], require=['meeting'])
    install(db, small)
    new = dict(full, version=2)
    r = call(db, 'preview', package=new)
    assert r['added'] == ['documents']
    with pytest.raises(ValueError):
        call(db, 'update', package=new, review='wrong')
    call(db, 'update', package=new, review=r['review'])
    call(db, 'enable', id=new['id'])
    s = call(db, 'simulate', package=new)
    assert not scan(db, dict(s, grants=['calendar']))
    back = call(db, 'preview', package=small)
    assert back['action'] == 'rollback'
    entry, = call(db, 'rollback', id=new['id'], review=back['review'])['installed']
    assert entry['package'] == small and not entry['enabled'] and not entry['rollback']


def test_config_and_lifecycle(db):
    p = package(db, 2)
    key = p['id']
    s = call(db, 'simulate', package=p)
    f, = s['facts']
    install(db, p)
    call(db, 'configure', id=key, config=dict(days=1, min_cents=500))
    f.update(due=T+172800, cents=1000, evidence=['active','renewal'])
    assert not scan(db, s)
    f.update(evidence=['active','increase'], previous=800, observed=T+3600)
    assert not scan(db, s, T+3600)
    f.update(previous=300, observed=T+7200)
    assert scan(db, s, T+7200)[0]['cents'] == 700
    call(db, 'disable', id=key, at=T+7201)
    f.update(id='new')
    assert not scan(db, s, T+10800)
    assert not call(db, 'uninstall', id=key, at=T+10801)['installed']
    assert not scan(db, s, T+11000)


@pytest.mark.parametrize('change', [dict(cents=True), dict(observed=T+1), dict(verified=1),
    dict(id='bad/slug'), dict(note='secret'), dict(evidence=['unknown']), dict(due=-1)])
def test_reject_whole_batch(db, change):
    p = package(db)
    install(db, p)
    s = call(db, 'simulate', package=p)
    with pytest.raises(ValueError):
        scan(db, dict(s,facts=s['facts']+[{**s['facts'][0], 'id':'second', **change}]))
    assert scan(db, s)


def test_silence_and_terminal(db):
    p = package(db, 6)
    install(db, p)
    s = call(db, 'simulate', package=p)
    f, = s['facts']
    for kw in [dict(verified=False), dict(observed=T-86401), dict(previous=1),
               dict(evidence=['price_drop']), dict(due=T-1), dict(due=None, previous=None)]:
        assert not call(db, 'simulate', package=p, facts=[dict(f, **kw)], grants=s['grants'])['findings']
    # An independently verified drop is actionable without a made-up deadline.
    result, = call(db, 'simulate', package=p, facts=[dict(f, due=None)], grants=s['grants'])['findings']
    assert result['due'] is None and result['deadline'] is False
    assert result['cents'] == f['previous'] - f['cents'] and result['status'] == 'ready'
    with pytest.raises(ValueError):
        scan(db, dict(s, facts=[f,dict(f, verified=False)]))
    assert not scan(db, dict(s,facts=[dict(f,evidence=['adjusted'])]))
    assert not scan(db, s, T+3600)


def test_limits_and_rollback(db):
    p = dict(package(db), limit=1, interval=3600)
    install(db, p)
    db.commit()
    s = call(db, 'simulate', package=p)
    f, = s['facts']
    with pytest.raises(ValueError):
        scan(db, dict(s,facts=[f]*129))
    s['facts'] = [dict(f,id='first'), dict(f,id='second')]
    db.execute('BEGIN IMMEDIATE')
    result = scan(db, s)
    assert len(result) == 1
    db.rollback()
    assert scan(db, s) == result
    assert not scan(db, s, T+3599)
    assert scan(db, s, T+3600)[0]['id'] != result[0]['id']


def test_custom_rules_and_time_windows(db):
    for i, codes, matches, days in [
        (0, ['returned','outstanding'], True, -1),
        (0, ['returned'], False, -1),
        (1, ['reserved'], True, 1),
        (1, ['reserved'], False, 8),
        (1, ['reserved','disruption'], True, 8),
        (2, ['active','renewal'], False, 8),
        (3, ['meeting','research','documents'], False, 1),
        (4, ['covered'], True, 30),
        (4, ['covered'], False, 31),
        (4, ['covered','repair_open'], True, 31),
        (5, ['family_event','prep_needed'], True, 1),
        (5, ['family_event'], False, 1),
    ]:
        p = package(db, i)
        f, = call(db, 'simulate', package=p)['facts']
        f.update(due=T+days*86400, evidence=codes)
        out = call(db, 'simulate', package=p, grants=p['permissions'], facts=[f])
        assert bool(out['findings']) is matches
    custom = dict(package(db, 1), id='disruptions-only', triggers=['disruption'])
    install(db, custom)
    s = call(db, 'simulate', package=custom)
    f, = s['facts']
    assert not scan(db, dict(s, facts=[dict(f,evidence=['reserved'])]))
    f.update(observed=T+1000)
    assert scan(db, s, T+1000)[0]['evidence'] == ['disruption', 'reserved']


def test_review_replaced_and_profile_isolated(db):
    p = package(db)
    r = call(db, 'preview', package=p)
    call(db, 'preview', package=p)
    with pytest.raises(ValueError):
        call(db, 'install', package=p, review=r['review'])
    install(db, p)
    s = call(db, 'simulate', package=p)
    assert scan(db, s)
    with pytest.raises(ValueError, match='conflicting'):
        scan(db, dict(s, facts=[dict(s['facts'][0], cents=1)]), T+3600)
    for _ in range(55):
        call(db, 'disable', id=p['id'])
    assert len(call(db, 'state')['activity']) == 50
    assert not call(db, 'state', who='other')['activity']
    call(db, 'uninstall', id=p['id'])
    install(db, p)
    assert not scan(db, s)


def test_expired_disruption_and_stale_completion(db):
    p = package(db, 1)
    s = call(db, 'simulate', package=p)
    f, = s['facts']
    f.update(due=T-1)
    assert not scan_sim(db, p, s)
    f.update(due=None)
    assert scan_sim(db, p, s)
    install(db, p)
    assert scan(db, s)
    f.update(evidence=['travelled'], observed=T-1)
    assert not scan(db, s, T+1)
    f.update(observed=T+1)
    assert scan(db, s, T+1)[0]['status'] == 'resolved'


def scan_sim(db, p, s):
    return call(db, 'simulate', package=p, facts=s['facts'], grants=s['grants'])['findings']


def test_restart_concurrent_and_restore(tmp_path):
    path = tmp_path / 'fiction.db'
    db = sqlite3.connect(path)
    p = package(db)
    install(db, p)
    s = call(db, 'simulate', package=p)
    db.commit()
    backup = sqlite3.connect(':memory:')
    db.backup(backup)
    db.close()
    barrier = Barrier(2)

    def worker(_):
        conn = sqlite3.connect(path)
        barrier.wait(timeout=5)
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            result = scan(conn, s)
        conn.close()
        return len(result)

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(worker, range(2))) == [0,1]
    db = sqlite3.connect(path)
    assert not scan(db, s, T+3600)
    db.commit()
    backup.backup(db)
    assert scan(db, s)
    db.close()
    backup.close()


def test_throttled_observation_survives_reinstall_and_restart(tmp_path):
    from contextlib import closing
    path = tmp_path / 'community.db'
    p = c.template('Watch refunds')
    with closing(sqlite3.connect(path)) as conn:
        install(conn, p)
        sample = call(conn, 'simulate', package=p)
        fact, = sample['facts']
        assert not scan(conn, dict(sample, facts=[]))
        newer = dict(fact, observed=T+5, due=T+10*86400)
        assert not scan(conn, dict(sample, facts=[newer]), T+5)
        call(conn, 'uninstall', at=T+6, id=p['id'])
        assert call(conn, 'state', at=T+6)['activity'] == []
        conn.commit()
    with closing(sqlite3.connect(path)) as conn:
        other = dict(p, id='another-watch')
        review = call(conn, 'preview', at=T+7, package=other)
        call(conn, 'install', at=T+7, package=other, review=review['review'])
        call(conn, 'enable', at=T+7, id=other['id'])
        assert not scan(conn, sample, T+8)
        with pytest.raises(ValueError, match='conflicting'):
            scan(conn, dict(sample, facts=[dict(fact, observed=T+5)]), T+9)
        conn.rollback()


def test_grants_and_cadence_are_independent(db):
    p = c.template('Watch refunds')
    install(db, p)
    sample = call(db, 'simulate', package=p)
    assert not scan(db, dict(sample, facts=[]))
    denied = dict(sample['facts'][0], observed=T+1, evidence=['refunded'])
    assert not scan(db, dict(sample, facts=[denied], grants=[]), T+1)
    assert not db.execute('SELECT * FROM community_seen').fetchall()
    assert not scan(db, sample, T+2)
    current, = call(db, 'state', at=T+2)['installed']
    assert (current['status'], current['last_scan']) == ('waiting', T)
    assert not scan(db, sample, T+899)
    assert scan(db, sample, T+900)[0]['status'] == 'ready'
    newer = dict(denied, observed=T+902, evidence=['returned','outstanding'])
    assert not scan(db, dict(sample, facts=[newer]), T+902)
    assert not scan(db, dict(sample, facts=[dict(denied, observed=T+901)]), T+903)
    assert scan(db, dict(sample, facts=[dict(denied, observed=T+904)]), T+904)[0]['status'] == 'resolved'


@pytest.mark.parametrize('amount,prior', [(None, 200), (None, None), (300, None), (300, 300), (300, 400)])
def test_renewal_is_not_an_unproven_increase(db, amount, prior):
    p = c.template('Watch subscriptions')
    sample = call(db, 'simulate', package=p)
    f = dict(sample['facts'][0], cents=amount, previous=prior, evidence=['active','renewal','increase'])
    def simulate(package=p, fact=f, minimum=0):
        return call(db, 'simulate', package=package, facts=[fact], grants=sample['grants'],
                    config=dict(days=7, min_cents=minimum))['findings']
    assert not simulate(dict(p, triggers=['increase']))
    assert not simulate(fact=dict(f, due=T+8*86400))
    assert not simulate(fact=dict(f, verified=False))
    assert not simulate(minimum=301)
    result, = simulate()
    assert result['evidence'] == ['active','renewal'] and result['routine']
    assert result['cents'] == amount
    if amount is not None:
        assert simulate(minimum=amount) == [result]
    install(db, p)
    assert scan(db, dict(sample, facts=[f])) == [result]
