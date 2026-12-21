"""Fictional component checks; all dates and expected slots pinned independently."""
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from ruby.preview_fit import propose


NOW = 1799049600  # Mon Jan 4 2027 08:00 UTC
H = 3600


def task(**change):
    return dict(dict(id="opaqueA", label="sort_notes", status="open", priority=2,
                     minutes=[10, 20], effort="light", hours="personal", place="any",
                     supplies="ready", available_at=None, due=None), **change)


def plan(*tasks, now=NOW, zone="UTC", **change):
    return propose(dict(dict(tasks=list(tasks), busy=[], locations=[]), **change),
                   now=now, zone=zone)


def test_contract_and_refresh():
    item, = plan(task())
    assert set(item) == {"id", "kind", "text", "until", "priority", "decision_by", "evidence"}
    assert item["kind"] == "task" and item["decision_by"] is None and item["priority"] == 2
    assert re.fullmatch("[a-f0-9]{64}", item["id"])
    assert 1 <= len(item["evidence"]) <= 6
    assert all(re.fullmatch("[a-z_]+", e) for e in item["evidence"])
    assert NOW < item["until"] <= NOW + H
    text = item["text"]
    assert "Monday, January 4, 2027 at 09:00" in text and "10–20 minutes" in text
    assert "opaqueA" not in text and len(text) <= 400 and len(text.splitlines()) == 1
    moved, = plan(task(priority=3), busy=[[NOW, NOW+2*H]])
    assert moved["id"] == item["id"] and "10:10" in moved["text"]
    assert plan(task(id="opaqueB"))[0]["id"] != item["id"]
    assert not plan(task(), busy=[[NOW, NOW+8*24*H]])
    assert propose({"tasks": [task()], "locations": []}, now=NOW, zone="UTC") == []


@pytest.mark.parametrize("status", ["held", "resolved", "unknown"])
def test_closed(status):
    assert not plan(task(status=status))
    assert not plan(task(status=status, supplies="unknown"))


def test_location_and_slack():
    t = task(place="home", due=NOW+2*H)
    assert not plan(t)
    assert not plan(t, locations=[[NOW, NOW+2*H, "office"]])
    assert not plan(t, locations=[[NOW+H, NOW+H+1199, "home"]])
    assert plan(t, locations=[[NOW+H, NOW+H+1200, "home"]])
    assert not plan(t, locations=[[NOW, NOW+2*H, "home"]], busy=[[NOW+H+1799, NOW+3*H]])
    assert plan(t, locations=[[NOW, NOW+2*H, "home"]], busy=[[NOW+H+1800, NOW+3*H]])


def test_supplies_never_promise_or_book_before_available():
    t = task(label="paint_shelf", place="home")
    unknown, = plan(dict(t, supplies="unknown"))
    missing, = plan(dict(t, supplies="missing"))
    assert "?" in unknown["text"] and "paint" in unknown["text"] and "Amazon" not in unknown["text"]
    assert "Amazon" in missing["text"] and "Walmart" in missing["text"] and "?" in missing["text"]
    assert all(":" not in i["text"] and i["id"] == unknown["id"] for i in (unknown, missing))
    later = dict(t, supplies="expected", available_at=NOW+2*H+1)
    places = [[NOW, NOW+4*H, "home"]]
    assert "10:05" in plan(later, locations=places)[0]["text"]
    assert not plan(dict(later, due=NOW+2*H), locations=places)
    assert not plan(dict(later, available_at=NOW), locations=places)


def test_competition_and_deadline():
    long = task(id="B", label="draft_outline", minutes=[30, 60], effort="heavy")
    quick = task()
    a, b = plan(long, quick)
    assert "notes" in a["text"] and "09:00" in a["text"] and "09:30" in b["text"]
    assert [a, b] == plan(quick, long)
    assert "outline" in plan(quick, dict(long, priority=3))[0]["text"]
    due = NOW+2*H+600
    urgent, other = plan(dict(quick, priority=3), dict(long, priority=1, due=due))
    assert urgent["decision_by"] == due and "09:00" in urgent["text"] and "10:10" in other["text"]
    assert not plan(dict(long, due=due-1))
    assert not plan(task(due=NOW))


def test_pressure_changes_day_and_time_without_double_counting():
    heavy = task(effort="heavy")
    busy = [[NOW+2*H, NOW+7*H]]
    assert "Tuesday" in plan(heavy, busy=busy)[0]["text"]
    assert "16:00" in plan(task(), busy=busy)[0]["text"]
    assert "Monday" in plan(dict(heavy, due=NOW+11*H), busy=busy)[0]["text"]
    assert "09:00" in plan(heavy, busy=[[NOW+2*H, NOW+5*H]]*2)[0]["text"]


@pytest.mark.parametrize("date,offset", [("2027-03-13", "-0400"), ("2027-11-06", "-0500")])
def test_dst_weekend_and_local_midnight(date, offset):
    zone = "America/New_York"
    now = int(datetime.fromisoformat(date+"T23:58").replace(tzinfo=ZoneInfo(zone)).timestamp())
    personal, = plan(task(), now=now, zone=zone)
    business, = plan(task(hours="business"), now=now, zone=zone)
    assert "Sunday" in personal["text"] and "Monday" in business["text"]
    for i in (personal, business):
        assert "09:00" in i["text"] and offset in i["text"]
    assert not plan(task(hours="business", due=now+24*H), now=now, zone=zone)


def test_evening_boundary():
    assert "Tuesday" in plan(task(hours="business"), now=NOW+9*H)[0]["text"]
    assert "Monday" in plan(task(), now=NOW+9*H)[0]["text"]
    assert "Tuesday" in plan(task(), now=NOW+13*H)[0]["text"]


@pytest.mark.parametrize("changes", [dict(priority=True), dict(minutes=[10, 9]), dict(due=2.0),
    dict(status=[]), dict(label="private_payload"), dict(title="private_payload"),
    dict(place="unknown"), dict(supplies="expected"), dict(available_at=NOW+H), dict(id={})])
def test_invalid_task(changes):
    with pytest.raises(ValueError, match="^invalid planning input$"):
        plan(task(**changes))


@pytest.mark.parametrize("changes", [dict(zone="../private_payload"), dict(now=True),
    dict(zone="Unknown/Place"), dict(busy=[[1, 1]]), dict(busy=[[False, 12]]),
    dict(locations=[[1, 5, "home"], [4, 6, "office"]]), dict(private_payload=True)])
def test_invalid_context(changes):
    with pytest.raises(ValueError, match="^invalid planning input$"):
        plan(task(), **changes)


def test_clock_cannot_start_at_exclusive_horizon():
    with pytest.raises(ValueError, match="^invalid planning input$"):
        plan(task(supplies="missing"), now=4102444800)


def test_duplicate_status_conflict():
    with pytest.raises(ValueError):
        plan(task(), task(status="held"))
