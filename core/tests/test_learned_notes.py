"""Learned-profile memory pass over notes (S7, ``scan.json memory.notes: true``): synthetic vault only."""
from __future__ import annotations

import json
import os
from datetime import timedelta

import pytest

from session_fixtures import make_root
from test_learned import NOW, FakeRouter, facts_for_entries, mcfg
from ruby import learned, router, scan_tick, scanner, store
from ruby.collectors import config as ccfg

MARK = "NOTEMEMMARK"


@pytest.fixture
def conn(data_dir):
    c = store.open_store(data_dir)
    yield c
    c.close()


def make_vault(tmp_path):
    v = tmp_path / "vault"
    for rel, text in (("Personal/tea.md", f"I prefer invented green tea in the morning {MARK}"),
                      ("Work/site.md", f"Invented site visits on Tuesdays {MARK}")):
        p = v / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        t = (NOW - timedelta(hours=1)).timestamp()
        os.utime(p, (t, t))
    return v


def with_notes(root, vault, **mem):
    cfg = mcfg(root, notes=True, **mem)
    cfg["notes_collectors"] = ccfg.parse({"schema": "ruby-collectors/v1", "notes": {"obsidian": {
        "vault": str(vault), "folders": {"Personal": "personal"}}}})
    return cfg


def test_memory_notes_flag_defaults_off_and_validated(tmp_path):
    root = make_root(tmp_path)
    assert mcfg(root)["memory"]["notes"] is False
    with pytest.raises(scanner.ConfigError):
        mcfg(root, notes="yes")


def test_notes_feed_memory_pass_lane_tagged_and_not_persisted(tmp_path, conn):
    root = make_root(tmp_path)
    vault = make_vault(tmp_path)
    fr = FakeRouter(facts_for_entries)
    off = mcfg(root)
    off["notes_collectors"] = with_notes(root, vault)["notes_collectors"]
    learned.ingest_memories(conn, off, fr, NOW, deadline_s=600)
    assert fr.payloads == []                                       # flag off: notes never read for memory
    s = learned.ingest_memories(conn, with_notes(root, vault), fr, NOW, deadline_s=600)
    assert s["facts_added"] == 2
    entries = [e for p in fr.payloads for e in p["entries"]]
    assert all(e["ref"].startswith("notes:obsidian:") and e["profile"] == "notes" for e in entries)
    rows = [dict(r) for r in learned.active_facts(conn)]
    assert {r["lane"]: r["local_only"] for r in rows} == {"personal": 0, "work": 1}   # unmapped Work -> strict
    assert MARK not in "\n".join(conn.iterdump())
    fr2 = FakeRouter(facts_for_entries)
    learned.ingest_memories(conn, with_notes(root, vault), fr2, NOW, deadline_s=600)
    assert fr2.payloads == []                                      # unchanged notes are not re-sent


def test_notes_memory_pass_verbatim_guard(tmp_path, conn):
    root = make_root(tmp_path)
    vault = make_vault(tmp_path)

    def copier(payload):
        return router.RouterResult(outcome="ok", data={"facts": [
            {"fact": e["text"][:200], "category": "preference", "topic": "t" + e["ref"][-4:], "entry_ref": e["ref"],
             "confidence": 0.7} for e in payload["entries"]]})
    s = learned.ingest_memories(conn, with_notes(root, vault), FakeRouter(copier), NOW, deadline_s=600)
    assert s["verbatim_retries"] == 1 and s["verbatim_rejected"] == 2 and learned.active_facts(conn) == []


def test_scan_tick_attaches_notes_config_only_when_enabled(tmp_path, data_dir):
    vault = make_vault(tmp_path)
    (data_dir / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "notes": {
        "obsidian": {"vault": str(vault)}}}))
    root = make_root(tmp_path)
    doc = {"schema": "ruby-scan/v1", "hermes_root": str(root), "memory": {"notes": True}}
    (data_dir / "scan.json").write_text(json.dumps(doc))
    cfg = scan_tick.load_config(data_dir)
    assert "notes_obsidian" in cfg["notes_collectors"]
    doc["memory"]["notes"] = False
    (data_dir / "scan.json").write_text(json.dumps(doc))
    assert scan_tick.load_config(data_dir).get("notes_collectors") is None
