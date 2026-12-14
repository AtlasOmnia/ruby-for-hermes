"""R4 (review notes 1 and 3): a learn retry that fails with an exception keeps the first run's
counts; a fire killed mid-run (run left 'running' past max_fire_s) still gets the hourly retry spacing.
Router I/O is faked; time is injected.
"""
from __future__ import annotations

import json
from datetime import timedelta

from judge_helpers import make_router, ready_script
from ruby import dream, patterns, store
from test_dream_retry import _offline
from test_dream_retry_r3 import _dream
from test_patterns_learn import DAY, FIRE, NIGHT, _learn_counts, _offer, overdue_pattern


def _seed(data_dir):
    conn = store.open_store(data_dir)
    good = patterns.propose(conn, overdue_pattern(), origin="gym", now=DAY, status="active")
    _offer(conn, "todoist:1", DAY, pids=[good], label="useful")
    conn.close()


def _learn(conn):
    return conn.execute("SELECT status, reason, counts FROM dream_stages WHERE night = ? AND stage = 'learn'",
                        (NIGHT,)).fetchone()


def test_note1_an_exception_in_a_learn_retry_keeps_the_first_runs_counts(data_dir, monkeypatch):
    _seed(data_dir)
    assert _dream(data_dir, FIRE, _offline())["outcome"] == "waiting"
    conn = store.open_store(data_dir)
    first = json.loads(_learn(conn)["counts"])
    assert first["evidence"]["useful"] == 1 and first["retry"]["attempts"] == 1
    conn.close()
    real = dream.learn.collect

    def boom(*a, **k):
        if a[4].get("model_only"):
            a[4]["prev_counts"]["evidence"] = "mutated by the stage"   # the kept counts are re-read from the row
            raise ValueError("retry bug")
        return real(*a, **k)
    monkeypatch.setattr(dream.learn, "collect", boom)
    _dream(data_dir, FIRE + timedelta(hours=1), make_router(ready_script({"patterns": []})))
    conn = store.open_store(data_dir)
    row = _learn(conn)
    assert (row["status"], row["reason"]) == ("failed", "error:ValueError")
    assert json.loads(row["counts"]) == first                                 # R3: counts were empty here
    conn.close()


def test_note1_a_first_run_exception_still_records_no_counts(data_dir, monkeypatch):
    _seed(data_dir)

    def boom(*a, **k):
        raise ValueError("first-run bug")
    monkeypatch.setattr(dream.learn, "collect", boom)
    _dream(data_dir, FIRE, _offline())
    conn = store.open_store(data_dir)
    row = _learn(conn)
    assert (row["status"], row["reason"], row["counts"]) == ("failed", "error:ValueError", None)
    conn.close()


def _kill_after_first_fire(data_dir, minutes):
    """A fire killed mid-run leaves the run 'running' (updated at its start) and the learn retry still pending."""
    conn = store.open_store(data_dir)
    conn.execute("UPDATE dream_runs SET status = 'running', updated_at = ? WHERE night = ?",
                 (store.iso(FIRE + timedelta(minutes=minutes)), NIGHT))
    conn.commit()
    conn.close()


def test_note3_a_killed_fire_older_than_max_fire_s_keeps_the_hourly_spacing(data_dir):
    _seed(data_dir)
    assert _dream(data_dir, FIRE, _offline())["outcome"] == "waiting"
    _kill_after_first_fire(data_dir, 5)
    max_fire = dream.DEFAULTS["max_fire_s"]
    later = FIRE + timedelta(minutes=5, seconds=max_fire + 60)               # past max_fire_s, under the hour
    assert (later - FIRE).total_seconds() < 3600 - dream.RETRY_JITTER_S
    out = _dream(data_dir, later, _offline())
    assert out["outcome"] == "retry_later", out                              # R3: retried here
    conn = store.open_store(data_dir)
    assert json.loads(_learn(conn)["counts"])["retry"]["attempts"] == 1       # no attempt made
    conn.close()
    out = _dream(data_dir, FIRE + timedelta(hours=1), make_router(ready_script({"patterns": []})))
    assert out["outcome"] == "done", out                                      # an hour after the last attempt: retried


def test_note3_a_recent_running_fire_is_not_treated_as_dead(data_dir):
    _seed(data_dir)
    _dream(data_dir, FIRE, _offline())
    conn = store.open_store(data_dir)
    row = conn.execute("SELECT * FROM dream_runs WHERE night = ?", (NIGHT,)).fetchone()
    conn.close()
    cfg = {"max_fire_s": 3000}
    fresh = dict(row, status="running", updated_at=store.iso(FIRE))
    assert dream._fire_dead(fresh, FIRE + timedelta(seconds=2999), cfg) is False
    assert dream._fire_dead(fresh, FIRE + timedelta(seconds=3001), cfg) is True
    assert dream._fire_dead(dict(fresh, status="waiting"), FIRE + timedelta(hours=2), cfg) is False
