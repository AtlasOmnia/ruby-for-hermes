"""Same-generation deadline changes through real synthetic ticks."""
from contextlib import closing
from dataclasses import replace
import sqlite3

import pytest

from test_preview_clock import OPTS, defer, state, task
from test_preview_cycle import JOB, T, db, fire


URGENT = task(id='urgent', observed=T+1700, due=T+2100)


@pytest.mark.parametrize('days', [7, 8, 365])
def test_first_date_not_fallback_or_extension(db, days):
    before = defer(db)
    due = T+days*86400
    update = task(observed=T+1700, due=due)
    feed = fire(db, [update], step=1, **OPTS)
    assert feed.health == 'ok'
    assert [x['due'] for x in feed.result['ready']] == [due]
    assert state(db)[7] == before[7]
    assert not fire(db, [update], step=2, **OPTS).result['ready']


@pytest.mark.parametrize('change', [dict(due=T+7*86400), dict(cents=100), dict(routine=False)])
def test_conflicting_observation_needs_newer_evidence(db, change):
    defer(db)
    mixed = fire(db, [task(**change), URGENT], step=1, **OPTS)
    assert [x['id'] for x in mixed.result['ready']] == ['urgent']
    assert not fire(db, [replace(JOB, contexts=())], step=2, **OPTS).result['ready']
    later = task(observed=T+5300, due=T+7200)
    assert [x['id'] for x in fire(db, [later], step=3, **OPTS).result['ready']] == ['task']


@pytest.mark.parametrize('mode', ['receipts', 'immediate'])
@pytest.mark.parametrize('change', [dict(due=T+1750), dict(due=None), dict(due=T+366*86400)])
def test_annual_pending_cannot_retry_old_date_after_correction(db, data_dir, mode, change):
    opts = {**OPTS, mode: True}
    annual = task(due=T+365*86400)
    initial = fire(db, [annual], **opts).result
    rid = initial['offers']['task'] if mode == 'immediate' else initial['pending'][0]
    if mode == 'receipts':
        opts['accept'] = (rid,)
    before = state(db)
    feed = fire(db, [task(observed=T+1700, **change), URGENT], step=1, **opts)
    assert feed.health == 'ok'
    if mode == 'immediate':
        assert list(feed.result['offers']) == ['urgent']
    else:
        assert not feed.result['received'] and len(feed.result['pending']) == 1
    with closing(sqlite3.connect(data_dir / 'private.db')) as conn:
        for step, row in enumerate((annual, task(observed=T+1700, due=annual.native['due'])), 2):
            retry = fire(conn, [row], step=step, **opts)
            assert retry.health == 'ok' and not retry.result['ready']
        assert conn.execute('SELECT deadline,status FROM responsibilities WHERE item=?',
                            (before[1],)).fetchone() == (before[7], 'watching')


def test_legacy_watch_unknown_source_requires_fresh_bounded_date(db):
    before = defer(db)
    with db:
        db.execute('ALTER TABLE preview_watch RENAME TO old_watch')
        db.execute('CREATE TABLE preview_watch(scope TEXT,item TEXT,binding TEXT,revision INTEGER,'
                   'observed INTEGER,presented INTEGER,PRIMARY KEY(scope,item))')
        db.execute('INSERT INTO preview_watch SELECT scope,item,binding,revision,observed,presented FROM old_watch')
        db.execute('DROP TABLE old_watch')
    for step, row in enumerate((task(due=before[7]), task(observed=T+3500, due=before[7]+1)), 1):
        assert not fire(db, [row], step=step, **OPTS).result['ready']
        assert state(db) == before
    fresh = task(observed=T+5300, due=T+7200)
    assert fire(db, [fresh], step=3, **OPTS).result['ready'][0]['due'] == T+7200


@pytest.mark.parametrize('swap', ['grant', 'snapshot'])
def test_mixed_batch_still_requires_stable_authority_and_refresh(db, swap):
    before = defer(db)
    rows = [task(observed=T+1700, due=T+1750), URGENT]
    reads = []

    def snapshot(grant):
        reads.append(grant)
        return [] if len(reads) == 2 and swap == 'snapshot' else rows

    grant = OPTS['grant']
    assert not isinstance(grant, bool)
    feed = fire(db, step=1, personal=True, community=False, snapshot=snapshot,
                grant=lambda: replace(grant, epoch=2) if swap == 'grant' and len(reads) == 2 else grant)
    assert len(reads) == 2 and feed.health == 'refused' and feed.result is None
    assert state(db) == before
    assert db.execute('SELECT observed FROM preview_watch').fetchone() == (T,)


@pytest.mark.parametrize('mode', ['receipts', 'immediate'])
def test_annual_pending_fresh_then_stale_same_date(db, data_dir, mode):
    opts = {**OPTS, mode: True}
    annual = task(due=T+365*86400)
    initial = fire(db, [annual], **opts).result
    rid = initial['offers']['task'] if mode == 'immediate' else initial['pending'][0]
    fresh = task(due=annual.native['due'], observed=T+1700)
    assert fire(db, [fresh], step=1, **opts).health == 'ok'
    if mode == 'receipts':
        opts['accept'] = (rid,)
    with closing(sqlite3.connect(data_dir / 'private.db')) as conn:
        mixed = fire(conn, [annual, task(id='urgent', observed=T+3500, due=T+4000)], step=2, **opts)
        assert mixed.health == 'ok'
        assert [x['id'] for x in mixed.result['ready']] == (['urgent'] if mode == 'immediate' else [])
        good = fire(conn, [fresh], step=3, **opts)
        assert [x['due'] for x in good.result['ready']] == [annual.native['due']]
        if mode == 'immediate':
            assert good.acknowledge(rid)
        else:
            assert good.result['received'] == [rid]
        assert not fire(conn, [fresh], step=4, **opts).result['ready']
