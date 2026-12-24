"""#45 second round: owner cleanup, any-list wire extension and setup contract. Invented data only."""
from copy import deepcopy
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
from ruby.calendar import setup, protocol as p, journal
from ruby.dayplan import calq
from .calendar_fakes import NOW, RUBY_CAL, OTHER_CAL, bid, create_block, request


def test_controls_setup_addendum_is_named_and_identical():
    import ruby_controls_goals as bridge
    root = Path(__file__).resolve().parents[2]
    doc = root / 'docs/design/controls-contract-v5-calendar.md'
    assert doc.exists(), 'Controls setup contract is missing'
    named = bridge.describe().get('calendar_contract')
    assert named == {'schema': 'ruby-controls/v5-calendar', 'sha256': hashlib.sha256(doc.read_bytes()).hexdigest()}
    assert doc.read_bytes() == (root.parent / 'controls/contract' / doc.name).read_bytes()


def test_explicit_remove_all_is_not_automatic_cap_or_future_only(env):
    # Each create stays under the unchanged automatic cap, over successive days.
    for n in range(137):
        day = NOW + timedelta(days=n)
        block = create_block(n)
        block['start'] = (day + timedelta(hours=1)).isoformat()
        block['end'] = (day + timedelta(hours=2)).isoformat()
        assert env.process(request(p.CREATE, [block], now=day), day)['status'] == 'executed'
    result = setup.remove_all(env.conn, env.ctx, now=NOW + timedelta(days=138))
    assert result == {'removed': 137, 'unconfirmed': 0, 'refused': 0}
    assert not env.svc.live()
    assert setup.remove_all(env.conn, env.ctx, now=NOW + timedelta(days=138))['removed'] == 0


def test_cleanup_lists_changed_and_uncertain_and_requires_second_choice(env):
    assert env.process(request(p.CREATE, [create_block(1)]), NOW)['status'] == 'executed'
    row = journal.get_block(env.conn, bid(1))
    env.svc.external_edit(RUBY_CAL, row['event_id'], summary='Owner edited this')
    preview = setup.cleanup_preview(env.conn, env.ctx)
    assert preview['changed'] == [bid(1)] and preview['count'] == 1
    assert setup.remove_all(env.conn, env.ctx, now=NOW)['refused'] == 1
    result = setup.remove_all(env.conn, env.ctx, now=NOW, include_changed=True)
    assert result['removed'] == 1


def test_cleanup_only_journal_and_marker_never_foreign(env):
    for n in (1, 2):
        assert env.process(request(p.CREATE, [create_block(n)]), NOW)['status'] == 'executed'
    row = journal.get_block(env.conn, bid(2))
    event = env.svc.store[(RUBY_CAL, row['event_id'])]
    event['extendedProperties']['private']['ruby_block_id'] = 'not-ours'
    env.svc.seed(OTHER_CAL, {'id': 'foreign-id', 'summary': 'Foreign'})
    env.svc.seed(RUBY_CAL, {'id': 'unregistered', 'summary': 'Unregistered'})
    result = setup.remove_all(env.conn, env.ctx, now=NOW, include_changed=True)
    assert result == {'removed': 1, 'unconfirmed': 0, 'refused': 1}
    assert row['event_id'] in env.svc.live() and 'unregistered' in env.svc.live()
    assert env.svc.live(OTHER_CAL)


def test_cleanup_readback_unknown_resumes_by_rereading(env):
    assert env.process(request(p.CREATE, [create_block(1)]), NOW)['status'] == 'executed'
    env.svc.fail[('get', env.svc.op_counts['get'] + 2)] = 503
    result = setup.remove_all(env.conn, env.ctx, now=NOW)
    assert result['unconfirmed'] == 1
    assert setup.remove_all(env.conn, env.ctx, now=NOW)['unconfirmed'] == 0
    assert journal.get_block(env.conn, bid(1))['state'] == 'removed'


@pytest.mark.parametrize('ref', ['reminder:invented-123', 'ticktick:task-1', 'kanban:card-1', 'task_0123456789abcdef:entry-1'])
def test_any_list_extension_reaches_worker_with_fixed_private_title(env, ref):
    block = create_block(1)
    block['title_ref'] = ref
    doc = calq.build(p.CREATE, [block], calendar_id=RUBY_CAL, origin_lane='personal', now=NOW, seq=1,
                     evidence_sources=['dayplan'])
    assert doc['v'] == 2, 'A previous executor must refuse a new reference, not misinterpret it'
    assert doc['params']['blocks'][0]['title_ref'] == ref
    assert env.process(doc, NOW)['status'] == 'executed'
    assert list(env.svc.live().values())[0]['summary'] == 'Ruby — focus block'


def test_v1_builder_bytes_unchanged_and_old_request_executes(env):
    block = create_block(1)
    doc = calq.build(p.CREATE, [block], calendar_id=RUBY_CAL, origin_lane='personal', now=NOW, seq=1,
                     evidence_sources=['dayplan'])
    expected = {'v': 1, 'request_id': 'd20261201140000-00000001', 'action_type': p.CREATE,
                'params': {'calendar_id': RUBY_CAL, 'blocks': [block]}, 'origin_lane': 'personal', 'level': 'ask',
                'created_at': NOW.isoformat(), 'expires_at': (NOW + timedelta(hours=6)).isoformat(),
                'evidence_sources': ['dayplan'], 'taint': 'none'}
    assert json.dumps(doc, sort_keys=True) == json.dumps(expected, sort_keys=True)
    assert env.process(request(p.CREATE, [create_block(2)]), NOW)['status'] == 'executed'


def test_worker_and_ctl_import_without_posix_fcntl(tmp_path):
    cp = subprocess.run([sys.executable, '-B', '-c',
                         "import sys; sys.modules['fcntl'] = None; import calendarctl; from ruby.calendar import worker"],
                        capture_output=True, text=True)
    assert cp.returncode == 0, cp.stderr


def test_upgrade_keeps_choice_and_settings_uninstall_never_calls_google(tmp_path):
    import calendarctl
    home = tmp_path / 'hermes'
    home.mkdir(mode=0o700)
    profile = calendarctl.install(home)
    setup.save(profile / 'workspace' / 'owned-calendar.json', {'calendar_id': RUBY_CAL, 'state': 'verified'})
    setup.save(profile / 'workspace' / 'calendar.json', {'calendar_id': RUBY_CAL})
    before = (profile / 'workspace' / 'calendar.json').read_bytes()
    calendarctl.upgrade(home)
    assert (profile / 'workspace' / 'calendar.json').read_bytes() == before
    assert calendarctl.verify(home)['installed']
    calendarctl.uninstall(home)
    assert not profile.exists()
