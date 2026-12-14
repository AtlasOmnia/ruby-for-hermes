"""Outbound secret gate, source side: the LOCAL model path is not redacted (owner 2026-11-28: local only), the
outbound gates hold end to end, and metrics are counts only. Fake secrets only (generated in tests/test_secrets.py)."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import timedelta

import pytest

from collector_helpers import NOW as CNOW
from session_fixtures import db_for, make_root
from test_learned import NOW, FakeRouter, facts_for_entries, mcfg
from test_secrets import AWS, GITHUB, GOOGLE, JWT
from ruby import learned, rollup, scanner, snapshot, store, validate
from ruby.collectors import base, config as ccfg

FETCHED = "2026-11-23T14:00:00+00:00"


def ok(source, records):
    return base.Result(records, base.coverage(source, True, None, len(records)))


def test_snapshot_records_reach_the_local_model_unredacted():
    mail = base.record("personal", "mail", "mail:abc123", FETCHED, subject=f"Your key {GOOGLE}",
                       subject_hash="0123456789ab", body=f"use password=fakepw1 and {AWS}", unread=True)
    note = base.record("personal", "notes_apple", "note:apple:0123456789ab", FETCHED, title=f"keys {GITHUB}",
                       title_hash="ba9876543210", body=f"jwt {JWT}", modified="2026-11-23T08:00:00-05:00")
    cfg = ccfg.parse({"schema": "ruby-collectors/v1", "mail": {}, "notes": {"apple": {}}})
    fns = {"mail": lambda c, n: ok("mail", [mail]), "notes_apple": lambda c, n: ok("notes_apple", [note])}
    snap = snapshot.build(cfg, CNOW, collectors=fns)
    blob = json.dumps(snap["records"])
    for s in (GOOGLE, AWS, GITHUB, JWT, "fakepw1"):
        assert s in blob
    assert "secret" not in json.dumps(snapshot.summary(snap))


def test_session_excerpt_reaches_the_local_model_unredacted(tmp_path):
    root = make_root(tmp_path)
    db = db_for(root, "default")
    sid = db.session(started=NOW - timedelta(hours=5))
    db.msg(sid, "user", f"my invented key is {GOOGLE} and token=fakeTok9", NOW - timedelta(hours=4))
    db.close()
    cfg = scanner.parse_config({"schema": "ruby-scan/v1", "hermes_root": str(root)})
    st = next(s for s in cfg["stores"] if s["profile"] == "default")
    (m,) = scanner.read_store(st, None, NOW, cfg)["messages"]
    assert GOOGLE in m["text"] and "fakeTok9" in m["text"]


def write_memories(root, profile, user_entries):
    d = (root if profile == "default" else root / "profiles" / profile) / "memories"
    d.mkdir(parents=True, exist_ok=True)
    (d / "USER.md").write_text("\n§\n".join(user_entries), encoding="utf-8")
    return d


def make_mnemosyne(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(path))
    c.execute("CREATE TABLE working_memory (id TEXT, content TEXT, importance REAL, created_at TEXT)")
    for i, text in enumerate(rows):
        c.execute("INSERT INTO working_memory VALUES (?,?,?,?)", (f"m{i}", text, 0.9, f"2026-11-2{i}T00:00:00"))
    c.commit()
    c.close()


@pytest.fixture
def conn(data_dir):
    c = store.open_store(data_dir)
    yield c
    c.close()


def notes_doc(tmp_path):
    v = tmp_path / "vault"
    (v / "Personal").mkdir(parents=True)
    p = v / "Personal" / f"keys {GOOGLE}.md"
    p.write_text(f"invented body password=fakepw1 {AWS}")
    t = (NOW - timedelta(hours=1)).timestamp()
    os.utime(p, (t, t))
    return {"schema": "ruby-collectors/v1", "notes": {"obsidian": {"vault": str(v), "folders": {"Personal": "personal"}}}}


def test_memory_mnemosyne_and_notes_entries_reach_the_local_model_unredacted(tmp_path, conn):
    root = make_root(tmp_path)
    write_memories(root, "default", [f"invented entry with key {GOOGLE}"])
    mdb = tmp_path / "mn" / "mnemosyne.db"
    make_mnemosyne(mdb, [f"invented mnemo {GITHUB}"])
    cfg = mcfg(root, mnemosyne={"default": str(mdb)}, mnemosyne_min_importance=0.5, notes=True)
    cfg["notes_collectors"] = ccfg.parse(notes_doc(tmp_path))
    fr = FakeRouter(facts_for_entries)
    learned.ingest_memories(conn, cfg, fr, NOW, deadline_s=600)
    sent = json.dumps(fr.payloads)
    for x in (GOOGLE, GITHUB, AWS, "fakepw1"):
        assert x in sent


def test_memory_pass_never_stores_a_secret_fact_and_counts_it(tmp_path, conn):
    from ruby import router
    root = make_root(tmp_path)
    write_memories(root, "default", ["invented entry one", "invented entry two"])

    def leaky(payload):
        e1, e2 = payload["entries"]
        return router.RouterResult(outcome="ok", data={"facts": [
            {"fact": f"their invented key is {GOOGLE}", "category": "work", "topic": "key", "entry_ref": e1["ref"],
             "confidence": 0.8},
            {"fact": "likes invented tea", "category": "preference", "topic": "tea", "entry_ref": e2["ref"],
             "confidence": 0.8}]})
    s = learned.ingest_memories(conn, mcfg(root), FakeRouter(leaky), NOW, deadline_s=600)
    assert s["facts_added"] == 1 and s["secret_facts_blocked"] == 1
    assert GOOGLE not in "\n".join(conn.iterdump())


def test_validator_gates_every_outbound_text_kind():
    from ruby import digest, feedback
    text = f"Use {GOOGLE} for the invented app"
    for kind in ("offer", "question"):
        assert validate.validate(text, kind=kind, item={"lane": "personal"}, records=[]).rule == "secret"
    # digest lines and the open-offer context run the same validator (no separate path)
    for mod in (digest, feedback):
        assert "validate.validate(" in open(mod.__file__, encoding="utf-8").read()


def test_tick_metrics_never_hold_a_collected_secret(data_dir):
    from conftest import et
    from test_snapshot import fakes
    from ruby import tick
    (data_dir / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "calendar": {},
                                                          "todoist": {}}))
    leaky = base.record("business", "todoist", "todoist:9", FETCHED, title=f"rotate {GOOGLE} password=fakepw1",
                        due="2026-11-23", due_has_time=False, overdue=False, priority="p2")
    fns, _ = fakes(todoist=lambda c, n: ok("todoist", [leaky]))
    rec = tick.run(now=et(2026, 11, 23, 9, 0), collectors=fns)
    assert rec["decision"] == "ran_noop"
    raw = b"".join(p.read_bytes() for p in data_dir.rglob("*") if p.is_file())
    assert GOOGLE.encode() not in raw and b"fakepw1" not in raw    # ticks/metrics are counts + coverage only


def test_rollup_reports_outbound_secret_blocks_as_counts(data_dir):
    from ruby import asks, paths, scan_tick, tick
    conn = store.open_store(data_dir)
    rec = tick._base_record(CNOW, "shadow")
    rec.update(decision="model_silent", reason="validator", outcome="silent", finished_at=store.iso(CNOW),
               validator_rule="secret")
    store.record_tick(conn, rec)
    srec = scan_tick._base(CNOW, "x")
    srec.update(outcome="ok", stores={"default": {"secret_facts_blocked": 2}, "business": {"skipped": "offline"}},
                memory={"outcome": "ok", "secret_facts_blocked": 3}, finished_at=store.iso(CNOW))
    store.record_scan(conn, srec)
    asks._refuse(conn, {"target": "default", "candidate_ref": "scan:x", "lane": "personal", "origin": "personal",
                        "trigger": "manual", "mode": "full"}, "secret", CNOW)
    doc = rollup.build(conn, CNOW, paths.load_config(data_dir), hold=False)
    assert doc["findings"]["secrets_blocked"] == {"outgoing_text": 1, "asks": 1, "facts": 5}
    assert doc["errors"]["validator_rejections_by_rule"]["secret"] == 1
    conn.close()
