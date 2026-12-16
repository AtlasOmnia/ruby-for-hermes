"""W3 clocks3: the remaining local user-time consumers follow the day shape in force (``schedule.current_zone``).

Each test runs the real function twice or more: outside any scope (legacy America/New_York, unchanged) and inside a
``schedule.scoped`` v4 ``hours`` block naming another IANA zone (Tokyo / Kolkata / London / Kiritimati), plus DST
cases. Explicit source offsets and UTC instants must stay the same instant; only the local wall clock changes.
Synthetic data only: injected fake reads / HTTP, invented mail stores, tmp data dirs. No network, no process TZ.
"""
from __future__ import annotations

import copy
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from collector_helpers import ACCOUNTS, NOW, FakeHTTP, build_mail_db, load
from ruby import (commitments, controls, google_agenda, hours as H, intake, mail_triage as mt, planning_dates,
                  planning_gaps, planning_learn, planning_outlook, prompt, schedule, store, tick, wake)
from ruby.collectors import gmail, google_calendar as gc, mail, private_agenda, todoist, weather

UTC = timezone.utc
NY = ZoneInfo("America/New_York")


def hours_block(tz):
    return {"timezone": tz, "days": {d: {"start": "00:00", "end": "24:00"} for d in H.DAYS},
            "evening_from": "19:00", "quiet_extra": [], "busy_suppression": False}


def zone(tz):
    return schedule.scoped(hours_block(tz))


@pytest.fixture(autouse=True)
def no_leak(monkeypatch):
    monkeypatch.delenv("TZ", raising=False)
    monkeypatch.setenv("RUBY_NO_NETWORK", "1")
    yield
    assert schedule.get_shape() is None, "a zone scope leaked out of the test"


def same_instant(a: str, b: str) -> bool:
    return datetime.fromisoformat(a) == datetime.fromisoformat(b)


class FakeRead:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, tool, arguments, *, account, timeout):
        self.calls.append(copy.deepcopy(arguments))
        ans = self.answers.pop(0) if self.answers else None
        return copy.deepcopy(ans)


# ---------------------------------------------------------------- calendar collectors and agenda requests

GC_CFG = {"lanes": {}, "accounts": {}, "unmapped_lane": "work", "horizon_h": 24, "limit": 300, "provider": "hermes",
          "account": "acct-example", "connector_lane": "personal", "timeout_s": 30}


def gc_page(*items):
    return {"kind": "calendar#events", "items": list(items)}


def gc_event(eid, start, end):
    return {"id": eid, "status": "confirmed", "summary": f"Title {eid}", "start": start, "end": end}


def gc_run(now, *items):
    read = FakeRead(gc_page(*items))
    res = gc.collect(dict(GC_CFG), now, read=read)
    return {r["event_id"]: r for r in res.records}, read.calls[0]


def test_google_calendar_timed_all_day_and_request_zone_follow_scope():
    items = (gc_event("utc", {"dateTime": "2026-11-23T20:00:00Z"}, {"dateTime": "2026-11-23T21:00:00Z"}),
             gc_event("day", {"date": "2026-11-24"}, {"date": "2026-11-25"}))
    ny, ny_args = gc_run(NOW, *items)
    assert ny["utc"]["start"] == "2026-11-23T15:00:00-05:00" and ny_args["timeZone"] == "America/New_York"
    assert ny["day"]["start"] == "2026-11-24T00:00:00-05:00" and ny["day"]["end"] == "2026-11-25T00:00:00-05:00"
    with zone("Asia/Tokyo"):
        tk, tk_args = gc_run(NOW, *items)
    assert tk_args["timeZone"] == "Asia/Tokyo"
    assert tk["utc"]["start"] == "2026-11-24T05:00:00+09:00" and same_instant(tk["utc"]["start"], ny["utc"]["start"])
    # an all-day date is a calendar fact: same date, the user's own midnight
    assert tk["day"]["start"] == "2026-11-24T00:00:00+09:00" and tk["day"]["end"] == "2026-11-25T00:00:00+09:00"
    assert tk_args["timeMin"].endswith("+09:00") and tk_args["timeMax"].endswith("+09:00")


def test_google_calendar_all_day_across_london_dst():
    items = (gc_event("d", {"date": "2026-03-29"}, {"date": "2026-03-30"}),)
    with zone("Europe/London"):
        got, args = gc_run(datetime(2026, 3, 29, 9, tzinfo=UTC), *items)
    assert got["d"]["start"] == "2026-03-29T00:00:00+00:00" and got["d"]["end"] == "2026-03-30T00:00:00+01:00"
    assert args["timeZone"] == "Europe/London"


@pytest.mark.parametrize("mod", [private_agenda, google_agenda])
def test_agenda_fetch_requests_the_users_zone(mod):
    start, end = datetime(2026, 11, 23, 14, tzinfo=UTC), datetime(2026, 11, 24, 14, tzinfo=UTC)
    read = FakeRead({"items": []})
    try:
        mod._fetch(read, "acct", 30.0, 10, start, end)
    except Exception:  # noqa: BLE001 — only the request arguments matter here
        pass
    assert read.calls[0]["timeZone"] == "America/New_York" and read.calls[0]["timeMin"] == "2026-11-23T09:00:00-05:00"
    read = FakeRead({"items": []})
    with zone("Asia/Kolkata"):
        try:
            mod._fetch(read, "acct", 30.0, 10, start, end)
        except Exception:  # noqa: BLE001
            pass
    assert read.calls[0]["timeZone"] == "Asia/Kolkata"
    assert read.calls[0]["timeMin"] == "2026-11-23T19:30:00+05:30" and read.calls[0]["timeMax"].endswith("+05:30")


# ---------------------------------------------------------------- mail (Gmail, Envelope Index, triage)

GM_CFG = {"accounts": {}, "unmapped_lane": "work", "since_h": 24, "limit": 200,
          "bodies": {"enabled": True, "per_message_chars": 2000, "total_chars": 20000, "max_messages": 50},
          "provider": "hermes", "account": "acct-synthetic-1", "connector_lane": "personal", "timeout_s": 10}


def gm_msg():
    return {"messageId": "m1", "threadId": "t1", "subject": "Dinner?", "sender": "A Friend <friend@pals.example>",
            "to": "Me <me@home.example>", "messageTimestamp": "2026-11-23T12:00:00Z", "labelIds": ["INBOX", "UNREAD"],
            "messageText": "body", "preview": {"body": "p", "subject": "Dinner?"}, "payload": None,
            "attachmentList": []}


def test_gmail_received_is_shown_on_the_users_clock():
    ny = gmail.collect(GM_CFG, NOW, read=FakeRead({"messages": [gm_msg()]})).records[0]["received"]
    with zone("Asia/Tokyo"):
        tk = gmail.collect(GM_CFG, NOW, read=FakeRead({"messages": [gm_msg()]})).records[0]["received"]
    assert ny == "2026-11-23T07:00:00-05:00" and tk == "2026-11-23T21:00:00+09:00" and same_instant(ny, tk)


def test_mail_collector_received_on_the_users_clock(tmp_path):
    db = build_mail_db(tmp_path / "Envelope Index")
    cfg = {"accounts": {"Home Mail Example": "personal", "me@biz.example": "business", "Work Mail Example": "work"},
           "unmapped_lane": "work", "since_h": 24, "limit": 100}

    def run():
        res = mail.collect(cfg, NOW, open_index=lambda: mail.connect_ro(db), accounts=lambda u: ACCOUNTS,
                           load_body=lambda rowid, url: None)
        return {r["ref"]: r["received"] for r in res.records}

    ny = run()
    with zone("Asia/Kolkata"):
        ist = run()
    assert set(ny) == set(ist) and ny["mail:10"] == "2026-11-23T07:00:00-05:00"
    assert ist["mail:10"] == "2026-11-23T17:30:00+05:30"
    assert all(same_instant(ny[k], ist[k]) for k in ny)


def test_mail_triage_received_on_the_users_clock(tmp_path):
    from test_mail_triage import BUSINESS, NOW as T_NOW, PERSONAL, build_world
    mail_home, acc = build_world(tmp_path / "Library")
    stores = mt.default_stores({}, mail_home, acc)
    opts = mt.parse_options([PERSONAL], [BUSINESS], use_model=False, excerpts=True)

    def run():
        doc = mt.run(opts, now=T_NOW, open_index=stores[0], accounts_fn=stores[1], load_body=stores[2], mapping={})
        return sorted(it["received"] for it in doc["items"])

    ny = run()
    with zone("Asia/Tokyo"):
        tk = run()
    assert ny and all(r.endswith("-05:00") for r in ny) and all(r.endswith("+09:00") for r in tk)
    assert [datetime.fromisoformat(a) for a in ny] == [datetime.fromisoformat(b) for b in tk]


# ---------------------------------------------------------------- weather blocks

def test_weather_blocks_start_on_the_users_hours():
    def run():
        http = FakeHTTP({"https://api.open-meteo.com/v1/forecast": (200, load("open_meteo_hourly.json"))})
        return [r["block_start"] for r in weather.collect({"lat": 1.0, "lon": 2.0, "hours": 24, "block_h": 3}, NOW,
                                                          http=http).records]

    ny = run()
    with zone("Asia/Tokyo"):
        tk = run()
    with zone("Asia/Kolkata"):
        ist = run()
    assert ny[0] == "2026-11-23T09:00:00-05:00"
    assert tk[0] == "2026-11-23T21:00:00+09:00" and ist[0] == "2026-11-23T18:00:00+05:30"
    for blocks, suffix in ((tk, "+09:00"), (ist, "+05:30")):
        assert all(b.endswith(suffix) and datetime.fromisoformat(b).hour % 3 == 0 for b in blocks)


# ---------------------------------------------------------------- floating (naive) times and date-only facts

def test_todoist_floating_due_is_the_users_wall_clock_explicit_offsets_kept():
    floating, explicit = {"datetime": "2026-11-24T09:00:00"}, {"datetime": "2026-11-24T09:00:00Z"}
    assert todoist.parse_due(floating)[0].isoformat() == "2026-11-24T09:00:00-05:00"
    with zone("Asia/Tokyo"):
        f, _ = todoist.parse_due(floating)
        e, _ = todoist.parse_due(explicit)
    assert f.isoformat() == "2026-11-24T09:00:00+09:00"
    assert e.isoformat() == "2026-11-24T18:00:00+09:00" and e == datetime(2026, 11, 24, 9, tzinfo=UTC)
    # date-only overdue is judged on the user's date: NY Mon 15:00 = Tokyo Tue 05:00
    now = datetime(2026, 11, 23, 20, tzinfo=UTC)
    assert todoist.in_window(date(2026, 11, 23), False, now, 24) == (True, False)
    with zone("Asia/Tokyo"):
        assert todoist.in_window(date(2026, 11, 23), False, now, 24) == (True, True)


def test_todoist_floating_due_in_london_spring_gap_keeps_legacy_resolution():
    # legacy rule (unchanged): a non-existent floating wall time keeps fold=0, i.e. the pre-gap offset, unnormalized
    ny, _ = todoist.parse_due({"datetime": "2026-03-08T02:30:00"})
    assert ny.isoformat() == "2026-03-08T02:30:00-05:00" and schedule.to_utc(ny) == datetime(2026, 3, 8, 7, 30,
                                                                                               tzinfo=UTC)
    with zone("Europe/London"):
        got, _ = todoist.parse_due({"datetime": "2026-03-29T01:30:00"})
    assert got.isoformat() == "2026-03-29T01:30:00+00:00" and schedule.to_utc(got) == datetime(2026, 3, 29, 1, 30,
                                                                                                 tzinfo=UTC)


def test_intake_floating_due_is_stored_as_the_users_instant():
    assert intake._due("2026-11-24T09:00:00") == "2026-11-24T14:00:00+00:00"
    with zone("Asia/Tokyo"):
        assert intake._due("2026-11-24T09:00:00") == "2026-11-24T00:00:00+00:00"
        assert intake._due("2026-11-24T09:00:00Z") == "2026-11-24T09:00:00+00:00"
        assert intake._due("2026-11-24") == "2026-11-24"


def test_planning_dates_floating_and_explicit_due():
    assert planning_dates._parse_due("2026-11-24T23:30:00", strict=False) == ("2026-11-24", "2026-11-25T04:30:00+00:00")
    with zone("Asia/Tokyo"):
        assert planning_dates._parse_due("2026-11-24T23:30:00", strict=False) == ("2026-11-24",
                                                                                   "2026-11-24T14:30:00+00:00")
        assert planning_dates._parse_due("2026-11-23T20:00:00Z", strict=False) == ("2026-11-24",
                                                                                   "2026-11-23T20:00:00+00:00")
        with pytest.raises(planning_dates.DatesError):
            planning_dates._parse_due("2026-11-24T23:30:00", strict=True)


def test_wake_floating_time_is_the_users_wall_clock():
    assert wake.parse_when("2026-11-24T07:00:00")[0].isoformat() == "2026-11-24T07:00:00-05:00"
    with zone("Asia/Kolkata"):
        assert wake.parse_when("2026-11-24T07:00:00")[0].isoformat() == "2026-11-24T07:00:00+05:30"
        assert wake.parse_when("2026-11-24T07:00:00+00:00")[0].isoformat() == "2026-11-24T07:00:00+00:00"
        assert wake.parse_when("2026-11-24") == (None, date(2026, 11, 24))


def test_prompt_floating_and_date_only_distances():
    now = datetime(2026, 11, 24, 3, tzinfo=UTC)                     # Tokyo Tue 12:00, NY Mon 22:00
    assert prompt._distance({"due": "2026-11-24"}, None, now) == 14 * 60  # NY noon Tue = 17:00Z
    with zone("Asia/Tokyo"):
        assert prompt._parse_dt("2026-11-24T12:00:00") == now
        assert prompt._distance({"due": "2026-11-24"}, None, now) == 0
        assert prompt._parse_dt("2026-11-24T12:00:00Z") == datetime(2026, 11, 24, 12, tzinfo=UTC)


# ---------------------------------------------------------------- replies to commitments

def test_commitment_reply_times_are_on_the_users_clock():
    now = datetime(2026, 11, 23, 20, tzinfo=UTC)                    # Tokyo Tue 05:00, NY Mon 15:00
    assert commitments.parse_time("at 4pm", now).isoformat() == "2026-11-23T16:00:00-05:00"
    with zone("Asia/Tokyo"):
        got = commitments.parse_time("at 4pm", now)
        tomorrow = commitments.parse_time("tomorrow at 9am", now)
        rel = commitments.parse_time("in 2 hours", now)
    assert got.isoformat() == "2026-11-24T16:00:00+09:00"
    assert tomorrow.isoformat() == "2026-11-25T09:00:00+09:00"
    assert rel == now + timedelta(hours=2) and rel.utcoffset() == timedelta(hours=9)


def test_commitment_reply_across_london_spring_forward():
    now = datetime(2026, 3, 28, 12, tzinfo=UTC)                     # Sat 12:00 GMT; Sunday is 23 h long
    with zone("Europe/London"):
        got = commitments.parse_time("tomorrow at 9am", now)
    assert got.isoformat() == "2026-03-29T09:00:00+01:00" and schedule.to_utc(got) == datetime(2026, 3, 29, 8,
                                                                                                    tzinfo=UTC)


# ---------------------------------------------------------------- planning windows and learning days

def test_planning_outlook_week_end_is_the_users_last_local_second():
    now = datetime(2026, 11, 23, 20, tzinfo=UTC)
    days = planning_dates.HORIZON_DAYS + 1

    def expect(tz):
        local = now.astimezone(tz)
        end = datetime.combine(local.date() + timedelta(days=days), datetime.min.time(), tzinfo=tz)
        return (schedule.to_utc(end) - timedelta(seconds=1) - now).total_seconds() / 3600

    assert planning_outlook.week_end_h(now) == expect(NY)
    with zone("Asia/Tokyo"):
        assert planning_outlook.week_end_h(now) == expect(ZoneInfo("Asia/Tokyo"))
    london_now = datetime(2026, 3, 25, 12, tzinfo=UTC)               # the week spans the 23 h Sunday
    with zone("Europe/London"):
        got = planning_outlook.week_end_h(london_now)
    lon = ZoneInfo("Europe/London")
    end = datetime.combine(date(2026, 3, 25) + timedelta(days=days), datetime.min.time(), tzinfo=lon)
    assert got == (schedule.to_utc(end) - timedelta(seconds=1) - london_now).total_seconds() / 3600


def _learn_db():
    conn = sqlite3.connect(":memory:")
    conn.executescript("CREATE TABLE ticks (tick_id TEXT, decision TEXT, reason TEXT);"
                       "CREATE TABLE tick_snapshots (tick_id TEXT, captured_at TEXT, records TEXT);")
    for i, at in enumerate((datetime(2026, 11, 23, 11, tzinfo=UTC), datetime(2026, 11, 24, 11, tzinfo=UTC))):
        conn.execute("INSERT INTO ticks VALUES (?, 'offer', '')", (f"t{i}",))
        conn.execute("INSERT INTO tick_snapshots VALUES (?, ?, '[]')", (f"t{i}", store.iso(at)))
    return conn


def test_planning_learn_day_is_the_users_calendar_day():
    conn = _learn_db()
    since = "2026-01-01T00:00:00+00:00"
    assert [t.isoformat() for t, _ in planning_learn._verified(conn, "2026-11-23", since)] == [
        "2026-11-23T06:00:00-05:00"]
    with zone("Pacific/Kiritimati"):                                 # UTC+14: 11:00Z is 01:00 the next day
        got = [t.isoformat() for t, _ in planning_learn._verified(conn, "2026-11-24", since)]
    assert got == ["2026-11-24T01:00:00+14:00"]


def test_planning_gaps_policy_sees_instants_on_the_users_clock(tmp_path):
    seen = []

    def policy(at):
        seen.append(at)
        return controls.effective(tmp_path, at)

    lo = datetime(2026, 11, 23, 13, tzinfo=UTC)
    with zone("Asia/Kolkata"):
        planning_gaps._enumerate(policy, lo, lo + timedelta(hours=1))
    assert seen and all(a.utcoffset() == timedelta(hours=5, minutes=30) for a in seen)
    assert seen[0] == lo


# ---------------------------------------------------------------- metrics rollup through the real tick

@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    return d


def test_rollup_names_the_zone_its_day_was_computed_in(data_dir):
    doc_ = {"schema": "ruby-controls/v4", "profile": "ruby",
            "intensity": {"default": "close", "schedule": [], "custom": None}, "override": None,
            "hours": {**hours_block("Asia/Tokyo"),
                      "days": {d: {"start": "08:00", "end": "22:00"} for d in H.DAYS}}, "follow_through": {}}
    at = datetime(2026, 12, 1, tzinfo=UTC)
    dg = controls.preview(data_dir, doc_, now=at)["digest"]
    controls.save(data_dir, doc_, base_revision=controls.read_revision(data_dir), now=at, digest=dg)
    tick.run(now=datetime(2026, 12, 8, 3, 0, tzinfo=UTC))             # Tokyo Tue 12:00 (open), NY Mon 22:00
    doc = json.loads((data_dir / "metrics" / "daily.json").read_text())
    assert doc["tz"] == "Asia/Tokyo" and doc["date"] == "2026-12-08"
