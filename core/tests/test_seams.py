"""Synthetic acceptance tests for public Ruby harness seams."""
from __future__ import annotations

import json
import sqlite3

import pytest

from collector_helpers import ACC_BIZ, ACC_HOME, ACC_WORK, NOW, build_mail_db
from ruby import snapshot
from ruby.collectors import config as ccfg

SCHEMA = "ruby-collectors/v1"


def test_config_accepts_absolute_almanac_json_dir(tmp_path):
    cfg = ccfg.parse({"schema": SCHEMA, "almanac": {"json_dir": str(tmp_path)}})
    assert cfg["almanac"]["json_dir"] == str(tmp_path)


@pytest.mark.parametrize("value", ["relative/path", 7, None, [], True])
def test_config_rejects_invalid_almanac_json_dir(value):
    with pytest.raises(ccfg.ConfigError, match=r"almanac\.json_dir"):
        ccfg.parse({"schema": SCHEMA, "almanac": {"json_dir": value}})


def _almanac_cfg(json_dir, *, calendar=True, reminders=True):
    doc = {"schema": SCHEMA, "almanac": {"json_dir": str(json_dir)}}
    if calendar:
        doc["calendar"] = {"lanes": {"Synthetic calendar": "personal"}, "horizon_h": 24}
    if reminders:
        doc["reminders"] = {"lists": {"Synthetic list": "personal"}, "horizon_h": 48}
    return ccfg.parse(doc)


def _isolate_almanac(monkeypatch):
    # A RED run must never consult the host's installed Almanac app or personal calendars.
    monkeypatch.setattr("ruby.collectors.almanac.app_path", lambda app=None: None)
    monkeypatch.setattr("ruby.collectors.almanac.subprocess.run", lambda *a, **k: pytest.fail("unexpected subprocess"))


def test_json_almanac_runner_feeds_calendar_and_reminders_through_snapshot(tmp_path, monkeypatch):
    _isolate_almanac(monkeypatch)
    (tmp_path / "find.json").write_text(json.dumps({
        "ok": True,
        "start": "2026-11-23T00:00:00-05:00",
        "end": "2026-11-24T09:00:00-05:00",
        "total": 5,
        "truncated": False,
        "events": [
            {"id": "event-before", "start": "2026-11-22T23:59:00-05:00", "end": "2026-11-22T23:59:30-05:00",
             "title": "Invented outside event", "calendar": "Synthetic calendar"},
            {"id": "event-overlap", "start": "2026-11-22T23:30:00-05:00", "end": "2026-11-23T00:30:00-05:00",
             "title": "Invented boundary overlap", "calendar": "Synthetic calendar"},
            {"id": "event-at-start", "start": "2026-11-23T00:00:00-05:00", "end": "2026-11-23T00:30:00-05:00",
             "title": "Invented start boundary event", "calendar": "Synthetic calendar"},
            {"id": "event-inside", "start": "2026-11-23T10:00:00-05:00", "end": "2026-11-23T10:30:00-05:00",
             "title": "Invented calendar event", "calendar": "Synthetic calendar"},
            {"id": "event-at-end", "start": "2026-11-24T09:00:00-05:00", "end": "2026-11-24T09:30:00-05:00",
             "title": "Invented end-boundary event", "calendar": "Synthetic calendar"},
        ],
    }))
    (tmp_path / "reminders.json").write_text(json.dumps({
        "ok": True,
        "reminders": [{"id": "reminder-1", "title": "Invented reminder", "due": "2026-11-23T12:00:00-05:00",
                       "list": "Synthetic list", "completed": False}],
    }))

    snap = snapshot.build(_almanac_cfg(tmp_path), NOW)
    coverage = {item["source"]: item for item in snap["coverage"]}
    assert coverage["calendar"]["ok"] is True
    assert coverage["reminders"]["ok"] is True
    assert {r["title"] for r in snap["records"] if r["source"] == "calendar"} == {
        "Invented boundary overlap", "Invented start boundary event", "Invented calendar event",
    }
    assert [r["title"] for r in snap["records"] if r["source"] == "reminders"] == ["Invented reminder"]
    assert snap["skip_tick"] is False


def test_json_almanac_missing_file_becomes_calendar_coverage_failure(tmp_path, monkeypatch):
    _isolate_almanac(monkeypatch)
    snap = snapshot.build(_almanac_cfg(tmp_path, reminders=False), NOW)
    assert snap["skip_tick"] is True
    assert {item["source"]: item for item in snap["coverage"]}["calendar"] == {
        "source": "calendar", "ok": False, "error": "json_missing", "n": 0,
    }


def test_json_almanac_malformed_file_becomes_reminders_coverage_failure(tmp_path, monkeypatch):
    _isolate_almanac(monkeypatch)
    (tmp_path / "reminders.json").write_text("not-json")
    snap = snapshot.build(_almanac_cfg(tmp_path, calendar=False), NOW)
    assert {item["source"]: item for item in snap["coverage"]}["reminders"] == {
        "source": "reminders", "ok": False, "error": "json_invalid", "n": 0,
    }


def test_json_almanac_runner_loads_travel_document_without_process(tmp_path, monkeypatch):
    from ruby.collectors.almanac import make_runner

    _isolate_almanac(monkeypatch)
    doc = {"ok": True, "items": [{"event": {"id": "synthetic-event"}, "travel": None, "reason": "not_estimated"}]}
    (tmp_path / "travel.json").write_text(json.dumps(doc))
    result = make_runner(json_dir=tmp_path)({"op": "travel", "start": "2026-11-23T00:00:00-05:00",
                                             "end": "2026-11-24T00:00:00-05:00", "limit": 25}, timeout=1)
    assert result == doc


def test_config_accepts_and_normalizes_loopback_base_urls():
    todo = ccfg.parse({"schema": SCHEMA, "todoist": {"base_url": "http://localhost:8123/sim"}})
    wx = ccfg.parse({"schema": SCHEMA, "weather": {"base_url": "https://[::1]:8124/v1/forecast"}})
    ipv4 = ccfg.parse({"schema": SCHEMA, "weather": {"base_url": "http://127.0.0.1:8125/forecast"}})
    assert todo["todoist"]["base_url"] == "http://localhost:8123/sim/"
    assert wx["weather"]["base_url"] == "https://[::1]:8124/v1/forecast"
    assert ipv4["weather"]["base_url"] == "http://127.0.0.1:8125/forecast"


@pytest.mark.parametrize("section,value", [
    ("todoist", "https://public.example.invalid/api/"),
    ("todoist", "http://127.0.0.2:8000/"),
    ("todoist", "http://2130706433:8000/"),
    ("todoist", "http://0x7f000001:8000/"),
    ("todoist", "http://0177.0.0.1:8000/"),
    ("todoist", "ftp://localhost:8000/api/"),
    ("todoist", 42),
    ("todoist", None),
    ("weather", "http://192.0.2.10:8000/forecast"),
    ("weather", "http://localhost.evil.invalid/forecast"),
    ("weather", "http://localhost./forecast"),
    ("weather", "http://127.1:8000/forecast"),
    ("weather", "http://127.0.0.1.:8000/forecast"),
    ("weather", "http://local\nhost:8000/forecast"),
    ("weather", "http://user@localhost:8000/forecast"),
    ("weather", "https://localhost:bad/forecast"),
    ("weather", []),
    ("weather", True),
])
def test_config_rejects_invalid_loopback_base_urls(section, value):
    with pytest.raises(ccfg.ConfigError, match=rf"{section}\.base_url"):
        ccfg.parse({"schema": SCHEMA, section: {"base_url": value}})


def test_todoist_collector_uses_configured_base_for_v1_and_v2_fallback():
    from collector_helpers import FakeHTTP, load
    from ruby.collectors import todoist

    cfg = ccfg.parse({"schema": SCHEMA, "todoist": {"base_url": "http://127.0.0.1:8173/ruby"}})["todoist"]
    base = cfg["base_url"]
    http = FakeHTTP({
        base + "api/v1/projects": (200, load("todoist_v1_projects.json")),
        base + "api/v1/tasks/filter": (200, load("todoist_v1_tasks.json")),
    })
    result = todoist.collect(cfg, NOW, http=http, env={"TODOIST_API_KEY": "synthetic-token"})
    assert result.coverage["ok"] is True
    assert http.calls[0][0] == base + "api/v1/projects?limit=200"
    assert http.calls[1][0].startswith(base + "api/v1/tasks/filter?")

    fallback_base = "https://[::1]:8174/sim/"
    cfg = ccfg.parse({"schema": SCHEMA, "todoist": {"base_url": fallback_base}})["todoist"]
    http = FakeHTTP({
        fallback_base + "api/v1/": (410, {}),
        fallback_base + "rest/v2/projects": (200, load("todoist_v1_projects.json")["results"]),
        fallback_base + "rest/v2/tasks": (200, load("todoist_v1_tasks.json")["results"]),
    })
    result = todoist.collect(cfg, NOW, http=http, env={"TODOIST_API_KEY": "synthetic-token"})
    assert result.coverage["ok"] is True
    assert any(url.startswith(fallback_base + "rest/v2/tasks?") for url, _ in http.calls)
    assert all(url.startswith(fallback_base) for url, _ in http.calls)


def test_weather_collector_uses_configured_base_url():
    from collector_helpers import FakeHTTP, load
    from ruby.collectors import weather

    cfg = ccfg.parse({"schema": SCHEMA, "weather": {
        "lat": 10.0, "lon": 20.0, "base_url": "http://localhost:8175/fake/forecast",
    }})["weather"]
    http = FakeHTTP({cfg["base_url"]: (200, load("open_meteo_hourly.json"))})
    result = weather.collect(cfg, NOW, http=http)
    assert result.coverage["ok"] is True
    assert http.calls[0][0].startswith(cfg["base_url"] + "?")
    assert "latitude=10.0" in http.calls[0][0] and "longitude=20.0" in http.calls[0][0]


def _seed_mail_home(mail_home, accounts_db):
    mail_home = mail_home / "V12" / "MailData"
    mail_home.mkdir(parents=True)
    index = build_mail_db(mail_home / "Envelope Index")
    accounts_db.parent.mkdir(parents=True)
    conn = sqlite3.connect(accounts_db)
    conn.execute("CREATE TABLE ZACCOUNT (Z_PK INTEGER PRIMARY KEY, ZIDENTIFIER TEXT, ZACCOUNTDESCRIPTION TEXT, "
                 "ZUSERNAME TEXT, ZPARENTACCOUNT INTEGER)")
    conn.executemany("INSERT INTO ZACCOUNT VALUES (?,?,?,?,?)", [
        (1, ACC_HOME, "Home Mail Example", "me@home.example", None),
        (2, ACC_BIZ, "Biz Mail Example", "me@biz.example", None),
        (3, ACC_WORK, "Work Mail Example", "me@work.example", None),
    ])
    conn.commit()
    conn.close()
    return index


def _mail_config(**paths):
    return ccfg.parse({"schema": SCHEMA, "mail": {
        "accounts": {"Home Mail Example": "personal", "Biz Mail Example": "business",
                     "Work Mail Example": "work"},
        "bodies": {"enabled": False},
        "unmapped_lane": "work",
        **paths,
    }})["mail"]


def test_config_accepts_absolute_mail_paths(tmp_path):
    cfg = _mail_config(mail_home=str(tmp_path / "Mail"), accounts_db=str(tmp_path / "Accounts4.sqlite"))
    assert cfg["mail_home"] == str(tmp_path / "Mail")
    assert cfg["accounts_db"] == str(tmp_path / "Accounts4.sqlite")


@pytest.mark.parametrize("key,value", [
    ("mail_home", "relative/Mail"),
    ("mail_home", 7),
    ("mail_home", None),
    ("accounts_db", "relative/Accounts4.sqlite"),
    ("accounts_db", []),
    ("accounts_db", True),
])
def test_config_rejects_invalid_mail_paths(key, value):
    with pytest.raises(ccfg.ConfigError, match=rf"mail\.{key}"):
        ccfg.parse({"schema": SCHEMA, "mail": {key: value}})


def test_mail_collector_honors_configured_mail_home_and_accounts_db(tmp_path, monkeypatch):
    from ruby.collectors import mail

    mail_home = tmp_path / "configured-mail-home" / "Library" / "Mail"
    accounts_db = tmp_path / "configured-accounts" / "Accounts4.sqlite"
    _seed_mail_home(mail_home, accounts_db)
    blocked = tmp_path / "blocked-defaults"
    monkeypatch.setattr(mail, "MAIL_HOME", blocked / "Mail")
    monkeypatch.setattr(mail, "ACCOUNTS_DB", blocked / "Accounts4.sqlite")
    monkeypatch.setenv("HOME", str(tmp_path / "different-home"))

    result = mail.collect(_mail_config(mail_home=str(mail_home), accounts_db=str(accounts_db)), NOW)
    record = next(item for item in result.records if item["ref"] == "mail:10")
    assert record["account"] == "Home Mail Example"
    assert record["lane"] == "personal"
    assert result.coverage["ok"] is True


def test_mail_default_paths_resolve_home_at_collection_time(tmp_path, monkeypatch):
    from ruby.collectors import mail

    home = tmp_path / "changed-home"
    home_mail = home / "Library" / "Mail"
    accounts_db = home / "Library" / "Accounts" / "Accounts4.sqlite"
    _seed_mail_home(home_mail, accounts_db)
    blocked = tmp_path / "blocked-import-time-paths"
    monkeypatch.setattr(mail, "MAIL_HOME", blocked / "Mail")
    monkeypatch.setattr(mail, "ACCOUNTS_DB", blocked / "Accounts4.sqlite")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # Path.home() on Windows

    result = mail.collect(_mail_config(), NOW)
    record = next(item for item in result.records if item["ref"] == "mail:10")
    assert record["account"] == "Home Mail Example"
    assert result.coverage["ok"] is True


def test_paths_set_ramp_stamps_config_and_appends_history(tmp_path):
    from ruby import paths

    now = NOW
    result = paths.set_ramp(tmp_path, "ceiling", by="synthetic-test", now=now)
    assert result["ramp"] == "ceiling"
    assert result["ramp_set_by"] == "synthetic-test"
    assert result["ramp_set_at"] == now.isoformat(timespec="seconds")
    assert result["ramp_set_via"] == "rubyctl"
    history = [json.loads(line) for line in (tmp_path / "mode-history.jsonl").read_text().splitlines()]
    assert history == [{"at": now.isoformat(timespec="seconds"), "ramp": "ceiling", "by": "synthetic-test",
                        "via": "rubyctl"}]


def test_paths_set_ramp_rejects_invalid_ramp(tmp_path):
    from ruby import paths

    with pytest.raises(paths.ConfigError, match="ramp must be one of"):
        paths.set_ramp(tmp_path, "unlisted", by="synthetic-test", now=NOW)
    assert not (tmp_path / "config.json").exists()
    assert not (tmp_path / "mode-history.jsonl").exists()

