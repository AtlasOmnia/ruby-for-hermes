# Synthetic test data only.
from test_brief_outlook import MON, EVENTS, _approve, brief, prepare, world
from ruby.collectors import base
from ruby import planning_learn


def test_approved_incomplete_flag_in_daily_brief(data_dir):
    prepare(data_dir)
    _approve(data_dir, 'incomplete_unflagged', {'source': 'todoist'})
    collectors = world([], EVENTS)
    collectors['todoist'] = lambda *a: base.failed('todoist', 'timeout')
    _, transport = brief(MON, collectors)
    text, = transport.texts()
    assert text.count(planning_learn.flag_text(['todoist'])) == 1
    assert 'timeout' not in text
