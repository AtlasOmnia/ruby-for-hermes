"""Cancellation subjects only affect calendar presentation in the morning."""
import pytest

from test_brief_outlook import MON, TASKS, _event, _task, brief, n_shown, prepare, world


@pytest.mark.parametrize("subject", ["Canceled:", "cancelled:", " CANCELLED :"])
def test_calendar_notices_stay_out_of_prompt_and_week(data_dir, subject):
    prepare(data_dir)
    events = [_event("a", subject + " Studio visit", "2026-12-14T09:30:00-05:00"),
              _event("b", subject + " Winter tour", "2026-12-16T12:00:00-05:00"),
              _event("c", "Canceled orders review", "2026-12-16T14:00:00-05:00"),
              _event("d", "Design workshop", "2026-12-14T13:00:00-05:00")]
    tasks = [TASKS[0], _task("refund", "Canceled: request refund", "2026-12-17")]
    model, channel = brief(MON, world(tasks, events), [("todoist:t1", "Return the drill today.")])
    text, = channel.texts()
    prompt = model.rhythm_user()
    assert "Design workshop" in prompt and "Studio visit" not in prompt
    assert "Winter tour" not in text and "Canceled orders review" in text
    assert "Canceled: request refund" in text and n_shown(data_dir) == 2
