"""S3 wiring: the session scan runs from the tick on its own cadence (scan.json), separate from judgment."""
from __future__ import annotations

import json
from datetime import timedelta

from conftest import et
from session_fixtures import db_for, make_root
from ruby import router, scan_tick, store, tick

H = timedelta(hours=1)


class FakeRouter:
    def __init__(self, outcome="ok"):
        self.calls = 0
        self.outcome = outcome

    def complete(self, messages, schema, schema_name="", deadline_s=0.0):
        self.calls += 1
        payload = json.loads(messages[-1]["content"])
        if self.outcome != "ok":
            return router.RouterResult(outcome=self.outcome)
        key = "messages" if "messages" in payload else "entries"
        return router.RouterResult(outcome="ok", data={"items": []} if key == "messages" else {"facts": []})


def setup(tmp_path, data_dir, **over):
    root = make_root(tmp_path)
    db = db_for(root, "default")
    s = db.session(source="tui", started=et(2026, 11, 20, 8))
    db.msg(s, "user", "invented message", et(2026, 11, 22, 8))
    db.close()
    doc = {"schema": "ruby-scan/v1", "hermes_root": str(root), "times": ["09:00", "18:00"],
           "memory": {"enabled": False}}
    doc.update(over)
    (data_dir / "scan.json").write_text(json.dumps(doc))
    return root


def scans(data_dir):
    conn = store.open_store(data_dir)
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM scans ORDER BY id")]
    finally:
        conn.close()


def test_no_scan_json_is_unchanged(data_dir):
    rec = tick.run(et(2026, 11, 23, 9, 0))
    assert rec["decision"] == "ran_noop" and scans(data_dir) == []


def test_scan_runs_once_per_slot(tmp_path, data_dir):
    setup(tmp_path, data_dir)
    fr = FakeRouter()
    tick.run(et(2026, 11, 23, 8, 30), scan_router=fr)
    assert scans(data_dir) == []                                  # before the 09:00 slot
    rec = tick.run(et(2026, 11, 23, 9, 0), scan_router=fr)
    assert rec["decision"] == "ran_noop"                          # the tick row is unaffected
    (s,) = scans(data_dir)
    assert s["slot_key"] == "2026-11-23T09:00" and s["outcome"] == "ok" and fr.calls == 1
    tick.run(et(2026, 11, 23, 9, 30), scan_router=fr)
    tick.run(et(2026, 11, 23, 17, 30), scan_router=fr)
    assert len(scans(data_dir)) == 1
    tick.run(et(2026, 11, 23, 18, 0), scan_router=fr)
    assert [s["slot_key"] for s in scans(data_dir)] == ["2026-11-23T09:00", "2026-11-23T18:00"]


def test_disabled_scan_never_runs(tmp_path, data_dir):
    setup(tmp_path, data_dir, enabled=False)
    fr = FakeRouter()
    tick.run(et(2026, 11, 23, 9, 0), scan_router=fr)
    assert scans(data_dir) == [] and fr.calls == 0


def test_failed_scan_retries_next_tick_up_to_attempt_cap(tmp_path, data_dir):
    setup(tmp_path, data_dir, max_attempts_per_slot=2)
    fr = FakeRouter(outcome="offline")
    for hhmm in ((9, 0), (9, 30), (10, 0), (10, 30)):
        tick.run(et(2026, 11, 23, *hhmm), scan_router=fr)
    rows = scans(data_dir)
    assert [r["outcome"] for r in rows] == ["offline", "offline"] and fr.calls == 2
    conn = store.open_store(data_dir)
    assert store.get_watermark(conn, "default") is None
    conn.close()


def test_scan_crash_never_breaks_tick(tmp_path, data_dir, monkeypatch):
    setup(tmp_path, data_dir)

    def boom(*a, **k):
        raise RuntimeError("invented failure")

    monkeypatch.setattr(scan_tick, "run_scan", boom)
    rec = tick.run(et(2026, 11, 23, 9, 0), scan_router=FakeRouter())
    assert rec["decision"] == "ran_noop"
    (s,) = scans(data_dir)
    assert s["outcome"] == "error" and s["error"] == "RuntimeError"


def test_hold_blocks_scan(tmp_path, data_dir):
    setup(tmp_path, data_dir)
    (data_dir / "HOLD").write_text("on")
    fr = FakeRouter()
    tick.run(et(2026, 11, 23, 9, 0), scan_router=fr)
    assert fr.calls == 0 and not (data_dir / "ruby.db").exists()


def test_invalid_scan_config_records_config_invalid_without_touching_tick(tmp_path, data_dir):
    (data_dir / "scan.json").write_text(json.dumps({"schema": "ruby-scan/v1", "times": ["99:99"]}))
    rec = tick.run(et(2026, 11, 23, 9, 0), scan_router=FakeRouter())
    assert rec["decision"] == "ran_noop"
    assert [s["outcome"] for s in scans(data_dir)] == ["config_invalid"]
    tick.run(et(2026, 11, 23, 9, 30), scan_router=FakeRouter())
    assert len(scans(data_dir)) == 1                              # recorded once per slot, not every tick


def test_router_built_from_router_json_refuses_cloud(tmp_path, data_dir):
    setup(tmp_path, data_dir)
    (data_dir / "router.json").write_text(json.dumps({"base_url": "https://api.openai.com/v1", "model": "m"}))
    tick.run(et(2026, 11, 23, 9, 0))                              # no injected router: built from config
    (s,) = scans(data_dir)
    assert s["outcome"] == "config_invalid" and s["error"] == "router_config"


def test_rollup_reports_scan_findings(tmp_path, data_dir):
    root = setup(tmp_path, data_dir)

    class ItemRouter(FakeRouter):
        def complete(self, messages, schema, schema_name="", deadline_s=0.0):
            payload = json.loads(messages[-1]["content"])
            return router.RouterResult(outcome="ok", tokens_in=7, tokens_out=3, latency_ms=11, data={"items": [
                {"kind": "want", "text": "invented want", "due": None, "message_ref": m["ref"], "confidence": 0.5}
                for m in payload["messages"]]})

    tick.run(et(2026, 11, 23, 9, 0), scan_router=ItemRouter())
    doc = json.loads((data_dir / "metrics" / "daily.json").read_text())
    assert doc["findings"]["session_scan_new_by_lane"] == {"personal": 1, "business": 0, "work": 0}
    assert doc["productivity"]["scans"]["ok"] == 1
    assert doc["tokens"]["local_tokens"] == 10
    assert "invented" not in json.dumps(doc)


def test_example_configs_parse(tmp_path):
    from conftest import REPO
    from ruby import scanner

    doc = json.loads((REPO / "config" / "scan.example.json").read_text())
    doc["hermes_root"] = str(tmp_path)
    cfg = scanner.parse_config(doc)
    assert [s["profile"] for s in cfg["stores"]] == list(scanner.PROFILES)
    rdoc = json.loads((REPO / "config" / "router.example.json").read_text())
    assert router.parse_config(rdoc)["base_url"] == "http://127.0.0.1:18080"
