# Synthetic test data only.
from test_brief_outlook import prepare, brief, world, MON, _event
from ruby import planning_policy
from ruby.collectors import reminders, base


def test_partial_pages_never_close():
    assert planning_policy._capped({}, base.coverage('todoist', True, 'incomplete_pages', 4))


def test_filtered_reminders_keep_raw_cap():
    r = reminders.collect({}, MON, almanac=lambda *a, **kw: {'reminders': [{'completed': True}] * 200})
    assert r.coverage['error'] == 'incomplete_pages'


def test_late_day_seven_events_in_brief(data_dir):
    prepare(data_dir)
    events = [_event('late', 'Evening concert', '2026-12-21T20:00:00-05:00')]
    _, tg = brief(MON, world([], events))
    assert 'Evening concert' in tg.texts()[0]
