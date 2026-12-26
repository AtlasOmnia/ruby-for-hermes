"""Focused deterministic unit checks for ruby.day_reassess.assess (synthetic fixtures only)."""
from __future__ import annotations

import copy
import itertools

import pytest

from ruby.day_reassess import assess

T0 = 1_900_000_000  # arbitrary synthetic epoch
H = 3600
M = 60


def ev(id_, start, end, status="active", rev=1):
    return {"id": id_, "kind": "event", "title": f"Synthetic block {id_}", "status": status,
            "start": start, "end": end, "minutes": 0, "rev": rev, "owner": "own_a"}


def task(id_, start, end, minutes, status="open", rev=1):
    return {"id": id_, "kind": "task", "title": f"Synthetic chore {id_}", "status": status,
            "start": start, "end": end, "minutes": minutes, "rev": rev, "owner": "own_a"}


def res(id_, start, end, minutes=30, status="available"):
    return {"id": id_, "kind": "resource", "title": f"Synthetic guide {id_}", "status": status,
            "start": start, "end": end, "minutes": minutes, "rev": 1, "owner": "own_a"}


def interest(id_, start, end, status="explicit"):
    return {"id": id_, "kind": "interest", "title": f"Synthetic hobby {id_}", "status": status,
            "start": start, "end": end, "minutes": 0, "rev": 1, "owner": "own_a"}


def snap(now, until, items):
    return {"now": now, "until": until, "items": list(items)}


# ---- shape ------------------------------------------------------------------------------------------------------

def test_exact_shape_and_types():
    out = assess(None, snap(T0, T0 + 8 * H, []))
    assert set(out) == {"gaps", "freed", "due", "overloaded"}
    assert out == {"gaps": [[T0, T0 + 8 * H]], "freed": [], "due": [], "overloaded": False}
    assert isinstance(out["overloaded"], bool)


# ---- gaps -------------------------------------------------------------------------------------------------------

def test_gaps_merge_overlaps_adjacency_and_clip_to_horizon():
    items = [
        ev("e1", T0 - H, T0 + H),            # starts before now -> clipped
        ev("e2", T0 + 2 * H, T0 + 3 * H),
        ev("e3", T0 + 2 * H + 30 * M, T0 + 4 * H),  # overlaps e2
        ev("e4", T0 + 4 * H, T0 + 5 * H),    # adjacent to e3 -> merged
        ev("e5", T0 + 7 * H, T0 + 30 * H),   # runs past until -> clipped
        ev("e6", T0 + 5 * H, T0 + 6 * H, status="cancelled"),  # cancelled never blocks
        task("t1", T0, T0 + 6 * H, 60),      # tasks do not block
        res("r1", T0 + 5 * H, T0 + 7 * H),   # resources do not block
        interest("i1", T0, T0 + 8 * H),      # interests do not block
    ]
    out = assess(None, snap(T0, T0 + 8 * H, items))
    assert out["gaps"] == [[T0 + H, T0 + 2 * H], [T0 + 5 * H, T0 + 7 * H]]


def test_gaps_fully_busy_and_outside_horizon():
    full = assess(None, snap(T0, T0 + 2 * H, [ev("e1", T0 - H, T0 + 3 * H)]))
    assert full["gaps"] == []
    outside = assess(None, snap(T0, T0 + 2 * H, [ev("e1", T0 - 2 * H, T0), ev("e2", T0 + 2 * H, T0 + 3 * H)]))
    assert outside["gaps"] == [[T0, T0 + 2 * H]]


def test_input_order_independence_and_no_mutation():
    prev_items = [ev("e1", T0 + H, T0 + 2 * H), ev("e2", T0 + 3 * H, T0 + 4 * H),
                  task("t1", T0 + 30 * M, T0 + 5 * H, 30), task("t2", T0 + 20 * M, T0 + 6 * H, 45)]
    cur_items = [ev("e1", T0 + H, T0 + 2 * H, status="cancelled", rev=2), ev("e2", T0 + 3 * H + 30 * M, T0 + 5 * H, rev=2),
                 task("t1", T0 + 30 * M, T0 + 5 * H, 30), task("t2", T0 + 20 * M, T0 + 6 * H, 45),
                 ev("e3", T0 + H + 30 * M, T0 + H + 45 * M)]
    prev = snap(T0, T0 + 8 * H, prev_items)
    results = []
    for perm in itertools.permutations(cur_items):
        cur = snap(T0 + H, T0 + 9 * H, perm)
        before = copy.deepcopy((prev, cur))
        results.append(assess(prev, cur))
        assert (prev, cur) == before
    assert all(r == results[0] for r in results)
    r = results[0]
    assert r["due"] == ["t2", "t1"]  # ordered by start then id
    assert r["freed"] == [[T0 + H, T0 + H + 30 * M], [T0 + H + 45 * M, T0 + 2 * H], [T0 + 3 * H, T0 + 3 * H + 30 * M]]


# ---- freed ------------------------------------------------------------------------------------------------------

def test_cancelled_meeting_frees_its_interval():
    prev = snap(T0, T0 + 8 * H, [ev("e1", T0 + 2 * H, T0 + 3 * H)])
    cur = snap(T0 + 10 * M, T0 + 8 * H, [ev("e1", T0 + 2 * H, T0 + 3 * H, status="cancelled", rev=2)])
    out = assess(prev, cur)
    assert out["freed"] == [[T0 + 2 * H, T0 + 3 * H]]
    assert out["gaps"] == [[T0 + 10 * M, T0 + 8 * H]]


def test_moved_meeting_frees_only_released_part():
    prev = snap(T0, T0 + 8 * H, [ev("e1", T0 + 2 * H, T0 + 4 * H)])
    cur = snap(T0, T0 + 8 * H, [ev("e1", T0 + 3 * H, T0 + 5 * H, rev=2)])
    assert assess(prev, cur)["freed"] == [[T0 + 2 * H, T0 + 3 * H]]


def test_new_and_remaining_blockers_win():
    prev = snap(T0, T0 + 8 * H, [ev("e1", T0 + 2 * H, T0 + 4 * H), ev("e2", T0 + 3 * H, T0 + 3 * H + 30 * M)])
    cur = snap(T0, T0 + 8 * H, [ev("e1", T0 + 2 * H, T0 + 4 * H, status="cancelled", rev=2),
                                ev("e2", T0 + 3 * H, T0 + 3 * H + 30 * M),
                                ev("e9", T0 + 2 * H, T0 + 2 * H + 15 * M)])
    assert assess(prev, cur)["freed"] == [[T0 + 2 * H + 15 * M, T0 + 3 * H], [T0 + 3 * H + 30 * M, T0 + 4 * H]]


def test_horizon_slide_never_frees():
    items = [ev("e1", T0 + H, T0 + 2 * H), ev("e2", T0 + 7 * H, T0 + 9 * H)]
    prev = snap(T0, T0 + 8 * H, items)
    cur = snap(T0 + 90 * M, T0 + 10 * H, items)
    out = assess(prev, cur)
    assert out["freed"] == []
    assert out["gaps"] == [[T0 + 2 * H, T0 + 7 * H], [T0 + 9 * H, T0 + 10 * H]]


def test_freed_excludes_past_and_previously_unseen_horizon():
    prev = snap(T0, T0 + 4 * H, [ev("e1", T0 + H, T0 + 6 * H)])
    cur = snap(T0 + 2 * H, T0 + 8 * H, [ev("e1", T0 + H, T0 + 6 * H, status="cancelled", rev=2)])
    # released [T0+H, T0+6H) but only [now, prev.until) counts
    assert assess(prev, cur)["freed"] == [[T0 + 2 * H, T0 + 4 * H]]


def test_unchanged_new_or_missing_events_do_not_free():
    prev = snap(T0, T0 + 8 * H, [ev("e1", T0 + H, T0 + 2 * H), ev("e2", T0 + 3 * H, T0 + 4 * H),
                                 ev("e3", T0 + 5 * H, T0 + 6 * H, status="cancelled")])
    cur = snap(T0, T0 + 8 * H, [ev("e1", T0 + H, T0 + 2 * H, rev=2),            # same interval, new rev
                                ev("e3", T0 + 5 * H, T0 + 6 * H, status="cancelled"),
                                ev("e4", T0 + 6 * H, T0 + 7 * H, status="cancelled")])  # e2 missing: no inference
    assert assess(prev, cur)["freed"] == []


def test_missing_event_still_masks_overlapping_release():
    prev = snap(T0, T0 + 8 * H, [ev("e1", T0 + H, T0 + 3 * H), ev("e2", T0 + 2 * H, T0 + 4 * H)])
    cur = snap(T0, T0 + 8 * H, [ev("e1", T0 + H, T0 + 3 * H, status="cancelled", rev=2)])
    assert assess(prev, cur)["freed"] == [[T0 + H, T0 + 2 * H]]


def test_no_previous_means_no_freed_or_due():
    out = assess(None, snap(T0, T0 + 4 * H, [ev("e1", T0 + H, T0 + 2 * H, status="cancelled"),
                                             task("t1", T0 - H, T0 + 3 * H, 30)]))
    assert out["freed"] == [] and out["due"] == []


# ---- due --------------------------------------------------------------------------------------------------------

def test_due_crossed_boundary_positive_and_negatives():
    p_now, c_now = T0, T0 + H
    prev_items = [
        task("t_ok", T0 + 30 * M, T0 + 5 * H, 30),
        task("t_edge", T0 + H, T0 + 5 * H, 30),              # start == now crosses (inclusive)
        task("t_old", T0 - H, T0 + 5 * H, 30),               # already eligible at previous
        task("t_at_prev", T0, T0 + 5 * H, 30),               # start == previous now: already eligible
        task("t_moved", T0 + 20 * M, T0 + 5 * H, 30),        # start changes
        task("t_done", T0 + 20 * M, T0 + 5 * H, 30),         # closed now
        task("t_exp", T0 + 10 * M, T0 + 50 * M, 30),         # deadline passed by now
        task("t_future", T0 + 2 * H, T0 + 5 * H, 30),        # not yet eligible
        task("t_wasdone", T0 + 20 * M, T0 + 5 * H, 30, status="dropped"),
        ev("t_kind", T0 + 20 * M, T0 + 40 * M),
    ]
    cur_items = [
        task("t_ok", T0 + 30 * M, T0 + 5 * H, 30),
        task("t_edge", T0 + H, T0 + 5 * H, 30),
        task("t_old", T0 - H, T0 + 5 * H, 30),
        task("t_at_prev", T0, T0 + 5 * H, 30),
        task("t_moved", T0 + 25 * M, T0 + 5 * H, 30, rev=2),
        task("t_done", T0 + 20 * M, T0 + 5 * H, 30, status="done", rev=2),
        task("t_exp", T0 + 10 * M, T0 + 50 * M, 30),
        task("t_future", T0 + 2 * H, T0 + 5 * H, 30),
        task("t_wasdone", T0 + 20 * M, T0 + 5 * H, 30),
        task("t_new", T0 + 30 * M, T0 + 5 * H, 30),          # not previously present
        ev("t_kind", T0 + 20 * M, T0 + 40 * M),
    ]
    out = assess(snap(p_now, p_now + 8 * H, prev_items), snap(c_now, c_now + 8 * H, cur_items))
    assert out["due"] == ["t_ok", "t_edge"]


# ---- overloaded -------------------------------------------------------------------------------------------------

def test_not_overloaded_when_tasks_fit_split_across_gaps():
    items = [ev("e1", T0 + H, T0 + 2 * H), task("t1", T0 - H, T0 + 3 * H, 90), task("t2", T0, T0 + 3 * H, 30)]
    assert assess(None, snap(T0, T0 + 4 * H, items))["overloaded"] is False  # 120 min into exactly 2h free


def test_overloaded_when_total_exceeds_capacity():
    items = [ev("e1", T0 + H, T0 + 2 * H), task("t1", T0 - H, T0 + 3 * H, 90), task("t2", T0, T0 + 3 * H, 31)]
    assert assess(None, snap(T0, T0 + 4 * H, items))["overloaded"] is True


def test_overloaded_when_early_deadline_cannot_be_met():
    items = [ev("e1", T0 + 30 * M, T0 + 2 * H), task("t1", T0, T0 + H, 45), task("t2", T0, T0 + 8 * H, 10)]
    assert assess(None, snap(T0, T0 + 8 * H, items))["overloaded"] is True


def test_overdue_tasks_count_until_horizon_end():
    fits = [task("t_over", T0 - 3 * H, T0 - H, 120)]
    assert assess(None, snap(T0, T0 + 2 * H, fits))["overloaded"] is False
    too_much = fits + [task("t2", T0, T0 + 2 * H, 1)]
    assert assess(None, snap(T0, T0 + 2 * H, too_much))["overloaded"] is True


def test_overload_excludes_ineligible_closed_and_later_deadlines():
    items = [
        task("t_future", T0 + 10 * M, T0 + H, 480),        # not eligible yet
        task("t_done", T0 - H, T0 + H, 480, status="done"),
        task("t_drop", T0 - H, T0 + H, 480, status="dropped"),
        task("t_later", T0 - H, T0 + 30 * H, 480),          # due after until
        task("t_ok", T0 - H, T0 + H, 30),
    ]
    assert assess(None, snap(T0, T0 + 2 * H, items))["overloaded"] is False


# ---- admitted-input guards --------------------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [
    {"now": T0, "until": T0, "items": []},
    {"now": T0, "until": T0 + 86401, "items": []},
    {"now": T0, "until": T0 + H},
    {"now": T0, "until": T0 + H, "items": [], "extra": 1},
    {"now": T0, "until": T0 + H, "items": [task(f"t{i}", T0, T0 + H, 1) for i in range(65)]},
])
def test_rejects_non_abi_snapshots(bad):
    with pytest.raises(ValueError):
        assess(None, bad)


def test_rejects_previous_newer_than_current():
    with pytest.raises(ValueError):
        assess(snap(T0 + H, T0 + 2 * H, []), snap(T0, T0 + 2 * H, []))
