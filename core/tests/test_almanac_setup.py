"""Choices to actual snapshot, with a fake read-only bridge and no live tools."""
import json
from types import SimpleNamespace

import pytest

from collector_helpers import NOW, FakeAlmanac, load
from ruby import almanac_setup as setup, provider_setup as ps, snapshot
from ruby.collectors import almanac, config, travel
from test_setup5 import host


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(setup, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(almanac, "app_path", lambda: "synthetic.app")
    monkeypatch.setattr(almanac, "make_runner", lambda *a, **kw: pytest.fail("no discovery reads"))


def toggle(data, source, enabled=True):
    setup.change(data, source, enabled, setup.inspect(data, "tasks" in ps.load(data)))


@pytest.mark.parametrize("platform", ["linux", "win32", "darwin"])
def test_no_application(data_dir, monkeypatch, platform):
    monkeypatch.setattr(setup, "sys", SimpleNamespace(platform=platform))
    calls = []
    monkeypatch.setattr(almanac, "app_path", lambda: calls.append(True))
    assert setup.inspect(data_dir, False)["availability"] == ("absent" if platform == "darwin" else "unsupported")
    assert calls == ([True] if platform == "darwin" else [])
    with pytest.raises(ps.SetupError):
        toggle(data_dir, "calendar")
    assert not list(data_dir.iterdir())


@pytest.mark.parametrize("doc,source,reason", [
    ({"calendar": {"provider": "hermes", "connector_lane": "work", "account": "sample"}},
     "calendar", "calendar_conflict"),
    ({"todoist": {}}, "reminders", "tasks_conflict"),
    ({"calendar": {}, "travel": {"enabled": False}}, "travel", "legacy_travel"),
    ({"almanac": {"app": "/custom"}}, "calendar", "unavailable"),
    ({"firewall": {"environment": "demo"}}, "calendar", "demo"),
    ({}, "travel", "needs_calendar"),
])
def test_no_replacement(data_dir, mac, doc, source, reason):
    path = config.path(data_dir)
    path.write_text(json.dumps(doc))
    before = path.read_bytes()
    row = setup.inspect(data_dir, False)["sources"][source]
    assert not row["enabled"] and row["block"] == reason
    with pytest.raises(ps.SetupError):
        toggle(data_dir, source)
    assert path.read_bytes() == before


def test_example_null_overrides_still_detect_and_preserve_mappings(data_dir, mac):
    path = config.path(data_dir)
    doc = {"almanac": {"app": None, "bridge_dir": None},
           "calendar": {"enabled": False, "lanes": {"Example": "ignore"}}}
    path.write_text(json.dumps(doc))
    assert setup.inspect(data_dir, False)["availability"] == "detected"
    toggle(data_dir, "calendar")
    doc["calendar"]["enabled"] = True
    assert json.loads(path.read_text()) == doc


def test_stale_and_invalid(data_dir, mac):
    preview = setup.inspect(data_dir, False)
    path = config.path(data_dir)
    for raw in ('{"_note":1}', '{"calendar":{},"calendar":{}}', '{'):
        path.write_text(raw)
        with pytest.raises(ps.SetupError):
            setup.change(data_dir, "calendar", True, preview)
        assert path.read_text() == raw


@pytest.mark.parametrize("source,other", [("todoist", "reminders"), ("reminders", "todoist")])
def test_resume_one_legacy_source(data_dir, source, other, monkeypatch):
    from test_setup5 import cli
    monkeypatch.setattr(setup, "availability", lambda: pytest.fail("manual resume must not need a Mac"))
    config.path(data_dir).write_text('{"reminders": {}, "todoist": {}}')
    ps.select(data_dir, host(), "tasks", "boardly", now=NOW)
    ps.disconnect(data_dir, "tasks")
    assert not any(config.enabled(config.load(data_dir), s) for s in (source, other))
    assert cli(data_dir, "resume-collector", source) == (0, {"result": "resumed", "source": source})
    cfg = config.load(data_dir)
    assert config.enabled(cfg, source) and not config.enabled(cfg, other)
    assert cli(data_dir, "resume-collector", other)[1]["error"] == "tasks_conflict"
    assert not config.enabled(config.load(data_dir), other)


@pytest.mark.parametrize("raw", [
    pytest.param('{"calendar":{},"calendar":{}}', id="duplicate"),
    pytest.param('{"reminders":{}}' + ' ' * 262144, id="oversized"),
    pytest.param('{"timeouts_s":{"calendar":1e999}}', id="overflow"),
    pytest.param('{"travel":{"osrm":null}}', id="null-routing"),
    pytest.param('{"travel":{"osrm":{"lanes":null}}}', id="null-lanes"),
    pytest.param('{"travel":{"osrm":{"lanes":[{}]}}}', id="object-lane"),
    pytest.param('{"travel":{"osrm":{"enabled":"false"}}}', id="string-flag"),
])
def test_runtime_and_choices_refuse_ambiguous_settings(data_dir, raw):
    config.path(data_dir).write_text(raw)
    with pytest.raises(config.ConfigError):
        config.load(data_dir)
    assert all(row["block"] == "settings_invalid" for row in setup.inspect(data_dir, False)["sources"].values())


def test_unparsed_routing_flag_never_sends_locations():
    from test_collectors_travel import HOME, cfg, run
    for flag in ("false", "true", 1, None):
        _, _, geo, route = run(cfg(enabled=flag, home_coords=HOME), {})
        assert not geo.calls and not route.calls
    with pytest.raises(config.ConfigError):
        config.parse({"timeouts_s": {"calendar": float("inf")}})


def test_no_resume(data_dir, mac):
    toggle(data_dir, "reminders")
    ps.select(data_dir, host(), "tasks", "boardly", now=NOW)
    ps.disconnect(data_dir, "all")
    assert not config.enabled(config.load(data_dir), "reminders")
    toggle(data_dir, "calendar")
    assert not config.enabled(config.load(data_dir), "reminders")
    toggle(data_dir, "reminders")
    assert config.enabled(config.load(data_dir), "reminders")


def test_legacy_travel_denial_and_omissions_never_geocode():
    from test_collectors_travel import HOME, cfg, run
    for reply in (almanac.AlmanacError("no_access"), {"items": [], "truncated": True}, {"items": []}):
        res, _, geo, route = run(cfg(home_coords=HOME), {"travel": reply})
        assert not geo.calls and not route.calls
        if isinstance(reply, Exception):
            assert res.coverage["error"] == "almanac_no_access"
        elif reply.get("truncated"):
            assert res.coverage["error"] == "truncated"
    res, _, geo, _ = run(cfg(lanes=["work"], home_coords=HOME), {})
    assert not geo.calls
    res, alm, _, _ = run({"horizon_h": 193}, {})
    assert not alm.calls and res.coverage["error"] == "invalid_window"


def test_bridge_dates_and_virtual_locations():
    from ruby.collectors import calendar
    for location in ("Zoom", "Teams meeting", "online", "virtual", "remote"):
        assert calendar.is_virtual(location)
    event = {"id": "sample", "allDay": True, "startDate": "2026-11-23", "endDate": "2026-11-24",
             "start": "2026-11-22T15:00:00Z", "end": "2026-11-24T15:00:00Z"}
    bridge = FakeAlmanac({"find": {"events": [event]}})
    record, = calendar.collect({}, NOW, almanac=bridge).records
    assert record["occurrence"] == event["start"]
    assert (record["start_date"], record["end_date"]) == (event["startDate"], event["endDate"])


def test_reminder_coverage():
    from ruby.collectors import reminders
    rows = [{"id": str(i), "due": "2026-11-23", "notes": "private"} for i in range(200)]
    for total, limit, partial in [(200, 200, False), (201, 200, True), (200, 100, True)]:
        bridge = FakeAlmanac({"reminders": {"reminders": rows, "total": total}})
        result = reminders.collect({"limit": limit}, NOW, almanac=bridge)
        assert len(result.records) == limit and "private" not in str(result.records)
        assert bool(result.coverage["error"]) is partial


def test_snapshot_success_denial_disconnect(data_dir, mac, monkeypatch):
    bridge = FakeAlmanac({"find": load("almanac_find.json"), "reminders": load("almanac_reminders.json"),
                          "travel": load("almanac_travel_window.json")})
    monkeypatch.setattr(snapshot, "make_runner", lambda *a, **kw: bridge)
    external = []
    monkeypatch.setattr(travel, "Nominatim", lambda *_: lambda *a, **kw: external.append("geocode"))
    monkeypatch.setattr(travel, "make_osrm_route", lambda *_: lambda *a, **kw: external.append("route"))
    for source in setup.SOURCES:
        toggle(data_dir, source)
    assert not bridge.calls
    cfg = config.load(data_dir)
    assert cfg["travel"]["osrm"]["enabled"] is False
    snap = snapshot.build(cfg, NOW)
    assert sorted(r["op"] for r in bridge.calls) == ["find", "reminders", "travel"]
    assert {"calendar", "reminders", "almanac_travel"} <= {r["source"] for r in snap["records"]}
    assert all(r["lane"] == "work" for r in snap["records"])
    bridge.answers["travel"] = almanac.AlmanacError("denied")
    assert any(c["error"] == "almanac_denied" for c in snapshot.build(cfg, NOW)["coverage"])
    for op in ("find", "reminders"):
        bridge.answers[op] = almanac.AlmanacError("denied")
    bridge.calls.clear()
    snap = snapshot.build(cfg, NOW)
    assert snap["skip_tick"] and not snap["records"] and not external
    assert {c["source"]: c["error"] for c in snap["coverage"]} == {
        "calendar": "denied", "travel": "calendar_unavailable", "reminders": "denied"}
    assert sorted(r["op"] for r in bridge.calls) == ["find", "reminders"]
    monkeypatch.setattr(almanac, "app_path", lambda: None)
    toggle(data_dir, "calendar", False)
    bridge.calls.clear()
    snapshot.build(config.load(data_dir), NOW)
    assert [r["op"] for r in bridge.calls] == ["reminders"]
    toggle(data_dir, "reminders", False)
    assert not snapshot.build(config.load(data_dir), NOW)["coverage"]
