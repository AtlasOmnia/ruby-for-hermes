"""Offline walkthrough. No job, model, network, real source or notification."""
import sqlite3

from ruby import community


def main():
    db = sqlite3.connect(':memory:')
    now = 1700000000

    def act(op, **values):
        return community.manage(db, 'demo', now, dict(op=op, **values))

    with db:
        db.execute('BEGIN IMMEDIATE')
        for p in act('state')['catalog']:
            key = p['id']
            preview = act('preview', package=p)
            cfg = {'days': 5, 'min_cents': 0}
            sim = act('simulate', package=p, config=cfg)
            print(key, 'review:', ', '.join(preview['permissions']), '| external actions: none')
            act('install', package=p, review=preview['review'])
            act('configure', id=key, config=cfg)
            act('enable', id=key)
            f, = sim['facts']
            f['id'] = 'fiction-' + p['topic']
            assert not community.scan(db, 'demo', now, [f], [])
            # Each iteration has only its own package enabled.
            ready, = community.scan(db, 'demo', now, [f], sim['grants'])
            assert ready == dict(sim['findings'][0], id=f['id'])
            print('  no grants: held | ready:', ', '.join(ready['evidence']), '| cents:', ready['cents'])
            now += 1
            f.update(observed=now, evidence=[p['complete']])
            closed, = community.scan(db, 'demo', now, [f], sim['grants'])
            assert closed['status'] == 'resolved'
            print('  verified closure:', closed['evidence'][0])
            act('disable', id=key)
        try:
            act('preview', package=dict(p, approval='automatic'))
        except ValueError as error:
            print('Unsafe package refused:', error)
        else:
            raise AssertionError('unsafe package accepted')
        assert not any(e['enabled'] for e in act('state')['installed'])
    db.close()


if __name__ == '__main__':
    main()
