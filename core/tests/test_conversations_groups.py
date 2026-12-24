"""Issue #41 groups: a group row is read only when Hermes' own admission record names the user as its sender.

Invented stores in the real Hermes schema (``hermes_store_fixtures``); invented people, chats and text only.
"""
import json
from datetime import timedelta

import pytest

from ruby import scanner
from hermes_store_fixtures import hermes_store
from session_fixtures import make_root
from test_scanner import NOW, H, texts, scfg

OWNER, OTHER, THIRD = '410001', '410002', '410003'
ROOM = '-410100'
AT = NOW - 2 * H


def direct(root, **over):
    cfg = scfg(root)
    cfg['conversations'] = {'mode': 'direct', 'apps': {}, 'profiles': {}, **over}
    return cfg


def read(cfg, profile='default', watermark=None):
    store = next(s for s in cfg['stores'] if s['profile'] == profile)
    return scanner.read_store(store, watermark, NOW, cfg)


def with_dm(db, source='telegram', user=OWNER, sid='dm1'):
    db.session(sid, source=source, chat_type='dm', chat_id=user, user_id=user, started=NOW - 5 * H)
    db.msg(sid, 'user', f'Direct chat of {sid}', NOW - 5 * H, pmid=f'{sid}-1')
    return sid


class Room:
    """One group session plus a helper that writes a row and, when given, its admission record."""

    def __init__(self, db, sid='g1', source='telegram', kind='group', thread=None, user=OWNER, chat=ROOM):
        self.db, self.sid, self.source, self.kind, self.thread, self.chat = db, sid, source, kind, thread, chat
        db.session(sid, source=source, chat_type=kind, chat_id=chat, user_id=user, thread_id=thread, started=AT)
        self.n = 0

    def user(self, row_text, sender=OWNER, typed=None, admit=True, at=AT, **admission):
        self.n += 1
        pmid = f'{self.sid}-{self.n}'
        rid = self.db.msg(self.sid, 'user', row_text, at, pmid=pmid)
        if admit:
            self.db.admit(request_id=pmid, session_id=self.sid, platform=self.source, chat_id=self.chat,
                          user_id=sender, text=row_text if typed is None else typed, chat_type=self.kind,
                          thread_id=self.thread, **admission)
        return rid

    def reply(self, text, at=AT):
        return self.db.msg(self.sid, 'assistant', text, at)


@pytest.fixture
def root(tmp_path):
    return make_root(tmp_path)


def test_group_with_only_the_user_is_read_with_replies(root):
    db = hermes_store(root, 'default')
    with_dm(db)
    g = Room(db)
    g.user('Book the invented boiler service for Thursday')
    g.reply('Thursday works, booked.')
    db.close()
    ex = read(direct(root))
    assert texts(ex) == ['Direct chat of dm1', 'Book the invented boiler service for Thursday',
                         'Thursday works, booked.']
    assert ex['conversation_skips'] == {}


@pytest.mark.parametrize('kind,thread', [('group', None), ('channel', None), ('thread', 't41'), ('group', 't41')])
def test_shared_session_and_thread_keep_only_the_users_own_words(root, kind, thread):
    db = hermes_store(root, 'default')
    with_dm(db)
    g = Room(db, kind=kind, thread=thread)
    g.user('[Invented owner] Renew the invented parking permit', typed='Renew the invented parking permit')
    g.reply('I will remind you about the permit.')
    g.user('[Invented other] Pay my invented studio rent', sender=OTHER, typed='Pay my invented studio rent')
    g.reply('Reply to the other person.')
    db.close()
    ex = read(direct(root))
    assert texts(ex) == ['Direct chat of dm1', 'Renew the invented parking permit', 'I will remind you about the permit.']
    assert ex['conversation_skips'] == {'group_not_confirmed': 1}
    assert ex['high_water'] == 5


def test_row_text_beyond_the_senders_own_part_is_not_read(root):
    """Channel history, observed context, a [Name] label and a reply quote are in the row, not in the admission."""
    db = hermes_store(root, 'default')
    with_dm(db)
    g = Room(db, source='discord', chat='c41')
    with_dm(db, source='discord', sid='dm2')
    row = ('[Replying to: "Other person: my invented locker code is 4141"]\n\n[Recent channel messages]\n'
           'Other: pay my invented gym fee\n\n[New message]\n[Invented owner] Call the invented plumber tomorrow')
    g.user(row, typed='Call the invented plumber tomorrow')
    db.close()
    ex = read(direct(root))
    assert texts(ex)[-1] == 'Call the invented plumber tomorrow'
    assert not any('locker' in t or 'gym' in t for t in texts(ex))


def test_unlabelled_and_older_rows_without_a_record_are_skipped(root):
    db = hermes_store(root, 'default')
    with_dm(db)
    g = Room(db)
    g.user('An older message saved before Hermes kept senders', admit=False)
    g.reply('Reply to the older message')
    g.user('Unlabelled words of another person', sender=OTHER)
    g.reply('Reply to them')
    g.user('My own invented dentist appointment is Monday')
    db.close()
    ex = read(direct(root))
    assert texts(ex) == ['Direct chat of dm1', 'My own invented dentist appointment is Monday']
    assert ex['conversation_skips'] == {'group_not_confirmed': 1}


def test_someone_joining_later(root):
    db = hermes_store(root, 'default')
    with_dm(db)
    g = Room(db)
    g.user('Only me so far: buy invented printer ink', at=NOW - 3 * H)
    db.conn.commit()
    cfg = direct(root)
    first = read(cfg)
    assert texts(first)[-1] == 'Only me so far: buy invented printer ink'
    g.user('A new member asks to pay their invented fine', sender=THIRD)
    g.reply('Reply to the new member')
    g.user('Me again: return the invented library book')
    g.reply('Noted the library book.')
    db.close()
    second = read(cfg, watermark=first['high_water'])
    assert texts(second) == ['Me again: return the invented library book', 'Noted the library book.']
    assert second['conversation_skips'] == {'group_not_confirmed': 1}


def test_resume_moved_session_keeps_the_other_persons_rows_out(root):
    """/resume can move another member's session to the user (evidence/i41/group-resume-probe2.py): the session's
    user_id becomes the user, but the older rows' admissions still name the person who wrote them."""
    db = hermes_store(root, 'default')
    with_dm(db)
    g = Room(db, user=OTHER)
    g.user('My invented insurance renewal is Friday', sender=OTHER)
    g.reply('Reply to the original member')
    db.conn.execute('UPDATE sessions SET user_id=? WHERE id=?', (OWNER, g.sid))
    g.user('After resuming: water the invented plants')
    db.close()
    ex = read(direct(root))
    assert texts(ex) == ['Direct chat of dm1', 'After resuming: water the invented plants']


def test_bot_author_is_skipped_even_with_the_users_id(root):
    db = hermes_store(root, 'default')
    with_dm(db)
    g = Room(db)
    g.user('An integration post', is_bot=True)
    g.reply('Reply to the integration')
    db.close()
    ex = read(direct(root))
    assert texts(ex) == ['Direct chat of dm1']
    assert ex['conversation_skips'] == {'group_not_confirmed': 1}


@pytest.mark.parametrize('case', ['duplicate_same_person', 'duplicate_other_person', 'other_chat', 'other_platform',
                                  'other_session', 'principal_disagrees', 'no_message_id'])
def test_missing_duplicate_or_contradicting_record_is_skipped(root, case):
    db = hermes_store(root, 'default')
    with_dm(db)
    db.session('g2', source='telegram', chat_type='group', chat_id='-410200', user_id=OWNER, started=AT)
    g = Room(db)
    pmid = 'g1-1'
    db.msg(g.sid, 'user', 'A contested invented message', AT, pmid=None if case == 'no_message_id' else pmid)
    db.msg(g.sid, 'assistant', 'Reply to the contested message', AT)
    base = dict(request_id=pmid, session_id=g.sid, platform='telegram', chat_id=ROOM, user_id=OWNER,
                text='A contested invented message')
    if case.startswith('duplicate'):
        db.admit(**base)
        db.admit(**{**base, 'user_id': OWNER if case == 'duplicate_same_person' else OTHER,
                    'session_id': 'g2', 'lineage': ['g2', g.sid]})
    else:
        db.admit(**{**base, **{'other_chat': {'chat_id': '-410200'}, 'other_platform': {'platform': 'discord'},
                               'other_session': {'session_id': 'g2', 'lineage': ['g2']},
                               'principal_disagrees': {'principal_user': OTHER},
                               'no_message_id': {}}[case]})
    db.close()
    ex = read(direct(root))
    assert texts(ex) == ['Direct chat of dm1']
    assert ex['conversation_skips'] == {'group_not_confirmed': 1}


def test_lineage_session_is_matched(root):
    """Compression moves the turn to a child session; Hermes appends it to ``lineage_json``."""
    db = hermes_store(root, 'default')
    with_dm(db)
    db.session('g0', source='telegram', chat_type='group', chat_id=ROOM, user_id=OWNER, started=AT)
    g = Room(db)
    db.msg(g.sid, 'user', 'Compressed-session invented request', AT, pmid='m41')
    db.admit(request_id='m41', session_id='g0', lineage=['g0', g.sid], platform='telegram', chat_id=ROOM,
             user_id=OWNER, text='Compressed-session invented request')
    db.close()
    assert texts(read(direct(root)))[-1] == 'Compressed-session invented request'


def test_no_direct_chat_and_several_people(root):
    db = hermes_store(root, 'default')
    g = Room(db)
    g.user('Mine, but Ruby has no direct chat to match me with')
    db.conn.commit()
    ex = read(direct(root))
    assert texts(ex) == [] and ex['conversation_skips'] == {'group_no_direct_chat': 1}
    with_dm(db, user=OWNER, sid='dm1')
    with_dm(db, user=OTHER, sid='dm2')
    db.close()
    ex = read(direct(root))
    assert texts(ex) == ['Direct chat of dm1', 'Direct chat of dm2']
    assert ex['conversation_skips'] == {'group_several_people': 1}


def test_direct_chat_of_another_app_or_automation_does_not_name_the_user(root):
    db = hermes_store(root, 'default')
    with_dm(db, source='discord')
    db.session('auto', source='telegram', chat_type='dm', chat_id='9', user_id=OWNER, created_source='cron',
               started=AT)
    db.msg('auto', 'user', 'A scheduled job prompt', AT, pmid='a1')
    g = Room(db)
    g.user('Telegram group message')
    db.close()
    ex = read(direct(root))
    assert ex['conversation_skips'] == {'group_no_direct_chat': 1, 'automated': 1}


def test_no_admission_table_or_changed_payload_skips_groups_only(root):
    db = hermes_store(root, 'default', admissions=False)
    with_dm(db)
    Room(db).user('Group text with no sender records', admit=False)
    db.close()
    ex = read(direct(root))
    assert texts(ex) == ['Direct chat of dm1']
    assert ex['error'] is None and ex['conversation_skips'] == {'group_records_unknown': 1}

    root2 = make_root(root.parent / 'second')
    db = hermes_store(root2, 'default')
    with_dm(db)
    g = Room(db)
    for i, payload in enumerate(['{not json', {'text': 'x'}, {'text': 'x', 'native_text_v1': {'source': 'flat'}},
                                 {'text': 41, 'native_text_v1': {'source': {}}}]):
        pmid = f'p{i}'
        db.msg(g.sid, 'user', f'Changed shape {i}', AT, pmid=pmid)
        db.admit(request_id=pmid, session_id=g.sid, platform='telegram', chat_id=ROOM, user_id=OWNER, text='',
                 payload=payload)
    db.close()
    ex = read(direct(root2))
    assert texts(ex) == ['Direct chat of dm1']
    assert ex['error'] is None and ex['conversation_skips'] == {'group_records_unknown': 1}


def test_forwarded_or_pasted_text_reads_the_same_in_a_direct_chat_and_a_group(root):
    """Hermes saves no original author for a forward (evidence/i41/REPORT.md): it counts as the user's, as before."""
    pasted = 'Forwarded from a friend: the invented book club moves to Tuesday'
    db = hermes_store(root, 'default')
    db.session('dm1', source='telegram', chat_type='dm', chat_id=OWNER, user_id=OWNER, started=AT)
    db.msg('dm1', 'user', pasted, AT, pmid='d1')
    Room(db).user(pasted)
    db.close()
    assert texts(read(direct(root))) == [pasted, pasted]


def test_reply_counts_only_up_to_the_next_user_row(root):
    db = hermes_store(root, 'default')
    with_dm(db)
    g = Room(db)
    g.user('My invented car service is due', at=NOW - 3 * H)
    g.reply('First reply to me', at=NOW - 3 * H)
    db.msg(g.sid, 'user', '[System note: an invented automatic notice]', NOW - 3 * H)
    g.reply('Reply to the notice', at=NOW - 3 * H)
    db.close()
    assert texts(read(direct(root))) == ['Direct chat of dm1', 'My invented car service is due', 'First reply to me']


def test_reply_after_the_watermark_uses_the_confirmed_row_before_it(root):
    db = hermes_store(root, 'default')
    with_dm(db)
    g = Room(db)
    mine = g.user('Book the invented vet', at=NOW - 3 * H)
    db.conn.commit()
    g.reply('Vet booked for Wednesday.', at=NOW - 3 * H)
    g.user('Someone else talks', sender=OTHER)
    g.reply('Reply to someone else')
    db.close()
    ex = read(direct(root), watermark=mine)
    assert texts(ex) == ['Vet booked for Wednesday.']


def test_extra_profile_and_work_profile_lanes(root):
    for profile in ('work', 'helper'):
        db = hermes_store(root, profile)
        with_dm(db)
        Room(db).user(f'Group request in {profile}')
        db.close()
    cfg = scanner.parse_config({'hermes_root': str(root), 'conversations': {'mode': 'direct'},
                                'extra_stores': [{'profile': 'helper', 'lane': 'business'}]})
    work, helper = read(cfg, 'work'), read(cfg, 'helper')
    assert texts(work)[-1] == 'Group request in work' and texts(helper)[-1] == 'Group request in helper'
    assert {m['lane'] for m in work['messages']} == {'work'} and all(m['local_only'] for m in work['messages'])
    assert {m['lane'] for m in helper['messages']} == {'business'}


def test_profiles_do_not_borrow_each_others_direct_chat(root):
    db = hermes_store(root, 'default')
    with_dm(db)
    db.close()
    db = hermes_store(root, 'business')
    Room(db).user('Business group message')
    db.close()
    ex = read(direct(root), 'business')
    assert texts(ex) == [] and ex['conversation_skips'] == {'group_no_direct_chat': 1}


def test_caps_and_lookback_still_hold(root):
    db = hermes_store(root, 'default')
    with_dm(db)
    g = Room(db)
    g.user('Months old', at=NOW - timedelta(days=60))
    for i in range(5):
        g.user(f'Recent invented group request {i}')
    db.close()
    cfg = direct(root)
    cfg['caps']['max_messages_per_store'] = 3
    first = read(cfg)
    assert texts(first) == ['Direct chat of dm1', 'Recent invented group request 0', 'Recent invented group request 1']
    second = read(cfg, watermark=first['high_water'])
    assert texts(second) == ['Recent invented group request 2', 'Recent invented group request 3',
                             'Recent invented group request 4']
    cfg['caps']['user_chars'] = 8
    assert texts(read(cfg))[1] == 'Recent i'


def test_legacy_group_opt_in_is_unchanged(root):
    db = hermes_store(root, 'default')
    g = Room(db)
    g.user('Unlabelled legacy group text', sender=OTHER)
    db.close()
    cfg = scfg(root, telegram_dm_only=False)
    assert texts(read(cfg)) == ['Unlabelled legacy group text']  # the old explicit opt-in keeps its old rules


def test_no_admission_text_is_kept_in_counts(root):
    db = hermes_store(root, 'default')
    with_dm(db)
    Room(db).user('Secret-looking invented words of another', sender=OTHER)
    db.close()
    ex = read(direct(root))
    assert 'Secret-looking' not in json.dumps(ex['counts'])
