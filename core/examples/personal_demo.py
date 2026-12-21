"""Offline preference scenarios. No model, notification, job or live store."""
import json
import sqlite3
from contextlib import closing

from ruby import personal


NOW = 1800000000
WORK = dict(topic='meeting', contexts=['family'], cents=None, deadline=False, routine=True)
PRO = dict(WORK, contexts=['professional'])


def simulate(db):
    # Fixed fictional desired advice. Score the same situations before and after feedback.
    cases = [(WORK, 'defer', 0), (PRO, 'normal', 1),
             (dict(WORK, deadline=True), 'normal', 0), (dict(WORK, routine=False), 'normal', 0)]

    def score():
        mistakes = interruptions = 0
        for item, timing, promote in cases:
            result = personal.decide(db, 'fern', NOW, item)
            mistakes += result['timing'] != timing or (result['rank'] > 0) != promote
            interruptions += timing == 'defer' and result['timing'] == 'normal'
        return dict(cases=len(cases), corrections_needed=mistakes, unwanted_normal=interruptions)

    before = score()
    for i in range(3):
        personal.observe(db, 'fern', NOW, WORK, f'home-{i}', 'rejected')
        personal.observe(db, 'fern', NOW, PRO, f'office-{i}', 'accepted')
    after = score()
    assert after['corrections_needed'] == 0 < before['corrections_needed']
    assert after['unwanted_normal'] == 0 < before['unwanted_normal']
    assert personal.decide(db, 'lake', NOW, WORK)['timing'] == 'normal'
    personal.observe(db, 'fern', NOW, WORK, 'change', 'corrected')
    assert personal.decide(db, 'fern', NOW, WORK)['timing'] == 'normal'
    examples = [
        ("Be more aggressive about saving me money, but don't bother me with anything under $25 "
         "unless there's a deadline.", dict(WORK, topic='price', cents=2000), 'quiet'),
        ("Don't interrupt me with routine work matters during family time.", WORK, 'defer'),
        ("When I'm travelling alone, prioritize convenience over hotel amenities.",
         dict(WORK, topic='travel', contexts=['solo', 'travel']), 'normal'),
        ('When travelling with family, prefer refundable reservations, two beds and breakfast included.',
         dict(WORK, topic='travel', contexts=['family', 'travel']), 'normal'),
    ]
    decisions = {}
    for text, item, timing in examples:
        draft = personal.propose(text)
        personal.confirm(db, 'fern', NOW, draft)
        result = personal.decide(db, 'fern', NOW, item)
        assert result['timing'] == timing
        assert personal.decide(db, 'fern', NOW, dict(item, deadline=True))['timing'] == 'normal'
        decisions[draft['rule']] = result
    assert decisions['family_travel']['priorities'][0] == 'refundable'
    assert decisions['solo_travel']['priorities'][0] == 'convenience'
    personal.manage(db, 'fern', NOW, {'op': 'undo'})
    assert not personal.decide(db, 'fern', NOW, examples[-1][1])['priorities']
    return dict(before=before, after=after, reviewed=decisions)


if __name__ == '__main__':
    with closing(sqlite3.connect(':memory:')) as connection:
        print(json.dumps(simulate(connection), sort_keys=True))
