"""Calendar evidence through both collectors, using offline provider responses."""
import pytest

from conftest import et
from judge_helpers import cal, task
from ruby.collectors import calendar, google_calendar
from ruby.schedule_evidence import refusal


NOW = et(2026, 11, 27, 9)
START = '2026-11-27T19:00:00-05:00'
END = '2026-11-27T20:00:00-05:00'
NAMED = 'The launch poster and newsletter feedback overlap Friday at 7 pm.'
GENERIC = 'You have two meetings at the same time Friday.'


def event(key, title, **flags):
    return cal(key, START, end=END, title=title, **flags)


@pytest.mark.parametrize('claim', [NAMED, 'Launch poster conflicts with newsletter feedback.',
                                   'Dentist and newsletter feedback overlap Friday.',
                                   'You are double booked for the launch poster and newsletter feedback.'])
def test_names_must_describe_this_pair(claim):
    a = event('a', 'Dentist', status='confirmed')
    b = event('b', 'Dinner', confirmed=True)
    assert refusal(claim, a, [a, b]) == 'unconfirmed_conflict'


@pytest.mark.parametrize('claim', [NAMED, GENERIC, 'You are double booked Friday at 7 pm.',
                                   'Launch poster conflicts with newsletter feedback.'])
def test_confirmed_pair(claim):
    a = event('a', 'Launch poster', confirmed=True)
    b = event('b', 'Newsletter feedback', status='confirmed')
    assert refusal(claim, a, [a, b]) is None
    assert refusal(claim, a, [a]) == 'unconfirmed_conflict'


@pytest.mark.parametrize('flags', [{}, {'confirmed': 1}, {'confirmed': 'yes'}, {'status': 'tentative'},
    {'confirmed': True, 'status': 'cancelled'}, {'status': 'confirmed', 'confirmed': False},
    {'status': 'confirmed', 'cancelled': True}, {'status': 'confirmed', 'tentative': True}])
def test_positive_evidence_required_on_each_side(flags):
    a = event('a', 'Launch poster', **flags)
    b = event('b', 'Newsletter feedback', status='confirmed')
    assert refusal('Friday at 7 pm is booked.', a, [a]) == 'unconfirmed_reservation'
    for item in (a, b):
        assert refusal(NAMED, item, [a, b]) == 'unconfirmed_conflict'


@pytest.mark.parametrize('text', ['Want to set aside Friday evening for feedback?', 'Nothing is booked yet.'])
def test_not_a_booking(text):
    item = {'source': 'dream_connect'}
    assert refusal(text, item, [item]) is None
    assert refusal(text + ' Friday is booked.', item, [item]) == 'unconfirmed_reservation'


def test_deadline_after_dash():
    item = task(8, '2026-11-27', title='Feedback')
    assert refusal('Feedback deadline — Thursday.', item, [item]) == 'unconfirmed_deadline'
    assert refusal('Feedback deadline — Friday.', item, [item]) is None


def collect(provider, extra):
    rows: list[dict] = [dict(id='a', title='Launch poster', start=START, end=END, status='confirmed'),
            dict(id='b', title='Newsletter feedback', start=START, end=END, **extra)]
    if provider == 'google':
        for row in rows:
            row['summary'] = row.pop('title')
            for key in ('start', 'end'):
                row[key] = {'dateTime': row[key]}
        cfg = dict(provider='hermes', account='fixture', connector_lane='personal', timeout_s=30)
        result = google_calendar.collect(cfg, NOW, read=lambda *a, **kw: {'items': rows})
    else:
        result = calendar.collect({'unmapped_lane': 'personal'}, NOW, almanac=lambda *a, **kw: {'events': rows})
    assert result.coverage['ok']
    return result.records


@pytest.mark.parametrize('provider', ['google', 'almanac'])
@pytest.mark.parametrize('extra, supported', [({}, False), ({'status': 'confirmed'}, True),
    ({'status': 'tentative'}, False), ({'status': 'cancelled'}, False), ({'status': 'unknown'}, False),
    ({'status': 'confirmed', 'cancelled': True}, False), ({'status': 'confirmed', 'tentative': True}, False)])
def test_provider_confirmation(provider, extra, supported):
    records = collect(provider, extra)
    a = next(r for r in records if r['event_id'] == 'a')
    assert refusal(NAMED, a, records) == (None if supported else 'unconfirmed_conflict')


@pytest.mark.parametrize('answer', ['accepted', 'tentative', 'needsAction', 'declined'])
def test_google_self_response(answer):
    records = collect('google', {'status': 'confirmed', 'attendees': [{'self': True, 'responseStatus': answer}]})
    a = next(r for r in records if r['event_id'] == 'a')
    assert refusal(NAMED, a, records) == (None if answer == 'accepted' else 'unconfirmed_conflict')
