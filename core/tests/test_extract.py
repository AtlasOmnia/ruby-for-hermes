"""S3 extraction: local-model candidates, watermark only on success, no excerpt text persisted (spec §3, §4)."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from session_fixtures import db_for, make_root
from ruby import extract, router, scan_tick, scanner, store

NOW = et(2026, 11, 23, 9, 0)
H = timedelta(hours=1)
MARK = "ZQXEXCERPTMARKER"


class FakeRouter:
    """Answers each extraction call with ``fn(payload) -> RouterResult``; records payloads."""

    def __init__(self, fn):
        self.fn = fn
        self.payloads = []
        self.schemas = []

    def complete(self, messages, schema, schema_name="", deadline_s=0.0):
        payload = json.loads(messages[-1]["content"])
        self.payloads.append(payload)
        self.schemas.append(schema_name)
        return self.fn(payload)


def ok(items, **kw):
    return router.RouterResult(outcome="ok", data={"items": items}, model="daily/test-model", tokens_in=100,
                               tokens_out=20, latency_ms=50, wait_ms=0, **kw)


def one_item_per_message(payload, kind="want"):
    return ok([{"kind": kind, "text": f"extracted item for {m['ref']}", "due": None, "message_ref": m["ref"],
                "confidence": 0.7} for m in payload["messages"] if m["role"] == "user"])


@pytest.fixture
def env(tmp_path, data_dir):
    root = make_root(tmp_path)
    conn = store.open_store(data_dir)
    yield root, conn
    conn.close()


def cfg(root, **over):
    doc = {"schema": "ruby-scan/v1", "hermes_root": str(root), "memory": {"enabled": False}}
    doc.update(over)
    return scanner.parse_config(doc)


def seed(root, profile, n=3, text="please find a thing"):
    db = db_for(root, profile)
    s = db.session(source="tui", started=NOW - 3 * H)
    ids = [db.msg(s, "user", f"{text} {MARK}{k}", NOW - 2 * H) for k in range(n)]
    db.close()
    return ids


def wm(conn, profile):
    return store.get_watermark(conn, profile)


def test_success_stores_candidates_and_advances_watermark(env):
    root, conn = env
    ids = seed(root, "default")
    fr = FakeRouter(one_item_per_message)
    summary = scan_tick.run_scan(conn, cfg(root), fr, NOW)
    assert summary["outcome"] == "ok"
    assert wm(conn, "default") == ids[-1]
    rows = conn.execute("SELECT * FROM candidates ORDER BY id").fetchall()
    assert len(rows) == 3
    r = rows[0]
    assert r["kind"] == "want" and r["lane"] == "personal" and r["source"] == "session_scan"
    assert r["source_profile"] == "default" and r["message_ref"] == f"default:{ids[0]}"
    assert r["session_ref"].startswith("default:") and r["local_only"] == 0 and r["confidence"] == 0.7
    assert r["text"].startswith("extracted item") and r["status"] == "open"
    assert fr.schemas and all(s == "ruby_extract" for s in fr.schemas)


def test_invalid_output_keeps_watermark_and_counts_failure(env):
    root, conn = env
    seed(root, "default")
    fr = FakeRouter(lambda p: router.RouterResult(outcome="invalid_output", error="schema"))
    summary = scan_tick.run_scan(conn, cfg(root), fr, NOW)
    assert wm(conn, "default") is None
    assert conn.execute("SELECT count(*) FROM candidates").fetchone()[0] == 0
    assert summary["invalid_outputs"] == 1 and summary["outcome"] == "failed"
    row = conn.execute("SELECT * FROM scans ORDER BY id DESC LIMIT 1").fetchone()
    assert row["outcome"] == "failed" and row["invalid_outputs"] == 1 and row["failures"] == 1


@pytest.mark.parametrize("outcome", ["busy_timeout", "offline", "timeout", "http_error"])
def test_router_unavailable_keeps_watermark(env, outcome):
    root, conn = env
    seed(root, "default")
    fr = FakeRouter(lambda p: router.RouterResult(outcome=outcome, wait_ms=5000))
    summary = scan_tick.run_scan(conn, cfg(root), fr, NOW)
    assert wm(conn, "default") is None and summary["outcome"] == outcome
    assert conn.execute("SELECT count(*) FROM candidates").fetchone()[0] == 0


def test_later_batch_failure_keeps_earlier_batch(env):
    root, conn = env
    ids = seed(root, "default", n=4, text="x" * 300)
    calls = []

    def fn(payload):
        calls.append(payload)
        return one_item_per_message(payload) if len(calls) == 1 else router.RouterResult(outcome="invalid_output")

    scan_tick.run_scan(conn, cfg(root, caps={"batch_chars": 700}), FakeRouter(fn), NOW)
    first_hw = int(calls[0]["messages"][-1]["ref"].split(":")[1])
    assert wm(conn, "default") == first_hw < ids[-1]
    assert conn.execute("SELECT count(*) FROM candidates").fetchone()[0] == len(calls[0]["messages"])
    assert len(calls) == 2                                   # stops at the first failed batch


def test_semantic_rejects_are_counted_not_fatal(env):
    root, conn = env
    ids = seed(root, "default", n=1)

    def fn(payload):
        ref = payload["messages"][0]["ref"]
        return ok([{"kind": "deadline", "text": "real", "due": "2026-11-30", "message_ref": ref, "confidence": 0.9},
                   {"kind": "want", "text": "made up ref", "due": None, "message_ref": "default:999999",
                    "confidence": 0.9},
                   {"kind": "want", "text": "bad due", "due": "next week", "message_ref": ref, "confidence": 0.9},
                   {"kind": "want", "text": "   ", "due": None, "message_ref": ref, "confidence": 0.9}])

    summary = scan_tick.run_scan(conn, cfg(root), FakeRouter(fn), NOW)
    rows = conn.execute("SELECT kind, text, due FROM candidates").fetchall()
    assert [tuple(r) for r in rows] == [("deadline", "real", "2026-11-30")]
    assert summary["stores"]["default"]["rejected_items"] == 3 and wm(conn, "default") == ids[0]


def test_no_excerpt_text_persisted(env, data_dir):
    root, conn = env
    seed(root, "work")
    seed(root, "default")
    fr = FakeRouter(one_item_per_message)
    scan_tick.run_scan(conn, cfg(root), fr, NOW)
    assert any(MARK in m["text"] for p in fr.payloads for m in p["messages"])   # the model did see it
    dump = "\n".join(conn.iterdump())
    assert MARK not in dump and "please find a thing" not in dump
    assert "extracted item" in dump
    for f in data_dir.iterdir():
        if f.is_file():
            assert MARK.encode() not in f.read_bytes()


def test_work_items_local_only_and_lane_from_store(env):
    root, conn = env
    seed(root, "work-email", n=1)
    seed(root, "business", n=1)

    def fn(payload):  # the model has no way to set a lane: schema has no lane field
        return one_item_per_message(payload)

    scan_tick.run_scan(conn, cfg(root), FakeRouter(fn), NOW)
    rows = {r["source_profile"]: r for r in conn.execute("SELECT * FROM candidates")}
    assert rows["work-email"]["lane"] == "work" and rows["work-email"]["local_only"] == 1
    assert rows["business"]["lane"] == "business" and rows["business"]["local_only"] == 0
    assert "lane" not in json.dumps(extract.SCHEMA["properties"]["items"]["items"]["properties"])


def test_rescan_does_not_duplicate_candidates(env):
    root, conn = env
    ids = seed(root, "default", n=2)
    scan_tick.run_scan(conn, cfg(root), FakeRouter(one_item_per_message), NOW)
    store.set_watermark(conn, "default", ids[0] - 1, NOW)  # simulate a replay of the same messages
    scan_tick.run_scan(conn, cfg(root), FakeRouter(one_item_per_message), NOW)
    assert conn.execute("SELECT count(*) FROM candidates").fetchone()[0] == 2


def test_profile_kinds_also_feed_learned_facts(env):
    root, conn = env
    seed(root, "default", n=1)
    seed(root, "work", n=1)
    scan_tick.run_scan(conn, cfg(root), FakeRouter(lambda p: one_item_per_message(p, kind="preference")), NOW)
    facts = conn.execute("SELECT * FROM learned_facts ORDER BY id").fetchall()
    assert len(facts) == 2 and all(f["source"] == "session" and f["inferred"] == 1 for f in facts)
    assert {f["lane"]: f["local_only"] for f in facts} == {"personal": 0, "work": 1}
    assert all(json.loads(f["evidence_ref"])[0].startswith("session:") for f in facts)


def test_nothing_new_is_ok_without_model_call(env):
    root, conn = env
    fr = FakeRouter(one_item_per_message)
    summary = scan_tick.run_scan(conn, cfg(root), fr, NOW)
    assert summary["outcome"] == "ok" and fr.payloads == []


def test_store_error_is_partial_and_others_continue(env):
    root, conn = env
    seed(root, "default", n=1)
    bad = root / "profiles" / "business" / "state.db"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(b"not a database at all, invented bytes" * 10)
    summary = scan_tick.run_scan(conn, cfg(root), FakeRouter(one_item_per_message), NOW)
    assert summary["stores"]["business"]["error"] and summary["stores"]["default"]["candidates_added"] == 1
    assert summary["outcome"] == "partial"


def test_scan_record_is_counts_only(env):
    root, conn = env
    seed(root, "default", n=2)
    scan_tick.run_scan(conn, cfg(root), FakeRouter(one_item_per_message), NOW)
    row = dict(conn.execute("SELECT * FROM scans").fetchone())
    assert row["tokens_in"] == 100 and row["tokens_out"] == 20 and row["model"] == "daily/test-model"
    assert row["wait_ms"] == 0 and row["latency_ms"] == 50
    assert MARK not in json.dumps(row) and "extracted item" not in json.dumps(row)


def test_scan_budget_stops_new_batches(env):
    root, conn = env
    seed(root, "default", n=6, text="x" * 300)            # 3 batches of 2 at batch_chars 700
    clock = {"t": 0.0}
    calls = []

    def fn(payload):
        calls.append(payload)
        clock["t"] += 100                                  # each batch takes 100 s of a 150 s budget
        return one_item_per_message(payload)

    c = cfg(root, caps={"batch_chars": 700}, wait_deadline_s=150)
    summary = scan_tick.run_scan(conn, c, FakeRouter(fn), NOW, clock=lambda: clock["t"])
    assert len(calls) == 2 and summary["outcome"] == "ok"
    assert summary["stores"]["default"]["deferred_budget"] == 1
    second_hw = int(calls[1]["messages"][-1]["ref"].split(":")[1])
    assert wm(conn, "default") == second_hw               # third batch left above the watermark
    calls.clear()
    summary = scan_tick.run_scan(conn, cfg(root, caps={"batch_chars": 700}, wait_deadline_s=0), FakeRouter(fn),
                                 NOW, clock=lambda: clock["t"])
    assert calls == [] and wm(conn, "default") == second_hw
