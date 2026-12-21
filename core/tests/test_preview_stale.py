"""Fictional, scripted shadow retries with and without trusted calendar context."""
from contextlib import closing
from dataclasses import replace
from datetime import timedelta

import pytest

from judge_helpers import decision
from ruby import extract, judge_tick, store, tick
from ruby.preview_evidence import Selection, Snapshot, project
from ruby.preview_judgment import PreviewJudgment
from ruby.router import RouterResult
from test_preview_evidence import G, ROW, TIME, binding
from test_preview_judgment import Fixture, NOW, STAMP, db, world


@pytest.mark.parametrize("case", ["expired", "date", "future", "duplicate", "foreign", "revoked"])
def test_partition(case):
    other = dict(ROW, candidate_id=2, ref="scan:" + "b" * 24)
    b = binding(other, "other")
    bad = {
        "expired": replace(b, until=STAMP),
        "date": binding(dict(other, due="2027-01-07"), "other", due=STAMP + 86400),
        "future": replace(binding(other, "other", observed=STAMP+1), observed=STAMP+1),
        "duplicate": replace(binding(other), until=STAMP),
        "foreign": replace(b, record=replace(b.record, profile="other")),
        "revoked": replace(b, grant=replace(G, epoch=8)),
    }[case]
    s = Snapshot(G, (bad, binding()))
    plan = Selection(G, lambda: s, lambda: STAMP)
    assert not plan.eligible(bad.row)
    assert plan.eligible(ROW) is (case in ("expired", "date", "future"))
    if plan.grant():
        assert plan.lookup(ROW) is None  # no invented personal item
        bad.record.native["status"] = "resolved"
        assert plan.grant() is None


def stage(world, owner="ruby", timed=False):
    # M1: ``confirmed_due`` is the Beta 10.5 proof; an unproven scan due is not shown (``schedule_evidence``)
    scans = [dict(kind="commitment", lane="personal", text=name, due=due, confirmed_due=due, source_profile=owner,
                  session_ref="s", message_ref=name, confidence=.92, local_only=False)
             for name, due in [("Routine", None), ("Deadline", "2027-01-06T09:55")] if timed or not due]
    with closing(store.open_store(world.data)) as conn:
        assert extract._commit(conn, "ruby", scans, None, NOW, "scan", 7)[0] == len(scans)
        rows = judge_tick.candidate_records(conn, NOW)[0]
    return Snapshot(G, tuple(replace(binding(row, row["text"].lower(), due=STAMP+3300 if row["due"] else None),
                                     until=STAMP+3600) for row in rows), (TIME,))


def fire(world, db, s, at, pick, profile="ruby", change=lambda: None):
    plan = Selection(G, lambda: s, lambda: int(at.timestamp()))
    assert all(plan.eligible(b.row) for b in s.entries)
    calls = []

    class Judge(Fixture):
        def complete(self, messages, *args, **kwargs):
            calls.append(messages[-1]["content"])
            change()
            return RouterResult("ok", decision("offer", pick, "Would you like help reviewing your checklist?"))

    judge = Judge(None)
    preview = PreviewJudgment(db, profile, judge, plan.lookup, plan.grant)
    result = tick.run(now=at, judge_router=judge, clock=lambda: 0, preview_judgment=preview)
    with closing(store.open_store(world.data)) as conn:
        assert not conn.execute("SELECT 1 FROM deliveries").fetchone()
        offers = list(map(tuple, conn.execute("SELECT item_ref,shadow FROM offers")))
        retry = bool((store.get_wake_state(conn) or {}).get("preview_retry"))
    assert all("family_work" not in text and "explicit_user" not in text for text in calls)
    return result["reason"], offers, retry, len(calls)


@pytest.mark.parametrize("timed", [False, True])
def test_expired_context_retry(world, db, timed):
    s = stage(world, timed=timed)
    refs = {b.uid: b.row["ref"] for b in s.entries}
    assert fire(world, db, s, NOW, refs["routine"])[1:3] == ([], True)
    for b in s.entries:
        result = project(b.row, s, STAMP+1800)
        assert result.eligible and result.item is None
    pick = refs["deadline" if timed else "routine"]
    assert fire(world, db, s, NOW+timedelta(minutes=30), pick) == ("shadow_prepared", [(pick, 1)], False, 1)


@pytest.mark.parametrize("case", ["scan", "private", "late"])
def test_profile_bound_before_prompt_and_commit(world, db, case):
    s = stage(world, owner="other" if case == "scan" else "ruby")
    s = replace(s, blocks=())

    def change():
        if case == "late":
            with closing(store.open_store(world.data)) as conn, conn:
                conn.execute("UPDATE candidates SET source_profile='other'")

    assert fire(world, db, s, NOW, s.entries[0].row["ref"], "other" if case == "private" else "ruby",
                change) == ("practice_changed", [], False, int(case == "late"))
