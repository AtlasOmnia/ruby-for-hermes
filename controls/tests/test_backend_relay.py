"""#43 Controls optional relay addendum through the real host route/auth gate. Invented data."""
import hashlib
import sys

from conftest import ROOT, RUBY_HOME

BASE = '/api/plugins/ruby-controls/relay'


def api():
    return next(m for m in list(sys.modules.values()) if getattr(m, 'PLUGIN', None) == 'ruby-controls'
                and hasattr(m, '_relay_contract'))


def test_relay_contract_and_status_run_through_installed_child(host, ruby_ws):
    client, auth = host
    mod = api()
    desc = mod._ruby(RUBY_HOME, 'describe-relay')
    assert desc == {'ok': True, 'contract': mod.RELAY_CONTRACT, 'contract_sha256': mod.RELAY_CONTRACT_SHA}
    pkg = RUBY_HOME / 'plugins' / 'ruby-controls'
    assert hashlib.sha256((pkg / 'contract/controls-relay-v1.md').read_bytes()).hexdigest() == mod.RELAY_CONTRACT_SHA
    doc = client.get(BASE, headers=auth).json()
    assert doc['ok'] is True and doc['contract'] == mod.RELAY_CONTRACT and doc['relay']['state'] == 'off'
    assert 'ruby' not in [a['profile'] for a in doc['assistants']]
    assert not (ROOT / 'profiles' / 'assistant' / 'plugins' / 'ruby_relay').exists()   # reading writes nothing there


def test_relay_backend_scopes_requests_and_checks_addendum(host, monkeypatch):
    client, auth = host
    mod = api()
    calls = []

    def child(home, cmd, payload=None, **kw):
        if cmd == 'describe-relay':
            return {'ok': True, 'contract': mod.RELAY_CONTRACT, 'contract_sha256': mod.RELAY_CONTRACT_SHA}
        assert home == RUBY_HOME and cmd == 'relay'
        calls.append(payload)
        return {'ok': True, 'done': True}
    monkeypatch.setattr(mod, '_ruby', child)
    assert client.get(BASE).status_code == 401
    good = [{'op': 'install', 'profile': 'assistant'}, {'op': 'uninstall', 'profile': 'assistant'},
            {'op': 'pair', 'profile': 'assistant', 'platform': 'telegram', 'chat': 'c' * 64},
            {'op': 'on'}, {'op': 'on', 'confirm': 'a' * 12}, {'op': 'off'}, {'op': 'off', 'confirm': 'b' * 12},
            {'op': 'approvals', 'on': True}, {'op': 'approvals', 'on': False, 'confirm': 'c' * 12}]
    for body in good:
        assert client.post(BASE, headers=auth, json={'target_profile': 'ruby', **body}).json() == {'ok': True, 'done': True}
        assert calls[-1] == body
    bad = [{'op': 'pair', 'profile': 'assistant', 'platform': 'telegram', 'chat': 'not-a-digest'},
           {'op': 'pair', 'profile': 'assistant', 'platform': 'telegram', 'chat': 'c' * 64, 'chat_id': '5550001'},
           {'op': 'install', 'profile': '../ruby'}, {'op': 'install'}, {'op': 'on', 'confirm': 'x'},
           {'op': 'install', 'profile': 'assistant', 'confirm': 'a' * 12}, {'op': 'status'}, {'op': 'approve'},
           {'op': 'approvals'}, {'op': 'approvals', 'on': 'true'}, {'op': 'approvals', 'on': 1},
           {'op': 'approvals', 'on': True, 'confirm': 'x'}, {'op': 'approvals', 'on': True, 'chat_id': '5550001'},
           {'op': 'on', 'on': True}]
    for body in bad:
        count = len(calls)
        result = client.post(BASE, headers=auth, json={'target_profile': 'ruby', **body})
        assert result.status_code != 200 or result.json().get('ok') is False
        assert len(calls) == count
    count = len(calls)
    for target in ({'target_profile': 'assistant'}, {}):
        result = client.post(BASE, headers=auth, json={**target, 'op': 'on'})
        assert result.status_code != 200 or result.json().get('ok') is False
    assert len(calls) == count
    monkeypatch.setattr(mod, '_ruby', lambda *a, **k: {'ok': False, 'code': 'unknown_command'})
    assert client.get(BASE, headers=auth).json()['code'] == 'relay_unavailable'
    assert client.post(BASE, headers=auth, json={'target_profile': 'ruby', 'op': 'off'}).json()['code'] == 'relay_unavailable'
