"""Conversation Controls bridge and saved choices, with invented homes and count summaries only."""
import hashlib
import json
from pathlib import Path

import pytest

from ruby import controls, scanner, store
import ruby_controls_goals as bridge
from test_scanner import NOW


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / 'hermes'
    home = root / 'profiles' / 'ruby'
    data = home / 'workspace'
    data.mkdir(parents=True)
    monkeypatch.setenv('HERMES_HOME', str(home))
    monkeypatch.setenv('RUBY_NOW', NOW.isoformat())
    controls._atomic_write(data, 'scan.json', {'schema': scanner.SCHEMA, 'hermes_root': str(root),
                                            'sources': ['telegram'], 'lookback_days': 3})
    yield home
    bridge._drop_snapshots()


def call(cmd, payload=None):
    return bridge.run(cmd, payload or {})


def state():
    result = call('conversations_state')
    assert result['ok'], result
    return result['conversations']


def test_upgraded_file_is_kept_exactly_and_new_mode_requires_save(home):
    path = home / 'workspace' / 'scan.json'
    before = path.read_bytes()
    st = state()
    assert st['configured'] and st['choice']['mode'] == 'legacy'
    assert path.read_bytes() == before
    assert [p['name'] for p in st['profiles']] == list(scanner.PROFILES)
    choice = {'mode': 'direct', 'apps': {'telegram': False}, 'profiles': {'business': False}}
    result = call('conversations_save', {'revision': st['revision'], 'choice': choice})
    assert result == {'ok': True, 'saved': True}
    saved = json.loads(path.read_text())
    assert saved['sources'] == ['telegram'] and saved['lookback_days'] == 3
    assert saved['conversations'] == choice
    current = state()
    assert current['revision'] != st['revision']
    assert not next(p for p in current['profiles'] if p['name'] == 'business')['enabled']
    assert not next(p for p in current['apps'] if p['name'] == 'telegram')['enabled']
    assert call('conversations_save', {'revision': st['revision'], 'choice': choice}) == {'ok': False, 'code': 'stale_revision'}


def test_counts_only_never_content_ids_or_other_people(home):
    data = home / 'workspace'
    raw = json.loads((data / 'scan.json').read_text())
    raw['conversations'] = {'mode': 'direct'}
    controls._atomic_write(data, 'scan.json', raw)
    conn = store.open_store(data)
    from ruby.scan_tick import _base
    record = _base(NOW, 'invented-slot')
    record.update(outcome='ok', finished_at=store.iso(NOW), stores={'default': {
        'conversation_skips': {'group_identity_unavailable': 3, 'automated': 2, 'private_name': 99,
                               'group_not_confirmed': 4, 'group_several_people': 1},
        'conversation_apps': ['future_app', 'slack'], 'text': 'OTHER PERSON WORDS', 'user_id': 'other-person-id'}})
    store.record_scan(conn, record)
    conn.close()
    got = state()
    assert got['skipped'] == {'default': {'group_identity_unavailable': 3, 'automated': 2, 'group_not_confirmed': 4,
                                          'group_several_people': 1}}
    assert got['counts_available']
    text = json.dumps(got)
    assert all(x not in text for x in ['OTHER PERSON WORDS', 'other-person-id', 'private_name'])
    assert any(a['name'] == 'future_app' for a in got['apps'])


def test_absent_invalid_and_linked_settings_are_not_off(home):
    path = home / 'workspace' / 'scan.json'
    path.unlink()
    assert state() == {'configured': False, 'revision': 'absent'}
    path.write_text('{broken')
    assert call('conversations_state') == {'ok': False, 'code': 'scan_invalid'}
    path.unlink()
    target = home / 'untouched.json'
    target.write_text('{}')
    path.symlink_to(target)
    assert not call('conversations_state')['ok']
    assert target.read_text() == '{}'


def test_bad_choices_refused_and_work_lane_never_editable(home):
    st = state()
    for choice in [{'mode': 'direct', 'apps': {'slack': 'false'}}, {'profiles': {'ruby': True}},
                   {'profiles': {'unknown': True}}, {'lane': 'personal'}, {'mode': 'all'}]:
        before = (home / 'workspace' / 'scan.json').read_bytes()
        assert not call('conversations_save', {'revision': st['revision'], 'choice': choice})['ok']
        assert (home / 'workspace' / 'scan.json').read_bytes() == before
    assert next(p for p in st['profiles'] if p['name'] == 'work')['lane'] == 'work'


def test_profile_off_does_not_open_a_store_and_extra_profiles_keep_their_lane(home, monkeypatch):
    root = home.parent.parent
    (root / 'profiles' / 'helper').mkdir()
    raw = {'hermes_root': str(root), 'conversations': {'mode': 'direct', 'profiles': {'work': False}},
           'extra_stores': [{'profile': 'helper', 'lane': 'business'}]}
    controls._atomic_write(home / 'workspace', 'scan.json', raw)
    monkeypatch.setattr(scanner, 'connect_ro', lambda *a, **k: pytest.fail('Controls opened a session store'))
    got = state()
    assert next(p for p in got['profiles'] if p['name'] == 'helper')['lane'] == 'business'
    cfg = scanner.parse_config(raw)
    assert 'work' not in [s['profile'] for s in cfg['stores']]


def test_contract_copies_and_pins_match():
    root = Path(__file__).resolve().parents[2]
    name = 'controls-contract-v5-conversations.md'
    core = (root / 'core' / 'docs' / 'design' / name).read_bytes()
    assert core == (root / 'controls' / 'contract' / name).read_bytes()
    named = bridge.describe()['conversations_contract']
    assert named['sha256'] == hashlib.sha256(core).hexdigest()
    assert named['sha256'] in (root / 'controls' / 'dashboard' / 'plugin_api.py').read_text()


def test_new_install_default_never_replaces_an_existing_file(home):
    from ruby import conversations
    data = home / 'workspace'
    before = (data / 'scan.json').read_bytes()
    assert not conversations.install_default(data, home.parent.parent)
    assert (data / 'scan.json').read_bytes() == before
    (data / 'scan.json').unlink()
    assert conversations.install_default(data, home.parent.parent)
    assert scanner.load(data)['conversations']['mode'] == 'direct'
