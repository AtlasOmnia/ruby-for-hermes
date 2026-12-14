"""Snapshot policy (``ruby.planning_policy`` + ``ruby.judge_tick`` + ``ruby.planning_learn`` / ``ruby.steering``): owner-approved
learned rules are applied in code before judgment, a narrow typed rule flags statements made over incomplete source
coverage, proof counts only real, distinct, verified tick observations, status is explicit, and every collected tick's
fresh, unfiltered, trusted snapshot feeds ``planning_dates.observe`` and ``planning_verify.reconcile_pending`` right after
``commitments.observe`` -- closing dates only on positive evidence and never writing blind. Everything here is invented:
synthetic workspaces, fake collectors, fake router, fake Telegram, no network.
"""
from __future__ import annotations

import ast
import json
from child_env import child_env
import subprocess
import sys
from datetime import timedelta

import pytest

from conftest import REPO, et
from judge_helpers import MODEL, cal, collectors, decision, make_router, ready_script, task
from send_helpers import FakeTelegram, write_env
from ruby import acting, commitments, judge_tick, planning_dates, planning_firewall, planning_learn as ml, paths, store, tick
from ruby.collectors import base
from ruby.collectors import config as cconfig

try:  # RED before the module exists: each test fails on its own instead of one collection error
    from ruby import planning_policy
except ImportError:  # pragma: no cover
    planning_policy = None

CLI = "owner-cli"
T0 = et(2026, 11, 23, 9, 0)                 # Monday 09:00 ET
CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
PERMIT = task("permit1", "2026-11-30", title="Renew the permit")
DRILL = task("drill1", "2026-11-30", title="Return the drill")
EVENT = cal("ev1", "2026-11-23T15:00:00-05:00", title="Dentist checkup")
PERMIT_OFFER = decision("offer", "todoist:permit1", "The permit renewal is due Monday.")
EVENT_OFFER = decision("offer", "cal:ev1", "Your dentist checkup is at 3 pm today.")


@pytest.fixture
def ws(tmp_path, monkeypatch):
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)

    def make(name="a", ccfg=None):
        d = tmp_path / name / "profiles" / "ruby" / "workspace"
        d.mkdir(parents=True)
        (d / "collectors.json").write_text(json.dumps(ccfg or CCFG))
        (d / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
        paths.set_mode(d, "pilot", by="test", now=T0 - timedelta(days=30))
        write_env(d.parent)
        store.open_store(d).close()
        monkeypatch.setenv("RUBY_DATA", str(d))
        return d
    return make


def db(d):
    return store.open_store(d)


def approved(d, correction, now=T0, **params):
    conn = db(d)
    try:
        rid = ml.report(conn, correction, params, now)["rule_id"]
        ml.approve(conn, rid, ml.show(conn, rid)["digest"], now, via=CLI)
        return rid
    finally:
        conn.close()


def run_tick(now, by_source, docs, *, failing=()):
    fns = collectors(by_source)
    for s in failing:
        fns[s] = (lambda src: (lambda cfg, n, *rest: base.failed(src, "timeout")))(s)
    r, transport, c = make_router(ready_script(*docs))
    tg = FakeTelegram()
    rec = tick.run(now=now, collectors=fns, judge_router=r, clock=c.monotonic, transport=tg)
    return rec, transport, tg


def users(transport):
    return ["\n".join(m["content"] for m in p[2]["messages"] if m["role"] == "user") for p in transport.posts()]


def sent_texts(tg):
    return [c[1].get("text") if isinstance(c, tuple) and len(c) > 1 and isinstance(c[1], dict) else json.dumps(c)
            for c in tg.calls]


# ---------------------------------------------------------------- approved rules applied in code before judgment

def test_quiet_source_rule_holds_its_records_in_code_and_a_held_pick_is_never_sent(ws):
    d = ws()
    approved(d, "unwanted_source", source="todoist")
    rec, t, tg = run_tick(T0, {"todoist": [PERMIT, DRILL], "calendar": [EVENT]}, [PERMIT_OFFER, decision("silent")])
    first = users(t)[0]
    assert "NOT NOW" in first and "todoist:permit1" in first.split("NOT NOW", 1)[1]
    assert tg.calls == [] and rec["decision"] == "model_silent"        # the held pick was re-judged, not sent
    assert "refocus" in (rec.get("gate_reason") or "")
    d2 = ws("only")
    approved(d2, "unwanted_source", source="todoist")
    rec2, t2, tg2 = run_tick(T0, {"todoist": [PERMIT, DRILL]}, [PERMIT_OFFER])
    assert (rec2["decision"], rec2["reason"]) == ("gated_silent", "all_held_back:learned:quiet_source")
    assert t2.posts() == [] and tg2.calls == []                           # no model call at all


def test_a_repeated_pick_of_a_learned_held_record_is_dropped_at_the_delivery_gate(ws):
    d = ws()
    approved(d, "unwanted_source", source="todoist")
    rec, t, tg = run_tick(T0, {"todoist": [PERMIT], "calendar": [EVENT]}, [PERMIT_OFFER, PERMIT_OFFER])
    assert len(t.posts()) == 2                                            # refocus spent: the gate decides
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "learned:quiet_source", "dropped")
    assert tg.calls == []
    conn = db(d)
    assert conn.execute("SELECT count(*) FROM offers").fetchone()[0] == 0
    conn.close()


def test_quiet_before_rule_keeps_ruby_silent_until_the_hour_then_judges_normally(ws):
    d = ws()
    approved(d, "too_early", day_type="weekday", hour=10)
    rec, t, tg = run_tick(T0, {"todoist": [PERMIT]}, [PERMIT_OFFER])
    assert (rec["decision"], rec["reason"]) == ("gated_silent", "all_held_back:learned:quiet_before")
    assert t.posts() == [] and tg.calls == []
    rec, t, tg = run_tick(et(2026, 11, 23, 10, 30), {"todoist": [PERMIT]}, [PERMIT_OFFER])
    assert rec["reason"] == "sent" and len(tg.calls) == 1


def test_proposed_rule_is_never_applied(ws):
    d = ws()
    conn = db(d)
    ml.report(conn, "unwanted_source", {"source": "todoist"}, T0)
    conn.close()
    rec, _t, tg = run_tick(T0, {"todoist": [PERMIT]}, [PERMIT_OFFER])
    assert rec["reason"] == "sent" and len(tg.calls) == 1


# ---------------------------------------------------------------- narrow typed rule: flag incomplete coverage

@pytest.mark.parametrize("params", [{"source": "web"}, {}, {"source": "weather", "text": "say more"},
                                    {"source": "weather", "hour": 9}])
def test_flag_rule_is_typed_and_refuses_anything_else(ws, params):
    conn = db(ws())
    try:
        with pytest.raises(ml.LearnError):
            ml.report(conn, "incomplete_unflagged", params, T0)
        assert ml.rules(conn, include_closed=True) == []
    finally:
        conn.close()


def test_flag_rule_needs_owner_approval_then_flags_a_statement_made_over_a_failed_source(ws):
    d = ws("proposed")
    conn = db(d)
    r = ml.report(conn, "incomplete_unflagged", {"source": "weather"}, T0)
    s = ml.show(conn, r["rule_id"])
    assert (s["kind"], s["params"], s["status"]) == ("flag_incomplete", {"source": "weather"}, "proposed")
    conn.close()
    rec, _t, tg = run_tick(T0, {"todoist": [PERMIT]}, [PERMIT_OFFER], failing=("weather",))
    assert rec["reason"] == "sent"
    conn = db(d)
    assert conn.execute("SELECT text FROM offers").fetchone()[0] == PERMIT_OFFER["text"]   # proposed: unchanged
    conn.close()

    d = ws("approved")
    approved(d, "incomplete_unflagged", source="weather")
    rec, t, tg = run_tick(T0, {"todoist": [PERMIT]}, [PERMIT_OFFER], failing=("weather",))
    assert rec["reason"] == "sent" and len(tg.calls) == 1
    conn = db(d)
    text = conn.execute("SELECT text FROM offers").fetchone()[0]
    conn.close()
    assert text.startswith(PERMIT_OFFER["text"]) and text.endswith(ml.flag_text(["weather"]))
    assert "weather" in ml.flag_text(["weather"]) and "Renew" not in ml.flag_text(["weather"])
    assert any(ml.flag_text(["weather"]) in s for s in sent_texts(tg))
    assert ml.FLAG_TAIL in users(t)[0] or "could not be fully checked" in users(t)[0]   # the model is told too

    d = ws("healthy")
    approved(d, "incomplete_unflagged", source="weather")
    rec, _t, tg = run_tick(T0, {"todoist": [PERMIT]}, [PERMIT_OFFER])
    conn = db(d)
    assert conn.execute("SELECT text FROM offers").fetchone()[0] == PERMIT_OFFER["text"]   # complete: no flag
    conn.close()


def test_flag_rule_counts_only_flagged_statements_and_reopens_on_an_unflagged_one(ws):
    d = ws()
    rid = approved(d, "incomplete_unflagged", now=T0 - timedelta(hours=1), source="weather")
    rec, _t, _tg = run_tick(T0, {"todoist": [PERMIT]}, [PERMIT_OFFER], failing=("weather",))
    assert rec["reason"] == "sent"
    run_tick(et(2026, 11, 24, 9, 0), {"todoist": [DRILL]}, [decision("silent")], failing=("weather",))  # silent: no proof
    conn = db(d)
    try:
        s = ml.show(conn, rid, now=et(2026, 11, 25, 8, 0))
        days = {c["day"]: c["outcome"] for c in s["cycles"]}
        assert days["2026-11-23"] == "clean" and days["2026-11-24"] == "irrelevant"
        assert (s["status"], s["clean"], s["remaining"]) == ("verifying", 1, 2)
        tid = "synthetic-unflagged"                       # an unflagged statement made while weather failed
        at = et(2026, 11, 25, 9, 0)
        store.record_tick(conn, {"tick_id": tid, "started_at": store.iso(at), "local_date": "2026-11-25",
                                 "decision": "offer", "reason": "sent", "mode": "pilot",
                                 "coverage": {"sources": [base.coverage("weather", False, "timeout", 0)]}})
        store.create_offer(conn, tag="Z9", lane="personal", item_ref="todoist:drill1", text="The drill is due.",
                           now=at, tick_id=tid, item_source="todoist")
        ml.section(conn, at)
        s = ml.show(conn, rid, now=et(2026, 11, 26, 8, 0))
        assert (s["status"], s["round"]) == ("reopened", 2)
        assert ml.events(conn, rid)[-1] == {"event": "reopened", "actor": "observed", "at": ml.events(conn, rid)[-1]["at"]}
    finally:
        conn.close()


# ---------------------------------------------------------------- only real, distinct, verified observations count

def _tick_row(conn, tid, at, decision_="model_silent", reason="model"):
    store.record_tick(conn, {"tick_id": tid, "started_at": store.iso(at), "local_date": at.date().isoformat(),
                             "decision": decision_, "reason": reason, "mode": "pilot",
                             "coverage": {"sources": [base.coverage("todoist", True, None, 1)]}})


def test_cycles_count_only_real_distinct_verified_tick_observations(ws):
    d = ws()
    conn = db(d)
    try:
        rid = ml.report(conn, "unwanted_source", {"source": "todoist"}, T0)["rule_id"]
        approve_at = et(2026, 11, 23, 10, 0)
        recs = [PERMIT]
        store.save_snapshot(conn, "before", T0, "weekday", recs, [])          # before the round started
        _tick_row(conn, "before", T0)
        ml.approve(conn, rid, ml.show(conn, rid)["digest"], approve_at, via=CLI)
        ml.section(conn, et(2026, 11, 23, 11, 0))
        store.save_snapshot(conn, "nochange", et(2026, 11, 24, 9), "weekday", recs, [])   # no judgment happened
        _tick_row(conn, "nochange", et(2026, 11, 24, 9), "gated_silent", "no_change")
        ml.section(conn, et(2026, 11, 24, 9))
        store.save_snapshot(conn, "orphan", et(2026, 11, 25, 9), "weekday", recs, [])     # no tick receipt at all
        ml.section(conn, et(2026, 11, 25, 9))
        for k in range(2):                                                      # two verified ticks, one day
            at = et(2026, 11, 26, 9, 30 * k)
            store.save_snapshot(conn, f"v{k}", at, "weekday", recs, [])
            _tick_row(conn, f"v{k}", at, "gated_silent", "all_held_back:learned:quiet_source")
            ml.section(conn, at)
        s = ml.show(conn, rid, now=et(2026, 11, 27, 8, 0))
        days = {c["day"]: c["outcome"] for c in s["cycles"]}
        assert days == {"2026-11-23": "irrelevant", "2026-11-24": "irrelevant", "2026-11-25": "irrelevant",
                        "2026-11-26": "clean"}
        assert (s["clean"], s["status"], s["real_store"]) == (1, "verifying", True)
    finally:
        conn.close()


def test_a_store_bound_to_simulated_data_never_proves_a_rule(ws):
    d = ws()
    conn = db(d)
    try:
        pol = planning_firewall.parse_policy({"environment": "demo"})
        assert planning_firewall.bind_store(conn, pol, T0) == "bound"
        rid = ml.report(conn, "unwanted_source", {"source": "todoist"}, T0)["rule_id"]
        ml.approve(conn, rid, ml.show(conn, rid)["digest"], T0, via=CLI)
        for i in range(4):
            at = et(2026, 11, 24 + i, 9, 0)
            store.save_snapshot(conn, f"s{i}", at, "weekday", [PERMIT], [])
            _tick_row(conn, f"s{i}", at)
            ml.section(conn, at)
        s = ml.show(conn, rid, now=et(2026, 11, 29, 8, 0))
        assert (s["status"], s["clean"], s["real_store"]) == ("verifying", 0, False)
    finally:
        conn.close()


# ---------------------------------------------------------------- clear status

def test_status_is_explicit_read_only_and_has_a_cli(ws):
    d = ws()
    rid = approved(d, "unwanted_source", source="todoist")
    run_tick(T0, {"todoist": [PERMIT]}, [PERMIT_OFFER])
    conn = db(d)
    try:
        n = conn.total_changes
        hooks = planning_policy.status(conn)
        rule = next(r for r in ml.rules(conn) if r["id"] == rid)
        assert conn.total_changes == n                                      # status never writes or settles
        assert hooks["contract"] == planning_policy.CONTRACT
        assert hooks["hooks"]["dates"]["outcome"] == "ok" and hooks["hooks"]["verify"]["outcome"] == "ok"
        assert (rule["status"], rule["required"], rule["remaining"], rule["enforced"], rule["applied"],
                rule["real_store"]) == ("verifying", 3, 3, "code", True, True)
        assert rule["pending_days"] == 1                                    # today, settled once it is over
    finally:
        conn.close()
    env = {"RUBY_DATA": str(d), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(d.parent)}
    p = subprocess.run([sys.executable, "-B", "-m", "ruby.planning_learn", "status"], cwd=str(REPO),
                       capture_output=True, text=True, env=child_env(env), timeout=60)
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout)
    assert out["ok"] and [r["id"] for r in out["rules"]] == [rid] and out["hooks"]["dates"]["outcome"] == "ok"
    assert "Renew" not in p.stdout                                          # codes and counts only
    env["RUBY_DATA"] = str(d.parent / "nowhere")
    p = subprocess.run([sys.executable, "-B", "-m", "ruby.planning_learn", "status"], cwd=str(REPO),
                       capture_output=True, text=True, env=child_env(env), timeout=60)
    assert p.returncode == 1 and json.loads(p.stdout)["code"] == "no_store"
    assert not (d.parent / "nowhere").exists()                              # read-only: nothing created


# ---------------------------------------------------------------- fresh, unfiltered, trusted snapshot hooks

def test_real_tick_feeds_dates_the_unfiltered_snapshot_right_after_commitments(ws, monkeypatch):
    d = ws()
    approved(d, "unwanted_source", source="todoist")              # every todoist record is held back in code
    order = []
    real_c, real_d = commitments.observe, planning_dates.observe

    def spy_c(*a, **k):
        order.append("commitments")
        return real_c(*a, **k)

    def spy_d(*a, **k):
        order.append("dates")
        return real_d(*a, **k)
    monkeypatch.setattr(commitments, "observe", spy_c)
    monkeypatch.setattr(planning_dates, "observe", spy_d)
    rec, _t, _tg = run_tick(T0, {"todoist": [PERMIT, DRILL]}, [PERMIT_OFFER])
    assert rec["reason"].startswith("all_held_back")
    assert order == ["commitments", "dates"]
    conn = db(d)
    try:
        assert planning_dates.get(conn, "todoist:permit1")["state"] == "open"   # held records still reach the ledger
        assert planning_dates.get(conn, "todoist:drill1")["state"] == "open"
    finally:
        conn.close()


def _snap(by_source, failed=()):
    recs = [r for rs in by_source.values() for r in rs]
    cov = [base.coverage(s, True, None, len(rs)) for s, rs in by_source.items()]
    cov += [base.coverage(s, False, "timeout", 0) for s in failed]
    return {"records": recs, "coverage": cov, "skip_tick": False}


def test_dates_close_only_on_positive_evidence_from_complete_sources(ws):
    d = ws()
    cfg = cconfig.parse({**CCFG, "todoist": {"horizon_h": 24, "limit": 2}})
    a = task("a", "2026-11-23T17:00:00-05:00", title="Invented chore A")
    b = task("b", "2026-11-24T20:00:00-05:00", title="Invented chore B")   # +35 h: beyond the 24 h horizon
    c = task("c", "2026-11-23T18:00:00-05:00", title="Invented chore C")
    e = task("e", "2026-11-23T19:00:00-05:00", title="Invented chore E")
    conn = db(d)
    try:
        planning_policy.fresh_snapshot(conn, _snap({"todoist": [a, b]}), T0, ccfg=cfg)          # n == limit: capped
        planning_policy.fresh_snapshot(conn, _snap({"todoist": [c, e]}), T0 + timedelta(minutes=30), ccfg=cfg)
        assert {planning_dates.get(conn, f"todoist:{x}")["state"] for x in "ab"} == {"open"}     # absence from a cap
        planning_policy.fresh_snapshot(conn, _snap({}, failed=("todoist",)), T0 + timedelta(hours=1), ccfg=cfg)
        assert {planning_dates.get(conn, f"todoist:{x}")["state"] for x in "abce"} == {"open"}   # failed source
        planning_policy.fresh_snapshot(conn, _snap({"todoist": [c]}), T0 + timedelta(hours=2), ccfg=cfg)   # complete
        assert planning_dates.get(conn, "todoist:a")["state"] == "done"                         # inside the horizon
        assert planning_dates.get(conn, "todoist:e")["state"] == "done"
        assert planning_dates.get(conn, "todoist:b")["state"] == "open"                         # beyond it: unknown
        assert planning_dates.get(conn, "todoist:c")["state"] == "open"
    finally:
        conn.close()


def test_the_tick_snapshot_keeps_the_normal_todoist_closure_horizon(ws):
    d = ws()
    cfg = cconfig.parse({**CCFG, "todoist": {"horizon_h": 168, "limit": 50}})
    soon = task("soon", "2026-11-23T17:00:00-05:00", title="Invented chore S")   # today: inside the normal horizon
    far = task("far", "2026-11-27", title="Invented chore F")                    # +4 days: only the lookahead sees it
    conn = db(d)
    try:
        planning_dates.observe(conn, _snap({"todoist": [far]}), T0, ccfg=cfg, lookahead=True)   # the dedicated lookahead
        planning_policy.fresh_snapshot(conn, _snap({"todoist": [soon]}), T0, ccfg=cfg)
        assert planning_dates.get(conn, "todoist:far")["state"] == "open"
        out = planning_policy.fresh_snapshot(conn, _snap({"todoist": [task("other", "2026-11-23")]}),
                                         T0 + timedelta(hours=1), ccfg=cfg)                # complete, uncapped
        assert out["dates"] == "ok"
        assert planning_dates.get(conn, "todoist:soon")["state"] == "done"                   # positive evidence
        assert planning_dates.get(conn, "todoist:far")["state"] == "open"                    # beyond the tick's view
        win = planning_policy.windows(cfg, [base.coverage("todoist", True, None, 1)])["todoist"]
        assert win[1] <= planning_dates.WINDOWS["todoist"][1] and win[2:] == (planning_dates.TODOIST_SERVER_DAYS,)
    finally:
        conn.close()


@pytest.mark.parametrize("ccfg", [None, {"todoist": {}}], ids=["no_config", "no_limit"])
def test_a_list_cut_at_the_shipped_default_limit_closes_nothing(ws, ccfg):
    d = ws()
    lim = cconfig.DEFAULTS["todoist"]["limit"]
    a = task("a", "2026-11-23T17:00:00-05:00", title="Invented chore A")
    full = [task(f"x{k}", "2026-11-24") for k in range(lim)]           # n == the collector's default limit
    conn = db(d)
    try:
        planning_policy.fresh_snapshot(conn, _snap({"todoist": [a]}), T0, ccfg=ccfg)
        out = planning_policy.fresh_snapshot(conn, _snap({"todoist": full}), T0 + timedelta(minutes=30), ccfg=ccfg)
        assert out["dates"] == "ok" and out["verify"] == "skipped:todoist_incomplete"
        assert planning_dates.get(conn, "todoist:a")["state"] == "open"                      # a may have been cut off
        out = planning_policy.fresh_snapshot(conn, _snap({"todoist": full[:-1]}), T0 + timedelta(hours=1), ccfg=ccfg)
        assert out["dates"] == "ok" and out["verify"] == "ok"
        assert planning_dates.get(conn, "todoist:a")["state"] == "done"                      # an uncut answer
    finally:
        conn.close()


def test_untrusted_sources_never_feed_the_ledgers(ws):
    d = ws()
    doc = {**CCFG, "todoist": {"base_url": "http://127.0.0.1:9/api"},
           "firewall": {"environment": "production", "strict": False}}
    cfg = cconfig.parse(doc)
    assert cfg["todoist"][planning_firewall.KEY]["reason"] == "unknown_permitted"
    conn = db(d)
    try:
        out = planning_policy.fresh_snapshot(conn, _snap({"todoist": [PERMIT], "calendar": [EVENT]}), T0, ccfg=cfg)
        assert out["untrusted"] == ["todoist"]
        assert planning_dates.get(conn, "cal:ev1")["state"] == "open"               # trusted source: in the ledger
        with pytest.raises(planning_dates.DatesError):
            planning_dates.get(conn, "todoist:permit1")                              # untrusted: never stored
        assert out["verify"] == "skipped:todoist_untrusted"
    finally:
        conn.close()


def _executed(conn, tid="101", due="2026-11-30"):
    pid = acting.create_proposal(conn, kind="judge", action_type="todoist.reschedule", level="act",
                                 plan=[{"id": tid, "seen": "0123456789abcdef", "due_date": due}],
                                 origin_lane="personal", offer_id=None, now=T0, reason_ref=f"todoist:{tid}",
                                 evidence_sources=["todoist"])
    conn.execute("UPDATE proposals SET status = 'executed', request_id = 'r000001-abcdefabcdef' WHERE id = ?", (pid,))
    return pid


def _verdict(conn, pid):
    row = conn.execute("SELECT verdict FROM planning_verify_reconcile WHERE proposal_id = ?", (pid,)).fetchone()
    return row[0] if row else None


def test_verify_reconciles_on_a_complete_todoist_snapshot_and_never_writes_blind(ws):
    d = ws()
    cfg = cconfig.parse({**CCFG, "todoist": {"limit": 3}})
    t101 = dict(task("101", "2026-11-30", title="Invented chore"), fp="fedcba9876543210", priority="p4")
    conn = db(d)
    try:
        pid = _executed(conn)
        out = planning_policy.fresh_snapshot(conn, _snap({"todoist": [t101]}), T0, ccfg=cfg)
        assert out["verify"] == "ok" and _verdict(conn, pid) == "applied"
        out = planning_policy.fresh_snapshot(conn, _snap({}, failed=("todoist",)), T0 + timedelta(minutes=30), ccfg=cfg)
        assert out["verify"] == "skipped:todoist_incomplete" and _verdict(conn, pid) == "applied"
        capped = [task(f"x{k}", "2026-11-24") for k in range(3)]                 # n == limit: 101 may be cut off
        out = planning_policy.fresh_snapshot(conn, _snap({"todoist": capped}), T0 + timedelta(hours=1), ccfg=cfg)
        assert out["verify"] == "skipped:todoist_incomplete" and _verdict(conn, pid) == "applied"
    finally:
        conn.close()


def test_hooks_join_the_caller_transaction_and_a_failing_hook_breaks_nothing(ws, monkeypatch):
    d = ws()
    conn = db(d)
    try:
        conn.execute("BEGIN")
        planning_policy.fresh_snapshot(conn, _snap({"todoist": [PERMIT]}), T0, ccfg=cconfig.parse(CCFG))
        conn.execute("ROLLBACK")                                               # nothing was committed by the hooks
        assert conn.execute("SELECT count(*) FROM sqlite_master WHERE name LIKE 'planning_dates_%' "
                            "OR name LIKE 'planning_policy_%'").fetchone()[0] == 0

        def boom(*a, **k):
            conn.execute("CREATE TABLE IF NOT EXISTS planning_dates_partial (x)")
            raise RuntimeError("synthetic")
        monkeypatch.setattr(planning_dates, "observe", boom)
        pid = _executed(conn)
        t101 = dict(task("101", "2026-11-30"), fp="fedcba9876543210")
        out = planning_policy.fresh_snapshot(conn, _snap({"todoist": [t101]}), T0, ccfg=cconfig.parse(CCFG))
        assert out["dates"] == "error:RuntimeError" and out["verify"] == "ok" and _verdict(conn, pid) == "applied"
        assert conn.execute("SELECT count(*) FROM sqlite_master WHERE name = 'planning_dates_partial'").fetchone()[0] == 0
    finally:
        conn.close()


def test_judge_tick_calls_the_policy_hooks_in_collect():
    src = (REPO / "ruby" / "judge_tick.py").read_text(encoding="utf-8")
    c = src.index("commitments.observe(self.conn")
    f = src.index("planning_policy.fresh_snapshot(self.conn, snap")
    h = src.index("handling.settle(self.conn")
    assert c < f < h
    assert judge_tick.planning_policy is planning_policy
    tree = ast.parse((REPO / "ruby" / "planning_policy.py").read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert not names & {"steering", "planning_learn"}         # the learn store stays behind ruby.steering
