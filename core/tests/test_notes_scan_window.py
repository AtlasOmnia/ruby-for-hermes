"""Notes look-back split: ticks keep ``since_h`` (24 h) while the twice-daily learned-profile scan reads
``scan_since_h`` (720 h = 30 days) with its own larger limit/budget and Apple timeout. Synthetic data only."""
from __future__ import annotations

import json
import os
from datetime import timedelta

import pytest

from collector_helpers import NOW
from ruby import snapshot
from ruby.collectors import config as ccfg, notes, notes_apple

DAY = 24


def parse(notes_doc, **top):
    return ccfg.parse({"schema": "ruby-collectors/v1", "notes": notes_doc, **top})


def test_scan_window_defaults(tmp_path):
    cfg = parse({"obsidian": {"vault": str(tmp_path)}, "apple": {}})
    for src, tmo in (("notes_obsidian", 30), ("notes_apple", 150)):
        sec = cfg[src]
        assert sec["since_h"] == 24 and sec["scan_since_h"] == 720
        assert sec["scan_timeout_s"] == tmo and sec["scan_limit"] == 200 and sec["scan_total_chars"] == 120000


@pytest.mark.parametrize("bad", [{"scan_since_h": 0}, {"scan_since_h": "30d"}, {"scan_timeout_s": -1},
                                 {"scan_limit": -2}, {"scan_total_chars": 1.5}, {"scan_since_h": True}])
def test_scan_window_validated(bad):
    with pytest.raises(ccfg.ConfigError):
        parse({"apple": bad})


def scan_section(cfg, source):
    return notes.scan_section(cfg, source)


def test_scan_section_swaps_in_scan_window_and_budget():
    cfg = parse({"apple": {"since_h": 12, "scan_since_h": 480, "scan_timeout_s": 99, "scan_limit": 70,
                           "scan_total_chars": 5000, "limit": 20, "total_chars": 1000}},
                timeouts_s={"notes_apple": 25})
    sec = scan_section(cfg, "notes_apple")
    assert (sec["since_h"], sec["timeout_s"], sec["limit"], sec["total_chars"]) == (480, 99, 70, 5000)
    assert cfg["notes_apple"]["since_h"] == 12 and cfg["notes_apple"]["limit"] == 20   # tick config untouched


def apple_note(i, age_h):
    mod = (NOW - timedelta(hours=age_h)).isoformat()
    return {"id": f"id{i}", "name": f"n{i}", "folder": "Notes", "account": "iCloud", "modified": mod,
            "locked": False, "body": f"n{i}\ninvented body {i}"}


def test_memory_records_use_scan_window_and_scan_timeout(monkeypatch):
    seen = []

    def run(args, timeout):
        seen.append({"params": json.loads(args[-1]), "timeout": timeout})
        return json.dumps({"notes": [apple_note(i, h) for i, h in enumerate((1, 5 * DAY, 20 * DAY, 40 * DAY))]})
    real = notes_apple.collect
    monkeypatch.setattr(notes_apple, "collect", lambda sec, now, **kw: real(sec, now, run=run))
    cfg = parse({"apple": {"recent": 0, "folders": {"Notes": "personal"}}})
    recs = notes.memory_records(cfg, NOW)
    assert sorted(r["title"] for r in recs) == ["n0", "n1", "n2"]        # 30-day window, not 24 h
    p = seen[0]["params"]
    assert seen[0]["timeout"] == 150 and p["limit"] == 200
    assert abs((NOW.timestamp() * 1000 - p["since_ms"]) - 720 * 3600 * 1000) < 2000


def test_tick_snapshot_keeps_since_h_and_tick_timeout(monkeypatch):
    seen = []

    def run(args, timeout):
        seen.append({"params": json.loads(args[-1]), "timeout": timeout})
        return json.dumps({"notes": [apple_note(i, h) for i, h in enumerate((1, 5 * DAY, 20 * DAY))]})
    cfg = parse({"apple": {"recent": 0, "folders": {"Notes": "personal"}}}, timeouts_s={"notes_apple": 30})
    fns = {"notes_apple": lambda sec, now: notes_apple.collect(sec, now, run=run)}
    snap = snapshot.build(cfg, NOW, collectors=fns)
    assert [r["title"] for r in snap["records"]] == ["n0"]
    assert seen[0]["timeout"] == 29.0
    assert abs((NOW.timestamp() * 1000 - seen[0]["params"]["since_ms"]) - 24 * 3600 * 1000) < 2000


def test_obsidian_may_use_a_30_day_tick_window(tmp_path):
    from ruby.collectors import notes_obsidian
    v = tmp_path / "vault"
    v.mkdir()
    for i, h in enumerate((1, 10 * DAY, 40 * DAY)):
        p = v / f"n{i}.md"
        p.write_text("invented")
        t = (NOW - timedelta(hours=h)).timestamp()
        os.utime(p, (t, t))
    cfg = parse({"obsidian": {"vault": str(v), "since_h": 720, "recent": 0, "folders": {"/": "personal"}}})
    res = notes_obsidian.collect(cfg["notes_obsidian"], NOW)
    assert sorted(r["title"] for r in res.records) == ["n0", "n1"]
