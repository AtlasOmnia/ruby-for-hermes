"""Repair 9 queue lane: bounded preview-only reconsideration of displaced ordinary work.

Real strict-shadow ``tick.run`` side by side: the unchanged default host versus the opt-in
``PreviewJudgment(..., reconsider_displaced=True)``. The chooser is a deterministic script (earliest dated
visible ref, else the first visible one; it obeys NOT NOW) -- these tests exercise Ruby's gate and holds, not
model judgment. Refs, topics and wording are fictional. No provider, transport, network or delivery.
"""
import json
import re
from contextlib import closing
from datetime import timedelta

import pytest

from test_preview_judgment import NOW, NORMAL, WORK, db, world  # noqa: F401 (fixtures)
from judge_helpers import decision
from r8_trace import REF_LINE
from test_r8_initiative import TEXT, insert, n2
from ruby import judge_tick, store, tick
from ruby.preview_judgment import PreviewJudgment
from ruby.router import RouterResult

A, B, C, Q = "scan:r9a", "scan:r9b", "scan:r9c", "scan:r9q"   # B is dated; Q sits in a quiet family context
DATED = dict(NORMAL, deadline=True)
THREE = [(A, "personal", None), (B, "personal", "2027-01-07"), (C, "personal", None)]
ITEMS = {A: NORMAL, B: DATED, C: dict(NORMAL), Q: WORK}
REASON = "displaced_reconsidered"


NOT_NOW = re.compile(r"^- (scan:r9[a-z]): ", re.M)


class Scripted:
    """Deterministic chooser over opaque refs; it obeys NOT NOW (the R8 fixture's pattern is r8-only)."""

    def __init__(self, policy, frame, lanes):
        self.policy, self.frame, self.lanes = policy, frame, lanes

    def wait_ready(self, *args, **kwargs):
        return RouterResult("ok")

    def complete(self, messages, *args, **kwargs):
        content = messages[-1]["content"]
        held = set(NOT_NOW.findall(content.partition("## NOT NOW")[2].partition("\n## ")[0]))
        pick = self.policy(self.frame, [r for r in REF_LINE.findall(content) if r not in held])
        if pick is None:
            return RouterResult("ok", decision("silent"))
        return RouterResult("ok", decision("offer", pick, TEXT, lane=self.lanes[pick]))


def quiet(f):
    return f["decision"] == "gated_silent" and f["gate"] == ["no_change"]


def cadence(n, step=30):
    return [NOW + timedelta(minutes=step * i) for i in range(n)]


def drive(world, db, rows, *, flag, times, policy=None, grant=lambda i: "v1", before=None, items=ITEMS):
    """One real tick per given check time; a fresh host object each tick (a process restart between checks)."""
    lanes = {ref: "personal" for ref in items}   # every fictional row here is personal
    insert(world, rows, times[0])
    frames = []
    for i, when in enumerate(times):
        if before is not None:
            before(i)
        judge = Scripted(policy or n2(dated={B}), i, lanes)
        kw = {"reconsider_displaced": True} if flag else {}
        host = PreviewJudgment(db, "ruby", judge, lambda row: items[row["ref"]], lambda i=i: grant(i), **kw)
        r = tick.run(now=when, judge_router=judge, clock=lambda: 0, preview_judgment=host)
        frames.append({"min": int((when - times[0]).total_seconds() // 60), "decision": r.get("decision"),
                       "reason": r.get("reason"), "gate": (r.get("gate_reason") or "").split(","),
                       "pick": r.get("item_ref")})
    with closing(store.open_store(world.data)) as conn:
        assert not conn.execute("SELECT 1 FROM deliveries").fetchone()
        offers = [tuple(r) for r in conn.execute("SELECT item_ref,shadow FROM offers ORDER BY id")]
        per_tick = conn.execute("SELECT MAX(n) FROM (SELECT COUNT(*) n FROM offers GROUP BY tick_id)").fetchone()[0]
        assert per_tick in (None, 1)                      # one contact per frame at most
        state = store.get_wake_state(conn) or {}
    return frames, offers, state


def contacts(frames):
    return {f["pick"]: f["min"] for f in frames if f["reason"] == "shadow_prepared"}


def show(frames):
    return "\n" + "\n".join(json.dumps(f) for f in frames)


# -- paired: three competing items including a deadline -------------------------------------------------------

def test_default_control_keeps_r8_waits(world, db):
    frames, offers, state = drive(world, db, THREE, flag=False, times=cadence(14))
    assert contacts(frames) == {B: 0, A: 180, C: 360}, show(frames)
    assert all(REASON not in f["gate"] for f in frames) and "preview_displaced" not in state
    assert offers == [(B, 1), (A, 1), (C, 1)]


def test_opt_in_gives_second_and_third_the_next_checks(world, db):
    frames, offers, state = drive(world, db, THREE, flag=True, times=cadence(8))
    assert contacts(frames) == {B: 0, A: 30, C: 60}, show(frames)
    assert frames[1]["gate"][0] == REASON and frames[2]["gate"][0] == REASON, show(frames)
    # The chain ends when nothing displaced remains: ordinary silence, no loop, no extra offer.
    assert all(quiet(f) for f in frames[3:]), show(frames)
    assert offers == [(B, 1), (A, 1), (C, 1)]
    assert "preview_displaced" not in state


def test_default_host_flag_is_off():
    host = PreviewJudgment(None, "ruby", None, lambda row: None, lambda: "v1")
    assert host.reconsider_displaced is False


# -- negative controls -----------------------------------------------------------------------------------------

def test_silent_reconsideration_is_not_retried(world, db):
    def policy(frame, refs):
        return None if frame == 1 else n2(dated={B})(frame, refs)
    frames, offers, _ = drive(world, db, THREE, flag=True, times=cadence(6), policy=policy)
    assert frames[1]["gate"][0] == REASON and frames[1]["decision"] == "model_silent", show(frames)
    assert all(quiet(f) for f in frames[2:]) and offers == [(B, 1)], show(frames)


def test_prior_deliberate_silence_is_not_displacement(world, db):
    rows = [(A, "personal", None)]

    def policy(frame, refs):
        return None if frame == 0 else n2(dated={B})(frame, refs)

    def before(i):
        if i == 1:
            insert(world, [(B, "personal", "2027-01-07")], NOW + timedelta(minutes=30))
    frames, offers, _ = drive(world, db, rows, flag=True, times=cadence(5), policy=policy, before=before)
    assert frames[0]["decision"] == "model_silent" and contacts(frames) == {B: 30}, show(frames)
    assert all(quiet(f) for f in frames[2:]) and offers == [(B, 1)], show(frames)


def test_quiet_family_item_is_never_reconsidered(world, db):
    rows = [(A, "personal", None), (B, "personal", "2027-01-07"), (Q, "personal", None)]
    frames, offers, _ = drive(world, db, rows, flag=True, times=cadence(5))
    assert contacts(frames) == {B: 0, A: 30}, show(frames)
    assert all(quiet(f) for f in frames[2:]) and Q not in contacts(frames), show(frames)


def test_held_displaced_item_does_not_wake(world, db, monkeypatch):
    real = judge_tick._held_back
    monkeypatch.setattr(judge_tick, "_held_back", lambda conn, records, now, *a, **kw: {
        **real(conn, records, now, *a, **kw), **({C: "handling"} if now > NOW else {})})
    rows = [(B, "personal", "2027-01-07"), (C, "personal", None)]
    frames, offers, _ = drive(world, db, rows, flag=True, times=cadence(3))
    assert contacts(frames) == {B: 0} and quiet(frames[1]), show(frames)


def test_changed_generation_expires_the_hint(world, db):
    frames, offers, _ = drive(world, db, THREE, flag=True, times=cadence(3), grant=lambda i: "v1" if i == 0 else "v2")
    assert contacts(frames) == {B: 0} and quiet(frames[1]), show(frames)


def test_resolved_item_is_not_reconsidered(world, db):
    rows = [(B, "personal", "2027-01-07"), (C, "personal", None)]

    def before(i):
        if i == 1:
            with closing(store.open_store(world.data)) as conn, conn:
                conn.execute("UPDATE candidates SET status='done' WHERE item_ref=?", (C,))
    frames, offers, _ = drive(world, db, rows, flag=True, times=cadence(3), before=before)
    assert C not in contacts(frames) and all(REASON not in f["gate"] for f in frames), show(frames)


def test_missed_check_expires_the_hint(world, db):
    times = [NOW, NOW + timedelta(minutes=60), NOW + timedelta(minutes=90)]
    frames, offers, _ = drive(world, db, THREE, flag=True, times=times)
    assert contacts(frames) == {B: 0} and all(quiet(f) for f in frames[1:]), show(frames)


def test_switching_off_ignores_a_stored_hint(world, db):
    rows = THREE
    lanes = {ref: lane for ref, lane, _ in rows}
    insert(world, rows, NOW)
    for i, flag in enumerate((True, False)):
        judge = Scripted(n2(dated={B}), i, lanes)
        host = PreviewJudgment(db, "ruby", judge, lambda row: ITEMS[row["ref"]], lambda: "v1",
                               reconsider_displaced=flag)
        r = tick.run(now=NOW + timedelta(minutes=30 * i), judge_router=judge, clock=lambda: 0,
                     preview_judgment=host)
        if i == 0:
            with closing(store.open_store(world.data)) as conn:
                hint = store.get_wake_state(conn)["preview_displaced"]
            assert len(hint) == 2 and all(len(h) == 64 and int(h, 16) >= 0 for h in hint)  # opaque only
    assert r["reason"] == "no_change" and r["gate_reason"] == "no_change", r


def test_item_turning_quiet_before_its_check_does_not_wake(world, db):
    items = dict(ITEMS)

    def before(i):
        if i == 1:
            items[A] = items[C] = WORK          # both displaced rows now sit in a family hold
    frames, offers, _ = drive(world, db, THREE, flag=True, times=cadence(3), before=before, items=items)
    assert contacts(frames) == {B: 0} and quiet(frames[1]) and quiet(frames[2]), show(frames)


def test_coincident_wake_picking_new_work_ends_the_chain(world, db):
    D = "scan:r9d"
    items = dict(ITEMS, **{D: dict(NORMAL)})

    def policy(frame, refs):
        return D if D in refs else n2(dated={B})(frame, refs)

    def before(i):
        if i == 1:
            insert(world, [(D, "personal", None)], NOW + timedelta(minutes=30))
    frames, offers, _ = drive(world, db, THREE, flag=True, times=cadence(4), policy=policy, before=before,
                              items=items)
    assert "material_change" in frames[1]["gate"] and contacts(frames) == {B: 0, D: 30}, show(frames)
    assert quiet(frames[2]) and quiet(frames[3]), show(frames)   # no re-arm without a strictly smaller set


@pytest.mark.parametrize("flag", [False, True])
def test_isolated_item_unchanged(world, db, flag):
    frames, offers, state = drive(world, db, [(A, "personal", None)], flag=flag, times=cadence(3))
    assert contacts(frames) == {A: 0} and all(quiet(f) for f in frames[1:]), show(frames)
    assert "preview_displaced" not in state
