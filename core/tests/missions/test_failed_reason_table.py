"""docs/MISSIONS.md, the table of why a mission ended ``failed``, matches the engine (review 'rest' F3).

A temporary failure is retried while attempts remain (status ``retry_at``). A mission whose status IS ``failed`` with
``transient_error`` has used every attempt and is never prepared again, so its "Tried again?" cell must say No.
Synthetic data only, offline (the engine fixtures of ``test_engine_support``).
"""
from __future__ import annotations

from datetime import timedelta

from ruby.missions import worker
from test_engine_support import CORE, NOW, Prep, event, make_data, missions as engine_missions, run, settings

DOC = CORE.parent / "docs" / "MISSIONS.md"


def only(data):
    [m] = engine_missions(data)
    return m


def failed_table() -> dict:
    text = DOC.read_text(encoding="utf-8")
    table = text.split("`inspect` shows why a mission ended as `failed`", 1)[1].split("\n\n", 2)[1]
    rows = {}
    for line in table.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0].startswith("`"):
            rows[cells[0].strip("`")] = cells[2]
    return rows


def test_a_mission_that_ended_failed_with_transient_error_is_never_tried_again(tmp_path):
    data = make_data(tmp_path)
    prep = Prep(raises=[worker.PrepareRefused("insufficient_evidence", transient=True) for _ in range(20)])
    at = NOW
    for _ in range(12):
        run(data, settings(), [event()], now=at, prepare=prep)
        at += timedelta(hours=1)
    m = only(data)
    assert (m["status"], m["reason"]) == ("failed", "transient_error")
    calls = len(prep.calls)
    for i in range(3):
        run(data, settings(), [event()], now=at + timedelta(hours=i + 1), prepare=prep)
    assert len(prep.calls) == calls and only(data)["status"] == "failed"


def test_the_failed_reasons_table_says_an_ended_transient_error_is_not_tried_again():
    rows = failed_table()
    assert set(rows) == {"insufficient_evidence", "transient_error", "prepare_error"}
    cell = rows["transient_error"]
    assert cell.startswith("No:"), cell
    assert "attempt limit" in cell and "at least 10 minutes" in cell
