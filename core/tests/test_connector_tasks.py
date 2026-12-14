"""Todoist via the hosted Hermes connector (``connectors__todoist_mcp__FIND_TASKS``): filter, window, due, priority,
explicit connector lane, bounded pagination, fail-closed parsing, sanitized errors, and refs no write path accepts.

Offline and synthetic: ``read`` is an injected fake; no provider, account or credential is ever touched.
"""
from __future__ import annotations

import copy
import json
from datetime import date

import pytest

from collector_helpers import NOW
from ruby import actions, handling, planning_firewall, reschedule
from ruby.collectors import base, connector_tasks, todoist
from ruby.dayplan import calq

TOOL = "connectors__todoist_mcp__FIND_TASKS"
ACCOUNT = "synthetic-account-label"
CFG = {"provider": "hermes", "account": ACCOUNT, "connector_lane": "personal", "timeout_s": 20, "horizon_h": 48}
SECRET = "SYNTHETIC-PRIVATE-DESCRIPTION-7731"


def task(tid, content, due_date, **extra):
    t = {"id": tid, "content": content, "description": f"{SECRET} see https://web.example/x", "dueDate": due_date,
         "recurring": False, "deadlineDate": None, "priority": 1, "projectId": "proj-private-9",
         "sectionId": None, "parentId": None, "labels": ["private-label"], "duration": None,
         "responsibleUid": "uid-private-1", "assignedByUid": None, "checked": False}
    t.update(extra)
    return t


TASKS = [
    task("t1", "Buy printer paper", "2026-11-21", priority=1),                          # overdue, date only
    task("t2", "Send invoice", "2026-11-23T15:00:00Z", priority=4),                     # today, timed (UTC)
    task("t3", "Water plants", "2026-11-25", priority="p2", recurring="every wed"),     # last day of window
    task("t4", "Review audit checklist", "2026-11-24T09:00:00", priority="p3",          # floating local time
         deadlineDate="2026-11-30"),
    task("t5", "Too far out", "2026-11-27"),                                            # outside 48 h
    task("t6", "Already done", "2026-11-23", checked=True),                             # completed
    task("t7", "Someday", None),                                                        # undated
]


class FakeRead:
    """``read(tool, arguments, *, account, timeout) -> dict``; answers by call order; records every call."""

    def __init__(self, pages):
        self.pages = list(pages)
        self.calls: list[dict] = []

    def __call__(self, tool, arguments, *, account, timeout):
        self.calls.append({"tool": tool, "arguments": copy.deepcopy(arguments), "account": account,
                           "timeout": timeout})
        if not self.pages:
            raise AssertionError("unexpected extra read")
        ans = self.pages.pop(0)
        if isinstance(ans, BaseException):
            raise ans
        return copy.deepcopy(ans)


def page(tasks, cursor=None, has_more=None):
    doc = {"tasks": tasks, "nextCursor": cursor, "totalCount": len(tasks)}
    if has_more is not None:
        doc["hasMore"] = has_more
    return doc


def run(pages=None, cfg=CFG):
    read = FakeRead(pages if pages is not None else [page(TASKS)])
    return connector_tasks.collect(cfg, NOW, read=read), read


def recs(res):
    return {r["title"]: r for r in res.records}


# ---------------------------------------------------------------- semantics

def test_window_due_and_overdue_match_the_rest_collector():
    res, _ = run()
    r = recs(res)
    assert set(r) == {"Buy printer paper", "Send invoice", "Water plants", "Review audit checklist"}
    assert res.coverage == {"source": "todoist", "ok": True, "error": None, "n": 4}
    assert r["Buy printer paper"]["overdue"] is True and r["Buy printer paper"]["due"] == "2026-11-21"
    assert r["Buy printer paper"]["due_has_time"] is False
    assert r["Send invoice"]["due"] == "2026-11-23T10:00:00-05:00" and r["Send invoice"]["due_has_time"] is True
    assert r["Send invoice"]["overdue"] is False
    assert r["Review audit checklist"]["due"] == "2026-11-24T09:00:00-05:00"
    assert [x["title"] for x in res.records] == ["Buy printer paper", "Send invoice", "Review audit checklist",
                                                 "Water plants"]          # sorted by due, then ref
    for t in TASKS[:4]:                                                   # same window decision as todoist.in_window
        value, has_time = todoist.parse_due({"date": t["dueDate"]})
        assert todoist.in_window(value, has_time, NOW, 48)[0] is True


def test_priority_api_scale_and_label_scale_and_invalid():
    r = recs(run()[0])
    assert r["Buy printer paper"]["priority"] == "p4" and r["Send invoice"]["priority"] == "p1"
    assert r["Water plants"]["priority"] == "p2" and r["Review audit checklist"]["priority"] == "p3"
    odd = [task("a", "Odd int", "2026-11-23", priority=9), task("b", "Odd str", "2026-11-23", priority="urgent"),
           task("c", "Bool", "2026-11-23", priority=True)]
    assert {x["priority"] for x in run([page(odd)])[0].records} == {None}


def test_recurring_and_deadline_semantics():
    r = recs(run()[0])
    assert r["Water plants"]["recurring"] is True and r["Buy printer paper"]["recurring"] is False
    assert (r["Review audit checklist"]["deadline_state"], r["Review audit checklist"]["deadline"]) == \
        ("date", "2026-11-30")
    assert (r["Buy printer paper"]["deadline_state"], r["Buy printer paper"]["deadline"]) == ("none", None)
    missing = task("m", "No deadline key", "2026-11-23")
    del missing["deadlineDate"]
    weird = [missing, task("w", "Weird deadline", "2026-11-23", deadlineDate="soon"),
             task("x", "Timed deadline", "2026-11-23", deadlineDate="2026-11-30T10:00:00")]
    assert {(x["deadline_state"], x["deadline"]) for x in run([page(weird)])[0].records} == {("unknown", None)}


def test_raw_api_due_object_is_also_understood():
    t = task("r1", "Raw due shape", None, due={"date": "2026-11-24", "is_recurring": True, "string": "every tue"})
    del t["dueDate"]
    rec = run([page([t])])[0].records[0]
    assert rec["due"] == "2026-11-24" and rec["recurring"] is True


def test_connector_lane_is_the_explicit_lane_for_every_record():
    res, _ = run(cfg={**CFG, "connector_lane": "business", "projects": {"x": "work"}, "unmapped_lane": "work"})
    assert {x["lane"] for x in res.records} == {"business"}


def test_work_lane_keeps_title_and_due_only():
    res, _ = run(cfg={**CFG, "connector_lane": "work"})
    keys = {"lane", "source", "ref", "fetched_at", "title", "due", "due_has_time", "overdue", "evidence_sources"}
    assert res.records and all(set(x) == keys for x in res.records)


def test_longer_window_widens_the_server_filter_and_limit_caps_records():
    res, read = run(cfg={**CFG, "horizon_h": 168, "limit": 2})
    assert read.calls[0]["arguments"]["filter"] == todoist.query_for(NOW, 168) == "overdue | today | next 8 days"
    assert len(res.records) == 2 and res.coverage["n"] == 2
    assert {x["title"] for x in res.records} == {"Buy printer paper", "Send invoice"}


# ---------------------------------------------------------------- request shape / pagination

def test_request_uses_the_allowed_tool_filter_account_and_bounded_timeout():
    _, read = run()
    (call,) = read.calls
    assert call["tool"] == TOOL
    assert call["arguments"] == {"filter": todoist.QUERY, "limit": connector_tasks.PAGE_LIMIT,
                                 "responsibleUserFiltering": "all"}
    assert call["account"] == ACCOUNT and ACCOUNT not in json.dumps(call["arguments"])
    assert 0 < call["timeout"] <= CFG["timeout_s"]


def test_pagination_follows_the_cursor():
    pages = [page(TASKS[:2], cursor="c-1", has_more=True), page(TASKS[2:], cursor=None, has_more=False)]
    res, read = run(pages)
    assert [c["arguments"].get("cursor") for c in read.calls] == [None, "c-1"]
    assert read.calls[1]["arguments"]["filter"] == todoist.QUERY
    assert res.coverage["ok"] is True and res.coverage["n"] == 4


def test_still_paging_after_max_pages_is_rejected_as_partial():
    pages = [page([task(f"p{i}", f"Task {i}", "2026-11-23")], cursor=f"c-{i}", has_more=True)
             for i in range(connector_tasks.MAX_PAGES)]
    res, read = run(pages)
    assert len(read.calls) == connector_tasks.MAX_PAGES
    assert res == base.Result([], {"source": "todoist", "ok": False, "error": todoist.INCOMPLETE, "n": 0})


@pytest.mark.parametrize("doc", [
    page(TASKS, cursor=None, has_more=True),                                 # says more, gives no cursor
    {**page(TASKS), "hasMore": "yes"},                                       # bad hasMore
])
def test_partial_page_is_rejected(doc):
    res, _ = run([doc])
    assert res.records == [] and res.coverage["ok"] is False and res.coverage["error"] in (todoist.INCOMPLETE,
                                                                                            "bad_result")


def test_repeated_cursor_is_rejected():
    res, read = run([page(TASKS[:1], cursor="same"), page(TASKS[1:2], cursor="same")])
    assert res.records == [] and res.coverage == {"source": "todoist", "ok": False, "error": "bad_result", "n": 0}
    assert len(read.calls) == 2


# ---------------------------------------------------------------- malformed provider data

def _bad_task(**over):
    t = task("ok1", "Fine", "2026-11-23")
    t.update(over)
    return t


def _without(key):
    t = task("ok1", "Fine", "2026-11-23")
    del t[key]
    return t


@pytest.mark.parametrize("doc", [
    None, [], "text", {"tasks": None}, {"tasks": "x"}, {"results": []}, {"tasks": [], "nextCursor": 5},
    {"tasks": [], "nextCursor": ""},
    page([None]), page(["t1"]), page([_without("id")]), page([_bad_task(id="bad id!")]),
    page([_bad_task(id="")]), page([_bad_task(id="x" * 41)]), page([_bad_task(id=True)]),
    page([_without("content")]), page([_bad_task(content=None)]), page([_bad_task(content=["x"])]),
    page([_bad_task(dueDate="not-a-date")]), page([_bad_task(dueDate=20261123)]),
    page([_bad_task(due="2026-11-23")]), page([_bad_task(checked="no")]), page([_bad_task(recurring=3)]),
    page([task("ok1", "Fine", "2026-11-23"), task("ok1", "Dup", "2026-11-23")]),
    page([task(f"n{i}", "Many", "2026-11-23") for i in range(connector_tasks.PAGE_LIMIT + 1)]),
])
def test_malformed_response_fails_closed_with_no_records(doc):
    res, _ = run([doc])
    assert res.records == []
    assert res.coverage == {"source": "todoist", "ok": False, "error": "bad_result", "n": 0}


def test_one_bad_task_rejects_the_whole_answer():
    res, _ = run([page(TASKS + [_bad_task(dueDate="2026-13-45")])])
    assert res.records == [] and res.coverage["error"] == "bad_result"


def test_integer_ids_are_accepted_as_text():
    res, _ = run([page([task(12345, "Int id", "2026-11-23")])])
    assert res.records[0]["ref"] == "todoist_mcp:12345"


# ---------------------------------------------------------------- config / gates

@pytest.mark.parametrize("over, code", [
    ({"provider": "todoist"}, "bad_provider"), ({"provider": None}, "bad_provider"),
    ({"account": ""}, "bad_account"), ({"account": "   "}, "bad_account"), ({"account": 7}, "bad_account"),
    ({"account": None}, "bad_account"),
    ({"connector_lane": "ignore"}, "bad_lane"), ({"connector_lane": "Personal"}, "bad_lane"),
    ({"connector_lane": None}, "bad_lane"),
    ({"timeout_s": 0}, "bad_timeout"), ({"timeout_s": -1}, "bad_timeout"), ({"timeout_s": True}, "bad_timeout"),
    ({"timeout_s": "5"}, "bad_timeout"), ({"timeout_s": float("nan")}, "bad_timeout"),
    ({"timeout_s": float("inf")}, "bad_timeout"),
    ({"horizon_h": 0}, "bad_config"), ({"horizon_h": "48"}, "bad_config"), ({"limit": -1}, "bad_config"),
    ({"limit": True}, "bad_config"),
])
def test_bad_config_never_reads(over, code):
    res, read = run(cfg={**CFG, **over})
    assert read.calls == [] and res.coverage == {"source": "todoist", "ok": False, "error": code, "n": 0}


@pytest.mark.parametrize("key", ["provider", "account", "connector_lane", "timeout_s"])
def test_missing_required_key_never_reads(key):
    cfg = {k: v for k, v in CFG.items() if k != key}
    res, read = run(cfg=cfg)
    assert read.calls == [] and res.coverage["ok"] is False


def test_unadmitted_firewall_stamp_never_reads():
    res, read = run(cfg={**CFG, planning_firewall.KEY: {"forged": True}})
    assert read.calls == [] and res.coverage["error"] == "firewall_refused"


def test_non_dict_config_fails_closed():
    res, read = run(cfg=None)
    assert read.calls == [] and res.coverage["ok"] is False


# ---------------------------------------------------------------- errors / timeout / privacy

@pytest.mark.parametrize("exc, code", [
    (base.CollectorError("connector_unavailable"), "connector_unavailable"),
    (base.CollectorError("http_503"), "http_503"),
    (base.CollectorError(f"{SECRET} me@private.example"), "read_failed"),
    (base.CollectorError("Bad Code With Spaces"), "read_failed"),
    (base.CollectorError(None), "read_failed"),
    (RuntimeError(f"token={SECRET}"), "RuntimeError"),
    (TimeoutError(f"{ACCOUNT} timed out"), "TimeoutError"),
])
def test_read_failures_are_sanitized(exc, code):
    res, _ = run([exc])
    assert res.records == [] and res.coverage == {"source": "todoist", "ok": False, "error": code, "n": 0}
    assert SECRET not in json.dumps(res.coverage) and ACCOUNT not in json.dumps(res.coverage)


def test_failure_on_a_later_page_drops_earlier_records():
    res, _ = run([page(TASKS[:2], cursor="c-1"), base.CollectorError("http_502")])
    assert res.records == [] and res.coverage["error"] == "http_502"


def test_timeout_budget_shrinks_and_expiry_fails_closed(monkeypatch):
    ticks = iter([100.0, 100.0, 108.0, 125.0])
    monkeypatch.setattr(connector_tasks, "_clock", lambda: next(ticks))
    pages = [page(TASKS[:1], cursor="c-1"), page(TASKS[1:2], cursor="c-2"), page(TASKS[2:])]
    res, read = run(pages)
    assert [c["timeout"] for c in read.calls] == [20.0, 12.0]
    assert res.records == [] and res.coverage == {"source": "todoist", "ok": False, "error": "timeout", "n": 0}


def test_no_private_provider_fields_or_account_reach_records_or_coverage():
    res, _ = run()
    blob = json.dumps({"r": res.records, "c": res.coverage})
    for needle in (SECRET, "proj-private-9", "private-label", "uid-private-1", ACCOUNT, "description", "labels",
                   "projectId"):
        assert needle not in blob
    assert all(x["project"] is None for x in res.records)
    assert recs(res)["Send invoice"]["evidence_sources"] == ["todoist", "web"]


def test_missing_description_marks_provenance_unknown():
    t = task("u1", "No description", "2026-11-23")
    del t["description"]
    assert run([page([t])])[0].records[0]["evidence_sources"] == ["todoist", "unknown"]


# ---------------------------------------------------------------- write fences

def test_refs_are_namespaced_and_carry_no_write_fingerprint():
    res, _ = run()
    for r in res.records:
        assert r["source"] == "todoist" and r["ref"].startswith(connector_tasks.REF_PREFIX)
        assert not r["ref"].startswith("todoist:") and "todoist:" not in r["ref"]
        assert "fp" not in r
        assert handling.REF_RE.match(r["ref"])                            # still a well-formed Ruby ref
        assert reschedule.TODOIST_REF_RE.fullmatch(r["ref"]) is None
        assert reschedule.TODOIST_REF_RE.search(r["ref"]) is None
        assert calq.TITLE_REF_RE.fullmatch(r["ref"]) is None


@pytest.mark.parametrize("action_type, value", [("todoist.reschedule", "2026-11-24"), ("todoist.set_priority", "p1")])
def test_direct_api_actions_refuse_connector_tasks(action_type, value):
    rec = recs(run()[0])["Buy printer paper"]
    value_key = actions.SPECS[action_type]["value"]
    pa = {"action_type": action_type, "params": {"tasks": [{"ref": rec["ref"], value_key: value}]}}
    checked = actions.check(pa, refs={rec["ref"]: rec}, item=rec, today=date(2026, 11, 23))
    assert checked.ok is False and checked.code == "params:not_a_task"
    forged = {**rec, "fp": "0" * 16}                                     # even with a forged fingerprint
    checked = actions.check(pa, refs={rec["ref"]: forged}, item=forged, today=date(2026, 11, 23))
    assert checked.ok is False and checked.code == "params:not_a_task"


def test_reschedule_proposals_refuse_connector_tasks():
    rec = recs(run()[0])["Buy printer paper"]
    refusal = reschedule._task_pre(rec, reschedule.KIND_DATE)
    assert isinstance(refusal, reschedule.Refusal) and refusal.code == "malformed:ref"
