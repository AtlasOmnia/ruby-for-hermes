"""S12 overnight dream cycle (``ruby/dream.py``): window + GPU-lease/router gating, zero sends, consolidate rules,
connect through the validator, WORK isolation, prepare queue, generic external stages, resume after crash.

Every record here is invented; router I/O goes through ``FakeTransport``; time is injected (``now`` + ``FakeClock``).
"""
from __future__ import annotations

import json
import ntpath
import os
import posixpath
import sqlite3
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import REPO, et
from judge_helpers import MODEL, cal, make_router, ready_script
from router_helpers import FakeClock, completion_doc, models_doc, slots_doc
from ruby import dream, judge_tick, learned, rollup, store

NIGHT = "2026-11-23"                 # Monday; the window opens 23:30 that evening
DAY = et(2026, 11, 23, 10, 0)        # during the day being reviewed
FIRE = et(2026, 11, 24, 0, 30)       # a cron fire inside the window
TOMORROW = "2026-11-24"


# ---------- helpers ----------

def conn_(data_dir):
    return store.open_store(data_dir)


def fact(conn, text, *, category="preference", topic=None, lane="personal", at=DAY, conf=0.6, ref="memory:p:M#1"):
    status, fid = learned.upsert_inferred(conn, fact=text, category=category, topic=topic, source="memory",
                                          evidence_ref=ref, lane=lane, now=at, confidence=conf)
    assert status in ("inserted", "merged"), status
    return fid


_N = [0]


def cand(conn, text, *, lane="personal", kind="follow_up", source="session_scan", due=None, at=DAY, local_only=0,
         expires=None, payload=None, confidence=0.7):
    _N[0] += 1
    cur = conn.execute(
        "INSERT INTO candidates(item_ref, lane, source, status, kind, text, due, created_at, expires_at, local_only, "
        "confidence, payload) VALUES (?,?,?,'open',?,?,?,?,?,?,?,?)",
        (f"scan:test:{_N[0]}", lane, source, kind, text, due, store.iso(at),
         store.iso(expires) if expires else None, local_only, confidence, json.dumps(payload) if payload else None))
    return cur.lastrowid


def counts(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def stage_rows(conn, night=NIGHT):
    return {r["stage"]: dict(r) for r in conn.execute("SELECT * FROM dream_stages WHERE night = ?", (night,))}


def run_row(conn, night=NIGHT):
    r = conn.execute("SELECT * FROM dream_runs WHERE night = ?", (night,)).fetchone()
    return dict(r) if r else None


def write_cfg(data_dir, doc):
    (data_dir / "dream.json").write_text(json.dumps({"schema": "ruby-dream/v1", **doc}))


def busy_script():
    return {"GET /models": [(200, models_doc([(MODEL, "loaded")]))], "GET /slots": [(200, slots_doc([True]))]}


def other_model_script(then_ready_after: int | None = None, completion=None):
    other = (200, models_doc([(MODEL, "unloaded"), ("other/big-model", "loaded")]))
    ready = (200, models_doc([(MODEL, "loaded")]))
    seq = [other] if then_ready_after is None else [other] * then_ready_after + [ready]
    s = {"GET /models": seq, "GET /slots": [(200, slots_doc([False]))]}
    if completion is not None:
        s["POST /v1/chat/completions"] = [(200, completion_doc(completion, model=MODEL))]
    return s


def posts(transport):
    return [c for c in transport.calls if c[0] == "POST"]


def connect_doc(*cands):
    return {"candidates": list(cands)}


def proposal(text, refs, kind="plan", due=None, confidence=0.8):
    return {"text": text, "refs": refs, "kind": kind, "due": due, "confidence": confidence}


def no_calendar(now, days):
    return []


def run(data_dir, now=FIRE, **kw):
    # Safety net: a run must never resolve a real data dir (e.g. after a monkeypatch.undo() dropped RUBY_DATA).
    assert __import__("os").environ.get("RUBY_DATA") == str(data_dir)
    kw.setdefault("calendar_fn", no_calendar)
    kw.setdefault("clock", FakeClock().monotonic)
    kw.setdefault("sleep", lambda s: None)
    return dream.run(now, **kw)


# ---------- config + zero setup ----------

def test_defaults_without_dream_json(data_dir):
    cfg = dream.load_config(data_dir)
    assert cfg["enabled"] is True and cfg["window"] == {"start": "23:30", "end": "07:00"}
    assert cfg["external_stages"] == []
    assert set(cfg["stages"]) == set(dream.STAGES) == {"replay", "consolidate", "observe", "learn", "connect",
                                                       "prepare"}
    assert cfg["stages"]["connect"]["tokens"] > 0 and cfg["stages"]["connect"]["time_s"] > 0


def test_zero_setup_run_completes_without_any_config(data_dir):
    out = run(data_dir)
    assert out["outcome"] == "done" and out["night"] == NIGHT
    conn = conn_(data_dir)
    st = stage_rows(conn)
    assert st["replay"]["status"] == "done" and st["consolidate"]["status"] == "done"
    assert st["prepare"]["status"] == "done"
    assert st["connect"]["status"] == "skipped" and st["connect"]["reason"] == "no_router"
    assert run_row(conn)["status"] == "done"
    assert (data_dir / "metrics" / "daily.json").exists()


@pytest.mark.parametrize("doc,needle", [
    ({"window": {"start": "20:00", "end": "07:00"}}, "window"),
    ({"window": {"start": "23:30", "end": "10:00"}}, "window"),
    ({"window": {"start": "23:61", "end": "07:00"}}, "window"),
    ({"bogus": 1}, "unknown"),
    ({"external_stages": [{"name": "deep", "command": "python x.py", "timeout_s": 60}]}, "command"),
    ({"external_stages": [{"name": "deep", "command": ["relative/bin"], "timeout_s": 60}]}, "absolute"),
    ({"external_stages": [{"name": "deep", "command": [r"\Windows\cmd.exe"], "timeout_s": 60}]}, "absolute"),
    ({"external_stages": [{"name": "deep", "command": ["C:cmd.exe"], "timeout_s": 60}]}, "absolute"),
    ({"external_stages": [{"name": "deep", "command": [sys.executable], "timeout_s": 60, "max_runs_per_night": 2}]},
     "max_runs_per_night"),
    ({"external_stages": [{"name": "Bad Name", "command": [sys.executable], "timeout_s": 60}]}, "name"),
    ({"external_stages": [{"name": "a", "command": [sys.executable], "timeout_s": 60},
                          {"name": "a", "command": [sys.executable], "timeout_s": 60}]}, "duplicate"),
    ({"external_stages": [{"name": "a", "command": [sys.executable], "timeout_s": 0}]}, "timeout_s"),
    ({"stages": {"connect": {"tokens": -1}}}, "tokens"),
])
def test_config_validation(data_dir, doc, needle):
    with pytest.raises(dream.ConfigError, match=needle):
        dream.parse_config({"schema": "ruby-dream/v1", **doc})


def test_external_stage_example_parses(data_dir):
    cfg = dream.parse_config({"schema": "ruby-dream/v1", "external_stages": [
        {"name": "deep-pass", "command": [sys.executable, "-c", "pass"], "timeout_s": 600}]})
    assert cfg["external_stages"] == [{"name": "deep-pass", "command": [sys.executable, "-c", "pass"], "timeout_s": 600,
                                       "max_runs_per_night": 1}]


def test_invalid_config_records_skip_and_does_nothing_else(data_dir):
    (data_dir / "dream.json").write_text("{not json")
    out = run(data_dir)
    assert out["outcome"] == "config_invalid"
    conn = conn_(data_dir)
    assert run_row(conn)["status"] == "skipped" and run_row(conn)["reason"] == "config_invalid"
    assert counts(conn, "dream_stages") == 0


# ---------- window ----------

@pytest.mark.parametrize("hh,mm,night,phase", [
    (23, 29, None, "before"), (23, 30, "2026-11-23", "in"), (0, 30, "2026-11-23", "in"), (6, 59, "2026-11-23", "in"),
    (7, 0, "2026-11-23", "after"), (8, 30, "2026-11-23", "after"), (22, 0, None, "before")])
def test_night_and_phase(hh, mm, night, phase):
    cfg = dream.parse_config({})
    d = 23 if hh >= 12 else 24
    got_night, got_phase = dream.night_of(et(2026, 11, d, hh, mm), cfg)
    assert got_phase == phase and (got_night == night or phase == "before")


def test_outside_window_is_noop_and_creates_nothing(data_dir):
    out = run(data_dir, now=et(2026, 11, 23, 22, 30))
    assert out["outcome"] == "not_in_window"
    assert not (data_dir / "ruby.db").exists()


def test_morning_after_unfinished_night_records_skipped_window_closed(data_dir):
    r, t, clock = make_router(busy_script())
    out = run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    assert out["outcome"] == "waiting"
    out = run(data_dir, now=et(2026, 11, 24, 7, 30), router=r, clock=clock.monotonic, sleep=clock.sleep)
    assert out["outcome"] == "skipped"
    row = run_row(conn_(data_dir))
    assert row["status"] == "skipped" and row["reason"] == "window_closed"
    assert counts(conn_(data_dir), "dream_stages") == 0
    assert run(data_dir, now=et(2026, 11, 24, 8, 0))["outcome"] == "already_done"


# ---------- GPU lease / router gating ----------

def test_gpu_lease_held_waits_bounded_then_gives_up(data_dir):
    write_cfg(data_dir, {"start_wait_s": 600})
    clock = FakeClock()
    r, t, _ = make_router(ready_script(connect_doc()), clock=clock, gpu_lease=lambda: True)
    out = run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    assert out["outcome"] == "waiting"
    assert 0 < sum(clock.sleeps) <= 600
    assert not posts(t)
    conn = conn_(data_dir)
    row = run_row(conn)
    assert row["status"] == "waiting" and row["reason"] == "gpu_lease" and row["attempts"] == 1
    assert counts(conn, "dream_stages") == 0


def test_gpu_lease_file_without_router_waits(data_dir):
    write_cfg(data_dir, {"start_wait_s": 120})
    (data_dir / "GPU_LEASE").write_text("held")
    clock = FakeClock()
    out = run(data_dir, clock=clock.monotonic, sleep=clock.sleep)
    assert out["outcome"] == "waiting" and run_row(conn_(data_dir))["reason"] == "gpu_lease"
    assert 0 < sum(clock.sleeps) <= 120
    (data_dir / "GPU_LEASE").unlink()
    assert run(data_dir, now=FIRE + timedelta(minutes=30), clock=clock.monotonic, sleep=clock.sleep)["outcome"] \
        == "done"


def test_busy_router_waits_then_runs_when_idle(data_dir):
    clock = FakeClock()
    r, t, _ = make_router(other_model_script(then_ready_after=3, completion=connect_doc()), clock=clock)
    conn = conn_(data_dir)
    fact(conn, "Enjoys live jazz on weeknights", topic="music")
    cand(conn, "Reply to the book club about the next meeting")
    out = run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    assert out["outcome"] == "done"
    assert sum(clock.sleeps) > 0
    assert len(posts(t)) == 1  # one connect pass
    assert all(c[1].split("?")[0].endswith(("/models", "/slots", "/v1/chat/completions")) for c in t.calls)


def test_never_forces_a_model_swap(data_dir):
    write_cfg(data_dir, {"start_wait_s": 900})
    clock = FakeClock()
    r, t, _ = make_router(other_model_script(), clock=clock)
    out = run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    assert out["outcome"] == "waiting" and run_row(conn_(data_dir))["reason"] == "other_model"
    assert not posts(t), "no request (and so no load) while another model is loaded"
    assert {c[0] for c in t.calls} == {"GET"}


def test_wait_capped_at_window_end_then_skipped(data_dir):
    write_cfg(data_dir, {"start_wait_s": 1500})
    clock = FakeClock()
    r, t, _ = make_router(busy_script(), clock=clock)
    out = run(data_dir, now=et(2026, 11, 24, 6, 50), router=r, clock=clock.monotonic, sleep=clock.sleep)
    assert out["outcome"] == "skipped"
    assert sum(clock.sleeps) <= 600
    row = run_row(conn_(data_dir))
    assert row["status"] == "skipped" and row["reason"] == "window_closed"


def test_router_offline_still_runs_db_stages(data_dir):
    r, t, clock = make_router({"GET /models": [OSError("connect")]})
    out = run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    # recorded pin edit (G1): an offline model stage no longer ends the night; the run waits for an hourly retry
    assert out["outcome"] == "waiting" and out["reason"] == "retry:connect=offline"
    st = stage_rows(conn_(data_dir))
    assert st["connect"]["status"] == "skipped" and st["connect"]["reason"] == "offline"
    assert st["replay"]["status"] == st["consolidate"]["status"] == st["prepare"]["status"] == "done"


# ---------- once per night, HOLD, lease ----------

def test_one_run_per_night(data_dir):
    r, t, clock = make_router(ready_script(connect_doc()))
    conn = conn_(data_dir)
    fact(conn, "Prefers morning runs", topic="exercise")
    cand(conn, "Pick up the dry cleaning")
    assert run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)["outcome"] == "done"
    n_stages, n_calls = counts(conn, "dream_stages"), len(t.calls)
    out = run(data_dir, now=FIRE + timedelta(hours=2), router=r, clock=clock.monotonic, sleep=clock.sleep)
    assert out["outcome"] == "already_done"
    assert counts(conn, "dream_stages") == n_stages and len(t.calls) == n_calls
    assert counts(conn, "dream_runs") == 1


def test_hold_at_start_writes_nothing(data_dir):
    (data_dir / "HOLD").write_text("x")
    out = run(data_dir)
    assert out["outcome"] == "held"
    assert not (data_dir / "ruby.db").exists()


def test_hold_mid_run_stops_then_resumes(data_dir, monkeypatch):
    real = dream.stage_consolidate

    def consolidate_then_hold(*a, **k):
        out = real(*a, **k)
        (data_dir / "HOLD").write_text("x")
        return out

    monkeypatch.setattr(dream, "stage_consolidate", consolidate_then_hold)
    out = run(data_dir)
    assert out["outcome"] == "held"
    conn = conn_(data_dir)
    st = stage_rows(conn)
    assert set(st) == {"replay", "consolidate"} and run_row(conn)["status"] == "held"
    monkeypatch.setattr(dream, "stage_consolidate", real)
    assert run(data_dir, now=FIRE + timedelta(minutes=30))["outcome"] == "held"  # still on HOLD: nothing
    (data_dir / "HOLD").unlink()
    assert run(data_dir, now=FIRE + timedelta(minutes=60))["outcome"] == "done"
    st = stage_rows(conn)
    assert st["connect"]["status"] == "skipped" and st["prepare"]["status"] == "done"


def test_single_flight_lease(data_dir):
    conn = conn_(data_dir)
    assert store.acquire_lease(conn, dream.LEASE_NAME, "other:1", 3600, FIRE)
    assert run(data_dir)["outcome"] == "in_flight"
    assert counts(conn, "dream_stages") == 0


# ---------- zero sends ----------

def test_zero_sends_overnight(data_dir, monkeypatch):
    from ruby import asks, digest, sender

    def boom(*a, **k):
        raise AssertionError("no sends overnight")

    for mod, name in ((sender, "urllib_transport"), (sender, "deliver_offer"), (asks, "ask"), (asks, "maybe_ask"),
                      (digest, "run")):
        monkeypatch.setattr(mod, name, boom)
    conn = conn_(data_dir)
    fact(conn, "Likes trying new taco places", topic="food")
    cand(conn, "Book a table for Friday dinner")
    before = {t: counts(conn, t) for t in ("offers", "deliveries", "asks", "digest_items", "questions")}
    r, t, clock = make_router(ready_script(connect_doc(proposal(
        "Friday is free: a good evening to try a new taco place.", ["F1", "C1"]))))
    out = run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    assert out["outcome"] == "done"
    assert {t: counts(conn, t) for t in before} == before
    assert counts(conn, "candidates") == 2  # the connect candidate is stored, not sent


def test_dream_module_has_no_delivery_imports():
    import ast
    src = (REPO / "ruby" / "dream.py").read_text()
    names = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[-1] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names |= {a.name for a in node.names} | {str(node.module or "").split(".")[-1]}
    assert not names & {"sender", "asks", "digest", "digest_tick", "questions", "urllib", "request", "http"}
    assert "sendMessage" not in src


# ---------- consolidate ----------

def _answer(conn, text, *, category="preference", topic=None, lane="personal", at=DAY - timedelta(days=3)):
    return learned.add_answer(conn, fact=text, category=category, topic=topic, now=at, lane=lane)


def _snapshot(conn, ids):
    return [dict(conn.execute("SELECT * FROM learned_facts WHERE id = ?", (i,)).fetchone()) for i in ids]


def test_answers_are_never_changed_or_deleted(data_dir):
    conn = conn_(data_dir)
    a1 = _answer(conn, "Wants leave-by reminders for site visits", category="routine", topic="leave-by")
    a2 = _answer(conn, "Takes coffee black", topic="coffee", at=DAY - timedelta(days=90))  # old: would "decay"
    dup = fact(conn, "Wants leave by reminders for site visits!", category="routine", topic="site visit reminders")
    before = _snapshot(conn, [a1, a2])
    out = dream.stage_consolidate(conn, NIGHT, dream.parse_config({}), FIRE)
    assert _snapshot(conn, [a1, a2]) == before
    assert learned.get(conn, dup)["superseded_by"] == a1  # merged INTO the answer; the answer row is untouched
    assert out["answers_untouched"] == 2


def test_merge_near_duplicates(data_dir):
    conn = conn_(data_dir)
    k = fact(conn, "Enjoys hiking on weekend mornings", topic="hiking", conf=0.7, ref="memory:p:M#1")
    d = fact(conn, "Enjoys hiking on weekend mornings.", topic="weekend hikes", conf=0.5, ref="memory:p:M#2")
    other = fact(conn, "Allergic to shellfish", category="health", topic="allergy")
    out = dream.stage_consolidate(conn, NIGHT, dream.parse_config({}), FIRE)
    assert out["merged"] == 1
    keeper, loser = learned.get(conn, k), learned.get(conn, d)
    assert loser["superseded_by"] == k and keeper["superseded_by"] is None
    assert keeper["evidence_count"] == 2 and keeper["confidence"] >= 0.7
    assert set(json.loads(keeper["evidence_ref"])) == {"memory:p:M#1", "memory:p:M#2"}
    assert learned.get(conn, other)["superseded_by"] is None
    assert [r["id"] for r in learned.active_facts(conn)].count(d) == 0


def test_strengthen_facts_reseen_today(data_dir):
    conn = conn_(data_dir)
    old = DAY - timedelta(days=10)
    f = fact(conn, "Walks the dog after dinner", category="routine", topic="dog walk", at=old, conf=0.6)
    fact(conn, "Walks the dog after dinner", category="routine", topic="dog walk", at=DAY, conf=0.6,
         ref="memory:p:M#9")  # re-seen today -> merged by upsert
    new = fact(conn, "Reads before bed", category="routine", topic="reading", at=DAY, conf=0.6)
    out = dream.stage_consolidate(conn, NIGHT, dream.parse_config({}), FIRE)
    assert out["strengthened"] == 1
    assert learned.get(conn, f)["confidence"] == pytest.approx(0.65)
    assert learned.get(conn, new)["confidence"] == pytest.approx(0.6)  # new today, not "re-seen"


def test_decay_unseen_facts_then_retire(data_dir):
    conn = conn_(data_dir)
    stale = fact(conn, "Plays tennis on Tuesdays", category="routine", topic="tennis", at=DAY - timedelta(days=45),
                 conf=0.5)
    weak = fact(conn, "Collects stamps", category="preference", topic="stamps", at=DAY - timedelta(days=60),
                conf=0.25)
    fresh = fact(conn, "Drinks green tea", topic="tea", at=DAY - timedelta(days=5), conf=0.5)
    out = dream.stage_consolidate(conn, NIGHT, dream.parse_config({}), FIRE)
    assert out["decayed"] == 2 and out["retired"]["decayed"] == 1
    assert learned.get(conn, stale)["confidence"] == pytest.approx(0.4)
    assert learned.get(conn, weak)["retired_reason"] == "decayed" and learned.get(conn, weak)["retired_at"]
    assert learned.get(conn, fresh)["confidence"] == pytest.approx(0.5)
    assert weak not in [r["id"] for r in learned.active_facts(conn)]
    # A decayed fact seen again is learned afresh; nothing is resurrected silently.
    st, nid = learned.upsert_inferred(conn, fact="Collects stamps", category="preference", topic="stamps",
                                      source="memory", evidence_ref="memory:p:M#3", lane="personal", now=FIRE,
                                      confidence=0.6)
    assert st == "inserted" and nid != weak


def test_contradicted_by_answer_retired(data_dir):
    conn = conn_(data_dir)
    inferred = fact(conn, "Prefers texts over calls", category="preference", topic="contact method")
    _answer(conn, "Prefers phone calls for anything urgent", category="routine", topic="Contact method")
    out = dream.stage_consolidate(conn, NIGHT, dream.parse_config({}), FIRE)
    assert out["retired"]["contradicted"] == 1
    assert learned.get(conn, inferred)["retired_reason"] == "contradicted"
    st, _ = learned.upsert_inferred(conn, fact="Prefers texts over calls", category="preference",
                                    topic="contact method", source="session", evidence_ref="session:x", lane="personal",
                                    now=FIRE, confidence=0.9)
    assert st == "suppressed_retired"


def _dream_offer(conn, fact_ids, label, *, via="feedback", n=[0]):
    n[0] += 1
    cid = cand(conn, f"Connected idea {n[0]}", source="dream_connect", payload={"fact_ids": fact_ids, "refs": []})
    oid = store.create_offer(conn, tag=f"H{n[0]}", lane="personal", item_ref=f"dream:{n[0]}", text="x", now=DAY,
                             candidate_id=cid, shadow=via == "digest")
    if via == "feedback":
        store.set_feedback(conn, oid, label, DAY)
    else:
        conn.execute("INSERT INTO digest_items(local_date, kind, offer_id, text, state, label, labelled_at, created_at, "
                     "updated_at) VALUES (?,?,?,?,?,?,?,?,?)", (NIGHT, "offer", oid, "x", "confirmed", label,
                                                                store.iso(DAY), store.iso(DAY), store.iso(DAY)))
    return oid


def test_repeated_thumbs_down_retires_fact(data_dir):
    conn = conn_(data_dir)
    bad = fact(conn, "Likes surprise plans", topic="surprises")
    once = fact(conn, "Likes board games", topic="board games")
    _dream_offer(conn, [bad], "not_useful")
    _dream_offer(conn, [bad, once], "not_useful", via="digest")
    out = dream.stage_consolidate(conn, NIGHT, dream.parse_config({}), FIRE)
    assert out["retired"]["thumbs_down"] == 1
    assert learned.get(conn, bad)["retired_reason"] == "thumbs_down"
    assert learned.get(conn, once)["retired_at"] is None


def test_thumbs_down_never_retires_an_answer(data_dir):
    conn = conn_(data_dir)
    a = _answer(conn, "Likes surprise plans", topic="surprises")
    before = _snapshot(conn, [a])
    _dream_offer(conn, [a], "not_useful")
    _dream_offer(conn, [a], "not_useful")
    dream.stage_consolidate(conn, NIGHT, dream.parse_config({}), FIRE)
    assert _snapshot(conn, [a]) == before


def test_secret_fact_retired(data_dir):
    conn = conn_(data_dir)
    # Pre-S9 row inserted directly (the gate now refuses such facts at write time).
    tok = "sk-" + "Ab3" * 8 + "Z9q"
    cur = conn.execute("INSERT INTO learned_facts(fact, category, source, learned_at, confidence, inferred, topic, "
                       "fact_key, lane, local_only, updated_at, evidence_count, last_seen_at) VALUES "
                       "(?, 'other', 'memory', ?, 0.5, 1, 'key', 'k1', 'personal', 0, ?, 1, ?)",
                       (f"Uses key {tok}", store.iso(DAY), store.iso(DAY), store.iso(DAY)))
    out = dream.stage_consolidate(conn, NIGHT, dream.parse_config({}), FIRE)
    assert out["retired"]["secret"] == 1
    assert learned.get(conn, cur.lastrowid)["retired_reason"] == "secret"


def test_work_facts_stay_in_work_lane(data_dir):
    conn = conn_(data_dir)
    u = fact(conn, "Weekly safety walk on Thursdays", category="work", topic="safety walk", lane="work")
    p = fact(conn, "Weekly safety walk on Thursdays.", category="work", topic="walk", lane="personal")
    dream.stage_consolidate(conn, NIGHT, dream.parse_config({}), FIRE)
    ur, pr = learned.get(conn, u), learned.get(conn, p)
    assert ur["lane"] == "work" and ur["local_only"] == 1 and ur["superseded_by"] is None
    assert pr["lane"] == "personal" and pr["superseded_by"] is None  # never merged across lanes


# ---------- connect ----------

def _connect_fixture(conn):
    f = fact(conn, "Enjoys live jazz on weeknights", topic="music")
    c = cand(conn, "Book club asked about a jazz outing", kind="follow_up")
    u_f = fact(conn, "Zephyrine audit binder kept in room nine", category="work", topic="binder", lane="work")
    u_c = cand(conn, "Zephyrine audit corrective plan due", lane="work", local_only=1)
    return f, c, u_f, u_c


def _calendar(now, days):
    return [cal("e1", "2026-11-24T18:00:00-05:00", title="Gym class", end="2026-11-24T19:00:00-05:00"),
            cal("e2", "2026-11-25T09:00:00-05:00", lane="work", title="Zephyrine audit walkthrough",
                end="2026-11-25T11:00:00-05:00")]


def test_connect_candidates_pass_validator_and_are_stored_not_sent(data_dir):
    conn = conn_(data_dir)
    f, c, _, _ = _connect_fixture(conn)
    doc = connect_doc(
        proposal("Wednesday evening is free: a jazz outing for the book club would fit.", [f"F{f}", f"C{c}", "V1"]),
        proposal("Jazz again soon.", [f"F{f}"]),                                         # single source -> rejected
        proposal("Meet the book club at 123 Main Street for jazz.", [f"F{f}", f"C{c}"]),  # street address
        proposal("I booked the jazz club for you.", [f"F{f}", f"C{c}"]),                  # completed-action claim
    )
    r, t, clock = make_router(ready_script(doc))
    out = run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep, calendar_fn=_calendar)
    assert out["outcome"] == "done"
    st = stage_rows(conn)["connect"]
    assert st["status"] == "done"
    cnt = json.loads(st["counts"])
    assert cnt["proposed"] == 4 and cnt["stored"] == 1
    assert cnt["rejected"] == {"single_source": 1, "street_address": 1, "completed_action_claim": 1}
    rows = conn.execute("SELECT * FROM candidates WHERE source = 'dream_connect'").fetchall()
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "open" and row["lane"] == "personal" and row["local_only"] == 0
    assert row["text"].startswith("Wednesday evening is free")
    payload = json.loads(row["payload"])
    assert payload["fact_ids"] == [f] and payload["night"] == NIGHT
    assert row["expires_at"] and row["not_before"]
    assert counts(conn, "offers") == 0
    assert st["tokens"] and st["tokens"] > 0


def test_connect_work_inputs_never_reach_the_prompt(data_dir):
    conn = conn_(data_dir)
    f, c, u_f, u_c = _connect_fixture(conn)
    doc = connect_doc(
        # 2026-12-04 (an explicit design decision): a WORK word no longer rejects a connect proposal
        proposal("A Zephyrine audit is coming, then jazz.", [f"F{f}", f"C{c}"]),
        proposal("Jazz with the book club after the walkthrough.", [f"F{f}", f"C{u_c}"]),  # unrendered ref
    )
    r, t, clock = make_router(ready_script(doc))
    run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep, calendar_fn=_calendar)
    body = json.dumps(posts(t)[0][2])
    assert "Zephyrine" not in body and "binder" not in body and "corrective" not in body
    assert f"F{u_f}" not in body and f"C{u_c}" not in body
    cnt = json.loads(stage_rows(conn)["connect"]["counts"])
    assert cnt["stored"] == 1
    assert cnt["rejected"] == {"unknown_ref": 1}
    assert cnt["inputs"]["work_excluded"] >= 3


@pytest.mark.parametrize("hidden", [{"lane": "work"}, {"local_only": True}], ids=["work", "local_only"])
def test_connect_free_evenings_never_show_when_a_hidden_event_is(data_dir, hidden):
    """A WORK or local-only event is left out of the connect prompt, and so is its timing: free evenings are neither
    derived around it (the missing evening would show where it is) nor from the shown events alone (that would call
    a taken evening free). While a hidden event falls in an evening, the prompt is the same whichever evening it is
    on and lists no free evening."""
    conn = conn_(data_dir)
    _connect_fixture(conn)
    cfg = dream.parse_config({})

    def calendar(day):
        hidden_event = cal("h1", f"2026-11-{day}T19:00:00-05:00", title="Zephyrine late review",
                           end=f"2026-11-{day}T20:00:00-05:00", **hidden)
        return lambda now, days: [cal("e1", "2026-11-24T18:00:00-05:00", title="Gym class",
                                      end="2026-11-24T19:00:00-05:00"), hidden_event]

    first, second = (dream._connect_inputs(conn, NIGHT, cfg, FIRE, calendar(day)) for day in (25, 26))
    assert dream._render(first, NIGHT) == dream._render(second, NIGHT)
    assert first["free_evenings"] == [] and first["evenings_withheld"] == 1
    assert "Zephyrine" not in json.dumps(dream._render(first, NIGHT))
    # A hidden event outside the evenings says nothing about them: evenings are still offered (Gym takes the 24th).
    daytime = dream._connect_inputs(conn, NIGHT, cfg, FIRE, _calendar)
    assert [v["date"] for v in daytime["free_evenings"]] == [f"2026-11-{d}" for d in range(25, 31)]
    assert daytime["evenings_withheld"] == 0


def test_connect_uses_local_router_only(data_dir):
    (data_dir / "router.json").write_text(json.dumps({"model": MODEL, "base_url": "https://api.example.com"}))
    conn = conn_(data_dir)
    _connect_fixture(conn)
    out = run(data_dir)
    assert out["outcome"] == "done"
    st = stage_rows(conn)["connect"]
    assert st["status"] == "skipped" and st["reason"] == "router_config"


def test_connect_skips_without_inputs_and_makes_no_call(data_dir):
    r, t, clock = make_router(ready_script(connect_doc()))
    run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    st = stage_rows(conn_(data_dir))["connect"]
    assert st["status"] == "skipped" and st["reason"] == "no_inputs" and not posts(t)


def test_connect_token_budget_caps_input(data_dir):
    write_cfg(data_dir, {"stages": {"connect": {"tokens": 1500}}})
    conn = conn_(data_dir)
    for i in range(40):
        cand(conn, f"Open loop number {i} about the garden shed paint colours and the neighbour's ladder")
    fact(conn, "Gardens on Saturdays", topic="garden")
    r, t, clock = make_router(ready_script(connect_doc()))
    run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    user = [m for m in posts(t)[0][2]["messages"] if m["role"] == "user"][0]["content"]
    assert len(user) <= dream.input_char_budget(1500, r.cfg["max_tokens"])
    cnt = json.loads(stage_rows(conn)["connect"]["counts"])
    assert cnt["inputs"]["dropped_budget"] > 0


def test_connect_invalid_model_output_fails_stage_only(data_dir):
    conn = conn_(data_dir)
    _connect_fixture(conn)
    r, t, clock = make_router(ready_script({"nope": 1}))
    out = run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    st = stage_rows(conn)
    assert st["connect"]["status"] == "failed" and st["connect"]["reason"] == "invalid_output"
    assert st["prepare"]["status"] == "done" and out["outcome"] == "partial"


# ---------- prepare + morning tick ----------

def test_prepare_ranks_tomorrow_and_tick_orders_by_queue(data_dir):
    conn = conn_(data_dir)
    low = cand(conn, "Someday: sort the photo albums", due=None, confidence=0.3)
    due = cand(conn, "Return the library books", due="2026-11-24", confidence=0.6)
    work = cand(conn, "WORK pointer", lane="work", local_only=1, due="2026-11-24")
    gone = cand(conn, "Expired thing", expires=DAY)
    dc = cand(conn, "Free Wednesday evening fits the jazz outing", source="dream_connect",
              expires=FIRE + timedelta(days=3), payload={"fact_ids": [], "refs": []})
    out = run(data_dir)
    assert out["outcome"] == "done"
    q = [r["candidate_id"] for r in conn.execute("SELECT candidate_id FROM dream_queue WHERE for_date = ? "
                                                  "ORDER BY rank", (TOMORROW,))]
    assert set(q) == {low, due, work, dc} and gone not in q
    assert q.index(due) < q.index(low)
    cnt = json.loads(stage_rows(conn)["prepare"]["counts"])
    assert cnt["queued"] == 4 and cnt["for_date"] == TOMORROW and cnt["by_lane"]["work"] == 1
    # The morning tick sees the dream candidate through the normal path, queue order first.
    recs, _ = judge_tick.candidate_records(conn, et(2026, 11, 24, 8, 0))
    ids = [r["candidate_id"] for r in recs]
    assert dc in ids
    assert ids[:len(q)] == q


def test_dream_candidates_not_visible_before_morning(data_dir):
    conn = conn_(data_dir)
    cand(conn, "Free Wednesday evening fits the jazz outing", source="dream_connect",
         expires=FIRE + timedelta(days=3), payload={"fact_ids": [], "refs": []})
    conn.execute("UPDATE candidates SET not_before = ?", (store.iso(et(2026, 11, 24, 7, 0)),))
    recs, _ = judge_tick.candidate_records(conn, et(2026, 11, 24, 1, 0))
    assert not recs


# ---------- external stages ----------

def _ext(name, code, timeout=30):
    return {"name": name, "command": [sys.executable, "-c", code], "timeout_s": timeout}


def test_no_external_stages_by_default(data_dir):
    run(data_dir)
    assert not [s for s in stage_rows(conn_(data_dir)) if s.startswith("ext:")]


def test_external_stages_isolated_and_record_exit_code_and_duration_only(data_dir):
    write_cfg(data_dir, {"external_stages": [
        _ext("slow", "import time; print('SLOW-MARKER-OUTPUT'); time.sleep(30)", timeout=1),
        _ext("fails", "import sys; print('FAIL-MARKER-OUTPUT'); sys.stderr.write('ERR-MARKER'); sys.exit(3)"),
        _ext("works", "print('OK-MARKER-OUTPUT')"),
    ]})
    out = run(data_dir, clock=__import__("time").monotonic)
    assert out["outcome"] == "partial"
    conn = conn_(data_dir)
    st = stage_rows(conn)
    assert st["ext:slow"]["status"] == "timeout" and st["ext:slow"]["exit_code"] is None
    assert st["ext:fails"]["status"] == "failed" and st["ext:fails"]["exit_code"] == 3
    assert st["ext:works"]["status"] == "done" and st["ext:works"]["exit_code"] == 0
    assert all(st[k]["duration_ms"] is not None for k in ("ext:slow", "ext:fails", "ext:works"))
    assert st["prepare"]["status"] == "done"
    dump = "\n".join(conn.iterdump())
    for marker in ("SLOW-MARKER", "FAIL-MARKER", "OK-MARKER", "ERR-MARKER"):
        assert marker not in dump
    assert st["ext:slow"]["duration_ms"] < 15000


_HEARTBEAT = """
import sys, time
end = time.monotonic() + 20          # self-bounded: a child that escaped cleanup still stops on its own
while time.monotonic() < end:
    with open(sys.argv[1], "a") as f:
        f.write("x")
    time.sleep(0.05)
"""


def _spawns_heartbeat_child(then):
    """Stage code: start a grandchild that appends to argv[1] every 50 ms, wait until it has written, then ``then``."""
    return (f"import os, subprocess, sys, time\n"
            f"subprocess.Popen([sys.executable, '-c', {_HEARTBEAT!r}, sys.argv[1]])\n"
            f"end = time.monotonic() + 10\n"
            f"while time.monotonic() < end and not os.path.exists(sys.argv[1]):\n"
            f"    time.sleep(0.02)\n"
            f"{then}\n")


def _heartbeat_stopped(path) -> bool:
    time.sleep(0.5)                   # let a write that was in flight at the kill land
    size = path.stat().st_size
    time.sleep(1.0)
    return path.stat().st_size == size


def test_external_stage_timeout_kills_the_stage_and_its_children(tmp_path):
    hb = tmp_path / "heartbeat"
    argv = [sys.executable, "-c", _spawns_heartbeat_child("time.sleep(30)"), str(hb)]
    t = time.monotonic()
    assert dream.subprocess_runner(argv, 4.0, dict(os.environ), str(tmp_path)) == (None, True, None)
    assert time.monotonic() - t < 15
    assert hb.stat().st_size > 0, "the stage never started its child"
    assert _heartbeat_stopped(hb), "a child of the timed-out stage is still running"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows job object only: POSIX leaves a finished stage's "
                    "children running, as before")
def test_windows_finished_stage_leaves_no_child_running(tmp_path):
    hb = tmp_path / "heartbeat"
    argv = [sys.executable, "-c", _spawns_heartbeat_child("sys.exit(0)"), str(hb)]
    assert dream.subprocess_runner(argv, 30.0, dict(os.environ), str(tmp_path)) == (0, False, None)
    assert hb.stat().st_size > 0, "the stage never started its child"
    assert _heartbeat_stopped(hb), "a child of the finished stage is still running"


class FakeWinProc:
    def __init__(self, calls, waits, argv, **kw):
        self.calls, self.waits, self.pid, self._handle = calls, list(waits), 4242, 777
        calls.append(("popen", argv, kw))

    def wait(self, timeout=None):
        self.calls.append(("wait", timeout))
        nxt = self.waits.pop(0)
        if nxt == "timeout":
            raise subprocess.TimeoutExpired("stage", timeout)
        return nxt

    def kill(self):
        self.calls.append(("kill",))


class FakeWin32:
    """Records the job-object calls :func:`dream.subprocess_runner` makes on Windows."""
    def __init__(self, calls, fail=None):
        self.calls, self.fail = calls, fail

    def _call(self, name, *args):
        self.calls.append((name, *args))
        if name == self.fail:
            raise OSError(5, "Access is denied")

    def create_job(self):
        self._call("create_job")
        return "JOB"

    def assign(self, job, process):
        self._call("assign", job, process)

    def resume(self, process):
        self._call("resume", process)

    def terminate(self, job):
        self._call("terminate", job)

    def close(self, job):
        self._call("close", job)


def _fake_windows(monkeypatch, waits, fail=None):
    calls = []
    monkeypatch.setattr(dream, "_WINDOWS", True)
    monkeypatch.setattr(dream, "_win32", FakeWin32(calls, fail))
    monkeypatch.setattr(dream.subprocess, "Popen", lambda argv, **kw: FakeWinProc(calls, waits, argv, **kw))
    monkeypatch.delattr(dream.signal, "SIGKILL", raising=False)     # as on Windows
    monkeypatch.delattr(dream.os, "killpg", raising=False)
    return calls


def test_windows_timeout_terminates_the_stage_job_without_posix_signals(monkeypatch):
    calls = _fake_windows(monkeypatch, ["timeout", 1])
    assert dream.subprocess_runner(["C:\\stage.exe"], 2.0, {"A": "1"}, "C:\\data") == (None, True, None)
    popen = calls[1]
    assert popen[:2] == ("popen", ["C:\\stage.exe"])
    assert popen[2]["creationflags"] == 0x00000004 | 0x00000200     # CREATE_SUSPENDED | CREATE_NEW_PROCESS_GROUP
    assert popen[2]["stdin"] == popen[2]["stdout"] == popen[2]["stderr"] == subprocess.DEVNULL
    assert popen[2]["env"] == {"A": "1"} and popen[2]["cwd"] == "C:\\data" and popen[2]["close_fds"] is True
    assert "start_new_session" not in popen[2]
    assert calls[:1] + calls[2:] == [("create_job",), ("assign", "JOB", 777), ("resume", 777), ("wait", 2.0),
                                     ("terminate", "JOB"), ("wait", 5), ("close", "JOB")]


def test_windows_finished_stage_closes_its_job(monkeypatch):
    calls = _fake_windows(monkeypatch, [3])
    assert dream.subprocess_runner(["C:\\stage.exe"], 2.0, {}, "C:\\data") == (3, False, None)
    assert [c[0] for c in calls] == ["create_job", "popen", "assign", "resume", "wait", "close"]


@pytest.mark.parametrize("fail,steps", [("assign", ["assign"]), ("resume", ["assign", "resume"])])
def test_windows_stage_that_cannot_be_owned_never_runs(monkeypatch, fail, steps):
    calls = _fake_windows(monkeypatch, [1], fail=fail)
    assert dream.subprocess_runner(["C:\\stage.exe"], 2.0, {}, "C:\\data") == (None, False, "spawn_error")
    assert [c[0] for c in calls] == ["create_job", "popen", *steps, "kill", "wait", "close"]


def test_windows_job_setup_failure_spawns_nothing(monkeypatch):
    calls = _fake_windows(monkeypatch, [], fail="create_job")
    assert dream.subprocess_runner(["C:\\stage.exe"], 2.0, {}, "C:\\data") == (None, False, "spawn_error")
    assert calls == [("create_job",)]


def test_external_stage_runs_at_most_once_per_night(data_dir, tmp_path):
    marker = tmp_path / "runs.txt"
    write_cfg(data_dir, {"external_stages": [_ext("once", f"open({str(marker)!r}, 'a').write('x')")]})
    run(data_dir, clock=__import__("time").monotonic)
    conn = conn_(data_dir)
    conn.execute("UPDATE dream_runs SET status = 'running'")  # even if the night were re-entered
    run(data_dir, now=FIRE + timedelta(minutes=30), clock=__import__("time").monotonic)
    assert marker.read_text() == "x"


def test_external_stage_interrupted_by_crash_is_not_rerun(data_dir, tmp_path):
    marker = tmp_path / "runs.txt"
    write_cfg(data_dir, {"external_stages": [_ext("once", f"open({str(marker)!r}, 'a').write('x')")]})
    conn = conn_(data_dir)
    conn.execute("INSERT INTO dream_runs(night, status, updated_at, attempts) VALUES (?, 'running', ?, 1)",
                 (NIGHT, store.iso(FIRE)))
    conn.execute("INSERT INTO dream_stages(night, stage, status, started_at) VALUES (?, 'ext:once', 'running', ?)",
                 (NIGHT, store.iso(FIRE)))
    run(data_dir, now=FIRE + timedelta(minutes=30), clock=__import__("time").monotonic)
    assert not marker.exists()
    assert stage_rows(conn)["ext:once"]["status"] == "interrupted"


def test_external_stage_waits_for_gpu_lease(data_dir, tmp_path):
    marker = tmp_path / "runs.txt"
    write_cfg(data_dir, {"external_stages": [_ext("gpu", f"open({str(marker)!r}, 'a').write('x')")]})

    def stage_prepare_then_lease(*a, **k):
        out = real(*a, **k)
        (data_dir / "GPU_LEASE").write_text("held")
        return out

    real = dream.stage_prepare
    dream.stage_prepare = stage_prepare_then_lease
    try:
        out = run(data_dir, clock=__import__("time").monotonic)
    finally:
        dream.stage_prepare = real
    assert not marker.exists() and out["outcome"] == "waiting"
    assert "ext:gpu" not in stage_rows(conn_(data_dir))
    (data_dir / "GPU_LEASE").unlink()
    assert run(data_dir, now=FIRE + timedelta(minutes=30), clock=__import__("time").monotonic)["outcome"] == "done"
    assert marker.read_text() == "x"


# ---------- resume after crash ----------

class Crash(BaseException):
    pass


def test_resume_after_crash_does_not_double_apply(data_dir, monkeypatch):
    conn = conn_(data_dir)
    f = fact(conn, "Walks the dog after dinner", category="routine", topic="dog walk", at=DAY - timedelta(days=10))
    fact(conn, "Walks the dog after dinner", category="routine", topic="dog walk", at=DAY, ref="memory:p:M#7")
    c = cand(conn, "Buy a new leash")
    r, t, clock = make_router(ready_script(connect_doc(proposal(
        "Tuesday evening is free for a leash shop stop on the way to a long dog walk.", [f"C{c}", "V1"]))))

    def crash(*a, **k):
        raise Crash()

    real = dream.stage_prepare
    monkeypatch.setattr(dream, "stage_prepare", crash)
    with pytest.raises(Crash):
        run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    st = stage_rows(conn)
    assert {k: v["status"] for k, v in st.items()} == {"replay": "done", "consolidate": "done", "observe": "done",
                                                        "learn": "done", "connect": "done", "prepare": "running"}
    conf = learned.get(conn, f)["confidence"]
    monkeypatch.setattr(dream, "stage_prepare", real)  # never monkeypatch.undo(): it would also drop RUBY_DATA
    out = run(data_dir, now=FIRE + timedelta(minutes=30), router=r, clock=clock.monotonic, sleep=clock.sleep)
    assert out["outcome"] == "done"
    assert stage_rows(conn)["prepare"]["status"] == "done"
    assert learned.get(conn, f)["confidence"] == conf  # consolidate not re-applied
    assert len(posts(t)) == 1                          # connect not re-run
    assert conn.execute("SELECT count(*) FROM candidates WHERE source = 'dream_connect'").fetchone()[0] == 1


def test_stale_lease_from_killed_run_is_taken_over(data_dir):
    conn = conn_(data_dir)
    assert store.acquire_lease(conn, dream.LEASE_NAME, "dead:1", 60, FIRE)
    assert run(data_dir, now=FIRE + timedelta(minutes=30))["outcome"] == "done"


def test_fire_budget_spent_resumes_next_fire(data_dir):
    write_cfg(data_dir, {"max_fire_s": 60})
    clock = FakeClock()
    real = dream.stage_consolidate

    def slow(*a, **k):
        clock.t += 120
        return real(*a, **k)

    dream.stage_consolidate = slow
    try:
        out = run(data_dir, clock=clock.monotonic, sleep=clock.sleep)
    finally:
        dream.stage_consolidate = real
    assert out["outcome"] == "waiting" and run_row(conn_(data_dir))["reason"] == "fire_budget"
    assert set(stage_rows(conn_(data_dir))) == {"replay", "consolidate"}
    assert run(data_dir, now=FIRE + timedelta(minutes=30))["outcome"] == "done"


# ---------- replay ----------

def test_replay_counts_and_per_kind_usefulness(data_dir):
    conn = conn_(data_dir)
    c1 = cand(conn, "Dentist reminder", kind="appointment")
    o1 = store.create_offer(conn, tag="H1", lane="personal", item_ref="scan:test:x", text="t", now=DAY, candidate_id=c1)
    store.set_feedback(conn, o1, "useful", DAY)
    o2 = store.create_offer(conn, tag="H2", lane="personal", item_ref="calendar:abc", text="t", now=DAY)
    conn.execute("INSERT INTO deliveries(offer_id, transport, status, attempted_at) VALUES (?,?,?,?)",
                 (o2, "telegram", "confirmed", store.iso(DAY)))
    conn.execute("UPDATE offers SET state = 'confirmed' WHERE id = ?", (o2,))
    out = dream.stage_replay(conn, NIGHT, dream.parse_config({}), FIRE)
    assert out["offers"] == 2 and out["deliveries"] == 1 and out["reactions"]["useful"] == 1
    assert out["ignored"] == 0 and out["weak_positive"] == 1
    assert out["kinds"]["appointment"]["useful"] == 1
    assert 0.5 < out["kinds"]["calendar"]["score"] < out["kinds"]["appointment"]["score"]
    assert json.dumps(out).find("Dentist") == -1  # counts only, never text


def test_digest_silence_needs_confirmation_and_yields_to_explicit_feedback(data_dir):
    conn = conn_(data_dir)
    oid = _dream_offer(conn, [123], None, via="digest")

    def score():
        return next(iter(dream.usefulness(conn, *dream._day(NIGHT)).values()))["score"]

    assert 0.5 < score() < 0.667
    conn.execute("UPDATE digest_items SET state = 'unconfirmed'")
    assert score() == 0.5
    conn.execute("UPDATE digest_items SET state = 'confirmed', label = 'not_useful'")
    store.set_feedback(conn, oid, "no_reaction", FIRE)
    assert score() == 0.333 and dream.thumbs_down_by_fact(conn) == {123: 1}
    store.set_feedback(conn, oid, "tune", FIRE)
    assert score() == 0.5 and not dream.thumbs_down_by_fact(conn)
    conn.close()


# ---------- rollup + rubyctl ----------

def test_rollup_dream_section(data_dir):
    conn = conn_(data_dir)
    fact(conn, "Enjoys hiking on weekend mornings", topic="hiking")
    fact(conn, "Enjoys hiking on weekend mornings.", topic="weekend hikes")
    run(data_dir)
    doc = rollup.build(conn, FIRE, {"mode": "shadow", "ramp": "week1"}, hold=False)
    d = doc["dream"]
    assert d["last_run"]["night"] == NIGHT and d["last_run"]["status"] == "done"
    assert d["last_run"]["stages"]["done"] == 5 and d["last_run"]["stages"]["skipped"] == 1  # S13: + learn; S14: + observe
    assert d["facts"]["merged"] == 1 and "decayed" in d["facts"] and "retired" in d["facts"]
    assert d["candidates_connected"] == 0


def _ctl(data_dir, *args):
    env = {k: v for k, v in __import__("os").environ.items() if k not in {"RUBY_DATA", "HERMES_HOME", "PYTHONPATH"}}
    return subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "dream", *args, "--data-dir", str(data_dir)],
                          capture_output=True, text=True, timeout=60, env=env)


def test_rubyctl_dream_status_and_dry_run(data_dir):
    r = _ctl(data_dir, "status")
    assert r.returncode == 0 and "no dream runs" in r.stdout
    assert not (data_dir / "ruby.db").exists()
    r = _ctl(data_dir, "run", "--dry-run")
    assert r.returncode == 0 and "DRY RUN" in r.stdout and "window 23:30-07:00" in r.stdout
    assert not (data_dir / "ruby.db").exists()
    assert _ctl(data_dir, "run").returncode == 2  # only --dry-run from the terminal
    run(data_dir)
    r = _ctl(data_dir, "status")
    assert r.returncode == 0 and NIGHT in r.stdout and "done" in r.stdout and "consolidate" in r.stdout
    r = _ctl(data_dir, "status", "--json")
    doc = json.loads(r.stdout)
    assert doc["runs"][0]["night"] == NIGHT and doc["runs"][0]["stages"]["replay"]["status"] == "done"


def test_dry_run_plan_writes_nothing(data_dir):
    conn = conn_(data_dir)
    conn.close()
    before = (data_dir / "ruby.db").read_bytes()
    p = dream.plan(FIRE, data_dir)
    assert p["phase"] == "in" and p["night"] == NIGHT and p["pending"] == list(dream.STAGES)
    assert p["gpu_lease_held"] is False and p["router_configured"] is False and p["external_stages"] == []
    assert (data_dir / "ruby.db").read_bytes() == before


def test_installed_job_spec():
    spec = json.loads((REPO / "jobs" / "jobs.json").read_text())
    jobs = {j["key"]: j for j in spec["jobs"]}
    assert set(jobs) == {"tick", "digest", "dream"}
    d = jobs["dream"]
    assert d["name"] == "[ruby] Dream" and d["script"] == "ruby_dream.py" and d["no_agent"] is True
    assert d["deliver"] == "local" and d["enabled_toolsets"] == [] and d["schedule"] == "*/30 0-8,22-23 * * *"
    assert (REPO / "ruby_dream.py").exists()


def test_cron_entry_is_silent(data_dir, tmp_path):
    env = {k: v for k, v in __import__("os").environ.items() if k not in {"HERMES_HOME", "PYTHONPATH"}}
    env.update({"RUBY_DATA": str(data_dir), "RUBY_NOW": FIRE.isoformat()})
    r = subprocess.run([sys.executable, str(REPO / "ruby_dream.py")], capture_output=True, text=True, timeout=60,
                       env=env, cwd=str(tmp_path))
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    conn = sqlite3.connect(str(data_dir / "ruby.db"))
    assert conn.execute("SELECT status FROM dream_runs").fetchone()[0] == "done"


EXAMPLE = REPO / "config" / "dream.example.json"
WINDOWS_EXAMPLE = REPO / "config" / "dream.windows.example.json"


def test_example_config_parses():
    example = WINDOWS_EXAMPLE if sys.platform == "win32" else EXAMPLE
    cfg = dream.parse_config(json.loads(example.read_text(encoding="utf-8")))
    defaults = dream.parse_config({})
    assert {k: v for k, v in cfg.items() if k != "external_stages"} == \
        {k: v for k, v in defaults.items() if k != "external_stages"}
    assert [e["name"] for e in cfg["external_stages"]] == ["example-deep-pass", "goal-help"]
    goal_help = cfg["external_stages"][1]       # Ruby's optional goal help: its own entry script, about 15 minutes
    assert goal_help["command"][-1].replace("\\", "/").endswith("/scripts/ruby_goal_fact.py")
    assert goal_help["timeout_s"] == 900


def test_windows_example_config_differs_only_in_its_absolute_command():
    mac, win = (json.loads(p.read_text(encoding="utf-8")) for p in (EXAMPLE, WINDOWS_EXAMPLE))
    rest = lambda doc: {k: v for k, v in doc.items() if k not in ("_comment", "external_stages")}  # noqa: E731
    assert rest(win) == rest(mac)
    strip = lambda doc: [{k: v for k, v in e.items() if k != "command"} for e in doc["external_stages"]]  # noqa: E731
    assert strip(win) == strip(mac)
    assert posixpath.isabs(mac["external_stages"][0]["command"][0])
    assert ntpath.isabs(win["external_stages"][0]["command"][0])
    if sys.platform != "win32":     # each example is only valid on its own platform: no command is accepted blindly
        with pytest.raises(dream.ConfigError, match="absolute"):
            dream.parse_config(win)
