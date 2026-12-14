"""Mnemosyne ingestion order (S7 repair): new eligible memories are never starved by an ingested backlog."""
from __future__ import annotations

import sqlite3

from session_fixtures import make_root
from test_learned import NOW, FakeRouter, facts_for_entries, mcfg
from ruby import learned, store

import pytest


@pytest.fixture
def conn(data_dir):
    c = store.open_store(data_dir)
    yield c
    c.close()


def make_mn(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(path))
    c.execute("CREATE TABLE IF NOT EXISTS working_memory (id TEXT PRIMARY KEY, content TEXT NOT NULL, importance REAL, "
              "scope TEXT, superseded_by TEXT, valid_until TIMESTAMP, created_at TIMESTAMP)")
    c.executemany("INSERT INTO working_memory VALUES (?,?,0.9,'global',NULL,NULL,?)", rows)
    c.commit()
    c.close()


def sent(fr):
    return [e["text"] for p in fr.payloads for e in p["entries"]]


def test_mnemosyne_new_memory_not_starved_by_ingested_backlog(tmp_path, conn):
    root = make_root(tmp_path)
    mdb = tmp_path / "mn" / "mnemosyne.db"
    make_mn(mdb, [(f"m{i}", f"invented backlog memory {i}", f"2026-11-0{i}") for i in range(1, 6)])
    cfg = mcfg(root, mnemosyne={"default": str(mdb)}, mnemosyne_min_importance=0.5, mnemosyne_limit=2)
    seen: list[str] = []
    for _ in range(3):                      # backlog of 5 drains within the limit of 2 per scan
        fr = FakeRouter(facts_for_entries)
        learned.ingest_memories(conn, cfg, fr, NOW, deadline_s=600)
        assert len(sent(fr)) <= 2
        seen += sent(fr)
    assert sorted(seen) == sorted(f"invented backlog memory {i}" for i in range(1, 6))
    make_mn(mdb, [("m9", "invented brand new memory", "2026-11-20")])
    fr = FakeRouter(facts_for_entries)
    learned.ingest_memories(conn, cfg, fr, NOW, deadline_s=600)
    assert sent(fr) == ["invented brand new memory"]  # ingested on the very next scan


def test_mnemosyne_newest_first_when_backlog_exceeds_limit(tmp_path, conn):
    root = make_root(tmp_path)
    mdb = tmp_path / "mn" / "mnemosyne.db"
    make_mn(mdb, [(f"m{i}", f"invented memory {i}", f"2026-11-0{i}") for i in range(1, 6)])
    cfg = mcfg(root, mnemosyne={"default": str(mdb)}, mnemosyne_min_importance=0.5, mnemosyne_limit=2)
    fr = FakeRouter(facts_for_entries)
    learned.ingest_memories(conn, cfg, fr, NOW, deadline_s=600)
    assert sent(fr) == ["invented memory 5", "invented memory 4"]


def test_mnemosyne_edited_content_reingested(tmp_path, conn):
    root = make_root(tmp_path)
    mdb = tmp_path / "mn" / "mnemosyne.db"
    make_mn(mdb, [("m1", "invented original wording", "2026-11-01")])
    cfg = mcfg(root, mnemosyne={"default": str(mdb)}, mnemosyne_min_importance=0.5, mnemosyne_limit=2)
    learned.ingest_memories(conn, cfg, FakeRouter(facts_for_entries), NOW, deadline_s=600)
    c = sqlite3.connect(str(mdb))
    c.execute("UPDATE working_memory SET content = 'invented revised wording' WHERE id = 'm1'")
    c.commit()
    c.close()
    fr = FakeRouter(facts_for_entries)
    learned.ingest_memories(conn, cfg, fr, NOW, deadline_s=600)
    assert sent(fr) == ["invented revised wording"]
