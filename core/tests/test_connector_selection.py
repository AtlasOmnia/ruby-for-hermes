"""Offline provider selection and privacy checks."""
import pytest
from ruby.collectors import config

HOSTED = {'provider': 'hermes', 'account': 'office', 'connector_lane': 'work'}


@pytest.mark.parametrize('section', ['calendar', 'mail', 'todoist'])
def test_explicit_opt_in(section):
    assert 'provider' not in config.parse({section: {}})[section]
    assert config.parse({section: HOSTED})[section]['account'] == 'office'
    for invalid in ({'provider': 'hermes'}, {'account': 'office'}, {'provider': 'typo'},
                    dict(HOSTED, account=''), dict(HOSTED, connector_lane='ignore'),
                    dict(HOSTED, account='office\n'), dict(HOSTED, timeout_s=500),
                    dict(HOSTED, enabled='false')):
        with pytest.raises(config.ConfigError):
            config.parse({section: invalid})


@pytest.mark.parametrize('extra', [{'travel': {}}, {'almanac': {'json_dir': '/tmp'}}])
def test_no_location_or_fixture_mix(extra):
    with pytest.raises(config.ConfigError):
        config.parse({'calendar': HOSTED, **extra})


@pytest.mark.parametrize('section,options', [('mail', {'mail_home':'/tmp'}),
    ('mail', {'accounts': {'other':'work'}}), ('todoist', {'base_url':'http://localhost/'}),
    ('todoist', {'projects': {'Sensitive':'ignore'}}), ('calendar', {'lanes': {'Other':'work'}}),
    ('reminders', {})])
def test_no_silent_override(section, options):
    with pytest.raises(config.ConfigError):
        config.parse({section: {**HOSTED, **options}})


def test_provider_isolation(monkeypatch):
    from datetime import datetime, timezone
    from ruby import snapshot
    from ruby.collectors import base
    calls = []
    def fake(source, section, now):
        calls.append(source)
        return base.failed(source, 'disconnected')
    monkeypatch.setattr(snapshot, '_hosted', fake)
    cfg = config.parse(dict.fromkeys(['mail', 'calendar', 'todoist'], HOSTED))
    result = snapshot.build(cfg, datetime.now(timezone.utc))
    assert sorted(calls) == ['calendar', 'mail', 'todoist']
    assert result['skip_tick'] and not result['records']
    assert all(c['error'] == 'disconnected' for c in result['coverage'])


def test_shared_snapshot_waits_for_all_three(monkeypatch, tmp_path):
    import json
    import time
    from collector_helpers import NOW
    from ruby import snapshot
    from ruby.collectors import hosted_read
    monkeypatch.setenv('HERMES_HOME', str(tmp_path))
    calls = []
    def dispatch(tool, args):
        calls.append(tool)
        time.sleep(0.1)
        data = {'FETCH_EMAILS': {'messages': []}, 'FIND_TASKS': {'tasks': []},
                'EVENTS_LIST': {'items': []}}[tool.split('__')[-1]]
        return json.dumps({'response': data, 'account': args['connector_alias']}), frozenset()
    monkeypatch.setattr(hosted_read, '_host_dispatch', dispatch)
    cfg = config.parse(dict.fromkeys(['mail', 'calendar', 'todoist'], HOSTED))
    result = snapshot.build(cfg, NOW)
    assert len(calls) == 3 and set(calls) == hosted_read.TOOLS, result['coverage']
    assert all(c['ok'] for c in result['coverage']), result['coverage']
    assert not result['skip_tick']


def test_host_alias_length():
    section = dict(HOSTED, account='a' * 32)
    assert config.parse({'mail': section})['mail']['account'] == section['account']
    with pytest.raises(config.ConfigError):
        config.parse({'mail': dict(section, account='a' * 33)})


def test_no_demo_reads():
    with pytest.raises(config.ConfigError):
        config.parse({'mail': HOSTED, 'firewall': {'environment':'demo', 'strict':True}})
