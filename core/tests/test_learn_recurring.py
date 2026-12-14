"""S13.1 (F4): completing a recurring task advances its due date, which 0.13.0's ``mine_reschedules`` counted as a
bulk reschedule (a false ``missed`` need). Records whose recurrence is true *or unknown* (WORK-lane Todoist records and
Reminders carry no recurrence flag) are now skipped. ``learn.reaudit`` (``rubyctl patterns reaudit``) finds such false
evidence already recorded, from the retained tick snapshots, and removes it (dry-run by default; idempotent).
Every record is invented; time is injected.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import timedelta

from acting_helpers import rec
from conftest import REPO, et
from ruby import learn, patterns, store
from ruby.collectors import base

NIGHT = "2026-11-26"
DAY = et(2026, 11, 26, 10, 0)
NOW = et(2026, 11, 27, 9, 0)
LO, HI = store.iso(et(2026, 11, 26)), store.iso(et(2026, 11, 27))


def _snap(conn, tick_id, at, records):
    store.save_snapshot(conn, tick_id, at, "weekday", records, [])


def _pair(conn, before, after, prefix="t"):
    _snap(conn, f"{prefix}-a", DAY, before)
    _snap(conn, f"{prefix}-b", DAY + timedelta(hours=6), after)


def _reminder(rid, due):
    return base.record("personal", "reminders", f"reminders:{rid}", "2026-11-26T15:00:00+00:00", title=f"Chore {rid}",
                       due=due, overdue=False, list="Home")


def test_recurring_completions_are_not_a_bulk_reschedule(data_dir):
    """SPEC-PREP probe 1: three recurring tasks completed (due advanced by Todoist) -> no miss."""
    conn = store.open_store(data_dir)
    _pair(conn, [rec(100 + i, f"Chore {i}", due="2026-11-26", recurring=True, overdue=False) for i in range(3)],
          [rec(100 + i, f"Chore {i}", due="2026-11-27", recurring=True, overdue=False) for i in range(3)])
    assert learn.mine_reschedules(conn, LO, HI, 3) == []
    conn.close()


def test_recurrence_unknown_records_are_skipped(data_dir):
    conn = store.open_store(data_dir)
    work_before = [rec(200 + i, f"Item {i}", due="2026-11-26", lane="work", overdue=False) for i in range(3)]
    work_after = [rec(200 + i, f"Item {i}", due="2026-11-28", lane="work", overdue=False) for i in range(3)]
    assert all("recurring" not in r for r in work_before)                      # WORK lane: recurrence not collected
    rem_before = [_reminder(i, "2026-11-26") for i in range(3)]
    rem_after = [_reminder(i, "2026-11-28") for i in range(3)]
    _pair(conn, work_before + rem_before, work_after + rem_after)
    assert learn.mine_reschedules(conn, LO, HI, 3) == []
    conn.close()


def test_non_recurring_bulk_move_is_still_a_miss(data_dir):
    conn = store.open_store(data_dir)
    _pair(conn, [rec(100 + i, f"Chore {i}", due="2026-11-20") for i in range(3)]
          + [rec(110 + i, f"Daily {i}", due="2026-11-26", recurring=True, overdue=False) for i in range(3)],
          [rec(100 + i, f"Chore {i}", due="2026-12-02", overdue=False) for i in range(3)]
          + [rec(110 + i, f"Daily {i}", due="2026-11-27", recurring=True, overdue=False) for i in range(3)])
    out = learn.mine_reschedules(conn, LO, HI, 3)
    assert len(out) == 1 and out[0][1].startswith("miss:resched:2026-11-26:")
    conn.close()


def test_legacy_miner_reproduces_the_013_false_miss(data_dir):
    """The reaudit's reference: the 0.13.0 behaviour is kept behind a flag, never used by the dream."""
    conn = store.open_store(data_dir)
    _pair(conn, [rec(100 + i, f"Chore {i}", due="2026-11-26", recurring=True, overdue=False) for i in range(3)],
          [rec(100 + i, f"Chore {i}", due="2026-11-27", recurring=True, overdue=False) for i in range(3)])
    assert len(learn.mine_reschedules(conn, LO, HI, 3, known_recurrence_only=False)) == 1
    conn.close()


# ---------- reaudit ----------

def _seed_013_evidence(conn):
    """What 0.13.0 recorded: a false miss (recurring completions) and a genuine one (a real bulk move)."""
    _pair(conn, [rec(100 + i, f"Daily {i}", due="2026-11-26", recurring=True, overdue=False) for i in range(3)]
          + [rec(300 + i, f"Errand {i}", due="2026-11-20", lane="business") for i in range(3)],
          [rec(100 + i, f"Daily {i}", due="2026-11-27", recurring=True, overdue=False) for i in range(3)]
          + [rec(300 + i, f"Errand {i}", due="2026-12-02", lane="business", overdue=False) for i in range(3)])
    legacy = learn.mine_reschedules(conn, LO, HI, 3, known_recurrence_only=False)
    assert len(legacy) == 2
    pids = []
    for pat, key in legacy:
        pid = patterns.propose(conn, pat, origin="live", now=NOW)
        patterns.add_evidence(conn, pid, "missed", key, NOW)
        pids.append(pid)
    # the false pattern saw the same false miss on a second day too (enough to become active in 0.13.0)
    false_pid = next(p for p, (pat, _) in zip(pids, legacy) if pat["lane_scope"] == ["personal"])
    patterns.add_evidence(conn, false_pid, "missed", "miss:resched:2026-11-25:" + "0" * 12, NOW)
    conn.commit()
    return false_pid, next(p for p in pids if p != false_pid)


def test_reaudit_dry_run_reports_and_changes_nothing(data_dir):
    conn = store.open_store(data_dir)
    false_pid, real_pid = _seed_013_evidence(conn)
    assert patterns.get(conn, false_pid)["status"] == "active"
    before = conn.execute("SELECT count(*) FROM pattern_events").fetchone()[0]
    rep = learn.reaudit(conn, NOW, bulk_min=3, apply=False)
    assert rep["false"] == 1 and rep["kept"] == 1 and rep["unverifiable"] == 1 and rep["applied"] is False
    assert rep["patterns"] == {false_pid: 1}
    assert conn.execute("SELECT count(*) FROM pattern_events").fetchone()[0] == before
    assert patterns.get(conn, false_pid)["missed"] == 2
    conn.close()


def test_reaudit_apply_removes_false_evidence_and_is_idempotent(data_dir):
    conn = store.open_store(data_dir)
    false_pid, real_pid = _seed_013_evidence(conn)
    rep = learn.reaudit(conn, NOW, bulk_min=3, apply=True)
    assert rep["false"] == 1 and rep["applied"] is True
    p = patterns.get(conn, false_pid)
    assert p["missed"] == 1 and p["status"] == "candidate"              # below MIN_POSITIVE again
    assert p["confidence"] == patterns.confidence(p)
    assert patterns.get(conn, real_pid)["missed"] == 1                   # the genuine miss is kept
    again = learn.reaudit(conn, NOW, bulk_min=3, apply=True)
    assert again["false"] == 0 and patterns.get(conn, false_pid)["missed"] == 1
    conn.close()


def test_reaudit_leaves_evidence_older_than_snapshot_retention(data_dir):
    conn = store.open_store(data_dir)
    false_pid, _ = _seed_013_evidence(conn)
    rep = learn.reaudit(conn, NOW + timedelta(days=20), bulk_min=3, apply=True)
    assert rep["false"] == 0 and rep["unverifiable"] == 3
    assert patterns.get(conn, false_pid)["missed"] == 2
    conn.close()


def test_rubyctl_patterns_reaudit_is_dry_run_by_default(data_dir):
    conn = store.open_store(data_dir)
    false_pid, _ = _seed_013_evidence(conn)
    conn.close()
    env = {**os.environ, "RUBY_DATA": str(data_dir), "RUBY_NOW": NOW.isoformat()}
    cmd = [sys.executable, str(REPO / "rubyctl.py"), "patterns", "reaudit", "--data-dir", str(data_dir)]
    out = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=REPO, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "DRY RUN" in out.stdout and "false 1" in out.stdout
    conn = store.open_store(data_dir)
    assert patterns.get(conn, false_pid)["missed"] == 2
    conn.close()
    out = subprocess.run(cmd + ["--apply"], capture_output=True, text=True, env=env, cwd=REPO, timeout=60)
    assert out.returncode == 0 and "APPLIED" in out.stdout and "false 1" in out.stdout
    out = subprocess.run(cmd + ["--json"], capture_output=True, text=True, env=env, cwd=REPO, timeout=60)
    assert json.loads(out.stdout)["false"] == 0
