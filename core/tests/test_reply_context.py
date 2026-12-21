"""Synthetic iMessage deliveries, real inbound plugin and question store."""
from datetime import timedelta

import pytest

from imsg_helpers import write_binding
from test_imsg_channel import T0, _deliver, _ev, _hook, _offer, grants, world
from ruby import questions, store

ARC = 'Have you already moved your Arc setup to Dia?'
LISTINGS = 'Should we remove the old address from Yelp?'
NOW = T0 + timedelta(minutes=2)


@pytest.fixture
def chat(world, monkeypatch):
    write_binding(world.home, world.fake)
    conn = store.open_store(world.data)
    try:
        for i, text in enumerate((LISTINGS, ARC), 1):
            ref = f'todoist:{i}'
            world.fake.set({'send': {'ok': f'G-{i}'}})
            oid = _offer(conn, text, ref)
            conn.execute("UPDATE offers SET kind='question' WHERE id=?", (oid,))
            questions.record_asked(conn, offer_id=oid, text=text, item_ref=ref, lane='personal',
                                   category='preference', topic=f'topic-{i}', shadow=False, now=T0)
            assert _deliver(conn, world, oid) == 'confirmed'
        yield conn, _hook(world, monkeypatch)
    finally:
        conn.close()


def states(conn):
    return [r[0] for r in conn.execute('SELECT state FROM questions ORDER BY id')]


def dispatch(hook, text='What’s this about', target='G-2', mid='IN-0'):
    event = _ev(text, reply_to=target, mid=mid)
    assert hook.call(event, NOW) is None
    return event


def test_incident_target(chat):
    conn, hook = chat
    event = dispatch(hook)
    assert ARC in (getattr(event, 'reply_to_text', None) or ''), hook.mod.pre_llm_call()
    assert event.text == 'What’s this about'


def test_incident_learning(chat):
    conn, hook = chat
    dispatch(hook)
    assert states(conn) == ['asked', 'asked']
    assert conn.execute('SELECT count(*) FROM learned_facts').fetchone()[0] == 0

@pytest.mark.parametrize('text', ['Why now?', 'Tell me more', 'I think so, what do you mean?',
                                  'I want more information about Dia', 'Yes but explain first',
                                  'What do you recommend', 'Maybe', 'Can you show me how'])
def test_intent_discussion(chat, world, text):
    conn, hook = chat
    assert ARC in dispatch(hook, text).reply_to_text
    assert states(conn) == ['asked', 'asked'] and not grants(world.root)
    assert not conn.execute('SELECT id FROM learned_facts').fetchall()
    assert not conn.execute("SELECT id FROM offers WHERE state!='confirmed'").fetchall()


@pytest.mark.parametrize('text', ['Not yet', 'I already moved everything to Dia', 'I’ve already moved everything'])
def test_intent_answer_once(chat, world, text):
    conn, hook = chat
    assert ARC in dispatch(hook, text).reply_to_text
    assert states(conn) == ['asked', 'answered']
    dispatch(hook, text)
    facts = conn.execute('SELECT fact FROM learned_facts').fetchall()
    assert len(facts) == 1 and facts[0][0].endswith(text) and not grants(world.root)
    assert ARC in dispatch(hook, 'Why now?', mid='next').reply_to_text


def test_target_outside_window_and_thread_switch(chat):
    conn, hook = chat
    abandoned = dispatch(hook, target='G-1')
    for i in range(7):
        oid = _offer(conn, f'New nudge {i}', f'todoist:{100+i}')
        conn.execute("UPDATE offers SET state='confirmed' WHERE id=?", (oid,))
    assert LISTINGS not in hook.mod.pre_llm_call()['context']
    follow = dispatch(hook, 'What would I lose?', mid='next')
    switch = dispatch(hook, 'Why now?', 'G-1', 'third')
    assert LISTINGS in abandoned.reply_to_text and LISTINGS in switch.reply_to_text
    assert ARC in follow.reply_to_text and LISTINGS not in follow.reply_to_text
    assert states(conn) == ['asked', 'asked']


def test_thread_parent_without_verified_ancestry(chat, world):
    from ruby import sender
    from ruby.imsgcore import ledger
    conn, hook = chat
    cfg = sender.imsg_binding(world.home)
    db = ledger.open_ledger(cfg.ledger)
    try:
        ledger.register_owned(db, guid='G-chat', owner=cfg.owner, chat_guid=cfg.chat_guid,
                              intent_id=None, correlation='chat', now=NOW)
    finally:
        db.close()
    event = dispatch(hook, 'What would I lose?', 'G-chat')
    assert 'Ask which message' in event.reply_to_text and ARC not in event.reply_to_text
    assert states(conn) == ['asked', 'asked'] and not grants(world.root)


def test_target_foreign_or_unknown(chat):
    conn, hook = chat
    for event in (_ev('Yes', reply_to='G-2', user='other'), _ev('Yes', reply_to='G-2', chat='other'),
                  _ev('Yes', reply_to='G-unknown')):
        assert hook.call(event, NOW)['action'] == 'skip'
        assert not getattr(event, 'reply_to_text', None)
    assert states(conn) == ['asked', 'asked']


def test_intent_relay(chat):
    conn, _ = chat
    oid = conn.execute('SELECT max(offer_id) FROM questions').fetchone()[0]
    assert questions.answer_for_offer(conn, oid, 'What’s this about', NOW) is None
    assert states(conn) == ['asked', 'asked']
    assert questions.answer_for_offer(conn, oid, 'Not yet', NOW)


def test_target_conflict_cannot_answer(chat):
    conn, hook = chat
    conn.execute("UPDATE deliveries SET message_ref='G-2'")
    assert 'unverified' in dispatch(hook, 'Not yet').reply_to_text
    assert states(conn) == ['asked', 'asked']


def test_intent_telegram_observer(chat):
    from test_questions import event
    from send_helpers import CHAT
    conn, hook = chat
    conn.execute("UPDATE deliveries SET chat_id=?, transport='telegram'", (CHAT,))
    assert hook.call(event(CHAT, 'G-2', 'Tell me more'), NOW) is None
    assert states(conn) == ['asked', 'asked']
    assert hook.call(event(CHAT, 'G-2', 'Not yet'), NOW) is None
    assert states(conn) == ['asked', 'answered']

@pytest.mark.parametrize('text', ['I want to discuss Dia first', 'I need to understand Dia',
                                  'I moved house last week', 'Done?', 'On it?', 'I moved to another city'])
def test_discussion_never_marks_handled(chat, text):
    from ruby import handling
    conn, hook = chat
    dispatch(hook, text)
    assert not handling.active(conn, NOW)
    assert states(conn) == ['asked', 'asked']
    assert not conn.execute('SELECT id FROM learned_facts').fetchall()


@pytest.mark.parametrize('text', ['No, I am still using Arc', 'I have not moved to Dia',
                                  'Yes, I switched last week'])
def test_intent_natural_answers(chat, text):
    conn, hook = chat
    dispatch(hook, text)
    assert states(conn) == ['asked', 'answered']
    assert conn.execute('SELECT fact FROM learned_facts').fetchone()[0].endswith(text)


def test_open_choice_needs_a_choice(chat):
    conn, hook = chat
    conn.execute("UPDATE offers SET text='Which browser do you use now?'")
    dispatch(hook, 'Yes')
    assert states(conn) == ['asked', 'asked']

@pytest.mark.parametrize('relay', [True, False])
@pytest.mark.parametrize('prompt, reply, captured', [
    (ARC, 'I moved my Arc setup to Dia', True),
    (ARC, 'I moved my office furniture to Dia', False),
    ('Which browser do you use now?', 'Dia', True),
    ('Which browser do you use now?', 'I use Dia', True),
    ('Which browser do you use now?', 'Help', False),
    ('Which browser do you use now?', 'Maybe Dia', False),
    ('Which browser do you use now?', 'Done?', False),
    ('Which editor do you prefer, Vim or Emacs?', 'Emacs', True),
])
def test_answer_shape(chat, prompt, reply, captured, relay):
    from ruby import handling
    conn, hook = chat
    oid = conn.execute('SELECT max(offer_id) FROM questions').fetchone()[0]
    conn.execute('UPDATE offers SET text=? WHERE id=?', (prompt, oid))
    if relay:
        questions.answer_for_offer(conn, oid, reply, NOW)
    else:
        dispatch(hook, reply)
    assert states(conn) == ['asked', 'answered' if captured else 'asked']
    facts = conn.execute('SELECT fact FROM learned_facts').fetchall()
    assert len(facts) == int(captured)
    if captured:
        assert facts[0][0].endswith(reply)
    assert not handling.active(conn, NOW)
