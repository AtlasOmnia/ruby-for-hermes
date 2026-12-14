"""S17 R6 (v0.18.1) — coordinated repair after independent acceptance t_c1458711 / gym R5 HOLD.

1. A phone HOLD (or any HOLD) refuses a plan ``go`` *before* acceptance, grant issuance or request submission; a
   tick or reply under HOLD submits nothing. STOP still voids; resume never revives a stopped consent.
2. Provenance comes from a supported production path: the Todoist collector derives ``evidence_sources`` from the
   task as the Todoist API returns it (a mail / web / notes link in its content or description = external evidence,
   a missing field = ``unknown``), the plan stores it per block, and every calendar request carries ``taint`` and
   ``evidence_sources``. Unknown / external provenance is never moved by the standing no-reply policy (no request is
   submitted from a tick); an exact reply may still authorize the bounded ask action with its own grant.
Invented world (test_dayplan_live's Monday); fakes only; nothing reaches the network or a real profile.
"""
from __future__ import annotations

import json

import pytest

from dayplan_helpers import events, q, run, t
from send_helpers import CHAT
from test_dayplan_live import (_conn, accept, check_msg, hands_incoming, incoming, plan_msg, planned,  # noqa: F401
                               queues, reply, valid, world)

SRC = {"chat_id": CHAT, "message_id": "7", "user_id": CHAT}


def grants(root):
    return [json.loads(p.read_text()) for p in sorted((root / "grants").glob("*.json"))]


def pause(data_dir, now, hours=2):
    from datetime import timedelta
    from ruby import phone
    assert phone.write_phone_hold(data_dir, command="pause", now=now, expires_at=now + timedelta(hours=hours),
                                  source=SRC)


# ---------- 1. HOLD refuses go before grant / request ----------

def test_go_during_a_phone_pause_is_refused_before_any_grant_or_request(data_dir, queues):
    calq, handq = queues
    planned(data_dir)
    pause(data_dir, t(8, 3))
    out = accept(data_dir, t(8, 5))
    assert out["accepted"] is False and out.get("reason") == "held" and out.get("confirm")
    assert incoming(calq) == [] and grants(calq) == [] and grants(handq) == []
    assert q(data_dir, "SELECT accepted_at FROM day_plans")[0]["accepted_at"] is None
    assert q(data_dir, "SELECT count(*) n FROM grants_issued")[0]["n"] == 0


def test_go_under_a_mac_cli_hold_is_refused_too(data_dir, queues):
    from ruby import paths
    calq, _ = queues
    planned(data_dir)
    paths.hold_path(data_dir).write_text("2026-11-23T08:04:00-05:00 cli\n")
    out = accept(data_dir, t(8, 5))
    assert out["accepted"] is False and out.get("reason") == "held"
    assert incoming(calq) == [] and grants(calq) == []


def test_after_the_pause_lifts_a_fresh_go_applies_with_grants(data_dir, queues):
    from ruby import phone
    calq, _ = queues
    planned(data_dir)
    pause(data_dir, t(8, 3))
    assert accept(data_dir, t(8, 5))["accepted"] is False
    assert phone.lift_phone_hold(data_dir) == "lifted"
    out = accept(data_dir, t(8, 20))
    assert out["accepted"] is True
    assert len(incoming(calq)) == 3 and len(grants(calq)) == 3


def test_no_request_is_submitted_while_held(data_dir, queues):
    calq, handq = queues
    w, r, tg = planned(data_dir)
    accept(data_dir)
    n = len(incoming(calq))
    pause(data_dir, t(9, 0), hours=3)
    for hh, mm in ((9, 10), (9, 40), (10, 0), (10, 30)):
        run(t(hh, mm), w, r, tg)
    assert len(incoming(calq)) == n and hands_incoming(handq) == []
    held = [e for e in events(data_dir, "request") if e["action"] != "calendar.block.create"]
    assert all(e["outcome"] != "requested" for e in held)


# ---------- 2. provenance: Todoist collector -> block -> calendar request ----------

class _Http:
    def __init__(self, tasks):
        self.tasks, self.calls = tasks, []

    def __call__(self, url, headers, timeout):
        self.calls.append(url)
        if "/projects" in url:
            return 200, {"results": [{"id": "p1", "name": "Home"}]}
        return 200, {"results": self.tasks}


def _api_task(tid, **kw):
    return {"id": tid, "project_id": "p1", "content": kw.pop("content", "Do the thing"),
            "priority": 1, "due": {"date": "2026-11-23", "is_recurring": False}, **kw}


@pytest.mark.parametrize("fields,expected", [
    (dict(description=""), ["todoist"]),
    (dict(description="see https://mail.google.com/mail/u/0/#inbox/abc123"), ["mail", "todoist"]),
    (dict(description="from message://%3cabc@example.invalid%3e"), ["mail", "todoist"]),
    (dict(content="Check [presale](https://tickets.example.org/x)", description=""), ["todoist", "web"]),
    (dict(description="obsidian://open?vault=v&file=f"), ["notes", "todoist"]),
    (dict(), ["todoist", "unknown"]),                     # the API did not return a description: provenance unknown
])
def test_todoist_collector_derives_provenance_from_the_task_as_returned(fields, expected):
    from ruby.collectors import todoist
    http = _Http([_api_task("t1", **fields)])
    res = todoist.collect({"projects": {"Home": "personal"}}, t(7, 0), http=http, env={"TODOIST_API_KEY": "x"})
    rec = res.records[0]
    assert rec["evidence_sources"] == expected
    assert "description" not in rec and "mail.google" not in json.dumps(rec)     # never the text itself


def _tainted_world():
    w = world()
    for rec, _a, _g in w.rows:
        if rec["ref"] == "todoist:1":
            rec["evidence_sources"] = ["mail", "todoist"]
    return w


def test_calendar_requests_carry_taint_and_evidence_sources(data_dir, queues):
    calq, _ = queues
    planned(data_dir, w=_tainted_world())
    accept(data_dir)
    docs = incoming(calq)
    by_ref = {}
    for d in docs:
        for b in d["params"]["blocks"]:
            by_ref[b["title_ref"]] = d
        valid(d, t(8, 5))
    assert by_ref["todoist:1"]["taint"] == "external" and "mail" in by_ref["todoist:1"]["evidence_sources"]
    assert by_ref["todoist:3"]["taint"] == "none" and by_ref["todoist:3"]["evidence_sources"] == ["dayplan", "todoist"]


def test_a_tainted_block_is_never_moved_by_the_no_reply_standing_policy(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir, w=_tainted_world())
    accept(data_dir)
    for hh, mm in ((9, 10), (9, 40), (10, 0)):
        run(t(hh, mm), w, r, tg)
    moved = [d for d in incoming(calq) if d["action_type"] == "calendar.block.move"]
    assert moved == []
    mv = events(data_dir, "request", action="calendar.block.move", ref="todoist:1")
    assert mv and all(e["outcome"] == "blocked" and e["reason"] == "taint" for e in mv)


def test_missing_provenance_fails_closed_like_external(data_dir, queues):
    calq, _ = queues
    w = world()
    for rec, _a, _g in w.rows:
        rec.pop("evidence_sources", None)
    w, r, tg = planned(data_dir, w=w)
    accept(data_dir)
    for d in incoming(calq):
        assert d["taint"] == "external" and "unknown" in d["evidence_sources"]
    for hh, mm in ((9, 10), (9, 40), (10, 0)):
        run(t(hh, mm), w, r, tg)
    assert [d for d in incoming(calq) if d["action_type"] == "calendar.block.move"] == []


def test_clean_block_keeps_the_same_day_no_reply_move(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir, w=_tainted_world())
    accept(data_dir)
    for hh, mm in ((9, 10), (9, 40), (10, 0), (10, 30), (11, 0), (11, 30)):
        run(t(hh, mm), w, r, tg)
    moves = [d for d in incoming(calq) if d["action_type"] == "calendar.block.move"]
    assert moves and all(d["taint"] == "none" for d in moves)


def _until_check(data_dir, w, r, tg, ref):
    from datetime import timedelta
    from test_dayplan_live import sent
    now = t(8, 10)
    for _ in range(40):
        run(now, w, r, tg)
        rows = [e for e in sent(data_dir, "end_check") if e["ref"] == ref]
        if rows:
            return rows[-1]["message_id"], now
        now += timedelta(minutes=10)
    raise AssertionError("end check was not sent")


def test_an_exact_reply_authorizes_the_bounded_move_of_a_tainted_block_with_its_grant(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir, w=_tainted_world())
    accept(data_dir)
    msg, now = _until_check(data_dir, w, r, tg, "todoist:1")
    reply(data_dir, msg, "+30", now, msg="951")
    moves = [d for d in incoming(calq) if d["action_type"] == "calendar.block.move"]
    assert len(moves) == 1 and moves[0]["taint"] == "external"
    g = [x for x in grants(calq) if x["request_id"] == moves[0]["request_id"]]
    assert len(g) == 1 and g[0]["source"]["message_id"] == "951"


def test_a_tainted_block_reschedule_through_hands_keeps_its_taint(data_dir, queues):
    _, handq = queues
    w, r, tg = planned(data_dir, w=_tainted_world())
    accept(data_dir)
    msg, now = _until_check(data_dir, w, r, tg, "todoist:1")
    reply(data_dir, msg, "tomorrow", now, msg="952")
    docs = hands_incoming(handq)
    assert len(docs) == 1 and docs[0]["taint"] == "external" and "mail" in docs[0]["evidence_sources"]


def test_interrupt_evidence_keeps_record_provenance():
    from ruby import acting
    refs = {"todoist:5": {"source": "todoist", "evidence_sources": ["todoist", "web"]}}
    pa = {"params": {"tasks": [{"ref": "todoist:5"}]}}
    ev = acting.evidence_of(pa, refs=refs, item={"source": "todoist", "evidence_sources": ["todoist"]})
    assert "web" in ev


# ---------- 3. a plan-message retry is no longer the brief: it respects a busy meeting ----------

def test_a_plan_message_retry_never_interrupts_a_busy_meeting(data_dir, queues, monkeypatch):
    """The first plan message goes out with the brief even inside a meeting (S16c, kept). A retry after a refused
    first attempt is not the brief any more: it waits while a busy calendar event is in progress."""
    from ruby.dayplan import driver
    from test_dayplan_live import sent
    real_valid = driver.Live._valid
    refuse = {"on": True}

    def first_refused(self, text, b):   # S18 FR02: refuse every wording of the first attempt (the saferender ladder)
        return False if refuse["on"] else real_valid(self, text, b)
    monkeypatch.setattr(driver.Live, "_valid", first_refused)
    w, r, tg = planned(data_dir)                       # 08:00, inside the 08:00-09:00 meeting: refused (validator)
    refuse["on"] = False
    assert sent(data_dir, "plan_offer") == []
    assert [e["reason"] for e in events(data_dir, "ping", ping_kind="plan_offer")] == ["validator"]
    run(t(8, 30), w, r, tg)                            # retry while the meeting runs: waits
    assert sent(data_dir, "plan_offer") == []
    busy = [e for e in events(data_dir, "ping", ping_kind="plan_offer") if e["outcome"] == "suppressed"]
    assert busy and busy[-1]["reason"] == "busy"
    run(t(9, 10), w, r, tg)                            # meeting over: the retry goes out
    assert len(sent(data_dir, "plan_offer")) == 1
