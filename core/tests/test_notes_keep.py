"""Issue #40: Google Keep through a Google Takeout export folder (a dated copy). Invented export files only."""
from __future__ import annotations

import json
import os
from datetime import timedelta

import pytest

from collector_helpers import NOW
from ruby.collectors import config as ccfg, notes_contract as nc

USEC = 1_000_000


def keep_note(folder, name, *, title="Groceries", text="milk, eggs", labels=(), age_h=2.0, created=1_700_000_000,
              trashed=False, checklist=None, mtime_age_h=1.0):
    doc = {"color": "DEFAULT", "isTrashed": trashed, "isPinned": False, "isArchived": False, "title": title,
           "userEditedTimestampUsec": int((NOW - timedelta(hours=age_h)).timestamp() * USEC),
           "createdTimestampUsec": created * USEC, "labels": [{"name": x} for x in labels]}
    if checklist is not None:
        doc["listContent"] = [{"text": t, "isChecked": c} for t, c in checklist]
    else:
        doc["textContent"] = text
    p = folder / f"{name}.json"
    p.write_text(json.dumps(doc))
    (folder / f"{name}.html").write_text("<html>ignored</html>")
    t = (NOW - timedelta(hours=mtime_age_h)).timestamp()
    os.utime(p, (t, t))
    return p


@pytest.fixture
def takeout(tmp_path):
    keep = tmp_path / "Takeout" / "Keep"
    keep.mkdir(parents=True)
    return tmp_path / "Takeout", keep


def section(path, **over):
    return ccfg.parse({"schema": "ruby-collectors/v1", "notes": {"keep": {"export_dir": str(path),
                                                                          "folders": {"Family": "personal"},
                                                                          **over}}})["notes_keep"]


def test_reads_the_export_as_a_dated_copy(takeout):
    root, keep = takeout
    keep_note(keep, "Groceries", labels=["Family"], created=1_700_000_001, mtime_age_h=30)
    keep_note(keep, "Plan", title="Weekend plan", text="call the plumber", created=1_700_000_002)
    keep_note(keep, "Packing", title="Packing", checklist=[("socks", True), ("charger", False)],
              labels=["Family", "Trips"], created=1_700_000_003)
    keep_note(keep, "Old", title="Gone", trashed=True, created=1_700_000_004)
    res = nc.collect("keep", section(root), NOW)
    assert res.coverage == {"source": "notes_keep", "ok": True, "error": None, "n": 3}
    by = {r["title"]: r for r in res.records}
    assert set(by) == {"Groceries", "Weekend plan", "Packing"}
    assert (by["Groceries"]["lane"], by["Groceries"]["folder"]) == ("personal", "Family")
    assert (by["Weekend plan"]["lane"], by["Weekend plan"]["folder"]) == ("work", None)   # no label: work
    assert by["Packing"]["lane"] == "work" and by["Packing"]["folder"] == "Family / Trips"  # Trips unmapped -> work
    assert by["Packing"]["body"] == "[x] socks [ ] charger"
    assert {r["exported"] for r in res.records} == {"2026-11-23"}   # the newest file time in the export
    # the same note in a later export keeps its ref
    again = nc.collect("keep", section(keep), NOW)
    assert {r["ref"] for r in again.records} == {r["ref"] for r in res.records}


def test_failed_reads_never_look_like_an_empty_notebook(tmp_path, takeout):
    root, keep = takeout
    assert nc.collect("keep", section(tmp_path / "missing"), NOW).coverage["error"] == "export_unavailable"
    assert nc.collect("keep", section(root), NOW).coverage["error"] == "no_export_files"
    (keep / "Broken.json").write_text("{not json")
    assert nc.collect("keep", section(root), NOW).coverage["error"] == "bad_export_file"
    (keep / "Broken.json").write_text(json.dumps({"title": "no edit time"}))
    assert nc.collect("keep", section(root), NOW).coverage["error"] == "bad_export_file"


def test_links_are_never_followed(tmp_path, takeout):
    root, keep = takeout
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = keep_note(outside, "Secret", title="OUTSIDE_MARK")
    keep_note(keep, "Inside", title="Inside")
    os.symlink(secret, keep / "Linked.json")
    res = nc.collect("keep", section(root), NOW)
    assert [r["title"] for r in res.records] == ["Inside"]


def test_limits_and_folders_apply(takeout):
    root, keep = takeout
    for i in range(6):
        keep_note(keep, f"N{i}", title=f"N{i}", text="x" * 3000, labels=["Family"], created=1_700_000_100 + i,
                  age_h=i + 1)
    res = nc.collect("keep", section(root, per_note_chars=1000, total_chars=2500, limit=4), NOW)
    assert len(res.records) == 4
    assert sorted(len(r["body"] or "") for r in res.records) == [0, 500, 1000, 1000]
    hidden = nc.collect("keep", section(root, folders={"Family": "ignore"}), NOW)
    assert hidden.coverage["ok"] and hidden.records == []
