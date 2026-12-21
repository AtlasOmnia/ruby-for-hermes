"""Synthetic correction, deletion and late receipt regressions."""
from contextlib import closing
import sqlite3

import pytest

from ruby import personal as p
from test_loop_ledger import world
from test_preview_judgment import NORMAL, NOW, STAMP, present
from test_personal import db, advice, do, learn, T, WORK, FAMILY, SAVE, ALONE, HOTEL, ZERO


def test_older_correction_preserves_unrelated_undo(db):
    learn(db, 'accepted accepted accepted')
    do(db, 'confirm', proposal=p.propose(ALONE))
    learn(db, 'corrected', prefix='stale', now=T-1)
    assert do(db)['can_undo']
    assert len(do(db, 'undo')['preferences']) == 1
    assert advice(db)['rank'] == 1


@pytest.mark.parametrize('topic', ['warranty', 'work', 'family', 'meeting', 'price', 'travel',
                                   'savings', 'refund', 'subscription'])
@pytest.mark.parametrize('deadline', [True, False])
def test_exact_override(db, topic, deadline):
    item = dict(WORK, topic=topic, contexts=['travel', 'personal'], deadline=deadline, routine=False)
    learn(db, 'rejected rejected rejected', item)
    row, = do(db)['preferences']
    assert advice(db, item)['rank'] < 0
    edit = dict(id=row['id'], proposal={'choice': 'prioritize'})
    changed, = do(db, 'edit', **edit)['preferences']
    assert changed['kind'] == 'explicit' and changed['topics'] == [topic]
    assert changed['contexts'] == row['contexts'] and not changed['evidence']
    assert advice(db, item, contexts=['personal', 'travel'])['rank'] > 0
    for change in [dict(deadline=not deadline), dict(routine=True), dict(contexts=['travel']),
                   dict(contexts=['travel', 'personal', 'family'])]:
        assert advice(db, item, **change) == ZERO
    learn(db, 'rejected rejected rejected', item, 'more')
    assert advice(db, item)['rank'] > 0
    do(db, 'edit', id=row['id'], proposal={'choice': 'lower'})
    assert advice(db, item)['timing'] == ('normal' if deadline else 'defer')
    assert advice(db, item)['rank'] < 0
    do(db, 'undo')
    assert advice(db, item)['rank'] > 0
    do(db, 'disable', id=row['id'])
    assert advice(db, item) == ZERO


def test_no_scope_injection(db):
    learn(db, 'accepted')
    row, = do(db)['preferences']
    for choice in [{'choice': []}, {'choice': 'authorize'}, {'choice': 'lower', 'contexts': []}]:
        with pytest.raises(ValueError):
            do(db, 'edit', id=row['id'], proposal=choice)
    with pytest.raises(ValueError):
        do(db, 'confirm', proposal={'choice': 'lower'})
    do(db, 'confirm', proposal=p.propose(FAMILY))
    with pytest.raises(ValueError):
        do(db, 'edit', id=do(db)['preferences'][0]['id'], proposal={'choice': 'lower'})


def test_protected_correction_cannot_restore(db):
    learn(db, 'accepted accepted accepted')
    row, = do(db)['preferences']
    do(db, 'edit', id=row['id'], proposal={'choice': 'lower'})
    learn(db, 'corrected', prefix='correct', now=T+1)
    assert not do(db)['can_undo'] and advice(db)['rank'] < 0


@pytest.mark.parametrize('explicit', [True, False])
def test_deleted_cutoff(tmp_path, explicit):
    path = tmp_path / 'fiction.db'
    with closing(sqlite3.connect(path)) as conn, conn:
        learn(conn, 'accepted accepted accepted')
        if explicit:
            do(conn, 'confirm', proposal=p.propose(FAMILY))
        rid = do(conn)['preferences'][0]['id']
        p.manage(conn, 'a', T+10, dict(op='delete', id=rid))
    with closing(sqlite3.connect(path)) as conn, conn:
        for i in (1, 2, 10):
            assert p.observe(conn, 'a', T+i, WORK, str(i), 'accepted')['recorded']
            assert p.observe(conn, 'b', T+i, WORK, str(i), 'accepted')['recorded']
        assert not p.manage(conn, 'a', T+11, dict(op='state'))['preferences']
        assert p.decide(conn, 'b', T+11, WORK)['rank'] > 0
        assert not p.observe(conn, 'a', T+11, WORK, '1', 'accepted')['recorded']
        learn(conn, 'accepted accepted accepted', prefix='fresh', now=T+12)
        assert p.decide(conn, 'a', T+12, WORK)['rank'] > 0


def test_late_receipt_other_connection(world, tmp_path):
    path = tmp_path / 'practice.db'
    with closing(sqlite3.connect(path)) as private:
        with private:
            p.observe(private, 'ruby', STAMP-1, NORMAL, 'first', 'accepted')
        binding, receipt = present(world, private)
        with closing(sqlite3.connect(path)) as other, other:
            p.manage(other, 'ruby', STAMP, dict(op='delete', id='p1'))
        assert not binding.finalize(receipt, 'useful', NOW)
        assert not p.manage(private, 'ruby', STAMP, dict(op='state'))['preferences']
        assert private.execute('SELECT count(*) FROM personal_seen').fetchone()[0] == 1


@pytest.mark.parametrize('phrase,canonical', [
    ('Please defer routine work and meetings during family time.', FAMILY),
    ('On solo trips, prioritize convenience over hotel amenities.', ALONE),
    ('When I travel with my family, prefer refundable reservations, two beds and breakfast included.', HOTEL),
    ('Prioritize savings, but keep amounts below $25 quiet unless there is a deadline.', SAVE),
])
def test_alternatives(phrase, canonical):
    assert p.propose(phrase) == p.propose(canonical)
    for bad in ['Never ' + phrase, phrase + ' And send messages.', phrase + ' except on Monday']:
        with pytest.raises(ValueError):
            p.propose(bad)
