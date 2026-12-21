"""finalfacts: independent final verification of f1493535 structured briefing.

Novel fictional records only (warranty, price drop, family picnic, kettle refund,
cap fixtures). Every cycle check runs a real ``tick.run()`` with the real
``PreviewCycle`` and the real ``router.Router`` openai-local client; only
``ruby.local_transport.request`` is replaced by a scripted in-process wire
(sockets refused). Scripted answers exercise the ordering contract only, never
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
from ruby import local_transport, preview_cycle, preview_facts, router, tick
from ruby.preview_cycle import PreviewCycle, Grant, Record, _PREP
from ruby.preview_facts import Fact
from test_preview_cycle import install

START = et(2026, 11, 23, 9)
T = int(START.timestamp())
D = 86400
P = 'demo'
MODEL = 'daily/test-model'
SOURCES = ('native', 'warranties', 'purchases', 'prices', 'family_calendar', 'returns', 'reservations',
           'billing')
LABELS = tuple(v[1] for v in preview_facts._KINDS.values())


@pytest.fixture(autouse=True)
def _no_sockets(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError('real network used')
    for name in ('socket', 'create_connection', 'getaddrinfo'):
        monkeypatch.setattr(socket, name, refuse)


def _store(data_dir, name):
    (data_dir / 'collectors.json').write_text(json.dumps({'schema': 'ruby-collectors/v1',
        'firewall': dict(environment='synthetic', strict=True, sources={})}))
    return closing(sqlite3.connect(data_dir / name))


@pytest.fixture
def db(data_dir):
    with _store(data_dir, 'private.db') as conn:
        yield conn


@pytest.fixture
def other(data_dir):
    with _store(data_dir, 'control.db') as conn:
        yield conn


class Wire:
    """Scripted ``local_transport.request``: records raw POST bytes and a probe."""
    def __init__(self, choose=None, during=None):
        self.choose, self.during, self.posts = choose, during, []

    def __call__(self, method, port, path, body, connect_timeout, total_timeout, **kw):
        assert not kw and port == 18080
        if method == 'GET':
            return 200, json.dumps({'object': 'list', 'data': [{'id': MODEL, 'object': 'model'}]}).encode()
        shown = json.loads(json.loads(body)['messages'][-1]['content'])
        self.posts.append(dict(raw=bytes(body), shown=shown, probe=self.during() if self.during else None))
        refs = [f['ref'] for f in shown['facts']]
        data = self.choose(shown) if self.choose else {'order': list(reversed(refs))}
        reply = {'object': 'chat.completion', 'model': MODEL, 'usage': {'prompt_tokens': 9, 'completion_tokens': 3},
                 'choices': [{'index': 0, 'finish_reason': 'stop',
                              'message': {'role': 'assistant', 'content': json.dumps(data)}}]}
        return 200, json.dumps(reply).encode()


def selector(monkeypatch, wire, base='http://127.0.0.1:18080', **cfg):
    monkeypatch.setattr(local_transport, 'request', wire)
    clock = FakeClock()
    return router.Router({'client': 'openai-local', 'base_url': base, 'model': MODEL, 'poll_interval_s': 5,
                          **cfg}, clock=clock.monotonic, sleep=clock.sleep)


def fact(kind, value, source, *, unit=None, observed=T, revision=1):
    return Fact(kind, value, source, observed, revision, unit)


def native(uid, topic, facts, *, due=T + 5 * D):
    return Record(P, 'fixture', 1, None, ('professional',), facts=tuple(facts), native=dict(
        id=uid, topic=topic, observed=T, due=due, cents=None, verified=True, routine=False, status='ready'))


FAMILY = native('fam-picnic', 'family', [
    fact('event_date', T + 2 * D + 3600, 'family_calendar'),
    fact('attendees', 4, 'family_calendar'),
    fact('rsvp_status', 'pending', 'family_calendar')])
REFUND = native('ret-kettle', 'refund', [
    fact('credit_pending', 4599, 'returns', unit='USD'),
    fact('refund_status', 'requested', 'returns'),
    fact('amount_due', 1000, 'returns', unit='USD')])          # not disclosure-cleared for refund


def community_rows(conn):
    """Install two community watches and attach typed host facts to their sample records."""
    rows, grants = [], set(SOURCES)
    extra = {
        'warranty': [fact('coverage_end', T + 20 * D, 'warranties'),
                     fact('claim_status', 'filed', 'warranties'),
                     fact('price_paid', 89900, 'purchases', unit='USD'),
                     fact('coverage_end', T + 90 * D, 'billing'),                    # wrong source
                     fact('price_paid', 1, 'purchases', unit='USD', observed=T - 3 * D)],  # stale (age)
        'price': [fact('price_paid', 129999, 'purchases', unit='USD'),
                  fact('current_price', 99999, 'prices', unit='USD'),
                  fact('cutoff_date', T + 6 * D, 'purchases')]}
    for topic, facts in extra.items():
        example = install(conn, topic)
        grants.update(example['grants'])
        rows.append(Record(P, 'fixture', 1, example['facts'][0], ('professional',), facts=tuple(facts)))
    return rows, Grant(P, 'fixture', 1, tuple(sorted(grants)))


def fire(conn, rows, grant, *, step=0, snapshot=None, community=True, **opts):
    now = START + timedelta(minutes=30 * step)
    feed = PreviewCycle(conn, P, personal=True, community=community, clock=lambda: int(now.timestamp()),
                        grant=grant if callable(grant) else (lambda: grant),
                        snapshot=snapshot or (lambda g: list(rows)), **opts)
    tick.run(now=now, practice_feed=feed)
    return feed


def by_id(feed):
    assert feed.health == 'ok', feed.health
    return {c['id']: c for c in feed.result['ready']}


def lock_probe(data_dir, conn, name='private.db'):
    with closing(sqlite3.connect(data_dir / name, timeout=0)) as second:
        try:
            second.execute('BEGIN IMMEDIATE')
            second.execute('ROLLBACK')
            free = True
        except sqlite3.OperationalError:
            free = False
    return dict(free=free, in_txn=conn.in_transaction)


def forbidden(rows):
    """Values, sources, ids and wording that must never reach the selector wire."""
    words = {'fixture', 'http', 'USD'} | set(_PREP.values()) | set(LABELS)
    for row in rows:
        f = row.native if row.fact is None else row.fact
        words.add(f['id'])
        for x in row.facts:
            words.add(x.source)
            words.add(str(x.value) if type(x.value) is str or x.value >= 100 else 'fixture')
    kinds = ' '.join(preview_facts._KINDS)   # e.g. status 'pending' is a substring of kind 'credit_pending'
    return {w for w in words if w not in kinds}


def assert_clean(brief, uid):
    """Controlled wording only; citations point at this record's own sources."""
    for line in brief['lines']:
        assert line['text'].startswith(LABELS) and line['refs'], line
    text = brief['text']
    assert 'http' not in text and 'fixture' not in text and uid not in text and P not in text.split()
    assert len(text) <= preview_facts.MAX_CHARS
    assert all(c['record'] == uid for c in brief['cited'])
    assert brief['text'].endswith(_PREP[brief_topic(uid)])


TOPIC = {'fam-picnic': 'family', 'ret-kettle': 'refund', 'sample-warranty': 'warranty', 'sample-price': 'price'}


def brief_topic(uid):
    return TOPIC.get(uid, 'subscription')


def tables(conn, *names):
    return {n: conn.execute(f'SELECT * FROM {n} ORDER BY 1,2').fetchall() for n in names}


# -- community + native: useful typed output, no disclosure, default unchanged ---------------------------------

def test_community_and_native_briefs_are_useful_clean_and_default_identical(db, other, data_dir, monkeypatch):
    rows, grant = community_rows(db)
    crow, cgrant = community_rows(other)
    assert [r.fact for r in rows] == [r.fact for r in crow] and grant == cgrant
    rows += [FAMILY, REFUND]
    wire = Wire(during=lambda: lock_probe(data_dir, db))
    route = selector(monkeypatch, wire)
    briefed = fire(db, rows, grant, briefing=route)
    found = by_id(briefed)
    assert set(found) == set(TOPIC), sorted(found)
    calls = len(wire.posts)
    plain = fire(other, crow + [FAMILY, REFUND], cgrant, step=1)        # default control, same wire installed
    assert len(wire.posts) == calls and not any('brief' in c for c in plain.result['ready'])

    # Transaction guard: every selector call ran with the private writer released.
    assert [p['probe'] for p in wire.posts] == [dict(free=True, in_txn=False)] * 4
    # Disclosure: the wire carries only topic + local refs with catalog kind/critical.
    words = forbidden(rows)
    for post in wire.posts:
        assert post['shown'].keys() == {'topic', 'facts'}
        assert all(f.keys() == {'ref', 'kind', 'critical'} for f in post['shown']['facts'])
        leaked = sorted(w for w in words if w.encode() in post['raw'])
        assert not leaked, leaked

    # Useful typed output across four topics (two community, two native).
    price, warranty = found['sample-price']['brief'], found['sample-warranty']['brief']
    family, refund = found['fam-picnic']['brief'], found['ret-kettle']['brief']
    assert 'Price drop since purchase: USD 300.00 (price record and purchase record).' in price['text']
    assert 'Current price: USD 999.99 (price record).' in price['text']
    assert 'Coverage ends: 2026-12-13 UTC (in 20 days) (warranty record).' in warranty['text']
    assert 'Claim status: filed (warranty record).' in warranty['text']
    assert warranty['excluded'] == {'stale': 1, 'wrong_source': 1}
    assert warranty['stale_detail'] == {'revision': 0, 'age': 1} and 'USD 0.01' not in warranty['text']
    assert 'Reply status: pending (family calendar record).' in family['text'] and 'Attendees: 4' in family['text']
    assert 'Credit outstanding: USD 45.99 (return record).' in refund['text']
    assert refund['excluded'] == {'not_cleared': 1} and 'USD 10.00' not in refund['text']
    for uid, cand in found.items():
        assert cand['brief']['status'] == 'selected' and cand['brief']['ordered_by'] == 'router'
        assert_clean(cand['brief'], uid)

    # Default unchanged: the briefed result minus 'brief' equals the control; community state matches.
    stripped = [{k: v for k, v in c.items() if k != 'brief'} for c in briefed.result['ready']]
    assert json.dumps(stripped, sort_keys=True) == json.dumps(plain.result['ready'], sort_keys=True)
    assert {k: v for k, v in briefed.result.items() if k != 'ready'} == \
        {k: v for k, v in plain.result.items() if k != 'ready'}
    q = 'SELECT id,topic,observed,status FROM community_seen ORDER BY id'
    assert db.execute(q).fetchall() == other.execute(q).fetchall() != []


def test_brief_text_is_not_persisted_in_the_private_store(db, monkeypatch):
    rows, grant = community_rows(db)
    found = by_id(fire(db, rows + [FAMILY], grant, briefing=selector(monkeypatch, Wire())))
    assert found['sample-price']['brief']['lines']
    needles = ('Price drop', 'USD 300.00', 'Coverage ends', 'Reply status')
    hits = []
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        for row in db.execute(f'SELECT * FROM "{name}"').fetchall():
            blob = repr(row)
            hits += [(name, n) for n in needles if n in blob]
    assert not hits, hits


# -- receipts + community ---------------------------------------------------------------------------------------

def test_receipts_with_community_disclose_nothing_before_acceptance(db, other, data_dir, monkeypatch):
    rows, grant = community_rows(db)
    crow, _ = community_rows(other)
    rows, crow = rows + [REFUND], crow + [REFUND]
    wire = Wire(during=lambda: lock_probe(data_dir, db))
    route = selector(monkeypatch, wire)
    staged = fire(db, rows, grant, receipts=True, briefing=route)
    control = fire(other, crow, grant, step=1, receipts=True)
    assert staged.health == control.health == 'ok'
    assert not staged.result['ready'] and len(staged.result['pending']) == len(control.result['pending']) == 3
    assert not wire.posts, "No local selection for pending receipts"
    words = forbidden(rows)
    for post in wire.posts:
        assert not sorted(w for w in words if w.encode() in post['raw'])
    assert json.dumps(staged.result).find('brief') == -1      # nothing of a brief is published while pending
    store = repr([db.execute(f'SELECT * FROM "{n}"').fetchall() for (n,) in
                  db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()])
    assert 'Credit outstanding' not in store and 'USD 45.99' not in store
    del wire.posts[:]
    accepted = fire(db, rows, grant, step=2, receipts=True, accept=tuple(staged.result['pending']),
                    briefing=route)
    plain = fire(other, crow, grant, step=3, receipts=True, accept=tuple(control.result['pending']))
    found = by_id(accepted)
    assert set(found) == {'sample-warranty', 'sample-price', 'ret-kettle'}
    assert [p['probe'] for p in wire.posts] == [dict(free=True, in_txn=False)] * 3
    for uid, cand in found.items():
        assert cand['brief']['ordered_by'] == 'router'
        assert_clean(cand['brief'], uid)
    shape = lambda feed: sorted((c['id'], c['topic'], c['rank'], c['preparation'],
                                 sorted(k for k in c if k != 'brief')) for c in feed.result['ready'])
    assert shape(accepted) == shape(plain)
    assert sorted(accepted.result) == sorted(plain.result)
    assert accepted.result['received'] == list(staged.result['pending']) or \
        sorted(accepted.result['received']) == sorted(staged.result['pending'])
    q = 'SELECT state, count(*) FROM preview_receipts GROUP BY state ORDER BY state'
    assert db.execute(q).fetchall() == other.execute(q).fetchall()
    # A third pass re-presents nothing and calls nothing.
    calls = len(wire.posts)
    again = fire(db, rows, grant, step=4, receipts=True, briefing=route)
    assert again.health == 'ok' and not again.result['ready'] and len(wire.posts) == calls


# -- route guard (novel shapes) ---------------------------------------------------------------------------------

@pytest.mark.parametrize('base,cfg', [
    ('http://localhost:18080', {}), ('http://127.0.0.2:18080', {}), ('http://[::1]:18080', {}),
    ('https://127.0.0.1:18080', {}), ('http://0.0.0.0:18080', {}),
    ('http://127.0.0.1:18080', {'api_key_env': 'FINALFACTS_KEY'}),
    ('http://127.0.0.1:18080', {'allowed_hosts': ['127.0.0.1']})])
def test_non_exact_local_routes_are_refused_at_construction(monkeypatch, base, cfg):
    wire = Wire()
    try:
        route = selector(monkeypatch, wire, base=base, **cfg)
    except Exception as error:      # refused by the Router itself: also safe
        assert not wire.posts, error
        return
    with pytest.raises(ValueError):
        PreviewCycle(sqlite3.connect(':memory:'), P, personal=True, briefing=route)
    assert not wire.posts


@pytest.mark.parametrize('mutate', [
    lambda r: setattr(r, '_bearer', 'finalfacts-token'),
    lambda r: r.cfg.update(api_key_env='FINALFACTS_KEY'),
    lambda r: r.cfg.update(allowed_hosts=['selector.example']),
    lambda r: r.cfg.update(fallbacks=[{'client': 'hermes'}]),
    lambda r: setattr(r, 'hermes', object()),
    lambda r: setattr(r, 'transport', lambda *a, **k: (200, b'{}'))])
def test_route_changed_during_the_call_discards_the_answer(db, monkeypatch, mutate):
    rows, grant = community_rows(db)
    holder = {}
    wire = Wire(during=lambda: mutate(holder['route']))
    holder['route'] = selector(monkeypatch, wire)
    feed = fire(db, rows + [FAMILY], grant, briefing=holder['route'])
    assert feed.health == 'refused' and feed.result is None and len(wire.posts) == 1
    assert db.execute("SELECT 1 FROM sqlite_master WHERE name='preview_watch'").fetchone() is None
    assert db.execute('SELECT count(*) FROM community_seen').fetchone() == (0,)


def test_negative_control_route_guard_is_what_refuses(db, monkeypatch):
    """With _local_route forced open, the same mid-call mutation is no longer refused."""
    rows, grant = community_rows(db)
    holder = {}
    wire = Wire(during=lambda: setattr(holder['route'], '_bearer', 'finalfacts-token'))
    holder['route'] = selector(monkeypatch, wire)
    monkeypatch.setattr(preview_cycle, '_local_route', lambda s: True)
    feed = fire(db, rows + [FAMILY], grant, briefing=holder['route'])
    assert feed.health == 'ok' and len(wire.posts) >= 2


# -- caps -------------------------------------------------------------------------------------------------------

def sub(n):
    return native(f'sub-{n:02d}', 'subscription', [
        fact('renewal_amount', 1000 + n, 'billing', unit='USD'), fact('prior_amount', 900, 'billing', unit='USD'),
        fact('renewal_date', T + (n + 1) * D, 'billing')])


@pytest.mark.parametrize('limit', [None, 9])
def test_selector_calls_are_capped_per_tick(db, monkeypatch, limit):
    if limit:   # negative control: the module constant is what bounds the calls
        monkeypatch.setattr(preview_cycle, 'MAX_BRIEFS', limit)
    wire = Wire()
    found = by_id(fire(db, [sub(n) for n in range(10)], Grant(P, 'fixture', 1, SOURCES), community=False,
                       briefing=selector(monkeypatch, wire)))
    cap = limit or 8
    assert len(found) == 10 and len(wire.posts) == cap
    orders = sorted(c['brief']['ordered_by'] for c in found.values())
    assert orders == ['catalog'] * (10 - cap) + ['router'] * cap
    for uid, cand in found.items():
        assert cand['brief']['status'] == 'selected' and len(cand['brief']['lines']) == 4
        assert_clean(cand['brief'], uid)


TRIP = native('trip-lake', 'travel', [
    fact('checkin_date', T + 4 * D, 'reservations'), fact('cutoff_date', T + 2 * D, 'reservations'),
    fact('nights', 3, 'reservations'), fact('amount_due', 52500, 'reservations', unit='USD'),
    fact('reservation_status', 'waitlisted', 'reservations')])


def test_fact_cap_keeps_critical_facts_over_router_preference(db, monkeypatch):
    noncritical = lambda shown: {'order': [f['ref'] for f in shown['facts'] if not f['critical']]}
    wire = Wire(choose=noncritical)
    brief = by_id(fire(db, [TRIP], Grant(P, 'fixture', 1, SOURCES), community=False,
                       briefing=selector(monkeypatch, wire)))['trip-lake']['brief']
    TOPIC['trip-lake'] = 'travel'
    assert len(wire.posts) == 1 and len(wire.posts[0]['shown']['facts']) == 5
    assert len(brief['lines']) == preview_facts.MAX_FACTS == 4
    assert 'Cancellation or return cutoff: 2026-11-25 UTC (in 2 days)' in brief['text']
    # The router's least-preferred optional fact (reservation status) is the one dropped.
    assert 'Amount due: USD 525.00' in brief['text'] and 'Reservation status' not in brief['text']
    assert [l['text'].split(':')[0] for l in brief['lines']] == [
        'Check-in', 'Nights', 'Cancellation or return cutoff', 'Amount due']
    assert_clean(brief, 'trip-lake')


def test_input_cap_and_critical_conflict_fall_back_without_a_call(db, monkeypatch):
    many = native('trip-many', 'travel', [fact('nights', 3, 'reservations')] * (preview_facts.MAX_INPUT + 1))
    clash = native('trip-clash', 'travel', [fact('amount_due', 52500, 'reservations', unit='USD'),
                                            fact('amount_due', 49900, 'reservations', unit='USD'),
                                            fact('nights', 3, 'reservations')])
    wire = Wire()
    found = by_id(fire(db, [many, clash], Grant(P, 'fixture', 1, SOURCES), community=False,
                       briefing=selector(monkeypatch, wire)))
    assert not wire.posts
    assert found['trip-many']['brief']['status'] == 'malformed'
    assert found['trip-clash']['brief']['status'] == 'conflict'
    assert found['trip-clash']['brief']['excluded'] == {'conflict': 2}
    for cand in found.values():
        assert cand['brief']['fallback'] and cand['brief']['text'] == _PREP['travel'] and not cand['brief']['cited']
