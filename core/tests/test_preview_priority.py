"""Strict shadow, scripted choices, including disobedient citations."""
from contextlib import closing
from datetime import timedelta

import pytest

from judge_helpers import decision
from test_preview_judgment import Fixture, NOW, NORMAL, WORK, db, fire, world
from ruby import store, tick
from ruby.preview_judgment import PreviewJudgment
from ruby.router import RouterResult

A, B = "scan:a", "scan:b"


@pytest.mark.parametrize("case", ["clean", "primary", "related", "repeat", "stale", "revoke", "late", "lost_join"])
def test_competing_deadline(world, db, monkeypatch, case):
    calls = []
    grant = ["v1"]

    def complete(self, messages, *args, **kwargs):
        calls.append(messages[-1]["content"])
        first = len(calls) == 1
        if (case == "revoke" and first) or (case == "late" and not first):
            grant.clear()
        if first and case == "lost_join":
            items[A] = None
        pick = A if first and case == "primary" else B
        answer = decision("offer", pick, "Would you like help reviewing your checklist?")
        if case == "repeat" or (first and case not in ("primary", "clean")):
            answer["related_refs"] = [A]
        return RouterResult("ok", answer, wait_ms=301000 if first and case == "stale" else 0)

    monkeypatch.setattr(Fixture, "complete", complete)
    items = {A: WORK, B: dict(NORMAL, deadline=True)}
    result, offers, _ = fire(world, db, items,
                            due={B: store.iso(NOW + timedelta(minutes=25))},
                            grant=lambda: next(iter(grant), None))
    assert len(calls) == (1 if case in ("clean", "revoke", "lost_join") else 2), result
    for text in calls:
        assert "- scan:a: held back by code" in text and "- scan:b: " not in text
        assert "family_work" not in text and "Defer routine" not in text
    assert offers == ([] if case in ("repeat", "revoke", "late", "lost_join") else [(B, 1)]), result


@pytest.mark.parametrize("case", ["deadline", "unrelated", "clear_other", "solo"])
def test_retry_scope(world, db, monkeypatch, case):
    items = {A: WORK} if case == "solo" else {A: WORK, B: WORK}
    result, offers, _ = fire(world, db, items, due={B: store.iso(NOW + timedelta(minutes=55))})
    assert not offers and result["reason"] == "defer"
    calls = []

    def complete(self, *args, **kwargs):
        calls.append(True)
        return RouterResult("ok", decision("offer", B, "Would you like help reviewing your checklist?"))

    monkeypatch.setattr(Fixture, "complete", complete)
    judge = Fixture(lambda: None)
    if case == "clear_other":
        items[A] = NORMAL
    items[B] = dict(NORMAL, deadline=case == "deadline")
    adapter = PreviewJudgment(db, "ruby", judge, lambda row: items[row["ref"]], lambda: "v1")
    result = tick.run(now=NOW + timedelta(minutes=30), judge_router=judge, clock=lambda: 0,
                      preview_judgment=adapter)
    assert result["gate_reason"].startswith("not_before_reached"), result
    assert len(calls) == int(case in ("deadline", "clear_other"))
    if case == "clear_other":
        assert result["reason"] == "practice_changed"
    with closing(store.open_store(world.data)) as conn:
        state = store.get_wake_state(conn)
        assert state and not state.get("preview_retry")
        offers = list(map(tuple, conn.execute("SELECT item_ref,shadow FROM offers")))
        assert offers == ([(B, 1)] if case == "deadline" else []), result
