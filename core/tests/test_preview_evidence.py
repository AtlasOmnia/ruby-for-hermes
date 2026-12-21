"""Offline preview evidence contract; the shadow journey uses a scripted judge."""
from contextlib import closing
from dataclasses import replace

import pytest

from ruby import extract, judge_tick, store, tick, wake
from ruby.preview_cycle import Grant, Record
from ruby.preview_evidence import Binding, Block, Selection, Snapshot, project
from ruby.preview_judgment import PreviewJudgment
from test_preview_judgment import Fixture, NOW, STAMP, db, world

G = Grant("ruby", "home", 7, ("native", "calendar"))
TIME = Block(G, "explicit_user", STAMP, STAMP + 600, "family")
ROW = dict(candidate_id=1, ref="scan:" + "a" * 24, lane="personal", source="session_scan",
           fetched_at=store.iso(NOW), kind="commitment", text="solo already done urgent", due=None,
           local_only=False)


def binding(row=ROW, uid="task", **changes):
    native = dict(id=uid, topic="work", observed=STAMP, due=None, cents=None,
                  verified=True, routine=True, status="ready")
    native.update(changes)
    return Binding(G, row.copy(), uid, 2, STAMP, STAMP + 300,
                   Record("ruby", "home", 2, None, native=native), row["due"] is None)


def snapshot(b, blocks=(TIME,)):
    return Snapshot(G, (b,), blocks)


def test_time_is_independent_of_prose_lane_and_native_context():
    b = binding()
    assert project(ROW, snapshot(b), STAMP).item == dict(
        topic="work", contexts=["family"], routine=True, deadline=False, cents=None)
    other = replace(TIME, context="professional")
    assert project(ROW, snapshot(b, (other,)), STAMP).item["contexts"] == ["professional"]
    for blocks in [(), (TIME, other), (replace(TIME, start=STAMP+1),),
                   (replace(TIME, until=STAMP),), (replace(TIME, origin="candidate"),),
                   (replace(TIME, grant=replace(G, epoch=8)),), (replace(TIME, context="invented"),)]:
        result = project(ROW, snapshot(b, blocks), STAMP)
        assert result.item is None and result.status == "ready"
    forged = replace(b, record=replace(b.record, contexts=("family",)))
    assert project(ROW, snapshot(forged, ()), STAMP).item is None


@pytest.mark.parametrize("delta", [dict(candidate_id=True), dict(candidate_id=2), dict(ref="scan:"+"b"*24),
                                   dict(text="other"), dict(source="tasks"), dict(kind="other"),
                                   dict(local_only=0), dict(lane="work"), dict(contexts=[]), dict(due="today")])
def test_exact_candidate(delta):
    assert project(dict(ROW, **delta), snapshot(binding()), STAMP).status == "unknown"


def test_fail_closed():
    b = binding()
    for bad in [binding(verified=1), binding(id="different"), binding(observed=STAMP-1), binding(extra=True),
                binding(routine=1), binding(cents=True), binding(status="done"), binding(due=STAMP),
                replace(b, until=STAMP), replace(b, revision=True), replace(b, absence_confirmed=1),
                replace(b, grant=replace(G, epoch=8)), replace(b, grant=replace(G, sources=("calendar",))),
                *[replace(b, record=replace(b.record, **d)) for d in
                  [dict(account="other"), dict(profile="other"), dict(revision=3), dict(native=None), dict(fact={})]]]:
        assert project(ROW, snapshot(bad), STAMP).status == "unknown"
    for at in (STAMP-1, STAMP+300, True):
        assert project(ROW, snapshot(b), at).status == "unknown"
    for s in (None, Snapshot(G, (b, b), (TIME,)), replace(snapshot(b), grant=replace(G, epoch=9))):
        assert project(ROW, s, STAMP).status == "unknown"
    partial = project(ROW, snapshot(replace(b, absence_confirmed=False)), STAMP)
    assert partial.deadline is None and partial.item is None and not partial.eligible
    resolved = project(ROW, snapshot(binding(status="resolved"), ()), STAMP)
    assert resolved.status == "resolved" and not resolved.eligible and resolved.item is None


@pytest.mark.parametrize("due", ["2027-01-06", "invalid", "2027-03-14T02:30", "2027-11-07T01:30",
                                 "2027-01-06T08:59", "2027-01-06T09:00"])
def test_unsupported_or_elapsed(due):
    row = dict(ROW, due=due)
    when, _ = wake.parse_when(due)
    b = binding(row, due=int(when.timestamp()) if when else STAMP)
    assert not project(row, snapshot(b), STAMP).eligible


def test_no_implicit_grants_and_no_lookup_without_admission():
    native = replace(G, sources=("native",))
    b = replace(binding(), grant=native)
    s = Snapshot(native, (b,), (replace(TIME, grant=native),))
    assert project(ROW, s, STAMP).item is None
    assert not Selection(G, lambda: s, lambda: STAMP).eligible(ROW)
    plan = Selection(native, lambda: s, lambda: STAMP)
    with pytest.raises(ValueError):
        plan.lookup(ROW)
    assert plan.grant() is None
    for sources in [(), ("calendar",), ("native", "native")]:
        denied = replace(G, sources=sources)
        s = Snapshot(denied, (replace(b, grant=denied),))
        assert not Selection(denied, lambda: s, lambda: STAMP).eligible(ROW)


def test_unique_ownership_freshness_and_matching_minute():
    other = dict(ROW, candidate_id=2, ref="scan:"+"b"*24)
    for row, uid in [(other, "task"), (dict(other, candidate_id=1), "other"),
                     (dict(other, ref=ROW["ref"]), "other")]:
        assert not project(ROW, Snapshot(G, (binding(), binding(row, uid))), STAMP).eligible
    for stamp in (STAMP-86401, STAMP+1):
        b = replace(binding(observed=stamp), observed=stamp)
        assert not project(ROW, snapshot(b), STAMP).eligible
    timed = dict(ROW, due="2027-01-06T09:25")
    assert not project(timed, snapshot(binding(timed, due=STAMP+1501)), STAMP).eligible


def test_round_is_detached_and_denial_latches():
    s = snapshot(binding())
    current = [s]
    plan = Selection(G, lambda: current[0], lambda: STAMP)
    assert plan.eligible(ROW) and plan.lookup(ROW)["contexts"] == ["family"]
    s.entries[0].record.native["status"] = "resolved"
    assert plan.grant() is None
    current[0] = snapshot(binding())
    assert plan.grant() is None
    with pytest.raises(ValueError):
        plan.lookup(ROW)


@pytest.mark.parametrize("change", ["none", "resolved", "revoked", "expired", "generation", "same_item"])
def test_shadow_tick(world, db, change):
    scans = [dict(kind="commitment", lane="personal", text=text, due="2027-01-06T09:25",
                  confirmed_due="2027-01-06T09:25",   # M1: Beta 10.5 proof; an unproven scan due is not shown
                  source_profile="ruby", session_ref="s", message_ref=str(i), confidence=.92, local_only=False)
             for i, text in enumerate(("Review checklist", "ClosedMarker"))]
    with closing(store.open_store(world.data)) as conn:
        assert extract._commit(conn, "ruby", scans, None, NOW, "scan", 7)[0] == 2
        rows, _ = judge_tick.candidate_records(conn, NOW)
        entries = tuple(binding(row, "task"+str(row["candidate_id"]), due=STAMP+1500,
                                status="resolved" if row["text"] == "ClosedMarker" else "ready") for row in rows)
        current: list[Snapshot | None] = [Snapshot(G, entries, (TIME,))]
        clock = [STAMP]
        plan = Selection(G, lambda: current[0], lambda: clock[0])
        # This disposable store is the selection pool, never a persistent source.
        with conn:
            for row in rows:
                if not plan.eligible(row):
                    conn.execute("DELETE FROM candidates WHERE id=?", (row["candidate_id"],))
        live, = judge_tick.candidate_records(conn, NOW)[0]
        assert live["text"] == "Review checklist" and plan.lookup(live)["deadline"] is True

    def mutate():
        if change == "resolved":
            for entry in entries:
                entry.record.native["status"] = "resolved"
        elif change == "revoked":
            current[0] = None
        elif change == "expired":
            clock[0] += 300
        elif change == "generation":
            current[0] = Snapshot(replace(G, epoch=8), entries, (TIME,))
        elif change == "same_item":
            current[0] = Snapshot(G, entries, (replace(TIME, until=STAMP+500),))

    judge = Fixture(mutate)
    preview = PreviewJudgment(db, G.profile, judge, plan.lookup, plan.grant)
    result = tick.run(now=NOW, judge_router=judge, clock=lambda: 0, preview_judgment=preview)
    assert live["ref"] in judge.text
    assert all(x not in judge.text for x in ("ClosedMarker", "family_work", "explicit_user", "Defer routine work"))
    with closing(store.open_store(world.data)) as conn:
        offers = list(map(tuple, conn.execute("SELECT item_ref,shadow FROM offers")))
        assert not conn.execute("SELECT 1 FROM deliveries").fetchone()
    assert offers == ([(live["ref"], 1)] if change == "none" else []), result
    print(change, result["reason"], "shadow offers:", len(offers), "deliveries: 0")
