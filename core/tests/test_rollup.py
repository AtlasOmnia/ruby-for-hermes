"""metrics/daily.json rollup (spec §7c): fixed schema, zeros where not produced, atomic write."""
from __future__ import annotations

import json

from conftest import et
from ruby import rollup, tick, paths

SECTIONS = {
    "health": {"last_tick", "router_availability_pct", "hold", "open_incidents"},
    "productivity": {"ticks_run", "gated_silent", "model_silent", "skipped_offline", "skipped_gpu_lease",
                     "skipped_other", "failed", "ticks_by_decision", "offers_sent_by_band", "questions_asked",
                     "questions_answered", "profile_asks"},
    "success": {"useful", "not_useful", "tune", "no_reaction", "precision", "acted_on", "recall_sample"},
    "errors": {"invalid_model_output", "validator_rejections", "send_failures", "eta_errors", "scan_errors",
               "days"},
    "tokens": {"local_tokens", "latency_ms_p50", "latency_ms_p95", "cloud_tokens_profile_asks", "est_usd_cloud"},
    "findings": {"session_scan_new_by_lane", "learned_facts_added", "latest"},
}


def test_rollup_schema_and_counts(data_dir):
    for h, m in ((7, 30), (8, 0), (8, 10), (8, 30)):
        tick.run(now=et(2026, 11, 23, h, m))
    doc = json.loads((data_dir / "metrics" / "daily.json").read_text())
    assert doc["schema"] == rollup.SCHEMA and doc["date"] == "2026-11-23" and doc["tz"] == "America/New_York"
    assert doc["mode"] == "shadow"
    for section, keys in SECTIONS.items():
        assert keys <= set(doc[section]), (section, keys - set(doc[section]))
    p = doc["productivity"]
    assert p["ticks_run"] == 2
    # Controls v4 (P1.4): the 07:30 fire exits at the hours gate and writes no tick row (was gated_off_band: 1)
    assert p["ticks_by_decision"] == {"gated_off_band": 0, "interval_not_due": 1, "held": 0, "lease": 0, "skipped_source": 0,
                                      "ran_noop": 2, "gated_silent": 0, "model_silent": 0, "offer": 0, "question": 0,
                                      "failed": 0, "skipped_busy": 0, "skipped_offline": 0}  # S4 decisions added
    assert p["model_silent"] == 0 and p["failed"] == 0 and p["questions_asked"] == 0
    assert p["offers_sent_by_band"]["weekday"] == {"sent": 0, "cap": None}
    assert set(p["offers_sent_by_band"]) == {"weekday", "evening", "weekend"}
    assert doc["success"]["precision"] == {"value": None, "n": 0}
    assert doc["health"]["last_tick"]["decision"] == "ran_noop"
    assert doc["health"]["hold"] is False
    assert doc["health"]["router_availability_pct"] == {"value": None, "n": 0}
    assert len(doc["errors"]["days"]) == 14
    assert doc["errors"]["days"][-1] == {"date": "2026-11-23", "invalid_model_output": 0, "validator_rejections": 0,
                                         "send_failures": 0, "eta_errors": 0, "scan_errors": 0}
    assert doc["findings"]["learned_facts_added"] == {"inferred": 0, "answered": 0}
    assert not list((data_dir / "metrics").glob("*.tmp*"))


def test_rollup_pilot_caps_and_day_scope(data_dir):
    paths.set_mode(data_dir, "pilot", by="test", now=et(2026, 11, 23, 8, 0))  # S5: pilot only via rubyctl mode
    tick.run(now=et(2026, 11, 23, 9, 0))
    tick.run(now=et(2026, 11, 24, 9, 0))  # next day: yesterday's tick not counted
    doc = json.loads((data_dir / "metrics" / "daily.json").read_text())
    assert doc["date"] == "2026-11-24" and doc["productivity"]["ticks_run"] == 1
    assert doc["productivity"]["offers_sent_by_band"]["weekday"]["cap"] == 4
    assert doc["productivity"]["offers_sent_by_band"]["evening"]["cap"] == 1
    assert doc["productivity"]["offers_sent_by_band"]["weekend"]["cap"] == 2


def test_precision_rollup_excludes_candidates_outside_precision_population(data_dir):
    from ruby import store

    conn = store.open_store(data_dir)
    now = et(2026, 11, 23, 9, 0)
    for idx, (eligible, label) in enumerate(((1, "useful"), (0, "not_useful"))):
        cur = conn.execute(
            "INSERT INTO candidates(item_ref,lane,source,status,payload,created_at,kind,text,due,intake_source,"
            "intake_item_ref,counts_toward_precision) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (f"task:{idx}", "personal", "ext:sample", "open", "{}", store.iso(now), "task", "Synthetic", "2026-11-23",
             "sample", f"task:{idx}", eligible))
        oid = store.create_offer(conn, tag=f"H{idx+1}", lane="personal", item_ref=f"ext:sample:task:{idx}",
                                 text="Check the synthetic task today.", now=now, band="weekday",
                                 candidate_id=cur.lastrowid, shadow=False)
        store.set_feedback(conn, oid, label, now)
    doc = rollup.build(conn, now, paths.load_config(data_dir), hold=False)
    assert doc["success"]["precision"] == {"value": 100.0, "n": 1}
    assert doc["success"]["useful"] == 1 and doc["success"]["not_useful"] == 0
    conn.close()


def test_atomic_write_replaces(data_dir):
    path = data_dir / "metrics" / "daily.json"
    rollup.write_atomic(path, {"a": 1})
    rollup.write_atomic(path, {"a": 2})
    assert json.loads(path.read_text()) == {"a": 2}
    assert [p.name for p in path.parent.iterdir()] == ["daily.json"]
