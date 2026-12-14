"""S16a: deterministic placer (spec docs/design/s16-day-driver.md §4). Synthetic calendar and refs only."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ruby.dayplan import placer, schema
from ruby.dayplan.placer import Busy, PlacerConfig

TZ = ZoneInfo("America/New_York")
WED = date(2027, 3, 3)
SAT = date(2027, 3, 6)
CFG = PlacerConfig(weekday_band=(time(8, 0), time(18, 0)), weekend_band=(time(9, 0), time(14, 0)))


def at(d, hh, mm=0):
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=TZ)


def item(ref, est, *, idx=0, earliest=None, latest=None, energy="any", must=False, day=WED, pointer=False):
    return schema.PlanItem(ref=ref, why="w", est_minutes=est,
                           earliest=at(day, *earliest) if earliest else None,
                           latest=at(day, *latest) if latest else None,
                           energy=energy, must_today=must, index=idx, pointer_only=pointer)


def place(items, *, day=WED, events=(), now=None, windows=(), cfg=CFG):
    return placer.place(items, day=day, tz=TZ, events=events, now=now, productive_windows=windows, config=cfg)


def _assert_legal(res, events, day=WED, cfg=CFG):
    band = cfg.band_for(day)
    blocks = sorted(res.blocks, key=lambda b: b.start)
    for b in blocks:
        assert b.start.tzinfo is not None and b.end > b.start
        assert b.start >= at(day, band[0].hour, band[0].minute) and b.end <= at(day, band[1].hour, band[1].minute)
        assert (b.end - b.start) <= timedelta(minutes=cfg.max_block_minutes)
        for e in events:
            if e.busy:
                buf = timedelta(minutes=cfg.travel_buffer_minutes)
                assert b.end <= e.start - buf or b.start >= e.end + buf, (b, e)
    for a, b in zip(blocks, blocks[1:]):
        assert b.start - a.end >= timedelta(minutes=cfg.min_gap_minutes)


def test_empty_day_places_at_band_start_in_order():
    res = place([item("a", 30, idx=0), item("b", 45, idx=1)])
    assert [(b.ref, b.start, b.end) for b in res.blocks] == [
        ("a", at(WED, 8), at(WED, 8, 30)), ("b", at(WED, 8, 40), at(WED, 9, 25))]
    assert res.unplaced == ()


def test_packing_respects_meetings_and_travel_buffers():
    events = (Busy(at(WED, 8, 30), at(WED, 9, 30)), Busy(at(WED, 10, 0), at(WED, 11, 0)))
    res = place([item("a", 30, idx=0), item("b", 20, idx=1), item("c", 40, idx=2)], events=events)
    # 08:00-08:20 is the only gap before the first meeting's buffer (08:20); a(30) does not fit there.
    got = {b.ref: (b.start, b.end) for b in res.blocks}
    assert got["b"] == (at(WED, 8), at(WED, 8, 20))
    # 09:40-09:50 is too short for a; next gap starts 11:10.
    assert got["a"] == (at(WED, 11, 10), at(WED, 11, 40))
    assert got["c"] == (at(WED, 11, 50), at(WED, 12, 30))
    _assert_legal(res, events)


def test_free_events_do_not_block_and_custom_buffer():
    events = (Busy(at(WED, 8, 0), at(WED, 12, 0), busy=False), Busy(at(WED, 12, 0), at(WED, 13, 0), buffer_minutes=0))
    res = place([item("a", 60, idx=0, earliest=(11, 30))], events=events)
    assert (res.blocks[0].start, res.blocks[0].end) == (at(WED, 13, 0), at(WED, 14, 0))  # buffer 0 after
    res = place([item("a", 60, idx=0, earliest=(11, 0))], events=events)
    assert (res.blocks[0].start, res.blocks[0].end) == (at(WED, 11, 0), at(WED, 12, 0))  # buffer 0 before
    res = place([item("a", 60, idx=0, earliest=(11, 30))], events=events[:1])
    assert res.blocks[0].start == at(WED, 11, 30)


def test_long_item_split_into_max_90_blocks_with_gaps():
    res = place([item("big", 200, idx=0)])
    parts = [b for b in res.blocks if b.ref == "big"]
    assert [int((b.end - b.start).total_seconds() // 60) for b in parts] == [67, 67, 66]
    assert [(b.part, b.parts) for b in parts] == [(1, 3), (2, 3), (3, 3)]
    assert sum((b.end - b.start for b in parts), timedelta()) == timedelta(minutes=200)
    _assert_legal(res, ())


def test_exactly_90_is_one_block():
    res = place([item("x", 90, idx=0)])
    assert len(res.blocks) == 1 and res.blocks[0].parts == 1


def test_latest_deadline_gets_priority():
    # Only one hour before the meeting; the item with the 09:00 deadline must win it even though listed second.
    events = (Busy(at(WED, 9, 10), at(WED, 18, 0)),)
    res = place([item("late", 50, idx=0), item("urgent", 50, idx=1, latest=(9, 0))], events=events)
    got = {b.ref: b.start for b in res.blocks}
    assert got["urgent"] == at(WED, 8, 0)
    assert "late" not in got and [(u.ref, u.reason) for u in res.unplaced] == [("late", "no_free_slot")]


def test_must_today_beats_optional_without_deadlines():
    events = (Busy(at(WED, 9, 10), at(WED, 18, 0)),)
    res = place([item("opt", 50, idx=0), item("must", 50, idx=1, must=True)], events=events)
    assert [b.ref for b in res.blocks] == ["must"]


def test_unplaceable_items_reported_with_reason_codes_never_forced():
    events = (Busy(at(WED, 8, 0), at(WED, 18, 0)),)
    res = place([item("full", 30, idx=0)], events=events)
    assert res.blocks == () and [(u.ref, u.reason) for u in res.unplaced] == [("full", "no_free_slot")]

    res = place([item("narrow", 60, idx=0, earliest=(10, 0), latest=(10, 30))])
    assert [(u.ref, u.reason) for u in res.unplaced] == [("narrow", "window_too_short")]

    res = place([item("past", 30, idx=0, latest=(9, 0))], now=at(WED, 10, 0))
    assert [(u.ref, u.reason) for u in res.unplaced] == [("past", "deadline_passed")]

    res = place([item("evening", 30, idx=0, earliest=(19, 0))])
    assert [(u.ref, u.reason) for u in res.unplaced] == [("evening", "window_outside_band")]

    res = place([item("late", 30, idx=0)], now=at(WED, 18, 0))
    assert [(u.ref, u.reason) for u in res.unplaced] == [("late", "day_over")]


def test_split_item_is_all_or_nothing():
    events = (Busy(at(WED, 9, 40), at(WED, 18, 0)),)  # only 08:00-09:30 free
    res = place([item("big", 150, idx=0)], events=events)
    assert res.blocks == () and res.unplaced[0].reason == "no_free_slot"


def test_block_cap():
    cfg = PlacerConfig(weekday_band=(time(8, 0), time(18, 0)), weekend_band=(time(9, 0), time(14, 0)), max_blocks=2)
    res = place([item("a", 20, idx=0), item("b", 20, idx=1), item("c", 20, idx=2)], cfg=cfg)
    assert [b.ref for b in res.blocks] == ["a", "b"] and [(u.ref, u.reason) for u in res.unplaced] == [("c", "block_cap")]


def test_band_edges_inclusive_fit_and_never_outside():
    res = place([item("a", 600, idx=0)])  # 10 h band, but splits + gaps need > 600 min
    assert res.unplaced and res.unplaced[0].reason == "no_free_slot"
    res = place([item("edge", 30, idx=0, earliest=(17, 30))])
    assert (res.blocks[0].start, res.blocks[0].end) == (at(WED, 17, 30), at(WED, 18, 0))
    res = place([item("edge", 30, idx=0, earliest=(17, 35))])
    assert res.unplaced[0].reason == "window_too_short"
    res = place([item("early", 30, idx=0, earliest=(6, 0))])
    assert res.blocks[0].start == at(WED, 8, 0)


def test_weekend_band_used_on_saturday():
    res = place([item("a", 30, idx=0, day=SAT)], day=SAT)
    assert res.blocks[0].start == at(SAT, 9, 0)
    res = place([item("a", 30, idx=0, day=SAT, earliest=(15, 0))], day=SAT)
    assert res.unplaced[0].reason == "window_outside_band"


def test_productive_windows_steer_energy():
    windows = ((time(10, 0), time(12, 0)),)
    res = place([item("low", 30, idx=0, energy="low"), item("high", 30, idx=1, energy="high")], windows=windows)
    got = {b.ref: b.start for b in res.blocks}
    assert got["high"] == at(WED, 10, 0)
    assert got["low"] == at(WED, 8, 0)
    # high-energy falls back to any free time when its window is booked
    events = (Busy(at(WED, 9, 50), at(WED, 12, 10)),)
    res = place([item("high", 30, idx=0, energy="high")], windows=windows, events=events)
    assert res.blocks[0].start == at(WED, 8, 0)


def test_deterministic_for_identical_input_and_input_order_independent():
    events = (Busy(at(WED, 9, 0), at(WED, 10, 0)), Busy(at(WED, 13, 0), at(WED, 14, 0)))
    items = [item("a", 120, idx=0), item("b", 30, idx=1, latest=(12, 0)), item("c", 45, idx=2, energy="high")]
    r1 = place(items, events=events, windows=((time(14, 0), time(16, 0)),))
    r2 = place(list(items), events=tuple(reversed(events)), windows=((time(14, 0), time(16, 0)),))
    assert r1 == r2
    assert [b.start for b in r1.blocks] == sorted(b.start for b in r1.blocks)
    _assert_legal(r1, events)


def test_replan_from_now_rounds_up_and_ignores_past():
    events = (Busy(at(WED, 11, 0), at(WED, 12, 0)),)
    res = place([item("a", 30, idx=0)], events=events, now=at(WED, 10, 33))
    assert res.blocks == () or res.blocks[0].start >= at(WED, 10, 35)
    # 10:35-10:50 is too short (buffer at 10:50), so the next slot is 12:10
    assert res.blocks[0].start == at(WED, 12, 10)
    res = place([item("a", 30, idx=0)], now=at(WED, 7, 0))
    assert res.blocks[0].start == at(WED, 8, 0)


def test_existing_blocks_passed_as_busy_get_min_gap_not_travel_buffer():
    kept = (Busy(at(WED, 8, 0), at(WED, 9, 0), buffer_minutes=CFG.min_gap_minutes),)
    res = place([item("a", 30, idx=0)], events=kept)
    assert res.blocks[0].start == at(WED, 9, 10)


def test_naive_datetimes_refused():
    import pytest
    with pytest.raises(ValueError):
        place([item("a", 30)], now=datetime(2027, 3, 3, 10, 0))
    with pytest.raises(ValueError):
        place([item("a", 30)], events=(Busy(datetime(2027, 3, 3, 10), datetime(2027, 3, 3, 11)),))


def test_dst_spring_forward_day_is_wall_clock_correct():
    dst = date(2027, 3, 14)  # Sunday, US spring-forward at 02:00
    res = place([item("a", 30, idx=0, day=dst)], day=dst)
    assert res.blocks[0].start == at(dst, 9, 0) and res.blocks[0].end == at(dst, 9, 30)
    assert res.blocks[0].start.utcoffset() == timedelta(hours=-4)


def test_blocks_carry_title_policy():
    res = place([item("u", 30, idx=0, pointer=True), item("p", 30, idx=1)])
    assert {b.ref: b.title_policy for b in res.blocks} == {"u": "pointer_only", "p": "task_title"}
