"""R9 review guards for PreviewCycle(briefing=router): selector outside the writer.

Fictional records only. The selector is the real ``router.Router`` openai-local
client; only ``ruby.local_transport.request`` is replaced by a scripted
in-process loopback stand-in (sockets are refused). Every cycle check runs a
real ``tick.run()``. Scripted answers exercise the ordering contract, not
model judgment.
"""
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
import json
import socket
import sqlite3

import pytest

from conftest import et
from router_helpers import FakeClock
from ruby import local_transport, preview_facts, router, tick
from ruby.preview_cycle import PreviewCycle, Grant, Record, _PREP
from ruby.preview_facts import Fact

START = et(2026, 11, 23, 9)
T = int(START.timestamp())
D = 86400
P = 'demo'
MODEL = 'daily/test-model'
SOURCES = ('native', 'billing', 'reservations', 'returns', 'calendar')
G = Grant(P, 'fixture', 1, SOURCES)


def native(uid, topic, *, facts=(), due=T + 5 * D):
    return Record(P, G.account, 1, None, ('professional',), facts=tuple(facts), native=dict(
        id=uid, topic=topic, observed=T, due=due, cents=None, verified=True, routine=False,
        status='ready'))


def fact(kind, value, source, *, unit=None, observed=T, revision=1):
    return Fact(kind, value, source, observed, revision, unit)


SUB = native('zq-sub', 'subscription', facts=[
    fact('renewal_amount', 12900, 'billing', unit='USD'),
    fact('prior_amount', 9900, 'billing', unit='USD'),
    fact('renewal_date', T + 3 * D, 'billing')])
TRIP = native('zq-trip', 'travel', facts=[
    fact('checkin_date', T + 4 * D, 'reservations'),
    fact('cutoff_date', T + 2 * D, 'reservations'),
    fact('nights', 2, 'reservations'),
    fact('amount_due', 41000, 'reservations', unit='USD')])
MEET = native('sync', 'meeting', facts=[fact('attendees', 6, 'calendar'),
                                        fact('open_items', 3, 'calendar')])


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
    with closing(sqlite3.connect(data_dir / 'private.db')) as private:
        yield private


class Loopback:
    """Scripted stand-in for ``local_transport.request`` (raw-bytes loopback contract)."""
    def __init__(self, choose=None, during=None, fail=None):
        self.choose, self.during, self.fail, self.posts = choose, during, fail, []

    def __call__(self, method, port, path, body, connect_timeout, total_timeout, **kw):
        assert not kw and port == 18080
        if method == 'GET':
            return 200, json.dumps({'object': 'list', 'data': [{'id': MODEL, 'object': 'model'}]}).encode()
        messages = json.loads(body)['messages']
        shown = json.loads(messages[-1]['content'])
        self.posts.append(dict(shown=shown, probe=self.during() if self.during else None))
        if self.fail:
            raise self.fail
        refs = [f['ref'] for f in shown['facts']]
        data = self.choose(refs) if self.choose else {'order': list(reversed(refs))}
        reply = {'object': 'chat.completion', 'model': MODEL, 'usage': {'prompt_tokens': 9, 'completion_tokens': 3},
                 'choices': [{'index': 0, 'finish_reason': 'stop',
                              'message': {'role': 'assistant', 'content': json.dumps(data)}}]}
        return 200, json.dumps(reply).encode()


def selector(monkeypatch, wire):
    monkeypatch.setattr(local_transport, 'request', wire)
    clock = FakeClock()
    return router.Router({'client': 'openai-local', 'base_url': 'http://127.0.0.1:18080', 'model': MODEL,
                          'poll_interval_s': 5}, clock=clock.monotonic, sleep=clock.sleep)


def fire(db, rows, *, step=0, grant=G, snapshot=None, **opts):
    now = START + timedelta(minutes=30 * step)
    feed = PreviewCycle(db, P, personal=True, community=False, clock=lambda: int(now.timestamp()),
                        grant=grant if callable(grant) else lambda: grant,
                        snapshot=snapshot or (lambda g: list(rows)), **opts)
    tick.run(now=now, practice_feed=feed)
    return feed


def ready(feed):
    assert feed.health == 'ok', feed.health
    return {c['id']: c for c in feed.result['ready']}


def committed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='preview_watch'").fetchone() is not None


def lock_probe(data_dir, db):
    """True when a second writer can take the private store while the selector runs."""
    with closing(sqlite3.connect(data_dir / 'private.db', timeout=0)) as other:
        try:
            other.execute('BEGIN IMMEDIATE')
            other.execute('ROLLBACK')
            free = True
        except sqlite3.OperationalError:
            free = False
    return dict(free=free, in_txn=db.in_transaction)


def test_selector_runs_with_private_writer_released(db, data_dir, monkeypatch):
    wire = Loopback(during=lambda: lock_probe(data_dir, db))
    found = ready(fire(db, [SUB, TRIP, MEET], briefing=selector(monkeypatch, wire)))
    assert [p['probe'] for p in wire.posts] == [dict(free=True, in_txn=False)] * 3
    assert {c['brief']['ordered_by'] for c in found.values()} == {'router'} and committed(db)
    # Shown shape unchanged: only topic and local refs with catalog kind and critical flag.
    for post in wire.posts:
        assert post['shown'].keys() == {'topic', 'facts'}
        assert all(f.keys() == {'ref', 'kind', 'critical'} for f in post['shown']['facts'])


def test_snapshot_change_during_selection_stops_further_calls(db, monkeypatch):
    rows = [SUB, TRIP, MEET]
    state = {'rows': list(rows)}

    def during():
        state['rows'] = [replace(SUB, revision=2)] + rows[1:]
    wire = Loopback(during=during)
    feed = fire(db, rows, snapshot=lambda g: list(state['rows']), briefing=selector(monkeypatch, wire))
    assert feed.health == 'refused' and feed.result is None and not committed(db)
    assert len(wire.posts) == 1  # revalidated after the first answer, before any other disclosure


def test_grant_revoked_during_selection_publishes_nothing(db, monkeypatch):
    state = {'grant': G}
    wire = Loopback(during=lambda: state.update(grant=replace(G, epoch=2)))
    feed = fire(db, [SUB, TRIP], grant=lambda: state['grant'], briefing=selector(monkeypatch, wire))
    assert feed.health == 'refused' and feed.result is None and not committed(db)
    assert len(wire.posts) == 1


def test_private_store_change_during_selection_is_caught_by_final_transaction(db, data_dir, monkeypatch):
    def during():
        with closing(sqlite3.connect(data_dir / 'private.db', timeout=0)) as other:
            other.execute('CREATE TABLE IF NOT EXISTS preview_owner(profile TEXT PRIMARY KEY, secret BLOB,'
                          ' epoch INTEGER, stamp INTEGER, authority TEXT)')
            other.execute('INSERT INTO preview_owner VALUES(?,?,?,?,?)', (P, b'x' * 32, 9, T, 'other'))
            other.commit()
        return 'wrote'
    wire = Loopback(during=during)
    feed = fire(db, [SUB], briefing=selector(monkeypatch, wire))
    assert [p['probe'] for p in wire.posts] == ['wrote']
    assert feed.health == 'refused' and feed.result is None and not committed(db)


@pytest.mark.parametrize('make', ['duck', 'llama', 'custom_transport'])
def test_only_the_local_loopback_selector_is_accepted(make, monkeypatch):
    clock = FakeClock()

    class Duck:
        def complete(self, *a, **k):
            pytest.fail('called')
    options = dict(
        duck=lambda: Duck(),
        llama=lambda: router.Router({'base_url': 'http://127.0.0.1:18080', 'model': MODEL},
                                    transport=lambda *a, **k: pytest.fail('called'),
                                    clock=clock.monotonic, sleep=clock.sleep),
        custom_transport=lambda: router.Router(
            {'client': 'openai-local', 'base_url': 'http://127.0.0.1:18080', 'model': MODEL},
            local_transport=lambda *a, **k: pytest.fail('called'), clock=clock.monotonic, sleep=clock.sleep))
    with pytest.raises(ValueError):
        PreviewCycle(sqlite3.connect(':memory:'), P, personal=True, briefing=options[make]())


@pytest.mark.parametrize('mutate', [
    lambda r: r.cfg.update(base_url='http://10.0.0.5:18080'),
    lambda r: setattr(r, 'local_transport', lambda *a, **k: (200, b'')),
    lambda r: setattr(r, 'chain', [('other', r)])])
def test_route_changed_after_construction_fails_closed_without_a_call(db, monkeypatch, mutate):
    wire = Loopback()
    route = selector(monkeypatch, wire)
    feed = PreviewCycle(db, P, personal=True, clock=lambda: T, grant=lambda: G,
                        snapshot=lambda g: [SUB], briefing=route)
    mutate(route)
    tick.run(now=START, practice_feed=feed)
    assert feed.health == 'refused' and feed.result is None and not wire.posts and not committed(db)


def test_instance_override_of_complete_is_never_called(db, monkeypatch):
    wire = Loopback()
    route = selector(monkeypatch, wire)
    route.complete = lambda *a, **k: pytest.fail('instance override reached')
    sub = ready(fire(db, [SUB], briefing=route))['zq-sub']['brief']
    assert len(wire.posts) == 1 and sub['ordered_by'] == 'router'


def test_critical_only_is_distinct_from_no_selection(db, monkeypatch):
    wire = Loopback(choose=lambda refs: {'order': []})
    found = ready(fire(db, [SUB, MEET], briefing=selector(monkeypatch, wire)))
    sub, meet = found['zq-sub']['brief'], found['sync']['brief']
    assert sub['status'] == 'critical_only' and sub['ordered_by'] == 'router' and not sub['fallback']
    assert sub['lines'] and 'Prior bill' not in sub['text']
    assert meet['status'] == 'none_selected' and meet['fallback'] and meet['text'] == _PREP['meeting']


def test_stale_detail_separates_revision_and_age(db, monkeypatch):
    row = native('zq-sub', 'subscription', facts=[
        fact('renewal_amount', 12900, 'billing', unit='USD'),
        fact('cutoff_date', T + 2 * D, 'billing', revision=0),               # older revision
        fact('prior_amount', 9900, 'billing', unit='USD', observed=T - 2 * D),  # too old
        fact('renewal_date', T + D, 'billing', observed=T + 60)])             # observed after now
    brief = ready(fire(db, [row], briefing=selector(monkeypatch, Loopback())))['zq-sub']['brief']
    assert brief['excluded'] == {'stale': 3}
    assert brief['stale_detail'] == {'revision': 1, 'age': 2}
    other = replace(SUB, native=dict(SUB.native, id='zq-sub2'))
    fresh = ready(fire(db, [other], step=1, briefing=selector(monkeypatch, Loopback())))['zq-sub2']['brief']
    assert 'stale_detail' not in fresh and 'stale' not in fresh['excluded']


def test_selector_failure_keeps_catalog_order_and_publishes(db, monkeypatch):
    wire = Loopback(fail=ConnectionRefusedError())
    sub = ready(fire(db, [SUB], briefing=selector(monkeypatch, wire)))['zq-sub']['brief']
    assert sub['status'] == 'router_error' and sub['ordered_by'] == 'catalog' and sub['lines']


@pytest.mark.parametrize('data', [{'order': ['f1', 'f1']}, {'order': ['f9']}, {'order': 'f1'},
                                  {'order': ['f1'], 'extra': 1}, ['f1'], None, {'order': [1]}])
def test_malformed_selector_answer_is_distinct_from_error(db, monkeypatch, data):
    wire = Loopback(choose=lambda refs: data)
    sub = ready(fire(db, [SUB], briefing=selector(monkeypatch, wire)))['zq-sub']['brief']
    assert len(wire.posts) == 1
    assert sub['status'] == 'router_malformed' and sub['ordered_by'] == 'catalog'
    assert 'Renewal charge: USD 129.00' in sub['text']


def test_default_path_never_consults_and_brief_adds_only_a_field(db, data_dir, monkeypatch):
    wire = Loopback()
    route = selector(monkeypatch, wire)
    with closing(sqlite3.connect(data_dir / 'other.db')) as other:
        plain = fire(other, [SUB, TRIP])
    assert not wire.posts and not any('brief' in c for c in plain.result['ready'])
    briefed = fire(db, [SUB, TRIP], step=1, briefing=route)
    stripped = [{k: v for k, v in c.items() if k != 'brief'} for c in ready(briefed).values()]
    assert json.dumps(stripped, sort_keys=True) == json.dumps(plain.result['ready'], sort_keys=True)


def test_immediate_sink_with_briefing_still_acknowledges(db, monkeypatch):
    feed = fire(db, [SUB], immediate=True, briefing=selector(monkeypatch, Loopback()))
    assert feed.result['ready'][0]['brief']['status'] == 'selected'
    token, = feed.result['offers'].values()
    assert feed.acknowledge(token) is True


@pytest.mark.parametrize('args', [
    dict(topic={'x': 1}), dict(topic=None), dict(topic=['refund']), dict(facts=[]),
    dict(granted=['billing']), dict(now=1.5), dict(now=True), dict(revision=0), dict(revision='1'),
    dict(choice=('selected', ['f9'])), dict(choice='junk'), dict(choice=('selected', 'f1')),
    dict(choice=('maybe', ['f1']))])
def test_invalid_brief_inputs_never_raise(args):
    call = dict(topic='subscription', facts=SUB.facts, record='zq-sub', revision=1, now=T,
                granted=SOURCES, template=_PREP['subscription'])
    call.update(args)
    out = preview_facts.brief(**call)
    assert out['status'] in ('unsupported_topic', 'malformed', 'router_malformed')
    if out['status'] == 'router_malformed':
        assert out['ordered_by'] == 'catalog' and out['lines']
    else:
        assert out['fallback'] and not out['lines'] and not out['cited']
