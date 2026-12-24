"""Authenticated host route and real candidate snapshot; only synthetic settings."""
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

URL = '/api/plugins/ruby-controls/collectors-setup'


@pytest.fixture
def setup(host, ruby_ws, monkeypatch):
    client, auth = host
    assert client.get(URL).status_code == 401
    response = client.get(URL, headers=auth)
    assert response.status_code != 404, 'collector Setup route missing'
    api = next(m for m in list(sys.modules.values()) if getattr(m, 'PLUGIN', None) == 'ruby-controls' and hasattr(m, '_intents'))
    # Test integration re-pin only, not a production bypass. Production pins remain untouched.
    core = Path(os.environ['RC_RUBY_CORE'])
    extra = {'ruby/collectors_setup.py', 'ruby/collectors_local_setup.py', 'ruby/collectors/weather.py',
             'ruby/collectors/bills.py', 'ruby/collectors/http.py', 'ruby/outbound_http.py'}
    pins = {rel: hashlib.sha256((core / rel).read_bytes()).hexdigest() for rel in set(api.PROVIDER_TRUST) | extra}
    monkeypatch.setattr(api, 'PROVIDER_TRUST', pins)
    manifest = ruby_ws / 'manifest.json'
    previous = manifest.read_bytes() if manifest.exists() else None
    manifest.write_text(json.dumps({'repo': str(core), 'profile': 'ruby'}))
    manifest.chmod(0o600)
    original_run = api.subprocess.run
    def observed_run(*args, **kwargs):
        result = original_run(*args, **kwargs)
        if 'collectors_driver.py' in str(args):
            assert result.returncode == 0, result.stderr
        return result
    monkeypatch.setattr(api.subprocess, 'run', observed_run)
    try:
        yield api, client, auth
    finally:
        (ruby_ws / 'collectors.json').unlink(missing_ok=True)
        if previous is None:
            manifest.unlink(missing_ok=True)
        else:
            manifest.write_bytes(previous)


def test_weather_bills_real_snapshot(setup, ruby_ws, tmp_path):
    api, client, auth = setup
    def get():
        return client.get(URL, headers=auth)
    def post(op, **fields):
        return client.post(URL, headers=auth, json={'target_profile': 'ruby', 'op': op, **fields})
    off = get().json()
    assert off['contract'] == 'ruby-collectors-setup/v1', off
    assert off['weather']['enabled'] is False and off['bills']['enabled'] is False
    assert not (ruby_ws / 'collectors.json').exists()
    choice = dict(lat=10, lon=20, city='Exampleton, North', temperature_unit='celsius', enabled=True, revision=off['revision'])
    saved = post('weather', **choice).json()
    assert saved == get().json(), saved
    assert saved['weather']['temperature_unit'] == 'celsius'
    assert post('weather', **choice).json()['code'] == 'collectors_invalid'
    before = (ruby_ws / 'collectors.json').read_bytes()
    invalid = post('bills', path=str(tmp_path / 'missing.md'), enabled=True, revision=saved['revision']).json()
    assert invalid['code'] == 'collectors_invalid' and 'does not exist' in invalid['message']
    assert (ruby_ws / 'collectors.json').read_bytes() == before
    path = tmp_path / 'bills.md'
    path.write_text('bills-register/v1\n|payee|category|due_rule|next_due|amount|autopay|status|source|last_seen|\n|---|---|---|---|---|---|---|---|---|\n')
    saved2 = post('bills', path=str(path), enabled=True, revision=saved['revision']).json()
    assert saved2 == get().json() and saved2['bills']['path'] == str(path), saved2
    assert saved2['weather'] == saved['weather']
    for change in ({'target_profile': 'assistant'}, {'extra': 1}, {'op': []}):
        result = client.post(URL, headers=auth, json={'target_profile': 'ruby', 'op': 'bills', 'path': '', 'enabled': False, 'revision': saved2['revision'], **change})
        assert result.status_code != 200


def test_unpinned_is_unavailable_without_writes(host, ruby_ws, monkeypatch):
    client, auth = host
    client.get(URL, headers=auth)
    api = next(m for m in list(sys.modules.values()) if getattr(m, 'PLUGIN', None) == 'ruby-controls' and hasattr(m, '_intents'))
    monkeypatch.setattr(api, 'PROVIDER_TRUST', {})
    result = client.get(URL, headers=auth)
    assert result.status_code == 503 and result.json()['code'] == 'collectors_unavailable'
    assert not (ruby_ws / 'collectors.json').exists()


def test_firewall_declaration_offer_through_the_host(setup, ruby_ws, tmp_path):
    """Beta 11.14 review revA1 F3: the bills file under a strict firewall that does not declare it."""
    api, client, auth = setup
    p = ruby_ws / 'collectors.json'
    p.write_text(json.dumps({'firewall': {'schema': 'ruby-firewall/v1', 'environment': 'production', 'strict': True}}))
    p.chmod(0o600)
    path = tmp_path / 'bills.md'
    path.write_text('bills-register/v1\n|payee|category|due_rule|next_due|amount|autopay|status|source|last_seen|\n|---|---|---|---|---|---|---|---|---|\n')
    def post(**fields):
        rev = client.get(URL, headers=auth).json()['revision']
        return client.post(URL, headers=auth, json={'target_profile': 'ruby', 'op': 'bills', 'path': str(path), 'enabled': True, 'revision': rev, **fields})
    refused = post().json()
    offer = {'source': 'bills', 'environment': 'production'}
    assert refused['code'] == 'collectors_invalid' and refused['declare'] == offer
    before = p.read_bytes()
    for bad in ({'source': 'notes_keep', 'environment': 'production'}, {'source': 'bills', 'environment': 'demo'}, {'source': 'bills'}, 'bills'):
        result = post(declare=bad)
        assert result.status_code != 200 or result.json().get('code') == 'collectors_invalid', bad
        assert p.read_bytes() == before
    saved = post(declare=offer).json()
    assert saved['bills']['path'] == str(path)
    assert json.loads(p.read_text())['firewall']['sources'] == {'bills': 'production'}
