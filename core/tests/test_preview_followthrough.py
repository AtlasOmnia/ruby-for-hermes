"""One real shadow core per chronology. Only the two routers are scripted."""
from contextlib import closing
import sqlite3

import pytest

from ruby import judge_tick, personal, store, tick
from ruby.preview_evidence import Block, Snapshot
from ruby.preview_judgment import PreviewJudgment
from ruby.preview_labels import Labeler
from test_loop_ledger import at, world
from test_preview_judgment import Fixture
from test_preview_labels import G, Router


def private(world):
    return closing(sqlite3.connect(world.data / "private.db"))


def add(world, now, ref="scan:blue", text="Review blueprint"):
    with closing(store.open_store(world.data)) as core, core:
        core.execute("INSERT INTO candidates(item_ref,lane,source,status,kind,text,created_at,source_profile) "
                     "VALUES (?,'work','session_scan','open','commitment',?,?,'ruby')", (ref, text, store.iso(now)))


def rule(world):
    with private(world) as db, db:
        personal.confirm(db, "ruby", int(at(1, 4).timestamp()),
                         personal.propose("Defer routine work during family time"))


def check(world, now, reason, *, family=True, gate=None, reject=None, close=False):
    day = int(now.replace(hour=8, minute=0).timestamp())
    block = Block(G, "explicit_user", day, day+4*3600, "family")
    assert (int(now.timestamp()) < block.until) == family
    with closing(store.open_store(world.data)) as core, private(world) as db:
        rows, _ = judge_tick.candidate_records(core, now)
        row, = rows
        labels = Labeler(db, Snapshot(G, (), (block,)), now, router=Router())
        labels.prepare(rows)
        item = labels.lookup(row)
        assert bool(item) == family
        judge = Fixture(lambda: None)
        preview = PreviewJudgment(db, "ruby", judge, labels.lookup, lambda: "v1")
        count = core.execute("SELECT count(*) FROM offers").fetchone()[0]
        result = tick.run(now=now, judge_router=judge, clock=lambda: 0, preview_judgment=preview)
        offers = list(core.execute("SELECT id,item_ref,shadow,time_critical FROM offers ORDER BY id"))[count:]
        print(now.isoformat(), result["gate_reason"], result["reason"], len(offers))
        if gate == 'not_before_reached' and reason == 'defer':
            assert result['decision'] == 'gated_silent' and not hasattr(judge, 'text')
            assert not store.get_wake_state(core).get('preview_retry')
        assert result["reason"] == reason, result
        if gate:
            assert result["gate_reason"] == gate
        assert not core.execute("SELECT 1 FROM deliveries UNION ALL SELECT 1 FROM proposals").fetchone()
        if reason != "shadow_prepared":
            assert not offers
            return item
        offer, = offers
        assert tuple(offer)[1:] == (row["ref"], 1, 0)
        if reject:
            with db:
                assert personal.observe(db, "ruby", int(reject.timestamp()), item,
                                        f"offer-{offer[0]}", "rejected")["recorded"]
        if close:
            core.execute("UPDATE candidates SET status='closed' WHERE item_ref=?", (row["ref"],))
        return item


@pytest.mark.parametrize("aligned", [True, False])
def test_trend_hold_lifts_at_max_age(world, aligned):
    for day in (4, 6, 8):
        add(world, at(1, day), f"scan:plan{day}", f"Review drawing {day}")
        check(world, at(1, day), "shadow_prepared", reject=at(1, day, 9, 1), close=True)
    add(world, at(1, 11))
    check(world, at(1, 11), "defer")
    if aligned:
        check(world, at(1, 14, 8, 30), "defer", gate="max_silence")
        item = check(world, at(1, 14), "shadow_prepared", gate="not_before_reached")
    else:
        check(world, at(1, 14, 8), "defer", gate="max_silence")
        check(world, at(1, 14, 8, 30), "defer", gate="not_before_reached")
        check(world, at(1, 14), "no_change")  # Eligibility alone cannot wake.
        item = check(world, at(1, 14, 11, 30), "shadow_prepared", gate="max_silence")
    with private(world) as db:
        assert personal.hold_kind(db, "ruby", int(at(1, 14).timestamp()), item) == "inferred"


def test_prose_deadline_not_held_by_family_rule(world):
    rule(world)
    add(world, at(1, 4), text="Review blueprint by noon")
    assert check(world, at(1, 4), "shadow_prepared")["deadline"]


def test_explicit_hold_not_lifted_by_age(world):
    rule(world)
    add(world, at(1, 4))
    check(world, at(1, 4), "defer")
    item = check(world, at(1, 8), "defer", gate="max_silence")
    with private(world) as db:
        assert personal.hold_kind(db, "ruby", int(at(1, 8).timestamp()), item) == "explicit"


def test_cooling_hold_resurfaces_after_pause(world):
    # Delayed feedback: let the independent three-day same-ref cooldown expire.
    add(world, at(1, 4))
    check(world, at(1, 4), "shadow_prepared", reject=at(1, 7, 9, 30))
    item = check(world, at(1, 8), "defer")
    check(world, at(1, 8, 9, 30), "shadow_prepared", gate="not_before_reached")
    with private(world) as db:
        assert personal.hold_kind(db, "ruby", int(at(1, 8).timestamp()), item) == "cooling"
        assert personal.hold_kind(db, "ruby", int(at(1, 8, 9, 30).timestamp()), item) is None


def test_context_hold_lifts_when_block_ends(world):
    rule(world)
    add(world, at(1, 4))
    check(world, at(1, 4), "defer")
    check(world, at(1, 4, 9, 30), "no_change", gate="no_change")
    check(world, at(1, 4, 12), "shadow_prepared", family=False, gate="max_silence")
    check(world, at(1, 4, 12, 30), "no_change", family=False)


def test_unchanged_retry_at_family_end(world):
    rule(world)
    add(world, at(1, 4, 11, 30))
    check(world, at(1, 4, 11, 30), "defer")
    check(world, at(1, 4, 12), "shadow_prepared", family=False, gate="not_before_reached")


@pytest.mark.parametrize("fault", ["foreign", "stale", "invalid", "overlap", "unprepared", "missing"])
def test_abstention_alone_cannot_authorize_retry(world, fault):
    rule(world)
    add(world, at(1, 4, 11, 30))
    check(world, at(1, 4, 11, 30), "defer")
    now = at(1, 4, 12)
    end = int(now.timestamp())
    with closing(store.open_store(world.data)) as core, private(world) as db:
        if fault == "foreign":
            with core:
                core.execute("UPDATE candidates SET source_profile='other'")
        rows, _ = judge_tick.candidate_records(core, now)
        block = Block(G, "model" if fault == "invalid" else "explicit_user", end-3600, end, "family")
        active = Block(G, "explicit_user", end, end+300, "family")
        blocks = {"overlap": (block, active, active), "missing": ()}.get(fault, (block,))
        labels = Labeler(db, Snapshot(G, (), blocks), at(1, 4, 13) if fault == "stale" else now, router=Router())
        if fault != "unprepared":
            labels.prepare(rows)
        judge = Fixture(lambda: None)
        preview = PreviewJudgment(db, "ruby", judge, labels.lookup, lambda: "v1")
        result = tick.run(now=now, judge_router=judge, clock=lambda: 0, preview_judgment=preview)
        print("injected fault", fault, result["decision"], result["reason"])
        assert result["gate_reason"] == "not_before_reached"
        assert not core.execute("SELECT 1 FROM offers").fetchone()

def test_retry_tick_stays_silent_before_max_age(world):
    rule(world)
    add(world, at(1, 4))
    check(world, at(1, 4), 'defer')
    with closing(store.open_store(world.data)) as db:
        marker = (store.get_wake_state(db) or {})["preview_retry"]
        check(world, at(1, 4, 9, 30), "no_change", gate="no_change")
        assert marker and (store.get_wake_state(db) or {})["preview_retry"] == marker
        check(world, at(1, 4, 12), "shadow_prepared", family=False)
        assert not (store.get_wake_state(db) or {}).get("preview_retry")


def test_lift_is_stable_across_assess_calls(world):
    test_trend_hold_lifts_at_max_age(world, True)


def test_hold_kind_agrees_with_decide(world):
    rule(world)
    with private(world) as db:
        for contexts, deadline, routine, expected in [(['family'], False, True, 'explicit'),
                (['family'], True, True, None), (['professional'], False, True, None),
                (['family'], False, False, None)]:
            item = dict(topic='work', contexts=contexts, routine=routine, deadline=deadline, cents=None)
            args = db, 'ruby', int(at(1, 5).timestamp()), item
            assert personal.hold_kind(*args) == expected
            assert (expected is None) == (personal.decide(*args)['timing'] == 'normal')


def test_released_item_not_reoffered_inside_topic_cooldown(world):
    test_trend_hold_lifts_at_max_age(world, True)
    check(world, at(1, 14, 12, 30), 'all_held_back:cooldown', family=False, gate='max_silence,held_back:1')