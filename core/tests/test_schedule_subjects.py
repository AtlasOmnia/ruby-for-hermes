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
