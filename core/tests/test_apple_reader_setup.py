"""Issue #39: choosing the built-in Apple reader in setup, and what scheduled reads then use.

An existing Almanac setup stays on Almanac; the built-in reader is chosen explicitly (Ruby Controls offers it first)
and then needs no Almanac. A stand-in replaces ``osascript``; nothing asks macOS for access or reads a real event.
"""
from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest

from collector_helpers import NOW, FakeAlmanac, load
from ruby import almanac_setup as setup, provider_setup as ps, snapshot
from ruby.collectors import almanac, config

EVENT = {"id": "SER-1", "title": "Weekly sync", "start": [1795449600, -18000], "end": [1795451400, -18000],
         "allDay": False, "calendar": "Home Example", "account": "iCloud", "location": "", "recurring": True,
         "status": 1, "timeZone": "America/New_York"}   # Mon 23 Nov 2026, 09:00-09:30 New York


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(setup, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(almanac, "app_path", lambda *a: None)          # no Almanac on this Mac


@pytest.fixture
def osascript(monkeypatch):
    """Answer the built-in reader's osascript calls with recorded-shape output; any other process is refused."""
    seen = []
    real = subprocess.run

    def fake(argv, *a, **kw):
        if argv and argv[0] == "/usr/bin/osascript":
            req = json.loads(argv[-1])
            seen.append(req)
            doc = {"ok": True, "events": [EVENT]} if req["op"] == "find" else {"ok": True, "reminders": []}
            return subprocess.CompletedProcess(argv, 0, json.dumps(doc), "")
        if argv and argv[0] == "/usr/bin/open":
            pytest.fail("Almanac must not be opened")
        return real(argv, *a, **kw)

    monkeypatch.setattr(subprocess, "run", fake)
    monkeypatch.setattr("sys.platform", "darwin")
    return seen


def view(data):
    return setup.inspect(data, "tasks" in ps.load(data))


def test_scheduled_reads_use_the_builtin_reader_when_chosen(data_dir, mac, osascript):
    cfg = config.parse({"apple_reader": "builtin", "calendar": {"lanes": {"Home Example": "personal"}}})
    snap = snapshot.build(cfg, NOW)
    cal = next(c for c in snap["coverage"] if c["source"] == "calendar")
    assert cal == {"source": "calendar", "ok": True, "error": None, "n": 1}
    assert [r["title"] for r in snap["records"] if r["source"] == "calendar"] == ["Weekly sync"]
    assert [r["op"] for r in osascript] == ["find"]


def test_an_existing_almanac_setup_sees_no_change(data_dir, mac, osascript, monkeypatch):
    bridge = FakeAlmanac({"find": load("almanac_find.json")})
    monkeypatch.setattr(snapshot, "make_runner", lambda *a, **kw: bridge)
    config.path(data_dir).write_text(json.dumps({"calendar": {"enabled": True}}))
    assert view(data_dir)["reader"] == "almanac"
    snap = snapshot.build(config.load(data_dir), NOW)
    assert [r["op"] for r in bridge.calls] == ["find"] and not osascript
    assert any(r["source"] == "calendar" for r in snap["records"])


def test_setup_offers_the_builtin_reader_without_almanac(data_dir, mac):
    first = view(data_dir)
    assert (first["availability"], first["reader"], first["builtin"]) == ("absent", "almanac", "available")
    assert first["sources"]["calendar"]["block"] == "unavailable"       # nothing changes until the owner chooses
    setup.switch_reader(data_dir, "builtin", first)
    assert json.loads(config.path(data_dir).read_text()) == {"schema": config.SCHEMA, "apple_reader": "builtin"}
    chosen = view(data_dir)
    assert chosen["reader"] == "builtin"
    assert {s: chosen["sources"][s]["block"] for s in setup.SOURCES} == {
        "calendar": None, "reminders": None, "travel": "needs_calendar"}
    for source in ("calendar", "reminders"):
        setup.change(data_dir, source, True, view(data_dir))
    assert view(data_dir)["sources"]["travel"]["block"] == "unavailable"   # Apple Maps travel still needs Almanac
    cfg = config.load(data_dir)
    assert cfg["apple_reader"] == "builtin" and config.enabled(cfg, "calendar") and config.enabled(cfg, "reminders")


def test_switching_keeps_sources_and_refuses_what_cannot_apply(data_dir, mac, monkeypatch):
    config.path(data_dir).write_text(json.dumps({"calendar": {"enabled": True, "lanes": {"Home Example": "personal"}}}))
    before = view(data_dir)
    with pytest.raises(ps.SetupError):
        setup.switch_reader(data_dir, "almanac", before)                 # already Almanac
    with pytest.raises(ps.SetupError):
        setup.switch_reader(data_dir, "builtin", {**before, "revision": "0" * 64})   # stale review
    setup.switch_reader(data_dir, "builtin", before)
    doc = json.loads(config.path(data_dir).read_text())
    assert doc == {"calendar": {"enabled": True, "lanes": {"Home Example": "personal"}}, "apple_reader": "builtin"}
    with pytest.raises(ps.SetupError):
        setup.switch_reader(data_dir, "almanac", view(data_dir))         # Almanac is not on this Mac
    monkeypatch.setattr(almanac, "app_path", lambda *a: "synthetic.app")
    setup.switch_reader(data_dir, "almanac", view(data_dir))
    assert json.loads(config.path(data_dir).read_text())["apple_reader"] == "almanac"
    custom = {"almanac": {"app": "/custom/Almanac.app"}, "calendar": {"enabled": True}}
    config.path(data_dir).write_text(json.dumps(custom))
    raw = config.path(data_dir).read_bytes()
    with pytest.raises(ps.SetupError):
        setup.switch_reader(data_dir, "builtin", view(data_dir))         # a custom setup is never replaced
    assert config.path(data_dir).read_bytes() == raw


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_builtin_reader_is_mac_only(data_dir, monkeypatch, platform):
    monkeypatch.setattr(setup, "sys", SimpleNamespace(platform=platform))
    v = view(data_dir)
    assert v["builtin"] == "unsupported"
    with pytest.raises(ps.SetupError):
        setup.switch_reader(data_dir, "builtin", v)
    assert not config.path(data_dir).exists()
