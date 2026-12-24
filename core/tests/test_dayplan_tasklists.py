"""Issue #37: the day plan works with any one connected task list (Todoist, Apple Reminders, TickTick, Hermes Kanban
and an invented list that meets only the minimum), a failed or partial read never marks a task done, and the plan
and its check-ins work without a calendar. Invented world: Monday 2026-11-23, no meetings. Every list, account, id
and title is invented; provider answers come from in-memory doubles; nothing reaches a network or a real profile."""
from __future__ import annotations

import copy
import dataclasses
import functools
import json

import pytest

from dayplan_helpers import CCFG, Routed, World, blocks, events, item, pin_check_in_style, q, run, setup, t, task
from judge_helpers import FETCHED
from send_helpers import CHAT, FakeTelegram
from ruby import provider_choices, snapshot, task_sources, tick
from ruby.collectors import base

ACCOUNT = "invented-account"
NO_LEGACY = {k: v for k, v in CCFG.items() if k not in ("todoist", "reminders")}
REMINDERS_ONLY = {k: v for k, v in CCFG.items() if k != "todoist"}


def collectors_json(data_dir, cfg):
    (data_dir / "collectors.json").write_text(json.dumps(cfg))


def reminder(rid, due, title, lane="personal"):
    fields = {"title": title, "due": due, "due_has_time": bool(due and "T" in due), "overdue": False}
    return base.record(lane, "reminders", f"reminder:{rid}", FETCHED, **fields)


class Board:
    """An invented provider answer for one host-reviewed mapping; tests change it between ticks."""

    def __init__(self, answer):
        self.answer = answer
        self.fail = False

    def read(self, binding, arguments, *, account, timeout):
        if self.fail:
            raise RuntimeError("unreachable")
        return copy.deepcopy(self.answer)


def bind(mapping, key, board):
    adapter = provider_choices.Adapter("tasks", key, mapping.binding, frozenset({"read"}))
    return task_sources.bind(adapter=key, account=ACCOUNT, inventory={"tasks": {key: adapter}}, mapping=mapping,
                             read=board.read)


def through_snapshot(monkeypatch, binding):
    """Every snapshot of the tick reads the bound list, as a host with a saved choice does."""
    monkeypatch.setattr(snapshot, "build", functools.partial(snapshot.build, task_binding=binding))


def label(key):
    return task_sources.source_label(key, ACCOUNT)


KANBAN = dataclasses.replace(task_sources.HERMES_KANBAN_LIST, lane="personal")   # a host may review another lane
# The TickTick reader's reviewed shape (``ruby.ticktick_setup``): today's window, dated, prioritised, windowed.
TICKTICK = task_sources.TaskMapping(
    binding="ticktick_today", items=("tasks",), complete=("window_ok",), complete_value=True, item_id="id",
    title="title", completed="completed", completed_values=frozenset({True}), open_values=frozenset({False}),
    lane="personal", due="due", priority="priority", windowed=True,
    priority_map=tuple((v, v) for v in task_sources.PRIORITIES))
# An invented list that provides ONLY the minimum: open tasks, a title, a stable id, a read outcome and a lane.
MINIMUM = task_sources.TaskMapping(
    binding="listly_open", items=("entries",), complete=("all",), complete_value=True, item_id="key",
    title="name", completed="state", completed_values=frozenset({"closed"}), open_values=frozenset({"open"}),
    lane="personal")


def dayplan_conn(data_dir):
    from ruby import store
    return store.open_store(data_dir)


def pick(data_dir, *refs, at=None):
    from ruby.dayplan import tasklist
    conn = dayplan_conn(data_dir)
    try:
        return tasklist.pick(conn, refs, local_date="2026-11-23", now=at or t(8, 20))
    finally:
        conn.close()


def choices(data_dir):
    from ruby.dayplan import tasklist
    conn = dayplan_conn(data_dir)
    try:
        return tasklist.choices(conn)
    finally:
        conn.close()


def shown_refs(r: Routed, n=-1) -> list:
    user = r.dayplan_user(n)
    return [line.split('ref="')[1].split('"')[0] for line in user.splitlines() if line.startswith("<record ref=")]


# ---- Todoist: unchanged -------------------------------------------------------------------------------------------

def test_todoist_plan_is_unchanged_even_with_reminders_switched_on(data_dir):
    setup(data_dir)                                   # Todoist AND Reminders configured, as many existing setups are
    w = World()
    w.add(task(1, "2026-11-23", title="Renew library card"))
    w.add(reminder("r1", "2026-11-23", "Water the plants"))
    r = Routed(plans=[{"items": [item("todoist:1", 30)]}])
    run(t(8, 0), w, r)
    assert shown_refs(r) == ["todoist:1"]               # one list at a time: Todoist stays the plan's list
    assert [b["ref"] for b in blocks(data_dir)] == ["todoist:1"]


# ---- Apple Reminders ----------------------------------------------------------------------------------------------

def test_reminders_plan_day_and_done_only_by_reply(data_dir):
    setup(data_dir)
    collectors_json(data_dir, REMINDERS_ONLY)
    w = World()
    w.add(reminder("r1", "2026-11-23", "Water the plants"), gone=t(10, 0))
    w.add(reminder("r2", "2026-11-23T15:00:00-05:00", "Call the plumber"))
    r = Routed(plans=[{"items": [item("reminder:r1", 30), item("reminder:r2", 30)]}])
    run(t(8, 0), w, r)
    assert sorted(shown_refs(r)) == ["reminder:r1", "reminder:r2"]
    assert sorted(b["ref"] for b in blocks(data_dir)) == ["reminder:r1", "reminder:r2"]
    run(t(10, 30), w, r)                               # r1 left the read: Reminders reads a window, so not "done"
    assert {b["ref"]: b["state"] for b in blocks(data_dir)}["reminder:r1"] != "done"


def test_undated_reminders_wait_for_todays_picks(data_dir):
    # The built-in reader (issue #39) can return open reminders without a date; this invented record has that shape.
    setup(data_dir)
    collectors_json(data_dir, REMINDERS_ONLY)
    w = World()
    w.add(reminder("r1", "2026-11-23", "Water the plants"))
    w.add(reminder("r9", None, "Sort the photo box"))
    r = Routed(plans=[{"items": [item("reminder:r1", 30)]}])
    run(t(8, 0), w, r)
    assert shown_refs(r) == ["reminder:r1"]            # undated and not picked: not offered to the model
    assert [c["ref"] for c in choices(data_dir)] == ["reminder:r9"]


# ---- TickTick (read-only, today's window) -------------------------------------------------------------------------

def test_ticktick_plan_day(data_dir, monkeypatch):
    setup(data_dir)
    collectors_json(data_dir, NO_LEGACY)
    board = Board({"window_ok": True, "tasks": [
        {"id": "tt1", "title": "Book the car service", "completed": False, "due": "2026-11-23", "priority": "p1"},
        {"id": "tt2", "title": "Return the library books", "completed": False, "due": "2026-11-23", "priority": "p3"}]})
    through_snapshot(monkeypatch, bind(TICKTICK, "ticktick", board))
    src = label("ticktick")
    r = Routed(plans=[{"items": [item(f"{src}:tt1", 30), item(f"{src}:tt2", 30)]}])
    run(t(8, 0), World(), r)
    assert sorted(shown_refs(r)) == [f"{src}:tt1", f"{src}:tt2"]
    assert sorted(b["ref"] for b in blocks(data_dir)) == [f"{src}:tt1", f"{src}:tt2"]
    board.answer["tasks"] = board.answer["tasks"][1:]      # gone from today's window: never evidence it was done
    run(t(10, 0), World(), r)
    assert {b["ref"]: b["state"] for b in blocks(data_dir)}[f"{src}:tt1"] != "done"


# ---- Hermes Kanban (no due dates: today's picks) ------------------------------------------------------------------

def kanban_board():
    return Board({"truncated": False, "tasks": [
        {"id": "t_0000000a", "title": "Draft the garden plan", "status": "todo"},
        {"id": "t_0000000b", "title": "Fix the bike light", "status": "ready"},
        {"id": "t_0000000c", "title": "Old card", "status": "done"}]})


def test_kanban_plan_day_uses_todays_picks_and_closes_on_a_complete_read(data_dir, monkeypatch):
    setup(data_dir)
    collectors_json(data_dir, NO_LEGACY)
    board = kanban_board()
    through_snapshot(monkeypatch, bind(KANBAN, task_sources.HERMES_KANBAN_KEY, board))
    src = label(task_sources.HERMES_KANBAN_KEY)
    r = Routed(plans=[{"items": [item(f"{src}:t_0000000a", 30)]}])
    run(t(8, 0), World(), r)                           # brief: nothing picked yet, nothing planned
    assert q(data_dir, "SELECT outcome, reason FROM day_plans") == [{"outcome": "empty", "reason": "no_tasks"}]
    assert [c["ref"] for c in choices(data_dir)] == [f"{src}:t_0000000a", f"{src}:t_0000000b"]
    pick(data_dir, f"{src}:t_0000000a", at=t(8, 20))
    run(t(8, 30), World(), r)                          # a pick after an empty brief plans the day at the next check
    assert shown_refs(r) == [f"{src}:t_0000000a"]
    assert [b["ref"] for b in blocks(data_dir)] == [f"{src}:t_0000000a"]
    board.answer["tasks"] = [x for x in board.answer["tasks"] if x["id"] != "t_0000000a"]
    run(t(9, 0), World(), r)                           # the complete open set no longer has it: done
    assert [b["state"] for b in blocks(data_dir)] == ["done"]


def test_picks_end_with_the_day(data_dir, monkeypatch):
    from ruby.dayplan import tasklist
    setup(data_dir)
    collectors_json(data_dir, NO_LEGACY)
    through_snapshot(monkeypatch, bind(KANBAN, task_sources.HERMES_KANBAN_KEY, kanban_board()))
    src = label(task_sources.HERMES_KANBAN_KEY)
    run(t(8, 0), World(), Routed(plans=[]))
    pick(data_dir, f"{src}:t_0000000b")
    conn = dayplan_conn(data_dir)
    try:
        assert tasklist.picked(conn, "2026-11-23") == {f"{src}:t_0000000b"}
        assert tasklist.picked(conn, "2026-11-24") == set()
        with pytest.raises(tasklist.PickError):
            tasklist.pick(conn, ["task_0000000000000000:nope"], local_date="2026-11-23", now=t(8, 25))
    finally:
        conn.close()


@pytest.mark.parametrize("how", ["truncated", "failed"])
def test_kanban_partial_or_failed_read_never_marks_done(data_dir, monkeypatch, how):
    setup(data_dir)
    collectors_json(data_dir, NO_LEGACY)
    board = kanban_board()
    through_snapshot(monkeypatch, bind(KANBAN, task_sources.HERMES_KANBAN_KEY, board))
    src = label(task_sources.HERMES_KANBAN_KEY)
    r = Routed(plans=[{"items": [item(f"{src}:t_0000000a", 30)]}])
    run(t(8, 0), World(), r)
    pick(data_dir, f"{src}:t_0000000a")
    run(t(8, 30), World(), r)
    assert [b["state"] for b in blocks(data_dir)] == ["planned"]
    board.answer["tasks"] = [x for x in board.answer["tasks"] if x["id"] != "t_0000000a"]
    if how == "truncated":
        board.answer["truncated"] = True
    else:
        board.fail = True
    run(t(9, 0), World(), r)
    assert [b["state"] for b in blocks(data_dir)] == ["planned"]


# ---- an invented list with only the minimum, through unchanged day-plan code ----------------------------------------

def test_made_up_minimum_list_plans_and_never_closes_on_a_partial_read(data_dir, monkeypatch):
    setup(data_dir)
    collectors_json(data_dir, NO_LEGACY)
    board = Board({"all": True, "entries": [{"key": "e1", "name": "Plan the reading list", "state": "open"},
                                            {"key": "e2", "name": "Clean the bike chain", "state": "open"}]})
    through_snapshot(monkeypatch, bind(MINIMUM, "listly", board))
    src = label("listly")
    r = Routed(plans=[{"items": [item(f"{src}:e2", 30)]}])
    run(t(8, 0), World(), r)
    pick(data_dir, f"{src}:e2")
    run(t(8, 30), World(), r)
    assert [b["ref"] for b in blocks(data_dir)] == [f"{src}:e2"]
    board.answer = {"all": False, "entries": [{"key": "e1", "name": "Plan the reading list", "state": "open"}]}
    run(t(9, 0), World(), r)                           # "not all": the list says it could not return everything
    assert [b["state"] for b in blocks(data_dir)] == ["planned"]
    board.answer["all"] = True
    run(t(9, 30), World(), r)                          # a complete read without it: done
    assert [b["state"] for b in blocks(data_dir)] == ["done"]


# ---- Todoist: a partial read never marks a task done ---------------------------------------------------------------

class PartialTodoist(World):
    """Todoist answers OK but says it could not read every page after ``cut``."""

    def __init__(self, cut):
        super().__init__()
        self.cut = cut

    def collectors(self):
        fns = super().collectors()
        inner = fns["todoist"]

        def todoist(cfg, now, *rest):
            res = inner(cfg, now, *rest)
            if now >= self.cut:
                return base.Result(res.records, base.coverage("todoist", True, "incomplete_pages", len(res.records)))
            return res
        return {**fns, "todoist": todoist}


def test_partial_todoist_read_never_marks_a_task_done(data_dir):
    setup(data_dir)
    w = PartialTodoist(cut=t(9, 0))
    w.add(task(1, "2026-11-23", title="Renew library card"), gone=t(9, 0))
    w.add(task(2, "2026-11-23", title="Buy stamps"))
    r = Routed(plans=[{"items": [item("todoist:1", 30), item("todoist:2", 30)]}])
    run(t(8, 0), w, r)
    run(t(9, 0), w, r)                                 # todoist:1 missing from a read with cut pages
    assert {b["ref"]: b["state"] for b in blocks(data_dir)}["todoist:1"] != "done"


def test_complete_todoist_read_still_closes_as_before(data_dir):
    setup(data_dir)
    w = World()
    w.add(task(1, "2026-11-23", title="Renew library card"), gone=t(9, 0))
    r = Routed(plans=[{"items": [item("todoist:1", 30)]}])
    run(t(8, 0), w, r)
    run(t(9, 0), w, r)
    assert [b["state"] for b in blocks(data_dir)] == ["done"]


# ---- the plan and its check-ins without a calendar ----------------------------------------------------------------

@pytest.fixture
def queues(tmp_path, monkeypatch):
    from ruby.hands import queue as hqueue
    calq, handq = tmp_path / "ruby-requests", tmp_path / "hands-queue"
    hqueue.ensure(calq)
    hqueue.ensure(handq)
    monkeypatch.setenv("RUBY_CALENDAR_QUEUE", str(calq))
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(handq))
    return calq, handq


def _reply(data_dir, message_id, text, now, msg):
    from ruby import feedback
    conn = dayplan_conn(data_dir)
    try:
        return feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private",
                                             from_bot=False, reply_to_message_id=message_id, text=text, now=now,
                                             sender_id=CHAT, allowed_users={CHAT}, message_id=msg)
    finally:
        conn.close()


def test_live_plan_and_check_ins_work_without_a_calendar_id(data_dir, queues):
    from ruby import dayplan
    calq, _ = queues
    setup(data_dir, dayplan_mode=None)
    dayplan.set_mode(data_dir, "live", by="test", now=t(12, day=20))        # no calendar set up
    pin_check_in_style(data_dir)                                             # the menu wording, as the live tests do
    w = World()
    w.add(task(1, "2026-11-23", title="Renew library card"))
    tg = FakeTelegram()
    r = Routed(plans=[{"items": [item("todoist:1", 30)]}])
    run(t(8, 0), w, r, tg)
    offer = [e for e in events(data_dir, "ping", ping_kind="plan_offer") if e["outcome"] == "sent"]
    assert len(offer) == 1 and "calendar" not in offer[0]["text"].lower()
    out = _reply(data_dir, offer[0]["message_id"], "go", t(8, 5), "901")
    assert out["accepted"] is True and "No calendar is set up, so nothing was added" in out["confirm"]
    assert not list((calq / "incoming").glob("*.json"))                       # nothing was requested anywhere
    assert q(data_dir, "SELECT count(*) n FROM day_events WHERE kind = 'request'")[0]["n"] == 0
    b = blocks(data_dir)[0]
    end = datetime_after(b["end"])
    run(end, w, r, tg)
    checks = [e for e in events(data_dir, "ping", ping_kind="end_check") if e["outcome"] == "sent"]
    assert len(checks) == 1 and "tomorrow" in checks[0]["text"] and "block" not in checks[0]["text"]


def datetime_after(iso):
    """The first half-hour check at or after ``iso`` (weekday checks run every 30 minutes)."""
    from datetime import datetime, timedelta
    end = datetime.fromisoformat(iso).astimezone(t(0).tzinfo)
    return end + timedelta(minutes=(30 - end.minute % 30) % 30)


# ---- the task part of the runtime fence ---------------------------------------------------------------------------

def test_runtime_task_reason_per_surface():
    from ruby import provider_runtime as pr
    legacy = pr.Runtime()
    refused = pr.Runtime(saved=frozenset({"tasks"}), refused={"tasks": "no_host"})
    kanban = pr.Runtime(saved=frozenset({"tasks"}), selected={"tasks": "hermes_kanban"},
                        task_binding=bind(KANBAN, task_sources.HERMES_KANBAN_KEY, kanban_board()))
    minimum = pr.Runtime(saved=frozenset({"tasks"}), selected={"tasks": "listly"},
                         task_binding=bind(MINIMUM, "listly", Board({})))
    for surface in ("dayplan", "support", "rhythm", "digest"):
        assert legacy.task_reason(surface) is None
        assert refused.task_reason(surface) == "task:unavailable"      # never the legacy collectors instead
        assert kanban.task_reason(surface) is None and minimum.task_reason(surface) is None
    with pytest.raises(ValueError):
        legacy.task_reason("everything")


def test_dayplan_step_passes_the_selected_list_into_its_snapshot(data_dir, monkeypatch):
    setup(data_dir)
    collectors_json(data_dir, NO_LEGACY)
    board = Board({"window_ok": True, "tasks": [
        {"id": "tt1", "title": "Book the car service", "completed": False, "due": "2026-11-23", "priority": "p2"}]})
    binding = bind(TICKTICK, "ticktick", board)
    monkeypatch.setattr(tick, "_dayplan_step", functools.partial(tick._dayplan_step, task_binding=binding))
    src = label("ticktick")
    r = Routed(plans=[{"items": [item(f"{src}:tt1", 30)]}])
    run(t(8, 0), World(), r)
    assert [b["ref"] for b in blocks(data_dir)] == [f"{src}:tt1"]


# ---- work and local-only protections -------------------------------------------------------------------------------

def test_work_lane_picks_stay_out_of_a_weekend_plan(data_dir, monkeypatch):
    setup(data_dir)
    collectors_json(data_dir, NO_LEGACY)
    board = Board({"truncated": False, "tasks": [{"id": "t_0000000a", "title": "Quarterly binder", "status": "todo"},
                                                 {"id": "t_0000000b", "title": "Fix the bike light", "status": "todo"}]})
    work = dataclasses.replace(task_sources.HERMES_KANBAN_LIST, lane="work")   # the strictest lane (the default)
    through_snapshot(monkeypatch, bind(work, task_sources.HERMES_KANBAN_KEY, board))
    src = label(task_sources.HERMES_KANBAN_KEY)
    from ruby.dayplan import tasklist
    run(t(9, 0, day=28), World(), Routed(plans=[]))                  # Saturday brief: remembered for picking
    conn = dayplan_conn(data_dir)
    try:
        tasklist.pick(conn, [f"{src}:t_0000000a"], local_date="2026-11-28", now=t(9, 20, day=28))
    finally:
        conn.close()
    r = Routed(plans=[])
    run(t(10, 30, day=28), World(), r)                               # a work pick is never planned on a weekend
    assert "ruby_dayplan" not in r.names()
    assert blocks(data_dir) == []
