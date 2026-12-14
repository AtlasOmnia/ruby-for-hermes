"""Verbatim guard (spec §4, §11): persisted items are the model's paraphrase, never copied conversation or memory
text. Enforced in code before any write; one paraphrase retry per batch, then the copy is dropped and counted.
All content here is invented."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from session_fixtures import db_for, make_root
from ruby import learned, router, scan_tick, scanner, store, verbatim

NOW = et(2026, 11, 23, 9, 0)
H = timedelta(hours=1)
MARK = "ZQXVERBATIMMARKER"
MEM_MARK = "MEMVERBATIMMARKER"


class EchoRouter:
    """First call per batch echoes each user message as the item text; ``retry`` decides the restate answer."""

    def __init__(self, kind="preference", retry="echo"):
        self.kind = kind
        self.retry = retry
        self.payloads = []

    def complete(self, messages, schema, schema_name="", deadline_s=0.0):
        payload = json.loads(messages[-1]["content"])
        self.payloads.append(payload)
        if "restate" in payload:
            if self.retry == "fail":
                return router.RouterResult(outcome="offline")
            items = [{**r, "text": (r["text"] if self.retry == "echo" else f"restated wish number {n}")}
                     for n, r in enumerate(payload["restate"])]
            return ok(items)
        return ok([{"kind": self.kind, "text": m["text"], "due": None, "message_ref": m["ref"], "confidence": 0.8}
                   for m in payload["messages"] if m["role"] == "user"])


def ok(items):
    return router.RouterResult(outcome="ok", data={"items": items}, model="daily/test-model", tokens_in=10,
                               tokens_out=5, latency_ms=5)


def cfg(root, **over):
    doc = {"schema": "ruby-scan/v1", "hermes_root": str(root), "memory": {"enabled": False}}
    doc.update(over)
    return scanner.parse_config(doc)


def seed(root, profile="default", texts=None):
    db = db_for(root, profile)
    s = db.session(source="tui", started=NOW - 3 * H)
    texts = texts or [f"please remember that I like invented green tea in the morning {MARK}{k}" for k in range(2)]
    ids = [db.msg(s, "user", t, NOW - 2 * H) for t in texts]
    db.close()
    return ids


@pytest.fixture
def env(tmp_path, data_dir):
    root = make_root(tmp_path)
    conn = store.open_store(data_dir)
    yield root, conn
    conn.close()


# ---------- unit: the rule ----------

def test_rule_long_word_run_rejected():
    src = "can you find me a cheap reliable used hatchback with low miles near the coast"
    assert verbatim.is_verbatim("Wants a cheap reliable used hatchback with low miles near home", [src])


def test_rule_long_char_run_rejected():
    src = "the quarterly reconciliation spreadsheet attachment arrives tomorrow"
    assert verbatim.is_verbatim("Expects quarterly reconciliation spreadsheet attachment soon", [src])


def test_rule_coverage_rejected():
    src = "please book the dentist for thursday"
    assert verbatim.is_verbatim("book the dentist for thursday", [src])


def test_rule_punctuation_and_case_ignored():
    src = "Please, BOOK the dentist -- for Thursday!"
    assert verbatim.is_verbatim("please book the dentist for thursday", [src])


def test_short_proper_noun_and_amount_overlap_allowed():
    src = "could you look for a used car for Orlenzo under 9000 dollars, maybe a Zentra"
    assert not verbatim.is_verbatim("Wants a used car for Orlenzo, budget 9000, Zentra preferred", [src])
    assert not verbatim.is_verbatim("Orlenzo needs a car", [src])


# ---------- session scan ----------

def test_echo_router_marker_never_persisted(env, data_dir):
    root, conn = env
    ids = seed(root)
    fr = EchoRouter(kind="preference", retry="echo")
    summary = scan_tick.run_scan(conn, cfg(root), fr, NOW)
    s = summary["stores"]["default"]
    assert any(MARK in m["text"] for p in fr.payloads if "messages" in p for m in p["messages"])
    assert s["verbatim_rejected"] == 2 and s["candidates_added"] == 0
    assert conn.execute("SELECT count(*) FROM candidates").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM learned_facts").fetchone()[0] == 0
    assert store.get_watermark(conn, "default") == ids[-1]               # batch still commits
    dump = "\n".join(conn.iterdump())
    assert MARK not in dump and "invented green tea" not in dump
    for f in data_dir.iterdir():
        if f.is_file():
            assert MARK.encode() not in f.read_bytes()


def test_retry_paraphrase_succeeds(env):
    root, conn = env
    seed(root)
    fr = EchoRouter(kind="preference", retry="paraphrase")
    summary = scan_tick.run_scan(conn, cfg(root), fr, NOW)
    s = summary["stores"]["default"]
    retry = [p for p in fr.payloads if "restate" in p]
    assert len(retry) == 1 and "own words" in retry[0]["instruction"] and "no quotes" in retry[0]["instruction"]
    assert s["verbatim_rejected"] == 0 and s["verbatim_retries"] == 1 and s["candidates_added"] == 2
    texts = sorted(r["text"] for r in conn.execute("SELECT text FROM candidates"))
    assert texts == ["restated wish number 0", "restated wish number 1"]
    assert conn.execute("SELECT count(*) FROM learned_facts").fetchone()[0] >= 1
    assert MARK not in "\n".join(conn.iterdump())


def test_retry_still_verbatim_drops_and_keeps_good_items(env):
    root, conn = env
    ids = seed(root)

    class Mixed(EchoRouter):
        def complete(self, messages, schema, schema_name="", deadline_s=0.0):
            payload = json.loads(messages[-1]["content"])
            self.payloads.append(payload)
            if "restate" in payload:
                return ok(payload["restate"])                            # still a copy
            m = payload["messages"][0]
            return ok([{"kind": "want", "text": m["text"], "due": None, "message_ref": m["ref"], "confidence": 0.8},
                       {"kind": "want", "text": "Likes a warm drink early", "due": None, "message_ref": m["ref"],
                        "confidence": 0.8}])

    fr = Mixed()
    summary = scan_tick.run_scan(conn, cfg(root), fr, NOW)
    s = summary["stores"]["default"]
    assert s["verbatim_rejected"] == 1 and s["candidates_added"] == 1
    assert [r["text"] for r in conn.execute("SELECT text FROM candidates")] == ["Likes a warm drink early"]
    assert store.get_watermark(conn, "default") == ids[-1]
    assert MARK not in "\n".join(conn.iterdump())


def test_retry_router_failure_drops_copy_but_batch_commits(env):
    root, conn = env
    ids = seed(root)
    summary = scan_tick.run_scan(conn, cfg(root), EchoRouter(retry="fail"), NOW)
    s = summary["stores"]["default"]
    assert s["verbatim_rejected"] == 2 and store.get_watermark(conn, "default") == ids[-1]
    assert MARK not in "\n".join(conn.iterdump())


def test_no_retry_when_nothing_copied(env):
    root, conn = env
    seed(root)
    fr = EchoRouter(retry="paraphrase")
    fr.complete = lambda messages, schema, schema_name="", deadline_s=0.0: (
        fr.payloads.append(json.loads(messages[-1]["content"])) or
        ok([{"kind": "want", "text": "Likes a warm drink early", "due": None,
             "message_ref": fr.payloads[-1]["messages"][0]["ref"], "confidence": 0.8}]))
    summary = scan_tick.run_scan(conn, cfg(root), fr, NOW)
    assert len(fr.payloads) == 1 and summary["stores"]["default"]["verbatim_retries"] == 0


def test_candidate_text_capped(env):
    root, conn = env
    seed(root, texts=["short invented note"])

    class Long(EchoRouter):
        def complete(self, messages, schema, schema_name="", deadline_s=0.0):
            payload = json.loads(messages[-1]["content"])
            m = payload["messages"][0]
            words = " ".join(f"w{n}" for n in range(200))
            return ok([{"kind": "want", "text": words, "due": None, "message_ref": m["ref"], "confidence": 0.5}])

    scan_tick.run_scan(conn, cfg(root), Long(), NOW)
    assert all(len(r["text"]) <= 240 for r in conn.execute("SELECT text FROM candidates"))


# ---------- learned facts ----------

def test_learned_fact_text_capped(env):
    _, conn = env
    learned.upsert_inferred(conn, fact="x " * 400, category="other", topic="t", source="memory",
                            evidence_ref="memory:default:USER.md#a", lane="personal", now=NOW, confidence=0.5)
    learned.add_answer(conn, fact="y " * 400, category="other", topic="u", now=NOW)
    assert all(len(r["fact"]) <= learned.FACT_MAX_CHARS for r in conn.execute("SELECT fact FROM learned_facts"))


def write_memories(root, entries):
    d = root / "memories"
    d.mkdir(parents=True, exist_ok=True)
    (d / "USER.md").write_text("\n§\n".join(entries))
    (d / "MEMORY.md").write_text("")


class MemEcho:
    def __init__(self, retry="echo"):
        self.retry = retry
        self.payloads = []

    def complete(self, messages, schema, schema_name="", deadline_s=0.0):
        payload = json.loads(messages[-1]["content"])
        self.payloads.append(payload)
        if "restate" in payload:
            return router.RouterResult(outcome="ok", data={"facts": [
                {**r, "fact": r["fact"] if self.retry == "echo" else f"restated memory fact {n}"}
                for n, r in enumerate(payload["restate"])]})
        return router.RouterResult(outcome="ok", data={"facts": [
            {"fact": e["text"], "category": "preference", "topic": f"t{n}", "entry_ref": e["ref"], "confidence": 0.6}
            for n, e in enumerate(payload["entries"])]})


def mcfg(root):
    return scanner.parse_config({"schema": "ruby-scan/v1", "hermes_root": str(root), "memory": {"enabled": True}})


def test_memory_ingestion_echo_blocked(tmp_path, env):
    _, conn = env
    root = make_root(tmp_path / "m")
    write_memories(root, [f"the user prefers invented oolong tea after lunch every weekday {MEM_MARK}"])
    s = learned.ingest_memories(conn, mcfg(root), MemEcho("echo"), NOW, deadline_s=600)
    assert s["verbatim_rejected"] == 1 and s["facts_added"] == 0
    assert conn.execute("SELECT count(*) FROM memory_entries").fetchone()[0] == 1   # entry still consumed
    assert MEM_MARK not in "\n".join(conn.iterdump())


def test_memory_ingestion_retry_paraphrase(tmp_path, env):
    _, conn = env
    root = make_root(tmp_path / "m")
    write_memories(root, [f"the user prefers invented oolong tea after lunch every weekday {MEM_MARK}"])
    fr = MemEcho("paraphrase")
    s = learned.ingest_memories(conn, mcfg(root), fr, NOW, deadline_s=600)
    assert s["verbatim_rejected"] == 0 and s["facts_added"] == 1 and s["verbatim_retries"] == 1
    assert [r["fact"] for r in conn.execute("SELECT fact FROM learned_facts")] == ["restated memory fact 0"]
