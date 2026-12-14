"""G1: when the model is unavailable overnight, the dream keeps trying about once an hour until the window closes.

A model stage skipped with ``offline`` / ``model_missing`` / ``busy_timeout`` no longer ends the night: the run stays
``waiting``, a fire at least ``retry_interval_s`` (3600 s) after the previous attempt re-attempts only those stages, and
the window closing first gives ``partial`` with the reasons. Database stages that are done never re-run.
Router I/O is faked; time is injected.
"""
from __future__ import annotations

import json

from conftest import et
from judge_helpers import make_router, ready_script
from ruby import dream
from test_dream import NIGHT, _connect_fixture, conn_, connect_doc, counts, proposal, run, run_row, stage_rows

DB_STAGES = ("replay", "consolidate", "observe", "prepare")


def _offline():
    return make_router({"GET /models": [OSError("connect")]})


def _fire(data_dir, hh, mm, router_bundle):
    r, t, clock = router_bundle
    day = 23 if hh >= 12 else 24
    return run(data_dir, now=et(2026, 11, day, hh, mm), router=r, clock=clock.monotonic, sleep=clock.sleep)


def _spy_stages(monkeypatch):
    calls = []
    for name in dream.STAGES:
        real = getattr(dream, f"stage_{name}")

        def spy(*a, _real=real, _name=name, **k):
            calls.append(_name)
            return _real(*a, **k)
        monkeypatch.setattr(dream, f"stage_{name}", spy)
    return calls


def test_offline_at_2330_back_at_0130_connect_runs_at_the_first_fire_an_hour_on_and_nothing_repeats(
        data_dir, monkeypatch):
    conn = conn_(data_dir)
    f, c, _, _ = _connect_fixture(conn)
    calls = _spy_stages(monkeypatch)
    off = _offline()
    out = _fire(data_dir, 23, 30, off)
    assert out["outcome"] == "waiting" and out["reason"].startswith("retry:") and "connect=offline" in out["reason"]
    st = stage_rows(conn)
    assert st["connect"]["status"] == "skipped" and st["connect"]["reason"] == "offline"
    assert json.loads(st["connect"]["counts"])["retry"]["attempts"] == 1
    assert all(st[s]["status"] == "done" for s in DB_STAGES)
    db_rows = {s: dict(st[s]) for s in DB_STAGES}
    assert run_row(conn)["status"] == "waiting"

    before = (counts(conn, "dream_stages"), run_row(conn)["updated_at"], len(off[1].calls))
    assert _fire(data_dir, 0, 0, off)["outcome"] == "retry_later"            # 30 min later: skipped, writes nothing
    assert (counts(conn, "dream_stages"), run_row(conn)["updated_at"], len(off[1].calls)) == before

    assert _fire(data_dir, 0, 30, off)["outcome"] == "waiting"              # 60 min: a second (offline) attempt
    assert json.loads(stage_rows(conn)["connect"]["counts"])["retry"]["attempts"] == 2
    assert _fire(data_dir, 1, 0, off)["outcome"] == "retry_later"

    doc = connect_doc(proposal("Wednesday evening is free: a jazz outing for the book club would fit.",
                               [f"F{f}", f"C{c}", "V1"]))
    back = make_router(ready_script(doc))
    out = _fire(data_dir, 1, 30, back)                                     # the model is back
    assert out["outcome"] == "done"
    st = stage_rows(conn)
    assert st["connect"]["status"] == "done" and json.loads(st["connect"]["counts"])["retry"]["attempts"] == 3
    # R3 F3 (recorded pin edit): prepare is derived and is recomputed once after the successful retry, so the late
    # candidate gets a queue rank; every other done stage never re-ran
    assert {s: dict(st[s]) for s in DB_STAGES if s != "prepare"} == {s: r for s, r in db_rows.items() if s != "prepare"}
    assert [n for n in calls if n in DB_STAGES] == list(DB_STAGES) + ["prepare"]
    assert json.loads(st["prepare"]["counts"])["recomputed"] == 1
    late = conn.execute("SELECT q.rank FROM dream_queue q JOIN candidates c ON c.id = q.candidate_id "
                        "WHERE c.source = 'dream_connect'").fetchall()
    assert len(late) == 1 and late[0][0] >= 1
    assert len([c for c in back[1].calls if c[0] == "POST"]) == 1           # one model request
    assert conn.execute("SELECT count(*) FROM candidates WHERE source = 'dream_connect'").fetchone()[0] == 1
    assert run_row(conn)["status"] == "done"
    assert _fire(data_dir, 2, 30, back)["outcome"] == "already_done"


def test_offline_all_night_tries_about_once_an_hour_then_window_closed(data_dir):
    conn = conn_(data_dir)
    _connect_fixture(conn)
    off = _offline()
    outcomes = []
    for hh, mm in [(23, 30)] + [(h, m) for h in range(0, 7) for m in (0, 30)]:
        outcomes.append(((hh, mm), _fire(data_dir, hh, mm, off)["outcome"]))
    attempts = [t for t, o in outcomes if o == "waiting"]
    assert attempts == [(23, 30), (0, 30), (1, 30), (2, 30), (3, 30), (4, 30), (5, 30), (6, 30)]
    assert {o for t, o in outcomes if t not in attempts} == {"retry_later"}
    assert json.loads(stage_rows(conn)["connect"]["counts"])["retry"]["attempts"] == 8
    out = _fire(data_dir, 7, 0, off)                                       # the window is over
    assert out["outcome"] == "partial"
    row = run_row(conn)
    assert row["status"] == "partial" and row["reason"].startswith("window_closed:") and "connect=offline" in row["reason"]
    assert row["finished_at"] is not None
    assert _fire(data_dir, 7, 30, off)["outcome"] == "already_done"


def test_a_done_stage_never_reruns_and_non_model_reasons_stay_terminal(data_dir, monkeypatch):
    conn = conn_(data_dir)
    calls = _spy_stages(monkeypatch)
    out = _fire(data_dir, 23, 30, _offline())             # no inputs, but the offline gate decides first
    assert out["outcome"] == "waiting"
    out = _fire(data_dir, 0, 30, make_router(ready_script(connect_doc())))
    assert out["outcome"] == "done"
    st = stage_rows(conn)
    assert st["connect"]["status"] == "skipped" and st["connect"]["reason"] == "no_inputs"   # not a retry reason
    assert calls.count("replay") == calls.count("consolidate") == calls.count("prepare") == 1
    assert calls.count("connect") == 2


def test_retry_interval_is_a_config_key_with_bounds():
    assert dream.parse_config({})["retry_interval_s"] == 3600
    assert dream.parse_config({"retry_interval_s": 1800})["retry_interval_s"] == 1800
    for bad in (60, 100000):
        try:
            dream.parse_config({"retry_interval_s": bad})
        except dream.ConfigError:
            continue
        raise AssertionError(bad)
