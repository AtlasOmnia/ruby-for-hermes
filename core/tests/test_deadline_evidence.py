"""Deadline evidence belongs to an obligation, not its entire message."""
import json
from datetime import date, datetime, timezone

import pytest

from ruby import extract, scan_tick, store
from session_fixtures import db_for, make_root
from test_extract import FakeRouter, cfg, ok

FRI = '2026-11-27'


@pytest.mark.parametrize('message, expected', [
    ('Newsletter due Friday. Feedback after two editions.', None),
    ('Feedback due Friday. No deadline for artwork.', FRI),
    ('The newsletter is due to launch Friday. Feedback after two editions.', None),
    ('Artwork due Friday. Send newsletter feedback after two editions.', None),
    ('Send artwork by Friday; send newsletter feedback later.', None),
    ('Artwork due Friday, but newsletter feedback due Monday.', None),
    ('Artwork feedback due Friday. Newsletter feedback due Monday.', None),
    ('Feedback due Friday and artwork due Monday.', FRI),
    ('Newsletter feedback is not due Friday.', None),
    ('Newsletter feedback due November 27, 2026.', FRI),
    ('Send newsletter feedback by Nov. 27th.', FRI),
    ('Newsletter feedback deadline: 27 November 2026.', FRI),
    ('Feedback due Friday, November 20.', None),
    ('Newsletter starts November 27. Feedback after two editions.', None),
    ('Feedback due tomorrow.', FRI),
    ('Feedback due today.', None),
])
def test_obligation(message, expected):
    batch = dict(today=date(2026, 11, 26), messages=[dict(
        message_ref='a', session_ref='s', profile='default', lane='personal', local_only=False, text=message)])
    raw = dict(kind='deadline', text='Send newsletter feedback.', due=FRI, confidence=.9, message_ref='a')
    items, rejected = extract.parse_items({'items': [raw]}, batch)
    assert not rejected
    assert items[0]['due'] == items[0]['confirmed_due'] == expected
    assert items[0]['kind'] == ('deadline' if expected else 'want')


def test_scan_uses_local_today_for_prompt_and_proof(tmp_path, data_dir):
    now = datetime(2026, 11, 28, 2, tzinfo=timezone.utc)
    root = make_root(tmp_path)
    db = db_for(root, 'default')
    session = db.session(source='tui', started=now.replace(hour=0))
    db.msg(session, 'user', 'Newsletter feedback is due today. Please include details on both issues.',
           now.replace(hour=1))
    db.close()
    router = FakeRouter(lambda payload: ok([dict(kind='deadline', text='Give feedback on the newsletter.',
        due=FRI, confidence=.9, message_ref=payload['messages'][0]['ref'])]))
    conn = store.open_store(data_dir)
    try:
        scan_tick.run_scan(conn, cfg(root), router, now)
        assert router.payloads[0]['today'] == FRI
        row = conn.execute('SELECT due, payload FROM candidates').fetchone()
        assert row['due'] == json.loads(row['payload'])['confirmed_due'] == FRI
    finally:
        conn.close()
