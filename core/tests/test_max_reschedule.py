"""S18 Max FR06 — exact, deadline-safe rescheduling proposals (``ruby.reschedule``).

A proposal is frozen: its exact executor ``params`` and their ``params_sha256`` (the ``ruby-grants/v1`` hash) are fixed
when it is offered, and the request built at consent must hash to the same value. A calendar-block move (Ruby's own
calendar, same local day) and a Todoist due-date change are distinct kinds and never both for one task. Deadlines
(collector ``deadline`` / ``deadline_state``) are never crossed; an unknown deadline is not "no deadline". Timed and
recurring Todoist dues are refused visibly (the unchanged hands adapter would drop the time). Consent needs an
unexpired, unused proposal whose precondition still holds; an outcome is ``verified`` only when the executor said
``executed`` AND an ok read-back shows exactly the proposed value. Every id, date and title is invented.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from ruby import reschedule as rs
from ruby.collectors import base
from ruby.hands import authority, protocol

ET = ZoneInfo("America/New_York")
UTC = timezone.utc
CAL_ID = "c_" + "0123456789abcdef" * 4 + "@group.calendar.google.com"
FETCHED = "2026-11-23T10:30:00-05:00"


def t(hh, mm=0, day=23, month=11, fold=0):
    return datetime(2026, month, day, hh, mm, tzinfo=ET, fold=fold)


NOW = t(10, 40)


def rec(tid="1007", *, lane="personal", due="2026-11-23", has_time=False, recurring=False, deadline=None,
        deadline_state=None, fp=None, sources=("todoist",), drop=()):
    r = base.record(lane, "todoist", f"todoist:{tid}", FETCHED, title=f"Synthetic task {tid}", due=due,
                    due_has_time=has_time, overdue=due < "2026-11-23", evidence_sources=list(sources),
                    fp=fp or (tid * 4)[:16], recurring=recurring, deadline=deadline,
                    deadline_state=deadline_state or ("date" if deadline else "none"))
    for k in drop:
        r.pop(k, None)
    return r


def block(bid="blk-1006-a", ref="todoist:1006", start=t(12, 10), end=t(13, 40), lane="personal", state="on"):
    return {"block_id": bid, "ref": ref, "start": start.isoformat(), "end": end.isoformat(), "lane": lane,
            "state": state}


def T2(**kw):   # overdue, deferred, real deadline 2026-11-25 (as in the Max world)
    return rec("1003", due="2026-11-20", deadline="2026-11-25", **kw)


def opt(x):
    assert isinstance(x, rs.Option), x
    return x


# ---- exact params and hash --------------------------------------------------------------------------------------

def test_params_frozen_sha_todoist_and_grant_contract(tmp_path):
    r = rec("1007")
    o = opt(rs.propose_todoist_date(r, date(2026, 11, 24), now=NOW))
    assert o.kind == "todoist_date" and o.action_type == "todoist.reschedule" and o.ref == "todoist:1007"
    assert o.params == {"tasks": [{"id": "1007", "seen": r["fp"], "due_date": "2026-11-24"}]}
    assert o.params_sha256 == authority.params_sha256(o.params)
    o.params["tasks"][0]["due_date"] = "2026-12-31"           # a copy: the frozen proposal cannot be edited
    assert o.params["tasks"][0]["due_date"] == "2026-11-24"
    with pytest.raises(Exception):
        o.params_sha256 = "0" * 64                            # frozen dataclass
    doc = rs.to_request(o, now=NOW + timedelta(minutes=5))
    assert protocol.validate_request(doc, NOW + timedelta(minutes=5)) == (True, "ok")
    assert authority.params_sha256(doc["params"]) == o.params_sha256 and rs.matches_request(o, doc)
    assert doc["level"] == "ask" and doc["origin_lane"] == "personal"
    # the real executor-side grant check accepts exactly this request and nothing else
    (tmp_path / "grants" / "used").mkdir(parents=True)
    cfg = {"chat_id": "424242", "user_ids": ["424242"]}
    src = {"chat_id": "424242", "message_id": "951", "user_id": "424242"}
    authority.write_grant(tmp_path, authority.build_grant(request_id=doc["request_id"], action_type=doc["action_type"],
                                                          params=doc["params"], source=src, now=NOW))
    other = json.loads(json.dumps(doc))
    other["params"]["tasks"][0]["due_date"] = "2026-11-25"
    assert not rs.matches_request(o, other)
    assert authority.authorize(tmp_path, other, NOW, source_cfg=cfg, stop=None) == (False, "grant:mismatch")
    assert authority.authorize(tmp_path, doc, NOW, source_cfg=cfg, stop=None) == (True, "ok")
    assert authority.authorize(tmp_path, doc, NOW, source_cfg=cfg, stop=None)[0] is False   # single use


def test_params_frozen_sha_calendar_block():
    b = block()
    o = opt(rs.propose_block_move(b, rec("1006"), start=t(16, 10), now=NOW, calendar_id=CAL_ID))
    assert o.kind == "calendar_block" and o.action_type == "calendar.block.move"
    assert o.params == {"calendar_id": CAL_ID, "blocks": [{"block_id": "blk-1006-a", "start": "2026-11-23T16:10:00-05:00",
                                                             "end": "2026-11-23T17:40:00-05:00"}]}
    assert o.params_sha256 == authority.params_sha256(o.params)
    doc = rs.to_request(o, now=NOW, seq=3)
    assert authority.params_sha256(doc["params"]) == o.params_sha256 and doc["action_type"] == "calendar.block.move"
    assert rs.matches_request(o, doc)
    same = opt(rs.propose_block_move(b, rec("1006"), start=t(16, 10), now=NOW, calendar_id=CAL_ID))
    assert same.option_id == o.option_id and same.params_sha256 == o.params_sha256      # deterministic


# ---- calendar block vs Todoist date --------------------------------------------------------------------------------

def test_calendar_block_vs_todoist_date_distinct():
    cal = opt(rs.propose_block_move(block(), rec("1006"), start=t(16, 10), now=NOW, calendar_id=CAL_ID))
    day = opt(rs.propose_todoist_date(rec("1007"), date(2026, 11, 24), now=NOW))
    assert "due_date" not in json.dumps(cal.params) and "tasks" not in cal.params       # a block move never re-dates
    assert "blocks" not in day.params and "calendar_id" not in day.params               # a re-date moves no block
    choice = rs.bundle([cal, day])
    assert isinstance(choice, dict) and choice["option_ids"] == [cal.option_id, day.option_id]
    assert choice["choice_sha256"] == authority.params_sha256([cal.params_sha256, day.params_sha256])
    # the same task may not be both moved on the calendar and re-dated in Todoist by one choice
    both = rs.bundle([cal, opt(rs.propose_todoist_date(rec("1006"), date(2026, 11, 24), now=NOW))])
    assert isinstance(both, rs.Refusal) and both.code == "same_ref_twice"
    assert rs.bundle([cal, cal]).code == "same_ref_twice"
    # a calendar move is today-only; another day is a Todoist date proposal, not a block
    far = rs.propose_block_move(block(), rec("1006"), start=t(10, 0, day=24), now=NOW, calendar_id=CAL_ID)
    assert isinstance(far, rs.Refusal) and far.code == "not_today"


def test_block_move_uses_the_exact_free_slot_when_no_start_given():
    busy = [(t(13), t(15)), (t(15, 30), t(16))]
    o = opt(rs.propose_block_move(block(start=t(10, 0), end=t(10, 30)), rec("1006"), now=NOW, calendar_id=CAL_ID,
                                  busy=busy))
    blk = o.params["blocks"][0]
    start, end = datetime.fromisoformat(blk["start"]), datetime.fromisoformat(blk["end"])
    assert end - start == timedelta(minutes=30) and start >= NOW + rs.SLOT_LEAD
    assert all(end <= s or start >= e for s, e in busy)
    clash = rs.propose_block_move(block(), rec("1006"), start=t(13, 30), now=NOW, calendar_id=CAL_ID, busy=busy)
    assert clash.code == "slot_busy"


# ---- deadlines ------------------------------------------------------------------------------------------------------

def test_never_past_deadline():
    assert opt(rs.propose_todoist_date(T2(), date(2026, 11, 24), now=NOW)).params["tasks"][0]["due_date"] == "2026-11-24"
    assert opt(rs.propose_todoist_date(T2(), date(2026, 11, 25), now=NOW))          # on the deadline day is allowed
    past = rs.propose_todoist_date(T2(), date(2026, 11, 26), now=NOW)
    assert isinstance(past, rs.Refusal) and past.code == "past_deadline" and past.ref == "todoist:1003"
    gone = rec("1004", due="2026-11-20", deadline="2026-11-22")                       # deadline already passed
    assert rs.propose_todoist_date(gone, date(2026, 11, 23), now=NOW).code == "past_deadline"
    assert rs.propose_block_move(block(ref="todoist:1004"), gone, start=t(16, 10), now=NOW,
                                 calendar_id=CAL_ID).code == "past_deadline"
    # deadline today: a block later today is still on the deadline day
    assert opt(rs.propose_block_move(block(ref="todoist:1004"), rec("1004", deadline="2026-11-23"), start=t(16, 10),
                                     now=NOW, calendar_id=CAL_ID))


def test_unknown_deadline_is_not_no_deadline():
    unknown = rec("1007", deadline_state="unknown")
    assert rs.propose_todoist_date(unknown, date(2026, 11, 24), now=NOW).code == "deadline_unknown"
    legacy = rec("1007", drop=("deadline", "deadline_state"))                         # older record: no evidence
    assert rs.propose_todoist_date(legacy, date(2026, 11, 24), now=NOW).code == "deadline_unknown"
    plain = rec("1007", drop=("deadline_state",))                                     # explicit null deadline
    assert opt(rs.propose_todoist_date(plain, date(2026, 11, 24), now=NOW))
    max_world_style = rec("1003", due="2026-11-20", deadline="2026-11-25", drop=("deadline_state",))
    assert rs.propose_todoist_date(max_world_style, date(2026, 11, 26), now=NOW).code == "past_deadline"
    # a same-day block move cannot cross any deadline that is today or later: allowed without a known deadline
    assert opt(rs.propose_block_move(block(), rec("1006", deadline_state="unknown"), start=t(16, 10), now=NOW,
                                     calendar_id=CAL_ID))
    assert rs.propose_todoist_date(rec("1007", deadline="2026-11-25", deadline_state="unknown"), date(2026, 11, 24),
                                   now=NOW).code == "malformed:deadline"


# ---- unsupported kinds refuse visibly; never drop time ---------------------------------------------------------------

def test_timed_and_recurring_refuse_visibly():
    timed = rec("1005", due="2026-11-23T14:00:00-05:00", has_time=True)
    r1 = rs.propose_todoist_date(timed, date(2026, 11, 24), now=NOW)
    assert isinstance(r1, rs.Refusal) and r1.code == "unsupported:timed_due" and not r1.ok
    r2 = rs.propose_todoist_date(rec("1008", recurring=True), date(2026, 11, 24), now=NOW)
    assert r2.code == "unsupported:recurring"
    assert {"unsupported:timed_due", "unsupported:recurring"} <= set(rs.REFUSALS)
    assert rs.SUPPORT["todoist_date"]["timed_due"] == "unsupported" and rs.SUPPORT["todoist_date"]["recurring"] == \
        "unsupported"
    assert r1.to_json() == {"ok": False, "code": "unsupported:timed_due", "ref": "todoist:1005", "kind": "todoist_date"}
    work = rec("9001", lane="work", drop=("fp", "recurring", "deadline", "deadline_state"))
    assert rs.propose_todoist_date(work, date(2026, 11, 24), now=NOW).code == "never:work_lane"


# ---- unknown / malformed fields ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("record,code", [
    (rec("1007", drop=("fp",)), "precondition_missing"),
    (rec("1007", fp="NOTHEX"), "malformed:fp"),
    (rec("1007", drop=("due_has_time",)), "precondition_missing"),
    (rec("1007", drop=("recurring",)), "precondition_missing"),
    (dict(rec("1007"), ref="todoist:bad id"), "malformed:ref"),
    (dict(rec("1007"), source="calendar"), "malformed:source"),
    (dict(rec("1007"), due="23/11/2026"), "malformed:due"),
    (dict(rec("1007"), deadline_state="maybe"), "malformed:deadline"),
    (dict(rec("1007"), deadline="2026-11-31", deadline_state="date"), "malformed:deadline"),
])
def test_malformed_records_refuse(record, code):
    assert rs.propose_todoist_date(record, date(2026, 11, 24), now=NOW).code == code


def test_malformed_inputs_and_persisted_options():
    r = rec("1007")
    assert rs.propose_todoist_date(r, "2026-11-31", now=NOW).code == "malformed:date"
    assert rs.propose_todoist_date(r, date(2026, 11, 22), now=NOW).code == "past_date"
    assert rs.propose_todoist_date(r, date(2026, 11, 23), now=NOW).code == "no_change"
    with pytest.raises(ValueError):
        rs.propose_todoist_date(r, date(2026, 11, 24), now=datetime(2026, 11, 23, 10, 40))   # naive clock
    assert rs.propose_block_move(dict(block(), extra="x"), r, start=t(16), now=NOW,
                                 calendar_id=CAL_ID).code == "malformed:block"
    assert rs.propose_block_move(block(), r, start=t(16), now=NOW, calendar_id="primary").code == "malformed:calendar_id"
    o = opt(rs.propose_todoist_date(r, date(2026, 11, 24), now=NOW))
    doc = o.to_json()
    assert rs.load_option(json.loads(json.dumps(doc))) == o                       # round trip
    with pytest.raises(rs.ProposalError, match="schema"):
        rs.load_option(dict(doc, note="hi"))
    tampered = json.loads(json.dumps(doc))
    tampered["params"]["tasks"][0]["due_date"] = "2026-11-30"
    with pytest.raises(rs.ProposalError, match="tampered"):
        rs.load_option(tampered)
    o_mail = opt(rs.propose_todoist_date(rec("1007", sources=("mail", "todoist")), date(2026, 11, 24), now=NOW))
    laundered = dict(o_mail.to_json(), evidence_sources=["todoist"], taint="none")
    with pytest.raises(rs.ProposalError, match="tampered"):
        rs.load_option(laundered)


# ---- expiry / replay / current precondition ----------------------------------------------------------------------------

def test_consent_requires_unexpired_unused_and_current():
    r = T2()
    o = opt(rs.propose_todoist_date(r, date(2026, 11, 25), now=NOW))
    later = NOW + timedelta(minutes=5)
    assert rs.check_current(o, now=later, current=r) == "ok"
    assert rs.check_current(o, now=later, current=r, used={o.option_id}) == "replayed"
    assert rs.check_current(o, now=datetime.fromisoformat(o.expires_at), current=r) == "expired"
    assert datetime.fromisoformat(o.expires_at) - NOW <= authority.GRANT_TTL
    assert rs.check_current(o, now=NOW - timedelta(minutes=10), current=r) == "not_yet"
    assert rs.check_current(o, now=later, current=r, source_ok=False) == "source_unavailable"
    assert rs.check_current(o, now=later, current=None) == "task_gone"
    assert rs.check_current(o, now=later, current=dict(r, fp="ffffffffffffffff")) == "drift"
    assert rs.check_current(o, now=later, current=dict(r, due="2026-11-21")) == "drift"
    earlier = dict(r, deadline="2026-11-24")                  # deadline moved in: 11-25 would now cross it
    assert rs.check_current(o, now=later, current=earlier) == "deadline_changed"
    assert rs.check_current(o, now=later, current=dict(r, deadline_state="unknown", deadline=None)) == \
        "deadline_changed"
    assert rs.check_current(o, now=later, current=dict(r, due_has_time=True)) == "drift"
    with pytest.raises(rs.ProposalError, match="expired"):
        rs.to_request(o, now=datetime.fromisoformat(o.expires_at))


def test_block_consent_requires_the_block_unchanged_and_slot_ahead():
    b, r = block(), rec("1006")
    o = opt(rs.propose_block_move(b, r, start=t(16, 10), now=NOW, calendar_id=CAL_ID))
    later = NOW + timedelta(minutes=5)
    assert rs.check_current(o, now=later, current=r, current_block=b) == "ok"
    assert rs.check_current(o, now=later, current=r, current_block=None) == "block_gone"
    assert rs.check_current(o, now=later, current=r, current_block=dict(b, state="done")) == "block_closed"
    moved = block(start=t(12, 30), end=t(14, 0))
    assert rs.check_current(o, now=later, current=r, current_block=moved) == "block_changed"
    assert rs.check_current(o, now=t(12, 0), current=r, current_block=b) == "ok"
    o2 = opt(rs.propose_block_move(b, r, start=t(11, 0), now=NOW, calendar_id=CAL_ID))
    assert rs.check_current(o2, now=t(11, 0), current=r, current_block=b) == "slot_passed"
    assert rs.check_current(o, now=later, current=dict(r, deadline="2026-11-22", deadline_state="date"),
                            current_block=b) == "deadline_changed"


# ---- DST and local day ---------------------------------------------------------------------------------------------------

def test_dst_fall_back_keeps_exact_elapsed_duration():
    now = datetime(2026, 11, 1, 0, 10, tzinfo=ET)
    b = block(start=datetime(2026, 11, 1, 0, 15, tzinfo=ET), end=datetime(2026, 11, 1, 1, 15, tzinfo=ET))
    o = opt(rs.propose_block_move(b, rec("1006", due="2026-11-01"), start=datetime(2026, 11, 1, 1, 30, tzinfo=ET),
                                  now=now, calendar_id=CAL_ID))
    blk = o.params["blocks"][0]
    assert (blk["start"], blk["end"]) == ("2026-11-01T01:30:00-04:00", "2026-11-01T01:30:00-05:00")
    assert datetime.fromisoformat(blk["end"]) - datetime.fromisoformat(blk["start"]) == timedelta(hours=1)
    second = opt(rs.propose_block_move(b, rec("1006", due="2026-11-01"),
                                       start=datetime(2026, 11, 1, 1, 30, tzinfo=ET, fold=1), now=now,
                                       calendar_id=CAL_ID))
    assert second.params["blocks"][0]["start"] == "2026-11-01T01:30:00-05:00" and second.params_sha256 != \
        o.params_sha256                                         # the two 01:30s are different instants


def test_dst_spring_forward_nonexistent_time_refused():
    now = datetime(2026, 3, 8, 0, 30, tzinfo=ET)
    b = block(start=datetime(2026, 3, 8, 1, 0, tzinfo=ET), end=datetime(2026, 3, 8, 1, 30, tzinfo=ET))
    bad = rs.propose_block_move(b, rec("1006", due="2026-03-08"), start=datetime(2026, 3, 8, 2, 30, tzinfo=ET),
                                now=now, calendar_id=CAL_ID)
    assert isinstance(bad, rs.Refusal) and bad.code == "nonexistent_local_time"
    ok = opt(rs.propose_block_move(b, rec("1006", due="2026-03-08"), start=datetime(2026, 3, 8, 3, 0, tzinfo=ET),
                                   now=now, calendar_id=CAL_ID))
    assert ok.params["blocks"][0]["start"] == "2026-03-08T03:00:00-04:00"


def test_local_day_not_utc_day_and_expiry_at_local_midnight():
    now = datetime(2026, 11, 24, 4, 30, tzinfo=UTC)          # 23:30 on Monday 11-23 in New York
    r = rec("1007", due="2026-11-20")
    o = opt(rs.propose_todoist_date(r, date(2026, 11, 23), now=now))   # "today" is the local day
    assert datetime.fromisoformat(o.expires_at) == datetime(2026, 11, 24, 0, 0, tzinfo=ET)
    assert rs.check_current(o, now=now + timedelta(minutes=31), current=r) == "expired"
    over = rs.propose_block_move(block(start=t(22), end=t(23)), rec("1006"), start=t(23, 40), now=now,
                                 calendar_id=CAL_ID)
    assert isinstance(over, rs.Refusal) and over.code == "not_today"          # would end after local midnight


# ---- tainted source ---------------------------------------------------------------------------------------------------

def test_tainted_source_is_carried_never_laundered():
    mail = rec("1007", sources=("mail", "todoist"))
    o = opt(rs.propose_todoist_date(mail, date(2026, 11, 24), now=NOW))
    assert o.taint == "external" and o.evidence_sources == ("mail", "todoist") and o.requires_grant
    doc = rs.to_request(o, now=NOW)
    assert doc["taint"] == "external" and doc["evidence_sources"] == ["mail", "todoist"]
    assert protocol.validate_request(doc, NOW) == (True, "ok")
    nosrc = rec("1007", drop=("evidence_sources",))
    o2 = opt(rs.propose_todoist_date(nosrc, date(2026, 11, 24), now=NOW))
    assert o2.taint == "external" and o2.evidence_sources == ("todoist", "unknown")
    cal = opt(rs.propose_block_move(block(), rec("1006", sources=("todoist", "web")), start=t(16, 10), now=NOW,
                                    calendar_id=CAL_ID))
    cdoc = rs.to_request(cal, now=NOW)
    assert cdoc["taint"] == "external" and cdoc["evidence_sources"] == ["dayplan", "todoist", "web"]
    clean = opt(rs.propose_block_move(block(), rec("1006"), start=t(16, 10), now=NOW, calendar_id=CAL_ID))
    assert clean.taint == "none" and clean.requires_grant         # untainted is still exact consent, never standing


# ---- executor outcome: verified only on executed + exact read-back ------------------------------------------------------

def _resp(doc, status="executed", code="ok", rid=None):
    return {"v": doc["v"], "request_id": rid or doc["request_id"], "ok": status == "executed", "status": status,
            "code": code, "result_ref": None, "undo_token": None, "undo_expires_at": None, "counts": {},
            "at": NOW.isoformat()}


def test_executor_mismatch_is_failed_never_done():
    r = T2()
    o = opt(rs.propose_todoist_date(r, date(2026, 11, 24), now=NOW))
    doc = rs.to_request(o, now=NOW)
    good = dict(r, due="2026-11-24", overdue=False, fp="0123456789abcdef")
    assert rs.verify(o, request=doc, response=None, readback=None) == rs.Verdict("pending", "no_response")
    assert rs.verify(o, request=doc, response=_resp(doc), readback=good) == rs.Verdict("verified", "ok")
    assert rs.verify(o, request=doc, response=_resp(doc), readback=dict(good, due="2026-11-23")) == \
        rs.Verdict("failed", "readback_mismatch")
    timed = dict(good, due="2026-11-24T09:00:00-05:00", due_has_time=True)
    assert rs.verify(o, request=doc, response=_resp(doc), readback=timed).status == "failed"
    assert rs.verify(o, request=doc, response=_resp(doc), readback=dict(good, recurring=True)).status == "failed"
    assert rs.verify(o, request=doc, response=_resp(doc), readback=dict(good, deadline="2026-11-23")) == \
        rs.Verdict("failed", "deadline_crossed")
    assert rs.verify(o, request=doc, response=_resp(doc, rid="other_request_1"), readback=good) == \
        rs.Verdict("failed", "response_mismatch")
    assert rs.verify(o, request=doc, response=_resp(doc, "refused", "grant:mismatch"), readback=good) == \
        rs.Verdict("failed", "refused:grant:mismatch")
    assert rs.verify(o, request=doc, response=_resp(doc), readback=good, readback_ok=False) == \
        rs.Verdict("unverified", "readback_unavailable")
    assert rs.verify(o, request=doc, response=_resp(doc), readback=None) == rs.Verdict("unverified", "readback_missing")
    edited = json.loads(json.dumps(doc))
    edited["params"]["tasks"][0]["due_date"] = "2026-11-25"
    assert rs.verify(o, request=edited, response=_resp(edited), readback=dict(good, due="2026-11-25")) == \
        rs.Verdict("failed", "request_mismatch")


def test_block_readback_must_match_exact_instants():
    b, r = block(), rec("1006")
    o = opt(rs.propose_block_move(b, r, start=t(16, 10), now=NOW, calendar_id=CAL_ID))
    doc = rs.to_request(o, now=NOW, seq=1)
    moved = dict(b, start=t(16, 10).astimezone(UTC).isoformat(), end=t(17, 40).isoformat())  # same instants
    assert rs.verify(o, request=doc, response=_resp(doc), readback=moved) == rs.Verdict("verified", "ok")
    off = dict(b, start=t(16, 15).isoformat(), end=t(17, 45).isoformat())
    assert rs.verify(o, request=doc, response=_resp(doc), readback=off) == rs.Verdict("failed", "readback_mismatch")
    assert rs.verify(o, request=doc, response=_resp(doc), readback=dict(moved, state="removed")).status == "failed"


# ---- end to end on real code: collector record -> proposal -> real hands executor -> re-collect -> verify -----------------

class _Adapter:
    def __init__(self, tasks, lie=None):
        self.tasks, self.lie = tasks, lie

    def get_task(self, task_id):
        return json.loads(json.dumps(self.tasks[task_id]))

    def update_task(self, task_id, body):
        task = self.tasks[task_id]
        if "due_date" in body:
            task["due"] = {"date": self.lie or body["due_date"], "string": body["due_date"], "is_recurring": False,
                           "timezone": None, "lang": "en"}
            task["updated_at"] = "2026-11-23T16:00:00Z"
        return self.get_task(task_id)


def _api_task(tid="7001", deadline=None):
    return {"id": tid, "project_id": "p1", "content": "Synthetic renew permit", "description": "", "priority": 1,
            "labels": [], "updated_at": "2026-11-20T10:00:00Z", "deadline": deadline,
            "due": {"date": "2026-11-20", "is_recurring": False, "string": "Nov 20", "lang": "en", "timezone": None}}


def _collect(tasks, now):
    from ruby.collectors import todoist

    def http(url, headers, timeout):
        if "projects" in url:
            return 200, {"results": [{"id": "p1", "name": "Inbox"}], "next_cursor": None}
        return 200, {"results": list(tasks.values()), "next_cursor": None}
    res = todoist.collect({"unmapped_lane": "personal"}, now, http=http, env={"TODOIST_API_KEY": "synthetic"})
    return res.coverage["ok"], {r["ref"]: r for r in res.records}


@pytest.mark.parametrize("lie", [None, "2026-11-23"])
def test_real_collector_proposal_hands_executor_readback(tmp_path, lie):
    from s17_helpers import grant_for, hands_env, process, source
    tasks = {"7001": _api_task(deadline={"date": "2026-11-25", "lang": "en"})}
    ok, records = _collect(tasks, NOW)
    r = records["todoist:7001"]
    assert ok and (r["deadline"], r["deadline_state"]) == ("2026-11-25", "date")
    assert rs.propose_todoist_date(r, date(2026, 11, 26), now=NOW).code == "past_deadline"
    o = opt(rs.propose_todoist_date(r, date(2026, 11, 24), now=NOW))
    consent = NOW + timedelta(minutes=5)
    assert rs.check_current(o, now=consent, current=_collect(tasks, consent)[1]["todoist:7001"]) == "ok"
    doc = rs.to_request(o, now=consent)
    data, _control = hands_env(tmp_path, "http://127.0.0.1:9/")
    grant_for(data, doc, now=consent, src=source("951"))
    adapter = _Adapter(tasks, lie=lie)
    resp = process(data, doc, now=consent + timedelta(minutes=10), factory=lambda c: adapter)
    ok2, after = _collect(tasks, consent + timedelta(minutes=20))
    verdict = rs.verify(o, request=doc, response=resp, readback=after.get("todoist:7001"), readback_ok=ok2)
    if lie is None:
        assert resp["status"] == "executed" and verdict == rs.Verdict("verified", "ok")
    else:   # the provider wrote something else: the real executor rolls back and says failed; never "done"
        assert resp["status"] == "failed" and verdict.status == "failed"


# ---- r1: pre-write deadline fence (a deadline edited after consent, before the executor writes) --------------------------

class _CountingAdapter(_Adapter):
    """``_Adapter`` that counts provider mutations and can delete the task or edit its deadline at write time."""

    def __init__(self, tasks, lie=None, deadline_on_write=None):
        super().__init__(tasks, lie)
        self.writes, self.deadline_on_write = [], deadline_on_write

    def get_task(self, task_id):
        if task_id not in self.tasks:
            from ruby.hands.todoist import AdapterError
            raise AdapterError("http_404")
        return super().get_task(task_id)

    def update_task(self, task_id, body):
        self.writes.append((task_id, dict(body)))
        if self.deadline_on_write is not None and len(self.writes) == 1:   # a remote edit lands with the write
            self.tasks[task_id]["deadline"] = self.deadline_on_write
        return super().update_task(task_id, body)


def _consented(tmp_path, deadline, new=date(2026, 11, 24)):
    """Real collector -> proposal -> consent check -> exact request -> grant; -> (tasks, option, doc, data, at)."""
    from s17_helpers import grant_for, hands_env, source
    tasks = {"7001": _api_task(deadline=deadline)}
    ok, records = _collect(tasks, NOW)
    o = opt(rs.propose_todoist_date(records["todoist:7001"], new, now=NOW))
    consent = NOW + timedelta(minutes=5)
    assert rs.check_current(o, now=consent, current=_collect(tasks, consent)[1]["todoist:7001"]) == "ok"
    doc = rs.to_request(o, now=consent)
    data, _control = hands_env(tmp_path, "http://127.0.0.1:9/")
    grant_for(data, doc, now=consent, src=source("951"))
    return tasks, o, doc, data, consent + timedelta(minutes=10)


@pytest.mark.parametrize("edit", [
    pytest.param({"date": "2026-11-23", "lang": "en"}, id="shortened"),          # 11-24 would now cross it
    pytest.param(None, id="deleted"),                                            # deadline removed
    pytest.param({"string": "next friday", "lang": "en"}, id="malformed"),       # unreadable -> unknown
    pytest.param("KEY_REMOVED", id="key_missing"),                               # e.g. a v2-shaped answer
    pytest.param({"date": "2026-11-26", "lang": "en"}, id="extended"),           # any change: consent was exact
])
def test_deadline_edit_after_consent_before_executor_makes_zero_writes(tmp_path, edit):
    from s17_helpers import process
    tasks, o, doc, data, run_at = _consented(tmp_path, {"date": "2026-11-25", "lang": "en"})
    # the remote edit does NOT touch updated_at / due / content: only the deadline differs
    if edit == "KEY_REMOVED":
        del tasks["7001"]["deadline"]
    else:
        tasks["7001"]["deadline"] = edit
    before = json.loads(json.dumps(tasks))
    adapter = _CountingAdapter(tasks)
    resp = process(data, doc, now=run_at, factory=lambda c: adapter)
    assert adapter.writes == [], "a provider mutation happened after the deadline changed"
    assert tasks == before
    assert resp["status"] == "refused" and resp["code"] == "drift" and resp["ok"] is False
    ok2, after = _collect(tasks, run_at)
    assert rs.verify(o, request=doc, response=resp, readback=after["todoist:7001"], readback_ok=ok2).status == "failed"


def test_task_deleted_after_consent_makes_zero_writes(tmp_path):
    from s17_helpers import process
    tasks, _o, doc, data, run_at = _consented(tmp_path, None)
    del tasks["7001"]
    adapter = _CountingAdapter(tasks)
    resp = process(data, doc, now=run_at, factory=lambda c: adapter)
    assert adapter.writes == [] and resp["status"] == "failed" and resp["code"] == "http_404"


def test_fingerprint_binds_normalized_deadline_presence_state_and_date():
    base_task = _api_task(deadline={"date": "2026-11-25", "lang": "en"})
    fp = protocol.fingerprint(base_task)
    same = dict(base_task, deadline={"date": "2026-11-25", "lang": "de", "string": "25 Nov"})   # normalized equal
    assert protocol.fingerprint(same) == fp
    variants = {
        "date": dict(base_task, deadline={"date": "2026-11-24", "lang": "en"}),
        "none": dict(base_task, deadline=None),
        "unknown": dict(base_task, deadline={"date": "2026-11-25T17:00:00"}),
        "absent": {k: v for k, v in base_task.items() if k != "deadline"},
    }
    fps = {k: protocol.fingerprint(v) for k, v in variants.items()}
    assert fp not in fps.values() and len(set(fps.values())) == 4        # present-but-unknown != absent
    assert protocol.deadline_of(base_task) == ("date", "2026-11-25")
    assert [protocol.deadline_of(v) for v in variants.values()] == [
        ("date", "2026-11-24"), ("none", None), ("unknown", None), ("unknown", None)]
    from ruby.collectors import todoist
    assert todoist.parse_deadline is protocol.deadline_of                 # one normalisation: collector == executor


def _legacy_fingerprint(task):   # the pre-r1 formula (no deadline), as a stale or older Ruby would have sent it
    import hashlib
    value = {"content": task.get("content"), "description": task.get("description"),
             "priority": task.get("priority"), "updated_at": task.get("updated_at"),
             "due": protocol._norm_due(task.get("due"))}
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


@pytest.mark.parametrize("deadline", [None, {"date": "2026-11-25", "lang": "en"}])
def test_legacy_request_without_deadline_binding_is_refused_without_writes(tmp_path, deadline):
    from s17_helpers import grant_for, hands_env, process, source
    task = _api_task(deadline=deadline)
    tasks = {"7001": task}
    doc = protocol.build_request("todoist.reschedule",
                                 [{"id": "7001", "seen": _legacy_fingerprint(task), "due_date": "2026-11-24"}],
                                 request_id="rs-legacy-0001", why_ref="reschedule:legacy", origin_lane="personal",
                                 level="ask", now=NOW, evidence_sources=["todoist"])
    data, _control = hands_env(tmp_path, "http://127.0.0.1:9/")
    grant_for(data, doc, now=NOW, src=source("952"))
    adapter = _CountingAdapter(tasks)
    resp = process(data, doc, now=NOW + timedelta(minutes=1), factory=lambda c: adapter)
    assert adapter.writes == [] and (resp["status"], resp["code"]) == ("refused", "drift")


def test_executor_refuses_a_request_that_would_cross_the_fresh_deadline(tmp_path):
    """Defence in depth for requests not built by ``ruby.reschedule``: a matching fingerprint is not enough."""
    from s17_helpers import grant_for, hands_env, process, source
    task = _api_task(deadline={"date": "2026-11-25", "lang": "en"})
    tasks = {"7001": task}
    doc = protocol.build_request("todoist.reschedule",
                                 [{"id": "7001", "seen": protocol.fingerprint(task), "due_date": "2026-11-26"}],
                                 request_id="rs-crossing-001", why_ref="reschedule:cross", origin_lane="personal",
                                 level="ask", now=NOW, evidence_sources=["todoist"])
    data, _control = hands_env(tmp_path, "http://127.0.0.1:9/")
    grant_for(data, doc, now=NOW, src=source("953"))
    adapter = _CountingAdapter(tasks)
    resp = process(data, doc, now=NOW + timedelta(minutes=1), factory=lambda c: adapter)
    assert adapter.writes == [] and (resp["status"], resp["code"]) == ("refused", "past_deadline")


@pytest.mark.parametrize("deadline", [None, {"date": "2026-11-25", "lang": "en"}], ids=["no_deadline", "deadline"])
def test_fresh_exact_date_reschedule_end_to_end(tmp_path, deadline):
    from s17_helpers import process
    tasks, o, doc, data, run_at = _consented(tmp_path, deadline)
    adapter = _CountingAdapter(tasks)
    resp = process(data, doc, now=run_at, factory=lambda c: adapter)
    assert adapter.writes == [("7001", {"due_date": "2026-11-24"})]
    assert resp["status"] == "executed" and resp["code"] == "ok"
    ok2, after = _collect(tasks, run_at + timedelta(minutes=1))
    assert after["todoist:7001"]["due"] == "2026-11-24"
    assert rs.verify(o, request=doc, response=resp, readback=after["todoist:7001"], readback_ok=ok2) == \
        rs.Verdict("verified", "ok")


def test_deadline_changed_inside_the_read_to_write_window_is_rolled_back_and_failed(tmp_path):
    """Todoist has no conditional update: an edit landing between the executor's fresh read and its POST cannot be
    prevented. The response (read-back) must reveal it; the executor restores the prior date and says failed."""
    from s17_helpers import process
    tasks, o, doc, data, run_at = _consented(tmp_path, {"date": "2026-11-25", "lang": "en"})
    adapter = _CountingAdapter(tasks, deadline_on_write={"date": "2026-11-23", "lang": "en"})
    resp = process(data, doc, now=run_at, factory=lambda c: adapter)
    assert [b for _, b in adapter.writes] == [{"due_date": "2026-11-24"}, {"due_date": "2026-11-20"}]   # write, undo
    assert (resp["status"], resp["code"]) == ("failed", "deadline_changed")
    assert tasks["7001"]["due"]["date"] == "2026-11-20"
    ok2, after = _collect(tasks, run_at)
    assert rs.verify(o, request=doc, response=resp, readback=after["todoist:7001"], readback_ok=ok2).status == "failed"


def test_fake_readback_mismatch_is_failed(tmp_path):
    from s17_helpers import process
    tasks, o, doc, data, run_at = _consented(tmp_path, None)
    adapter = _CountingAdapter(tasks, lie="2026-11-21")
    resp = process(data, doc, now=run_at, factory=lambda c: adapter)
    # the provider lies on every write, so the rollback cannot be confirmed either: failed / partial_restored
    assert (resp["status"], resp["code"]) == ("failed", "partial_restored")
    ok2, after = _collect(tasks, run_at)
    assert rs.verify(o, request=doc, response=resp, readback=after["todoist:7001"], readback_ok=ok2).status == "failed"
    # an executed claim whose read-back disagrees is still never "verified"
    executed = _resp(doc)
    assert rs.verify(o, request=doc, response=executed, readback=dict(after["todoist:7001"], due="2026-11-27")) == \
        rs.Verdict("failed", "readback_mismatch")
