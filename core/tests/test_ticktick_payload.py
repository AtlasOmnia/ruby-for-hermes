"""Synthetic TickTick results only; no host, account or clock access."""
import json
from datetime import datetime, timezone

import pytest

from ticktick_fixture import task_blocks

from ruby.ticktick_payload import tasks

NOW = datetime(2026, 7, 1, tzinfo=timezone.utc)
ROW = {"id": "fake-1", "title": "Test task", "priority": 5, "dueDate": "2026-07-01"}


def parse(payload):
    return tasks(payload, lane="personal", now=NOW)


def text(value):
    return {"content": [{"type": "text", "text": json.dumps(value)}], "isError": False}


@pytest.mark.parametrize("payload", [
    [ROW], {"tasks": [ROW]}, text([ROW]), {"result": json.dumps([ROW])},
    {**text({"tasks": [ROW]}), "structuredContent": {"tasks": [ROW]},
     "_meta": {"example.org/info": {"tasks": [], "title": "private"}}},
    {"result": {**text([ROW]), "_meta": {}}},
    {"structuredContent": {"tasks": [ROW]}, "content": []},
    {**text({"tasks": [ROW]}), "structuredContent": {"tasks": [ROW]}},
    {"jsonrpc": "2.0", "id": 1, "result": text([ROW])},
])
def test_shapes(payload):
    assert parse(payload) == [{"id": "fake-1", "title": "Test task", "priority": "p1",
                               "due": "2026-07-01", "lane": "personal"}]


def test_priority_projection_and_empty():
    assert parse([]) == parse(text({"tasks": []})) == []
    rows = [dict(ROW, id=str(p), priority=p, status=0, kind="CHECKLIST", content="private",
                 items=[{"title": "private"}], tags=["private"], projectId="private")
            for p in (5, 3, 1, 0)]
    result = tasks(rows, lane="work", now=NOW)
    assert [r["priority"] for r in result] == ["p1", "p2", "p3", "p4"]
    assert all(r["lane"] == "work" for r in result)
    assert "private" not in repr(result)


def test_dates():
    row = dict(ROW, dueDate="2026-07-01T15:00:00.000+0000", isAllDay=True,
               timeZone="Asia/Tokyo", startDate="2026-06-30T15:00:00Z")
    with pytest.raises(ValueError, match="bad_result"):
        parse([row])  # Tomorrow in the task's calendar.
    assert tasks([row], lane="personal", now=NOW.replace(day=2))[0]["due"] == "2026-07-02"
    assert parse([dict(row, isAllDay=False)])[0]["due"] == "2026-07-01T15:00:00+00:00"
    assert parse([dict(ROW, dueDate="2026-07-01T12:34:56.123-04:00")])[0]["due"] == (
        "2026-07-01T12:34:56.123000-04:00")


@pytest.mark.parametrize("bad", [
    {}, None, "[]", [ROW, ROW], [ROW, 1], [ROW, {}], {"tasks": None}, {"other": []},
    {"tasks": [], "hasMore": True}, {"tasks": [], "partial": True}, {"tasks": [], "total": 1},
    {"tasks": [], "nextCursor": "private"}, {"tasks": [], "success": False},
    {"result": [], "error": "private"}, {**text([]), "isError": True}, {**text([]), "isError": 0},
    {**text([]), "_meta": None}, {**text([]), "_meta": []}, {**text([]), "_meta": "private"},
    {**text([]), "_meta": {}, "isError": True}, {**text([]), "_meta": {}, "partial": True},
    {**text([ROW]), "_meta": {}, "structuredContent": {"tasks": []}},
    {"_meta": {"tasks": []}}, {"tasks": [], "_meta": {}}, [dict(ROW, _meta={})],
    {**text([ROW]), "structuredContent": {"tasks": []}}, {"content": []},
    {"content": text([])["content"] * 2}, {"content": [{"type": "text", "text": "private"}]},
    {"result": '{"tasks":["private"],"tasks":[]}'}, {"result": "[NaN]"},
    {"result": json.dumps([dict(ROW, sortOrder=123)]).replace("123", "1e999")},
    {**text({"tasks": [dict(ROW, status=0)]}),
     "structuredContent": {"tasks": [dict(ROW, status=False)]}},
    {"result": "[" * 2000}, {"result": " " * 1_100_000 + "[]"},
    [dict(ROW, id=str(n)) for n in range(201)],
], ids=lambda value: type(value).__name__)
def test_not_an_empty_success(bad, capsys):
    with pytest.raises(ValueError) as exc:
        parse(bad)
    assert str(exc.value) == "bad_result"
    assert exc.value.__context__ is None
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("change", [
    {"priority": p} for p in (True, 1.0, 2, "high", None, {})
] + [{"dueDate": d} for d in (None, "2026-02-29", "2026-01-01T09:30:00",
                              "2026-01-01T09:30:00+01:60", "2026-01-01T09:30:00+25:00")]
  + [{"status": False}, {"status": 2}, {"status": -1}, {"completedTime": "private"},
     {"kind": "NOTE"}, {"isAllDay": 1}, {"isAllDay": False}, {"lane": "business"},
     {"id": "bad id"}, {"id": 1}, {"title": "   "}, {"title": "\ud800"},
     {"dueDate": "2026-01-01T00:00:00Z", "isAllDay": True, "timeZone": "../private"},
     {"partial": True}, {"error": "private"}])
def test_one_bad_row_refuses_all(change):
    with pytest.raises(ValueError, match="^bad_result$"):
        parse([ROW, {**ROW, "id": "fake-2", **change}])


@pytest.mark.parametrize("missing", ROW)
def test_required(missing):
    with pytest.raises(ValueError):
        parse([{k: v for k, v in ROW.items() if k != missing}])


@pytest.mark.parametrize("due", ["2026-06-30", "2026-07-05", "2026-07-01T23:30:00-04:00"])
def test_outside_today(due):
    with pytest.raises(ValueError, match="bad_result"):
        parse([dict(ROW, dueDate=due)])


@pytest.mark.parametrize("count", [1, 4, 200])
@pytest.mark.parametrize("shape", ["both", "text", "structured"])
def test_task_blocks(count, shape):
    payload = task_blocks(count)
    if shape == "text":
        del payload["structuredContent"]
    if shape == "structured":
        payload["content"] = []
    assert tasks(payload, lane="personal", now=NOW.replace(month=11, day=23)) == [
        dict(id=f"example-{i}", title=f"Errand {i}", due="2026-11-23", priority="p1", lane="personal")
        for i in range(count)]


def test_mcp_timezone_and_compact_offsets():
    row = dict(task_blocks(1)["structuredContent"]["result"][0],
               due_date="2026-07-01T00:00:00+0900", timezone="Asia/Tokyo")
    assert parse([row])[0]["due"] == "2026-07-01"
    timed = dict(row, is_all_day=False, due_date="2026-07-01T13:00:00+0900")
    assert parse([timed])[0]["due"] == "2026-07-01T13:00:00+09:00"
    for change in (dict(timeZone="UTC"), dict(time_zone="UTC"), dict(is_floating=1),
                   dict(progress=True), dict(column_name=[]), dict(modified_time={}), dict(etag=None)):
        with pytest.raises(ValueError, match="^bad_result$"):
            parse([{**row, **change}])


def test_task_blocks_refuse_partial_or_ambiguous_batches():
    data = task_blocks()
    blocks = data["content"]
    rows = data["structuredContent"]["result"]
    padded = [dict(block, text=block["text"] + " " * 262144) for block in blocks]
    duplicate = dict(blocks[-1], text=blocks[-1]["text"].replace('{', '{"status": 2,', 1))
    for bad in [task_blocks(201), dict(data, isError=True), dict(data, content=blocks[:-1]),
                {"content": padded}, {"content": [*blocks[:-1], duplicate]},
                dict(data, structuredContent={"result": [*rows[:-1], dict(rows[-1], project_id="other")]}),
                dict(data, content=blocks[::-1]), dict(data, structuredContent={"result": rows, "partial": True}),
                dict(data, structuredContent={"result": None}),
                dict(data, structuredContent={"result": [*rows[:-1], dict(rows[-1], status=False)]}),
                {"content": [*blocks, {"type": "text", "text": "[]"}]},
                {"content": [*blocks, blocks[0]]},
                [*rows[:-1], dict(rows[-1], dueDate="2026-11-23")],
                [*rows[:-1], dict(rows[-1], completed_time="private")]]:
        with pytest.raises(ValueError, match="^bad_result$"):
            tasks(bad, lane="personal", now=NOW.replace(month=11, day=23))


def test_context():
    with pytest.raises(ValueError):
        tasks([], lane="unknown", now=NOW)
    with pytest.raises(ValueError):
        tasks([], lane="business", now=NOW.replace(tzinfo=None))
