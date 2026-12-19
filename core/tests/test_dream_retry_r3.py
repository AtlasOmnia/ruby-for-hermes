"""R3 (review findings 2, 3, 6, 7, 8): the learn model call is retried hourly like connect,
without repeating learn's database work; prepare is recomputed after a successful retry; a retry attempt polls an
offline router briefly; dry-run and status show a pending retry / a night left waiting after its window.
Router I/O is faked; time is injected.
"""
from __future__ import annotations

import json
from datetime import timedelta

from judge_helpers import make_router, ready_script
from ruby import dream, patterns, rollup, store
from test_dream_retry import _fire, _offline
from test_dream import _connect_fixture, conn_, connect_doc, proposal, run_row, stage_rows
from test_patterns_learn import DAY, FIRE, NIGHT, _learn_counts, _offer, overdue_pattern


def _dream(data, now, bundle):
    r, t, clock = bundle
    return dream.run(now, router=r, calendar_fn=lambda n, d: [], clock=clock.monotonic, sleep=clock.sleep,
                     sessions_fn=lambda since, until: [])


def _events(conn):
    return conn.execute("SELECT count(*) FROM pattern_events").fetchone()[0]


def test_f2_learn_model_offline_is_retried_an_hour_later_model_part_only_no_duplicate_db_work(data_dir, monkeypatch):
    conn = store.open_store(data_dir)
    good = patterns.propose(conn, overdue_pattern(), origin="gym", now=DAY, status="active")
    _offer(conn, "todoist:1", DAY, pids=[good], label="useful")
    _offer(conn, "todoist:3", DAY + timedelta(hours=2), pids=[good])          # shown, no reaction
    conn.close()
    calls = []
    real = dream.learn.collect

    def spy(*a, **k):
        calls.append(bool(a[4].get("model_only")))
        return real(*a, **k)
    monkeypatch.setattr(dream.learn, "collect", spy)

    out = _dream(data_dir, FIRE, _offline())                                 # 01:00, model offline
    assert out["outcome"] == "waiting" and "learn=model:offline" in out["reason"], out
    conn = store.open_store(data_dir)
    row = conn.execute("SELECT status, reason FROM dream_stages WHERE night = ? AND stage = 'learn'", (NIGHT,)).fetchone()
    assert (row["status"], row["reason"]) == ("done", "model:offline")       # database work committed, model pending
    _, c1 = _learn_counts(conn)
    assert c1["evidence"] == {"useful": 1, "not_useful": 0, "ignored": 0, "missed": 0}
    assert c1["model"]["skipped"] == "offline" and c1["retry"]["attempts"] == 1
    g1, ev1 = dict(patterns.get(conn, good)), _events(conn)
    assert dream.plan(FIRE + timedelta(minutes=10), data_dir)["retry_pending"] == ["learn", "connect"]
    conn.close()

    assert _dream(data_dir, FIRE + timedelta(minutes=30), _offline())["outcome"] == "retry_later"
    new = dict(overdue_pattern(), need_type="deadline_risk", offer_shape="offer to plan the week's deadlines")
    back = make_router(ready_script({"patterns": [new]}))
    out = _dream(data_dir, FIRE + timedelta(hours=1), back)                  # 02:00, the model is back
    assert out["outcome"] == "done", out
    conn = store.open_store(data_dir)
    row = conn.execute("SELECT status, reason FROM dream_stages WHERE night = ? AND stage = 'learn'", (NIGHT,)).fetchone()
    assert (row["status"], row["reason"]) == ("done", None)
    _, c2 = _learn_counts(conn)
    assert c2["evidence"] == c1["evidence"] and c2["missed"] == c1["missed"]  # first run's counts kept
    assert c2["model"]["outcome"] == "ok" and c2["model"]["stored"] + c2["model"]["duplicates"] == 1
    assert c2["retry"]["attempts"] == 2
    g2 = dict(patterns.get(conn, good))
    assert (g2["useful"], g2["ignored"], g2["not_useful"]) == (g1["useful"], g1["ignored"], g1["not_useful"])
    assert _events(conn) == ev1                                               # no evidence written twice
    assert calls == [False, True]                                             # second call: model part only
    assert len([c for c in back[1].calls if c[0] == "POST"]) == 1
    prep = json.loads(conn.execute("SELECT counts FROM dream_stages WHERE night = ? AND stage = 'prepare'",
                                   (NIGHT,)).fetchone()[0])
    assert prep["recomputed"] == 1                                            # F3: also after a learn retry
    assert dream.plan(FIRE + timedelta(hours=1, minutes=10), data_dir)["retry_pending"] == []
    conn.close()


def test_f2_learn_with_nothing_to_ask_is_not_pending(data_dir):
    store.open_store(data_dir).close()
    _dream(data_dir, FIRE, _offline())
    conn = store.open_store(data_dir)
    row = conn.execute("SELECT status, reason, counts FROM dream_stages WHERE night = ? AND stage = 'learn'",
                       (NIGHT,)).fetchone()
    assert (row["status"], row["reason"]) == ("done", None)
    assert json.loads(row["counts"])["model"]["skipped"] == "no_inputs"
    conn.close()


def test_f8_a_retry_attempt_polls_an_offline_router_for_the_grace_plus_a_short_wait_only(data_dir):
    conn = conn_(data_dir)
    _connect_fixture(conn)
    off = _offline()
    clock = off[2]
    n0 = len(clock.sleeps)
    _fire(data_dir, 23, 30, off)
    first = sum(clock.sleeps[n0:])
    n1 = len(clock.sleeps)
    assert _fire(data_dir, 0, 30, off)["outcome"] == "waiting"
    retry = sum(clock.sleeps[n1:])
    assert retry <= 90 + dream.RETRY_MODEL_WAIT_S + 30, (first, retry)     # start-gate grace + one short re-poll
    assert first > retry                                                    # the first attempt is unchanged
    regate = json.loads(stage_rows(conn)["connect"]["counts"]).get("regate")
    assert regate is not None and regate["outcome"] == "offline"


def test_f7_dry_run_shows_the_pending_retry(data_dir):
    conn = conn_(data_dir)
    _connect_fixture(conn)
    _fire(data_dir, 23, 30, _offline())
    from conftest import et
    p = dream.plan(et(2026, 11, 24, 0, 10), data_dir)
    assert p["run_status"] == "waiting" and "connect" in p["pending"] and "connect" in p["retry_pending"]


def test_f6_a_night_left_waiting_after_its_window_reads_window_over(data_dir):
    from conftest import et
    conn = conn_(data_dir)
    _connect_fixture(conn)
    _fire(data_dir, 23, 30, _offline())                                    # then no fire gets through
    assert run_row(conn)["status"] == "waiting"
    inside = dream.status_rows(conn, now=et(2026, 11, 24, 2, 0), data=data_dir)[0]
    after = dream.status_rows(conn, now=et(2026, 11, 24, 12, 30), data=data_dir)[0]
    assert (inside["status"], inside["display"]) == ("waiting", "waiting")
    assert (after["status"], after["display"]) == ("waiting", "waiting (window over)")
    assert rollup.dream_summary(conn, et(2026, 11, 24, 12, 30))["last_run"]["display"] == "waiting (window over)"
    assert run_row(conn)["status"] == "waiting"                              # display only: nothing written
