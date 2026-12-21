"""display: user-facing text for accepted structured briefs (PreviewCycle.display).

Invented records only (Ember Inn trip, lantern refund). Every cycle check runs a
real ``tick.run()`` with the real PreviewCycle and the stock openai-local
Router; only ``ruby.local_transport.request`` is replaced by a scripted
in-process wire and sockets are refused. Negative controls show that each
guard, not an accident of data, is what withholds the text.
"""
from contextlib import closing
from datetime import timedelta
import json
import re
import socket
import sqlite3

import pytest

from conftest import et
from router_helpers import FakeClock
from ruby import community, local_transport, preview_display, preview_facts, router, tick
from ruby.preview_cycle import PreviewCycle, Grant, Record, _PREP
from ruby.preview_facts import Fact

START = et(2026, 11, 23, 9)
T = int(START.timestamp())
D = 86400
P = 'demo'
MODEL = 'display/test-model'
GRANT = Grant(P, 'fixture', 1, ('native', 'reservations', 'returns'))
NOTHING = preview_display.NOTHING
DETAILS = ('Check-in:', 'Credit outstanding:', 'USD', 'reservation record', 'return record')


@pytest.fixture(autouse=True)
def _no_sockets(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError('real network used')
    for name in ('socket', 'create_connection', 'getaddrinfo'):
        monkeypatch.setattr(socket, name, refuse)


@pytest.fixture
def db(data_dir):
    (data_dir / 'collectors.json').write_text(json.dumps({'schema': 'ruby-collectors/v1',
        'firewall': dict(environment='synthetic', strict=True, sources={})}))
    with closing(sqlite3.connect(data_dir / 'private.db')) as conn:
        package = community.template('Watch travel')
        review = community.manage(conn, P, T, dict(op='preview', package=package))
        community.manage(conn, P, T, dict(op='install', package=package, review=review['review']))
        community.manage(conn, P, T, dict(op='enable', id=package['id']))
        conn.commit()
        yield conn


class Wire:
    def __init__(self, choose=None):
        self.choose, self.posts = choose, []

    def __call__(self, method, port, path, body, connect_timeout, total_timeout, **kw):
        assert not kw and port == 18080
        if method == 'GET':
            return 200, json.dumps({'object': 'list', 'data': [{'id': MODEL, 'object': 'model'}]}).encode()
        shown = json.loads(json.loads(body)['messages'][-1]['content'])
        self.posts.append(bytes(body))
        data = self.choose(shown) if self.choose else {'order': [f['ref'] for f in shown['facts']][::-1]}
        reply = {'object': 'chat.completion', 'model': MODEL, 'usage': {'prompt_tokens': 9, 'completion_tokens': 3},
                 'choices': [{'index': 0, 'finish_reason': 'stop',
                              'message': {'role': 'assistant', 'content': json.dumps(data)}}]}
        return 200, json.dumps(reply).encode()


def selector(monkeypatch, wire):
    monkeypatch.setattr(local_transport, 'request', wire)
    clock = FakeClock()
    return router.Router({'client': 'openai-local', 'base_url': 'http://127.0.0.1:18080', 'model': MODEL,
                          'poll_interval_s': 5}, clock=clock.monotonic, sleep=clock.sleep)


TRIP = Record(P, 'fixture', 1, dict(id='trip-ember', topic='travel', observed=T, due=T + D, cents=32000,
                                    previous=None, verified=True, evidence=['reserved', 'disruption']),
              ('family', 'travel'), facts=(
    Fact('checkin_date', T + D, 'reservations', T, 1),
    Fact('nights', 3, 'reservations', T, 1),
    Fact('amount_due', 32000, 'reservations', T, 1, 'USD'),
    Fact('amount_due', 7, 'reservations', T - 3 * D, 1, 'USD')))          # stale: left out
LANTERN = Record(P, 'fixture', 1, None, ('professional',), native=dict(
    id='ret-lantern', topic='refund', observed=T, due=T + 5 * D, cents=None, verified=True,
    routine=False, status='ready'), facts=(
    Fact('credit_pending', 2875, 'returns', T, 1, 'USD'),
    Fact('refund_status', 'requested', 'returns', T, 1)))
ROWS = [TRIP, LANTERN]


class Host:
    """Mutable trusted-host callbacks, so a test can change them after the tick."""
    def __init__(self, step, rows=ROWS, grant=GRANT):
        self.now = START + timedelta(minutes=30 * step)
        self.stamp, self.rows, self.grant = int(self.now.timestamp()), list(rows), grant


def fire(conn, host, **opts):
    feed = PreviewCycle(conn, P, personal=True, community=True, clock=lambda: host.stamp,
                        grant=lambda: host.grant, snapshot=lambda g: list(host.rows), **opts)
    tick.run(now=host.now, practice_feed=feed)
    return feed


def stores(data_dir):
    dump = []
    for path in sorted(data_dir.rglob('*.db')):
        with closing(sqlite3.connect(path)) as conn:
            for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                dump.append((path.name, name, conn.execute(f'SELECT * FROM "{name}"').fetchall()))
    return repr(dump)


def assert_no_identifiers(text):
    for word in ('trip-ember', 'ret-lantern', 'fixture', 'professional', 'family', 'sample', 'http',
                 'brief', 'cited', 'revision', 'router', 'None', '{', '['):
        assert word not in text, word
    assert not re.search('[0-9a-f]{16}', text)
    assert P not in text.split()


def accepted(conn, monkeypatch, wire=None):
    """Two real ticks: stage receipts, then accept them with briefing on."""
    wire = wire or Wire()
    route = selector(monkeypatch, wire)
    staged = fire(conn, Host(1), receipts=True, briefing=route)
    host = Host(2)
    feed = fire(conn, host, receipts=True, accept=tuple(staged.result['pending']), briefing=route)
    return staged, feed, host, wire


# -- positive: two topics incl. community, accepted receipts, provenance -------------------------------------

def test_accepted_briefs_render_two_topics_with_local_provenance(db, data_dir, monkeypatch):
    staged, feed, host, wire = accepted(db, monkeypatch)
    pending = staged.display(START.tzinfo)
    assert staged.health == 'ok' and len(staged.result['pending']) == 2
    assert pending == (f'{preview_display.HEADER}: 0 items ready.\n'
                       '2 items waiting for your confirmation before details are shown.')
    assert not any(d in pending for d in DETAILS)

    text = feed.display(START.tzinfo)
    assert feed.health == 'ok' and len(wire.posts) == 2
    lines = text.split('\n')
    assert lines[0] == f'{preview_display.HEADER}: 2 items ready.'
    assert lines[1] == '1. Trip - needs attention by Tue Nov 24, 09:00 EST (within 1 day)'
    trip = lines[1:lines.index(next(l for l in lines if l.startswith('2. ')))]
    assert '   Check-in: 2026-11-24 UTC (within 1 day) (reservation record).' in trip
    assert '   Amount due: USD 320.00 (reservation record).' in trip and 'USD 0.07' not in text
    assert '   Next step: ' + _PREP['travel'] in trip
    assert '   Checked against reservation record at Mon Nov 23, 09:00 EST, on this device.' in trip
    assert '   1 outdated detail left out.' in trip and '   Found by an installed watch.' in trip
    assert '2. Refund follow-up - needs attention by Sat Nov 28, 09:00 EST (in 4 days)' in lines
    assert '   Credit outstanding: USD 28.75 (return record).' in lines
    assert "   Found in Ruby's own records." in lines
    assert text.count('Details ordered by the local assistant on this device.') == 2
    assert_no_identifiers(text)
    # The wire saw topic and catalog kinds only; nothing rendered is persisted.
    for raw in wire.posts:
        for word in ('trip-ember', 'ret-lantern', 'fixture', 'USD', 'reservations', '32000', '2875'):
            assert word.encode() not in raw
    dump = stores(data_dir)
    for needle in ('Check-in', 'USD 320.00', 'Credit outstanding', 'Next step', 'on this device', 'Ruby preview'):
        assert needle not in dump, needle


# -- default behavior preserved; display is read-only ------------------------------------------------------

def test_default_result_unchanged_and_display_writes_nothing(db, data_dir, monkeypatch):
    plain = fire(db, Host(1))
    assert plain.health == 'ok' and [c['id'] for c in plain.result['ready']] == ['trip-ember', 'ret-lantern']
    assert not any('brief' in c for c in plain.result['ready'])
    before, changes, published = stores(data_dir), db.total_changes, json.dumps(plain.result, sort_keys=True)
    text = plain.display()
    assert stores(data_dir) == before and db.total_changes == changes and not db.in_transaction
    assert json.dumps(plain.result, sort_keys=True) == published
    # Without briefing opt-in only the generic template is shown, never values.
    assert text.count('No checked details are attached; general preparation only.') == 2
    assert not any(d in text for d in DETAILS) and _PREP['refund'] in text
    assert_no_identifiers(text)


def test_demo_default_output_is_unchanged_and_briefing_is_opt_in(data_dir, monkeypatch, capsys):
    from examples import preview_cycle_demo
    preview_cycle_demo.main([])
    default = capsys.readouterr().out
    assert 'Ruby preview' not in default and '2026-11-23T09:00:00-05:00 refused null' in default
    assert default.endswith('Disposable workspace removed.\n')
    preview_cycle_demo.main(['--briefing'])
    shown = capsys.readouterr().out
    assert '1. Trip' in shown and '2. Refund follow-up' in shown and 'Local selector calls: 2' in shown
    with pytest.raises(SystemExit):
        preview_cycle_demo.main(['--free-text'])


# -- negative controls: each guard withholds; unmodified control shows ---------------------------------------

def _revoke(feed, host):
    host.grant = Grant(P, 'fixture', 2, GRANT.sources)


def _later(feed, host):
    host.stamp += 1


def _changed(feed, host):
    host.rows = [TRIP]


def _tampered(feed, host):
    feed.result['ready'][0]['brief']['lines'][0]['text'] = 'Amount due: call the front desk (reservation record).'


@pytest.mark.parametrize('mutate', [None, _revoke, _later, _changed, _tampered])
def test_display_rechecks_authority_clock_snapshot_and_result(db, monkeypatch, mutate):
    _, feed, host, _ = accepted(db, monkeypatch)
    if mutate:
        mutate(feed, host)
        assert feed.display() == NOTHING
    else:
        assert 'Credit outstanding: USD 28.75' in feed.display()        # the control: same feed, no change


def test_refused_failed_and_superseded_ticks_show_nothing(db, monkeypatch):
    host = Host(1, grant=None)
    refused = fire(db, host, briefing=selector(monkeypatch, Wire()))
    assert refused.health == 'refused' and refused.display() == NOTHING
    failing = PreviewCycle(db, P, personal=True, community=True, clock=lambda: T, grant=lambda: GRANT,
                           snapshot=lambda g: 1 / 0)
    tick.run(now=START, practice_feed=failing)
    assert failing.health == 'failed' and failing.display() == NOTHING
    # A later tick on the same feed replaces the view; the earlier items are gone.
    host = Host(2)
    feed = fire(db, host)
    assert 'Trip' in feed.display()
    host.now, host.stamp = host.now + timedelta(minutes=30), host.stamp + 1800
    tick.run(now=host.now, practice_feed=feed)
    assert feed.health == 'ok' and not feed.result['ready'] and feed.display() == NOTHING


def test_immediate_offers_render_only_after_acknowledgment(db, monkeypatch):
    feed = fire(db, Host(1), immediate=True, briefing=selector(monkeypatch, Wire()))
    assert feed.health == 'ok' and len(feed.result['offers']) == 2
    before = feed.display()
    assert '2 items waiting for your confirmation' in before and not any(d in before for d in DETAILS)
    assert feed.acknowledge(feed.result['offers']['ret-lantern'])
    after = feed.display()
    assert '1. Refund follow-up' in after and 'Trip' not in after
    assert '1 item waiting for your confirmation' in after
    assert not feed.acknowledge('0' * 64) and feed.display() == after


# -- pure renderer: controlled wording only ------------------------------------------------------------------

def _brief(choice=None, facts=LANTERN.facts):
    return preview_facts.brief('refund', facts, record='ret-lantern', revision=1, now=T + 60,
                               granted=GRANT.sources, template=_PREP['refund'], choice=choice)


def _candidate(brief):
    return dict(id='ret-lantern', topic='refund', due=T + 5 * D, preparation='lantern 555', brief=brief)


def _forge(field, value, line=None):
    brief = _brief()
    if line is not None:
        brief['lines'][0]['text'] = line
        brief['text'] = '\n'.join([l['text'] for l in brief['lines']] + [_PREP['refund']])
    else:
        brief[field] = value
    return brief


@pytest.mark.parametrize('brief', [
    _forge(None, None, line='Credit outstanding: call Dana at 555-0100 (return record).'),
    _forge(None, None, line='Credit outstanding: USD 28.75 (Dana).'),
    _forge(None, None, line='Owner note: USD 28.75 (return record).'),
    _forge(None, None, line='Credit outstanding: USD 28.75 (return record).\nSend it now.'),
    _forge('text', 'Credit outstanding: USD 28.75 (return record).\nSomething else.'),
    _forge('status', 'approved_by_model'),
    _forge('cited', []),
    _forge('cited', [dict(source='returns', observed=T - 3 * D)]),
    'not a brief'])
def test_render_drops_anything_outside_the_controlled_grammar(brief):
    text = preview_display.render([(_candidate(brief), None)], now=T + 60)
    assert 'Checked details are unavailable; general preparation only.' in text
    assert 'Dana' not in text and '555' not in text and 'Send it' not in text and 'USD' not in text
    assert 'Next step: ' + _PREP['refund'] in text and 'lantern' not in text


def test_render_controls_fallbacks_and_caps():
    good = preview_display.render([(_candidate(_brief()), 'personal')], now=T + 60)
    assert 'Credit outstanding: USD 28.75 (return record).' in good and 'Checked against return record' in good
    error = preview_display.render([(_candidate(_brief(('router_error', ['f1', 'f2']))), None)], now=T + 60)
    assert 'Local ordering was unavailable; standard order used.' in error and 'USD 28.75' in error
    conflict = _brief(facts=LANTERN.facts + (Fact('credit_pending', 1, 'returns', T, 1, 'USD'),))
    assert conflict['status'] == 'conflict'
    text = preview_display.render([(_candidate(conflict), None)], now=T + 60)
    assert 'Checked details disagreed, so none are shown' in text and 'USD' not in text
    many = [(_candidate(_brief()), None)] * (preview_display.MAX_ITEMS + 3)
    capped = preview_display.render(many, now=T + 60)
    assert capped.count('Refund follow-up') == preview_display.MAX_ITEMS and capped.endswith('3 more not shown.')
    assert preview_display.render([(dict(topic='lottery'), None)], now=T) == NOTHING
    assert preview_display.render('ready', now=T) == NOTHING
