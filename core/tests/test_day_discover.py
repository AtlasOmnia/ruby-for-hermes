"""Focused deterministic checks for ruby.day_discover (synthetic, fictional records only)."""
import copy
import itertools
import random

import pytest

from ruby.day_discover import discover

NOW = 1_900_000_800
H = 3600
UNTIL = NOW + 12 * H


def item(id, kind, title, status, start, end, minutes=0, rev=1, owner="o1"):
    return dict(id=id, kind=kind, title=title, status=status, start=start, end=end, minutes=minutes, rev=rev,
                owner=owner)


def interest(id, title, status="explicit", start=NOW - 86400, end=NOW + 30 * 86400):
    return item(id, "interest", title, status, start, end)


def resource(id, title, minutes=60, status="available", start=NOW, end=NOW + 12 * H):
    return item(id, "resource", title, status, start, end, minutes)


def snap(*items, now=NOW, until=UNTIL):
    return {"now": now, "until": until, "items": list(items)}


PAINT = interest("i1", "Learn watercolor landscape painting")
STUDIO = resource("r1", "Watercolor landscape painting open studio", minutes=90)
ALL_DAY = [[NOW, UNTIL]]


def test_matching_interest_and_resource_yield_available_lead():
    assert discover(snap(PAINT, STUDIO), ALL_DAY, []) == [
        {"interest": "i1", "resource": "r1", "start": NOW, "end": NOW + 90 * 60, "reason": "available"}]


def test_freed_slot_preferred_and_reason_new_window_only_when_fully_contained():
    freed = [[NOW + 4 * H, NOW + 6 * H]]
    out = discover(snap(PAINT, STUDIO), ALL_DAY, freed)
    assert out == [{"interest": "i1", "resource": "r1", "start": NOW + 4 * H, "end": NOW + 4 * H + 5400,
                    "reason": "new_window"}]
    short = [[NOW + 4 * H, NOW + 5 * H]]  # 60 freed minutes cannot hold 90
    assert discover(snap(PAINT, STUDIO), ALL_DAY, short)[0]["reason"] == "available"
    assert discover(snap(PAINT, STUDIO), ALL_DAY, short)[0]["start"] == NOW


def test_freed_outside_gaps_never_counts_new_blockers_win():
    blocker = item("e1", "event", "Fictional planning sync", "active", NOW + 4 * H, NOW + 6 * H)
    out = discover(snap(PAINT, STUDIO, blocker), ALL_DAY, [[NOW + 4 * H, NOW + 6 * H]])
    assert out[0]["reason"] == "available"
    assert not (out[0]["start"] < NOW + 6 * H and NOW + 4 * H < out[0]["end"])


def test_active_event_blocks_even_if_gap_list_is_stale_cancelled_does_not():
    busy = item("e1", "event", "Fictional review", "active", NOW, UNTIL)
    assert discover(snap(PAINT, STUDIO, busy), ALL_DAY, []) == []
    gone = dict(busy, status="cancelled")
    assert len(discover(snap(PAINT, STUDIO, gone), ALL_DAY, [])) == 1


@pytest.mark.parametrize("title", [
    "No longer interested in watercolor landscape painting",
    "Not into watercolor landscape painting anymore",
    "Stopped watercolor landscape painting",
    "I don't want watercolor landscape painting",
])
def test_negated_or_disowned_interest_rejected(title):
    assert discover(snap(interest("i1", title), STUDIO), ALL_DAY, []) == []


@pytest.mark.parametrize("title", [
    "Dana's watercolor landscape painting hobby",
    "Watercolor landscape painting lessons for my nephew",
    "She wants watercolor landscape painting",
])
def test_third_party_interest_rejected(title):
    assert discover(snap(interest("i1", title), STUDIO), ALL_DAY, []) == []


@pytest.mark.parametrize("title", [
    "Maybe watercolor landscape painting",
    "Watercolor landscape painting?",
    "Considering watercolor landscape painting someday",
])
def test_uncertain_interest_rejected(title):
    assert discover(snap(interest("i1", title), STUDIO), ALL_DAY, []) == []


def test_stale_future_and_withdrawn_interests_rejected():
    stale = dict(PAINT, start=NOW - 9 * 86400, end=NOW)
    future = dict(PAINT, start=NOW + H, end=NOW + 9 * 86400)
    withdrawn = dict(PAINT, status="withdrawn")
    for i in (stale, future, withdrawn):
        assert discover(snap(i, STUDIO), ALL_DAY, []) == []


def test_duplicate_interests_rejected():
    twin = interest("i2", "Watercolor landscape painting practice")
    assert discover(snap(PAINT, twin, STUDIO), ALL_DAY, []) == []


def test_conflicting_withdrawn_or_negated_statement_vetoes_interest():
    old = interest("i2", "Watercolor landscape painting", status="withdrawn")
    neg = interest("i3", "Not doing watercolor landscape painting")
    assert discover(snap(PAINT, old, STUDIO), ALL_DAY, []) == []
    assert discover(snap(PAINT, neg, STUDIO), ALL_DAY, []) == []
    expired_old = interest("i4", "Watercolor landscape painting", start=NOW - 9 * 86400, end=NOW - 86400)
    assert len(discover(snap(PAINT, expired_old, STUDIO), ALL_DAY, [])) == 1


def test_weak_or_generic_overlap_rejected():
    one_term = resource("r2", "Landscape photography walk")
    generic = resource("r3", "Learn something new: open class session")
    i = interest("i1", "Learn something new in an open class")
    assert discover(snap(PAINT, one_term), ALL_DAY, []) == []
    assert discover(snap(i, generic), ALL_DAY, []) == []
    partial = interest("i5", "Watercolor painting, cello duets and chess openings")
    assert discover(snap(partial, STUDIO), ALL_DAY, []) == []


def test_ordinary_inflections_match_without_codes():
    i = interest("i1", "Get better at bouldering technique")
    r = resource("r9", "Bouldering techniques clinic", minutes=45)
    assert discover(snap(i, r), ALL_DAY, [])[0]["resource"] == "r9"


def test_open_task_duplicate_excluded_closed_task_ignored():
    task = item("t1", "task", "Book watercolor painting studio time", "open", NOW - H, NOW + 86400, minutes=30)
    assert discover(snap(PAINT, STUDIO, task), ALL_DAY, []) == []
    assert len(discover(snap(PAINT, STUDIO, dict(task, status="done")), ALL_DAY, [])) == 1


def test_resource_status_window_and_duration_respected():
    assert discover(snap(PAINT, dict(STUDIO, status="withdrawn")), ALL_DAY, []) == []
    late = dict(STUDIO, start=UNTIL, end=UNTIL + 4 * H)
    assert discover(snap(PAINT, late), ALL_DAY, []) == []
    small = [[NOW, NOW + 3600]]
    assert discover(snap(PAINT, STUDIO), small, []) == []
    window = dict(STUDIO, start=NOW + 2 * H, end=NOW + 4 * H)
    out = discover(snap(PAINT, window), ALL_DAY, [])
    assert out[0]["start"] == NOW + 2 * H and out[0]["end"] <= NOW + 4 * H
    ends_soon = dict(PAINT, end=NOW + H)  # interest window ends before 90 minutes fit
    assert discover(snap(ends_soon, STUDIO), ALL_DAY, []) == []


def test_negated_resource_rejected():
    r = dict(STUDIO, title="No watercolor landscape painting studio this week")
    assert discover(snap(PAINT, r), ALL_DAY, []) == []


def test_no_overlap_distinct_and_capped_at_three():
    topics = [("alpha", "Fictional zorvian glassblowing"), ("beta", "Fictional quellish bookbinding"),
              ("gamma", "Fictional marrow kite building"), ("delta", "Fictional tessel lute repair"),
              ("eps", "Fictional ombrine cheese aging")]
    items = []
    for k, (n, t) in enumerate(topics):
        items.append(interest(f"i_{n}", f"Explore {t.split(' ', 1)[1]}"))
        items.append(resource(f"r_{n}", f"{t.split(' ', 1)[1]} drop-in", minutes=60))
        items.append(resource(f"r_{n}2", f"{t.split(' ', 1)[1]} open bench", minutes=60))
    out = discover(snap(*items), ALL_DAY, [])
    assert len(out) == 3
    assert len({o["interest"] for o in out}) == 3 and len({o["resource"] for o in out}) == 3
    for a, b in itertools.combinations(out, 2):
        assert a["end"] <= b["start"] or b["end"] <= a["start"]
    one_slot = discover(snap(*items), [[NOW, NOW + 90 * 60]], [])
    assert len(one_slot) == 1


def test_input_order_independent_and_inputs_preserved():
    other_i = interest("i7", "Practise cello sight reading duets")
    other_r = resource("r7", "Cello duets sight reading circle", minutes=60)
    task = item("t2", "task", "Renew fictional permit", "open", NOW - H, NOW + H, minutes=20)
    ev = item("e2", "event", "Fictional standup", "active", NOW + H, NOW + 2 * H)
    items = [PAINT, STUDIO, other_i, other_r, task, ev]
    gaps = [[NOW, NOW + H], [NOW + 2 * H, UNTIL]]
    freed = [[NOW + 5 * H, NOW + 7 * H]]
    s = snap(*items)
    before = copy.deepcopy((s, gaps, freed))
    expected = discover(s, gaps, freed)
    assert (s, gaps, freed) == before
    assert len(expected) == 2
    rng = random.Random(7)
    for _ in range(20):
        shuffled = items[:]
        rng.shuffle(shuffled)
        assert discover(snap(*shuffled), list(reversed(gaps)), freed) == expected


def test_output_carries_only_ids_and_ints():
    out = discover(snap(PAINT, STUDIO), ALL_DAY, [])
    assert set(out[0]) == {"interest", "resource", "start", "end", "reason"}
    assert "Watercolor" not in repr(out)


@pytest.mark.parametrize("bad", [
    lambda s: s.update(extra=1),
    lambda s: s.update(until=s["now"]),
    lambda s: s.update(until=s["now"] + 86401),
    lambda s: s["items"].append(dict(PAINT)),
    lambda s: s["items"][0].update(kind="note"),
    lambda s: s["items"][1].update(minutes=0),
    lambda s: s["items"][1].update(owner="o2"),
])
def test_malformed_snapshot_refused(bad):
    s = snap(dict(PAINT), dict(STUDIO))
    bad(s)
    with pytest.raises(ValueError):
        discover(s, ALL_DAY, [])


@pytest.mark.parametrize("gaps", [[[NOW + 5, NOW]], [[NOW, "x"]], [(NOW, NOW + 1, 2)], "gaps"])
def test_malformed_windows_refused(gaps):
    with pytest.raises(ValueError):
        discover(snap(PAINT, STUDIO), gaps, [])
