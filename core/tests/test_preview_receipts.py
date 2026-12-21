"""Real offline tick boundaries, including abrupt exit without Python cleanup."""
from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys

import pytest

from test_preview_cycle import G, JOB, P, STAY, T, db, fire, install, prefer

NATIVE = dict(personal=True, community=False, grant=replace(G, sources=('native',)))


def stage(db, step=0, **kw):
    feed = fire(db, receipts=True, step=step, **kw)
    assert feed.health == 'ok' and not feed.result['ready']
    return feed.result['pending']


def states(db):
    return db.execute('SELECT receipt,state FROM preview_receipts').fetchall()


def test_abrupt_restarts(db, data_dir):
    install(db)
    child = """
import os, sqlite3, sys
from test_preview_cycle import fire
conn = sqlite3.connect(os.path.join(os.environ['RUBY_DATA'], 'private.db'))
step = int(sys.argv[1])
ids = tuple(sys.argv[2:])
feed = fire(conn, step=step, receipts=True, accept=ids if step in (1,2) else (),
            ack=ids if step == 3 else ())
r = feed.result
assert feed.health == 'ok'
assert len(r['pending']) == int(step == 0)
assert [x['id'] for x in r['ready']] == (['stay'] if step == 1 else [])
assert r['received'] == (list(ids) if step == 1 else [])
assert r['completed'] == (list(ids) if step == 3 else [])
assert r['unacked'] == (list(ids) if step in (1,2) else [])
print(step, r, flush=True)
os._exit(42)
"""
    ids = []
    for step, state in enumerate(('pending', 'received', 'received', 'completed', 'completed')):
        proc = subprocess.run([sys.executable, '-B', '-c', child, str(step), *ids],
            cwd=Path(__file__).parent, env=dict(os.environ, HOME=str(data_dir),
            PYTHONPATH=str(Path(__file__).resolve().parents[1])), timeout=30)
        assert proc.returncode == 42
        if not ids:
            ids.append(states(db)[0][0])
        assert states(db) == [(ids[0], state)]
        assert db.execute('SELECT status FROM responsibilities').fetchone() == ('watching',)


def test_retry_requires_current_evidence_and_preferences(db):
    rid, = stage(db, rows=[JOB], **NATIVE)
    assert not stage(db, step=1, rows=[], accept=(rid,), **NATIVE)
    bad = replace(JOB, native=dict(JOB.native, verified=False))
    assert not stage(db, step=2, rows=[bad], accept=(rid,), **NATIVE)
    prefer(db, 'Defer routine work during family time')
    assert not stage(db, step=3, rows=[JOB], accept=(rid,), **NATIVE)
    assert states(db) == [(rid, 'pending')]
    updated = replace(JOB, contexts=('professional',), revision=2,
                      native=dict(JOB.native, observed=T+4000, cents=500))
    assert stage(db, step=4, rows=[updated], **NATIVE) == [rid]
    r = fire(db, [updated], step=5, receipts=True, accept=(rid,), **NATIVE).result
    assert r['received'] == [rid] and r['ready'][0]['cents'] == 500
    assert 'task' not in repr(db.execute('SELECT * FROM preview_receipts').fetchall())


@pytest.mark.parametrize('change', ['epoch', 'disable', 'terminal', 'normal', 'account'])
def test_invalidation(db, change):
    install(db)
    rid, = stage(db)
    opts = dict(receipts=True, accept=(rid,))
    if change == 'disable':
        from ruby import community
        community.manage(db, P, T+1800, dict(op='disable', id='travel-guardian'))
        db.commit()
    elif change == 'terminal':
        opts['rows'] = [replace(STAY, fact=dict(STAY.fact, observed=T+1200, evidence=['travelled']))]
    elif change == 'normal':
        opts = {}
    else:
        opts['grant'] = replace(G, epoch=2, account='other' if change == 'account' else G.account)
        opts['rows'] = []
    r = fire(db, step=1, **opts).result
    assert not r['ready'] and states(db) == [(rid, 'invalid')]
    if change == 'normal':
        assert set(r) == {'ready', 'resolved', 'deferred'}
        assert not stage(db, step=2, accept=(rid,))
    if change == 'terminal':
        assert r['resolved'] == ['stay']


def test_wrong_id_and_refresh_abort(db):
    install(db)
    rid, = stage(db)
    assert stage(db, step=1, accept=('0'*64,)) == [rid]
    rows = iter(([STAY], []))
    assert not fire(db, step=2, receipts=True, accept=(rid,), snapshot=lambda g: next(rows)).result
    assert states(db) == [(rid, 'pending')]
    assert stage(db, step=3, ack=(rid,)) == [rid]
    assert not fire(db, step=4).result['ready']


def test_default_first(db):
    install(db)
    assert fire(db).result['ready']
    assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='preview_receipts'").fetchone()
    assert not stage(db, step=1) and not states(db)


def test_consent_rotation_and_cross_profile(db, data_dir):
    from ruby import watch_controls
    from ruby.preview_cycle import PreviewCycle
    from ruby import tick
    from test_preview_cycle import START
    from datetime import timedelta
    watch_controls.command(data_dir, 'opt-in')
    rid, = stage(db, rows=[JOB], **NATIVE)
    now = START + timedelta(minutes=30)
    other = PreviewCycle(db, 'second', personal=True, receipts=True, accept=(rid,),
        grant=lambda: replace(NATIVE['grant'], profile='second'),
        snapshot=lambda g: [replace(JOB, profile=g.profile)], clock=lambda: int(now.timestamp()))
    tick.run(now=now, practice_feed=other)
    assert other.health == 'ok' and not other.result['ready']
    second, = other.result['pending']
    assert second != rid
    watch_controls.command(data_dir, 'pause')
    assert not fire(db, [JOB], step=2, receipts=True, accept=(rid,), **NATIVE).result
    watch_controls.command(data_dir, 'opt-in')
    assert not stage(db, step=3, rows=[JOB], accept=(rid,), **NATIVE)
    assert dict(states(db)) == {rid: 'invalid', second: 'pending'}


def test_restart_without_any_id(db):
    install(db)
    rid, = stage(db)
    assert stage(db, step=1) == [rid]
    assert fire(db, step=2, receipts=True, accept=(rid,)).result['received'] == [rid]
    r = fire(db, step=3, receipts=True).result
    assert not r['ready'] and r['unacked'] == [rid]
    assert not fire(db, step=4).result['ready']
    assert states(db) == [(rid, 'retired')]
