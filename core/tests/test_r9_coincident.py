"""Repair 9 queue2: a coincident, newly competing genuine deadline must not silently end the displaced chain.

Real strict-shadow ``tick.run`` with the deterministic chooser of ``test_r9_queue``; refs, topics and wording are
fictional. The opt-in grants exactly one extra carry of the already waiting rows when a frame's contact is a new,
dated, joined, normal-timing deadline. It grants nothing for silence, ordinary new work, an undated "deadline",
a second competing deadline, a changed generation or the default host.
"""
from datetime import timedelta

from test_preview_judgment import NOW, NORMAL, WORK, db, world  # noqa: F401 (fixtures)
from test_r8_initiative import insert, n2
from test_r9_queue import A, B, C, DATED, ITEMS, REASON, THREE, cadence, contacts, drive, quiet, show

D, E = "scan:r9d", "scan:r9e"


def arrive(world, *refs):
    """before(i): fictional dated row ``refs[k]`` (None: nothing) appears just before frame k + 1."""
    def before(i):
        if 1 <= i <= len(refs) and refs[i - 1] is not None:
            insert(world, [(refs[i - 1], "personal", "2027-01-05")], NOW + timedelta(minutes=30 * i))
    return before


def newest_first(*new):
    """Pick a newly arrived row when visible, else the R8 policy (earliest dated, else first visible)."""
    def policy(frame, refs):
        return next((r for r in new if r in refs), None) or n2(dated={B})(frame, refs)
    return policy


def run(world, db, *, flag=True, new=(D,), items=None, n=8, policy=None, grant=lambda i: "v1"):
    items = items or dict(ITEMS, **{r: DATED for r in new if r})
    return drive(world, db, THREE, flag=flag, times=cadence(n), policy=policy or newest_first(*filter(None, new)),
                 before=arrive(world, *new), items=items, grant=grant)


# -- red/green: the competing deadline keeps the already waiting routine work queued ---------------------------

def test_new_deadline_carries_the_waiting_rows_once(world, db):
    frames, offers, state = run(world, db)
    assert "material_change" in frames[1]["gate"], show(frames)
    assert contacts(frames) == {B: 0, D: 30, A: 60, C: 90}, show(frames)
    assert frames[2]["gate"][0] == REASON and frames[3]["gate"][0] == REASON, show(frames)
    assert all(quiet(f) for f in frames[4:]), show(frames)          # chain ends; no loop, no extra offer
    assert offers == [(B, 1), (D, 1), (A, 1), (C, 1)]
    assert "preview_displaced" not in state


def test_default_host_is_unchanged(world, db):
    frames, offers, state = run(world, db, flag=False)
    got = contacts(frames)
    assert {k: got[k] for k in (B, D)} == {B: 0, D: 30} and got.get(A, 999) >= 180, show(frames)  # max_silence
    assert C not in got and len(offers) == len(got), show(frames)
    assert all(REASON not in f["gate"] for f in frames) and "preview_displaced" not in state, show(frames)


# -- bounds ----------------------------------------------------------------------------------------------------

def test_second_competing_deadline_gets_no_second_carry(world, db):
    frames, offers, _ = run(world, db, new=(D, E), n=6)
    assert contacts(frames) == {B: 0, D: 30, E: 60}, show(frames)
    assert all(quiet(f) for f in frames[3:]) and len(offers) == 3, show(frames)


def test_silence_at_the_carried_check_is_not_extended(world, db):
    def policy(frame, refs):
        return None if frame == 2 else newest_first(D)(frame, refs)
    frames, offers, _ = run(world, db, policy=policy, n=6)
    assert frames[2]["gate"][0] == REASON and frames[2]["decision"] == "model_silent", show(frames)
    assert all(quiet(f) for f in frames[3:]) and offers == [(B, 1), (D, 1)], show(frames)


def test_undated_deadline_is_not_a_genuine_competitor(world, db):
    def before(i):
        if i == 1:
            insert(world, [(D, "personal", None)], NOW + timedelta(minutes=30))
    items = dict(ITEMS, **{D: DATED})                               # lookup claims a deadline, no stored date
    frames, offers, _ = drive(world, db, THREE, flag=True, times=cadence(4), policy=newest_first(D),
                              before=before, items=items)
    assert contacts(frames) == {B: 0, D: 30} and quiet(frames[2]) and quiet(frames[3]), show(frames)


def test_ordinary_new_work_still_ends_the_chain(world, db):
    frames, offers, _ = run(world, db, items=dict(ITEMS, **{D: dict(NORMAL)}), n=4)
    assert contacts(frames) == {B: 0, D: 30} and quiet(frames[2]) and quiet(frames[3]), show(frames)


def test_changed_generation_expires_the_carry(world, db):
    frames, offers, _ = run(world, db, n=4, grant=lambda i: "v1" if i < 2 else "v2")
    assert contacts(frames) == {B: 0, D: 30} and quiet(frames[2]) and quiet(frames[3]), show(frames)


def test_missed_carried_check_expires(world, db):
    times = [NOW, NOW + timedelta(minutes=30), NOW + timedelta(minutes=90), NOW + timedelta(minutes=120)]
    frames, offers, _ = drive(world, db, THREE, flag=True, times=times, policy=newest_first(D),
                              before=arrive(world, D), items=dict(ITEMS, **{D: DATED}))
    assert contacts(frames) == {B: 0, D: 30} and all(quiet(f) for f in frames[2:]), show(frames)


def test_carried_chain_never_carries_again(world, db):
    frames, offers, _ = run(world, db, new=(D, None, E), n=7)
    assert contacts(frames) == {B: 0, D: 30, A: 60, E: 90}, show(frames)   # C's carried hint is not re-carried
    assert frames[2]["gate"][0] == REASON and all(quiet(f) for f in frames[4:]), show(frames)


def test_unchanged_deadline_turning_eligible_is_not_new_competition(world, db):
    F = "scan:r9f"
    items = dict(ITEMS, **{F: WORK, D: dict(NORMAL)})                   # F (dated) sits in a family hold at 0

    def before(i):
        if i == 1:
            items[F] = DATED                                            # same stored row, hold lifted
            insert(world, [(D, "personal", None)], NOW + timedelta(minutes=30))   # unrelated wake

    def policy(frame, refs):
        return F if F in refs and frame == 1 else n2(dated={B})(frame, refs)
    frames, offers, _ = drive(world, db, THREE + [(F, "personal", "2027-01-05")], flag=True, times=cadence(4),
                              policy=policy, before=before, items=items)
    assert "material_change" in frames[1]["gate"] and contacts(frames) == {B: 0, F: 30}, show(frames)
    assert quiet(frames[2]) and quiet(frames[3]), show(frames)
