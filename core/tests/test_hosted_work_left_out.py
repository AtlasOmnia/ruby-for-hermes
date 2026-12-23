"""Issue #3 (owner decision): with a Hermes route treated as remote, a check-in leaves WORK-lane, local-only and
no-lane items, WORK / no-lane learned facts, WORK earlier messages and patterns learned from WORK out of the request
and judges the rest, as the overnight dream does. None of them is ever sent; the router's refusal of a request that
still contains one stays as a backstop. The reviewed local route is unchanged.

Synthetic only: the Hermes LLM facade is ``test_model4.FakeLlm``; no sockets, providers, profiles or credentials.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from judge_helpers import task
from ruby import judge_tick, learned, patterns, store, threads
from test_model4 import (CLOUD, LOCAL, OFFER, T0, TASK, WORK, FakeLlm, _offline, rows, run_tick,  # noqa: F401
                         setup)

LOCAL_ONLY = {**task(3, "2026-11-23", title="Dentist referral letter"), "local_only": True}
WORK_FACT = "Leads the Northwind migration team"
OLD_FACT = "Reviews the Halvorsen contracts"


def _seed_facts(data):
    conn = store.open_store(data)
    try:
        learned.upsert_inferred(conn, fact=WORK_FACT, category="work", topic="team", source="memory",
                                evidence_ref="mem:1", lane="work", now=T0, confidence=0.9)
        _, fid = learned.upsert_inferred(conn, fact=OLD_FACT, category="work", topic="contracts", source="memory",
                                         evidence_ref="mem:2", lane="personal", now=T0, confidence=0.9)
        conn.execute("UPDATE learned_facts SET lane = NULL WHERE id = ?", (fid,))   # a fact from before lanes
        conn.commit()
    finally:
        conn.close()


def _sent(llm) -> str:
    return json.dumps([c["messages"] for c in llm.calls])


def _last_gate(data) -> str:
    return rows(data, "SELECT gate_reason FROM ticks ORDER BY id DESC LIMIT 1")[0]["gate_reason"] or ""


def test_hosted_checkin_leaves_work_local_only_and_no_lane_content_out_and_judges_the_rest(setup):
    """A collected record always has a lane (``base.record``); a learned fact from before lanes has none."""
    data = setup(CLOUD)
    _seed_facts(data)
    llm = FakeLlm(OFFER)
    rec, _ = run_tick(CLOUD, {"todoist": [TASK, WORK, LOCAL_ONLY]}, llm)
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "shadow_prepared", "prepared")
    assert len(llm.calls) == 1
    sent = _sent(llm)
    assert "Renew library card" in sent
    for words in ("Quarterly planning deck", "Dentist referral letter", WORK_FACT, OLD_FACT, "todoist:2",
                  "todoist:3"):
        assert words not in sent
    # 2 items + 2 learned facts left out, counted (codes and counts only)
    assert "work_excluded:4" in _last_gate(data).split(",")
    assert rows(data, "SELECT item_ref FROM offers") == [{"item_ref": "todoist:1"}]


def test_hosted_checkin_with_only_work_items_makes_no_request(setup):
    data = setup(CLOUD)
    llm = FakeLlm(OFFER)
    rec, _ = run_tick(CLOUD, {"todoist": [WORK, LOCAL_ONLY]}, llm)
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("gated_silent", "all_work_excluded", "silent")
    assert llm.calls == []
    assert rows(data, "SELECT count(*) n FROM offers")[0]["n"] == 0


def test_hosted_checkin_leaves_out_work_earlier_messages_and_work_patterns(setup, monkeypatch):
    data = setup(CLOUD)
    thread = {"status": "open", "commitment": None, "work": True,
              "messages": [{"at": "2026-11-22 10:00", "ago": "1 d", "kind": "offer",
                            "text": "About the Quarterly planning deck review", "reaction": None, "reply": None,
                            "since": None}]}
    monkeypatch.setattr(threads, "collect", lambda conn, records, now, **kw: {"todoist:1": thread})
    work_pattern = {"id": "pw1", "signals": [{"source": "todoist", "where": {}, "min_count": 1}],
                    "need_type": "deck_pileup", "offer_shape": "offer to batch the deck reviews",
                    "action_type": None, "lane_scope": ["personal", "work"], "confidence": 0.8}
    monkeypatch.setattr(patterns, "match",
                        lambda conn, records, now, k=3: [patterns.Hit(work_pattern, ["todoist:1"], 1.0)])
    llm = FakeLlm(OFFER)
    rec, _ = run_tick(CLOUD, {"todoist": [TASK]}, llm)
    assert (rec["decision"], rec["reason"]) == ("offer", "shadow_prepared")
    sent = _sent(llm)
    assert "Renew library card" in sent
    assert "Quarterly planning deck" not in sent and "deck_pileup" not in sent and "batch the deck" not in sent
    assert "work_excluded:2" in _last_gate(data).split(",")


def test_request_still_holding_work_content_is_refused_as_before(setup, monkeypatch):
    """The backstop: if anything restricted were still shown, the router refuses the whole request, unchanged."""
    setup(CLOUD)
    monkeypatch.setattr(judge_tick, "_may_leave", lambda x: True, raising=False)
    llm = FakeLlm(OFFER)
    rec, _ = run_tick(CLOUD, {"todoist": [TASK, WORK]}, llm)
    assert (rec["decision"], rec["reason"]) == ("failed", "router:error:refused:privacy_excluded")
    assert llm.calls == []


def test_reviewed_local_route_still_sees_everything(setup):
    data = setup(LOCAL)
    llm = FakeLlm(OFFER)
    rec, _ = run_tick(LOCAL, {"todoist": [TASK, WORK, LOCAL_ONLY]}, llm)
    assert len(llm.calls) == 1
    sent = _sent(llm)
    assert "Quarterly planning deck" in sent and "Dentist referral letter" in sent
    assert "work_excluded" not in _last_gate(data)


def test_what_may_leave_is_the_dream_rule():
    ok = [{"lane": "personal"}, {"lane": "business"}, {"lane": "personal", "local_only": 0}]
    no = [{"lane": "work"}, {"lane": None}, {}, {"lane": "other"}, {"lane": "personal", "local_only": True},
          {"lane": "business", "local_only": 1}]
    may_leave = getattr(judge_tick, "_may_leave", None)
    assert may_leave is not None
    assert [may_leave(x) for x in ok] == [True] * len(ok)
    assert [may_leave(x) for x in no] == [False] * len(no)
    pat = {"signals": [], "need_type": "pileup", "offer_shape": "offer a list", "lane_scope": ["personal"]}
    assert judge_tick._pattern_may_leave(SimpleNamespace(pattern=pat))
    for bad in ({**pat, "lane_scope": ["personal", "work"]}, {**pat, "lane_scope": []},
                {**pat, "need_type": "work_pointer"}, {"lane_scope": ["personal"]}):
        assert not judge_tick._pattern_may_leave(SimpleNamespace(pattern=bad))
