"""Elapsed-time math is real (UTC) time across both DST transitions (spec §10).

Same-tzinfo aware datetimes subtract and compare by wall clock in Python (``fold`` ignored), so
every elapsed/expiry rule must work in UTC. 2026 transitions in America/New_York:
spring forward Sun 2026-03-08 02:00 EST -> 03:00 EDT; fall back Sun 2026-11-01 02:00 EDT -> 01:00 EST.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import ET
from ruby import caps, store, tick

UTC = timezone.utc


def local(y, m, d, hh, mm, fold=0):
    return datetime(y, m, d, hh, mm, tzinfo=ET, fold=fold)


# ---------- spacing (caps) ----------

def test_spacing_fall_back_fold_is_real_elapsed_time():
    first = local(2026, 11, 1, 1, 50, fold=0)   # 01:50 EDT = 05:50Z
    second = local(2026, 11, 1, 1, 30, fold=1)  # 01:30 EST = 06:30Z, 40 real minutes later
    assert first.utcoffset() == timedelta(hours=-4) and second.utcoffset() == timedelta(hours=-5)
    assert second.astimezone(UTC) - first.astimezone(UTC) == timedelta(minutes=40)
    assert caps.spacing_ok(second, first, time_critical=False) is True


def test_spacing_fall_back_short_real_gap_blocked():
    first = local(2026, 11, 1, 1, 50, fold=0)   # 05:50Z
    second = local(2026, 11, 1, 1, 10, fold=1)  # 06:10Z, 20 real minutes (wall clock says -40)
    assert caps.spacing_ok(second, first, time_critical=False) is False


def test_spacing_spring_forward_gap_is_real_elapsed_time():
    first = local(2026, 3, 8, 1, 50)   # 01:50 EST = 06:50Z
    second = local(2026, 3, 8, 3, 10)  # 03:10 EDT = 07:10Z, 20 real minutes (wall clock says 80)
    assert caps.spacing_ok(second, first, time_critical=False) is False
    assert caps.spacing_ok(local(2026, 3, 8, 3, 20), first, time_critical=False) is True  # 30 real min


def test_send_decision_uses_real_spacing():
    first = local(2026, 11, 1, 1, 50, fold=0)
    second = local(2026, 11, 1, 1, 30, fold=1)
    band = next(b for b in tick.schedule.BANDS if b.name == "weekend")
    assert caps.send_decision(second, band, 0, first, "pilot", "week1", False) == (True, "ok")


# ---------- lease expiry (store) ----------

def test_lease_expiry_fall_back(data_dir):
    conn = store.open_store(data_dir)
    t0 = local(2026, 11, 1, 1, 55, fold=0)  # 05:55Z; 600 s TTL -> real expiry 06:05Z
    assert store.acquire_lease(conn, "tick", "a", ttl_s=600, now=t0) is True
    row = conn.execute("SELECT acquired_at, expires_at FROM leases").fetchone()
    assert row["acquired_at"] == "2026-11-01T05:55:00+00:00"
    assert row["expires_at"] == "2026-11-01T06:05:00+00:00"
    # 01:03 EST (fold=1) = 06:03Z: still held (8 real minutes in).
    assert store.acquire_lease(conn, "tick", "b", ttl_s=600, now=local(2026, 11, 1, 1, 3, fold=1)) is False
    # 01:06 EST (fold=1) = 06:06Z: stale, taken over.
    assert store.acquire_lease(conn, "tick", "b", ttl_s=600, now=local(2026, 11, 1, 1, 6, fold=1)) is True


def test_lease_expiry_spring_forward(data_dir):
    conn = store.open_store(data_dir)
    t0 = local(2026, 3, 8, 1, 55)  # 06:55Z -> real expiry 07:05Z = 03:05 EDT
    assert store.acquire_lease(conn, "tick", "a", ttl_s=600, now=t0) is True
    assert conn.execute("SELECT expires_at FROM leases").fetchone()[0] == "2026-03-08T07:05:00+00:00"
    assert store.acquire_lease(conn, "tick", "b", ttl_s=600, now=local(2026, 3, 8, 3, 4)) is False
    assert store.acquire_lease(conn, "tick", "b", ttl_s=600, now=local(2026, 3, 8, 3, 6)) is True


def test_lease_ttl_from_utc_now_matches_local_now(data_dir):
    conn = store.open_store(data_dir)
    t0 = local(2026, 11, 1, 1, 55, fold=0)
    store.acquire_lease(conn, "x", "a", ttl_s=600, now=t0)
    store.acquire_lease(conn, "y", "a", ttl_s=600, now=t0.astimezone(UTC))
    got = {r[0]: r[1] for r in conn.execute("SELECT name, expires_at FROM leases")}
    assert got["x"] == got["y"]


def test_tick_lease_stale_across_fall_back(data_dir):
    conn = store.open_store(data_dir)
    store.acquire_lease(conn, "tick", "crashed", ttl_s=tick.LEASE_TTL_S, now=local(2026, 11, 1, 1, 55, fold=0))
    conn.close()
    # 01:30 EST is 35 real minutes later: the crashed holder's lease is stale -> not tick_in_flight.
    r = tick.run(now=local(2026, 11, 1, 1, 30, fold=1))
    assert r["reason"] != "tick_in_flight"
    # Controls v4 (P1.4): an overnight fire on the full-day grid exits at the hours gate, writing nothing
    assert (r["decision"], r["reason"], r["writes"]) == ("off_hours", "controls_hours", 0)


def test_gpu_lease_expiry_across_fall_back(data_dir, tmp_path, monkeypatch):
    import json
    lease = tmp_path / "bench.lease"
    monkeypatch.setenv("RUBY_GPU_LEASE", str(lease))
    lease.write_text(json.dumps({"expires_at": "2026-11-01T01:40:00-04:00"}))  # 05:40Z
    assert tick._gpu_lease_held(lease, local(2026, 11, 1, 1, 30, fold=1)) is False  # 06:30Z: expired
    assert tick._gpu_lease_held(lease, local(2026, 11, 1, 1, 30, fold=0)) is True   # 05:30Z: held


# ---------- interval due / run records across transitions (tick) ----------

def _decisions(times):
    return [(r["decision"], r["slot_key"]) for r in (tick.run(now=t) for t in times)]


def test_interval_due_on_fall_back_day(data_dir):
    t = [local(2026, 11, 1, 1, 30, fold=0), local(2026, 11, 1, 1, 30, fold=1),
         local(2026, 11, 1, 9, 0), local(2026, 11, 1, 9, 30), local(2026, 11, 1, 10, 30)]
    assert _decisions(t) == [
        ("off_hours", None), ("off_hours", None),
        ("ran_noop", "2026-11-01/weekend/0"), ("interval_not_due", "2026-11-01/weekend/0"),
        ("ran_noop", "2026-11-01/weekend/1")]


def test_interval_due_on_spring_forward_day(data_dir):
    t = [local(2026, 3, 8, 1, 50), local(2026, 3, 8, 3, 10),
         local(2026, 3, 8, 9, 0), local(2026, 3, 8, 10, 0), local(2026, 3, 8, 10, 30)]
    assert _decisions(t) == [
        ("off_hours", None), ("off_hours", None),
        ("ran_noop", "2026-03-08/weekend/0"), ("interval_not_due", "2026-03-08/weekend/0"),
        ("ran_noop", "2026-03-08/weekend/1")]


def test_interval_due_same_with_utc_now(data_dir):
    # 09:00 EST on the fall-back day = 14:00Z; 10:30 EST = 15:30Z.
    t = [datetime(2026, 11, 1, 14, 0, tzinfo=UTC), datetime(2026, 11, 1, 14, 30, tzinfo=UTC),
         datetime(2026, 11, 1, 15, 30, tzinfo=UTC)]
    assert _decisions(t) == [("ran_noop", "2026-11-01/weekend/0"), ("interval_not_due", "2026-11-01/weekend/0"),
                             ("ran_noop", "2026-11-01/weekend/1")]


def test_tick_records_store_utc(data_dir):
    rec = tick.run(now=local(2026, 11, 1, 8, 30))   # v4: overnight fires exit at the hours gate
    assert rec["started_at"] == "2026-11-01T13:30:00+00:00" and rec["finished_at"].endswith("+00:00")
    assert rec["local_date"] == "2026-11-01"
