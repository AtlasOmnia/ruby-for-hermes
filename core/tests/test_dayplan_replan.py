"""S16a: end-check reply handling + slip escalation (spec docs/design/s16-day-driver.md §3 steps 3-5, §11a.4).
Synthetic refs/ids only. Intents must be text-free."""
from __future__ import annotations

import dataclasses
from datetime import date, datetime, time

import pytest
from zoneinfo import ZoneInfo

from ruby.dayplan import replan
from ruby.dayplan.placer import Busy, PlacerConfig
from ruby.dayplan.replan import DayContext, PlannedBlock

TZ = ZoneInfo("America/New_York")
WED = date(2027, 3, 3)
CFG = PlacerConfig(weekday_band=(time(8, 0), time(18, 0)), weekend_band=(time(9, 0), time(14, 0)))


def at(hh, mm=0, d=WED):
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=TZ)


def blk(slips=0, pointer=False, start=(10, 0), end=(10, 30), ref="todoist:1"):
    return PlannedBlock(block_id="rb-1", ref=ref, start=at(*start), end=at(*end), slips=slips, pointer_only=pointer)


def ctx(events=(), others=()):
    return DayContext(day=WED, tz=TZ, events=tuple(events), other_blocks=tuple(others), config=CFG)


def decide(reply, *, b=None, now=None, c=None):
    return replan.decide(b or blk(), reply, now=now or at(10, 30), ctx=c or ctx())


def actions(d):
    return [i.action for i in d.intents]


def test_done_closes_block_without_slip():
    d = decide("done")
    assert d.kind == "close" and d.slips == 0
    assert actions(d) == ["calendar.block.complete"] and d.intents[0].block_id == "rb-1"


def test_skip_drops_from_today_without_todoist_change():
    d = decide("skip", b=blk(slips=2))
    assert d.kind == "drop" and d.slips == 2 and actions(d) == ["calendar.block.remove"]


def test_plus30_extends_contiguously_when_free():
    d = decide("+30")
    assert d.kind == "extend" and d.slips == 0
    (i,) = d.intents
    assert i.action == "calendar.block.move" and (i.start, i.end) == (at(10, 0), at(11, 0))


def test_plus30_extends_from_now_when_reply_is_late():
    d = decide("+30", now=at(10, 42))
    assert d.kind == "extend" and (d.intents[0].start, d.intents[0].end) == (at(10, 0), at(11, 15))


def test_plus30_relocates_when_meeting_follows_and_counts_a_slip():
    c = ctx(events=[Busy(at(10, 45), at(12, 0))])  # buffer from 10:35
    d = decide("+30", c=c)
    assert d.kind == "move" and d.slips == 1
    (i,) = d.intents
    assert (i.start, i.end) == (at(12, 10), at(12, 40))


def test_later_moves_to_next_free_slot_today_same_duration():
    c = ctx(events=[Busy(at(11, 0), at(12, 0))], others=[Busy(at(12, 10), at(13, 0), buffer_minutes=10)])
    d = decide("later", c=c)
    assert d.kind == "move" and d.slips == 1
    (i,) = d.intents
    assert i.action == "calendar.block.move" and (i.start, i.end) == (at(13, 10), at(13, 40))


def test_later_with_no_slot_today_asks_instead_of_pushing_due():
    c = ctx(events=[Busy(at(10, 30), at(18, 0))])
    d = decide("later", c=c)
    assert d.kind == "ask_tomorrow" and d.intents == () and d.slips == 0


def test_tomorrow_removes_block_and_pushes_due_by_one_day():
    d = decide("tomorrow", b=blk(slips=1))
    assert d.kind == "push_tomorrow" and d.slips == 2
    assert actions(d) == ["calendar.block.remove", "todoist.reschedule"]
    assert d.intents[1].due == date(2027, 3, 4) and d.intents[1].ref == "todoist:1"


def test_no_reply_auto_moves_to_next_free_slot_today_only():
    c = ctx(events=[Busy(at(10, 40), at(11, 30))])
    d = decide(None, c=c)
    assert d.kind == "move" and d.slips == 1 and (d.intents[0].start, d.intents[0].end) == (at(11, 40), at(12, 10))
    assert "todoist.reschedule" not in actions(d)


def test_no_reply_with_full_day_leaves_block_and_never_pushes_todoist():
    c = ctx(events=[Busy(at(10, 30), at(18, 0))])
    d = decide(None, c=c)
    assert d.kind == "leave" and d.intents == () and d.slips == 0


def test_no_reply_late_in_day_never_spills_to_tomorrow():
    d = decide(None, b=blk(start=(17, 0), end=(17, 30)), now=at(17, 45))
    assert d.kind == "leave" and d.intents == ()


@pytest.mark.parametrize("reply", ["later", None, "tomorrow"])
def test_slip_escalation_at_three_moves_asks_shape_instead_of_fourth_move(reply):
    assert decide(reply, b=blk(slips=2)).kind in ("move", "push_tomorrow")
    d = decide(reply, b=blk(slips=3))
    assert d.kind == "ask_shape" and d.slips == 3 and d.intents == ()


def test_plus30_relocation_escalates_but_contiguous_extension_does_not():
    assert decide("+30", b=blk(slips=3)).kind == "extend"
    c = ctx(events=[Busy(at(10, 45), at(12, 0))])
    assert decide("+30", b=blk(slips=3), c=c).kind == "ask_shape"


def test_done_and_skip_still_honoured_after_escalation():
    assert decide("done", b=blk(slips=5)).kind == "close"
    assert decide("skip", b=blk(slips=5)).kind == "drop"


def test_end_check_kind():
    assert replan.end_check_kind(blk(slips=2)) == "end_check"
    assert replan.end_check_kind(blk(slips=3)) == "ask_shape"


def test_unknown_reply_refused():
    with pytest.raises(ValueError):
        decide("maybe")


def test_work_refs_produce_pointer_only_intents():
    for reply in ("done", "skip", "+30", "later", None, "tomorrow"):
        d = decide(reply, b=blk(pointer=True, ref="todoist:work-7"))
        assert d.intents, reply
        assert all(i.title_policy == "pointer_only" for i in d.intents), reply
    assert all(i.title_policy == "task_title" for i in decide("later").intents)


def test_intents_are_text_free():
    allowed_str = {"action", "ref", "block_id", "title_policy"}
    for reply in ("done", "skip", "+30", "later", None, "tomorrow"):
        for i in decide(reply).intents:
            fields = dataclasses.asdict(i)
            assert set(fields) == {"action", "ref", "block_id", "start", "end", "due", "title_policy"}
            for k, v in fields.items():
                if isinstance(v, str):
                    assert k in allowed_str
            assert i.action in replan.ACTIONS


def test_naive_now_refused():
    with pytest.raises(ValueError):
        replan.decide(blk(), "later", now=datetime(2027, 3, 3, 10, 30), ctx=ctx())
