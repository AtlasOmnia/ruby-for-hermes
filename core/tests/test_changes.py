"""S14 (spec §17): change observation over Ruby's own tick snapshots (``ruby.changes``, dream stage ``observe``) and
the ``deferrals`` record feature (``changes.annotate``; ``judge.json`` ``deferrals: observe | hint``).

A deferral = the due day moved later while the recorded due day was no later than ``grace_days`` after the day Ruby
last saw the item. Only non-recurring personal / business Todoist records are tracked; the tables are text-free. Every
record is invented; time is injected.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta

import pytest

from acting_helpers import rec
from conftest import et
from ruby import acting, changes, cooldown, dream, judge, snapshot, store, wake
from ruby.collectors import base

D0 = et(2026, 11, 23, 10, 0)    # Monday
DAY = timedelta(days=1)
NOW = et(2026, 12, 3, 0, 30)   # the night the stage runs (after every snapshot below)
OBS = dict(changes.DEFAULTS)


def task(tid, due, **kw):
    kw.setdefault("overdue", False)
    return rec(tid, f"Invented task {tid}", due, **kw)


def snap(conn, at, records, tick=None):
    store.save_snapshot(conn, tick or f"t-{at.isoformat()}", at, "weekday", records, [])


def observe(conn, now=NOW, **cfg):
    conn.execute("BEGIN IMMEDIATE")
    try:
        out = changes.observe(conn, {**OBS, **cfg}, now)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return out


def hist(conn, ref):
    r = conn.execute("SELECT * FROM item_history WHERE ref = ?", (ref,)).fetchone()
    return dict(r) if r else None


def selfc(conn, kind=None):
    q = "SELECT * FROM self_changes" + (" WHERE change_kind = ?" if kind else "") + " ORDER BY local_date"
    return [dict(r) for r in conn.execute(q, (kind,) if kind else ())]


@pytest.fixture
def conn(data_dir):
    c = store.open_store(data_dir)
    yield c
    c.close()


# ---------- the diff rules ----------

def test_push_of_a_due_task_is_one_deferral(conn):
    snap(conn, D0, [task(1, "2026-11-23")])
    snap(conn, D0 + timedelta(hours=4), [task(1, "2026-11-25")])
    out = observe(conn)
    h = hist(conn, "todoist:1")
    assert (out["deferrals"], h["deferrals"], h["last_due"]) == (1, 1, "2026-11-25")
    assert h["last_deferred_at"] == store.iso(D0 + timedelta(hours=4))
    assert [(r["change_kind"], r["actor"], r["events"], r["items"]) for r in selfc(conn)] == \
        [("todoist.due_later", "outside", 1, 1)]


def test_earlier_move_is_not_a_deferral(conn):
    snap(conn, D0, [task(1, "2026-11-25")])
    snap(conn, D0 + DAY, [task(1, "2026-11-24")])
    observe(conn)
    assert hist(conn, "todoist:1")["deferrals"] == 0
    assert [r["change_kind"] for r in selfc(conn)] == ["todoist.due_earlier"]


def test_early_replanning_beyond_grace_is_not_a_deferral(conn):
    snap(conn, D0, [task(1, "2026-11-30")])          # due a week out: moving it is replanning, not avoidance
    snap(conn, D0 + DAY, [task(1, "2026-12-04")])
    observe(conn)
    assert hist(conn, "todoist:1")["deferrals"] == 0
    assert [r["change_kind"] for r in selfc(conn)] == ["todoist.due_later"]   # still a self-change


def test_push_the_evening_before_counts_within_grace(conn):
    snap(conn, D0, [task(1, "2026-11-24")])           # due tomorrow (grace_days 1)
    snap(conn, D0 + timedelta(hours=10), [task(1, "2026-11-27")])
    observe(conn)
    assert hist(conn, "todoist:1")["deferrals"] == 1


def test_push_beyond_the_window_disappears_and_returns_later(conn):
    """SPEC-PREP F3: the item vanishes from the 48 h window and comes back with a later date."""
    snap(conn, D0, [task(1, "2026-11-23")])
    snap(conn, D0 + DAY, [])
    snap(conn, D0 + 2 * DAY, [])
    snap(conn, D0 + 6 * DAY, [task(1, "2026-11-30")])
    observe(conn)
    assert hist(conn, "todoist:1")["deferrals"] == 1


def test_one_task_deferred_on_four_days_counts_four(conn):
    """SPEC-PREP F2: one task pushed every day -> 4 (the 0.13 bulk-reschedule miner saw nothing)."""
    for i in range(5):
        snap(conn, D0 + i * DAY, [task(1, (D0 + (i + 1) * DAY).date().isoformat() if i else "2026-11-23")])
    out = observe(conn)
    assert out["deferrals"] == 4 and hist(conn, "todoist:1")["deferrals"] == 4


def test_recurring_on_either_side_is_skipped(conn):
    snap(conn, D0, [task(1, "2026-11-23", recurring=True), task(2, "2026-11-23")])
    snap(conn, D0 + DAY, [task(1, "2026-11-24", recurring=True), task(2, "2026-11-24", recurring=True)])
    out = observe(conn)
    assert hist(conn, "todoist:1") is None                  # never tracked
    assert hist(conn, "todoist:2")["deferrals"] == 0         # became recurring: completing it advanced the date
    assert out["skipped"]["recurring"] == 2 and out["deferrals"] == 0


def test_work_local_only_pointer_only_reminders_and_unknown_recurrence_are_not_tracked(conn):
    work = rec(10, "Invented work item", "2026-11-23", lane="work", overdue=False)
    assert "recurring" not in work
    lo = {**task(11, "2026-11-23"), "local_only": True}
    po = {**task(12, "2026-11-23"), "pointer_only": True}
    unknown = {k: v for k, v in task(13, "2026-11-23").items() if k != "recurring"}
    rem = base.record("personal", "reminders", "reminders:1", "2026-11-23T15:00:00+00:00", title="Invented chore",
                      due="2026-11-23", overdue=False, list="Home")
    calr = base.record("personal", "calendar", "cal:1", "2026-11-23T15:00:00+00:00", title="Invented event",
                       start="2026-11-23T10:00:00-05:00")
    before = [work, lo, po, unknown, rem, calr]
    after = [{**r, "due": "2026-11-25"} for r in before]
    snap(conn, D0, before)
    snap(conn, D0 + DAY, after)
    out = observe(conn)
    assert conn.execute("SELECT count(*) FROM item_history").fetchone()[0] == 0
    assert out["skipped"] == {"calendar": 1, "local_only": 1, "pointer_only": 1, "recurrence_unknown": 1,
                              "reminders": 1, "work": 1}
    assert selfc(conn) == []


def test_move_executed_by_hands_is_a_ruby_move_not_a_deferral(conn):
    snap(conn, D0, [task(1, "2026-11-23")])
    pid = acting.create_proposal(conn, kind="judge", action_type="todoist.reschedule", level="act",
                                 plan=[{"id": "1", "seen": "0" * 16, "due_date": "2026-11-26"}],
                                 origin_lane="personal", offer_id=None, now=D0 + timedelta(hours=1),
                                 evidence_sources=["todoist"])   # S17: act needs clean (internal) provenance
    conn.execute("UPDATE proposals SET status = 'executed', executed_at = ? WHERE id = ?",
                 (store.iso(D0 + timedelta(hours=1)), pid))
    snap(conn, D0 + timedelta(hours=2), [task(1, "2026-11-26")])
    out = observe(conn)
    h = hist(conn, "todoist:1")
    assert (h["deferrals"], h["ruby_moves"], out["ruby_moves"]) == (0, 1, 1)
    assert [(r["change_kind"], r["actor"]) for r in selfc(conn)] == [("todoist.due_later", "ruby")]


def test_sweep_counts_once_and_no_per_item_count(conn):
    snap(conn, D0, [task(i, "2026-11-23") for i in range(12)])
    snap(conn, D0 + timedelta(hours=3), [task(i, "2026-11-26") for i in range(12)])
    out = observe(conn)
    assert (out["sweeps"], out["deferrals"]) == (1, 0)
    assert conn.execute("SELECT max(deferrals) FROM item_history").fetchone()[0] == 0
    row = selfc(conn, "todoist.due_later")[0]
    assert (row["events"], row["items"]) == (1, 12)       # a sweep is exactly bulk work: it stays a self-change


def test_priority_and_project_changes_are_counted_text_free(conn):
    snap(conn, D0, [task(1, "2026-11-30")])
    moved = {**task(1, "2026-11-30", priority="p1"), "project": "Garage"}
    snap(conn, D0 + DAY, [moved])
    observe(conn)
    kinds = sorted(r["change_kind"] for r in selfc(conn))
    assert kinds == ["todoist.priority_changed", "todoist.project_changed"]
    assert hist(conn, "todoist:1")["last_group"] == changes.group_hash("Garage")


# ---------- exactly once, catch-up, bounds ----------

def test_second_run_adds_nothing(conn):
    snap(conn, D0, [task(1, "2026-11-23")])
    snap(conn, D0 + DAY, [task(1, "2026-11-24")])
    observe(conn)
    again = observe(conn)
    assert (again["snapshots"], again["deferrals"]) == (0, 0)
    assert hist(conn, "todoist:1")["deferrals"] == 1 and selfc(conn)[0]["events"] == 1


def test_crash_inside_the_transaction_rolls_everything_back(conn, monkeypatch):
    snap(conn, D0, [task(1, "2026-11-23")])
    snap(conn, D0 + DAY, [task(1, "2026-11-24")])
    real = conn.execute

    class Boom(Exception):
        pass

    def exploding(sql, *a):
        if sql.startswith("INSERT INTO change_state"):
            raise Boom()
        return real(sql, *a)

    wrapped = type("C", (), {"execute": staticmethod(exploding)})()
    with pytest.raises(Boom):
        conn.execute("BEGIN IMMEDIATE")
        try:
            changes.observe(wrapped, OBS, NOW)
        finally:
            conn.execute("ROLLBACK")
    assert conn.execute("SELECT count(*) FROM item_history").fetchone()[0] == 0
    assert selfc(conn) == [] and conn.execute("SELECT count(*) FROM change_state").fetchone()[0] == 0
    assert observe(conn)["deferrals"] == 1 and hist(conn, "todoist:1")["deferrals"] == 1


def test_skipped_night_is_caught_up_and_max_snapshots_leaves_the_rest(conn):
    for i in range(14):
        snap(conn, D0 + i * timedelta(hours=12), [task(1, "2026-11-23")])
    first = observe(conn, max_snapshots=10)
    assert (first["snapshots"], first["remaining"]) == (10, True)
    second = observe(conn, max_snapshots=10)
    assert (second["snapshots"], second["remaining"]) == (4, False)


def test_no_snapshots_and_forgotten_rows(conn):
    out = observe(conn)
    assert out["no_snapshots"] is True and out["snapshots"] == 0
    conn.execute("INSERT INTO item_history(ref, source, lane, first_seen, last_seen) VALUES "
                 "('todoist:9', 'todoist', 'personal', ?, ?)", (store.iso(NOW - 120 * DAY), store.iso(NOW - 91 * DAY)))
    assert observe(conn)["forgotten"] == 1 and hist(conn, "todoist:9") is None


def test_tables_are_text_free(conn):
    cols = {t: [r[1] for r in conn.execute(f"PRAGMA table_info({t})")] for t in ("item_history", "self_changes",
                                                                                 "change_state")}
    assert tuple(cols["item_history"]) == changes.HISTORY_COLUMNS
    assert tuple(cols["self_changes"]) == changes.SELF_CHANGE_COLUMNS
    assert cols["change_state"] == ["id", "watermark", "updated_at"]
    titled = [{**task(i, "2026-11-23", priority="p2"), "title": "A very long invented task title " * 4,
               "project": "An invented project name that is long"} for i in range(1, 4)]
    snap(conn, D0, titled)
    snap(conn, D0 + DAY, [{**r, "due": "2026-11-24", "project": "Another project"} for r in titled])
    observe(conn)
    for t in ("item_history", "self_changes"):
        for row in conn.execute(f"SELECT * FROM {t}"):
            for v in tuple(row):
                assert not isinstance(v, str) or len(v) <= changes.MAX_VALUE_CHARS, (t, v)
                assert not isinstance(v, str) or "invented" not in v.casefold()


# ---------- the record feature ----------

def jcfg(**over):
    return judge.parse_config(over)


def deferred_store(conn, n=3, last=None):
    conn.execute("INSERT INTO item_history(ref, source, lane, first_seen, last_seen, last_due, deferrals, "
                 "last_deferred_at) VALUES ('todoist:1', 'todoist', 'personal', ?, ?, '2026-12-03', ?, ?)",
                 (store.iso(D0), store.iso(NOW), n, store.iso(last or NOW - DAY)))


def test_observe_mode_leaves_records_untouched(conn):
    deferred_store(conn)
    recs = [task(1, "2026-12-03")]
    assert changes.annotate(conn, recs, jcfg(), NOW, shadow=False) is recs
    assert judge.DEFAULTS["deferrals"] == "observe"


def test_hint_mode_adds_the_count_at_or_above_min(conn):
    deferred_store(conn, n=3)
    recs = [task(1, "2026-12-03"), task(2, "2026-12-03")]
    out = changes.annotate(conn, recs, jcfg(deferrals="hint"), NOW, shadow=False)
    assert out[0]["deferrals"] == 3 and "deferrals" not in out[1] and "deferrals" not in recs[0]
    assert snapshot.decision_hash(out) == snapshot.decision_hash(recs)       # not a decision field
    assert wake.record_hash(out[0]) == wake.record_hash(recs[0])
    assert changes.annotate(conn, recs, jcfg(deferrals="hint", deferral_min=4), NOW, shadow=False)[0] == recs[0]


def test_hint_withheld_when_stale(conn):
    deferred_store(conn, n=5, last=NOW - 22 * DAY)
    assert "deferrals" not in changes.annotate(conn, [task(1, "2026-12-03")], jcfg(deferrals="hint"), NOW,
                                               shadow=False)[0]


def _offer(conn, r, at, *, shadow=False):
    oid = store.create_offer(conn, tag="R1", lane="personal", item_ref=r["ref"], text="x", now=at, shadow=shadow,
                             tick_id=f"k-{at.isoformat()}")
    cooldown.record(conn, tick_id=f"k-{at.isoformat()}", offer_id=oid, item=r, trigger=None, records=[r], now=at,
                    shadow=shadow)
    return oid


def test_hint_withheld_under_the_generic_cooldown_and_mute(conn):
    """Decision 7 superseded: no S14-specific re-offer guard — the generic per-topic cooldown / mute decides."""
    deferred_store(conn, n=3)
    r = task(1, "2026-12-30")          # far enough out that no deadline bucket escalates meanwhile
    cfg = jcfg(deferrals="hint")
    oid = _offer(conn, r, NOW - DAY)
    assert "deferrals" not in changes.annotate(conn, [r], cfg, NOW, shadow=False)[0]    # cooldown (3 days)
    assert changes.annotate(conn, [r], cfg, NOW, shadow=True)[0]["deferrals"] == 3      # live and shadow never mix
    assert changes.annotate(conn, [r], cfg, NOW + 3 * DAY, shadow=False)[0]["deferrals"] == 3   # cooldown over
    store.set_feedback(conn, oid, "not_useful", NOW)
    assert "deferrals" not in changes.annotate(conn, [r], cfg, NOW + 3 * DAY, shadow=False)[0]  # muted 14 days
    assert changes.muted(conn, "todoist:1", NOW + 3 * DAY, 14)
    later = NOW + 15 * DAY
    deferred_conn_refresh = conn.execute("UPDATE item_history SET last_deferred_at = ?", (store.iso(later - DAY),))
    assert deferred_conn_refresh.rowcount == 1
    assert changes.annotate(conn, [r], cfg, later, shadow=False)[0]["deferrals"] == 3   # mute lifted only by time
    assert not changes.muted(conn, "todoist:1", later, 14)


def test_work_and_local_only_records_are_never_annotated(conn):
    deferred_store(conn, n=9)
    cfg = jcfg(deferrals="hint")
    for r in ({**task(1, "2026-12-03"), "lane": "work"}, {**task(1, "2026-12-03"), "local_only": True},
              {**task(1, "2026-12-03"), "pointer_only": True}, task(1, "2026-12-03", recurring=True)):
        assert "deferrals" not in changes.annotate(conn, [r], cfg, NOW, shadow=False)[0]


# ---------- read-out: rubyctl deferrals + metrics ----------

def _ctl(data_dir, *args):
    import os
    import subprocess
    import sys
    from conftest import REPO
    env = {**os.environ, "RUBY_DATA": str(data_dir), "RUBY_NOW": NOW.isoformat()}
    env.pop("HERMES_HOME", None)
    return subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "deferrals", *args, "--data-dir", str(data_dir)],
                          capture_output=True, text=True, env=env, cwd=REPO, timeout=60)


def test_rubyctl_deferrals_readout(data_dir):
    out = _ctl(data_dir)
    assert out.returncode == 0 and "tracked 0" in out.stdout and "no observe stage has run yet" in out.stdout
    assert not (data_dir / "ruby.db").exists()                   # read-only: no store created
    conn = store.open_store(data_dir)
    for i in range(4):
        snap(conn, D0 + i * DAY, [task(1, (D0 + (i + 1) * DAY).date().isoformat() if i else "2026-11-23"),
                                  task(2, "2026-12-20")])
    counts = observe(conn)
    conn.execute("INSERT INTO dream_stages(night, stage, status, started_at, finished_at, counts) VALUES "
                 "('2026-12-02', 'observe', 'done', ?, ?, ?)", (store.iso(NOW), store.iso(NOW), json.dumps(counts)))
    conn.close()
    out = _ctl(data_dir)
    assert out.returncode == 0, out.stderr
    assert "deferrals mode observe (deferral_min 3): tracked 2, at or above 1" in out.stdout
    assert "todoist:1" in out.stdout and ">=min" in out.stdout and "Invented task" not in out.stdout
    assert "last observe 2026-12-02 done: snapshots 4, deferrals 3" in out.stdout
    titled = _ctl(data_dir, "--titles")
    assert "Invented task 1" in titled.stdout
    doc = json.loads(_ctl(data_dir, "--json").stdout)
    assert (doc["tracked"], doc["at_or_above"], doc["mode"]) == (2, 1, "observe")
    assert doc["items"][0]["ref"] == "todoist:1" and "title" not in doc["items"][0]


def test_metrics_changes_section_is_counts_only(data_dir):
    from ruby import paths, rollup
    conn = store.open_store(data_dir)
    snap(conn, D0, [task(1, "2026-11-23")])
    snap(conn, D0 + DAY, [task(1, "2026-11-24")])
    counts = observe(conn)
    conn.execute("INSERT INTO dream_stages(night, stage, status, started_at, finished_at, counts) VALUES "
                 "('2026-12-02', 'observe', 'done', ?, ?, ?)", (store.iso(NOW), store.iso(NOW), json.dumps(counts)))
    m = rollup.build(conn, NOW, paths.load_config(data_dir), hold=False, jcfg=judge.parse_config({}))["changes"]
    assert m == {"mode": "observe", "tracked": 1, "at_or_above": 0, "deferral_min": 3, "night": "2026-12-02",
                 "status": "done", "deferrals": 1, "sweeps": 0, "ruby_moves": 0, "skipped": {}}
    assert rollup.build(conn, NOW, paths.load_config(data_dir), hold=False)["changes"]["mode"] == "observe"
    conn.close()


# ---------- config + dream stage ----------

def test_judge_config_keys_and_ranges():
    cfg = judge.parse_config({})
    assert (cfg["deferrals"], cfg["deferral_min"], cfg["deferral_recent_days"]) == ("observe", 3, 21)
    assert "deferral_reoffer_days" not in judge.DEFAULTS          # the generic cooldown replaces it
    for bad in ({"deferrals": "on"}, {"deferral_min": 0}, {"deferral_min": 21}, {"deferral_min": True},
                {"deferral_recent_days": 0}, {"deferral_reoffer_days": 14}):
        with pytest.raises(judge.ConfigError):
            judge.parse_config(bad)


def test_dream_config_observe_section():
    cfg = dream.parse_config({})
    assert dream.STAGES == ("replay", "consolidate", "observe", "learn", "connect", "prepare")
    assert cfg["stages"]["observe"] == {"enabled": True, "time_s": 60}
    assert cfg["observe"] == {"max_snapshots": 2000, "grace_days": 1, "sweep_min": 10, "forget_days": 90}
    for bad in ({"observe": {"nope": 1}}, {"observe": {"sweep_min": 1}}, {"observe": {"grace_days": 1.5}},
                {"observe": {"max_snapshots": True}}):
        with pytest.raises(dream.ConfigError):
            dream.parse_config(bad)


def test_observe_runs_as_a_dream_stage_between_consolidate_and_learn(data_dir):
    conn = store.open_store(data_dir)
    snap(conn, et(2026, 11, 23, 9), [task(1, "2026-11-23")])
    snap(conn, et(2026, 11, 23, 15), [task(1, "2026-11-25")])
    conn.close()
    from router_helpers import FakeClock
    res = dream.run(et(2026, 11, 24, 0, 30), calendar_fn=lambda n, d: [], clock=FakeClock().monotonic,
                    sleep=lambda s: None)
    conn = store.open_store(data_dir)
    rows = {r["stage"]: dict(r) for r in conn.execute("SELECT * FROM dream_stages WHERE night = '2026-11-23'")}
    order = [r["stage"] for r in conn.execute("SELECT stage FROM dream_stages WHERE night = '2026-11-23' ORDER BY id")]
    assert order.index("consolidate") < order.index("observe") < order.index("learn")
    assert rows["observe"]["status"] == "done" and json.loads(rows["observe"]["counts"])["deferrals"] == 1
    assert hist(conn, "todoist:1")["deferrals"] == 1 and res["outcome"] in ("done", "partial")
    conn.close()


def test_observe_stage_can_be_disabled(data_dir):
    (data_dir / "dream.json").write_text(json.dumps({"schema": "ruby-dream/v1",
                                                     "stages": {"observe": {"enabled": False}}}))
    conn = store.open_store(data_dir)
    snap(conn, et(2026, 11, 23, 9), [task(1, "2026-11-23")])
    snap(conn, et(2026, 11, 23, 15), [task(1, "2026-11-25")])
    conn.close()
    from router_helpers import FakeClock
    dream.run(et(2026, 11, 24, 0, 30), calendar_fn=lambda n, d: [], clock=FakeClock().monotonic, sleep=lambda s: None)
    conn = store.open_store(data_dir)
    row = conn.execute("SELECT status, reason FROM dream_stages WHERE night = '2026-11-23' AND stage = 'observe'"
                       ).fetchone()
    assert (row["status"], row["reason"]) == ("skipped", "disabled")
    assert conn.execute("SELECT count(*) FROM item_history").fetchone()[0] == 0
    conn.close()


def test_changes_module_has_no_delivery_or_acting_write_path():
    import ast
    from conftest import REPO
    src = (REPO / "ruby" / "changes.py").read_text()
    mods = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ImportFrom):
            mods.update(a.name for a in node.names)
            mods.add(node.module or "")
        elif isinstance(node, ast.Import):
            mods.update(a.name for a in node.names)
    assert not mods & {"sender", "asks", "digest", "digest_tick", "questions", "queue", "acting", "learned"}
    for word in ("set_level", "_write_level", "create_proposal", "sendMessage", "add_answer", "upsert_inferred"):
        assert word not in src
    assert not re.search(r"\bdrain", src)
