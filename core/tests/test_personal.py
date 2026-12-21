import json
import sqlite3

import pytest

from ruby import personal as p


DAY = 86400
T = 1800000000
WORK = dict(topic='work', contexts=['family'], cents=None, deadline=False, routine=True)
MONEY = dict(WORK, topic='refund', contexts=['personal'], cents=2499)
TRIP = dict(WORK, topic='travel', contexts=['travel', 'solo'])
SAVE = 'Be more aggressive about saving me money, but don’t bother me with anything under $25 unless there’s a deadline.'
FAMILY = "Don't interrupt me with routine work matters during family time."
ALONE = 'When I’m travelling alone, prioritize convenience over hotel amenities.'
HOTEL = 'When travelling with family, prefer refundable reservations, two beds and breakfast included.'
ZERO = dict(rank=0, timing='normal', priorities=[])


@pytest.fixture
def db():
    with sqlite3.connect(':memory:') as conn:
        yield conn
    conn.close()


def do(db, op='state', **kw):
    return json.loads(json.dumps(p.manage(db, 'a', T, dict(op=op, **kw))))


def advice(db, item=WORK, **changes):
    return p.decide(db, 'a', T, dict(item, **changes))


def learn(db, votes, item=WORK, prefix='x', now=T):
    for i, vote in enumerate(votes.split()):
        assert p.observe(db, 'a', now, item, prefix + str(i), vote) == {'recorded': True}


def test_virgin_and_rollback(db):
    assert do(db) == dict(preferences=[], can_undo=False)
    assert advice(db) == ZERO
    proposal = do(db, 'propose', text=FAMILY)
    assert proposal == p.propose(FAMILY)
    assert not db.execute('select * from sqlite_master').fetchall()
    db.execute('begin')
    p.confirm(db, 'a', T, proposal)
    assert advice(db)['timing'] == 'defer'
    db.rollback()
    assert do(db)['preferences'] == []
    assert not db.execute('select * from sqlite_master').fetchall()


def test_review_edit_undo_disable_delete(db):
    proposal = p.propose(SAVE)
    assert proposal['threshold_cents'] == 2500
    row, = do(db, 'confirm', proposal=proposal)['preferences']
    assert row['source'] == 'conversation' and row['last_confirmed'] == T
    assert row['kind'] == 'explicit' and row['confidence'] == 1
    assert advice(db, MONEY)['timing'] == 'quiet'
    assert advice(db, MONEY, deadline=True)['timing'] == 'normal'
    assert advice(db, MONEY, cents=2500)['rank'] > 0
    assert advice(db, MONEY, cents=None)['timing'] == 'normal'
    assert advice(db) == ZERO
    do(db, 'edit', id=row['id'], proposal=p.propose(SAVE.replace('$25', '$4.05')))
    assert advice(db, MONEY)['rank'] > 0
    do(db, 'undo')
    assert advice(db, MONEY)['timing'] == 'quiet'
    do(db, 'disable', id=row['id'])
    assert advice(db, MONEY) == ZERO
    do(db, 'undo')
    assert advice(db, MONEY)['timing'] == 'quiet'
    assert do(db, 'delete', id=row['id']) == dict(preferences=[], can_undo=False)
    with pytest.raises(ValueError):
        do(db, 'undo')
    assert advice(db, MONEY) == ZERO


def test_context_and_ambiguity(db):
    for text in (ALONE, HOTEL, FAMILY):
        p.confirm(db, 'a', T, p.propose(text))
    assert advice(db, TRIP)['priorities'][0] == 'convenience'
    assert advice(db, TRIP, contexts=['family', 'travel'])['priorities'] == ['refundable', 'two_beds', 'breakfast']
    for ctx in ([], ['travel'], ['family', 'travel', 'solo']):
        assert advice(db, TRIP, contexts=ctx) == ZERO
    assert advice(db)['timing'] == 'defer'
    assert advice(db, topic='meeting')['timing'] == 'defer'
    for change in (dict(deadline=True), dict(routine=False), dict(contexts=['professional'])):
        assert advice(db, **change) == ZERO
    assert p.decide(db, 'b', T, WORK) == ZERO
    assert p.manage(db, 'b', T, {'op': 'state'})['preferences'] == []


def test_learning_replay_change_and_expiry(db):
    learn(db, 'accepted ignored accepted')
    assert advice(db) == ZERO
    assert not p.observe(db, 'a', T, MONEY, 'x1', 'accepted')['recorded']
    learn(db, 'accepted', prefix='y')
    assert advice(db)['rank'] > 0
    assert advice(db, contexts=['personal']) == ZERO
    assert advice(db, routine=False) == ZERO
    assert advice(db, deadline=True) == ZERO
    row, = do(db)['preferences']
    assert row['kind'] == 'inferred' and row['last_confirmed'] is None
    assert row['evidence']['accepted'] == 3 and 0 < row['confidence'] < 1
    learn(db, 'ignored ignored ignored', prefix='i', now=T+DAY)
    assert do(db)['preferences'] == [row]
    learn(db, 'corrected', prefix='z')
    assert advice(db) == ZERO
    learn(db, 'rejected rejected rejected', prefix='r')
    assert advice(db)['timing'] == 'defer'
    assert p.decide(db, 'a', T+31*DAY, WORK) == ZERO
    learn(db, 'accepted', prefix='n', now=T+31*DAY)
    assert p.decide(db, 'a', T+31*DAY, WORK) == ZERO


def test_inference_controls_and_override(db):
    learn(db, 'accepted accepted accepted')
    rid = do(db)['preferences'][0]['id']
    do(db, 'disable', id=rid)
    learn(db, 'accepted accepted accepted', prefix='d')
    assert advice(db) == ZERO
    do(db, 'edit', id=rid, proposal=p.propose(FAMILY))
    assert advice(db)['timing'] == 'defer'
    learn(db, 'accepted accepted accepted', prefix='other')
    assert advice(db)['timing'] == 'defer'
    do(db, 'delete', id=do(db)['preferences'][0]['id'])
    for key in ('x0', 'd1', 'other2'):
        assert not p.observe(db, 'a', T, WORK, key, 'accepted')['recorded']
    assert advice(db) == ZERO and not do(db)['preferences']
    assert all('other2' not in line for line in db.iterdump())


def test_precedence_and_no_resurrection(db):
    learn(db, 'accepted accepted accepted', MONEY)
    row, = p.confirm(db, 'a', T, p.propose(SAVE))['preferences']
    assert advice(db, MONEY)['timing'] == 'quiet'
    do(db, 'delete', id=row['id'])
    assert advice(db, MONEY) == ZERO
    learn(db, 'accepted accepted accepted', prefix='fresh')
    row, = do(db)['preferences']
    do(db, 'delete', id=row['id'])
    learn(db, 'accepted', prefix='new')
    assert advice(db) == ZERO


def test_alternation_and_recency(db):
    learn(db, 'accepted rejected accepted rejected accepted rejected')
    assert advice(db) == ZERO
    learn(db, 'rejected rejected rejected', prefix='new')
    assert advice(db)['timing'] == 'defer'
    learn(db, 'accepted accepted accepted', prefix='switch')
    assert advice(db)['rank'] > 0


@pytest.mark.parametrize('change', [dict(extra='private'), dict(topic=[]), dict(contexts=[{}]),
    dict(contexts=['solo', 'solo']), dict(contexts='family'), dict(cents=True), dict(cents=-1),
    dict(deadline=1), dict(routine=0), dict(topic='private')])
def test_bad_item(db, change):
    with pytest.raises(ValueError, match='^invalid'):
        advice(db, **change)
    with pytest.raises(ValueError):
        p.observe(db, 'a', T, dict(WORK, **change), 'x', 'ignored')
    assert do(db)['preferences'] == []


def test_overlap_explicit_review_and_disable(db):
    for phrase in ('Prioritize routine work during professional time.',
                   "Don't interrupt me with routine work matters during personal time.", FAMILY):
        p.confirm(db, 'a', T, p.propose(phrase))
    assert advice(db, contexts=['professional'])['rank'] > 0
    assert advice(db, contexts=['personal', 'professional'])['timing'] == 'quiet'
    assert advice(db, contexts=['family', 'professional'])['timing'] == 'defer'
    row = do(db)['preferences'][-1]
    assert p.decide(db, 'a', row['review_at'], WORK) == ZERO
    assert not p.manage(db, 'a', row['review_at'], {'op': 'state'})['preferences'][-1]['active']
    with pytest.raises(ValueError):
        p.manage(db, 'b', T, {'op': 'disable', 'id': row['id']})
    assert advice(db)['timing'] == 'defer'


def test_rollback_replay_and_missing_context(db):
    learn(db, 'ignored accepted rejected', dict(WORK, contexts=[]))
    assert do(db)['preferences'] == []
    db.commit()
    learn(db, 'accepted accepted accepted', prefix='r')
    db.rollback()
    assert advice(db) == ZERO
    learn(db, 'accepted accepted accepted', prefix='r')
    assert advice(db)['rank'] == 1
    assert p.observe(db, 'b', T, WORK, 'r0', 'rejected')['recorded']
    assert p.decide(db, 'b', T, WORK) == ZERO


def test_fail_closed(db):
    for text in ('private', FAMILY + ' send email', 'not ' + ALONE, SAVE.replace('$25', '$25.001'), None):
        with pytest.raises(ValueError) as exc:
            p.propose(text)
        assert 'private' not in str(exc.value)
    for kw in (dict(summary='private'), dict(threshold_cents=True), dict(extra=True), dict(rule=[])):
        with pytest.raises(ValueError):
            p.confirm(db, 'a', T, dict(p.propose(SAVE), **kw))
    for profile, now in [('A', T), ('a/b', T), ('a', False), ('a', -1)]:
        with pytest.raises(ValueError):
            p.decide(db, profile, now, WORK)
    for body in ({'op':'state', 'profile':'b'}, {'op':[]}, {}, None, {'op':'delete','id':'no'}):
        with pytest.raises(ValueError):
            p.manage(db, 'a', T, body)
    for eid, vote in [('x', []), ('x', 'useful'), ('../x', 'ignored')]:
        with pytest.raises(ValueError):
            p.observe(db, 'a', T, WORK, eid, vote)
    assert do(db)['preferences'] == []
