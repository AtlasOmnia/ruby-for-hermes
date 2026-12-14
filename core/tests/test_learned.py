"""S3 learned profile: merge/dedupe, answer precedence, forget tombstones, memory ingestion, rubyctl facts (spec §11)."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from datetime import timedelta

import pytest

from conftest import REPO, et
from session_fixtures import make_root
from ruby import learned, router, scanner, store

NOW = et(2026, 11, 23, 9, 0)
ENTRY_MARK = "MEMENTRYMARKER"


class FakeRouter:
    def __init__(self, fn):
        self.fn = fn
        self.payloads = []

    def complete(self, messages, schema, schema_name="", deadline_s=0.0):
        payload = json.loads(messages[-1]["content"])
        self.payloads.append(payload)
        return self.fn(payload)


def facts_for_entries(payload):
    return router.RouterResult(outcome="ok", model="daily/test-model", tokens_in=10, tokens_out=5, data={"facts": [
        {"fact": f"invented fact {e['ref'][-6:]}", "category": "preference", "topic": f"topic-{e['ref'][-6:]}",
         "entry_ref": e["ref"], "confidence": 0.6} for e in payload["entries"]]})


@pytest.fixture
def conn(data_dir):
    c = store.open_store(data_dir)
    yield c
    c.close()


def active(conn):
    return [dict(r) for r in learned.active_facts(conn)]


# ---------- merge / precedence / forget ----------

def up(conn, fact="likes invented tea", topic="drink", conf=0.5, ref="memory:default:USER.md#a", **kw):
    return learned.upsert_inferred(conn, fact=fact, category="preference", topic=topic, source="memory",
                                   evidence_ref=ref, lane=kw.pop("lane", "personal"), now=NOW, confidence=conf, **kw)


def test_duplicate_inferred_facts_merge(conn):
    s1, id1 = up(conn, conf=0.5)
    s2, id2 = up(conn, conf=0.8, ref="memory:business:USER.md#b")
    assert (s1, s2) == ("inserted", "merged") and id1 == id2
    (row,) = active(conn)
    assert row["confidence"] == 0.8 and row["evidence_count"] == 2
    assert json.loads(row["evidence_ref"]) == ["memory:default:USER.md#a", "memory:business:USER.md#b"]
    assert row["inferred"] == 1 and row["review_by"] is not None


def test_same_topic_new_value_updates_text(conn):
    up(conn, fact="old invented value")
    up(conn, fact="new invented value")
    (row,) = active(conn)
    assert row["fact"] == "new invented value"


def test_answer_outranks_existing_inferred(conn):
    _, inferred_id = up(conn)
    answer_id = learned.add_answer(conn, fact="prefers invented coffee", category="preference", topic="drink",
                                   now=NOW)
    rows = active(conn)
    assert [r["id"] for r in rows] == [answer_id] and rows[0]["source"] == "answer" and rows[0]["inferred"] == 0
    assert dict(learned.get(conn, inferred_id))["superseded_by"] == answer_id


def test_inferred_never_overrides_answer(conn):
    answer_id = learned.add_answer(conn, fact="prefers invented coffee", category="preference", topic="drink",
                                   now=NOW)
    status, fid = up(conn, conf=0.99)
    assert status == "suppressed_answer" and fid == answer_id
    assert [r["id"] for r in active(conn)] == [answer_id]
    status, _ = learned.upsert_inferred(conn, fact="x", category="preference", topic="drink",
                                        source="profile:business", evidence_ref="ask:1", lane="personal", now=NOW,
                                        confidence=0.9)
    assert status == "suppressed_answer"


def test_answers_listed_before_inferred(conn):
    up(conn, topic="t1", conf=0.99)
    learned.add_answer(conn, fact="an answer", category="routine", topic="t2", now=NOW)
    assert [r["source"] for r in active(conn)] == ["answer", "memory"]


def test_forget_and_tombstone(conn):
    _, fid = up(conn)
    assert learned.forget(conn, fid, NOW) is True
    assert active(conn) == []
    assert learned.forget(conn, fid, NOW) is False and learned.forget(conn, 424242, NOW) is False
    status, _ = up(conn, ref="memory:default:USER.md#zz")
    assert status == "suppressed_forgotten" and active(conn) == []


def test_fact_validation(conn):
    with pytest.raises(ValueError):
        learned.upsert_inferred(conn, fact="x", category="preference", topic="t", source="answer",
                                evidence_ref="r", lane="personal", now=NOW, confidence=0.5)  # answers via add_answer
    with pytest.raises(ValueError):
        up(conn, lane="mars")


def test_work_lane_facts_are_local_only(conn):
    _, fid = up(conn, lane="work", topic="work-thing")
    assert dict(learned.get(conn, fid))["local_only"] == 1


# ---------- memory ingestion ----------

def write_memories(root, profile, user_entries, memory_entries=()):
    d = root / "memories" if profile == "default" else root / "profiles" / profile / "memories"
    d.mkdir(parents=True, exist_ok=True)
    (d / "USER.md").write_text("\n§\n".join(user_entries), encoding="utf-8")
    (d / "MEMORY.md").write_text("\n§\n".join(memory_entries), encoding="utf-8")
    return d


def mcfg(root, **mem):
    return scanner.parse_config({"schema": "ruby-scan/v1", "hermes_root": str(root),
                                 "memory": {"enabled": True, **mem}})


def test_memory_ingestion_read_only_inferred_with_review(tmp_path, conn):
    root = make_root(tmp_path)
    d = write_memories(root, "default", [f"invented user entry one {ENTRY_MARK}", f"invented two {ENTRY_MARK}"],
                       [f"invented env note {ENTRY_MARK}"])
    write_memories(root, "work", [f"invented work entry {ENTRY_MARK}"])
    before = {p: p.stat().st_mtime_ns for p in d.iterdir()}
    fr = FakeRouter(facts_for_entries)
    summary = learned.ingest_memories(conn, mcfg(root, review_days=30), fr, NOW, deadline_s=600)
    assert summary["outcome"] == "ok" and summary["facts_added"] == 4
    rows = active(conn)
    assert all(r["source"] == "memory" and r["inferred"] == 1 for r in rows)
    assert all(r["review_by"] == store.iso(NOW + timedelta(days=30)) for r in rows)
    refs = sorted(json.loads(r["evidence_ref"])[0] for r in rows)
    assert all(ref.startswith(("memory:default:USER.md#", "memory:default:MEMORY.md#", "memory:work:USER.md#"))
               for ref in refs)
    assert {r["lane"]: r["local_only"] for r in rows} == {"personal": 0, "work": 1}
    assert {p: p.stat().st_mtime_ns for p in d.iterdir()} == before            # read-only
    dump = "\n".join(conn.iterdump())
    assert ENTRY_MARK not in dump                                               # entry text never persisted
    # unchanged memory: no model call
    fr2 = FakeRouter(facts_for_entries)
    learned.ingest_memories(conn, mcfg(root), fr2, NOW, deadline_s=600)
    assert fr2.payloads == []
    # one new entry: only it is sent
    write_memories(root, "default", [f"invented user entry one {ENTRY_MARK}", f"invented two {ENTRY_MARK}",
                                     "brand new invented entry"], [f"invented env note {ENTRY_MARK}"])
    fr3 = FakeRouter(facts_for_entries)
    learned.ingest_memories(conn, mcfg(root), fr3, NOW, deadline_s=600)
    sent = [e["text"] for p in fr3.payloads for e in p["entries"]]
    assert sent == ["brand new invented entry"]


def test_memory_invalid_output_keeps_entries_pending(tmp_path, conn):
    root = make_root(tmp_path)
    write_memories(root, "business", ["invented business entry"])
    bad = FakeRouter(lambda p: router.RouterResult(outcome="invalid_output"))
    s = learned.ingest_memories(conn, mcfg(root), bad, NOW, deadline_s=600)
    assert s["outcome"] == "failed" and s["invalid_outputs"] == 1 and active(conn) == []
    fr = FakeRouter(facts_for_entries)
    learned.ingest_memories(conn, mcfg(root), fr, NOW, deadline_s=600)
    assert len(fr.payloads) == 1 and len(active(conn)) == 1


def test_memory_unknown_entry_ref_rejected(tmp_path, conn):
    root = make_root(tmp_path)
    write_memories(root, "business", ["invented business entry"])

    def fn(payload):
        return router.RouterResult(outcome="ok", data={"facts": [
            {"fact": "f", "category": "other", "topic": "t", "entry_ref": "memory:business:USER.md#nope",
             "confidence": 0.5}]})

    s = learned.ingest_memories(conn, mcfg(root), FakeRouter(fn), NOW, deadline_s=600)
    assert s["rejected_items"] == 1 and active(conn) == []


def test_mnemosyne_optional_read_only(tmp_path, conn):
    root = make_root(tmp_path)
    mdb = tmp_path / "mn" / "mnemosyne.db"
    mdb.parent.mkdir()
    c = sqlite3.connect(str(mdb))
    c.execute("CREATE TABLE working_memory (id TEXT PRIMARY KEY, content TEXT NOT NULL, importance REAL, "
              "scope TEXT, superseded_by TEXT, valid_until TIMESTAMP, created_at TIMESTAMP)")
    c.executemany("INSERT INTO working_memory VALUES (?,?,?,?,?,?,?)", [
        ("m1", "invented durable preference", 0.9, "global", None, None, "2026-11-01"),
        ("m2", "invented low importance", 0.1, "global", None, None, "2026-11-01"),
        ("m3", "invented superseded", 0.9, "global", "m1", None, "2026-11-01"),
        ("m4", "invented expired", 0.9, "global", None, "2026-01-01", "2026-11-01"),
    ])
    c.commit()
    c.close()
    fr = FakeRouter(facts_for_entries)
    off = learned.ingest_memories(conn, mcfg(root), fr, NOW, deadline_s=600)
    assert fr.payloads == [] and off["outcome"] == "ok"
    on = mcfg(root, mnemosyne={"default": str(mdb)}, mnemosyne_min_importance=0.5)
    learned.ingest_memories(conn, on, fr, NOW, deadline_s=600)
    sent = [e["text"] for p in fr.payloads for e in p["entries"]]
    assert sent == ["invented durable preference"]
    assert all(e["ref"].startswith("mnemosyne:default:") for p in fr.payloads for e in p["entries"])


def test_mnemosyne_path_for_ruby_profile_refused(tmp_path):
    root = make_root(tmp_path)
    with pytest.raises(scanner.ConfigError):
        mcfg(root, mnemosyne={"ruby": str(tmp_path / "x.db")})


# ---------- rubyctl facts ----------

def ctl(data_dir, *args):
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "RUBY_DATA"}}
    return subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "facts", *args, "--data-dir", str(data_dir)],
                          capture_output=True, text=True, timeout=60, env=env)


def test_rubyctl_facts_list_show_forget(data_dir, conn):
    _, fid = up(conn, fact="invented listed fact")
    aid = learned.add_answer(conn, fact="invented answer", category="routine", topic="t9", now=NOW)
    r = ctl(data_dir, "list")
    assert r.returncode == 0, r.stderr
    assert "invented listed fact" in r.stdout and "invented answer" in r.stdout
    assert r.stdout.index("invented answer") < r.stdout.index("invented listed fact")
    r = ctl(data_dir, "show", str(fid))
    assert r.returncode == 0 and "memory:default:USER.md#a" in r.stdout and "inferred" in r.stdout
    r = ctl(data_dir, "forget", str(fid))
    assert r.returncode == 0 and "forgotten" in r.stdout.lower()
    assert "invented listed fact" not in ctl(data_dir, "list").stdout
    assert ctl(data_dir, "forget", str(fid)).returncode == 1
    assert ctl(data_dir, "show", "999999").returncode == 1
    r = ctl(data_dir, "list", "--json")
    assert [f["id"] for f in json.loads(r.stdout)] == [aid]


def test_rubyctl_facts_without_store(tmp_path):
    r = ctl(tmp_path / "empty", "list")
    assert r.returncode == 0 and "no facts" in r.stdout.lower()
    assert not (tmp_path / "empty").exists()
