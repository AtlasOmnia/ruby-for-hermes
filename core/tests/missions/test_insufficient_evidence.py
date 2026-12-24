"""Issue #3: a Mission whose research stops with ``insufficient_evidence`` records that reason, not ``prepare_error``.

Not finding enough is a settled answer for the same material: it is not retried (the same catalog and goals give the
same answer), and changing the event or its catalog starts a new version that is prepared again. A source that could
not be read for a temporary reason stays a ``transient_error`` with the bounded retry, and every other refusal stays
``prepare_error``. Synthetic data only, offline.
"""
from __future__ import annotations

import sys
from datetime import timedelta

import pytest

from ruby.missions import configuration as C, engine, service, worker
from test_engine_support import NOW, Prep, event, missions as engine_missions, rows, run, settings, make_data
import test_runtime_support as RS


def only(data):
    ms = engine_missions(data)
    assert len(ms) == 1
    return ms[0]


# ---------------------------------------------------------------- engine, injected prepare

def test_engine_records_insufficient_evidence_as_its_own_reason_and_does_not_retry(tmp_path):
    data = make_data(tmp_path)
    prep = Prep(raises=[worker.PrepareRefused("insufficient_evidence", transient=False)])
    out = run(data, settings(), [event()], prepare=prep)
    m = only(data)
    assert out["failed"] == [m["id"]] and out["retry"] == []
    assert m["status"] == "failed" and m["reason"] == "insufficient_evidence" and m["attempts"] == 1
    assert [r["outcome"] for r in rows(data, "SELECT outcome FROM attempts")] == ["insufficient_evidence"]
    hist = engine.inspect(data, m["id"])["history"]
    assert hist[-1]["to"] == "failed" and hist[-1]["reason"] == "insufficient_evidence"
    assert engine.status(data)["missions"][0]["reason"] == "insufficient_evidence"
    run(data, settings(), [event()], now=NOW + timedelta(hours=2), prepare=prep)
    assert len(prep.calls) == 1 and only(data)["status"] == "failed"     # settled: no second attempt


def test_insufficient_evidence_after_a_temporary_read_failure_keeps_the_bounded_retry(tmp_path):
    data = make_data(tmp_path)
    prep = Prep(raises=[worker.PrepareRefused("insufficient_evidence", transient=True)])
    out = run(data, settings(), [event()], prepare=prep)
    m = only(data)
    assert out["retry"] == [m["id"]] and m["status"] == "retry_at" and m["reason"] == "transient_error"
    out = run(data, settings(), [event()], now=NOW + timedelta(minutes=11), prepare=prep)
    assert len(out["completed"]) == 1 and len(prep.calls) == 2


@pytest.mark.parametrize("exc", [worker.PrepareRefused("catalog_unavailable", transient=False),
                                 worker.PrepareRefused("verification_failed", transient=False),
                                 ValueError("insufficient_evidence")],
                         ids=["catalog_unavailable", "verification_failed", "plain_error"])
def test_other_refusals_stay_prepare_error(tmp_path, exc):
    data = make_data(tmp_path)
    run(data, settings(), [event()], prepare=Prep(raises=[exc]))
    m = only(data)
    assert m["status"] == "failed" and m["reason"] == "prepare_error"


# ---------------------------------------------------------------- real worker + research

@pytest.fixture
def no_bridge(monkeypatch):
    monkeypatch.delitem(sys.modules, C.BRIDGE_MODULE, raising=False)


def test_real_research_with_no_matching_session_records_insufficient_evidence(tmp_path, no_bridge):
    data = RS.make_ws(tmp_path)
    RS.enroll(data, records=[RS.record(goals=["underwater basket weaving"])])
    out = worker.run(data, now=RS.NOW)
    assert out["status"] == "ran" and len(out["failed"]) == 1 and out["completed"] == [], out
    m = engine.status(data)["missions"][0]
    assert m["status"] == "failed" and m["reason"] == "insufficient_evidence" and m["attempts"] == 1
    assert service.summary(data)["missions"] == [{"id": m["mission_id"], "state": "failed", "kind": "conference",
                                                  "reason": "insufficient_evidence"}]      # what Ruby Controls reads
    nxt = worker.run(data, now=RS.NOW + timedelta(minutes=30))
    assert nxt["failed"] == [] and engine.status(data)["missions"][0]["attempts"] == 1      # not retried

    # Sharper goals (a changed event) start a new version, which is prepared again.
    doc = C.put_event(data, RS.record(), revision=C.load(data)["revision"], now=RS.NOW, replace=True)
    assert doc["revision"] > 0
    again = worker.run(data, now=RS.NOW + timedelta(hours=1))
    assert len(again["completed"]) == 1, again
    ms = engine.status(data)["missions"]
    assert [(x["generation"], x["status"], x["reason"]) for x in ms] == [
        (1, "failed", "insufficient_evidence"), (2, "complete", "verified")]
    assert [x.get("reason") for x in service.summary(data)["missions"]] == ["insufficient_evidence", None]
