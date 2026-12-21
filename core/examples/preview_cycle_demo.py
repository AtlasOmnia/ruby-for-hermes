"""Run from core: python -m examples.preview_cycle_demo (synthetic, offline)."""
from contextlib import closing
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import ZoneInfo

from ruby import community, personal, tick
from ruby.preview_cycle import Grant, Hotel, PreviewCycle, Record


def journey(root):
    start = datetime(2026, 11, 23, 9, tzinfo=ZoneInfo('America/New_York'))
    t = int(start.timestamp())
    profile = 'demo'
    grant = Grant(profile, 'fixture', 1, ('reservations',))
    (root / 'collectors.json').write_text(json.dumps({'schema':'ruby-collectors/v1',
        'firewall':dict(environment='synthetic', strict=True, sources={})}))
    dbpath = root / 'private.db'
    with closing(sqlite3.connect(dbpath)) as db:
        def manage(op, **args):
            return community.manage(db, profile, t, dict(op=op, **args))
        package = community.template('Watch travel')
        review = manage('preview', package=package)
        print('Travel Guardian requests:', review['permissions'])
        manage('install', package=package, review=review['review'])
        manage('enable', id=package['id'])
        personal.confirm(db, profile, t, personal.propose(
            'When traveling with family, prefer refundable reservations, two beds and breakfast included'))
        db.commit()
    for step in range(5):
        now = start + timedelta(minutes=30*step)
        stamp = int(now.timestamp())
        hotels = (Hotel('express', stamp, 15000, False, 1, False, 5, True),
                  Hotel('lodge', stamp, 18000, True, 2, True, 15, True))
        fact = dict(id='stay', topic='travel', observed=stamp, due=t+86400, cents=25000,
                    previous=None, verified=True, evidence=['travelled'] if step >= 3 else ['reserved','disruption'])
        row = Record(profile, grant.account, 1, fact, ('family','travel'), hotels)
        with closing(sqlite3.connect(dbpath)) as db:
            feed = PreviewCycle(db, profile, personal=True, community=True, clock=lambda:stamp,
                                grant=lambda:grant if step else None, snapshot=lambda g:[row])
            tick.run(now=now, practice_feed=feed)
            print(now.isoformat(), feed.health, json.dumps(feed.result, sort_keys=True))
            if step == 0:
                assert feed.health == 'refused'
            elif step == 1:
                assert feed.result['ready'][0]['alternatives'][0]['id'] == 'lodge'
            elif step == 3:
                assert feed.result['resolved'] == ['stay']
            else:
                assert feed.result == dict(ready=[], deferred=[], resolved=[])
            if step == 4:
                assert db.execute('SELECT status FROM responsibilities').fetchall() == [('handled',)]


def briefing_journey(root, out=print):
    """Opt-in: structured briefs shown as user-facing text, via a scripted local wire.

    Two topics: a community travel watch and Ruby's own refund record. Every
    tick is a real tick.run(); the selector is the stock openai-local Router
    whose loopback transport is replaced in-process (no socket is opened).
    Returns the scripted wire's raw request bodies for inspection.
    """
    from ruby import local_transport, router
    from ruby.preview_facts import Fact

    start = datetime(2026, 11, 23, 9, tzinfo=ZoneInfo('America/New_York'))
    zone = start.tzinfo
    t = int(start.timestamp())
    profile, day = 'demo', 86400
    grant = Grant(profile, 'fixture', 1, ('native', 'reservations', 'returns'))
    (root / 'collectors.json').write_text(json.dumps({'schema':'ruby-collectors/v1',
        'firewall':dict(environment='synthetic', strict=True, sources={})}))
    dbpath = root / 'private.db'
    with closing(sqlite3.connect(dbpath)) as db:
        package = community.template('Watch travel')
        review = community.manage(db, profile, t, dict(op='preview', package=package))
        community.manage(db, profile, t, dict(op='install', package=package, review=review['review']))
        community.manage(db, profile, t, dict(op='enable', id=package['id']))
        db.commit()
    trip = Record(profile, grant.account, 1, dict(
        id='stay', topic='travel', observed=t, due=t+day, cents=25000, previous=None, verified=True,
        evidence=['reserved', 'disruption']), ('family', 'travel'), facts=(
        Fact('checkin_date', t+day, 'reservations', t, 1),
        Fact('cutoff_date', t+day-6*3600, 'reservations', t, 1),
        Fact('nights', 2, 'reservations', t, 1),
        Fact('amount_due', 25000, 'reservations', t, 1, 'USD'),
        Fact('reservation_status', 'confirmed', 'reservations', t, 1),
        Fact('amount_due', 1, 'reservations', t-3*day, 1, 'USD')))          # outdated: left out
    kettle = Record(profile, grant.account, 1, None, ('professional',), native=dict(
        id='kettle', topic='refund', observed=t, due=t+5*day, cents=None, verified=True,
        routine=False, status='ready'), facts=(
        Fact('credit_pending', 4599, 'returns', t, 1, 'USD'),
        Fact('refund_status', 'requested', 'returns', t, 1),
        Fact('cutoff_date', t+9*day, 'returns', t, 1)))

    posts = []

    def wire(method, port, path, body, connect_timeout, total_timeout, **kw):
        assert not kw and port == 18080
        if method == 'GET':
            return 200, json.dumps({'object': 'list', 'data': [{'id': 'demo/local', 'object': 'model'}]}).encode()
        posts.append(bytes(body))
        shown = json.loads(json.loads(body)['messages'][-1]['content'])
        order = [f['ref'] for f in shown['facts'] if not f['critical']] + \
                [f['ref'] for f in shown['facts'] if f['critical']]
        reply = {'object': 'chat.completion', 'model': 'demo/local',
                 'usage': {'prompt_tokens': 9, 'completion_tokens': 3},
                 'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {
                     'role': 'assistant', 'content': json.dumps({'order': order})}}]}
        return 200, json.dumps(reply).encode()

    class Clock:
        t = 0.0
        def monotonic(self):
            return self.t
        def sleep(self, s):
            self.t += s
    clock = Clock()
    with patch.object(local_transport, 'request', wire):
        selector = router.Router({'client': 'openai-local', 'base_url': 'http://127.0.0.1:18080',
                                  'model': 'demo/local', 'poll_interval_s': 5},
                                 clock=clock.monotonic, sleep=clock.sleep)
        accept = ()
        for step in range(4):
            now = start + timedelta(minutes=30*(step+1))
            stamp = [int(now.timestamp())]
            with closing(sqlite3.connect(dbpath)) as db:
                feed = PreviewCycle(db, profile, personal=True, community=True, clock=lambda: stamp[0],
                                    grant=lambda: grant if step else None, snapshot=lambda g: [trip, kettle],
                                    receipts=True, accept=accept, briefing=selector)
                tick.run(now=now, practice_feed=feed)
                out(f'--- {now.isoformat()} tick: {feed.health}')
                text = feed.display(zone)
                out(text)
                if step == 0:
                    assert feed.health == 'refused' and text.endswith('nothing to show right now.')
                elif step == 1:
                    assert len(feed.result['pending']) == 2 and not posts and 'waiting' in text
                    accept = tuple(feed.result['pending'])
                elif step == 2:
                    assert 'Trip' in text and 'Refund follow-up' in text and len(posts) == 2
                    stamp[0] += 1       # one second later the tick's result is stale
                    later = feed.display(zone)
                    out('--- one second later:')
                    out(later)
                    assert later.endswith('nothing to show right now.')
                else:
                    assert not feed.result['ready'] and text.endswith('nothing to show right now.')
    out(f'Local selector calls: {len(posts)} (topic and fact kinds only; no values or identifiers).')
    return posts


def main(argv):
    if argv not in ([], ['--briefing']):
        raise SystemExit('usage: python -m examples.preview_cycle_demo [--briefing]')
    with TemporaryDirectory() as temp:
        path = Path(temp).resolve()
        with patch.dict(os.environ, dict(HOME=str(path), HERMES_HOME=str(path / 'home'),
                                         RUBY_DATA=str(path), RUBY_MODE='shadow'), clear=True):
            (briefing_journey if argv else journey)(path)
    assert not path.exists()
    print('Disposable workspace removed.')


if __name__ == '__main__':
    import sys
    main(sys.argv[1:])
