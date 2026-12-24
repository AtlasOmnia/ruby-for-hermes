"""#45 Controls routes through the real host, actual bridge/ctl and a Google stand-in. No real account."""
import hashlib
import json
from pathlib import Path
import shutil

import pytest
from conftest import ROOT, RUBY_HOME
from test_backend_v5_ideas import BASE, BRIDGE, _plugin, swap  # noqa: F401


def read(client, auth):
    return client.get(BASE + '/calendar/state', headers=auth)


def review(client, auth, op, **extra):
    return client.post(BASE + '/calendar/preview', headers=auth,
                       json={'target_profile': 'ruby', 'op': op, **extra})


def commit(client, auth, op, pv, **extra):
    return client.post(BASE + '/calendar/commit', headers=auth,
                       json={'target_profile': 'ruby', 'op': op, 'intent': pv['intent'], **extra})


def step(client, auth, action, **fields):
    op = {'action': action, **fields}
    pv = review(client, auth, op)
    assert pv.status_code == 200 and pv.json().get('ok'), pv.text
    answer = commit(client, auth, op, pv.json())
    assert answer.status_code == 200 and answer.json().get('ok'), answer.text
    return answer.json()['result']


@pytest.fixture
def google(swap):  # noqa: F811
    swap(RUBY_HOME / 'scripts/ruby/calendar/host.py', Path(__file__).with_name('calendar_double.py').read_text())
    swap(RUBY_HOME / '.env', 'TELEGRAM_BOT_TOKEN=synthetic-test-only\nTELEGRAM_HOME_CHANNEL=424242\n')
    yield
    for p in (ROOT / 'profiles/ruby-calendar', ROOT / 'calendar-archive', ROOT / 'state/ruby-requests'):
        if p.exists():
            shutil.rmtree(p)


def test_status_is_plain_and_browsing_installs_nothing(host):
    client, auth = host
    answer = read(client, auth)
    assert answer.status_code == 200, answer.text
    value = answer.json()
    assert value['installed'] is False and value['enabled'] is False
    assert 'not installed' in value['message']
    assert 'not a grant for other calendars' in value['access']
    assert '--client-secret' in value['oauth_command']
    assert not (ROOT / 'profiles/ruby-calendar').exists()


def test_lifecycle_confirmed_install_google_create_list_choose_poll_upgrade_uninstall(host, google):
    client, auth = host
    op = {'action': 'install'}
    pv = review(client, auth, op)
    assert pv.status_code == 200, pv.text
    assert not (ROOT / 'profiles/ruby-calendar').exists()  # preview is not consent
    assert commit(client, auth, op, pv.json()).json()['result']['installed']
    assert commit(client, auth, op, pv.json()).json()['code'] == 'intent_invalid'
    assert step(client, auth, 'check_google')['checked']
    assert step(client, auth, 'create', zone='UTC') == {'choice': 1, 'name': 'Ruby'}
    assert step(client, auth, 'choices')['choices'] == [{'choice': 1, 'name': 'Ruby'}]
    assert step(client, auth, 'select', choice=1, zone='UTC')['selected']
    profile = ROOT / 'profiles/ruby-calendar'
    before = (profile / 'workspace/calendar.json').read_bytes()
    assert step(client, auth, 'on')['enabled'] is True
    assert read(client, auth).json()['enabled'] is True
    assert step(client, auth, 'upgrade')['installed']
    assert (profile / 'workspace/calendar.json').read_bytes() == before
    assert step(client, auth, 'off')['enabled'] is False
    answer = step(client, auth, 'uninstall')
    assert answer['uninstalled'] and answer['calendar_deleted'] is False
    assert not profile.exists()
    assert list((ROOT / 'calendar-archive').glob('removed-*/workspace/owned-calendar.json'))
    assert 'synthetic-test-only' not in json.dumps(answer)


def test_explicit_empty_calendar_cleanup_and_delete_are_separate(host, google):
    client, auth = host
    step(client, auth, 'install')
    step(client, auth, 'create', zone='UTC')
    step(client, auth, 'select', choice=1, zone='UTC')
    result = step(client, auth, 'remove_all', include_changed=False)
    assert result == {'removed': 0, 'refused': 0, 'unconfirmed': 0, 'can_delete': True}
    assert step(client, auth, 'delete_calendar') == {'deleted': True}
    assert read(client, auth).json()['state'] == 'not_set_up'
    config = json.loads((RUBY_HOME / 'workspace/config.json').read_text())
    assert config['dayplan']['calendar_id'] is None


def test_old_core_and_contract_mismatch_refuse_only_calendar_routes(host, swap):  # noqa: F811
    client, auth = host
    text = BRIDGE.read_text()
    pin = _plugin().CALENDAR_CONTRACT_SHA256
    doc = RUBY_HOME / 'plugins/ruby-controls/contract/controls-contract-v5-calendar.md'
    assert hashlib.sha256(doc.read_bytes()).hexdigest() == pin and pin in text
    for replacement, code in ((text.replace('out["calendar_contract"] =', 'out["later_calendar"] ='), 'needs_calendar'),
                              (text.replace(pin, '0' * 64), 'contract_mismatch')):
        swap(BRIDGE, replacement)
        assert read(client, auth).json()['code'] == code
        assert review(client, auth, {'action': 'install'}).json()['code'] == code
        ordinary = client.get(BASE + '/v5/state', headers=auth)
        assert ordinary.status_code == 200 and ordinary.json()['v5']['ok']


@pytest.mark.parametrize('extra', [{'token': 'synthetic'}, {'code': 'synthetic'}, {'client_secret': 'synthetic'}, {'target_profile': 'assistant'}])
def test_no_credential_or_wrong_profile_payload_is_accepted(host, extra):
    client, auth = host
    answer = review(client, auth, {'action': 'install'}, **extra)
    assert not answer.json()['ok']
    assert not (ROOT / 'profiles/ruby-calendar').exists()


def test_no_auth_and_tampered_op_cannot_install(host):
    client, auth = host
    assert client.post(BASE + '/calendar/preview', json={'target_profile': 'ruby', 'op': {'action': 'install'}}).status_code in (401, 403)
    pv = review(client, auth, {'action': 'install'})
    assert pv.status_code == 200, pv.text
    answer = commit(client, auth, {'action': 'on'}, pv.json())
    assert answer.json()['code'] == 'intent_invalid'
    assert not (ROOT / 'profiles/ruby-calendar').exists()
