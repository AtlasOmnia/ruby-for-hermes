"""Issue #37: the bridge side of "Today's tasks" (addendum ``ruby-controls/v5-dayplan-picks``): describe names the
pinned addendum, the read lists only remembered non-WORK undated tasks, the write takes exactly listed refs. Invented
tasks; the store is under tmp_path."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

import pytest

import ruby_controls_goals as rcg
from ruby import store
from ruby.dayplan import tasklist

REPO = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 23, 15, 0, tzinfo=timezone.utc)
SRC = "task_0123456789abcdef"


@pytest.fixture
def remembered(data_dir):
    conn = store.open_store(data_dir)
    tasklist._ensure(conn)
    for tid, title, lane in (("t1", "Draft the garden plan", "personal"), ("t3", "Quarterly numbers", "work")):
        conn.execute(f"INSERT INTO {tasklist.TABLE}(ref, source, title, lane, seen_at) VALUES (?,?,?,?,?)",
                     (f"{SRC}:{tid}", SRC, title, lane, store.iso(NOW)))
    conn.commit()
    conn.close()
    return data_dir


def test_describe_names_the_pinned_addendum_and_both_copies_match():
    doc = REPO / "docs" / "design" / "controls-contract-v5-dayplan-picks.md"
    copy = REPO.parent / "controls" / "contract" / doc.name
    sha = hashlib.sha256(doc.read_bytes()).hexdigest()
    assert copy.read_bytes() == doc.read_bytes()
    assert rcg.describe()["dayplan_picks_contract"] == {"schema": "ruby-controls/v5-dayplan-picks", "sha256": sha}


def test_read_and_write(remembered):
    v = rcg.dayplan_picks(remembered, NOW)
    assert (v["date"], v["max"]) == ("2026-11-23", 20)
    assert v["tasks"] == [{"ref": f"{SRC}:t1", "title": "Draft the garden plan", "lane": "personal", "picked": False}]
    assert rcg.dayplan_pick(remembered, {"refs": [f"{SRC}:t1"]}, NOW)["picked"] == 1
    assert rcg.dayplan_picks(remembered, NOW)["tasks"][0]["picked"] is True
    with pytest.raises(rcg.Refusal):
        rcg.dayplan_pick(remembered, {"refs": [f"{SRC}:t3"]}, NOW)        # WORK is never picked from Controls
    with pytest.raises(rcg.Refusal):
        rcg.dayplan_pick(remembered, {"refs": "x"}, NOW)


def test_no_store_reads_empty_and_refuses_a_write(data_dir):
    assert rcg.dayplan_picks(data_dir, NOW)["tasks"] == []
    with pytest.raises(rcg.Refusal):
        rcg.dayplan_pick(data_dir, {"refs": []}, NOW)
