"""Acceptance assertions on observed check-ins and reopened stores, not fixture labels alone."""
import pytest

from benchmark_b7.run import replay, score


@pytest.fixture(scope="module")
def journeys():
    return replay(candidate=True)


def test_stay(journeys):
    rows = journeys["stay"]
    assert [r["reasons"] for r in rows] == [[], ["ineligible"], ["preview"], ["duplicate"], ["handled"], []]
    assert rows[2]["savings"] == [18600]
    assert rows[2]["until"] == ["2026-11-23T15:10:00+00:00"]
    assert [r["status"] for r in rows] == ["watching"] * 4 + ["handled"] * 2
    assert [r["receipts"] for r in rows] == [0, 0, 1, 1, 1, 1]


def test_controls(journeys):
    assert [r["reasons"] for r in journeys["noise"]] == [[], ["value"], ["stale"], ["ineligible"]]
    for name in ("too_late", "closed_before_check", "noise"):
        assert all(not r["receipts"] and not r["savings"] for r in journeys[name])
    for name in ("last_chance", "too_late"):
        assert journeys[name][2]["status"] == "expired"
        assert not journeys[name][2]["due"]


def test_coverage(journeys):
    rows = journeys["outage"]
    assert [r["status"] for r in rows[1:3]] == ["watching", "watching"]
    assert [r["due"] for r in rows[1:3]] == [None, None]
    assert [r["reasons"] for r in rows[1:4]] == [[], [], ["preview"]]
    assert rows[3]["savings"] == [18600]
    health = [r["health"] for r in rows]
    assert [h["warning"] for h in health] == [False, True, False, False, False]
    assert [h["status"] for h in health] == ["ok", "lost", "lost", "ok", "ok"]
    assert health[0]["last_verified"] == health[1]["last_verified"] == health[2]["last_verified"]
    assert health[3]["last_verified"] > health[2]["last_verified"]


def test_purchase(journeys):
    rows = journeys["return_parcel"]
    assert [r["status"] for r in rows] == ["watching", "watching", "handled", "handled"]
    assert [r["due"] for r in rows] == [0, 1, 0, 0]
    assert [r["status"] for r in journeys["return_expired"]] == ["watching", "watching", "expired"]
    assert not journeys["return_expired"][-1]["due"]


def test_measures(journeys):
    assert all(not r["external"] for rows in journeys.values() for r in rows)
    scores = score(journeys)
    assert scores["found"] == [3, 3]
    assert scores["missed_deadlines"] == [0, 3]
    assert scores["verified_closures"] == [4, 4]
    assert scores["coverage_resumed"] == [1, 1]
    assert scores["return_due"] == [2, 2]
    assert scores["already_handled"][0] == scores["unnecessary"][0] == 0
    assert scores["silent_controls"] == [3, 3]
    assert scores["warnings_per_outage"] == [1, 1]
    assert scores["hotel_manual_steps"] == [0, 6]
    assert scores["return_manual_steps"] == [2, 2]


def test_scoring_penalizes_late_and_repeat(journeys):
    import copy
    changed = copy.deepcopy(journeys)
    rows = changed["last_chance"]
    rows[2], rows[1] = rows[1], rows[2]
    changed["stay"][5] = changed["stay"][2]
    scores = score(changed)
    assert scores["missed_deadlines"] == [1, 3]
    assert scores["already_handled"][0] == 1
    assert scores["unnecessary"][0] == 2
