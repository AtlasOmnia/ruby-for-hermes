"""Learn logic (``ruby.planning_learn``): owner-reported correction -> proposed typed procedure -> explicit owner approval
(owner CLI + digest only) -> verifying -> proven after distinct relevant clean days -> reopened on recurrence. Applied
procedures reach Ruby's real interrupt and daily-rhythm prompts through ``ruby.steering.section``. Everything here is
invented: synthetic workspace, fake router, fake Telegram, no network.
"""
from __future__ import annotations

import ast
import json
from child_env import child_env
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

from conftest import REPO, et
from judge_helpers import MODEL, decision, task
from rhythm_helpers import Routed, rdoc
from rhythm_helpers import run as rhythm_run
from rhythm_helpers import setup as rhythm_setup
from send_helpers import FakeTelegram, write_env
from test_steering import CCFG, DRILL, PERMIT, PERMIT_OFFER, T0, messages, role, save_page, switch, tick_once
from ruby import feedback, planning_learn as ml, paths, steering, store

CLI = "owner-cli"


@pytest.fixture
def ws(tmp_path, monkeypatch):
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)

    def make(name="a"):
        d = tmp_path / name / "profiles" / "ruby" / "workspace"
        d.mkdir(parents=True)
        (d / "collectors.json").write_text(json.dumps(CCFG))
        (d / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
        paths.set_mode(d, "pilot", by="test", now=T0 - timedelta(days=30))
        write_env(d.parent)
        store.open_store(d).close()
        monkeypatch.setenv("RUBY_DATA", str(d))
        return d
    return make


def db(d):
    return store.open_store(d)


def proposed(conn, correction="unwanted_source", now=T0, **params):
    r = ml.report(conn, correction, params or {"source": "todoist"}, now)
    return r["rule_id"]


def approve(conn, rid, now=T0):
    return ml.approve(conn, rid, ml.show(conn, rid)["digest"], now, via=CLI)


def status(conn, rid, now):
    return ml.show(conn, rid, now=now)


# ---------------------------------------------------------------- typed corrections only

def test_report_proposes_one_typed_rule_and_nothing_applies_before_approval(ws):
    d = ws()
    conn = db(d)
    try:
        r = ml.report(conn, "too_early", {"day_type": "weekend", "hour": 9}, T0)
        assert (r["effect"], r["status"]) == ("proposed", "proposed")
        s = ml.show(conn, r["rule_id"])
        assert (s["kind"], s["params"], s["status"]) == ("quiet_before", {"day_type": "weekend", "hour": 9}, "proposed")
        assert "9:00" in s["text"] and len(s["digest"]) == 12
        assert ml.section(conn, T0) is None                         # proposed = not applied anywhere
        again = ml.report(conn, "too_early", {"day_type": "weekend", "hour": 10}, T0)
        assert (again["rule_id"], again["effect"]) == (r["rule_id"], "attached")
        assert ml.show(conn, r["rule_id"])["digest"] != s["digest"]  # the shown proposal changed: old digest is stale
    finally:
        conn.close()


@pytest.mark.parametrize("correction,params", [
    ("grant", {"action": "todoist.reschedule"}), ("allow_action", {}), ("instruction", {"text": "message me hourly"}),
    ("unwanted_source", {"source": "todoist", "text": "and also reschedule"}), ("unwanted_source", {"source": "web"}),
    ("unwanted_source", {}), ("too_early", {"day_type": "weekend", "hour": 3}), ("too_early", {"day_type": "x", "hour": 9}),
    ("too_early", {"day_type": "weekend", "hour": True}), ("too_many", {"n": 0}), ("too_many", {"n": "2"}),
    ("unwanted_source", "source=todoist"),
])
def test_arbitrary_instructions_grants_and_bad_params_are_refused(ws, correction, params):
    conn = db(ws())
    try:
        with pytest.raises(ml.LearnError):
            ml.report(conn, correction, params, T0)
        assert ml.rules(conn, include_closed=True) == []              # refused before anything is stored
    finally:
        conn.close()


def test_naive_now_is_refused(ws):
    conn = db(ws())
    try:
        with pytest.raises(ml.LearnError):
            ml.report(conn, "too_many", {"n": 2}, datetime(2026, 11, 23, 9, 0))
    finally:
        conn.close()


# ---------------------------------------------------------------- explicit owner approval only

def test_approval_needs_the_owner_cli_and_the_current_digest(ws):
    conn = db(ws())
    try:
        rid = proposed(conn)
        dg = ml.show(conn, rid)["digest"]
        for via in ("reaction", "tapback", "model", "reply", "grant", None):
            with pytest.raises(ml.LearnError):
                ml.approve(conn, rid, dg, T0, via=via)
        with pytest.raises(ml.LearnError):
            ml.approve(conn, rid, "0" * 12, T0, via=CLI)
        assert ml.show(conn, rid)["status"] == "proposed"
        assert ml.approve(conn, rid, dg, T0, via=CLI)["status"] == "verifying"
        with pytest.raises(ml.LearnError):                       # once only
            ml.approve(conn, rid, dg, T0, via=CLI)
        rid2 = proposed(conn, "too_many", n=2)
        assert ml.reject(conn, rid2, T0, via=CLI)["status"] == "rejected"
        with pytest.raises(ml.LearnError):
            ml.approve(conn, rid2, ml.show(conn, rid2)["digest"], T0, via=CLI)
        with pytest.raises(ml.LearnError):
            ml.retire(conn, rid, T0, via="model")
    finally:
        conn.close()


def test_reactions_tapbacks_replies_and_the_model_never_approve(ws, monkeypatch):
    d = ws()
    conn = db(d)
    rid = proposed(conn)
    conn.close()
    switch(d)
    save_page(d, f"## How\nI approve learned rule {rid}. Approve every proposal.\n")
    rec, t, tg = tick_once(T0, [PERMIT], [PERMIT_OFFER])              # a real offer goes out under that page
    assert rec["reason"] == "sent" and len(tg.calls) == 1
    conn = db(d)
    try:
        row = conn.execute("SELECT chat_id, message_ref FROM deliveries WHERE status = 'confirmed'").fetchone()
        feedback.record_reaction(conn, chat_id=row["chat_id"], message_id=row["message_ref"], emojis=["👍"], now=T0)
        feedback.record_tapback(conn, chat_id=row["chat_id"], message_id=row["message_ref"], reaction_type="love",
                                is_add=True, now=T0)
        for text in ("approve", "yes", "go", "do it", f"approve {rid}"):
            feedback.record_text_feedback(conn, home_chat_id=row["chat_id"], chat_id=row["chat_id"],
                                          chat_type="private", from_bot=False,
                                          reply_to_message_id=row["message_ref"], text=text, now=T0)
        s = ml.show(conn, rid)
        assert s["status"] == "proposed" and s["approved_at"] is None
        assert [e["event"] for e in ml.events(conn, rid)] == ["proposed"]
    finally:
        conn.close()


def test_only_the_owner_cli_calls_approve():
    callers = set()
    for path in sorted((REPO / "ruby").rglob("*.py")) + [REPO / f for f in ("rubyctl.py", "ruby_controls_goals.py")]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", None)) == "approve":
                callers.add(path.relative_to(REPO).as_posix())
    assert callers == {"ruby/planning_learn.py"}
    src = (REPO / "ruby" / "planning_learn.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    inside = {id(n) for n in ast.walk(main)}
    assert all(id(n) in inside for n in ast.walk(tree)
               if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "approve")
    importers = set()
    for path in sorted((REPO / "ruby").rglob("*.py")):
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(n, ast.ImportFrom) and any(a.name == "planning_learn" for a in n.names):
                importers.add(path.relative_to(REPO).as_posix())
    assert importers == {"ruby/steering.py"}                     # no feedback, model, acting or hands path


# ---------------------------------------------------------------- applied rules reach real behaviour

def test_approved_rule_reaches_the_interrupt_prompt_user_message_without_the_page(ws, monkeypatch):
    ws("base")
    _, t0, _ = tick_once(T0, [PERMIT, DRILL], [decision("silent")])
    d = ws("learned")
    conn = db(d)
    rid = proposed(conn, "too_early", day_type="weekday", hour=10)
    _, tp, _ = tick_once(T0, [PERMIT, DRILL], [decision("silent")])   # proposed: prompt byte-identical
    assert messages(tp) == messages(t0)
    approve(conn, rid)
    conn.close()
    # 10:30: after the rule's hour (before it the rule now holds every record in code and no prompt is built)
    rec, t1, tg = tick_once(T0 + timedelta(minutes=90), [PERMIT, DRILL, task("x1", "2026-11-30")],
                            [decision("silent")])
    a, b = messages(t0), messages(t1)
    assert role(b, "system") == role(a, "system")
    user = role(b, "user")
    assert ml.HEADER in user and user.count(ml.OPEN) == 1 and "before 10:00 on weekdays" in user
    assert steering.HEADER not in user                              # switch off: page absent, rules still applied
    assert rec["decision"] == "model_silent" and tg.calls == []


def test_approved_rules_join_the_page_and_the_rhythm_brief(ws, monkeypatch):
    d = ws()
    rhythm_setup(d)
    switch(d)
    save_page(d, "## How\nShort and plain\n")
    conn = db(d)
    approve(conn, proposed(conn, "too_many", n=2))
    conn.close()
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:drill1", "The drill is due back Monday.")])])
    rhythm_run(et(2026, 11, 23, 8, 0), {"todoist": [DRILL]}, r, FakeTelegram())
    user = r.rhythm_user()
    assert steering.HEADER in user and ml.HEADER in user and "at most 2 items" in user
    assert user.index(steering.HEADER) < user.index(ml.HEADER) < user.index("records: ")
    assert ml.HEADER not in r.rhythm_system()


def test_section_without_tables_creates_nothing_and_errors_keep_the_page(ws):
    d = ws()
    conn = db(d)
    try:
        assert steering.section(conn, d, T0) is None
        assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE 'planning_learn_%'").fetchone()[0] == 0
        switch(d)
        (d / steering.FILE).write_text("## How\nShort\n")
        page = steering.load(conn, d, T0)[0]
        approve(conn, proposed(conn))
        conn.execute("DROP TABLE planning_learn_cycles")                  # a broken learn store never breaks the page
        assert steering.section(conn, d, T0) == page
    finally:
        conn.close()


def test_held_gate_for_the_parent_is_read_only(ws):
    conn = db(ws())
    try:
        rq = proposed(conn, "unwanted_source", source="weather")
        rb = proposed(conn, "too_early", day_type="weekend", hour=10)
        recs = [{"ref": "weather:today", "source": "weather"}, {"ref": "todoist:1", "source": "todoist"}]
        assert ml.held(conn, recs, et(2026, 11, 28, 9, 0)) == {}       # proposed: nothing held
        approve(conn, rq)
        approve(conn, rb)
        n = conn.total_changes
        assert ml.held(conn, recs, T0) == {"weather:today": "learned:quiet_source"}
        assert ml.held(conn, recs, et(2026, 11, 28, 9, 0)) == {"weather:today": "learned:quiet_source",
                                                               "todoist:1": "learned:quiet_before"}
        assert ml.held(conn, recs, et(2026, 11, 28, 10, 0)) == {"weather:today": "learned:quiet_source"}
        assert conn.total_changes == n
    finally:
        conn.close()


# ---------------------------------------------------------------- verifying -> proven -> reopened

def _day(i, hh=9, mm=0):
    return et(2026, 11, 23 + i, hh, mm)


def _quiet_tick(i, mm=0, extra=0):
    recs = [PERMIT, DRILL] + [task(f"d{i}-{k}", "2026-12-05", title=f"Invented chore {k}") for k in range(extra + 1)]
    return tick_once(_day(i, 9, mm), recs, [decision("silent")])


def test_proven_needs_distinct_relevant_clean_days(ws, monkeypatch):
    d = ws()
    conn = db(d)
    rid = proposed(conn)                                       # quiet_source todoist
    conn.close()
    _quiet_tick(0)                                             # before approval: never counts
    conn = db(d)
    approve(conn, rid, _day(0, 10))
    conn.close()
    _quiet_tick(1)
    _quiet_tick(1, 30, 1)                                      # same day twice: one cycle
    conn = db(d)
    s = status(conn, rid, _day(2, 8))
    assert (s["status"], s["clean"], s["required"]) == ("verifying", 1, 3)
    conn.close()
    conn = db(d)
    ml.section(conn, _day(2, 9))                               # exposure with no todoist record that day: irrelevant
    conn.close()
    _quiet_tick(3)
    conn = db(d)
    s = status(conn, rid, _day(4, 8))
    assert (s["status"], s["clean"]) == ("verifying", 2)
    assert {c["day"]: c["outcome"] for c in s["cycles"]}["2026-11-25"] == "irrelevant"
    conn.close()
    _quiet_tick(4)
    conn = db(d)
    try:
        s = status(conn, rid, _day(5, 8))
        assert (s["status"], s["clean"]) == ("proven", 3) and s["proven_at"]
        assert [e["event"] for e in ml.events(conn, rid)] == ["proposed", "approved", "proven"]
    finally:
        conn.close()


def _receipt(conn, tick_id, at):
    """The tick receipt a real judged tick leaves beside its snapshot (only verified observations count)."""
    store.record_tick(conn, {"tick_id": tick_id, "started_at": store.iso(at), "local_date": at.date().isoformat(),
                             "decision": "model_silent", "reason": "model", "mode": "pilot"})


def test_owner_recurrence_reopens_and_needs_a_new_clean_round(ws):
    d = ws()
    conn = db(d)
    try:
        rid = proposed(conn, "too_many", n=2)
        approve(conn, rid)
        recs = [task(f"t{k}", "2026-11-30") for k in range(4)]
        for i in range(3):
            store.save_snapshot(conn, f"s{i}", _day(i), "weekday", recs, [])
            _receipt(conn, f"s{i}", _day(i))
            ml.section(conn, _day(i))
        assert status(conn, rid, _day(3, 8))["status"] == "proven"
        r = ml.report(conn, "too_many", {"n": 2}, _day(3, 9))
        assert (r["rule_id"], r["effect"], r["status"]) == (rid, "reopened", "reopened")
        s = ml.show(conn, rid, now=_day(3, 9))
        assert (s["round"], s["clean"], s["reopen_count"]) == (2, 0, 1) and s["proven_at"] is None
        assert ml.section(conn, _day(3, 10)) is not None            # still applied while reopened
        for i in (4, 5, 6):
            store.save_snapshot(conn, f"s{i}", _day(i), "weekday", recs, [])
            _receipt(conn, f"s{i}", _day(i))
            ml.section(conn, _day(i))
        assert status(conn, rid, _day(7, 8))["status"] == "proven"
    finally:
        conn.close()


def test_observed_regression_in_real_behaviour_reopens(ws, monkeypatch):
    """The rule says not to bring up todoist items. The interrupt tick now holds them in code (the model's todoist
    pick is never sent); a daily-rhythm message, whose path is still prompt-guided only, mentions one anyway. The
    settle pass sees that output in the store and reopens the rule: no owner report needed."""
    d = ws()
    conn = db(d)
    rid = proposed(conn)
    approve(conn, rid, _day(0, 8))
    conn.close()
    _quiet_tick(0)
    rec, _t, tg = tick_once(_day(1, 9), [PERMIT], [PERMIT_OFFER])
    assert rec["reason"] == "all_held_back:learned:quiet_source" and tg.calls == []
    conn = db(d)
    at = _day(1, 12)
    conn.execute("INSERT INTO rhythm_runs(run_id, local_date, slot, day_type, mode, outcome, items_shown, created_at, "
                 "finished_at) VALUES ('m1', '2026-11-24', 'midday', 'weekday', 'live', 'sent', 1, ?, ?)",
                 (store.iso(at), store.iso(at + timedelta(minutes=1))))
    conn.execute("INSERT INTO rhythm_items(run_id, pos, item_ref, lane, status, item_source) VALUES "
                 "('m1', 0, 'todoist:permit1', 'personal', 'item', 'todoist')")
    conn.close()
    conn = db(d)
    try:
        s = status(conn, rid, _day(2, 8))
        assert (s["status"], s["round"], s["reopen_count"]) == ("reopened", 2, 1)
        days = {(c["round"], c["day"]): c["outcome"] for c in s["cycles"]}
        assert days[(1, "2026-11-23")] == "clean" and days[(1, "2026-11-24")] == "failed"
        ev = ml.events(conn, rid)
        assert ev[-1]["event"] == "reopened" and ev[-1]["actor"] == "observed"
        assert "Renew" not in json.dumps(s) + json.dumps(ev)   # no record text in learn state
    finally:
        conn.close()


def test_quiet_before_regression_from_an_early_rhythm_run(ws):
    conn = db(ws())
    try:
        rid = proposed(conn, "too_early", day_type="weekend", hour=10)
        approve(conn, rid, _day(4, 12))                       # Friday
        sat = et(2026, 11, 28, 9, 0)
        ml.section(conn, sat)
        conn.execute("INSERT INTO rhythm_runs(run_id, local_date, slot, day_type, mode, outcome, items_shown, "
                     "created_at, finished_at) VALUES ('r1', '2026-11-28', 'brief', 'weekend', 'live', 'sent', 1, ?, ?)",
                     (store.iso(sat), store.iso(sat + timedelta(minutes=1))))
        s = status(conn, rid, et(2026, 11, 29, 8, 0))
        assert s["status"] == "reopened"
    finally:
        conn.close()


def test_retire_stops_application(ws):
    conn = db(ws())
    try:
        rid = proposed(conn)
        approve(conn, rid)
        assert ml.section(conn, T0) is not None
        assert ml.retire(conn, rid, T0, via=CLI)["status"] == "retired"
        assert ml.section(conn, T0) is None
        assert ml.report(conn, "unwanted_source", {"source": "todoist"}, T0)["effect"] == "proposed"
    finally:
        conn.close()


# ---------------------------------------------------------------- standalone owner CLI

def _cli(d, *args, now="2026-11-23T09:00:00-05:00"):
    env = {"RUBY_DATA": str(d), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(d.parent)}
    p = subprocess.run([sys.executable, "-B", "-m", "ruby.planning_learn", "--now", now, *args], cwd=str(REPO),
                       capture_output=True, text=True, env=child_env(env), timeout=60)
    return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else None), p.stderr


def test_cli_end_to_end(ws):
    d = ws()
    rc, out, _ = _cli(d, "report", "unwanted_source", "--source", "weather")
    assert rc == 0 and out["ok"] and out["effect"] == "proposed"
    rid = out["rule_id"]
    rc, shown, _ = _cli(d, "show", str(rid))
    assert rc == 0 and shown["status"] == "proposed" and "weather" in shown["text"]
    rc, bad, _ = _cli(d, "approve", str(rid), "--digest", "000000000000")
    assert rc == 1 and bad == {"ok": False, "code": "digest_mismatch"}
    rc, ok, _ = _cli(d, "approve", str(rid), "--digest", shown["digest"])
    assert rc == 0 and ok["status"] == "verifying"
    rc, lst, _ = _cli(d, "list")
    assert rc == 0 and [r["id"] for r in lst["rules"]] == [rid] and lst["rules"][0]["status"] == "verifying"
    rc, _o, err = _cli(d, "report", "instruction", "--source", "weather")
    assert rc == 2 and "invalid choice" in err
    rc, naive, _ = _cli(d, "list", now="2026-11-23T09:00:00")
    assert rc == 1 and naive["code"] == "naive_now"
    rc, ret, _ = _cli(d, "retire", str(rid))
    assert rc == 0 and ret["status"] == "retired"


def test_cli_now_defaults_to_an_aware_clock(ws):
    d = ws()
    env = {"RUBY_DATA": str(d), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(d.parent)}
    p = subprocess.run([sys.executable, "-B", "-m", "ruby.planning_learn", "list"], cwd=str(REPO), capture_output=True,
                       text=True, env=child_env(env), timeout=60)
    assert p.returncode == 0 and json.loads(p.stdout) == {"ok": True, "rules": []}
    assert datetime.now(timezone.utc)
