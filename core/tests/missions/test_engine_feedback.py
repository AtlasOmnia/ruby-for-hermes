"""Correctable learning (criterion 11): structured feedback, bounded counters, reviewable ranking proposals."""
from __future__ import annotations

from datetime import timedelta

from ruby.missions import engine, feedback, policy
from test_engine_support import NOW, Prep, dumps, event, ledger_bytes, make_data, missions, rows, run, settings

OPEN = lambda: True  # noqa: E731


def complete_generations(data, s, n, *, lane="personal", kind="conference", start=NOW):
    """n verified packets for one lane/recipe (distinct occurrences; at most 3 per local day)."""
    ids, evs = [], []
    for i in range(n):
        day = start + timedelta(days=i // 3)
        ident = f"{lane}-{kind}-{i}"
        evs.append(event(ident, lane=lane, kind=kind, hours=20, now=day))
        out = run(data, s, list(evs), now=day)        # the complete list keeps earlier occurrences
        assert len(out["completed"]) == 1, out
        ids.append(out["completed"][0])
    return ids


def test_feedback_is_structured_and_only_for_verified_packets(tmp_path):
    data = make_data(tmp_path)
    s = settings(capabilities={"local_brief": {"mode": "auto"}, "local_drafts": {"mode": "ask"}})
    run(data, s, [event("w")])
    waiting = missions(data)[0]["id"]
    assert feedback.record_feedback(data, s, waiting, "useful", now=NOW, gate=OPEN)["reason"] == \
        "not_verified_packet"
    s2 = settings(revision=2)
    (mid,) = complete_generations(data, s2, 1)
    assert feedback.record_feedback(data, s2, mid, "great job!", now=NOW, gate=OPEN)["reason"] == "bad_label"
    assert feedback.record_feedback(data, s2, mid, "useful", now=NOW, gate=lambda: False)["reason"] == "gated"
    assert feedback.record_feedback(data, s2, "m-nope", "useful", now=NOW, gate=OPEN)["reason"] == "not_found"
    for label in ("useful", "too_late", "incorrect"):                # one record per generation, last label wins
        assert feedback.record_feedback(data, s2, mid, label, now=NOW, gate=OPEN)["ok"]
    assert rows(data, "SELECT label FROM feedback") == [{"label": "incorrect"}]


def test_repeated_feedback_proposes_and_only_acceptance_changes_ranking(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    ids = complete_generations(data, s, 3)
    for i, mid in enumerate(ids[:2]):
        feedback.record_feedback(data, s, mid, "not_useful", now=NOW, gate=OPEN)
    assert feedback.proposals(data) == []                            # two is not "repeated" enough
    feedback.record_feedback(data, s, ids[2], "incorrect", now=NOW, gate=OPEN)
    (p,) = feedback.proposals(data)
    assert p["kind"] == "lower_priority" and p["evidence"] == 3 and p["lane"] == "personal"
    assert p["counts"] == {"useful": 0, "not_useful": 2, "too_late": 0, "incorrect": 1}

    perms_before = policy.effective_permissions(s, now=NOW)
    day = NOW + timedelta(days=3)                                    # earlier deadlines passed: packets settled
    s1 = settings(caps={"missions_per_day": 1})
    # Without accepting, the urgent personal conference still wins the single slot.
    evs = [event("pc", lane="personal", hours=10, now=day), event("bm", kind="meeting", lane="business", hours=20,
                                                                  now=day)]
    out = run(data, s1 | {"revision": 2}, evs, now=day)
    assert [m["occurrence_id"] for m in missions(data) if m["id"] in out["admitted"]] == ["pc"]
    assert feedback.decide_proposal(data, s1 | {"revision": 2}, p["id"], accept=True, now=day)["ok"]
    assert feedback.proposals(data) == []
    day2 = day + timedelta(days=1)
    evs2 = [event("pc2", lane="personal", hours=10, now=day2), event("bm2", kind="meeting", lane="business",
                                                                     hours=20, now=day2)]
    out = run(data, s1 | {"revision": 2}, evs2, now=day2)
    assert [m["occurrence_id"] for m in missions(data) if m["id"] in out["admitted"]] == ["bm2"]
    assert policy.effective_permissions(s, now=NOW) == perms_before   # no grant / capability delta
    assert s == settings()


def test_reject_disable_and_reset(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    ids = complete_generations(data, s, 3)
    for mid in ids:
        feedback.record_feedback(data, s, mid, "useful", now=NOW, gate=OPEN)
    (p,) = feedback.proposals(data)
    assert p["kind"] == "raise_priority"
    assert feedback.decide_proposal(data, s, p["id"], accept=False, now=NOW)["status"] == "rejected"
    assert feedback.decide_proposal(data, s, p["id"], accept=True, now=NOW)["reason"] == "not_open"
    assert feedback.proposals(data) == []                            # not re-proposed without new evidence
    st = engine.status(data)["learning"]["counters"][0]
    assert st["rank_offset_hours"] == 0.0 and st["feedback"]["useful"] == 3 and st["reliability"]["complete"] == 3

    assert feedback.set_learning(data, s, False, now=NOW)["learning"] == "off"
    assert feedback.record_feedback(data, s, ids[0], "useful", now=NOW, gate=OPEN)["reason"] == "learning_disabled"
    assert feedback.set_learning(data, s, True, now=NOW)["ok"]
    assert feedback.reset(data, s, now=NOW, lane="personal")["cleared_feedback"] == 3
    assert rows(data, "SELECT COUNT(*) AS n FROM feedback")[0]["n"] == 0
    assert rows(data, "SELECT COUNT(*) AS n FROM proposals")[0]["n"] == 0
    assert feedback.reset(data, s, now=NOW, lane="work")["reason"] == "bad_scope"


def test_disabled_learning_ignores_accepted_preference(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    ids = complete_generations(data, s, 3)
    for mid in ids:
        feedback.record_feedback(data, s, mid, "not_useful", now=NOW, gate=OPEN)
    (p,) = feedback.proposals(data)
    feedback.decide_proposal(data, s, p["id"], accept=True, now=NOW)
    assert engine.status(data)["learning"]["counters"][0]["rank_offset_hours"] == 48.0
    feedback.set_learning(data, s, False, now=NOW)
    assert engine.status(data)["learning"]["counters"][0]["rank_offset_hours"] == 0.0


def test_undo_and_cancel_reverse_contributions_and_withdraw_proposal(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    ids = complete_generations(data, s, 3)
    for mid in ids:
        feedback.record_feedback(data, s, mid, "too_late", now=NOW, gate=OPEN)
    assert len(feedback.proposals(data)) == 1
    assert engine.undo(data, s, ids[0], now=NOW)["ok"]
    assert feedback.proposals(data) == []
    assert rows(data, "SELECT reversed FROM feedback WHERE mission_id = ?", (ids[0],)) == [{"reversed": 1}]
    assert engine.cancel(data, s, ids[1], now=NOW)["ok"]
    conn = engine_conn(data)
    try:
        assert feedback.counts(conn, "personal", "conference")["too_late"] == 1
    finally:
        conn.close()


def engine_conn(data):
    from ruby.missions import store
    return store.open_existing(data)


def test_lanes_never_share_learning(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    ids = complete_generations(data, s, 3, lane="personal")
    for mid in ids:
        feedback.record_feedback(data, s, mid, "not_useful", now=NOW, gate=OPEN)
    (p,) = feedback.proposals(data)
    feedback.decide_proposal(data, s, p["id"], accept=True, now=NOW)
    counters = {(c["lane"], c["recipe"]): c for c in engine.status(data)["learning"]["counters"]}
    assert counters[("personal", "conference")]["rank_offset_hours"] == 48.0
    conn = engine_conn(data)
    try:
        assert feedback.rank_offset_hours(conn, "business", "conference") == 0.0
        assert feedback.counts(conn, "business", "conference") == dict.fromkeys(feedback.LABELS, 0)
    finally:
        conn.close()


def test_feedback_stores_no_text(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    (mid,) = complete_generations(data, s, 1)
    feedback.record_feedback(data, s, mid, "useful", now=NOW, gate=OPEN)
    cols = {r["name"] for r in rows(data, "PRAGMA table_info(feedback)")}
    assert cols == {"mission_id", "lane", "recipe", "generation", "label", "reversed", "at"}
    assert b"Canary" not in ledger_bytes(data)
    assert "Canary" not in dumps(engine.status(data))
