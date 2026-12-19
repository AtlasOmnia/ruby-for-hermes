"""Google Calendar collector (hosted ``EVENTS_LIST`` via an injected ``read``): synthetic offline data only."""
from __future__ import annotations

import copy
import json

import pytest

from collector_helpers import NOW
from conftest import et
from ruby import planning_firewall as fw
from ruby.collectors import base, calendar, google_calendar as gc

TOOL = "connectors__googlecalendar__EVENTS_LIST"
CFG = {"lanes": {}, "accounts": {}, "unmapped_lane": "work", "horizon_h": 24, "limit": 300,
       "provider": "hermes", "account": "acct-example", "connector_lane": "personal", "timeout_s": 30}
SECRET = "Therapy session CONFIDENTIAL-MARKER"


def ev(eid, start, end, **extra):
    return {"id": eid, "status": "confirmed", "summary": f"Title {eid}", "start": start, "end": end, **extra}


def dt(s):
    return {"dateTime": s}


def day(s):
    return {"date": s}


def page(items, token=None, **extra):
    doc = {"kind": "calendar#events", "items": items, **extra}
    if token:
        doc["nextPageToken"] = token
    return doc


ITEMS = [
    ev("ev-a", dt("2026-11-23T10:00:00-05:00"), dt("2026-11-23T11:00:00-05:00"), location="100 Example Way",
       description="desc body DESC-MARKER", attendees=[{"email": "guest@example.invalid"}],
       organizer={"email": "org@example.invalid"}),
    # timed event expressed in UTC and in another zone -> normalized to local ET
    ev("ev-utc", dt("2026-11-23T20:00:00Z"), dt("2026-11-23T21:00:00Z")),
    ev("ev-la", dt("2026-11-23T09:00:00-08:00"), dt("2026-11-23T09:30:00-08:00"), location="https://meet.google.com/x"),
    ev("ev-day", day("2026-11-23"), day("2026-11-24")),
    ev("ev-free", dt("2026-11-23T13:00:00-05:00"), dt("2026-11-23T14:00:00-05:00"), transparency="transparent"),
    ev("series_20261123T170000Z", dt("2026-11-23T12:00:00-05:00"), dt("2026-11-23T12:30:00-05:00"),
       recurringEventId="series", originalStartTime=dt("2026-11-23T17:00:00Z")),
    {"id": "ev-cancel", "status": "cancelled"},
    ev("ev-priv", dt("2026-11-23T16:00:00-05:00"), dt("2026-11-23T17:00:00-05:00"), visibility="private",
       summary=SECRET, location="Clinic Placeholder"),
    ev("ev-conf", dt("2026-11-23T18:00:00-05:00"), dt("2026-11-23T19:00:00-05:00"), visibility="confidential",
       summary=SECRET),
]


class FakeRead:
    """``read(tool, arguments, *, account, timeout) -> dict``; answers in order, records every call."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[dict] = []

    def __call__(self, tool, arguments, *, account, timeout):
        self.calls.append({"tool": tool, "arguments": copy.deepcopy(arguments), "account": account, "timeout": timeout})
        ans = self.answers.pop(0) if self.answers else page([])
        if isinstance(ans, BaseException):
            raise ans
        return copy.deepcopy(ans)


def run(*answers, cfg=None, **kw):
    read = FakeRead(*(answers or (page(ITEMS),)))
    return gc.collect(dict(CFG if cfg is None else cfg), NOW, read=read, **kw), read


def by_id(res):
    return {r["event_id"]: r for r in res.records}


def test_request_is_primary_window_expanded_bounded_and_minimal():
    res, read = run()
    assert res.coverage == {"source": "calendar", "ok": True, "error": None, "n": 8}
    [call] = read.calls
    assert call["tool"] == TOOL and call["account"] == "acct-example" and 0 < call["timeout"] <= 30
    args = call["arguments"]
    start, end = calendar.window(NOW, 24)
    assert args["calendarId"] == "primary" and args["timeMin"] == start == "2026-11-23T00:00:00-05:00"
    assert args["timeMax"] == end == "2026-11-24T09:00:00-05:00"
    assert args["singleEvents"] is True and args["orderBy"] == "startTime" and args["showDeleted"] is False
    assert args["timeZone"] == "America/New_York" and 1 <= args["maxResults"] <= 2500
    assert "description" not in args["fields"] and "email" not in args["fields"]
    assert args["fields"].count("attendees") == 1 and "attendees(self,responseStatus)" in args["fields"]
    assert "organizer" not in args["fields"] and "nextPageToken" in args["fields"]
    assert not ({"pageToken", "syncToken", "query", "q"} & set(args))


def test_record_shape_matches_existing_calendar_collector():
    ev_ = by_id(run()[0])
    keys = {"lane", "source", "ref", "fetched_at", "event_id", "occurrence", "title", "start", "end", "all_day", "busy",
            "location", "virtual", "calendar", "recurring"}
    for r in ev_.values():
        assert r["confirmed"] is True  # fixtures explicitly carry provider confirmation
        assert set(r) == keys | {"confirmed"} and r["source"] == "calendar" and r["lane"] == "personal"
        assert r["ref"] == calendar.event_ref(r["event_id"], r["occurrence"])
        assert r["fetched_at"] == "2026-11-23T14:00:00+00:00" and r["calendar"] == "primary"
    a = ev_["ev-a"]
    assert (a["title"], a["start"], a["end"], a["location"], a["busy"], a["virtual"]) == (
        "Title ev-a", "2026-11-23T10:00:00-05:00", "2026-11-23T11:00:00-05:00", "100 Example Way", True, False)
    assert ev_["ev-la"]["virtual"] is True
    starts = [r["start"] for r in run()[0].records]
    assert starts == sorted(starts)


def test_work_connector_lane_keeps_only_work_fields():
    res, _ = run(cfg={**CFG, "connector_lane": "work"})
    for r in res.records:
        assert r["lane"] == "work" and "calendar" not in r and "recurring" not in r


def test_timezones_are_normalized_to_local_time():
    ev_ = by_id(run()[0])
    assert ev_["ev-utc"]["start"] == "2026-11-23T15:00:00-05:00" and ev_["ev-utc"]["end"] == "2026-11-23T16:00:00-05:00"
    assert ev_["ev-la"]["start"] == "2026-11-23T12:00:00-05:00"
    across_dst = ev("ev-dst", dt("2026-11-01T01:30:00-04:00"), dt("2026-11-01T01:30:00-05:00"))
    res, _ = gc.collect(dict(CFG), et(2026, 10, 31, 12), read=FakeRead(page([across_dst]))), None
    r = res.records[0]
    assert r["start"] == "2026-11-01T01:30:00-04:00" and r["end"] == "2026-11-01T01:30:00-05:00"


def test_all_day_is_local_midnight_marker_not_busy():
    d = by_id(run()[0])["ev-day"]
    assert d["all_day"] is True and d["busy"] is False
    assert d["start"] == "2026-11-23T00:00:00-05:00" and d["end"] == "2026-11-24T00:00:00-05:00"
    assert d["occurrence"] == d["start"]


def test_transparent_event_is_not_busy():
    ev_ = by_id(run()[0])
    assert ev_["ev-free"]["busy"] is False and ev_["ev-free"]["all_day"] is False and ev_["ev-a"]["busy"] is True


def test_recurring_instance_flagged_with_original_occurrence():
    r = by_id(run()[0])["series_20261123T170000Z"]
    assert r["recurring"] is True and r["occurrence"] == "2026-11-23T12:00:00-05:00"
    assert by_id(run()[0])["ev-a"]["recurring"] is False


def test_cancelled_events_are_dropped():
    assert "ev-cancel" not in by_id(run()[0])


def test_private_and_confidential_events_keep_time_only():
    res, _ = run()
    ev_ = by_id(res)
    for eid in ("ev-priv", "ev-conf"):
        r = ev_[eid]
        assert r["title"] is None and r["location"] is None and r["virtual"] is False and r["busy"] is True
        assert r["start"] and r["end"]
    blob = json.dumps(res.records)
    assert "CONFIDENTIAL-MARKER" not in blob and "Clinic Placeholder" not in blob


def test_descriptions_attendees_and_organizers_never_retained():
    blob = json.dumps(run()[0].records)
    assert "DESC-MARKER" not in blob and "guest@example.invalid" not in blob and "org@example.invalid" not in blob


def test_pagination_follows_tokens_with_same_arguments():
    res, read = run(page(ITEMS[:3], token="tok-1"), page(ITEMS[3:], token="tok-2"), page([]))
    assert res.coverage["ok"] is True and res.coverage["n"] == 8 and len(read.calls) == 3
    first, second, third = (c["arguments"] for c in read.calls)
    assert "pageToken" not in first and second["pageToken"] == "tok-1" and third["pageToken"] == "tok-2"
    assert {k: v for k, v in second.items() if k != "pageToken"} == first
    assert all(c["tool"] == TOOL and c["account"] == "acct-example" for c in read.calls)


def test_pagination_is_bounded_and_partial_skips():
    pages = [page([ev(f"e{i}", dt("2026-11-23T10:00:00-05:00"), dt("2026-11-23T10:30:00-05:00"))], token=f"t{i}")
             for i in range(gc.MAX_PAGES + 3)]
    res, read = run(*pages)
    assert len(read.calls) == gc.MAX_PAGES
    assert res.records == [] and res.coverage == {"source": "calendar", "ok": False, "error": "truncated", "n": 0}


def test_more_events_than_limit_is_partial():
    res, _ = run(cfg={**CFG, "limit": 3})
    assert res.records == [] and res.coverage["error"] == "truncated"


def test_repeated_page_token_is_rejected():
    res, _ = run(page(ITEMS[:1], token="same"), page(ITEMS[1:2], token="same"))
    assert res.records == [] and res.coverage["error"] == "bad_result"


@pytest.mark.parametrize("doc", [
    {}, {"items": "nope"}, {"items": [1]}, [], None, "text",
    page([{"status": "confirmed", "start": dt("2026-11-23T10:00:00-05:00"), "end": dt("2026-11-23T11:00:00-05:00")}]),
    page([ev("x", dt("2026-11-23T10:00:00"), dt("2026-11-23T11:00:00"))]),          # naive time
    page([ev("x", dt("not-a-time"), dt("2026-11-23T11:00:00-05:00"))]),
    page([ev("x", {}, dt("2026-11-23T11:00:00-05:00"))]),
    page([ev("x", day("2026-11-23"), dt("2026-11-23T11:00:00-05:00"))]),             # mixed all-day / timed
    page([ev("x", dt("2026-11-23T11:00:00-05:00"), dt("2026-11-23T10:00:00-05:00"))]),  # end before start
    page([], nextPageToken=""), page([], token=7),
])
def test_malformed_response_is_rejected_whole(doc):
    res, _ = run(doc)
    assert res.records == [] and res.coverage == {"source": "calendar", "ok": False, "error": "bad_result", "n": 0}


def test_malformed_later_page_discards_earlier_pages():
    res, _ = run(page(ITEMS[:3], token="t1"), {"items": "broken"})
    assert res.records == [] and res.coverage["error"] == "bad_result"


@pytest.mark.parametrize("bad", [
    {"provider": "composio"}, {"provider": None}, {"account": ""}, {"account": "   "}, {"account": None},
    {"connector_lane": "ignore"}, {"connector_lane": "home"}, {"connector_lane": None}, {"timeout_s": 0},
    {"timeout_s": -1}, {"timeout_s": True}, {"timeout_s": "30"}, {"limit": 0}, {"limit": True}, {"horizon_h": 0},
])
def test_bad_config_fails_closed_without_reading(bad):
    cfg = {**CFG, **bad}
    res, read = run(cfg=cfg)
    assert read.calls == [] and res.records == []
    assert res.coverage == {"source": "calendar", "ok": False, "error": "bad_config", "n": 0}


def test_missing_required_keys_fail_closed():
    for key in ("provider", "account", "connector_lane", "timeout_s"):
        cfg = {k: v for k, v in CFG.items() if k != key}
        res, read = run(cfg=cfg)
        assert read.calls == [] and res.coverage["error"] == "bad_config"


def test_firewall_refusal_before_any_read():
    forged = {**CFG, fw.KEY: {"admitted": True, "provenance": "production"}}
    res, read = run(cfg=forged)
    assert read.calls == [] and res.coverage["error"] == "firewall_refused"


def test_read_errors_become_sanitized_coverage():
    res, _ = run(base.CollectorError("revoked"))
    assert res.coverage == {"source": "calendar", "ok": False, "error": "revoked", "n": 0}
    res, _ = run(base.CollectorError("Bearer abc123 secret@example.invalid leaked"))
    assert res.coverage["error"] == "read_failed"
    res, _ = run(RuntimeError(f"provider said {SECRET}"))
    assert res.coverage["error"] == "RuntimeError" and "MARKER" not in json.dumps(res.coverage)
    res, _ = run(page(ITEMS[:1], token="t1"), TimeoutError("slow"))
    assert res.records == [] and res.coverage["error"] == "TimeoutError"


def test_remaining_timeout_shrinks_and_deadline_fails_closed():
    t = [100.0]

    def clock():
        return t[0]

    class SlowRead(FakeRead):
        def __call__(self, tool, arguments, *, account, timeout):
            out = super().__call__(tool, arguments, account=account, timeout=timeout)
            t[0] += 12.0
            return out

    read = SlowRead(page(ITEMS[:1], token="a"), page(ITEMS[1:2], token="b"), page(ITEMS[2:3], token="c"), page([]))
    res = gc.collect(dict(CFG), NOW, read=read, clock=clock)
    assert [c["timeout"] for c in read.calls] == [30.0, 18.0, 6.0]
    assert res.records == [] and res.coverage == {"source": "calendar", "ok": False, "error": "timeout", "n": 0}


def test_only_events_list_is_called_no_travel_or_other_tools():
    _, read = run(page(ITEMS[:2], token="t"), page(ITEMS[2:]))
    assert {c["tool"] for c in read.calls} == {TOOL}
    assert TOOL == gc.TOOL


def test_bounded_text_and_stable_unique_refs():
    long = ev("ev-long", dt("2026-11-23T10:00:00-05:00"), dt("2026-11-23T11:00:00-05:00"), summary="x" * 5000,
              location="y" * 5000)
    r = gc.collect(dict(CFG), NOW, read=FakeRead(page([long]))).records[0]
    assert len(r["title"]) <= base.MAX_TEXT and len(r["location"]) <= base.MAX_TEXT
    a = [x["ref"] for x in run()[0].records]
    assert a == [x["ref"] for x in run()[0].records] and len(set(a)) == len(a)


def test_empty_calendar_is_ok_with_zero_records():
    res, _ = run(page([]))
    assert res.records == [] and res.coverage == {"source": "calendar", "ok": True, "error": None, "n": 0}
    res, _ = run({"kind": "calendar#events"})        # partial-response selectors omit an empty items array
    assert res.coverage["ok"] is True and res.coverage["n"] == 0