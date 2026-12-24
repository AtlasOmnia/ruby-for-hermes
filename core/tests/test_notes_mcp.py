"""Issue #40: Notion and Evernote through their own MCP servers, read-only.

Invented answers only (shapes from the vendors' documentation); no server, account or network is reached.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from collector_helpers import NOW
from ruby.collectors import base, config as ccfg, notes_contract as nc, notes_mcp as nm


def section(kind, **over):
    return ccfg.parse({"schema": "ruby-collectors/v1", "notes": {kind: {"server": kind, **over}}})[f"notes_{kind}"]


def iso(age_h):
    return (NOW - timedelta(hours=age_h)).isoformat()


class Fake:
    def __init__(self, answers):
        self.answers, self.sent = answers, []

    def __call__(self, tool, arguments):
        self.sent.append((tool, arguments))
        answer = self.answers[tool]
        return answer(arguments) if callable(answer) else answer


NOTION = {
    "notion-search": {"type": "workspace_search", "results": [
        {"id": "p1", "type": "page", "title": "Trip plan", "last_edited_time": iso(2), "path": ["Home", "Trips"]},
        {"id": "p2", "type": "page", "title": "Sprint notes", "last_edited_time": iso(3), "path": "Office / Team"},
        {"id": "d1", "type": "database", "title": "A database", "last_edited_time": iso(1)}]},
    "notion-fetch": lambda a: {"id": a["id"], "title": "t", "text": f"# Heading\nText of {a['id']} [link](https://x)"},
}
EVERNOTE = {
    "search_notes": {"notes": [
        {"guid": "g1", "title": "Recipes", "updated": int((NOW - timedelta(hours=5)).timestamp() * 1000),
         "notebookName": "Kitchen"},
        {"guid": "g2", "title": "Board", "updated": iso(6), "notebook": {"name": "Office"}}]},
    "get_note": lambda a: {"guid": a["guid"], "content": f"<en-note><div>Body &amp; of {a['guid']}</div></en-note>"},
}


def test_no_write_tool_can_be_called():
    for app in nm.APPS.values():
        assert app.read and not app.read & app.write
        assert all(not t.startswith(("create", "edit", "delete", "update", "move")) and "-create" not in t
                   and "-update" not in t for t in app.read)
        for tool in sorted(app.write):
            fake = Fake({})
            with pytest.raises(base.CollectorError, match="tool_not_allowed"):
                nc.ReadOnlyTools(app.read, fake)(tool, {})
            assert fake.sent == []


def test_a_read_that_asks_for_a_write_tool_is_stopped_before_anything_is_sent(monkeypatch):
    fake = Fake({"notion-update-page": {"ok": True}})
    monkeypatch.setitem(nm.READS, "notion", lambda call, cfg, now: [call("notion-update-page", {"page_id": "p1"})])
    res = nc.collect("notion", section("notion"), NOW, reader=nm.McpNotes("notion", transport=fake))
    assert res.coverage["error"] == "tool_not_allowed" and fake.sent == []

    sent = []

    async def call(tool, arguments):   # the worker's own path (it holds the connection)
        sent.append(tool)
        return {}
    with pytest.raises(base.CollectorError, match="tool_not_allowed"):
        asyncio.run(nm._drive({"kind": "notion", "now": NOW.isoformat(), "cfg": {}}, call))
    assert sent == []


def test_worker_path_replays_only_allowed_reads():
    sent = []

    async def call(tool, arguments):
        sent.append(tool)
        answer = NOTION[tool]
        return answer(arguments) if callable(answer) else answer
    items = asyncio.run(nm._drive({"kind": "notion", "now": NOW.isoformat(), "cfg": {"since_h": 24}}, call))
    assert sent == ["notion-search", "notion-fetch", "notion-fetch"]
    assert sorted(i["id"] for i in items) == ["p1", "p2"] and all(isinstance(i["modified"], str) for i in items)


def test_notion_pages_become_note_records():
    fake = Fake(NOTION)
    cfg = section("notion", folders={"Home": "personal"})
    res = nc.collect("notion", cfg, NOW, reader=nm.McpNotes("notion", transport=fake))
    assert res.coverage == {"source": "notes_notion", "ok": True, "error": None, "n": 2}
    by = {r["title"]: r for r in res.records}
    assert (by["Trip plan"]["folder"], by["Trip plan"]["lane"]) == ("Home", "personal")
    assert (by["Sprint notes"]["folder"], by["Sprint notes"]["lane"], by["Sprint notes"]["pointer_only"]) == (
        "Office", "work", True)
    assert by["Trip plan"]["body"] == "# Heading Text of p1 link"
    search = fake.sent[0]
    assert search == ("notion-search", {"query": "", "query_type": "internal",
                                        "filters": {"edited_by_user_ids": ["me"]}, "sort": "last_edited"})
    assert {t for t, _ in fake.sent} == {"notion-search", "notion-fetch"}


def test_notion_plan_without_edited_sort_fails_instead_of_reading_random_pages():
    fake = Fake({"notion-search": {"results": [], "notices": [{"dropped": ["sort", "filters.edited_by_user_ids"]}]}})
    res = nc.collect("notion", section("notion"), NOW, reader=nm.McpNotes("notion", transport=fake))
    assert (res.coverage["ok"], res.coverage["error"]) == (False, "plan_unsupported")
    empty = nc.collect("notion", section("notion"), NOW,
                       reader=nm.McpNotes("notion", transport=Fake({"notion-search": {"results": []}})))
    assert empty.coverage == {"source": "notes_notion", "ok": True, "error": None, "n": 0}


@pytest.mark.parametrize("answer", [{"results": [{"id": "p1", "type": "page", "title": "x"}]},   # no edit time
                                    {"results": "nope"}, ["not", "an", "object"]], ids=["no_time", "rows", "list"])
def test_unexpected_notion_answers_fail_closed(answer):
    res = nc.collect("notion", section("notion"), NOW,
                     reader=nm.McpNotes("notion", transport=Fake({"notion-search": answer})))
    assert (res.coverage["ok"], res.coverage["error"]) == (False, "bad_output")


def test_evernote_notes_become_note_records():
    fake = Fake(EVERNOTE)
    res = nc.collect("evernote", section("evernote", folders={"Kitchen": "personal"}), NOW,
                     reader=nm.McpNotes("evernote", transport=fake))
    assert res.coverage["ok"] and res.coverage["n"] == 2
    by = {r["title"]: r for r in res.records}
    assert (by["Recipes"]["lane"], by["Recipes"]["body"]) == ("personal", "Body & of g1")
    assert (by["Board"]["folder"], by["Board"]["lane"]) == ("Office", "work")
    assert fake.sent[0] == ("search_notes", {"query": "updated:day-1"})
    assert {t for t, _ in fake.sent} == {"search_notes", "get_note"}
    bad = nc.collect("evernote", section("evernote"), NOW,
                     reader=nm.McpNotes("evernote", transport=Fake({"search_notes": {"notes": [{"title": "x"}]}})))
    assert bad.coverage["error"] == "bad_output"


def test_hermes_entry_must_be_the_official_server_with_oauth():
    good = {"notion": {"url": "https://mcp.notion.com/mcp", "auth": "oauth"}}
    assert nm._entry(good, "notion", nm.NOTION)["auth"] == "oauth"
    for bad in ({"notion": {"url": "https://mcp.notion.com/mcp"}},
                {"notion": {"url": "https://mcp.example.invalid/mcp", "auth": "oauth"}},
                {"notion": {"url": "https://mcp.notion.com/mcp", "auth": "oauth", "headers": {"x": "y"}}},
                {"notion": {"url": "https://mcp.notion.com/mcp", "auth": "oauth", "enabled": False}},
                {"other": {"url": "https://mcp.notion.com/mcp", "auth": "oauth"}}, None):
        with pytest.raises(base.CollectorError, match="server_not_configured"):
            nm._entry(bad, "notion", nm.NOTION)
    with pytest.raises(base.CollectorError):
        nm._entry({"evernote": {"url": "https://mcp.notion.com/mcp", "auth": "oauth"}}, "evernote", nm.EVERNOTE)


def test_worker_refuses_before_starting_anything(monkeypatch):
    started = []
    monkeypatch.setattr(nm.subprocess, "run", lambda *a, **k: started.append(a))
    reader = nm.McpNotes("notion")
    with pytest.raises(base.CollectorError, match="server_invalid"):
        reader.read({"server": "../x"}, NOW)
    monkeypatch.setenv("RUBY_NO_NETWORK", "1")
    with pytest.raises(base.CollectorError, match="network_off"):
        reader.read({"server": "notion"}, NOW)
    monkeypatch.delenv("RUBY_NO_NETWORK")
    monkeypatch.delenv("HERMES_HOME", raising=False)
    with pytest.raises(base.CollectorError, match="profile_unbound"):
        reader.read({"server": "notion"}, NOW)
    assert started == []
