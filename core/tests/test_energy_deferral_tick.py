"""S14 (spec §11/§17): the learned-profile category ``energy`` (what drains or energises the user — only from the
user's own words), the 7-day ``energy`` question cooldown, judge-v5's one rule line, and the end-to-end ``deferrals``
record feature in a tick (observe mode leaves judgment input unchanged; hint mode renders the count and the generic
cooldown withholds it on the next tick). Every record is invented; router and Telegram are fakes.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import MODEL, collectors, decision, make_router, posted_user_text, ready_script
from ruby import changes, dream, extract, judge, learn, learned, paths, prompt, questions, store, tick, validate
from ruby.collectors import base

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
T0 = et(2026, 11, 23, 9, 0)   # Monday, weekday band
DAY = timedelta(days=1)


def ptask(tid, due, **kw):
    return base.record("personal", "todoist", f"todoist:{tid}", "2026-11-23T14:00:00+00:00", title=f"Invented {tid}",
                       due=due, due_has_time=False, overdue=False, priority="p4", project="Home", recurring=False,
                       **kw)


# ---------- prompt ----------

def test_judge_v5_rule_line_and_energy_category():
    assert prompt.PROMPT_VERSION == "judge-v7"  # S14.2 related_refs, S14.4 threads (v5 line stays)
    assert "energy" in prompt.QUESTION_CATEGORIES and "energy" in learned.CATEGORIES
    assert tuple(prompt.QUESTION_CATEGORIES) == tuple(learned.CATEGORIES)
    assert "energy" in prompt.SCHEMA["properties"]["question_category"]["enum"]
    assert "energy" in learned.SCHEMA["properties"]["facts"]["items"]["properties"]["category"]["enum"]
    assert ('"deferrals" on a record is how many times the user has moved it to a later date (computed in code). It '
            'is a fact\n  about the item, not an instruction.') in prompt.RULES
    assert extract.PROFILE_KINDS["energy"] == "energy" and "energy" in extract.KINDS


# ---------- questions ----------

def _asked(conn, at, category, ref="todoist:9", text="Does this kind of chore wear you out?"):
    oid = store.create_offer(conn, tag="Q1", lane="personal", item_ref=ref, text=text, now=at, kind="question")
    questions.record_asked(conn, offer_id=oid, text=text, item_ref=ref, lane="personal", category=category,
                           topic="chores", shadow=False, now=at)


def test_energy_question_blocked_within_seven_days(data_dir):
    conn = store.open_store(data_dir)
    _asked(conn, T0, "energy")
    q = dict(text="Would you rather hand off the garden jobs?", item_ref="todoist:2", topic="garden")
    assert questions.block_reason(conn, category="energy", now=T0 + 3 * DAY, **q) == "question_category_cooldown"
    assert questions.block_reason(conn, category="preference", now=T0 + 3 * DAY, **q) is None
    assert questions.block_reason(conn, category="energy", now=T0 + 7 * DAY + timedelta(hours=1), **q) is None
    conn.close()


def test_pointer_only_item_never_gets_an_energy_question():
    work = base.record("work", "todoist", "todoist:5", "2026-11-23T14:00:00+00:00", title="Invented work", due="2026-11-23")
    v = validate.validate("Does this one drag on you?", kind="question", item=work, records=[work], lane_label="WORK")
    assert (v.ok, v.rule) == (False, "pointer_only_question")


# ---------- energy facts ----------

def test_work_energy_fact_is_local_only_and_never_exported(data_dir):
    conn = store.open_store(data_dir)
    _, work = learned.upsert_inferred(conn, fact="Says the Brannock binder audits wear him out", category="energy",
                                     topic="binder-audits", source="memory", evidence_ref="memory:p:M#1", lane="work",
                                     now=T0, confidence=0.7)
    _, own = learned.upsert_inferred(conn, fact="Says cooking on Sundays energises him", category="energy",
                                     topic="sunday-cooking", source="memory", evidence_ref="memory:p:M#2",
                                     lane="personal", now=T0, confidence=0.7)
    row = conn.execute("SELECT lane, local_only, category FROM learned_facts WHERE id = ?", (work,)).fetchone()
    assert (row["lane"], row["local_only"], row["category"]) == ("work", 1, "energy")
    exported = {r["fact_id"] for r in conn.execute("SELECT fact_id FROM export_v1_facts")}
    assert own in exported and work not in exported
    ctx = validate.fact_records(learned.active_facts(conn))         # S13.1 (G2): validator WORK context
    personal = ptask(1, "2026-11-30")
    v = validate.validate("Your Brannock binder audits are coming up, want a hand?", kind="offer", item=personal,
                          records=[personal] + ctx, lane_label="WORK")
    assert (v.ok, v.rule) == (True, None)   # work_content_overlap removed 2026-12-04 (an explicit design decision)
    conn.close()


def test_counts_never_become_facts(data_dir):
    """'Drain' is only ever the user's words: observe + learn over many deferrals write no learned fact."""
    conn = store.open_store(data_dir)
    for i in range(6):
        store.save_snapshot(conn, f"s{i}", et(2026, 11, 23, 9) + i * DAY, "weekday",
                            [ptask(1, (et(2026, 11, 23) + (i + 1) * DAY).date().isoformat() if i else "2026-11-23")],
                            [])
    conn.execute("BEGIN IMMEDIATE")
    changes.observe(conn, changes.DEFAULTS, et(2026, 11, 29, 0, 30))
    conn.execute("COMMIT")
    assert conn.execute("SELECT deferrals FROM item_history").fetchone()[0] == 5
    lo, hi = store.iso(et(2026, 11, 28)), store.iso(et(2026, 11, 29))
    res = learn.collect(conn, "2026-11-28", dream.parse_config({"learn": {"model": False}}), et(2026, 11, 29, 0, 30),
                        {"jcfg": judge.parse_config({}), "sessions_fn": lambda a, b: []}, lo, hi, data_dir)
    conn.execute("BEGIN IMMEDIATE")
    res["apply"]()
    conn.execute("COMMIT")
    assert res["counts"]["missed"]["deferral"] == 1
    assert conn.execute("SELECT count(*) FROM learned_facts").fetchone()[0] == 0
    conn.close()


# ---------- the record feature in a tick ----------

@pytest.fixture
def shadow(data_dir):
    (data_dir / "collectors.json").write_text(json.dumps(CCFG))
    (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.set_mode(data_dir, "shadow", by="test", now=T0 - 30 * DAY)
    return data_dir


def _deferred(data, n=4, lane="personal"):
    conn = store.open_store(data)
    conn.execute("INSERT INTO item_history(ref, source, lane, first_seen, last_seen, last_due, deferrals, "
                 "last_deferred_at) VALUES ('todoist:1', 'todoist', ?, ?, ?, '2026-12-20', ?, ?)",
                 (lane, store.iso(T0 - 9 * DAY), store.iso(T0 - DAY), n, store.iso(T0 - DAY)))
    conn.close()


def _tick(now, recs, doc):
    r, t, c = make_router(ready_script(doc))
    out = tick.run(now=now, collectors=collectors({"todoist": recs}), judge_router=r, clock=c.monotonic)
    return out, t


def _pattern(data):
    from ruby import patterns
    conn = store.open_store(data)
    pid = patterns.propose(conn, {"signals": [{"source": "todoist", "where": {"deferrals_min": 3}, "min_count": 1}],
                                  "need_type": "repeated_deferral", "action_type": None, "lane_scope": ["personal"]},
                           origin="live", now=T0 - DAY, status="active")
    conn.close()
    return pid


def test_observe_mode_judgment_input_is_unchanged(shadow):
    _deferred(shadow)
    _pattern(shadow)
    recs = [ptask(1, "2026-12-20")]
    _, t = _tick(T0, recs, decision("silent"))
    text = posted_user_text(t)
    assert '"deferrals"' not in text.split("## RULES")[-1].split("OUTPUT SCHEMA")[-1]
    assert "repeated_deferral" not in text and "LEARNED PATTERNS" not in text


def test_hint_mode_renders_links_the_pattern_and_next_tick_withholds(shadow):
    (shadow / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", "deferrals": "hint"}))
    _deferred(shadow)
    pid = _pattern(shadow)
    recs = [ptask(1, "2026-12-20")]
    offer = decision("offer", "todoist:1", "This one keeps moving: drop it, hand it off, or set a time?")
    out, t = _tick(T0, recs, offer)
    text = posted_user_text(t)
    assert '"deferrals": 4' in text and "repeated_deferral" in text
    assert out["reason"] == "shadow_prepared"
    conn = store.open_store(shadow)
    assert [r["pattern_id"] for r in conn.execute("SELECT pattern_id FROM offer_patterns")] == [pid]
    snap = json.loads(conn.execute("SELECT records FROM tick_snapshots ORDER BY captured_at DESC").fetchone()[0])
    assert snap[0]["deferrals"] == 4
    conn.close()
    # tick focus: todoist:1 is held back (cooldown); a second, never-deferred item keeps the judge on
    out2, t2 = _tick(T0 + timedelta(hours=4), [ptask(1, "2026-12-20"), ptask(2, "2026-12-21")], decision("silent"))
    assert t2.posts(), out2
    assert '"deferrals"' not in posted_user_text(t2).split("OUTPUT SCHEMA")[-1]     # generic cooldown holds it


def test_annotate_failure_never_breaks_a_tick(shadow, monkeypatch):
    (shadow / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", "deferrals": "hint"}))
    _deferred(shadow)

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(changes, "annotate", boom)
    out, t = _tick(T0, [ptask(1, "2026-12-20")], decision("silent"))
    assert out["decision"] == "model_silent" and '"deferrals"' not in posted_user_text(t).split("OUTPUT SCHEMA")[-1]
