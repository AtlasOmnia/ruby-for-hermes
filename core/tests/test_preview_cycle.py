"""Real synthetic ticks, real engines; no delivery or external readers."""
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
import json
import sqlite3
import sys

import pytest

from conftest import et
from ruby import tick
from ruby.preview_cycle import PreviewCycle, Grant, Record, Hotel

START = et(2026, 11, 23, 9)
T = int(START.timestamp())
P = 'demo'
G = Grant(P, 'fixture', 1, ('reservations',))
HOTELS = (Hotel('cheap', T, 15000, False, 1, False, 5, True),
          Hotel('family', T, 20000, True, 2, True, 20, True),
          Hotel('fake', T, 100, True, 2, True, 1, False),
          Hotel('old', T-90000, 101, True, 2, True, 1, True))
STAY = Record(P, G.account, 1, dict(id='stay', topic='travel', observed=T,
              due=T+86400, cents=30000, previous=None, verified=True,
              evidence=['reserved', 'disruption']), ('family', 'travel'), HOTELS)
JOB = Record(P, G.account, 1, None, ('family',), native=dict(id='task', topic='work',
             observed=T, due=None, cents=None, verified=True, routine=True, status='ready'))


@pytest.fixture
def db(data_dir):
    (data_dir / 'collectors.json').write_text(json.dumps({'schema': 'ruby-collectors/v1',
        'firewall': dict(environment='synthetic', strict=True, sources={})}))
    with closing(sqlite3.connect(data_dir / 'private.db')) as private:
        yield private


def install(db, topic='travel'):
    from ruby import community
    package = community.template('Watch ' + topic)
    def do(op, **args):
        return community.manage(db, P, T, dict(op=op, **args))
    review = do('preview', package=package)
    do('install', package=package, review=review['review'])
    do('enable', id=package['id'])
    db.commit()
    return do('simulate', package=package)


def prefer(db, text='When traveling with family, prefer refundable reservations, two beds and breakfast included'):
    from ruby import personal
    personal.confirm(db, P, T, personal.propose(text))
    db.commit()


def fire(db, rows=(STAY,), *, step=0, grant=G, personal=False, community=True, **callbacks):
    now = START + timedelta(minutes=30*step)
    opts = dict(clock=lambda: int(now.timestamp()), grant=grant if callable(grant) else lambda: grant, snapshot=lambda g: list(rows))
    feed = PreviewCycle(db, P, personal=personal, community=community, **{**opts, **callbacks})
    tick.run(now=now, practice_feed=feed)
    return feed


def test_restart_generation_and_closure(db, data_dir):
    install(db)
    prefer(db)
    feed = fire(db, personal=True)
    assert feed.health == 'ok'
    item, = feed.result['ready']
    assert item['rank'] > 0 and [x['id'] for x in item['alternatives']] == ['family', 'cheap']
    with closing(sqlite3.connect(data_dir / 'private.db')) as other:
        assert not fire(other, step=1, personal=True).result['ready']
        done = replace(STAY, fact=dict(STAY.fact, observed=T+3400, evidence=['travelled']))
        assert not fire(other, [replace(done, revision=2)], step=2).result
        assert other.execute('SELECT status FROM responsibilities').fetchone() == ('watching',)
        assert fire(other, [done], step=3).result['resolved'] == ['stay']
        assert other.execute('SELECT status,evidence FROM responsibilities').fetchone() == ('handled', None)
        assert not fire(other, step=4).result['ready']


def test_native_only(db, monkeypatch):
    monkeypatch.setitem(sys.modules, 'ruby.community', None)
    prefer(db, 'Defer routine work during family time')
    opts = dict(personal=True, community=False, grant=replace(G, sources=('native',)))
    assert fire(db, [JOB], **opts).result['deferred'] == ['task']
    later = replace(JOB, contexts=('professional',))
    assert fire(db, [later], step=1, **opts).result['ready'][0]['id'] == 'task'
    assert not fire(db, [later], step=2, **opts).result['ready']


@pytest.mark.parametrize('topic', ['refund','travel','subscription','meeting','warranty','family','price'])
def test_library_without_a(db, topic, monkeypatch):
    monkeypatch.setitem(sys.modules, 'ruby.personal', None)
    example = install(db, topic)
    row = replace(STAY, fact=example['facts'][0], hotels=HOTELS if topic == 'travel' else ())
    item, = fire(db, [row], grant=replace(G, sources=tuple(example['grants']))).result['ready']
    assert item['rank'] == 0 and item['preparation'] and item['topic'] == topic
    if topic == 'travel':
        assert item['alternatives'][0]['id'] == 'cheap'


@pytest.mark.parametrize('change', ['grant', 'clock', 'snapshot', 'hold', 'exception'])
def test_abort_and_retry(db, data_dir, change):
    install(db)
    reads = []
    def snapshot(g):
        reads.append(g)
        if len(reads) == 2:
            if change == 'hold':
                (data_dir / 'HOLD').touch()
            if change == 'snapshot':
                return [replace(STAY, hotels=())]
            if change == 'exception':
                raise RuntimeError('hidden')
        return [STAY]
    feed = fire(db, snapshot=snapshot, grant=(lambda: None if change == 'grant' and len(reads) > 1 else G),
                clock=lambda: T + int(change == 'clock' and len(reads) > 1))
    assert len(reads) == 2 and feed.result is None and feed.health in ('refused', 'failed')
    assert not db.in_transaction and not db.execute('SELECT * FROM community_seen').fetchall()
    (data_dir / 'HOLD').unlink(missing_ok=True)
    assert fire(db, step=1).result['ready']


def test_defaults_and_scope(db):
    install(db)
    reads = []
    feed = PreviewCycle(db, P, community=True, snapshot=lambda g: reads.append(g), clock=lambda: T)
    tick.run(now=START, practice_feed=feed)
    assert feed.health == 'refused' and not reads
    assert fire(db, grant=replace(G, sources=('calendar',)), step=1).result['ready'] == []
    assert not db.execute('SELECT * FROM community_seen').fetchall()
    assert not fire(db, [replace(STAY, profile='other')], step=2).result
    assert not fire(db, [replace(STAY, account='other')], step=3).result
    assert not fire(db, [STAY, STAY], step=4).result


def test_early_and_late_proof(db):
    install(db)
    first = replace(STAY, fact=dict(STAY.fact, evidence=['travelled']))
    assert fire(db, [first]).result == dict(ready=[], resolved=[], deferred=[])
    assert not fire(db, [replace(STAY, fact=dict(STAY.fact, observed=T+1))], step=1).result['ready']
    short = dict(STAY.fact, id='next', due=T+3900, observed=T+3500)
    assert fire(db, [replace(STAY, fact=short)], step=2).result['ready']
    late = dict(short, observed=T+4000, evidence=['travelled'])
    assert not fire(db, [replace(STAY, fact=late)], step=3).result['resolved']
    assert db.execute("SELECT count(*) FROM responsibilities WHERE status='handled'").fetchone() == (0,)


def test_native_and_community_share_one_occurrence(db):
    install(db)
    grant = replace(G, sources=('native','reservations'))
    native = dict(JOB.native, id='stay', topic='travel', due=T+86400, cents=30000)
    same = replace(STAY, fact=None, native=native)
    assert len(fire(db, [same, STAY], personal=True, grant=grant).result['ready']) == 1
    assert not fire(db, [STAY, same], personal=True, grant=grant, step=1).result['ready']
    assert db.execute('SELECT count(*) FROM responsibilities').fetchone() == (1,)


def test_scan_projection(db, monkeypatch):
    from ruby import community
    install(db)
    prefer(db)
    actual = community.scan
    seen = []
    def inspect(db, profile, now, facts, grants):
        seen.append((facts, grants))
        return actual(db, profile, now, facts, grants)
    monkeypatch.setattr(community, 'scan', inspect)
    assert fire(db, [JOB, STAY], personal=True, grant=replace(G, sources=('native','reservations'))).result
    assert seen == [([STAY.fact], ['reservations'])]


def test_pause_and_disable(db, data_dir):
    from ruby import community, watch_controls
    watch_controls.command(data_dir, 'opt-in')
    install(db)
    assert fire(db).result['ready']
    watch_controls.command(data_dir, 'pause')
    reads = []
    assert not fire(db, step=1, snapshot=lambda g: reads.append(g)).result and not reads
    watch_controls.command(data_dir, 'opt-in')
    community.manage(db, P, T+3600, dict(op='disable', id='travel-guardian'))
    db.commit()
    assert not fire(db, step=2, grant=replace(G, epoch=2)).result['ready']
    assert not db.execute('SELECT * FROM preview_watch').fetchall()
    assert db.execute('SELECT status FROM responsibilities').fetchone() == ('forgotten',)


def test_recheck_and_reject_clock_reversal(db):
    install(db)
    assert fire(db, step=1).result['ready']
    with closing(sqlite3.connect(':memory:')) as conn:
        feed = PreviewCycle(db, P, community=True, clock=lambda:T, grant=lambda:G, snapshot=lambda g:[STAY])
        feed.process(conn, START, lambda:True)
        assert feed.health == 'refused' and not feed.result
        feed.process(db, START, lambda:True)
        assert feed.health == 'refused' and not feed.result
        db.execute('BEGIN')
        feed.process(conn, START, lambda:True)
        assert db.in_transaction and not feed.result
        db.rollback()


def test_mutation_during_refresh_cannot_publish_old_advice(db):
    from ruby import personal
    install(db)
    prefer(db)
    count = []
    def snapshot(g):
        count.append(g)
        if len(count) == 2:
            state = personal.manage(db, P, T, dict(op='state'))
            personal.manage(db, P, T, dict(op='delete', id=state['preferences'][0]['id']))
        return [STAY]
    assert not fire(db, snapshot=snapshot, personal=True).result
    assert len(count) == 2 and not db.execute('SELECT * FROM community_seen').fetchall()
