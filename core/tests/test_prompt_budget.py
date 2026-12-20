"""S14.1 live bring-up (generic resource allocation + observability; no behaviour rules):
- learned-profile char budget with generic fact selection and lane scoping (``prompt.select_facts``);
- fair per-source record budget inside ``prompt.build`` (every present source gets a share before overflow);
- candidates filtered for expiry / not_before in SQL before the LIMIT; work-lane candidates off-band take no slot;
- tick telemetry (records_total / records_shown / prompt_dropped / dropped_by_source / profile_*), ``rubyctl status``;
- the work-lane band rule enforced in the delivery gate.
Every record and fact is invented (``live_clutter``, ``judge_helpers``)."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import timedelta

import pytest

import live_clutter as lc
from conftest import et
from judge_helpers import bill, cal, collectors, decision, mail, make_router, ready_script, task
from ruby import judge, judge_tick, learned, paths, prompt, store, tick

SAT = et(2026, 11, 28, 10, 30)      # weekend band
MON = et(2026, 11, 23, 9, 0)        # weekday band
MON_EVE = et(2026, 11, 23, 19, 0)   # evening band
POINTER = "A WORK item needs you today — check WORK calendar."


def _sources(p) -> Counter:
    return Counter(r["source"] for r in p.refs.values())


# ---------- 1. learned-profile budget ----------

def test_profile_budget_caps_rendered_profile_and_reports_counts():
    facts = lc.facts()
    p = prompt.build(lc.records(), SAT, band="weekend", facts=facts)
    profile = p.messages[0]["content"].split("## LEARNED PROFILE")[1]
    assert p.profile_chars <= prompt.PROFILE_CHARS == 6000
    assert len(profile) <= prompt.PROFILE_CHARS + 200          # header line + budgeted facts
    assert p.profile_facts_total == len(facts) and 0 < p.profile_facts_shown < len(facts)


def test_profile_selection_answered_first_then_relevance_then_confidence_recency():
    answered = {"fact": "Prefers short messages", "category": "preference", "inferred": 0, "source": "answer",
                "lane": "personal", "confidence": None, "updated_at": "2026-01-01T00:00:00+00:00"}
    relevant = {"fact": "Keeps the violin lesson receipts", "category": "routine", "inferred": 1,
                "lane": "personal", "confidence": 0.3, "updated_at": "2026-01-01T00:00:00+00:00"}
    evidence = {"fact": "Usually batches errands", "category": "routine", "inferred": 1, "lane": "personal",
                "confidence": 0.3, "updated_at": "2026-01-01T00:00:00+00:00", "evidence_ref": ["todoist:7"]}
    strong = {"fact": "Likes tea in the afternoon", "category": "preference", "inferred": 1, "lane": "personal",
              "confidence": 0.9, "updated_at": "2026-11-27T00:00:00+00:00"}
    weak = {"fact": "Once mentioned a museum", "category": "other", "inferred": 1, "lane": "personal",
            "confidence": 0.2, "updated_at": "2025-01-01T00:00:00+00:00"}
    recs = [task(7, "2026-11-28", title="Pay for violin lesson")]
    ranked = prompt.rank_facts([weak, strong, evidence, relevant, answered], recs, SAT)
    assert [f["fact"] for f in ranked] == [answered["fact"], evidence["fact"], relevant["fact"], strong["fact"],
                                           weak["fact"]]
    # a budget that fits two lines keeps the top two, whatever the input order
    two = len(prompt.render_profile([answered, evidence])) + 1
    shown = prompt.select_facts([weak, relevant, strong, answered, evidence], recs, SAT, band="weekend",
                                max_chars=two)
    assert {f["fact"] for f in shown} == {answered["fact"], evidence["fact"]}


def test_profile_work_local_only_facts_only_in_weekday_band():
    work = {"fact": "Quarterly audit binder lives in the north office", "category": "work", "inferred": 1,
           "lane": "work", "local_only": 1, "confidence": 0.9}
    flagged = {"fact": "Badge renewal goes through the front desk", "category": "work", "inferred": 1,
               "lane": "personal", "local_only": 1, "confidence": 0.9}
    mine = {"fact": "Walks the dog most evenings", "category": "routine", "inferred": 1, "lane": "personal"}
    recs = [task(1, "2026-11-28")]
    for when, band in ((SAT, "weekend"), (MON_EVE, "evening"), (MON, None)):
        p = prompt.build(recs, when, band=band, facts=[work, flagged, mine])
        system = p.messages[0]["content"]
        assert "audit binder" not in system and "Badge renewal" not in system and "Walks the dog" in system
    system = prompt.build(recs, MON, band="weekday", facts=[work, flagged, mine]).messages[0]["content"]
    assert "audit binder" in system and "Badge renewal" in system


def test_profile_budget_config_key_and_range():
    assert judge.DEFAULTS["profile_chars"] == 6000
    assert judge.parse_config({"profile_chars": 12000})["profile_chars"] == 12000
    for bad in (100, 500_000, "6000", True):
        with pytest.raises(judge.ConfigError):
            judge.parse_config({"profile_chars": bad})


# ---------- 2. fair per-source record budget ----------

def test_notes_and_ext_sources_are_in_source_priority():
    for src in ("notes_obsidian", "notes_apple", "ext:*"):
        assert src in prompt.SOURCE_PRIORITY
    assert prompt._priority({"source": "ext:sample", "ref": "x"})[0] == prompt.SOURCE_PRIORITY.index("ext:*")


def test_fair_share_flood_cannot_evict_notes_mail_bills_calendar():
    flood = lc.todoist(100) + lc.candidates(50)
    small = ([cal("A", "2026-11-28T15:00:00-05:00"), bill(1, "2026-12-01")]
             + [mail(i, f"Question {i}", body="Hi " + "x" * 1500) for i in range(3)] + lc.notes(4, 2))
    p = prompt.build(flood + small, SAT, band="weekend", facts=[], max_chars=48_000)
    got = _sources(p)
    for src in ("calendar", "bills", "mail", "notes_obsidian", "notes_apple"):
        assert got[src] == sum(1 for r in small if r["source"] == src), (src, got)
    assert got["todoist"] > 0 and got["session_scan"] > 0
    assert p.dropped == sum(p.dropped_by_source.values()) and p.dropped_by_source.get("todoist", 0) > 0
    assert p.records_total == len(flood + small) and p.records_shown == len(p.refs)


def test_fair_share_within_source_prefers_changed_then_nearest_due():
    old = [task(i, "2026-10-01", overdue=True, title=f"Old chore {i} " + "z" * 300) for i in range(30)]
    soon = task(99, "2026-11-28", title="Due today")
    fresh = task(98, "2026-09-01", overdue=True, title="Edited just now")
    recs = old + [soon, fresh]
    p = prompt.build(recs, SAT, band="weekend", facts=[], max_chars=3000,
                     changed={"todoist:98"})
    assert "todoist:98" in p.refs and "todoist:99" in p.refs


def test_live_clutter_prompt_stays_under_budget_with_every_source_represented():
    facts, recs = lc.facts(), lc.records()
    for when, band in ((SAT, "weekend"), (MON, "weekday")):
        p = prompt.build(recs, when, band=band, facts=facts)
        system, user = p.messages[0]["content"], p.messages[1]["content"]
        rules_only = len(prompt.static_prefix([]))
        assert len(system) <= rules_only + prompt.PROFILE_CHARS
        assert len(user) <= prompt.MAX_CHARS + 1500
        got = _sources(p)
        assert all(got[s] > 0 for s in lc.SOURCES_SHOWN), got
        assert p.records_total == len(recs) and p.records_shown + p.dropped == len(recs)


def test_under_budget_prompt_is_byte_identical_to_parent_baseline():
    """Small snapshots (everything fits) render exactly as the parent did — the S14 observe-mode guarantee holds.
    S14.2 baseline (judge-v6): the records message and the learned-profile section are byte-identical to 0.14.1
    (``cd1d35a``, full digest cc1d4ef7…); only the versioned rules/schema prefix changed (+ ``related_refs``).
    S14.4 (judge-v7): records message and profile section still byte-identical (no earlier messages -> no thread
    section); the full digest moves 3c97aa23… -> 81e58691… only because the rules/schema prefix gained the follow-up
    rules and ``ask_when``."""
    facts = [{"fact": "Prefers short reminders", "category": "preference", "inferred": 0, "source": "answer"},
             {"fact": "Walks the dog most evenings", "category": "routine", "inferred": 1, "source": "session"}]
    small = [task(1, "2026-11-23"), task(2, "2026-11-20", overdue=True), cal("A", "2026-11-23T15:00:00-05:00"),
             mail(3, "Lunch?", body="Are we on?"), bill(4, "2026-11-25")]
    p = prompt.build(small, MON, band="weekday", facts=facts)
    user = hashlib.sha256(json.dumps(p.messages[1], sort_keys=True).encode()).hexdigest()
    assert user == "0f8258a72e7cae005cabc45d07f1ccdf288245b34052dbb2c93f0f1d34479a4c"          # = 0.14.1
    profile = p.messages[0]["content"].split("## LEARNED PROFILE", 1)[1]
    assert hashlib.sha256(profile.encode()).hexdigest() == \
        "a28ce08b630111bbbb3fec140050a692201e1fad7f94e1d38a837205a73f509b"                      # = 0.14.1
    digest = hashlib.sha256(json.dumps(p.messages, sort_keys=True).encode()).hexdigest()
    # R6 r2 recorded pin edit (was 81e58691…): the rules prefix now says WORK records may be named in normal words (owner
    # decision 2026-12-05); the records message and the profile section are still identical.
    # Open-source rename pin edit (was f147d02b…): the rules prefix is byte-identical to the previous pin after the
    # lane-name substitution only (checked by rendering the previous tree and applying the rename).
    assert digest == "9f16bcccd469e3c539d75e2ca0b0c84a04f8c2e4f4bbc507eff364ef03ad6f6a"        # judge-v7 + R6 r2 rule


# ---------- 3. candidates: SQL filter before LIMIT; work lane off-band ----------

def _cand(conn, n, *, lane="personal", expires=None, not_before=None, at=None):
    cur = conn.execute(
        "INSERT INTO candidates(item_ref, lane, source, status, kind, text, created_at, expires_at, not_before) "
        "VALUES (?,?,?,'open','follow_up','Synthetic follow-up',?,?,?)",
        (f"scan:t:{n}", lane, "session_scan", store.iso(at or MON - timedelta(days=1)),
         store.iso(expires) if expires else None, store.iso(not_before) if not_before else None))
    return cur.lastrowid


def test_candidate_sql_filters_expired_before_limit(data_dir):
    conn = store.open_store(data_dir)
    keep = _cand(conn, 0)
    for i in range(1, judge_tick.CANDIDATE_LIMIT + 10):      # newer, expired: used to fill the LIMIT
        _cand(conn, i, expires=MON - timedelta(hours=1))
    recs, _ = judge_tick.candidate_records(conn, MON)
    assert [r["candidate_id"] for r in recs] == [keep]


def test_candidate_sql_filters_future_not_before_but_keeps_deferred_times(data_dir):
    conn = store.open_store(data_dir)
    keep = _cand(conn, 0)
    later = MON + timedelta(hours=2)
    for i in range(1, judge_tick.CANDIDATE_LIMIT + 10):
        _cand(conn, i, not_before=later)
    recs, deferred = judge_tick.candidate_records(conn, MON)
    assert [r["candidate_id"] for r in recs] == [keep]
    assert later in deferred                                  # wake.evaluate still sees the not_before time


def test_work_lane_candidates_take_no_slot_off_band(data_dir):
    conn = store.open_store(data_dir)
    keep = _cand(conn, 0)
    for i in range(1, judge_tick.CANDIDATE_LIMIT + 10):
        _cand(conn, i, lane="work" if i % 2 else "business")
    off, _ = judge_tick.candidate_records(conn, SAT, band="weekend")
    assert [r["candidate_id"] for r in off] == [keep]
    on, _ = judge_tick.candidate_records(conn, MON, band="weekday")
    assert len(on) == judge_tick.CANDIDATE_LIMIT and keep not in [r["candidate_id"] for r in on]


# ---------- 4/5. tick telemetry, status line, work-lane band gate ----------

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}


@pytest.fixture
def shadow(data_dir):
    (data_dir / "collectors.json").write_text(json.dumps(CCFG))
    (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": "daily/test-model"}))
    (data_dir / "config.json").write_text(json.dumps({"mode": "shadow", "ramp": "week1"}))
    paths.set_mode(data_dir, "shadow", by="test", now=MON)
    return data_dir


def _run(now, recs, doc):
    r, t, c = make_router(ready_script(doc))
    return tick.run(now=now, collectors=collectors(recs), judge_router=r, clock=c.monotonic), t


def _ticks(data):
    conn = store.open_store(data)
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM ticks ORDER BY started_at")]
    finally:
        conn.close()


def test_tick_records_prompt_budget_telemetry(shadow):
    conn = store.open_store(shadow)
    learned.upsert_inferred(conn, fact="Likes quiet mornings", category="routine", topic=None, source="memory",
                            evidence_ref="memory:p:M#1", lane="personal", now=MON, confidence=0.6)
    conn.close()
    recs = {"todoist": [task(i, "2026-11-23", title="T" * 400) for i in range(5)], "bills": [bill(1, "2026-11-25")]}
    (shadow / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", "snapshot_chars": 2000}))
    out, _ = _run(MON, recs, decision("silent"))
    assert out["decision"] == "model_silent"
    row = [r for r in _ticks(shadow) if r["decision"] == "model_silent"][-1]
    assert row["records_total"] == 6 and row["records_shown"] + row["prompt_dropped"] == 6
    assert row["prompt_dropped"] > 0 and json.loads(row["dropped_by_source"])["todoist"] == row["prompt_dropped"]
    assert row["profile_facts_total"] == 1 and row["profile_facts_shown"] == 1 and row["profile_chars"] > 0


def test_rubyctl_status_shows_last_tick_prompt_budget(shadow):
    import rubyctl
    _run(MON, {"todoist": [task(1, "2026-11-23")]}, decision("silent"))
    line = rubyctl.prompt_report(shadow)
    assert line.startswith("prompt (last judged tick") and "records 1/1 shown, 0 dropped" in line
    assert "profile 0/0 facts" in line


def test_work_lane_offer_blocked_off_band_in_delivery_gate(shadow):
    for when, ref, lane, rec_fn in ((SAT, "cal:U", "work", lambda: cal("U", "2026-11-28T13:00:00-05:00", lane="work")),
                                    (MON_EVE + timedelta(days=1), "todoist:5", "business",
                                     lambda: task(5, "2026-11-24", lane="business", title="Supply order task"))):
        src = "calendar" if ref.startswith("cal") else "todoist"
        text = POINTER if lane == "work" else "The supply order task is due today."
        out, _ = _run(when, {src: [rec_fn()]}, decision("offer", ref, text, lane=lane))
        assert (out["decision"], out["reason"], out["outcome"]) == ("offer", "weekday_lane_off_band", "dropped"), out


def test_work_lane_offer_still_allowed_in_weekday_band(shadow):
    out, _ = _run(MON, {"calendar": [cal("U", "2026-11-23T13:00:00-05:00", lane="work")]},
                  decision("offer", "cal:U", POINTER, lane="work"))
    assert out["reason"] == "shadow_prepared"
