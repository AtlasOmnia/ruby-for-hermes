"""A matching date or clock alone cannot identify an obligation."""
import pytest

from judge_helpers import task
from ruby.schedule_evidence import refusal
from test_schedule_refresh import pair


@pytest.mark.parametrize('text', [
    'Artwork has no deadline. Newsletter feedback is due today.',
    'Newsletter feedback is due today; artwork has no deadline.',
    'Artwork deadline is unknown, but newsletter feedback is due today.',
    'Artwork is not due today and newsletter feedback is due today.',
    'Artwork has no deadline — newsletter feedback is due today.',
])
def test_denial_does_not_exempt_other_claims(text):
    item = task(1, None, has_time=False, title='Newsletter feedback')
    assert refusal(text, item, [item]) == 'unconfirmed_deadline'


@pytest.mark.parametrize('text', [
    'Newsletter feedback is due today.',
    'Deadline for newsletter feedback is today.',
    'Item number 2 is due today.',
    'Item number 1 is due today and newsletter feedback is due today.',
    'Newsletter feedback and item number 1 are due today.',
    'Item number 1 is due today. Newsletter feedback is due today.',
])
def test_deadline_belongs_to_cited_item(text):
    item = task(1, '2026-11-24', title='Return item number 1')
    other = task(2, '2026-11-24', title='Newsletter feedback')
    assert refusal(text, item, [item, other]) == 'unconfirmed_deadline'


@pytest.mark.parametrize('text', [
    'Newsletter feedback is booked Monday at 7 pm.',
    'Monday at 7 pm is reserved for newsletter feedback.',
    'Dentist is booked Monday at 7 pm. Dinner is booked Monday at 7 pm.',
    'Dentist is booked Monday at 7 pm and dinner is reserved Monday at 7 pm.',
    'Dentist and dinner are booked Monday at 7 pm.',
])
def test_booking_belongs_to_cited_event(text):
    events = pair()
    assert refusal(text, events[0], events) == 'unconfirmed_reservation'


def test_shared_deadline_requires_both_citations_and_dates():
    first = task(1, '2026-11-24', title='Return item number 1')
    second = task(2, '2026-11-24', title='Newsletter feedback')
    text = 'Item number 1 and newsletter feedback are both due Tuesday.'
    assert refusal(text, first, [first, second]) == 'unconfirmed_deadline'
    refs = [second['ref']]
    assert refusal(text, first, [first, second], related_refs=refs) is None
    for change in [dict(due='2026-11-25'), dict(title='Artwork feedback'), dict(lane='work')]:
        records = [first, dict(second, **change)]
        assert refusal(text, first, records, related_refs=refs) == 'unconfirmed_deadline'


def test_supported_and_nonassertive_controls():
    events = pair()
    assert refusal('Dentist is booked Monday at 7 pm.', events[0], events) is None
    assert refusal('Monday at 7 pm is reserved for the dentist.', events[0], events) is None
    item = task(1, '2026-11-24', title='Return item number 1')
    assert refusal('Artwork is not due Monday, but item number 1 is due Tuesday.', item, [item]) is None
    assert refusal('Artwork has no deadline.', {}, []) is None
    scan = dict(source='session_scan', text='Send newsletter feedback.', due='2026-11-24')
    assert refusal('Newsletter feedback is due Tuesday.', scan, [scan]) is None

def test_next_weekday_needs_the_next_occurrence_and_the_cited_subject():
    from datetime import date
    item = dict(task(1, '2026-11-30', title='Renew library card'), _today=date(2026, 11, 23))
    text = 'Your library card renewal is due next Monday.'
    assert refusal(text, item, [item]) is None
    for due in ('2026-11-23', '2026-12-07', '2026-12-01'):
        assert refusal(text, dict(item, due=due), [item]) == 'unconfirmed_deadline'
    for wrong in ('gym card', 'library card 2', 'next library card'):
        assert refusal(text.replace('library card', wrong), item, [item]) == 'unconfirmed_deadline'


def test_date_only_does_not_confirm_a_time():
    item = task(1, '2026-11-30', title='Newsletter feedback')
    for when in ('at 12 am', 'at 00:00', 'morning', 'at 7 pm'):
        text = 'Newsletter feedback is due Monday ' + when
        assert refusal(text, item, [item]) == 'unconfirmed_deadline'
    timed = dict(item, due='2026-11-30T19:00:00-05:00', due_has_time=True)
    assert refusal(text, timed, [timed]) is None
    assert refusal(text, dict(timed, due_has_time=False), [timed]) == 'unconfirmed_deadline'


def test_conflict_does_not_exempt_deadline_even_if_title_contains_it():
    events = pair()
    events[1]['title'] = 'Feedback is due Monday'
    text = 'Dentist and feedback is due Monday overlap.'
    assert refusal(text, events[0], events) == 'unconfirmed_deadline'
    events = pair()
    text = 'You are double booked Monday at 7 pm. Newsletter feedback is due today.'
    assert refusal(text, events[0], events) == 'unconfirmed_deadline'


def test_backlog_age_and_original_date_must_hold_for_the_counted_tasks():
    from datetime import date
    first = dict(task(1, '2026-11-20', overdue=True), _today=date(2026, 11, 27))
    other = task(2, '2026-11-20', overdue=True)
    text = 'Two chores are a week overdue; they were due on 2026-11-20.'
    assert refusal(text, first, [first, other]) is None
    for change in [dict(due='2026-11-19'), dict(lane='work'), dict(source='dream_connect'), dict(overdue=False)]:
        assert refusal(text, first, [first, dict(other, **change)]) == 'unconfirmed_deadline'
    assert refusal(text.replace('11-20', '11-19'), first, [first, other]) == 'unconfirmed_deadline'


@pytest.mark.parametrize('hour,clock', [(19, '7 p.m.'), (7, '7 a.m.')])
def test_clock_keeps_trailing_qualifiers(hour, clock):
    from datetime import date
    today = date(2026, 11, 23)
    start = f'2026-11-23T{hour:02d}:00:00-05:00'
    item = dict(task(1, start, title='Newsletter feedback'), _today=today)
    event = dict(pair()[0], start=start, _today=today)
    for record, phrase, reason in [(event, 'Dentist is booked', 'unconfirmed_reservation'),
                                   (item, 'Newsletter feedback is due', 'unconfirmed_deadline')]:
        claim = f'{phrase} at {clock}'
        for suffix in ['', ' Monday.', ' today.', ' Actually, today.', ' Artwork has no deadline.']:
            assert refusal(claim + suffix, record, [record]) is None
        for suffix in [' Tuesday.', ' tomorrow.', ' for artwork.', ' Actually, tomorrow.', ' 2026-11-24.']:
            assert refusal(claim + suffix, record, [record]) == reason
        plain = claim.replace('.', '') + '.'
        assert refusal(plain + ' Actually, tomorrow.', record, [record]) == reason
        assert refusal(plain + ' For artwork.', record, [record]) == reason


def test_overdue_requires_positive_status_for_individual_and_summary():
    item = task(1, '2026-11-24T19:00:00-05:00', title='Newsletter feedback')
    for text in ['Newsletter feedback is overdue.', 'One overdue task.']:
        for status in [False, None, 'false']:
            row = dict(item, overdue=status)
            assert refusal(text, row, [row]) == 'unconfirmed_deadline'
        late = dict(item, overdue=True)
        assert refusal(text, late, [late]) is None
