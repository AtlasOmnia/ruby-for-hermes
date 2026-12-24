"""Issue #41: invented stores only; no labels or session owner prove group authorship."""
import json
from datetime import timedelta

import pytest

from ruby import scanner
from session_fixtures import db_for, make_root
from test_scanner import NOW, H, read, texts, scfg


def direct(root, **over):
    # Exercise selection independently of the new settings parser (RED must be a behavior gap).
    cfg = scfg(root)
    cfg['conversations'] = {'mode': 'direct', 'apps': {}, 'profiles': {}, **over}
    return cfg


@pytest.mark.parametrize('app', ['discord', 'whatsapp', 'whatsapp_cloud', 'slack', 'signal', 'matrix',
                                  'imessage', 'bluebubbles', 'future_app'])
@pytest.mark.parametrize('profile', ['default', 'work', 'business'])
def test_all_apps_direct_and_work_stays_work(tmp_path, app, profile):
    root = make_root(tmp_path)
    db = db_for(root, profile)
    sid = db.session(source=app, started=NOW-2*H, chat_type='dm')
    db.msg(sid, 'user', 'Book the invented repair', NOW-2*H)
    db.msg(sid, 'assistant', 'Which day works?', NOW-2*H)
    db.close()
    ex = read(direct(root), profile)
    assert texts(ex) == ['Book the invented repair', 'Which day works?']
    assert all(m['lane'] == ('personal' if profile == 'default' else profile) for m in ex['messages'])
    assert all(m['local_only'] == (profile == 'work') for m in ex['messages'])


@pytest.mark.parametrize('chat_type', ['group', 'channel', 'thread'])
def test_group_unlabelled_and_assistant_reply_are_not_owner_evidence(tmp_path, chat_type):
    root = make_root(tmp_path)
    db = db_for(root, 'default')
    sid = db.session(source='slack', started=NOW-2*H, chat_type=chat_type)
    db.conn.execute('UPDATE sessions SET user_id=? WHERE id=?', ('invented-owner', sid))
    for role, text in [('user', '[Owner] Book the repair'), ('assistant', 'I can help.'),
                       ('user', 'An unlabelled other person says pay my bill'), ('assistant', 'Their reply')]:
        db.msg(sid, role, text, NOW-2*H)
    db.close()
    # Legacy user explicitly included this app; the new choice must not trust its unlabelled rows.
    cfg = direct(root)
    cfg['sources'] = ['slack']
    ex = read(cfg, 'default')
    assert texts(ex) == []
    assert ex['conversation_skips'] == {'group_records_unknown': 1}
    assert ex['high_water'] == 4


def test_joining_later_never_reuses_a_single_owner_assumption(tmp_path):
    root = make_root(tmp_path)
    db = db_for(root, 'default')
    sid = db.session(source='slack', started=NOW-3*H, chat_type='group')
    db.msg(sid, 'user', 'Only the owner has spoken so far', NOW-3*H)
    cfg = direct(root)
    cfg['sources'] = ['slack']
    first = read(cfg, 'default')
    assert texts(first) == []  # silence is not a membership count
    db.msg(sid, 'user', 'A new member writes without a label', NOW-2*H)
    db.msg(sid, 'assistant', 'Reply to new member', NOW-2*H)
    second = read(cfg, 'default', first['high_water'])
    assert texts(second) == []
    assert second['conversation_skips'] == {'group_records_unknown': 1}
    db.close()


@pytest.mark.parametrize('app,kind', [('future_app', None), ('future_app', ''), ('future_app', 'mystery')])
def test_unknown_app_requires_known_chat_type(tmp_path, app, kind):
    root = make_root(tmp_path)
    db = db_for(root, 'default')
    sid = db.session(source=app, started=NOW-2*H, chat_type=kind)
    db.msg(sid, 'user', 'Not enough evidence', NOW-2*H)
    db.close()
    cfg = direct(root)
    cfg['sources'] = [app]
    ex = read(cfg, 'default')
    assert texts(ex) == []
    assert ex['conversation_skips'] == {'chat_type_unknown': 1}


@pytest.mark.parametrize('app,created,kind,mc', [('cron', None, 'dm', None), ('background', None, 'dm', None),
    ('a2a', None, 'dm', None), ('webhook', None, 'dm', None), ('msgraph_webhook', None, 'dm', None),
    ('slack', 'internal_notification', 'dm', None), ('slack', 'background', 'dm', None),
    ('slack', None, 'webhook', None),
    ('slack', None, 'dm', {'_delegate_from': 'invented-parent'})])
def test_automation_remains_skipped_and_counted(tmp_path, app, created, kind, mc):
    root = make_root(tmp_path)
    db = db_for(root, 'default')
    sid = db.session(source=app, started=NOW-2*H, created_source=created, chat_type=kind, model_config=mc)
    db.msg(sid, 'user', 'Automated input', NOW-2*H)
    db.close()
    ex = read(direct(root), 'default')
    assert texts(ex) == []
    assert ex['conversation_skips'] == {'automated': 1}


def test_app_and_profile_off(tmp_path):
    root = make_root(tmp_path)
    db = db_for(root, 'default')
    sid = db.session(source='telegram', started=NOW-2*H)
    db.msg(sid, 'user', 'Off means unread by the model', NOW-2*H)
    db.close()
    ex = read(direct(root, apps={'telegram': False}), 'default')
    assert texts(ex) == [] and ex['conversation_skips'] == {'app_off': 1}
    ex = read(direct(root, profiles={'default': False}), 'default')
    assert texts(ex) == [] and ex['error'] == 'profile_off'


def test_extra_profile_all_apps_and_legacy_settings_unchanged(tmp_path):
    root = make_root(tmp_path)
    db = db_for(root, 'helper')
    sid = db.session(source='discord', started=NOW-2*H)
    db.msg(sid, 'user', 'An invented extra-profile request', NOW-2*H)
    db.close()
    raw = {'hermes_root': str(root), 'conversations': {'mode': 'direct'},
           'extra_stores': [{'profile': 'helper', 'lane': 'business'}]}
    cfg = scanner.parse_config(raw)
    assert texts(read(cfg, 'helper')) == ['An invented extra-profile request']
    old = {'hermes_root': str(root), 'sources': ['telegram'], 'telegram_dm_only': False,
           'stores': [{'profile': 'work', 'enabled': False}]}
    before = json.dumps(old, sort_keys=True)
    parsed = scanner.parse_config(old)
    assert json.dumps(old, sort_keys=True) == before
    assert parsed['sources'] == ['telegram'] and not parsed['telegram_dm_only']
    assert parsed.get('conversations', {}).get('mode', 'legacy') == 'legacy'
    assert 'work' not in [s['profile'] for s in parsed['stores']]


def test_enabling_an_app_uses_existing_lookback_and_caps(tmp_path):
    root = make_root(tmp_path)
    db = db_for(root, 'default')
    sid = db.session(source='discord', started=NOW-timedelta(days=100))
    db.msg(sid, 'user', 'Months old must not be read', NOW-timedelta(days=90))
    for i in range(8):
        db.msg(sid, 'user', f'Recent invented request {i}', NOW-2*H)
    db.close()
    cfg = direct(root)
    cfg['caps']['max_messages_per_store'] = 2
    first = read(cfg, 'default')
    assert texts(first) == ['Recent invented request 0', 'Recent invented request 1']
    second = read(cfg, 'default', first['high_water'])
    assert texts(second) == ['Recent invented request 2', 'Recent invented request 3']


def test_app_enable_has_a_separate_bounded_watermark(tmp_path):
    from types import SimpleNamespace
    from ruby import extract, store as storage
    root = make_root(tmp_path)
    db = db_for(root, 'default')
    sid = db.session(source='discord', started=NOW-2*H)
    db.msg(sid, 'user', 'Recent message while disabled', NOW-2*H)
    db.close()
    conn = storage.open_store(tmp_path / 'ruby-data')
    calls = []
    class Model:
        def complete(self, messages, *args, **kwargs):
            calls.append(messages)
            return SimpleNamespace(outcome='ok', data={'items': []})
    def run(cfg):
        return extract.run_store(conn, cfg['stores'][0], cfg, Model(), NOW,
                                 remaining_s=lambda: 60, budget=scanner.Budget(60000), scan_id='invented-scan')[0]
    off = direct(root, apps={'discord': False})
    assert run(off)['watermark_after'] == 1
    assert calls == []
    on = direct(root)
    assert run(on)['watermark_after'] == 1
    assert len(calls) == 1  # the OFF watermark must not hide the newly enabled app's recent turn
    run(on)
    assert len(calls) == 1
    conn.close()


@pytest.mark.parametrize('bad', [None, [], {'mode': 'all'}, {'apps': {'slack': 'false'}},
                                {'profiles': {'ruby': True}}, {'mode': 'direct', 'extra': True}])
def test_bad_conversation_choice_refused(tmp_path, bad):
    with pytest.raises(scanner.ConfigError):
        scanner.parse_config({'hermes_root': str(make_root(tmp_path)), 'conversations': bad})
