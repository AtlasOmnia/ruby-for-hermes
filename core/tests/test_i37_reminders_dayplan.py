"""Issue #37: ``tomorrow`` in an accepted plan moves an Apple Reminders task through ruby-hands only with its own
permission; a read-only list (or Reminders without it) only leaves today's plan, and Ruby never says a date changed
before Hands answered ``executed``. Invented world; Telegram and the hands queue are fakes / temp dirs."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from dayplan_helpers import CCFG, Routed, World, blocks, events, item, pin_check_in_style, q, run, setup, t
from judge_helpers import FETCHED
from send_helpers import CHAT, FakeTelegram
from ruby.collectors import base

REMINDERS_ONLY = {k: v for k, v in CCFG.items() if k != "todoist"}
RID = "4A1B2C3D-0000-4000-8000-00000000AA01"


@pytest.fixture
def queues(tmp_path, monkeypatch):
    from ruby.hands import queue as hqueue
    calq, handq = tmp_path / "ruby-requests", tmp_path / "hands-queue"
    hqueue.ensure(calq)
    hqueue.ensure(handq)
    monkeypatch.setenv("RUBY_CALENDAR_QUEUE", str(calq))
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(handq))
    return calq, handq


def reminder(rid, title, lane="personal"):
    return base.record(lane, "reminders", f"reminder:{rid}", FETCHED, title=title, due="2026-11-23",
                       due_has_time=False, overdue=False)


def conn_of(data_dir):
    from ruby import store
    return store.open_store(data_dir)


def reply(data_dir, message_id, text, now, msg):
    from ruby import feedback
    conn = conn_of(data_dir)
    try:
        return feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private",
                                             from_bot=False, reply_to_message_id=message_id, text=text, now=now,
                                             sender_id=CHAT, allowed_users={CHAT}, message_id=msg)
    finally:
        conn.close()


def accepted_day(data_dir, lane="personal", permitted=False):
    from ruby import dayplan, task_changes
    setup(data_dir, dayplan_mode=None)
    (data_dir / "collectors.json").write_text(json.dumps(REMINDERS_ONLY))
    dayplan.set_mode(data_dir, "live", by="test", now=t(12, day=20))
    pin_check_in_style(data_dir)
    if permitted:
        task_changes.set_permitted(data_dir, "reminders", True, by="test", now=t(12, day=20))
    w = World()
    w.add(reminder(RID, "Water the plants", lane=lane))
    tg = FakeTelegram()
    r = Routed(plans=[{"items": [item(f"reminder:{RID}", 30)]}])
    run(t(8, 0), w, r, tg)
    offer = [e for e in events(data_dir, "ping", ping_kind="plan_offer") if e["outcome"] == "sent"][0]
    assert reply(data_dir, offer["message_id"], "go", t(8, 5), "901")["accepted"] is True
    end = blocks(data_dir)[0]["end"]
    from datetime import datetime
    at = datetime.fromisoformat(end).astimezone(t(0).tzinfo)
    at = at + timedelta(minutes=(30 - at.minute % 30) % 30)
    run(at, w, r, tg)
    check = [e for e in events(data_dir, "ping", ping_kind="end_check") if e["outcome"] == "sent"][0]
    return check, at


def hands_docs(handq):
    return [json.loads(p.read_text()) for p in sorted((handq / "incoming").glob("*.json"))]


def test_tomorrow_without_permission_only_leaves_todays_plan(data_dir, queues):
    _calq, handq = queues
    check, at = accepted_day(data_dir)
    out = reply(data_dir, check["message_id"], "move it to tomorrow", at + timedelta(minutes=2), "902")
    assert out["kind"] == "push_tomorrow" and "was not changed" in out["confirm"]
    assert hands_docs(handq) == []
    req = [e for e in events(data_dir, "request") if e["action"] == "todoist.reschedule" and e["target"] == "reminders"]
    assert [(e["outcome"], e["code"]) for e in req] == [("skipped", "not_permitted")]
    assert blocks(data_dir)[0]["state"] == "pushed"


def test_tomorrow_with_permission_asks_hands_for_exactly_the_next_day(data_dir, queues):
    from ruby.hands import protocol, reminders
    _calq, handq = queues
    check, at = accepted_day(data_dir, permitted=True)
    out = reply(data_dir, check["message_id"], "move it to tomorrow", at + timedelta(minutes=2), "902")
    assert out["kind"] == "push_tomorrow" and "I asked to move it to tomorrow" in out["confirm"]   # asked, not done
    docs = hands_docs(handq)
    assert len(docs) == 1 and docs[0]["action_type"] == "reminders.reschedule"
    assert docs[0]["params"]["tasks"] == [{"id": RID, "seen": reminders.fingerprint("Water the plants", "2026-11-23"),
                                           "due_date": "2026-11-24"}]
    assert protocol.validate_request(docs[0], at + timedelta(minutes=3)) == (True, "ok")
    assert list((handq / "grants").glob("*.json")), "the user's reply is the grant"
    # Hands answers; only then is the day change recorded as executed (with its undo token)
    from ruby.hands import queue as hqueue
    rid = docs[0]["request_id"]
    hqueue.write_response(handq, rid, protocol.response(rid, status="executed", code="ok", ok=True,
                                                        result_ref="reminders:1", undo_token="u" * 32,
                                                        undo_expires_at="2026-11-24T20:00:00+00:00",
                                                        counts={"tasks": 1, "written": 1},
                                                        now=at + timedelta(minutes=4)))
    from ruby.dayplan import driver
    conn = conn_of(data_dir)
    try:
        driver.collect(conn, data_dir, at + timedelta(minutes=5))
        conn.commit()
    finally:
        conn.close()
    req = [e for e in events(data_dir, "request") if e["action"] == "todoist.reschedule" and e["target"] == "reminders"][0]
    assert (req["outcome"], req["status"], req["undo_token"]) == ("requested", "executed", "u" * 32)


def test_a_work_reminder_never_reaches_hands(data_dir, queues):
    _calq, handq = queues
    check, at = accepted_day(data_dir, lane="work", permitted=True)
    reply(data_dir, check["message_id"], "tomorrow", at + timedelta(minutes=2), "902")
    assert hands_docs(handq) == []
    req = [e for e in events(data_dir, "request") if e["action"] == "todoist.reschedule" and e["target"] == "reminders"]
    assert all(e["outcome"] != "requested" for e in req)


def test_a_read_only_list_is_never_asked_to_change(data_dir, queues, monkeypatch):
    """TickTick / Kanban / an invented list: ``tomorrow`` leaves today's plan and nothing leaves Ruby."""
    import dataclasses
    import functools
    from ruby import dayplan, snapshot, task_sources
    from test_dayplan_tasklists import KANBAN, NO_LEGACY, Board, bind, label
    _calq, handq = queues
    setup(data_dir, dayplan_mode=None)
    (data_dir / "collectors.json").write_text(json.dumps(NO_LEGACY))
    dayplan.set_mode(data_dir, "live", by="test", now=t(12, day=20))
    pin_check_in_style(data_dir)
    board = Board({"truncated": False, "tasks": [{"id": "t_0000000a", "title": "Draft the garden plan",
                                                  "status": "todo"}]})
    monkeypatch.setattr(snapshot, "build", functools.partial(
        snapshot.build, task_binding=bind(dataclasses.replace(KANBAN), task_sources.HERMES_KANBAN_KEY, board)))
    src = label(task_sources.HERMES_KANBAN_KEY)
    from ruby.dayplan import tasklist
    tg = FakeTelegram()
    r = Routed(plans=[{"items": [item(f"{src}:t_0000000a", 30)]}])
    run(t(8, 0), World(), r, tg)
    conn = conn_of(data_dir)
    try:
        tasklist.pick(conn, [f"{src}:t_0000000a"], local_date="2026-11-23", now=t(8, 10))
        conn.commit()
    finally:
        conn.close()
    run(t(8, 30), World(), r, tg)
    offer = [e for e in events(data_dir, "ping", ping_kind="plan_offer") if e["outcome"] == "sent"][0]
    reply(data_dir, offer["message_id"], "go", t(8, 35), "901")
    from datetime import datetime
    at = datetime.fromisoformat(blocks(data_dir)[0]["end"]).astimezone(t(0).tzinfo)
    at = at + timedelta(minutes=(30 - at.minute % 30) % 30)
    run(at, World(), r, tg)
    check = [e for e in events(data_dir, "ping", ping_kind="end_check") if e["outcome"] == "sent"][0]
    out = reply(data_dir, check["message_id"], "move it to tomorrow", at + timedelta(minutes=2), "902")
    assert "was not changed" in out["confirm"] and hands_docs(handq) == []
    req = [e for e in events(data_dir, "request") if e["action"] == "todoist.reschedule" and e["target"] == "read_only"]
    assert [(e["outcome"], e["code"]) for e in req] == [("skipped", "read_only")]
