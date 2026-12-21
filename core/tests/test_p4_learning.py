"""Phase 4 learning: paired synthetic shadow timelines and durable personal advice.

Only invented toy data. Every unit observation reopens the private database so
learning must survive a fresh connection. Shadow timelines reuse the real core
chronology helpers from test_preview_followthrough; only routers are scripted.
"""
from contextlib import closing
import sqlite3

import pytest

from ruby import personal
from test_loop_ledger import at, world  # noqa: F401  (fixture)
from test_preview_followthrough import add, check, private, rule

DAY = 86400
T0 = int(at(1, 4).timestamp())


def toy(topic="work", contexts=("family",), routine=True, deadline=False, cents=None):
    return dict(topic=topic, contexts=list(contexts), routine=routine, deadline=deadline, cents=cents)


def observe(path, profile, now, item, event, outcome):
    with closing(sqlite3.connect(path)) as db, db:
        return personal.observe(db, profile, now, item, event, outcome)["recorded"]


def read(path, profile, now, item):
    with closing(sqlite3.connect(path)) as db:
        return personal.decide(db, profile, now, item), personal.hold_kind(db, profile, now, item)


def state(path, profile, now):
    with closing(sqlite3.connect(path)) as db:
        return personal.manage(db, profile, now, dict(op="state"))


def train(path, profile, outcome, item=None, start=T0, events="e"):
    for i in range(3):
        assert observe(path, profile, start + i * DAY, item or toy(), f"{events}{i}", outcome)
    return start + 2 * DAY


NEUTRAL = dict(timing="normal", rank=0, priorities=[])


# Shadow timelines: identical chronology, only the feedback differs.

@pytest.mark.parametrize("outcome", ["rejected", "accepted", "ignored", None])
def test_paired_shadow_timeline_with_and_without_feedback(world, outcome):
    for day in (4, 6, 8):
        add(world, at(1, day), f"scan:plan{day}", f"Review drawing {day}")
        item = check(world, at(1, day), "shadow_prepared", close=True)
        if outcome:
            with private(world) as db, db:
                assert personal.observe(db, "ruby", int(at(1, day, 9, 1).timestamp()), item,
                                        f"offer-day{day}", outcome)["recorded"]
    add(world, at(1, 11))
    if outcome != "rejected":
        # Silence, approval and no feedback never create a hold.
        item = check(world, at(1, 11), "shadow_prepared")
        with private(world) as db:
            assert personal.hold_kind(db, "ruby", int(at(1, 11).timestamp()), item) is None
            prefs = personal.manage(db, "ruby", int(at(1, 11).timestamp()), dict(op="state"))["preferences"]
        assert [p["evidence"] for p in prefs] == ([{"accepted": 3, "rejected": 0, "corrected": 0}]
                                                   if outcome == "accepted" else [])
        return
    # Actual inferred hold, durable across separate connections and ticks.
    item = check(world, at(1, 11), "defer")
    with private(world) as db:
        assert personal.hold_kind(db, "ruby", int(at(1, 11).timestamp()), item) == "inferred"
    # 71.5h: still held. 72h is the first eligible wake: lifted exactly once.
    check(world, at(1, 14, 8, 30), "defer", gate="max_silence")
    check(world, at(1, 14), "shadow_prepared", gate="not_before_reached")


@pytest.mark.parametrize("restriction", ["edit_lower", "family_rule"])
def test_inferred_age_lift_never_overrides_explicit_restriction(world, restriction):
    for day in (4, 6, 8):
        add(world, at(1, day), f"scan:plan{day}", f"Review drawing {day}")
        check(world, at(1, day), "shadow_prepared", reject=at(1, day, 9, 1), close=True)
    stamp = int(at(1, 10).timestamp())
    with private(world) as db, db:
        if restriction == "edit_lower":
            row, = personal.manage(db, "ruby", stamp, dict(op="state"))["preferences"]
            assert row["kind"] == "inferred" and row["active"]
            personal.manage(db, "ruby", stamp, dict(op="edit", id=row["id"], proposal=dict(choice="lower")))
        else:
            personal.confirm(db, "ruby", stamp, personal.propose("Defer routine work during family time"))
        kinds = [p["kind"] for p in personal.manage(db, "ruby", stamp, dict(op="state"))["preferences"]]
    assert kinds == ["explicit"]  # shadowed inference is discarded, not kept to wake later
    add(world, at(1, 11))
    check(world, at(1, 11), "defer")
    check(world, at(1, 14, 8, 30), "defer", gate="max_silence")
    # Unlike the inferred timeline, the 72h wake brings no retry and no offer.
    check(world, at(1, 14), "no_change", gate="no_change")
    item = check(world, at(1, 14, 11, 30), "defer", gate="max_silence")
    with private(world) as db:
        assert personal.hold_kind(db, "ruby", int(at(1, 14, 11, 30).timestamp()), item) == "explicit"


def test_inferred_hold_never_defers_verified_deadline(world):
    for day in (4, 6, 8):
        add(world, at(1, day), f"scan:plan{day}", f"Review drawing {day}")
        check(world, at(1, day), "shadow_prepared", reject=at(1, day, 9, 1), close=True)
    add(world, at(1, 11), text="Review blueprint by noon")
    item = check(world, at(1, 11), "shadow_prepared")
    assert item["deadline"] is True


def test_family_rule_reference_still_holds(world):
    # Adjacent positive control for the shared harness.
    rule(world)
    add(world, at(1, 4))
    check(world, at(1, 4), "defer")


# Unit level: durability, negatives and controls (fresh connection per call).

def test_strong_positive_and_explicit_negative_are_durable(tmp_path):
    path = tmp_path / "private.db"
    last = train(path, "pos", "accepted")
    train(path, "neg", "rejected")
    for now in (last + 1, last + 26 * DAY):
        assert read(path, "pos", now, toy()) == (dict(NEUTRAL, rank=1), None)
        assert read(path, "neg", now, toy()) == (dict(NEUTRAL, rank=-1, timing="defer"), "inferred")
    view, = state(path, "neg", last + 1)["preferences"]
    assert view["active"] and view["confidence"] == pytest.approx(.75)
    assert view["summary"] == "Defer routine work without a deadline."
    # Bounded memory: once the first vote leaves the 30 day window it is not a trend.
    assert read(path, "neg", T0 + 30 * DAY, toy()) == (NEUTRAL, None)
    # Two rejections alone are not a trend (only short cooling, checked separately).
    train2 = tmp_path / "two.db"
    for i in range(2):
        observe(train2, "neg", T0 + i * DAY, toy(), f"x{i}", "rejected")
    assert read(train2, "neg", T0 + 3 * DAY, toy()) == (NEUTRAL, None)


def test_no_response_is_never_negative(tmp_path):
    path = tmp_path / "private.db"
    for i in range(10):
        assert observe(path, "quiet", T0 + i * 3600, toy(), f"s{i}", "ignored")
    assert state(path, "quiet", T0 + DAY)["preferences"] == []
    assert read(path, "quiet", T0 + 3600, toy()) == (NEUTRAL, None)
    # Paired: two rejections plus silence equals two rejections alone.
    paired = tmp_path / "paired.db"
    for p in (path, paired):
        for i in range(2):
            observe(p, "mixed", T0 + i * DAY, toy(), f"r{i}", "rejected")
    for i in range(6):
        observe(path, "mixed", T0 + DAY + (i + 1) * 3600, toy(), f"q{i}", "ignored")
    for now in (T0 + DAY + 7 * 3600, T0 + 3 * DAY):
        assert read(path, "mixed", now, toy()) == read(paired, "mixed", now, toy())
    assert read(path, "mixed", T0 + 3 * DAY, toy()) == (NEUTRAL, None)


def test_unrelated_topics_and_scopes_are_controls(tmp_path):
    path = tmp_path / "private.db"
    last = train(path, "ruby", "rejected") + 3600
    assert read(path, "ruby", last, toy())[1] == "inferred"
    for other in (toy("travel"), toy("meeting"), toy(contexts=("professional",)),
                  toy(contexts=("family", "personal")), toy(routine=False),
                  toy(routine=False, deadline=True), toy(contexts=())):
        assert read(path, "ruby", last, other) == (NEUTRAL, None), other
    # Context-free and contradictory-context feedback is never learned.
    for i, item in enumerate((toy(contexts=()), toy(contexts=("family", "solo")))):
        for j in range(3):
            assert observe(path, "blank", T0 + j * DAY, item, f"b{i}{j}", "rejected")
    assert state(path, "blank", T0 + 3 * DAY)["preferences"] == []


def test_deadline_feedback_never_defers(tmp_path):
    path = tmp_path / "private.db"
    item = toy(routine=False, deadline=True)
    last = train(path, "ruby", "rejected", item=item)
    decision, kind = read(path, "ruby", last + 3600, item)
    assert decision == dict(NEUTRAL, rank=-1) and kind is None


def test_explicit_rule_shields_and_outlives_inference(tmp_path):
    path = tmp_path / "private.db"
    train(path, "ruby", "accepted")  # inferred promotion before the rule
    stamp = T0 + 3 * DAY
    with closing(sqlite3.connect(path)) as db, db:
        personal.confirm(db, "ruby", stamp, personal.propose("Defer routine work during family time"))
    for i in range(3):  # later approvals cannot erode the explicit restriction
        assert observe(path, "ruby", stamp + (i + 1) * DAY, toy(), f"a{i}", "accepted")
    prefs = state(path, "ruby", stamp + 4 * DAY)["preferences"]
    assert [p["kind"] for p in prefs] == ["explicit"]
    assert read(path, "ruby", stamp + 4 * DAY, toy()) == (dict(NEUTRAL, timing="defer", rank=-2), "explicit")
    assert read(path, "ruby", stamp + 4 * DAY, toy(deadline=True)) == (NEUTRAL, None)
    with closing(sqlite3.connect(path)) as db, db:
        personal.manage(db, "ruby", stamp + 5 * DAY, dict(op="disable", id=prefs[0]["id"]))
    # Disabled rule: the discarded inference does not wake up.
    assert read(path, "ruby", stamp + 5 * DAY, toy()) == (NEUTRAL, None)


def test_profiles_are_independent(tmp_path):
    path = tmp_path / "private.db"
    train(path, "alpha", "rejected", events="shared")
    last = train(path, "beta", "accepted", events="shared")  # same event ids, other profile
    assert read(path, "alpha", last + 1, toy())[0]["timing"] == "defer"
    assert read(path, "beta", last + 1, toy())[0] == dict(NEUTRAL, rank=1)
    assert read(path, "gamma", last + 1, toy()) == (NEUTRAL, None)
    with pytest.raises(ValueError):
        read(path, "Alpha", last + 1, toy())


def test_stale_and_replayed_reactions_are_ignored(tmp_path):
    path = tmp_path / "private.db"
    for i in range(2):
        assert observe(path, "ruby", T0 + i * DAY, toy(), f"e{i}", "rejected")
    # Replay of an already seen event, even after reopening, records nothing.
    assert not observe(path, "ruby", T0 + 2 * DAY, toy(), "e1", "rejected")
    # A late event stamped before the newest vote cannot extend the trend.
    assert observe(path, "ruby", T0 - 3600, toy(), "late", "rejected")
    assert read(path, "ruby", T0 + 3 * DAY, toy()) == (NEUTRAL, None)
    view, = state(path, "ruby", T0 + 3 * DAY)["preferences"]
    assert view["evidence"]["rejected"] == 2
    # Votes older than 30 days do not combine with fresh ones.
    old = tmp_path / "old.db"
    for i, stamp in enumerate((T0, T0 + 40 * DAY, T0 + 41 * DAY)):
        observe(old, "ruby", stamp, toy(), f"o{i}", "rejected")
    assert read(old, "ruby", T0 + 43 * DAY, toy()) == (NEUTRAL, None)
    # After deletion, reactions stamped at or before the cutoff are stale.
    gone = tmp_path / "gone.db"
    last = train(gone, "ruby", "rejected")
    row, = state(gone, "ruby", last + 1)["preferences"]
    with closing(sqlite3.connect(gone)) as db, db:
        personal.manage(db, "ruby", last + 10, dict(op="delete", id=row["id"]))
    for i in range(3):
        assert observe(gone, "ruby", last + 5 + i, toy(), f"pre{i}", "rejected")
    assert state(gone, "ruby", last + DAY)["preferences"] == []
    assert read(gone, "ruby", last + 20, toy()) == (NEUTRAL, None)


def test_cooling_is_separate_from_inference(tmp_path):
    path = tmp_path / "private.db"
    assert observe(path, "ruby", T0, toy(), "c0", "rejected")
    assert read(path, "ruby", T0 + 3600, toy()) == (dict(NEUTRAL, timing="defer"), "cooling")
    view, = state(path, "ruby", T0 + 3600)["preferences"]
    assert not view["active"] and view["confidence"] == 0 and view["pause_until"] == T0 + DAY
    assert read(path, "ruby", T0 + DAY + 1, toy()) == (NEUTRAL, None)
    # A same-day approval vetoes cooling; a trend is reported as inference, not cooling.
    mixed = tmp_path / "mixed.db"
    observe(mixed, "ruby", T0, toy(), "m0", "accepted")
    observe(mixed, "ruby", T0 + 600, toy(), "m1", "rejected")
    assert read(mixed, "ruby", T0 + 3600, toy()) == (NEUTRAL, None)
    trend = tmp_path / "trend.db"
    last = train(trend, "ruby", "rejected")
    assert read(trend, "ruby", last + 3600, toy())[1] == "inferred"
    view, = state(trend, "ruby", last + 3600)["preferences"]
    assert view["active"] and "pause_until" not in view
