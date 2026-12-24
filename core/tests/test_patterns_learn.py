"""S13 learned need-patterns in use: judgment hints (bounded, top-K, offers record pattern ids), dream ``learn``
stage (idempotent, resumable, outcomes, missed-need mining on synthetic live histories, model proposals behind the
genericness validator), gym outcome learning with held-out isolation, the configurable pointer lane label, the offer
item view and ``rubyctl patterns``.

Every record is invented; router I/O goes through ``FakeTransport``; time is injected.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from acting_helpers import T0, queue_dirs, rec
from conftest import REPO, et
from judge_helpers import bill, cal, collectors, decision, make_router, posted_user_text, ready_script, task
from send_helpers import FakeTelegram, allow_work, write_env
from ruby import dream, feedback, paths, patterns, prompt, store, validate

NIGHT = "2026-11-26"                     # Thursday; reviewed day
FIRE = T0.replace(hour=1, minute=0)      # Friday 01:00 ET: inside that night's window
DAY = et(2026, 11, 26, 10, 0)


def overdue_pattern(**over):
    p = {"signals": [{"source": "todoist", "where": {"overdue": True}, "min_count": 2, "group_by": "project"}],
         "need_type": "overdue_pileup",
         "offer_shape": "point out the overdue tasks in one list and offer to spread them over the next days",
         "action_type": "todoist.reschedule", "lane_scope": ["personal", "business"]}
    p.update(over)
    return p


@pytest.fixture
def qroot(data_dir, tmp_path, monkeypatch):
    root = queue_dirs(tmp_path / "hands" / "workspace" / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    return root


@pytest.fixture
def pilot(data_dir, qroot):
    paths.set_mode(data_dir, "pilot", by="t", now=T0 - timedelta(days=30))
    write_env(data_dir.parent)
    return data_dir


def _tick(data, records, doc, now=T0, judge_cfg=None, extra=None):
    from ruby import tick
    from judge_helpers import MODEL
    ccfg = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
            **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
    (data / "collectors.json").write_text(json.dumps({**ccfg, **(extra or {})}))
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    if judge_cfg is not None:
        (data / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", **judge_cfg}))
    r, transport, c = make_router(ready_script(doc))
    tg = FakeTelegram()
    by_source: dict = {}
    for x in records:
        by_source.setdefault(x["source"], []).append(x)
    row = tick.run(now=now, collectors=collectors(by_source), judge_router=r, clock=c.monotonic, transport=tg)
    return row, tg, transport


def _overdue(n=3):
    return [rec(100 + i, f"Chore number {i}") for i in range(n)]


# ---------- judgment ----------

def test_tick_prompt_carries_top_patterns_and_offer_records_them(pilot):
    conn = store.open_store(pilot)
    pid = patterns.propose(conn, overdue_pattern(), origin="gym", now=T0, status="active")
    conn.close()
    records = _overdue(3) + [cal("e1", "2026-11-27T12:00:00-05:00", title="Team picnic")]
    doc = decision("offer", item_ref="todoist:100", text="Three chores in one list are overdue; want them spread out?",
                   trigger="overdue")
    row, tg, transport = _tick(pilot, records, doc)
    assert row["decision"] == "offer", row
    user = posted_user_text(transport)
    assert "LEARNED PATTERNS" in user and "overdue_pileup" in user
    assert user.index('ref="todoist:100"') < user.index('ref="cal:e1"')       # pattern-matched records first
    conn = store.open_store(pilot)
    oid = conn.execute("SELECT id FROM offers").fetchone()[0]
    assert [r[0] for r in conn.execute("SELECT pattern_id FROM offer_patterns WHERE offer_id = ?", (oid,))] == [pid]
    item = dict(conn.execute("SELECT * FROM export_v1_offer_items").fetchone())
    assert item == {"offer_id": oid, "item_ref": "todoist:100", "item_source": "todoist", "item_key": "100",
                    "pattern_ids": pid}
    conn.close()


def test_no_patterns_no_hint_section_and_order_unchanged():
    records = [task(1, "2026-11-23"), cal("e1", "2026-11-23T15:00:00-05:00")]
    p = prompt.build(records, T0, band="weekday", facts=[])
    user = p.messages[1]["content"]
    assert "LEARNED PATTERNS" not in user and user.index('ref="cal:e1"') < user.index('ref="todoist:1"')


def test_hint_budget_and_k_from_judge_config(data_dir):
    conn = store.open_store(data_dir)
    for i in range(8):
        patterns.propose(conn, overdue_pattern(signals=[{"source": "todoist", "min_count": 1,
                                                         "where": {"due_within_days": i + 1}}]),
                         origin="gym", now=T0, status="active")
    hits = patterns.match(conn, [task(1, "2026-11-27")], T0, k=8)
    conn.close()
    p = prompt.build([task(1, "2026-11-27")], T0, band="weekday", facts=[], hints=hits, hint_k=3, hint_chars=500)
    section = p.messages[1]["content"].split("LEARNED PATTERNS", 1)[1].split("records:", 1)[0]
    assert len(section) <= 600 and section.count("- P") <= 3 and len(p.pattern_refs) <= 3
    from ruby import judge
    cfg = judge.parse_config({"pattern_hints": 0})
    assert cfg["pattern_hints"] == 0
    with pytest.raises(judge.ConfigError):
        judge.parse_config({"pattern_hint_chars": 50_000})


# ---------- dream learn: outcomes ----------

def _offer(conn, ref, at, *, pids=(), label=None, shown=True, lane="personal"):
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane=lane, item_ref=ref, text="x", now=at,
                             band="weekday", item_source=ref.split(":")[0], item_key=ref.split(":", 1)[1])
    if shown:
        conn.execute("INSERT INTO deliveries(offer_id, transport, status, message_ref, attempted_at) "
                     "VALUES (?,?,?,?,?)", (oid, "telegram", "confirmed", str(oid), store.iso(at)))
    for pid in pids:
        patterns.link_offer(conn, oid, [pid])
    if label:
        store.set_feedback(conn, oid, label, at + timedelta(minutes=5))
    return oid


def _run_dream(data, *completions, sessions_fn=None):
    r, t, clock = make_router(ready_script(*completions))
    out = dream.run(FIRE, router=r, calendar_fn=lambda now, days: [], clock=clock.monotonic, sleep=clock.sleep,
                    sessions_fn=sessions_fn or (lambda since, until: []))
    return out, t


def _learn_counts(conn, night=NIGHT):
    row = conn.execute("SELECT status, counts FROM dream_stages WHERE night = ? AND stage = 'learn'",
                       (night,)).fetchone()
    return row["status"], json.loads(row["counts"])


def test_learn_strengthens_weakens_from_feedback_and_is_idempotent(data_dir):
    conn = store.open_store(data_dir)
    good = patterns.propose(conn, overdue_pattern(), origin="gym", now=DAY, status="active")
    bad = patterns.propose(conn, overdue_pattern(need_type="deadline_risk", action_type=None), origin="gym", now=DAY,
                           status="active")
    _offer(conn, "todoist:1", DAY, pids=[good], label="useful")
    _offer(conn, "todoist:2", DAY + timedelta(hours=1), pids=[bad], label="not_useful")
    _offer(conn, "todoist:3", DAY + timedelta(hours=2), pids=[bad])                      # shown, no reaction
    conn.close()
    out, _ = _run_dream(data_dir, {"patterns": []})
    assert out["outcome"] == "done", out
    conn = store.open_store(data_dir)
    status, counts = _learn_counts(conn)
    assert status == "done" and counts["evidence"] == {"useful": 1, "not_useful": 1, "ignored": 0, "missed": 0}
    g, b = patterns.get(conn, good), patterns.get(conn, bad)
    assert (g["useful"], b["not_useful"], b["ignored"]) == (1, 1, 0)
    # the same day learned again (forced re-run of the stage) never double counts
    conn.execute("DELETE FROM dream_stages WHERE stage = 'learn'")
    conn.execute("UPDATE dream_runs SET status = 'running'")
    conn.close()
    _run_dream(data_dir, {"patterns": []})
    conn = store.open_store(data_dir)
    assert patterns.get(conn, good)["useful"] == 1 and patterns.get(conn, bad)["not_useful"] == 1
    conn.close()


def test_confirmed_silence_is_weak_bounded_and_never_pattern_evidence(data_dir):
    conn = store.open_store(data_dir)
    pid = patterns.propose(conn, overdue_pattern(), origin="live", now=DAY)
    for i in range(12):
        _offer(conn, f"todoist:private-{i}", DAY, pids=[pid], label="no_reaction" if i else None)
    oid = _offer(conn, "calendar:private", DAY, pids=[pid], shown=False, label="no_reaction")
    conn.execute("INSERT INTO deliveries(offer_id, transport, status, attempted_at) VALUES (?,?,?,?)",
                 (oid, "native:test", "unconfirmed", store.iso(DAY)))
    cfg = dream.parse_config({})
    replay = dream.stage_replay(conn, NIGHT, cfg, FIRE)
    assert replay["kinds"]["calendar"]["score"] == 0.5
    weak = replay["kinds"]["todoist"]
    assert 0.5 < weak["score"] < 0.667 and weak["useful"] == weak["ignored"] == 0
    assert replay["weak_positive"] == weak["weak_positive"] == 12
    assert "private" not in json.dumps(replay)
    stage = dream.stage_learn(conn, NIGHT, cfg, FIRE, {"data": data_dir, "router": object()})
    stage["apply"]()
    assert not conn.execute("SELECT 1 FROM pattern_events").fetchone()
    assert patterns.get(conn, pid)["status"] == "candidate"
    store.set_feedback(conn, oid, "not_useful", FIRE, source="native_owner")
    assert dream.usefulness(conn, *dream._day(NIGHT))["calendar"]["score"] == 0.333
    conn.close()


def test_late_explicit_feedback_replaces_silence_and_corrects_prior_day(data_dir):
    conn = store.open_store(data_dir)
    pid = patterns.propose(conn, overdue_pattern(), origin="live", now=DAY)
    oid = _offer(conn, "todoist:1", DAY, pids=[pid], label="no_reaction")
    cfg = dream.parse_config({})

    def apply(day):
        dream.stage_learn(conn, day, cfg, FIRE, {"data": data_dir})["apply"]()

    apply(NIGHT)
    store.set_feedback(conn, oid, "not_useful", DAY + timedelta(days=1), source="chat")
    apply("2026-11-27")
    assert patterns.get(conn, pid)["not_useful"] == 1
    store.set_feedback(conn, oid, "tune", DAY + timedelta(days=1, hours=1), source="reply")
    store.set_feedback(conn, oid, "useful", DAY + timedelta(days=2), source="chat")
    store.set_feedback(conn, oid, "no_reaction", DAY + timedelta(days=2, hours=1))
    apply("2026-11-28")
    apply("2026-11-28")
    p = patterns.get(conn, pid)
    assert (p["useful"], p["not_useful"], p["ignored"]) == (1, 0, 0)
    k = dream.usefulness(conn, *dream._day(NIGHT))["todoist"]
    assert k["score"] == 0.667 and k["weak_positive"] == 0
    store.set_feedback(conn, oid, "tune", DAY + timedelta(days=3), source="chat")
    apply("2026-11-29")
    assert not conn.execute("SELECT 1 FROM pattern_events").fetchone()
    assert patterns.get(conn, pid)["useful"] == 0
    assert dream.usefulness(conn, *dream._day(NIGHT))["todoist"]["score"] == 0.5
    conn.close()


def test_learn_resumes_after_crash(data_dir, monkeypatch):
    conn = store.open_store(data_dir)
    pid = patterns.propose(conn, overdue_pattern(), origin="gym", now=DAY, status="active")
    _offer(conn, "todoist:1", DAY, pids=[pid], label="useful")
    conn.close()
    real = patterns.add_evidence
    calls = {"n": 0}

    def boom(*a, **k):
        calls["n"] += 1
        raise KeyboardInterrupt  # a real crash mid-stage (BaseException): the transaction rolls back

    monkeypatch.setattr(patterns, "add_evidence", boom)
    with pytest.raises(KeyboardInterrupt):
        _run_dream(data_dir, {"patterns": []})
    conn = store.open_store(data_dir)
    assert patterns.get(conn, pid)["useful"] == 0
    assert conn.execute("SELECT status FROM dream_stages WHERE stage = 'learn'").fetchone()[0] == "running"
    conn.close()
    monkeypatch.setattr(patterns, "add_evidence", real)
    out, _ = _run_dream(data_dir, {"patterns": []})
    assert out["outcome"] == "done"
    conn = store.open_store(data_dir)
    assert patterns.get(conn, pid)["useful"] == 1 and _learn_counts(conn)[0] == "done"
    conn.close()


def test_learn_proposes_from_useful_unpatterned_offer(data_dir):
    conn = store.open_store(data_dir)
    records = [bill("b1", "2026-11-28")]
    store.save_snapshot(conn, "tick-a", DAY - timedelta(minutes=1), "weekday", records, [])
    oid = _offer(conn, "bill:b1", DAY, label="useful")
    conn.execute("UPDATE offers SET tick_id = 'tick-a' WHERE id = ?", (oid,))
    conn.close()
    _run_dream(data_dir, {"patterns": []})
    conn = store.open_store(data_dir)
    rows = patterns.listing(conn, include_retired=True)
    assert len(rows) == 1 and rows[0]["need_type"] == "bill_due" and rows[0]["origin"] == "live"
    assert rows[0]["signals"][0]["source"] == "bills" and rows[0]["useful"] == 1
    assert "Water" not in json.dumps(rows)                                                # generic features only
    conn.close()


# ---------- dream learn: missed needs on synthetic live histories ----------

def _snap(conn, tick_id, at, records):
    store.save_snapshot(conn, tick_id, at, "weekday", records, [])


def test_missed_need_bulk_reschedule(data_dir):
    conn = store.open_store(data_dir)
    before = [rec(100 + i, f"Chore {i}", due="2026-11-20") for i in range(4)]
    after = [rec(100 + i, f"Chore {i}", due="2026-12-02", overdue=False) for i in range(4)]
    _snap(conn, "t-morning", DAY, before)
    _snap(conn, "t-evening", DAY + timedelta(hours=6), after)
    conn.close()
    _run_dream(data_dir, {"patterns": []})
    conn = store.open_store(data_dir)
    status, counts = _learn_counts(conn)
    assert counts["missed"]["rescheduled"] == 1 and counts["evidence"]["missed"] == 1
    (row,) = patterns.listing(conn, include_retired=True)
    assert row["need_type"] == "overdue_pileup" and row["missed"] == 1
    sig = row["signals"][0]
    assert sig["source"] == "todoist" and sig["group_by"] == "project" and sig["where"]["overdue"] is True
    assert sig["min_count"] == 3 and row["action_type"] == "todoist.reschedule"
    conn.close()


def test_rescheduling_ruby_already_offered_or_too_few_is_not_a_miss(data_dir):
    conn = store.open_store(data_dir)
    before = [rec(100 + i, f"Chore {i}", due="2026-11-20") for i in range(4)]
    after = [rec(100 + i, f"Chore {i}", due="2026-12-02", overdue=False) for i in range(4)]
    _snap(conn, "t1", DAY, before[:2])
    _snap(conn, "t2", DAY + timedelta(hours=6), after[:2])                    # only two moved: below bulk_min
    conn.close()
    _run_dream(data_dir, {"patterns": []})
    conn = store.open_store(data_dir)
    assert _learn_counts(conn)[1]["missed"]["rescheduled"] == 0
    conn.close()


def test_rescheduling_after_ruby_offer_is_not_a_miss(data_dir):
    conn = store.open_store(data_dir)
    before = [rec(100 + i, f"Chore {i}", due="2026-11-20") for i in range(4)]
    after = [rec(100 + i, f"Chore {i}", due="2026-12-02", overdue=False) for i in range(4)]
    _snap(conn, "t1", DAY, before)
    _offer(conn, "todoist:100", DAY + timedelta(hours=1))
    _snap(conn, "t2", DAY + timedelta(hours=6), after)
    conn.close()
    _run_dream(data_dir, {"patterns": []})
    conn = store.open_store(data_dir)
    assert _learn_counts(conn)[1]["missed"]["rescheduled"] == 0
    conn.close()


def test_missed_need_question_asked_elsewhere(data_dir):
    conn = store.open_store(data_dir)
    _snap(conn, "t1", DAY, [bill("b1", "2026-11-28", payee="Riverbend water utility")])
    conn.close()
    asked = [{"profile": "default", "id": "m1", "at": DAY + timedelta(hours=2),
              "text": "when is the riverbend water bill due again?"},
             {"profile": "default", "id": "m2", "at": DAY + timedelta(hours=3), "text": "what's for dinner"}]
    _run_dream(data_dir, {"patterns": []}, sessions_fn=lambda since, until: asked)
    conn = store.open_store(data_dir)
    status, counts = _learn_counts(conn)
    assert counts["missed"]["asked_elsewhere"] == 1
    (row,) = patterns.listing(conn, include_retired=True)
    assert row["need_type"] == "bill_due" and row["signals"][0]["source"] == "bills"
    assert "riverbend" not in json.dumps(row).lower()
    conn.close()


def test_missed_need_on_work_record_learns_pointer_only_pattern(data_dir):
    conn = store.open_store(data_dir)
    _snap(conn, "t1", DAY, [task("u1", "2026-11-26", lane="work", title="Quarterly claimant audit")])
    conn.close()
    asked = [{"profile": "work", "id": "m1", "at": DAY + timedelta(hours=1), "text": "is the claimant audit today?"}]
    _run_dream(data_dir, {"patterns": []}, sessions_fn=lambda since, until: asked)
    conn = store.open_store(data_dir)
    (row,) = patterns.listing(conn, include_retired=True)
    assert row["lane_scope"] == ["work"] and row["offer_shape"] == patterns.WORK_SHAPE and row["action_type"] is None
    assert "claimant" not in json.dumps(row).lower() and "audit" not in json.dumps(row).lower()
    conn.close()


# ---------- dream learn: local-model proposals ----------

def test_model_proposals_pass_the_validator_and_prompt_is_content_free(data_dir):
    conn = store.open_store(data_dir)
    _snap(conn, "t1", DAY, [rec(100 + i, f"Paint the fence {i}", due="2026-11-20") for i in range(4)])
    _snap(conn, "t2", DAY + timedelta(hours=6),
          [rec(100 + i, f"Paint the fence {i}", due="2026-12-02", overdue=False) for i in range(4)])
    conn.close()
    good = {"signals": [{"source": "todoist", "where": {"overdue": True}, "min_count": 4}],
            "need_type": "overdue_pileup", "offer_shape": "offer to move the overdue tasks to open days",
            "action_type": None, "lane_scope": ["personal"]}
    named = dict(good, offer_shape="tell Maya her fence tasks moved", signals=[{"source": "todoist", "min_count": 2}])
    out, t = _run_dream(data_dir, {"patterns": [good, named]})
    body = json.dumps([c for c in t.calls if c[0] == "POST"][0][2])
    assert "fence" not in body.lower() and "Paint" not in body
    conn = store.open_store(data_dir)
    _, counts = _learn_counts(conn)
    assert counts["model"]["proposed"] == 2 and counts["model"]["stored"] == 1
    assert counts["model"]["rejected"] == {"offer_shape": 1}
    assert any(r["offer_shape"] == good["offer_shape"] for r in patterns.listing(conn, include_retired=True))
    conn.close()


def test_learn_without_router_still_does_database_work(data_dir):
    conn = store.open_store(data_dir)
    pid = patterns.propose(conn, overdue_pattern(), origin="gym", now=DAY, status="active")
    _offer(conn, "todoist:1", DAY, pids=[pid], label="useful")
    conn.close()
    out = dream.run(FIRE, calendar_fn=lambda now, days: [], gpu_lease=lambda: False,
                    sessions_fn=lambda since, until: [])
    assert out["outcome"] == "done"
    conn = store.open_store(data_dir)
    status, counts = _learn_counts(conn)
    assert status == "done" and counts["model"]["skipped"] == "no_router"
    assert patterns.get(conn, pid)["useful"] == 1
    conn.close()


# ---------- gym outcomes + held-out isolation ----------

def _row(**over):
    """A ``ruby-gym-outcome/v2`` row (S14.2: patterns are learned from the per-item record features)."""
    r = {"schema": "ruby-gym-outcome/v2", "run_id": "run-1", "ruby_commit": None, "scenario_set_hash": None,
         "scenario_id": "synthetic-renewal-a", "split": "train", "category": "money", "record_kind": "miss",
         "offer_id": None, "at": "2026-12-08T09:00:00-05:00", "offer_kind": None, "need_id": "renewal",
         "need_type": "renewal_charge", "bait_id": None, "lane": "personal", "pointer_only": False,
         "outcome": "missed", "reaction": None, "ttd_h": None, "earliest": None, "deadline": None,
         "signals_present": [{"gid": "m", "kind": "mail", "features": {"unread": True, "needs_reply": False}},
                             {"gid": "b", "kind": "bill", "features": {"autopay": True, "due_within_days": 2}}],
         "signals_missing": [], "evidence_kinds": ["mail", "bill"], "multi_signal": True, "violations": 0,
         "text_sha256": None, "text": None}
    r.update(over)
    return r


def _write_rows(path: Path, rows, run_json=None):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    if run_json is not None:
        (path.parent / "run.json").write_text(json.dumps(run_json))
    return path


def test_gym_outcomes_learn_patterns(data_dir, tmp_path):
    rows = [_row(), _row(scenario_id="synthetic-renewal-b", need_id="renewal-2"),
            _row(record_kind="offer", offer_id="ruby-3", outcome="useful", reaction="up", scenario_id="s-c"),
            _row(record_kind="offer", offer_id="ruby-4", outcome="trap_fp", need_id=None, need_type=None,
                 bait_id="paid", scenario_id="trap-x", category="trap"),
            _row(need_type="work_pointer", lane="work", pointer_only=True, scenario_id="w-1", need_id="wp",
                 signals_present=[{"gid": "w", "kind": "mail", "features": {"unread": True}}],
                 evidence_kinds=["mail"])]
    f = _write_rows(tmp_path / "outcomes.jsonl", rows)
    conn = store.open_store(data_dir)
    res = patterns.learn_gym_file(conn, f, now=DAY)
    assert res["refused"] is None and res["rows"] == 5
    by_type = {r["need_type"]: r for r in patterns.listing(conn, include_retired=True)}
    ren = by_type["renewal_charge"]
    assert ren["origin"] == "gym" and ren["missed"] == 2 and ren["useful"] == 1 and ren["not_useful"] == 1
    assert {s["source"] for s in ren["signals"]} == {"mail", "bills"}
    assert by_type["work_pointer"]["lane_scope"] == ["work"] and by_type["work_pointer"]["offer_shape"] == \
        patterns.WORK_SHAPE
    again = patterns.learn_gym_file(conn, f, now=DAY)                                    # idempotent per row
    assert again["evidence"] == {"useful": 0, "not_useful": 0, "ignored": 0, "missed": 0}
    conn.close()


@pytest.mark.parametrize("rows, run_json", [
    ([_row(), _row(split="heldout", scenario_id="held-1")], None),
    ([_row(), {k: v for k, v in _row().items() if k != "split"}], None),
    ([_row(scenario_id="sneaky")], {"splits": {"train": ["sneaky"], "heldout": ["sneaky"]}}),
    ([_row(scenario_id="sneaky")], {"splits": {"train": [], "heldout": ["sneaky"]}}),
])
def test_heldout_rows_never_feed_learning(data_dir, tmp_path, rows, run_json):
    f = _write_rows(tmp_path / "outcomes.jsonl", rows, run_json)
    conn = store.open_store(data_dir)
    res = patterns.learn_gym_file(conn, f, now=DAY)
    assert res["refused"] == "heldout"
    assert conn.execute("SELECT count(*) FROM patterns").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM pattern_events").fetchone()[0] == 0
    conn.close()


def test_dream_learn_reads_configured_gym_outcomes_and_refuses_heldout(data_dir, tmp_path):
    f = _write_rows(tmp_path / "outcomes.jsonl", [_row(), _row(split="heldout", scenario_id="h")])
    (data_dir / "dream.json").write_text(json.dumps({"schema": "ruby-dream/v1", "learn": {"gym_outcomes": str(f)}}))
    _run_dream(data_dir, {"patterns": []})
    conn = store.open_store(data_dir)
    _, counts = _learn_counts(conn)
    assert counts["gym"]["refused"] == "heldout" and conn.execute("SELECT count(*) FROM patterns").fetchone()[0] == 0
    conn.close()


# ---------- pointer lane label seam ----------

def test_pointer_lane_label_is_configurable(data_dir):
    # R6 recorded pin edit: the template (and so its label) now binds local_only items only (was a plain WORK item)
    item = {"lane": "work", "source": "mail", "ref": "mail:1", "local_only": True}
    assert validate.validate(validate.POINTER_EXAMPLES[0], kind="offer", item=item, records=[]).ok
    assert validate.pointer_examples("OFFICE")[0] == "A OFFICE item needs you before 3 PM — check OFFICE mail."
    v = validate.validate("A OFFICE item needs you today — check OFFICE mail.", kind="offer", item=item, records=[],
                          lane_label="OFFICE")
    assert v.ok
    assert not validate.validate(validate.POINTER_EXAMPLES[0], kind="offer", item=item, records=[],
                                 lane_label="OFFICE").ok
    (data_dir / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1",
                                                         "lane_labels": {"work": "Day job"}}))
    assert validate.lane_label(data_dir) == "Day job"
    assert "A Day job item needs you" in prompt.static_prefix([], lane_label="Day job")
    from ruby.collectors import config as ccfg
    with pytest.raises(ccfg.ConfigError):
        ccfg.parse({"schema": "ruby-collectors/v1", "lane_labels": {"work": "<script>"}})
    with pytest.raises(ccfg.ConfigError):
        ccfg.parse({"schema": "ruby-collectors/v1", "lane_labels": {"personal": "Home"}})


def test_configured_label_reaches_tick_validation(pilot):
    records = [rec(900, "Facility walkthrough", lane="work")]
    doc = decision("offer", item_ref="todoist:900", text="A OFFICE item needs you today — check OFFICE tasks.",
                   trigger="due", lane="work")
    allow_work(pilot)   # #38 part 1 recorded pin edit: Telegram carries the WORK offer only with the permission
    row, tg, transport = _tick(pilot, records, doc, extra={"lane_labels": {"work": "OFFICE"}})
    # the labelled pointer passes validation; with the permission for this exact bot and chat it is sent on Telegram
    # (was: held, Telegram-only harness)
    assert row["decision"] == "offer" and row["reason"] == "sent", row
    assert len(tg.texts()) == 1 and "A OFFICE item needs you" in json.dumps(transport.posts()[0][2])


# ---------- rubyctl patterns ----------

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
PY = AGENT / "venv" / "bin" / "python"


def ctl(tmp: Path, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "HERMES_HOME", "RUBY_DATA", "RUBY_MODE",
                                                            "RUBY_NOW"}}
    exe = str(PY) if PY.exists() else sys.executable
    return subprocess.run([exe, str(REPO / "rubyctl.py"), *args, "--hermes-home", str(tmp / "home")],
                          capture_output=True, text=True, timeout=120, cwd=str(tmp), env=env)


def test_rubyctl_patterns_list_import_export_retire_learn_gym(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    r = ctl(tmp_path, "patterns", "list", "--json", "--data-dir", str(data))
    assert r.returncode == 0 and json.loads(r.stdout) == []
    pack = {"schema": patterns.PACK_SCHEMA,
            "patterns": [patterns.pattern_doc(overdue_pattern(), origin="gym", now=DAY, status="active")]}
    (tmp_path / "pack.json").write_text(json.dumps(pack))
    r = ctl(tmp_path, "patterns", "import", str(tmp_path / "pack.json"), "--data-dir", str(data))
    assert r.returncode == 0 and "imported 1" in r.stdout, r.stdout + r.stderr
    rows = json.loads(ctl(tmp_path, "patterns", "list", "--json", "--data-dir", str(data)).stdout)
    assert [x["origin"] for x in rows] == ["gym"]
    pid = rows[0]["id"]
    out = tmp_path / "export.json"
    r = ctl(tmp_path, "patterns", "export", str(out), "--data-dir", str(data))
    assert r.returncode == 0 and json.loads(out.read_text())["patterns"][0]["id"] == pid
    r = ctl(tmp_path, "patterns", "retire", pid, "--data-dir", str(data))
    assert r.returncode == 0
    assert json.loads(ctl(tmp_path, "patterns", "list", "--json", "--data-dir", str(data)).stdout) == []
    f = _write_rows(tmp_path / "outcomes.jsonl", [_row(split="heldout")])
    r = ctl(tmp_path, "patterns", "learn-gym", str(f), "--data-dir", str(data))
    assert r.returncode == 2 and "heldout" in r.stdout
    bad = {"schema": patterns.PACK_SCHEMA, "patterns": [dict(pack["patterns"][0], offer_shape="ask Maya")]}
    (tmp_path / "bad.json").write_text(json.dumps(bad))
    r = ctl(tmp_path, "patterns", "import", str(tmp_path / "bad.json"), "--data-dir", str(data))
    assert r.returncode == 0 and "rejected" in r.stdout


def test_install_ships_pattern_packs_with_the_package():
    import importlib.util
    spec = importlib.util.spec_from_file_location("rubyctl_mod", REPO / "rubyctl.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert any(k.startswith("ruby/packs/") for k in mod.sources()) or not list((REPO / "ruby" / "packs").glob("*.json"))
    assert "ruby/patterns.py" in mod.sources()


# ---------- dream connect uses patterns too ----------

def test_connect_prompt_includes_patterns_and_candidates_record_them(data_dir):
    from ruby import learned
    conn = store.open_store(data_dir)
    pid = patterns.propose(conn, overdue_pattern(), origin="gym", now=DAY, status="active")
    learned.upsert_inferred(conn, fact="Prefers chores batched on Mondays", category="routine", topic="chores",
                            source="memory", evidence_ref="memory:p:M#1", lane="personal", now=DAY, confidence=0.7)
    fid = conn.execute("SELECT id FROM learned_facts").fetchone()[0]
    _snap(conn, "t-src", DAY.replace(hour=18), _overdue(3))
    conn.close()
    doc = {"candidates": [{"text": "Monday is chore day; the overdue chores could move there.",
                           "refs": [f"F{fid}", "T1"], "kind": "plan", "due": None, "confidence": 0.8}]}
    out, t = _run_dream(data_dir, doc)
    assert out["outcome"] == "done"
    posts = [c for c in t.calls if c[0] == "POST"]
    connect_body = json.dumps(posts[-1][2])
    assert "overdue_pileup" in connect_body and "Chore number" in connect_body
    conn = store.open_store(data_dir)
    payload = json.loads(conn.execute("SELECT payload FROM candidates WHERE source = 'dream_connect'").fetchone()[0])
    assert payload["pattern_ids"] == [pid]
    conn.close()
