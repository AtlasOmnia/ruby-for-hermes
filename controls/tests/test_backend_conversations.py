"""Real Hermes host routes for conversation choices. Synthetic root from the backend runner."""
import hashlib
import json

import pytest

from conftest import ROOT, RUBY_HOME
from test_backend_v5_ideas import BASE, BRIDGE, WS, _plugin, swap  # noqa: F401


@pytest.fixture
def scan(swap):
    path = WS / 'scan.json'
    swap(path, json.dumps({'schema': 'ruby-scan/v1', 'hermes_root': str(ROOT), 'sources': ['telegram']}))
    return path


def get(client, auth):
    return client.get(BASE + '/conversations/state', headers=auth, params={'profile': 'ruby'})


def save(client, auth, **fields):
    return client.post(BASE + '/conversations/save', headers=auth, json={'target_profile': 'ruby', **fields})


def test_read_save_readback_and_stale_replay(host, scan):
    client, auth = host
    before = scan.read_bytes()
    first = get(client, auth)
    assert first.status_code == 200, first.text
    st = first.json()['conversations']
    assert st['choice']['mode'] == 'legacy' and scan.read_bytes() == before
    choice = {'mode': 'direct', 'apps': {'future_app': False}, 'profiles': {'work': False}}
    r = save(client, auth, revision=st['revision'], choice=choice)
    assert r.status_code == 200 and r.json()['saved'], r.text
    assert get(client, auth).json()['conversations']['choice'] == choice
    assert json.loads(scan.read_text())['sources'] == ['telegram']
    assert save(client, auth, revision=st['revision'], choice=choice).json()['code'] == 'stale_revision'


def test_auth_scope_and_exact_fields(host, scan):
    client, auth = host
    assert client.get(BASE + '/conversations/state').status_code == 401
    assert client.post(BASE + '/conversations/save', json={}).status_code == 401
    before = scan.read_bytes()
    for body in [{'target_profile': 'default'}, {'target_profile': 'ruby'},
                 {'target_profile': 'ruby', 'revision': 'absent', 'choice': {}, 'surprise': True}]:
        r = client.post(BASE + '/conversations/save', headers=auth, json=body)
        assert not r.json()['ok']
    assert scan.read_bytes() == before
    r = client.get(BASE + '/conversations/state', headers=auth, params={'profile': 'assistant'})
    assert not r.json()['ok'] and r.json()['code'] == 'not_ruby_profile'


def test_old_ruby_and_contract_drift_are_local_refusals(host, scan, swap):
    client, auth = host
    text = BRIDGE.read_text()
    pin = _plugin().CONVERSATIONS_CONTRACT_SHA256
    doc = RUBY_HOME / 'plugins' / 'ruby-controls' / 'contract' / 'controls-contract-v5-conversations.md'
    assert hashlib.sha256(doc.read_bytes()).hexdigest() == pin
    for changed, code in [(text.replace(pin, '0'*64), 'contract_mismatch'),
                          (text.replace('out["conversations_contract"] =', 'out["later_contract"] ='), 'needs_conversations')]:
        swap(BRIDGE, changed)
        assert get(client, auth).json()['code'] == code
        assert save(client, auth, revision='absent', choice={}).json()['code'] == code
