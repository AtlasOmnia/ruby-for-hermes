"""Tick skeleton (S1): one ticks row per run, HOLD first, leases, slot due, no replay, rollup."""
from __future__ import annotations

import json
import sqlite3
from datetime import timedelta

from conftest import et
from ruby import store, tick, paths

RUN_RECORD_NULL_FIELDS = ("model_artifact", "prompt_hash", "profile_hash", "sampler", "tokens_in",
                          "tokens_out", "latency_ms", "source_freshness", "coverage")


def rows(data_dir):
    conn = store.open_store(data_dir)
    return [dict(r) for r in conn.execute("SELECT * FROM ticks ORDER BY id")]


def test_off_band_is_gated(data_dir):
    rec = tick.run(now=et(2026, 11, 28, 8, 30))  # Saturday before the weekend band
    assert (rec["decision"], rec["band"], rec["reason"]) == ("gated_off_band", None, "overnight")


def test_interval_due_then_not_due_then_due(data_dir):
    assert tick.run(now=et(2026, 11, 23, 8, 0))["decision"] == "ran_noop"
    r = tick.run(now=et(2026, 11, 23, 8, 10))
    assert (r["decision"], r["reason"]) == ("interval_not_due", "slot_already_ran")
    assert tick.run(now=et(2026, 11, 23, 8, 30))["decision"] == "ran_noop"
    # Weekend 90-minute interval: 09:00 runs, 09:30 and 10:00 do not, 10:30 runs.
    got = [tick.run(now=et(2026, 11, 28, h, m))["decision"] for h, m in ((9, 0), (9, 30), (10, 0), (10, 30))]
    assert got == ["ran_noop", "interval_not_due", "interval_not_due", "ran_noop"]


def test_run_record_fields(data_dir):
    rec = tick.run(now=et(2026, 11, 23, 9, 0))
    row = rows(data_dir)[-1]
    assert row["decision"] == "ran_noop" and row["band"] == "weekday" and row["mode"] == "shadow"
    assert row["slot_key"] == "2026-11-23/weekday/2"
    for field in RUN_RECORD_NULL_FIELDS:
        assert field in row and row[field] is None, field
    assert row["outcome"] == "noop" and row["finished_at"]
    assert rec["tick_id"] == row["tick_id"]


def test_no_replay_after_long_gap(data_dir):
    tick.run(now=et(2026, 11, 23, 9, 0))
    # Machine asleep until 15:10, then two days later: exactly one tick each time, current slot only.
    r = tick.run(now=et(2026, 11, 23, 15, 10))
    assert r["decision"] == "ran_noop" and r["slot_key"] == "2026-11-23/weekday/14"
    r = tick.run(now=et(2026, 11, 25, 11, 5))
    assert r["slot_key"] == "2026-11-25/weekday/6"
    assert [x["slot_key"] for x in rows(data_dir)] == [
        "2026-11-23/weekday/2", "2026-11-23/weekday/14", "2026-11-25/weekday/6"]


def test_hold_checked_before_any_mutation(data_dir):
    # Existing state: a ran tick, an offer, metrics.
    tick.run(now=et(2026, 11, 23, 9, 0))
    conn = store.open_store(data_dir)
    store.create_offer(conn, tag="H1", lane="personal", item_ref="r", text="x", now=et(2026, 11, 23, 9, 0))
    conn.close()
    metrics = data_dir / "metrics" / "daily.json"
    before_metrics = metrics.read_bytes()
    snapshot = {t: dump(data_dir, t) for t in ("candidates", "offers", "deliveries", "feedback", "learned_facts",
                                                "asks", "leases")}
    (data_dir / "HOLD").write_text("held")
    rec = tick.run(now=et(2026, 11, 23, 9, 30))
    assert (rec["decision"], rec["reason"]) == ("held", "HOLD")
    assert metrics.read_bytes() == before_metrics
    for t, rows_before in snapshot.items():
        assert dump(data_dir, t) == rows_before, t
    assert [r["decision"] for r in rows(data_dir)] == ["ran_noop", "held"]
    # A held tick never consumes the slot.
    (data_dir / "HOLD").unlink()
    assert tick.run(now=et(2026, 11, 23, 9, 45))["decision"] == "ran_noop"


def test_hold_with_no_store_writes_nothing(data_dir):
    (data_dir / "HOLD").write_text("held")
    rec = tick.run(now=et(2026, 11, 23, 9, 0))
    assert rec["decision"] == "held"
    assert sorted(p.name for p in data_dir.iterdir()) == ["HOLD"]


def test_gpu_lease_skips_without_consuming_slot(data_dir):
    lease = data_dir / "GPU_LEASE"
    lease.write_text("bench")
    r = tick.run(now=et(2026, 11, 28, 9, 0))
    assert (r["decision"], r["reason"]) == ("lease", "gpu_lease")
    lease.unlink()
    assert tick.run(now=et(2026, 11, 28, 9, 30))["decision"] == "ran_noop"


def test_gpu_lease_path_env_and_expired_lease_ignored(data_dir, tmp_path, monkeypatch):
    lease = tmp_path / "bench.lease"
    monkeypatch.setenv("RUBY_GPU_LEASE", str(lease))
    lease.write_text(json.dumps({"expires_at": et(2026, 11, 23, 10, 0).isoformat()}))
    assert tick.run(now=et(2026, 11, 23, 9, 0))["reason"] == "gpu_lease"
    assert tick.run(now=et(2026, 11, 23, 10, 0))["decision"] == "ran_noop"


def test_tick_in_flight_lease_skips_and_stale_lease_taken_over(data_dir):
    conn = store.open_store(data_dir)
    t0 = et(2026, 11, 23, 9, 0)
    store.acquire_lease(conn, "tick", "other", ttl_s=tick.LEASE_TTL_S, now=t0)
    conn.close()
    r = tick.run(now=t0 + timedelta(minutes=1))
    assert (r["decision"], r["reason"]) == ("lease", "tick_in_flight")
    r = tick.run(now=t0 + timedelta(seconds=tick.LEASE_TTL_S + 60))
    assert r["decision"] == "ran_noop"
    conn = store.open_store(data_dir)
    assert conn.execute("SELECT count(*) FROM leases").fetchone()[0] == 0


def test_mode_flag(data_dir, monkeypatch):
    assert tick.run(now=et(2026, 11, 23, 9, 0))["mode"] == "shadow"
    paths.set_mode(data_dir, "pilot", by="test", now=et(2026, 11, 23, 9, 0))  # S5: pilot only via rubyctl mode
    assert tick.run(now=et(2026, 11, 23, 9, 30))["mode"] == "pilot"
    monkeypatch.setenv("RUBY_MODE", "shadow")
    assert tick.run(now=et(2026, 11, 23, 10, 0))["mode"] == "shadow"
    monkeypatch.setenv("RUBY_MODE", "live")
    r = tick.run(now=et(2026, 11, 23, 10, 30))
    assert (r["decision"], r["reason"]) == ("held", "config_invalid")


def test_main_is_silent_and_uses_env_now(data_dir, monkeypatch, capsys):
    monkeypatch.setenv("RUBY_NOW", et(2026, 11, 23, 9, 0).isoformat())
    assert tick.main() == 0
    assert capsys.readouterr().out == ""
    assert rows(data_dir)[-1]["slot_key"] == "2026-11-23/weekday/2"


def dump(data_dir, table):
    conn = sqlite3.connect(data_dir / "ruby.db")
    try:
        return conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
    finally:
        conn.close()
