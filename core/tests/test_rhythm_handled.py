"""Daily Rhythm x handling markers: an item the user told Ruby is done / being handled (``ruby.handling``) must not come
back in the morning brief, the midday check or the wrap-up's "slid" list, while unrelated items stay, an item the
source really completed still shows under "Done:", a reopened item returns, and a 👍 is never treated as completion.
Everything here is invented; the router and Telegram are fakes."""
from __future__ import annotations

import pytest

from conftest import et
from judge_helpers import task
from rhythm_helpers import Routed, q, rdoc, run, setup
from send_helpers import CHAT, FakeTelegram
from ruby import feedback, handling, store

MON = (2026, 11, 23)
TUE = (2026, 11, 24)
TASK = task(1, "2026-11-23", title="Renew library card")
TASK2 = task(2, "2026-11-23", title="Return the drill")
TASK4 = task(4, "2026-11-23", title="Water the plants")


def _mark(data, ref, at, state="done"):
    conn = store.open_store(data)
    try:
        return handling.mark(conn, ref, now=at, state=state, source="chat", require_known=False)
    finally:
        conn.close()


def _runs(data):
    return q(data, "SELECT * FROM rhythm_runs ORDER BY id")


@pytest.mark.parametrize("state", ["done", "doing"])
def test_brief_leaves_out_a_handled_task_and_keeps_the_unrelated_one(data_dir, state):
    setup(data_dir)
    _mark(data_dir, "todoist:1", et(*MON, 7, 30), state=state)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:2", "The drill return is due today.")])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK, TASK2]}, r, tg)
    user = r.rhythm_user()
    assert "todoist:1" not in user          # handled: never shown to the brief's model
    assert "todoist:2" in user              # unrelated: kept
    assert tg.texts()[-1] == "[R1] Morning brief\n• The drill return is due today."


def test_wrap_does_not_list_a_handled_task_as_slid(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[
        rdoc("brief", [("todoist:1", "Library card renewal is due today."),
                       ("todoist:2", "The drill return is due today.")]),
        rdoc("wrap", [("todoist:2", "The drill return is still open.")])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK, TASK2]}, r, tg)
    _mark(data_dir, "todoist:1", et(*MON, 10, 0))   # "done" in chat; the task is still open in Todoist
    run(et(*MON, 14, 30), {"todoist": [TASK, TASK2]}, r, tg)
    user = r.rhythm_user()
    assert "todoist:1" not in user and "todoist:2" in user
    assert tg.texts()[-1] == "[R2] Wrap-up\nSlid:\n• The drill return is still open."


def test_wrap_still_lists_a_task_the_source_completed_as_done(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[
        rdoc("brief", [("todoist:1", "Library card renewal is due today.")]),
        rdoc("wrap", [("todoist:1", "Library card renewal is off the list.")])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK, TASK2]}, r, tg)
    _mark(data_dir, "todoist:1", et(*MON, 10, 0))
    run(et(*MON, 14, 30), {"todoist": [TASK2]}, r, tg)      # really completed: gone from Todoist
    assert '"wrap_status": "done"' in r.rhythm_user()
    assert tg.texts()[-1].startswith("[R2] Wrap-up\nDone:\n• Library card renewal is off the list.")


def test_midday_leaves_out_a_handled_change_and_keeps_the_unrelated_one(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")]),
                            rdoc("midday", [("todoist:4", "Watering the plants is new today.")])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg)
    _mark(data_dir, "todoist:2", et(*MON, 10, 0))
    run(et(*MON, 11, 30), {"todoist": [TASK, TASK2, TASK4]}, r, tg)  # todoist:2 and :4 are new since the brief
    user = r.rhythm_user()
    assert "todoist:2" not in user and "todoist:4" in user
    assert tg.texts()[-1] == "[R2] Midday check\n• Watering the plants is new today."


def test_reopened_task_comes_back_in_the_next_brief(data_dir):
    setup(data_dir)
    _mark(data_dir, "todoist:1", et(*MON, 7, 30))
    tg = FakeTelegram()
    run(et(*MON, 10, 0), {"todoist": [TASK2]}, Routed(), tg)       # completed: the tick releases the marker
    assert [x["cleared_by"] for x in q(data_dir, "SELECT cleared_by FROM handling")] == ["gone"]
    r = Routed(rhythm_docs=[rdoc("brief", [])])
    run(et(*TUE, 8, 0), {"todoist": [TASK, TASK2]}, r, tg)          # reopened in Todoist
    assert "todoist:1" in r.rhythm_user()


def test_cleared_marker_puts_the_task_back_in_the_brief(data_dir):
    setup(data_dir)
    _mark(data_dir, "todoist:1", et(*MON, 7, 0))
    conn = store.open_store(data_dir)
    try:
        assert handling.clear(conn, "todoist:1", now=et(*MON, 7, 30)) == 1   # "it's not done after all"
    finally:
        conn.close()
    r = Routed(rhythm_docs=[rdoc("brief", [])])
    run(et(*MON, 8, 0), {"todoist": [TASK, TASK2]}, r, FakeTelegram())
    assert "todoist:1" in r.rhythm_user()


def test_thumbs_up_on_the_brief_is_not_completion(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[
        rdoc("brief", [("todoist:1", "Library card renewal is due today.")]),
        rdoc("wrap", [("todoist:1", "Library card renewal is still open.")])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg)
    brief = _runs(data_dir)[0]
    conn = store.open_store(data_dir)
    try:
        out = feedback.record_reaction(conn, chat_id=CHAT, message_id=brief["message_id"], emojis=["👍"],
                                       now=et(*MON, 9, 0))
        assert out["target"] == "rhythm" and out["label"] == "useful"
        assert not handling.active(conn, et(*MON, 9, 0))          # a 👍 writes no handling marker
    finally:
        conn.close()
    run(et(*MON, 14, 30), {"todoist": [TASK]}, r, tg)
    assert '"wrap_status": "open"' in r.rhythm_user()
    assert tg.texts()[-1] == "[R2] Wrap-up\nSlid:\n• Library card renewal is still open."
