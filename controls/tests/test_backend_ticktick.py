"""Real authenticated routes, isolated pinned snapshot of a synthetic setup module. No OAuth."""
import hashlib
import json
import sys

import pytest

URL = "/api/plugins/ruby-controls/ticktick"
OFF = dict(enabled=False, server=None, lane=None, configured=False)
DOUBLE = """
import json

def status(data):
    p = data / 'ticktick-test.json'
    return json.loads(p.read_text()) if p.exists() else dict(enabled=False, server=None, lane=None, configured=False)

def apply(data, *, enabled, server, lane, expected):
    if expected != status(data):
        raise ValueError('private error')
    row = dict(enabled=enabled, server=server, lane=lane, configured=True)
    (data / 'ticktick-test.json').write_text(json.dumps(row))
    return row
"""


@pytest.fixture
def setup(host, ruby_ws, tmp_path, monkeypatch):
    client, auth = host
    assert client.get(URL).status_code == client.post(URL, json={}).status_code == 401
    client.get(URL, headers=auth)
    api = next(m for m in list(sys.modules.values()) if getattr(m, 'PLUGIN', None) == 'ruby-controls'
               and hasattr(m, '_intents'))
    core = tmp_path / 'core'
    (core / 'ruby').mkdir(parents=True)
    files = {'ruby/__init__.py': b'', 'ruby/ticktick_setup.py': DOUBLE.encode()}
    for rel, content in files.items():
        (core / rel).write_bytes(content)
    monkeypatch.setattr(api, 'TICKTICK_TRUST', {k: hashlib.sha256(v).hexdigest() for k, v in files.items()})
    manifest = ruby_ws / 'manifest.json'
    saved = tmp_path / 'manifest.json'
    if manifest.exists() or manifest.is_symlink():
        manifest.rename(saved)
    try:
        manifest.write_text(json.dumps({'repo': str(core), 'profile': 'ruby'}))
        yield api, core
    finally:
        (ruby_ws / 'ticktick-test.json').unlink(missing_ok=True)
        manifest.unlink(missing_ok=True)
        if saved.exists() or saved.is_symlink():
            saved.rename(manifest)


def test_ticktick_routes(host, setup, monkeypatch):
    api, core = setup
    client, auth = host

    def get():
        return client.get(URL, headers=auth)

    def post(**changes):
        body = dict(target_profile='ruby', enabled=True, consent_today_only=True, server='tasks-2', lane='work', expected=OFF)
        return client.post(URL, headers=auth, json={**body, **changes})

    assert get().json() == OFF
    assert post(target_profile='assistant').status_code != 200
    for invalid in [dict(server='https://bad.invalid'), dict(lane=''), dict(lane=[]), dict(enabled=1),
                    dict(consent_today_only=False), dict(consent_today_only=1), dict(expected={}), dict(token='private')]:
        assert post(**invalid).status_code == 400
    assert get().json() == OFF
    on = dict(enabled=True, configured=True, server='tasks-2', lane='work')
    assert post().json() == get().json() == on
    stale = post()
    assert stale.status_code == 409 and 'private' not in stale.text
    assert post(enabled=False, consent_today_only=False, expected=on).json() == get().json() == {**on, 'enabled': False}
    with monkeypatch.context() as m:
        m.setattr(api, '_scope', lambda: {'state': 'not_ruby_profile'})
        assert get().status_code != 200 and post().status_code != 200
    with monkeypatch.context() as m:
        m.setattr(api, '_caller', lambda request: None)
        assert get().status_code == post().status_code == 403
    (core / 'ruby/ticktick_setup.py').write_bytes(b'# drift')
    assert get().status_code == post().status_code == 503
    monkeypatch.setattr(api, 'TICKTICK_TRUST', {})
    assert get().status_code == post().status_code == 503
