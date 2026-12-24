"""Calendar results ride the next ordinary send, not a separate message. Invented in-memory journal only."""
import json
import sqlite3
from types import SimpleNamespace

import pytest
from ruby import sender, provider_runtime


@pytest.fixture
def notice_world(tmp_path, monkeypatch):
    data = tmp_path / 'profiles/ruby/workspace'
    data.mkdir(parents=True, mode=0o700)
    manifest = tmp_path / 'profiles/ruby-calendar/workspace/calendar-manifest.json'
    manifest.parent.mkdir(parents=True, mode=0o700)
    manifest.write_text('{}')
    conn = sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE day_events(id INTEGER PRIMARY KEY, request_id TEXT, status TEXT, kind TEXT, shadow INTEGER, outcome TEXT, action TEXT)')
    for n, status in enumerate(('executed', 'failed', None), 1):
        conn.execute('INSERT INTO day_events VALUES (?,?,?, ?,0,?,?)', (n, 'missing-response-'+str(n), status, 'request', 'requested', 'calendar.block.create'))
    monkeypatch.setattr(sender, '_service_stop_dir', lambda *a: None)
    monkeypatch.setattr(sender, '_firewall_refusal', lambda *a: None)
    monkeypatch.setattr(provider_runtime, 'messages_fenced', lambda *a: False)
    sent = []
    def transport(url, body, timeout):
        sent.append(body['text'])
        return 200, json.dumps({'ok': True, 'result': {'message_id': len(sent), 'chat': {'id': 424242}}}).encode()
    yield conn, data, manifest, sent, transport
    conn.close()


def send(world, text='Ordinary check-in.'):
    conn, data, _, _, transport = world
    return sender.send_text(sender.Credentials('synthetic-not-a-token', '424242'), text, transport, data=data, conn=conn)


def test_next_ordinary_message_contains_verified_and_uncertain_counts_once(notice_world):
    conn, _, _, sent, _ = notice_world
    assert send(notice_world).confirmed
    assert len(sent) == 1
    assert sent[0] == 'Ordinary check-in.\n\nCalendar update: 1 change confirmed; 1 change could not be confirmed.'
    assert send(notice_world, 'Second ordinary message.').confirmed
    assert sent[-1] == 'Second ordinary message.'
    assert conn.execute('PRAGMA user_version').fetchone()[0] == 0


def test_existing_setup_without_optional_profile_is_byte_unchanged_and_creates_nothing(notice_world):
    conn, _, manifest, sent, _ = notice_world
    manifest.unlink()
    assert send(notice_world).confirmed
    assert sent == ['Ordinary check-in.']
    assert conn.execute("SELECT name FROM sqlite_master WHERE name='calendar_result_notices'").fetchall() == []


def test_known_no_send_does_not_consume_notice(notice_world, monkeypatch):
    monkeypatch.setattr(sender, '_firewall_refusal', lambda *a: 'firewall:held')
    assert send(notice_world).state == 'held'
    assert notice_world[3] == []
    monkeypatch.setattr(sender, '_firewall_refusal', lambda *a: None)
    assert send(notice_world).confirmed
    assert 'Calendar update:' in notice_world[3][0]


def test_notice_never_cuts_text_or_exceeds_message_limit(notice_world):
    text = 'x' * sender.MAX_TEXT
    assert send(notice_world, text).confirmed
    assert notice_world[3] == [text]
    assert send(notice_world).confirmed
    assert 'Calendar update:' in notice_world[3][-1]
