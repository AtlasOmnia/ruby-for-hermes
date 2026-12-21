"""Phase 2 retry lane: one real shadow core per chronology, scripted routers only.

A deferral during an explicit family block is reconsidered once, at the first
cadence boundary after the block's verified end. Missing history fails closed.
"""
from contextlib import closing

import pytest

from ruby import judge_tick, phone, store, tick
from ruby.preview_evidence import Block, Snapshot
from ruby.preview_judgment import PreviewJudgment
from ruby.preview_labels import Labeler
from test_loop_ledger import at, world  # noqa: F401  (fixture)
from test_preview_judgment import db  # noqa: F401  (fixture)
from test_preview_followthrough import add, private, rule
from test_preview_judgment import Fixture
from test_preview_labels import G, Router

DAY = int(at(1, 4, 8).timestamp())


def family(start_h, end_h, start_m=0, end_m=0, context="family"):
    return Block(G, "explicit_user", DAY + int((start_h - 8) * 3600 + start_m * 60),
                 DAY + int((end_h - 8) * 3600 + end_m * 60), context)


def run(world, now, blocks=()):
    with closing(store.open_store(world.data)) as core, private(world) as db:
        rows, _ = judge_tick.candidate_records(core, now)
        labels = Labeler(db, Snapshot(G, (), tuple(blocks)), now, router=Router())
        labels.prepare(rows)
        judge = Fixture(lambda: None)
        preview = PreviewJudgment(db, "ruby", judge, labels.lookup, lambda: "v1")
        before = core.execute("SELECT count(*) FROM offers").fetchone()[0]
        result = tick.run(now=now, judge_router=judge, clock=lambda: 0, preview_judgment=preview)
        offers = list(core.execute("SELECT item_ref,shadow FROM offers ORDER BY id"))[before:]
        assert not core.execute("SELECT 1 FROM deliveries UNION ALL SELECT 1 FROM proposals").fetchone()
        marker = (store.get_wake_state(core) or {}).get("preview_retry")
        print(now.isoformat(), result["decision"], result["gate_reason"], result["reason"], len(offers),
              "judged" if hasattr(judge, "text") else "-", "marker" if marker else "-")
        return result, [tuple(o) for o in offers], hasattr(judge, "text"), marker


def expect(got, reason, *, gate=None, offers=0, judged=None, marker=None):
    result, made, asked, armed = got
    assert result["reason"] == reason, result
    if gate is not None:
        assert result["gate_reason"] == gate, result
    assert len(made) == offers and all(o[1] == 1 for o in made)
    if judged is not None:
        assert asked == judged
    if marker is not None:
        assert bool(armed) == marker


def deferred(world, block):
    rule(world)
    add(world, at(1, 4, 9))
    expect(run(world, at(1, 4, 9), [block]), "defer", judged=True, marker=True)


@pytest.mark.parametrize("history", ["retain", "switch"])
def test_long_block_reconsidered_at_first_tick_after_verified_end(world, history):
    block = family(8, 11)
    deferred(world, block)
    # The next cadence is provably still blocked: no wake, no consumed hint.
    for hh, mm in ((9, 30), (10, 0), (10, 30)):
        expect(run(world, at(1, 4, hh, mm), [block]), "no_change", judged=False, marker=True)
    after = [block] if history == "retain" else [family(11, 11, 0, 30, "solo")]
    expect(run(world, at(1, 4, 11), after), "shadow_prepared", gate="not_before_reached", offers=1,
           judged=True)


def test_very_long_block_waits_without_rolling(world):
    block = family(8, 14, end_m=30)
    deferred(world, block)
    for hh, mm in ((9, 30), (10, 0), (11, 30)):
        expect(run(world, at(1, 4, hh, mm), [block]), "no_change", judged=False, marker=True)
    # The ordinary max-silence wake may judge again; a new deferral re-targets the same verified end.
    expect(run(world, at(1, 4, 12), [block]), "defer", gate="max_silence", judged=True, marker=True)
    for hh, mm in ((12, 30), (14, 0)):
        expect(run(world, at(1, 4, hh, mm), [block]), "no_change", judged=False, marker=True)
    expect(run(world, at(1, 4, 14, 30), [block]), "shadow_prepared", gate="not_before_reached", offers=1)


def test_short_block_keeps_next_cadence_retry(world):
    block = family(8, 9, end_m=20)
    deferred(world, block)
    expect(run(world, at(1, 4, 9, 30), [block]), "shadow_prepared", gate="not_before_reached", offers=1)


@pytest.mark.parametrize("end", [(9, 20), (11, 0)])
def test_lost_history_fails_closed_with_reason(world, end):
    block = family(8, end[0], end_m=end[1])
    deferred(world, block)
    target = at(1, 4, 9, 30) if end == (9, 20) else at(1, 4, 11)
    expect(run(world, target, []), "retry_unverified", gate="not_before_reached", judged=False, marker=False)
    # Safe recovery: the next tick is an ordinary gated tick, never a rolling retry.
    expect(run(world, target.replace(minute=30) if target.minute == 0 else at(1, 4, 10), []),
           "no_change", judged=False, marker=False)


def test_still_blocked_at_target_is_not_rearmed(world):
    deferred(world, family(8, 11))
    extended = [family(8, 11), family(11, 12)]
    expect(run(world, at(1, 4, 11), extended), "defer", gate="not_before_reached", judged=False, marker=False)
    expect(run(world, at(1, 4, 11, 30), extended), "no_change", judged=False, marker=False)
    expect(run(world, at(1, 4, 12), extended[1:]), "no_change", judged=False)


def test_missed_target_slot_is_not_a_blanket_wake(world):
    block = family(8, 11)
    deferred(world, block)
    expect(run(world, at(1, 4, 11, 30), [block]), "no_change", judged=False)


def test_pause_at_target_blocks_contact(world):
    block = family(8, 11)
    deferred(world, block)
    assert phone.write_phone_hold(world.data, command="pause", now=at(1, 4, 10, 55),
                                  expires_at=at(1, 4, 11, 20), source={})
    result, made, asked, _ = run(world, at(1, 4, 11), [block])
    assert (result["decision"], result["reason"], made, asked) == ("held", "HOLD", [], False)
    # The pause outlives the one target slot; the hint is not rolled forward.
    expect(run(world, at(1, 4, 11, 30), [block]), "no_change", judged=False)


def test_inferred_style_hold_without_rule_is_not_held(world):
    # Control: no confirmed rule, so the block alone neither holds nor re-targets.
    add(world, at(1, 4, 9))
    expect(run(world, at(1, 4, 9), [family(8, 11)]), "shadow_prepared", offers=1, marker=False)


def test_deadline_competitor_unchanged_during_block(world):
    rule(world)
    add(world, at(1, 4, 9), text="Review blueprint by noon")
    expect(run(world, at(1, 4, 9), [family(8, 11)]), "shadow_prepared", offers=1, marker=False)


def test_lost_history_does_not_stall_a_material_change(world):
    # A genuine change wakes the standard gate; the retry hint is not consulted.
    deferred(world, family(8, 9, end_m=20))
    add(world, at(1, 4, 9, 25), "scan:due", "Submit form by noon")
    got = run(world, at(1, 4, 9, 30), [])
    assert got[0]["gate_reason"].startswith("material_change") and got[0]["decision"] == "offer"
    expect(got, "shadow_prepared", offers=1, judged=True)


@pytest.mark.parametrize("history", ["retain", "cleared"])
def test_selection_long_block_resumes_after_verified_end(world, db, history):
    from dataclasses import replace
    from datetime import timedelta
    from test_preview_judgment import NOW, STAMP
    from test_preview_stale import fire, stage
    s = stage(world)
    s = replace(s, entries=tuple(replace(b, until=STAMP + 3 * 3600) for b in s.entries),
                blocks=(Block(s.grant, "explicit_user", STAMP, STAMP + 5400, "family"),))
    ref = s.entries[0].row["ref"]
    assert fire(world, db, s, NOW, ref)[1:] == ([], True, 1)
    for minutes in (30, 60):
        assert fire(world, db, s, NOW + timedelta(minutes=minutes), ref) == ("no_change", [], True, 0)
    # Selection's existing contract: a verified native binding without an
    # active block is neutral, so a cleared calendar is not lost history.
    end = s if history == "retain" else replace(s, blocks=())
    assert fire(world, db, end, NOW + timedelta(minutes=90), ref) == ("shadow_prepared", [(ref, 1)], False, 1)
