"""Tick + snapshot (S2): summary (counts + coverage only) in the ticks row, partial calendar skips without
consuming the slot, schema v2 migration, invalid collector config fails closed. Still no model calls, no sends."""
from __future__ import annotations

import json
import sqlite3

from conftest import et
from ruby import rollup, store, tick
from ruby.collectors import base
from test_snapshot import FETCHED, cal_rec, fakes, ok

CONFIG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
          **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}


def write_cfg(data_dir, doc=CONFIG):
    (data_dir / "collectors.json").write_text(json.dumps(doc))


def last_row(data_dir):
    conn = store.open_store(data_dir)
    try:
        return dict(conn.execute("SELECT * FROM ticks ORDER BY id DESC LIMIT 1").fetchone())
    finally:
        conn.close()


def test_ran_tick_records_snapshot_summary(data_dir):
    write_cfg(data_dir)
    fns, _ = fakes()
    rec = tick.run(now=et(2026, 11, 23, 9, 0), collectors=fns)
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("ran_noop", "snapshot", "noop")
    row = last_row(data_dir)
    cov = json.loads(row["coverage"])
    assert cov["total"] == 3 and cov["by_lane"] == {"personal": 1, "business": 1, "work": 1}
    assert {c["source"]: c["n"] for c in cov["sources"]}["calendar"] == 2
    assert json.loads(row["source_freshness"])["calendar"] == FETCHED
    assert len(row["snapshot_hash"]) == 64
    for field in ("model_artifact", "prompt_hash", "sampler", "tokens_in", "tokens_out"):
        assert row[field] is None                        # still no model call
    blob = json.dumps(row)
    assert "Thing" not in blob and "cal:E1" not in blob  # counts + coverage only, never content


def test_partial_calendar_skips_without_consuming_slot(data_dir):
    write_cfg(data_dir)
    bad, _ = fakes(calendar=lambda cfg, now: base.Result([], base.coverage("calendar", False, "no_access", 0)))
    rec = tick.run(now=et(2026, 11, 23, 9, 0), collectors=bad)
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("skipped_source", "calendar_partial", "skipped")
    row = last_row(data_dir)
    assert row["snapshot_hash"] is None and json.loads(row["coverage"])["skip_tick"] is True
    good, _ = fakes()
    assert tick.run(now=et(2026, 11, 23, 9, 10), collectors=good)["decision"] == "ran_noop"
    conn = store.open_store(data_dir)
    assert rollup.build(conn, et(2026, 11, 23, 9, 10), {"mode": "shadow", "ramp": "week1"},
                        hold=False)["productivity"]["ticks_by_decision"]["skipped_source"] == 1


def test_snapshot_failure_never_raises_into_tick(data_dir, monkeypatch):
    write_cfg(data_dir)
    from ruby import snapshot

    def explode(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(snapshot, "build", explode)
    rec = tick.run(now=et(2026, 11, 23, 9, 0), collectors=fakes()[0])
    assert (rec["decision"], rec["reason"]) == ("skipped_source", "snapshot_error")


def test_invalid_collectors_config_fails_closed(data_dir):
    (data_dir / "collectors.json").write_text('{"schema": "ruby-collectors/v1", "mail": {"unmapped_lane": "x"}}')
    rec = tick.run(now=et(2026, 11, 23, 9, 0), collectors=fakes()[0])
    assert (rec["decision"], rec["reason"]) == ("held", "config_invalid")


def test_no_collectors_config_keeps_s1_behaviour(data_dir):
    rec = tick.run(now=et(2026, 11, 23, 9, 0))
    assert (rec["decision"], rec["reason"]) == ("ran_noop", "s1_skeleton")
    assert last_row(data_dir)["coverage"] is None


def test_migration_v1_to_v2_preserves_ticks(data_dir):
    path = data_dir / "ruby.db"
    conn = sqlite3.connect(path)
    for stmt in store.MIGRATIONS[0].split(";"):
        if stmt.strip():
            conn.execute(stmt)
    conn.execute("PRAGMA user_version = 1")
    conn.execute("INSERT INTO ticks(tick_id, started_at, local_date, slot_key, decision) VALUES "
                 "('t1', '2026-11-23T13:00:00+00:00', '2026-11-23', '2026-11-23/weekday/0', 'ran_noop')")
    conn.commit()
    conn.close()
    conn = store.open_store(data_dir)
    assert store.schema_version(conn) == store.SCHEMA_VERSION >= 2
    assert [r["tick_id"] for r in conn.execute("SELECT tick_id FROM ticks")] == ["t1"]
    assert store.slot_ran(conn, "2026-11-23/weekday/0")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(ticks)")}
    assert "snapshot_hash" in cols
    conn.execute("INSERT INTO ticks(tick_id, started_at, local_date, decision) VALUES "
                 "('t2', '2026-11-23T13:10:00+00:00', '2026-11-23', 'skipped_source')")
    idx = {r[1] for r in conn.execute("PRAGMA index_list(ticks)")}
    assert {"ticks_local_date", "ticks_slot_ran"} <= idx
