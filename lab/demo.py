"""Synthetic CLI only. No real source, owner, model, tool, or day preview connection."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile

import curiosity
import execution as ex
import strategy

T = 1_800_000_000
ON = dict(curiosity_opt_in=True, paused=False, god_mode=False)


def fixture(name):
    if name not in ('finance', 'language', 'interest'):
        raise ValueError('unknown fixture')
    return strategy.loads(Path(__file__).with_name(name + '.json').read_text(encoding='utf8'))


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def review_v1(conn, goal, reviewed_digest, record_id, expected_revision, now):
    """Only the trusted mock host supplies scope/current goal. None means unavailable."""
    if type(now) is not int or type(expected_revision) is not int or type(record_id) is not str:
        return None
    conn.execute('BEGIN')
    try:
        controls = dict(conn.execute('SELECT name,value FROM controls'))
        if controls['hold'] or controls['stop'] or now < controls['last_seen']:
            return None
        p = ex.view(conn, record_id).get('plan')
        if not p or p['state'] != 'prepared' or p['revision'] != expected_revision:
            return None
        if p['deadline'] <= now or p['strategy_digest'] != reviewed_digest:
            return None
        if (goal['owner'] != p['owner'] or goal['id'] != p['goal']['id'] or
                goal['revision'] != p['goal']['revision'] or type(goal['revision']) is not int or
                goal['accepted'] is not True or goal['origin'] != 'synthetic' or
                goal['lane'] != 'personal' or goal['status'] != 'active'):
            return None
        started = conn.execute('SELECT started_gen FROM plans WHERE id=?', (record_id,)).fetchone()[0]
        if started != controls['stop_gen']:
            return None
        b = p['brief']
        return dict(schema='ruby3.review/1', id=record_id, revision=p['revision'], kind='deliverable',
                    subject=goal['id'], lane='personal', as_of=stamp(p['last_finished']),
                    not_after=stamp(p['deadline']), basis=[dict(ref=goal['id'], revision=goal['revision'])],
                    body=dict(assignment=record_id, artifact='a_' + str(b['attempt']),
                              summary=f"{len(b['order'])} of {len(b['options'])} options fit the supplied limit.",
                              limit='One constraint compared; missing values are excluded, not zero.'))
    finally:
        conn.rollback()


def require(ok):
    if not ok:
        raise RuntimeError('Unexpected fictional state transition')


def journey(root, name):
    world = fixture(name)
    goal = world['goal']
    d = strategy.draft(goal, world['proposal'])
    # Simulate two separate owner decisions. Neither originates in a proposal.
    reviewed = d['digest']
    chosen = strategy.select(goal, d, reviewed)
    require(not chosen['started'])
    stages = [chosen['state']]
    binding = dict(world['assignment'], owner=chosen['owner'], goal_id=chosen['goal'],
                   goal_revision=chosen['goal_revision'], strategy_digest=reviewed)
    pid, owner = binding['plan_id'], chosen['owner']
    path = root / (name + '.sqlite')
    with closing(ex.open_db(path)) as conn:
        require(ex.sync_goal(conn, owner, goal['id'], goal['revision'], goal['status'], T)['ok'])
        stages.append(ex.propose(conn, binding, T)['plan']['state'])
        require(ex.run_step(conn, 'before_start', lambda: T)['outcome'] == 'idle')
        stages.append(ex.start(conn, pid, owner, 1, True, T+1)['plan']['state'])
        require(ex.run_step(conn, 'first', lambda: T+2)['outcome'] == 'done')
        waiting = ex.view(conn, pid)['plan']
        stages.append(waiting['state'])
    with closing(ex.open_db(path)) as conn:
        require(ex.run_step(conn, 'reopened', lambda: T+3)['outcome'] == 'idle')
        require(ex.view(conn, pid)['plan']['worksheet'] == waiting['worksheet'])
        answer = ex.answer(conn, pid, owner, 1, binding['need']['name'], world['answer'], T+4)
        stages.append(answer['plan']['state'])
        require(ex.run_step(conn, 'second', lambda: T+5)['outcome'] == 'done')
        p = ex.view(conn, pid)['plan']
        stages.append(p['state'])
        require(p['state'] == 'prepared' and p['charged'] == 2)
        projection = review_v1(conn, goal, reviewed, pid, 1, T+6)
        require(projection is not None)
        for g, rev, t in [(dict(goal, owner='other'), 1, T+6), (goal, 2, T+6),
                          (dict(goal, status='deleted'), 1, T+6), (goal, 1, binding['deadline'])]:
            require(review_v1(conn, g, reviewed, pid, rev, t) is None)
        return dict(goal=goal['outcome'], stages=stages, alternatives=d['alternatives'],
                    ready=d['ready_now'], worksheet=p['worksheet'], brief=p['brief'],
                    projection=projection, charged=p['charged'], goal_completed=p['goal_completed'],
                    limits_checked=True)


def discover(root):
    world = fixture('interest')
    now = '2027-02-03T10:00:00Z'
    turns, h, facts = world['turns'], world['hints'], world['facts']
    hints = json.dumps(h)
    owner = turns[0]['owner']
    with closing(curiosity.Notebook(root/'negative.sqlite',owner)) as nb:
        negative = nb.notice([dict(turns[0],authorship='forwarded')],hints,facts,ON,now)
        require(not negative['proposals'])
    path = root/'notebook.sqlite'
    with closing(curiosity.Notebook(path,owner)) as nb:
        proposal, = nb.notice(turns,hints,facts,ON,now)['proposals']
        q = proposal['question']
        result = nb.investigate(q,facts,ON,now)
        require(result['status'] == 'answered')
    with closing(curiosity.Notebook(path,owner)) as nb:
        note, = nb.view(now)
        require(note['findings'] == result['note']['findings'])
        nb.withdraw(q)
        require(not nb.view(now) and nb.activity(q,now) is None)
        return dict(question=proposal['text'], findings=note['findings'],
                    forwarded=negative['proposals'], after_withdrawal=nb.view(now))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='ruby3-') as folder:
        root = Path(folder)
        results = {k: journey(root,k) for k in ('finance','language')}
        results['interest'] = discover(root)
    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
        return
    print('Ruby  /  offline fictional replay • scripted proposals, no AI calls')
    for key in ('finance','language'):
        report = results[key]
        print('\n'+report['goal'])
        for alt in report['alternatives']:
            print('  •',alt['title']+':',alt['tradeoff'])
        print('  Saved:',report['worksheet']['title'],'| Reopened:',report['worksheet']['question']['prompt'])
        b = report['brief']
        print('  Answer:',b['available']['value'],b['available']['unit'])
        for option in b['options']:
            print('  ', 'Fits:' if option['feasible'] else 'Outside limit:',option['label'])
        for line in b['limits']:
            print('  ',line)
        print('  Brief ready for review. Goal remains open.')
    print('\nUnassigned investigation:', results['interest']['question'])
    for item in results['interest']['findings']:
        print(' ',item['claim'],item['limit'])
    print('  Forwarded variant: no proposal. After withdrawal: no active note.')


if __name__ == '__main__':
    main()
