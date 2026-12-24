"""#38 Controls optional addendum through the real host route/auth gate. Invented data."""
import hashlib
import json
import sys
from pathlib import Path

import pytest
from conftest import RUBY_HOME

BASE = '/api/plugins/ruby-controls/work-channels'


def api():
    return next(m for m in list(sys.modules.values()) if getattr(m, 'PLUGIN', None) == 'ruby-controls'
                and hasattr(m, '_work_contract'))


def test_work_channel_contract_and_off_run_through_installed_child(host, ruby_ws):
    client, auth = host
    mod = api()
    desc = mod._ruby(RUBY_HOME, 'describe-work-channels')
    assert desc == {'ok': True, 'contract': mod.WORK_CHANNEL_CONTRACT, 'contract_sha256': mod.WORK_CHANNEL_CONTRACT_SHA}
    pkg = RUBY_HOME / 'plugins' / 'ruby-controls'
    assert hashlib.sha256((pkg / 'contract/controls-work-channels-v1.md').read_bytes()).hexdigest() == mod.WORK_CHANNEL_CONTRACT_SHA
    response = client.post(BASE, headers=auth, json={'target_profile': 'ruby', 'op': 'work_off'})
    assert response.status_code == 200 and response.json() == {'ok': True, 'disabled': True}


def test_work_channel_backend_scopes_choices_and_checks_addendum(host, monkeypatch):
    client, auth = host
    mod = api()
    calls = []
    original = mod._ruby
    def child(home, cmd, payload=None, **kw):
        if cmd == 'describe-work-channels':
            return {'ok': True, 'contract': mod.WORK_CHANNEL_CONTRACT, 'contract_sha256': mod.WORK_CHANNEL_CONTRACT_SHA}
        assert home == RUBY_HOME and cmd == 'work-channels'
        calls.append(payload)
        if payload['op'] in ('saved', 'status'):
            return {'ok': True, 'contract': mod.WORK_CHANNEL_CONTRACT, 'options': [], 'personal': None, 'work': None,
                    'checked': payload['op'] == 'status'}
        return {'ok': True, 'saved': True}
    monkeypatch.setattr(mod, '_ruby', child)
    assert client.get(BASE).status_code == 401
    assert client.get(BASE, headers=auth).json()['options'] == []
    assert calls[-1] == {'op': 'saved'}                 # combine: opening the page asks no service
    assert client.post(BASE, headers=auth, json={'target_profile': 'ruby', 'op': 'check'}).json()['checked'] is True
    assert calls[-1] == {'op': 'status'}                # Check my channels: the fresh reads, only on this press
    assert client.post(BASE, headers=auth, json={'target_profile': 'ruby', 'op': 'check', 'x': 1}).status_code != 200
    body = {'target_profile': 'ruby', 'op': 'work_on', 'choice': 'a'*64, 'confirmation': 'b'*64}
    assert client.post(BASE, headers=auth, json=body).json() == {'ok': True, 'saved': True}
    assert calls[-1] == {k:v for k,v in body.items() if k != 'target_profile'}
    for bad in ({**body, 'destination': 'other'}, {**body, 'choice': 'bad'}, {**body, 'target_profile': 'assistant'},
                {'op': 'work_off'}):
        count = len(calls)
        result = client.post(BASE, headers=auth, json=bad)
        assert result.status_code != 200 and len(calls) == count
    monkeypatch.setattr(mod, '_ruby', lambda *a, **k: {'ok': False, 'code': 'unknown_command'})
    assert client.get(BASE, headers=auth).json()['code'] == 'work_channels_unavailable'
    assert client.post(BASE, headers=auth, json={'target_profile': 'ruby', 'op': 'work_off'}).json()['code'] == 'work_channels_unavailable'

def test_work_channel_http_journey_persists_exact_permission(host, tmp_path, monkeypatch):
    local_ws = tmp_path / "workspace"
    local_ws.mkdir(mode=0o700)
    client, auth = host
    mod = api()
    monkeypatch.syspath_prepend(str(RUBY_HOME / 'scripts'))
    from ruby import work_channel_setup as cs, work_channels as wc, store
    from ruby.channel_contract import Channel, ChannelIdentity, ChannelCapabilities, TextPolicy
    from datetime import datetime, timezone
    now = datetime(2026, 11, 23, 13, tzinfo=timezone.utc)
    identity = ChannelIdentity('discord', profile='ruby', account='bot-1', owner='user-1', destination='dm-1')
    channel = Channel(identity, ChannelCapabilities(private_chat=True, fixed_destination=True,
                      confirmed_destination=True, full_text=True, delivery_outcome=True), current=True)
    from types import SimpleNamespace
    monkeypatch.setattr(cs, 'platforms', lambda data: ['discord'])
    monkeypatch.setattr(cs, '_route', lambda *a: SimpleNamespace(read=lambda: channel))
    original = mod._ruby
    def child(home, cmd, payload=None, **kw):
        if cmd != 'work-channels':
            return original(home, cmd, payload, **kw)
        try:
            return {'ok': True, **cs.command(local_ws, payload, now=now)}
        except ValueError as exc:
            return {'ok': False, 'code': str(exc)}
    monkeypatch.setattr(mod, '_ruby', child)
    def get():
        response = client.get(BASE, headers=auth)
        assert response.status_code == 200
        return response.json()
    def post(**body):
        response = client.post(BASE, headers=auth, json={'target_profile': 'ruby', **body})
        assert response.status_code == 200
        return response.json()
    assert get()['options'] == [] and get()['checked'] is False       # nothing contacted until Check my channels
    option, = post(op='check')['options']
    assert not option['work_enabled']
    assert post(op='select', choice=option['choice']) == {'ok': True, 'saved': True}
    view = get()
    assert view['personal'] == {'platform': 'discord', 'destination': 'dm-1', 'current': True} and view['work'] is None
    option, = post(op='check')['options']
    assert post(op='work_on', choice=option['choice'], confirmation=option['confirmation']) == {'ok': True, 'saved': True}
    assert get()['work']['destination'] == 'dm-1'
    conn = store.open_existing(local_ws)
    try:
        assert wc.permission(conn, identity) is not None
        assert post(op='work_off') == {'ok': True, 'disabled': True}
        assert wc.permission(conn, identity) is None
        assert post(op='work_on', choice=option['choice'], confirmation=option['confirmation'])['code'] == 'channel:confirmation_changed'
    finally:
        conn.close()
    assert get()['work'] is None
