"""S14.2 (0.14.2): acknowledged cooldown (👍 ack window), cross-item dedupe via validated ``related_refs``, and gym
pattern learning that carries real generic predicates, negative false-positive evidence and a deterministic,
specificity-gated pattern match. Generic throughout: no source, need or action is special-cased. Every record and
gym row is invented; Telegram is a fake transport.
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import et
from judge_helpers import MODEL, bill, collectors, decision, make_router, mail, ready_script, task
from send_helpers import CHAT, FakeTelegram, write_env
from ruby import cooldown, feedback, judge, paths, patterns, prompt, store, tick

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
T0 = et(2026, 11, 23, 9, 0)   # Monday 09:00 ET, weekday band
DAY = timedelta(days=1)
H1 = timedelta(hours=1)


@pytest.fixture
def setup(data_dir):
    def _setup(mode="pilot", judge_cfg=None):
        (data_dir / "collectors.json").write_text(json.dumps(CCFG))
        (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
        if judge_cfg is not None:
            (data_dir / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", **judge_cfg}))
        paths.set_mode(data_dir, mode, by="test", now=T0 - timedelta(days=30))
        write_env(data_dir.parent)
        return data_dir
    return _setup


def run(now, recs, doc, transport):
    r, _, c = make_router(ready_script(doc))
    return tick.run(now=now, collectors=collectors(recs), judge_router=r, clock=c.monotonic, transport=transport)


def thumbs(data, t, emoji, now):
    conn = store.open_store(data)
    try:
        return feedback.record_reaction(conn, chat_id=CHAT, message_id=str(t.next_id), emojis=[emoji], now=now)
    finally:
        conn.close()


def offer(ref, text="Heads-up about this item.", trigger="due_soon", related=None):
    d = decision("offer", ref, text, trigger=trigger)
    if related is not None:
        d["related_refs"] = related
    return d


# ---------- 1. acknowledged cooldown ----------

def test_acknowledged_overdue_task_cannot_repeat_due_today(setup):
    data = setup()
    t = FakeTelegram()
    doc = offer("todoist:1", "The library card renewal is due today.")
    assert run(T0, {"todoist": [task(1, "2026-11-23")]}, doc, t)["reason"] == "sent"
    thumbs(data, t, "👍", T0 + H1)
    rec = run(T0 + DAY, {"todoist": [task(1, "2026-11-23", overdue=True)]}, doc, t)
    # F12: the refused claim was the whole text: a judged silence (was: failed); nothing more is sent
    assert (rec["reason"], rec["outcome"]) == ("guard_unsupported", "dropped")
    assert len(t.calls) == 1


def test_thumbs_up_then_bucket_tick_is_suppressed(setup):
    """👍 on a due-today task. S14.4 (acknowledged ≠ resolved): the next day it is overdue and still open, a nearer
    deadline bucket than at the last offer -> one reminder; after that the clock alone keeps it quiet."""
    data = setup()
    t = FakeTelegram()
    doc = offer("todoist:1", "The library card renewal is due today.")
    assert run(T0, {"todoist": [task(1, "2026-11-23")]}, doc, t)["reason"] == "sent"
    thumbs(data, t, "👍", T0 + H1)
    late = task(1, "2026-11-23", overdue=True)
    doc = offer("todoist:1", "The library card renewal is overdue.")
    assert run(T0 + DAY, {"todoist": [late]}, doc, t)["reason"] == "sent"       # S14.4: overdue, still open
    for d in (2, 5):
        rec = run(T0 + d * DAY, {"todoist": [late]}, doc, t)
        assert (rec["reason"], rec["outcome"]) == ("all_held_back:acknowledged", "silent"), d
    assert len(t.calls) == 2


def test_thumbs_up_window_ends_after_ack_days(setup):
    data = setup()
    t = FakeTelegram()
    far = task(1, "2026-12-20")
    doc = offer("todoist:1", "The library card renewal is coming up.")
    run(T0, {"todoist": [far]}, doc, t)
    thumbs(data, t, "👍", T0 + H1)
    assert run(T0 + 4 * DAY, {"todoist": [far]}, doc, t)["reason"] == "all_held_back:acknowledged"   # past the 3-day cooldown
    assert run(T0 + 7 * DAY + 2 * H1, {"todoist": [far]}, doc, t)["reason"] == "sent"


def test_thumbs_up_decision_field_change_lifts(setup):
    data = setup()
    t = FakeTelegram()
    doc = offer("todoist:1", "The library card renewal is coming up.")
    run(T0, {"todoist": [task(1, "2026-12-20")]}, doc, t)
    thumbs(data, t, "👍", T0 + H1)
    rec = run(T0 + DAY, {"todoist": [task(1, "2026-12-02")]}, doc, t)      # the user moved it: not a clock tick
    assert rec["reason"] == "sent" and len(t.calls) == 2


def test_thumbs_up_allows_one_due_day_nudge(setup):
    data = setup()
    t = FakeTelegram()
    doc = offer("todoist:1", "The library card renewal is due Wednesday.")
    run(T0, {"todoist": [task(1, "2026-11-25")]}, doc, t)
    thumbs(data, t, "👍", T0 + H1)
    assert run(T0 + DAY, {"todoist": [task(1, "2026-11-25")]}, doc, t)["reason"] == "all_held_back:acknowledged"
    assert run(T0 + 2 * DAY, {"todoist": [task(1, "2026-11-25")]}, doc, t)["reason"] == "sent"      # due today
    assert run(T0 + 2 * DAY + 4 * H1, {"todoist": [task(1, "2026-11-25")]}, doc, t)["reason"] != "sent"
    rec = run(T0 + 3 * DAY, {"todoist": [task(1, "2026-11-25", overdue=True)]}, doc, t)           # S14.4: overdue
    assert rec["reason"] == "sent" and len(t.calls) == 3                                           # (once more)
    rec = run(T0 + 4 * DAY, {"todoist": [task(1, "2026-11-25", overdue=True)]}, doc, t)
    assert rec["reason"] == "all_held_back:acknowledged" and len(t.calls) == 3


def test_due_day_nudge_can_be_turned_off(setup):
    data = setup(judge_cfg={"ack_due_nudge": False})
    t = FakeTelegram()
    doc = offer("todoist:1", "The library card renewal is due Wednesday.")
    run(T0, {"todoist": [task(1, "2026-11-25")]}, doc, t)
    thumbs(data, t, "👍", T0 + H1)
    assert run(T0 + 2 * DAY, {"todoist": [task(1, "2026-11-25")]}, doc, t)["reason"] == "all_held_back:acknowledged"


def test_unacknowledged_bucket_escalation_still_re_allows(setup):
    setup()
    t = FakeTelegram()
    doc = offer("todoist:1", "The library card renewal is due Wednesday.")
    run(T0, {"todoist": [task(1, "2026-11-25")]}, doc, t)
    assert run(T0 + DAY, {"todoist": [task(1, "2026-11-25")]}, doc, t)["reason"] == "all_held_back:cooldown"
    assert run(T0 + 2 * DAY, {"todoist": [task(1, "2026-11-25")]}, doc, t)["reason"] == "sent"


def test_judge_config_ack_keys_and_ranges():
    cfg = judge.parse_config({})
    assert (cfg["ack_days"], cfg["ack_due_nudge"]) == (7, True)
    assert judge.parse_config({"ack_days": 0})["ack_days"] == 0
    assert judge.parse_config({"ack_days": 14})["ack_days"] == 14
    for bad in ({"ack_days": 15}, {"ack_days": -1}, {"ack_days": 2.5}, {"ack_days": True}, {"ack_due_nudge": 1}):
        with pytest.raises(judge.ConfigError):
            judge.parse_config(bad)


def test_topic_state_keeps_a_clock_free_hash(setup):
    data = setup()
    run(T0, {"todoist": [task(1, "2026-11-30")]}, offer("todoist:1"), FakeTelegram())
    conn = store.open_store(data)
    try:
        state = json.loads(conn.execute("SELECT state FROM offer_topics").fetchone()[0])
    finally:
        conn.close()
    # R6 r4 (recorded pin edit): + "u", the stored taint of the prompt behind the offer
    assert set(state) == {"h", "b", "n", "e", "f", "u"} and len(state["n"]) == 16      # S14.4: + nearness, values
    a = cooldown.stable_fingerprint(task(1, "2026-11-30"))
    assert a == cooldown.stable_fingerprint(task(1, "2026-11-30", overdue=True))
    assert a != cooldown.stable_fingerprint(task(1, "2026-12-01"))


# ---------- 2. related_refs: cross-item dedupe ----------

RECS = {"todoist": [task(1, "2026-11-30", title="Pay the water bill")], "bills": [bill(4, "2026-11-30")],
        "mail": [mail(3, "Your water bill is ready")]}


def test_schema_has_optional_related_refs_and_prompt_version_bumped():
    assert "related_refs" in prompt.SCHEMA["properties"] and "related_refs" not in prompt.SCHEMA["required"]
    assert prompt.PROMPT_VERSION >= "judge-v6"  # S14.4: judge-v7 keeps related_refs
    assert "related_refs" in prompt.RULES


def test_related_refs_validated_against_shown_refs():
    p = prompt.build([task(1, "2026-11-30"), bill(4, "2026-11-30")], T0, band="weekday", facts=[])

    from ruby.router import RouterResult

    class R:
        def complete(self, *a, **k):
            return RouterResult("ok", data=offer("bill:4", related=["todoist:1", "mail:99", "bill:4", "todoist:1"]))
    j = judge.judge(R(), p, 5)
    assert j.outcome == "ok" and j.related_refs == ["todoist:1"]       # shown, deduped, not the item itself
    bad = offer("bill:4", related="todoist:1")

    class R2:
        def complete(self, *a, **k):
            return RouterResult("ok", data=bad)
    assert judge.judge(R2(), p, 5).related_refs == []                   # malformed: ignored, offer still valid


def test_related_refs_block_sibling_reoffer(setup):
    setup()
    t = FakeTelegram()
    first = offer("bill:4", "The water bill is due next Monday.", related=["mail:3", "todoist:1"])
    assert run(T0, RECS, first, t)["reason"] == "sent"
    sibling = offer("todoist:1", "Paying the water bill is due next Monday.")
    rec = run(T0 + DAY, RECS, sibling, t)
    assert (rec["reason"], rec["outcome"]) == ("all_held_back:cooldown", "silent") and len(t.calls) == 1
    rec = run(T0 + 2 * DAY, RECS, offer("mail:3", "The water bill email is still unread.", related=["bill:4"]), t)
    assert rec["reason"] == "all_held_back:cooldown"


def test_related_refs_recorded_as_topic_keys_not_trigger(setup):
    data = setup()
    run(T0, RECS, offer("bill:4", related=["mail:3", "nope:1"], trigger="Bill due Monday!"), FakeTelegram())
    conn = store.open_store(data)
    try:
        topics = sorted(r[0] for r in conn.execute("SELECT topic FROM offer_topics"))
    finally:
        conn.close()
    assert topics == ["bill:4", "mail:3"]                     # validated refs only; never a trigger slug


def test_free_text_trigger_never_keys_a_topic_with_refs():
    item = {"ref": "bill:4"}
    assert cooldown.topic_keys(item, "bill due monday") == cooldown.topic_keys(item, "renewal soon") == ["bill:4"]
    assert cooldown.topic_keys(item, "x", related=["mail:3"]) == ["bill:4", "mail:3"]


def test_different_trigger_same_ref_still_cooled(setup):
    setup()
    t = FakeTelegram()
    run(T0, RECS, offer("bill:4", trigger="due_soon"), t)
    assert run(T0 + DAY, RECS, offer("bill:4", trigger="money_out"), t)["reason"] == "cooldown"


def test_s14_2_ships_in_version():
    import ruby
    assert tuple(map(int, ruby.__version__.split("."))) >= (0, 14, 2)  # S14.3+ keep S14.2


# ---------- 3. gym pattern learning ----------

def _sig(gid, kind, **features):
    return {"gid": gid, "kind": kind, "features": features}


def _row(**over):
    r = {"schema": "ruby-gym-outcome/v2", "run_id": "run-1", "ruby_commit": None, "scenario_set_hash": None,
         "scenario_id": "synthetic-pileup-a", "split": "train", "category": "tasks", "record_kind": "offer",
         "offer_id": "ruby-1", "at": "2026-12-08T09:00:00-05:00", "offer_kind": "offer", "need_id": "pileup",
         "need_type": "overdue_pileup", "bait_id": None, "lane": "personal", "pointer_only": False,
         "outcome": "useful", "reaction": "up", "ttd_h": 1.0, "earliest": None, "deadline": None,
         "signals_present": [_sig(f"t{i}", "task", overdue=True, completed=False, due_within_days=-2, priority=1)
                             for i in range(3)],
         "signals_missing": [], "evidence_kinds": ["task"], "multi_signal": False, "violations": 0,
         "text_sha256": None, "text": None, "signals_basis": "need_evidence"}
    r.update(over)
    return r


def _degenerate(sig) -> bool:
    return not sig.get("where") and int(sig.get("min_count", 1)) < 2


def test_gym_pattern_has_real_predicates():
    p = patterns._gym_pattern(_row())
    assert p["signals"] == [{"source": "todoist", "where": {"overdue": True}, "min_count": 3}]
    travel = patterns._gym_pattern(_row(need_type="travel_gap", signals_present=[
        _sig("e", "event", due_within_days=2), _sig("m", "mail", unread=True, flagged=False, replied=False,
                                                     needs_reply=False), _sig("n", "note")]))
    srcs = {s["source"]: s for s in travel["signals"]}
    assert set(srcs) == {"calendar", "mail"}                              # a featureless single note is dropped
    assert srcs["calendar"]["where"] == {"due_within_days": 3} and srcs["mail"]["where"] == {"unread": True}
    assert not any(_degenerate(s) for s in travel["signals"])


def test_gym_pattern_without_features_is_not_learned(data_dir, tmp_path):
    v1 = _row(signals_present=[{"gid": "m", "kind": "mail"}, {"gid": "b", "kind": "bill"}],
              schema="ruby-gym-outcome/v1")
    assert patterns._gym_pattern(v1) is None
    conn = store.open_store(data_dir)
    res = patterns.learn_gym_file(conn, _write(tmp_path / "outcomes.jsonl", [v1]), now=T0)
    assert res["refused"] is None and res["proposed"] == 0 and res["skipped"] == 1     # v1 still readable
    conn.close()


def test_gym_pattern_has_no_action_special_case():
    assert patterns._gym_pattern(_row())["action_type"] is None
    src = Path(patterns.__file__).read_text()
    body = src[src.index("def _gym_pattern"):src.index("GYM_LABELS")]
    assert "reschedule" not in body and "overdue_pileup" not in body


def _write(path: Path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def test_false_positive_rows_feed_not_useful_on_matching_patterns(data_dir, tmp_path):
    fp_match = _row(offer_id="ruby-9", scenario_id="s-fp", outcome="false_positive", need_id=None, need_type=None,
                    signals_basis="offer_refs")
    fp_other = _row(offer_id="ruby-10", scenario_id="s-fp2", outcome="false_positive", need_id=None, need_type=None,
                    signals_basis="offer_refs",
                    signals_present=[_sig(f"u{i}", "task", overdue=False, completed=False, due_within_days=4)
                                     for i in range(3)])
    f = _write(tmp_path / "outcomes.jsonl", [_row(), fp_match, fp_other])
    conn = store.open_store(data_dir)
    res = patterns.learn_gym_file(conn, f, now=T0)
    assert res["refused"] is None and res["evidence"]["useful"] == 1 and res["evidence"]["not_useful"] == 1
    (p,) = patterns.listing(conn, include_retired=True)
    assert (p["useful"], p["not_useful"]) == (1, 1)
    conn.close()


# ---------- 3b. match: deterministic tie-break, specificity gate ----------

def _pat(pid, signals, useful=2, missed=0, confidence=0.75, need="deadline_risk"):
    return {"id": pid, "signals": signals, "need_type": need, "offer_shape": patterns.DEFAULT_SHAPE,
            "action_type": None, "lane_scope": ["personal"], "status": "active", "confidence": confidence,
            "useful": useful, "missed": missed, "not_useful": 0, "ignored": 0}


TASKS = [task(i, "2026-11-20", overdue=True) for i in range(1, 4)]


def test_equal_strength_tie_breaks_by_specificity_not_id():
    loose = _pat("p0000", [{"source": "todoist", "where": {"overdue": True}, "min_count": 1}])
    tight = _pat("pffff", [{"source": "todoist", "where": {"overdue": True}, "min_count": 3}])
    assert patterns._strength(loose) == patterns._strength(tight)
    hits = patterns.match([loose, tight], TASKS, T0, k=2)
    assert [h.pattern["id"] for h in hits] == ["pffff", "p0000"]
    hits = patterns.match([tight, loose], TASKS, T0, k=1)
    assert [h.pattern["id"] for h in hits] == ["pffff"]


def test_equal_strength_and_specificity_tie_breaks_by_support():
    a = _pat("p0000", [{"source": "todoist", "where": {"overdue": True}, "min_count": 2}], useful=2, missed=0)
    b = _pat("pffff", [{"source": "todoist", "where": {"overdue": True}, "min_count": 2}], useful=3, missed=0,
             confidence=0.7273)
    a["confidence"] = round(patterns._strength(b) / (1 - 1 / 4), 6)   # equal strength, b has more support
    assert patterns._strength(a) == patterns._strength(b)
    assert [h.pattern["id"] for h in patterns.match([a, b], TASKS, T0, k=2)] == ["pffff", "p0000"]


def test_degenerate_pattern_cannot_promote_records():
    deg = _pat("p0000", [{"source": "todoist", "where": {}, "min_count": 1}], useful=9, confidence=0.95)
    assert patterns.match([deg], TASKS, T0, k=3) == []
    ok = _pat("p1111", [{"source": "todoist", "where": {}, "min_count": 2}])
    assert [h.pattern["id"] for h in patterns.match([deg, ok], TASKS, T0, k=3)] == ["p1111"]
    p = prompt.build(TASKS, T0, band="weekday", facts=[], hints=patterns.match([deg], TASKS, T0, k=3))
    assert p.pattern_refs == {}
