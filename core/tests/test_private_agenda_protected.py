"""Private agenda counts (``private_agenda.reduce``): synthetic offline fake dispatch only, nothing live."""
from __future__ import annotations

import copy
import inspect
import json
from datetime import datetime, timedelta, timezone

import pytest

from conftest import et
from ruby import planning_firewall as fw
from ruby.collectors import base
from ruby.collectors import private_agenda as pa

TOOL = "connectors__googlecalendar__EVENTS_LIST"
NOW = et(2026, 11, 23, 9, 0)  # Monday 09:00 ET
SECTION = {"provider": "hermes", "account": "acct-example", "connector_lane": "personal", "timeout_s": 30,
           "horizon_h": 24, "limit": 300}
MARKER = "Therapy CONFIDENTIAL-MARKER"


def dt(s):
    return {"dateTime": s}


def day(s):
    return {"date": s}


def ev(eid, start, end, **extra):
    return {"id": eid, "status": "confirmed", "start": start, "end": end, **extra}


def at(hh, mm=0, d=23):
    return dt(f"2026-11-{d:02d}T{hh:02d}:{mm:02d}:00-05:00")


def page(items, cursor=None, **extra):
    doc = {"kind": "calendar#events", "items": items, **extra}
    if cursor:
        doc["nextPageToken"] = cursor
    return doc


class FakeRead:
    """``read(tool, arguments, *, account, timeout) -> dict``: answers in order, records every call."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[dict] = []

    def __call__(self, tool, arguments, *, account, timeout):
        self.calls.append({"tool": tool, "arguments": copy.deepcopy(arguments), "account": account, "timeout": timeout})
        ans = self.answers.pop(0) if self.answers else page([])
        if isinstance(ans, BaseException):
            raise ans
        return copy.deepcopy(ans)


def run(*answers, section=None, now=NOW):
    read = FakeRead(*answers)
    return pa.reduce(dict(SECTION if section is None else section), now, read=read), read


def fails(code, *answers, section=None, now=NOW):
    read = FakeRead(*answers)
    with pytest.raises(base.CollectorError) as info:
        pa.reduce(dict(SECTION if section is None else section), now, read=read)
    assert info.value.code == code
    assert info.value.__cause__ is None and info.value.__context__ is None
    return read


# ---------------------------------------------------------------- request shape

def test_request_is_primary_expanded_windowed_and_minimal():
    out, read = run(page([]))
    assert out == {"busy": 0, "next_minutes": -1}
    [call] = read.calls
    assert call["tool"] == TOOL and call["account"] == "acct-example" and 0 < call["timeout"] <= 30
    args = call["arguments"]
    assert args["calendarId"] == "primary" and args["singleEvents"] is True and args["showDeleted"] is False
    assert args["orderBy"] == "startTime" and args["timeZone"] == "America/New_York"
    assert args["timeMin"] == "2026-11-23T09:00:00-05:00" and args["timeMax"] == "2026-11-24T09:00:00-05:00"
    assert 1 <= args["maxResults"] <= 250
    fields = args["fields"]
    for banned in ("summary", "location", "description", "organizer", "email", "displayName", "creator",
                   "attachments", "conferenceData", "hangoutLink", "htmlLink", "visibility"):
        assert banned not in fields
    assert "attendees(self,responseStatus)" in fields and fields.count("attendees") == 1
    assert "nextPageToken" in fields
    assert set(args) == {"calendarId", "timeMin", "timeMax", "singleEvents", "orderBy", "showDeleted", "timeZone",
                         "maxResults", "fields"}


def test_only_events_list_no_travel_or_other_tools_and_no_hosted_import():
    _, read = run(page([ev("a", at(10), at(11))], cursor="t1"), page([ev("b", at(12), at(13))]))
    assert {c["tool"] for c in read.calls} == {TOOL} and pa.TOOL == TOOL
    src = inspect.getsource(pa)
    for banned in ("hosted_read", "travel", "logging", "print(", "open(", "write_", "learn", "snapshot."):
        assert banned not in src


def test_only_reduce_is_public():
    public = sorted(n for n, v in vars(pa).items()
                    if callable(v) and not n.startswith("_") and getattr(v, "__module__", None) == pa.__name__)
    assert public == ["reduce"]
    assert list(inspect.signature(pa.reduce).parameters) == ["section", "now", "read"]
    assert inspect.signature(pa.reduce).parameters["read"].kind is inspect.Parameter.KEYWORD_ONLY


# ---------------------------------------------------------------- counting

def test_counts_busy_and_next_start_in_whole_minutes():
    items = [ev("a", at(10), at(11)), ev("b", at(13, 30), at(14)), ev("c", at(9, 45), at(10))]
    out, _ = run(page(items))
    assert out == {"busy": 3, "next_minutes": 45}
    assert all(type(v) is int for v in out.values()) and set(out) == {"busy", "next_minutes"}


def test_next_minutes_floors_partial_minutes():
    items = [ev("a", dt("2026-11-23T09:01:59-05:00"), at(10))]
    assert run(page(items))[0] == {"busy": 1, "next_minutes": 1}
    items = [ev("a", dt("2026-11-23T09:00:30-05:00"), at(10))]
    assert run(page(items))[0] == {"busy": 1, "next_minutes": 0}


def test_event_starting_now_is_next_zero_minutes():
    assert run(page([ev("a", at(9), at(10))]))[0] == {"busy": 1, "next_minutes": 0}


def test_in_progress_event_is_busy_but_not_next_start():
    items = [ev("a", at(8, 30), at(9, 30)), ev("b", at(11), at(12))]
    assert run(page(items))[0] == {"busy": 2, "next_minutes": 120}
    assert run(page(items[:1]))[0] == {"busy": 1, "next_minutes": -1}


def test_finished_and_out_of_window_events_are_not_counted():
    items = [ev("past", at(7), at(8)), ev("ends-now", at(8), at(9)), ev("late", at(9, d=24), at(10, d=24))]
    assert run(page(items))[0] == {"busy": 0, "next_minutes": -1}


def test_empty_calendar_and_omitted_items_are_zero():
    assert run(page([]))[0] == {"busy": 0, "next_minutes": -1}
    assert run({"kind": "calendar#events"})[0] == {"busy": 0, "next_minutes": -1}


def test_horizon_bounds_the_window():
    items = [ev("a", at(10), at(11)), ev("b", at(16), at(17))]
    out, read = run(page(items), section={**SECTION, "horizon_h": 2})
    assert read.calls[0]["arguments"]["timeMax"] == "2026-11-23T11:00:00-05:00"
    assert out == {"busy": 1, "next_minutes": 60}


def test_cancelled_events_are_dropped():
    items = [{"id": "x", "status": "cancelled"}, ev("y", at(10), at(11), status="cancelled"), ev("z", at(12), at(13))]
    assert run(page(items))[0] == {"busy": 1, "next_minutes": 180}


def test_declined_dropped_other_answers_stay_busy():
    def me(status):
        return [{"self": True, "responseStatus": status}, {"responseStatus": "accepted"}]
    items = [ev("d", at(10), at(11), attendees=me("declined")), ev("t", at(12), at(13), attendees=me("tentative")),
             ev("n", at(14), at(15), attendees=me("needsAction")), ev("a", at(16), at(17), attendees=me("accepted")),
             ev("o", at(18), at(19), attendees=[{"self": False, "responseStatus": "declined"}])]
    assert run(page(items))[0] == {"busy": 4, "next_minutes": 180}


def test_transparent_all_day_and_zero_length_are_not_busy():
    items = [ev("free", at(10), at(11), transparency="transparent"), ev("day", day("2026-11-23"), day("2026-11-24")),
             ev("zero", at(12), at(12)), ev("opaque", at(13), at(14), transparency="opaque")]
    assert run(page(items))[0] == {"busy": 1, "next_minutes": 240}


def test_unknown_transparency_or_status_is_kept_busy():
    items = [ev("x", at(10), at(11), transparency="mystery"), ev("y", at(12), at(13), status="tentative"),
             {"id": "z", "start": at(14), "end": at(15)}]
    assert run(page(items))[0] == {"busy": 3, "next_minutes": 60}


def test_timezones_are_compared_as_instants():
    items = [ev("utc", dt("2026-11-23T15:00:00Z"), dt("2026-11-23T16:00:00Z")),          # 10:00 ET
             ev("la", dt("2026-11-23T06:30:00-08:00"), dt("2026-11-23T07:00:00-08:00")),  # 09:30 ET
             ev("past-la", dt("2026-11-23T05:00:00-08:00"), dt("2026-11-23T05:59:00-08:00"))]  # 08:00-08:59 ET
    assert run(page(items))[0] == {"busy": 2, "next_minutes": 30}


def test_aware_now_in_any_zone_gives_the_same_answer():
    items = [ev("a", at(10), at(11))]
    utc_now = NOW.astimezone(timezone.utc)
    out, read = run(page(items), now=utc_now)
    assert out == {"busy": 1, "next_minutes": 60}
    assert read.calls[0]["arguments"]["timeMin"] == "2026-11-23T09:00:00-05:00"


def test_dst_fall_back_uses_real_elapsed_minutes():
    now = et(2026, 11, 1, 0, 30)  # 00:30 EDT; clocks fall back at 02:00 EDT -> 01:00 EST
    items = [ev("after", dt("2026-11-01T01:30:00-05:00"), dt("2026-11-01T02:00:00-05:00"))]
    out, read = run(page(items), now=now)
    assert out == {"busy": 1, "next_minutes": 120}
    args = read.calls[0]["arguments"]
    assert args["timeMin"] == "2026-11-01T00:30:00-04:00" and args["timeMax"] == "2026-11-01T23:30:00-05:00"


def test_now_is_truncated_to_whole_seconds():
    now = NOW + timedelta(microseconds=999_999)
    out, read = run(page([ev("a", at(9, 1), at(10))]), now=now)
    assert read.calls[0]["arguments"]["timeMin"] == "2026-11-23T09:00:00-05:00"
    assert out == {"busy": 1, "next_minutes": 1}


def test_recurring_instances_count_each_occurrence():
    items = [ev("s_1", at(10), at(10, 30), recurringEventId="s", originalStartTime=dt("2026-11-23T15:00:00Z")),
             ev("s_2", at(10, d=24), at(10, 30, d=24), recurringEventId="s"),  # outside horizon
             ev("s_moved", at(12), at(12, 30), recurringEventId="s", originalStartTime=at(11))]
    assert run(page(items))[0] == {"busy": 2, "next_minutes": 60}


def test_unexpanded_recurring_master_is_rejected():
    master = ev("s", at(10, d=2), at(11, d=2), recurrence=["RRULE:FREQ=DAILY"])
    fails("bad_result", page([master]))


def test_duplicate_identical_event_counts_once_conflict_rejected():
    a = ev("a", at(10), at(11))
    assert run(page([a], cursor="t1"), page([a]))[0] == {"busy": 1, "next_minutes": 60}
    fails("bad_result", page([a], cursor="t1"), page([ev("a", at(12), at(13))]))
    fails("bad_result", page([a, ev("a", at(10), at(11), transparency="transparent")]))


def test_titles_and_locations_never_reach_output():
    items = [ev("p", at(10), at(11), summary=MARKER, location="Clinic Placeholder", description="DESC-MARKER",
                visibility="private")]
    out, _ = run(page(items))
    assert out == {"busy": 1, "next_minutes": 60}
    assert "MARKER" not in json.dumps(out) and "Clinic" not in json.dumps(out)


# ---------------------------------------------------------------- pages

def test_pagination_follows_cursors_with_same_arguments_and_one_read_per_page():
    pages = (page([ev("a", at(10), at(11))], cursor="tok-1"), page([ev("b", at(12), at(13))], cursor="tok-2"),
             page([ev("c", at(9, 15), at(9, 30))]))
    out, read = run(*pages)
    assert out == {"busy": 3, "next_minutes": 15} and len(read.calls) == 3
    first, second, third = (c["arguments"] for c in read.calls)
    assert "pageToken" not in first and second["pageToken"] == "tok-1" and third["pageToken"] == "tok-2"
    assert {k: v for k, v in second.items() if k != "pageToken"} == first
    assert {k: v for k, v in third.items() if k != "pageToken"} == first
    assert all(c["account"] == "acct-example" for c in read.calls)


def test_pages_beyond_bound_are_partial_not_free():
    pages = [page([], cursor=f"t{i}") for i in range(pa.MAX_PAGES + 2)]
    read = fails("truncated", *pages)
    assert len(read.calls) == pa.MAX_PAGES


def test_more_items_than_limit_is_partial():
    items = [ev(f"e{i}", at(10), at(11)) for i in range(4)]
    fails("truncated", page(items), section={**SECTION, "limit": 3})


def test_repeated_or_bad_page_cursor_is_rejected():
    fails("bad_result", page([], cursor="same"), page([], cursor="same"))
    fails("bad_result", page([], nextPageToken=""))
    fails("bad_result", page([], nextPageToken=7))
    fails("bad_result", page([], nextPageToken="x" * 5000))


def test_malformed_later_page_discards_earlier_pages():
    fails("bad_result", page([ev("a", at(10), at(11))], cursor="t1"), {"items": "broken"})


def test_read_failure_on_later_page_never_returns_partial_counts():
    fails("rate_limited", page([ev("a", at(10), at(11))], cursor="t1"), base.CollectorError("rate_limited"))


@pytest.mark.parametrize("doc", [
    {}, {"items": "nope"}, {"items": [1]}, [], None, "text", {"kind": "calendar#event", "items": []},
    page([{"status": "confirmed", "start": at(10), "end": at(11)}]),                  # no id
    page([ev("", at(10), at(11))]),
    page([ev("x", dt("2026-11-23T10:00:00"), dt("2026-11-23T11:00:00"))]),            # naive time
    page([ev("x", dt("not-a-time"), at(11))]),
    page([ev("x", {}, at(11))]),
    page([ev("x", None, at(11))]),
    page([{"id": "x", "status": "confirmed", "end": at(11)}]),                         # partial: no start
    page([ev("x", day("2026-11-23"), at(11))]),                                        # mixed all-day / timed
    page([ev("x", day("2026-13-40"), day("2026-13-41"))]),
    page([ev("x", at(11), at(10))]),                                                   # end before start
    page([ev("x", at(10), at(11), status=5)]),
    page([ev("x", at(10), at(11), transparency=1)]),
    page([ev("x", at(10), at(11), attendees="me")]),
    page([ev("x", at(10), at(11), attendees=[1])]),
    page([ev("x", at(10), at(11), attendees=[{"self": "yes", "responseStatus": "declined"}])]),
    page([ev("x", at(10), at(11), attendees=[{"self": True, "responseStatus": 3}])]),
    page([ev("x", at(10), at(11), attendees=[{"self": True}, {"self": True, "responseStatus": "declined"}])]),
])
def test_malformed_response_is_rejected_whole(doc):
    fails("bad_result", doc)


def test_malformed_declined_or_transparent_event_still_rejects():
    declined = [{"self": True, "responseStatus": "declined"}]
    fails("bad_result", page([ev("x", dt("bad"), at(11), attendees=declined)]))
    fails("bad_result", page([ev("x", dt("bad"), at(11), transparency="transparent")]))


# ---------------------------------------------------------------- errors, config, deadline

def test_read_errors_become_fixed_codes_without_chains():
    fails("connection_expired", base.CollectorError("connection_expired"))
    fails("read_failed", base.CollectorError("Bearer abc provider said secret@example.invalid"))
    fails("read_failed", base.CollectorError(None))
    fails("read_failed", RuntimeError(f"provider said {MARKER}"))
    fails("read_failed", TimeoutError("slow"))


def test_policy_refusal_on_any_page_fails_closed():
    fails("data_use_restricted", page([ev("a", at(10), at(11))], cursor="t1"),
          base.CollectorError("data_use_restricted"))


@pytest.mark.parametrize("bad", [
    {"provider": "composio"}, {"provider": None}, {"account": ""}, {"account": "   "}, {"account": " a"},
    {"account": None}, {"connector_lane": "ignore"}, {"connector_lane": "Work"}, {"connector_lane": None},
    {"timeout_s": 0}, {"timeout_s": -1}, {"timeout_s": True}, {"timeout_s": "30"}, {"timeout_s": float("nan")},
    {"timeout_s": float("inf")}, {"limit": 0}, {"limit": True}, {"limit": 501}, {"limit": 2.0},
    {"horizon_h": 0}, {"horizon_h": 169}, {"horizon_h": True}, {"horizon_h": float("nan")}, {"enabled": "yes"},
])
def test_bad_section_fails_closed_without_reading(bad):
    read = fails("bad_config", section={**SECTION, **bad})
    assert read.calls == []


@pytest.mark.parametrize("key", ["provider", "account", "connector_lane", "timeout_s"])
def test_missing_required_keys_fail_closed(key):
    read = fails("bad_config", section={k: v for k, v in SECTION.items() if k != key})
    assert read.calls == []


def test_non_dict_section_fails_closed():
    for section in (None, [], "hermes"):
        read = FakeRead()
        with pytest.raises(base.CollectorError) as info:
            pa.reduce(section, NOW, read=read)
        assert info.value.code == "bad_config" and read.calls == []


def test_disabled_section_is_not_read():
    read = fails("disabled", section={**SECTION, "enabled": False})
    assert read.calls == []


def test_firewall_refusal_before_any_read():
    read = fails("firewall_refused", section={**SECTION, fw.KEY: {"admitted": True, "provenance": "production"}})
    assert read.calls == []


def test_naive_or_bad_now_fails_closed():
    for now in (datetime(2026, 11, 23, 9, 0), "2026-11-23T09:00:00-05:00", None):
        read = fails("bad_now", now=now)
        assert read.calls == []


def test_non_callable_read_fails_closed():
    with pytest.raises(base.CollectorError) as info:
        pa.reduce(dict(SECTION), NOW, read=None)
    assert info.value.code == "bad_read"


def test_remaining_timeout_shrinks_and_deadline_fails_closed(monkeypatch):
    t = [100.0]
    monkeypatch.setattr(pa, "_clock", lambda: t[0])

    class SlowRead(FakeRead):
        def __call__(self, tool, arguments, *, account, timeout):
            out = super().__call__(tool, arguments, account=account, timeout=timeout)
            t[0] += 12.0
            return out

    read = SlowRead(page([], cursor="a"), page([], cursor="b"), page([], cursor="c"), page([]))
    with pytest.raises(base.CollectorError) as info:
        pa.reduce(dict(SECTION), NOW, read=read)
    assert info.value.code == "timeout"
    assert [c["timeout"] for c in read.calls] == [30.0, 18.0, 6.0]


def test_same_input_same_output():
    items = [ev("a", at(10), at(11)), ev("b", at(9, 5), at(9, 20), attendees=[{"self": True,
                                                                            "responseStatus": "accepted"}])]
    results = {json.dumps(run(page(list(reversed(items)) if i % 2 else items))[0], sort_keys=True) for i in range(4)}
    assert results == {json.dumps({"busy": 2, "next_minutes": 5}, sort_keys=True)}
