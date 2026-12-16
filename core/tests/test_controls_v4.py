"""Controls v4 (review P1.1 / P1.3 / P1.5 + design decisions 2026-12-04): schema, refusals, downgrade guard,
resolver precedence, new options, migration of the live v3 shape."""
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from ruby import caps, controls, followups, hours as H, intensity as I, store

ET = ZoneInfo("America/New_York")


def et(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


MON = (2026, 12, 7)
SAT = (2026, 12, 12)


def every_day(s, e):
    return {d: {"start": s, "end": e} for d in H.DAYS}


def hours_block(s="08:00", e="22:00", **kw):
    h = {"timezone": "America/New_York", "days": every_day(s, e), "evening_from": "19:00", "quiet_extra": [],
         "busy_suppression": False}
    h.update(kw)
    return h


def v4(default="close", schedule=(), override=None, hrs=None, ft=None, custom=None):
    return {"schema": "ruby-controls/v4", "profile": "ruby",
            "intensity": {"default": default, "schedule": list(schedule), "custom": custom},
            "override": override, "hours": hrs or hours_block(), "follow_through": ft or {}}


JON_RULE = {"days": list(H.DAYS), "start": "08:00", "end": "22:00", "level": "max"}


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME"):
        monkeypatch.delenv(k, raising=False)
    return d


def save(data, doc, now, base=None):
    dg = controls.preview(data, doc, now=now)["digest"]
    base = controls.read_revision(data) if base is None else base
    return controls.save(data, doc, base_revision=base, now=now, digest=dg)


# ---------------------------------------------------------------- P1.1 schema

def test_v4_roundtrip_and_digest_stable(data):
    doc = v4(schedule=[JON_RULE])
    r = save(data, doc, et(*MON, 7))
    norm, st, code = controls.read_settings(data)
    assert st == "ok" and norm["schema"] == "ruby-controls/v4" and r["revision"] == 1
    assert norm["follow_through"]["timings"] == controls.TIMINGS_DEFAULT
    assert controls.digest(norm) == r["digest"]


@pytest.mark.parametrize("mut, code", [
    (lambda d: d["intensity"].update(default="turbo"), "invalid:intensity"),
    (lambda d: d["intensity"].update(default="custom"), "invalid:intensity"),
    (lambda d: d["intensity"].update(custom={"checks": "close", "nudges": "close"}), "invalid:intensity"),
    (lambda d: d["intensity"].update(schedule=[{**JON_RULE, "level": "warp"}]), "invalid:intensity_schedule"),
    (lambda d: d["intensity"].update(schedule=[{**JON_RULE, "start": "08:15"}]), "invalid:intensity_schedule"),
    (lambda d: d["intensity"].update(schedule=[{**JON_RULE, "start": "12:00", "end": "11:00"}]),
     "invalid:intensity_schedule"),
    (lambda d: d["intensity"].update(schedule=[{**JON_RULE, "end": "23:00"}]), "invalid:intensity_outside_hours"),
    (lambda d: d["intensity"].update(schedule=[JON_RULE, {**JON_RULE, "start": "10:00", "end": "11:00"}]),
     "invalid:intensity_schedule"),
    (lambda d: d["hours"].update(timezone="posix/Europe/London"), "invalid:hours_timezone"),
    (lambda d: d["hours"].update(timezone="Mars/Base"), "invalid:hours_timezone"),
    (lambda d: d["hours"]["days"].update(mon={"start": "08:00", "end": "08:00"}), "invalid:hours"),
    (lambda d: d["hours"]["days"].update(mon={"start": "08:10", "end": "12:00"}), "invalid:hours"),
    (lambda d: d["hours"]["days"].pop("sun"), "invalid:hours"),
    (lambda d: d["hours"].update(quiet_extra=[{"days": ["mon"], "start": "12:00", "end": "12:00"}]), "invalid:hours"),
    (lambda d: d["hours"].update(busy_suppression="yes"), "invalid:hours"),
    (lambda d: d.update(override={"level": "warp", "set_at": "2026-12-07T09:00:00-05:00",
                                  "expires_at": "2026-12-07T10:00:00-05:00"}), "invalid:override"),
    (lambda d: d.update(follow_through={"timings": {"one_thing_window_min": 45}}), "invalid:follow_through"),
    (lambda d: d.update(follow_through={"timings": {"reminder_after_min": 300}}), "invalid:follow_through"),
    (lambda d: d.update(support={"preset": "close"}), "unknown_field"),
    (lambda d: d.update(profile="other"), "wrong_profile"),
])
def test_v4_refusals(mut, code):
    doc = v4(schedule=[JON_RULE])
    mut(doc)
    with pytest.raises(controls.ControlsError) as e:
        controls.validate(doc, profile="ruby")
    assert e.value.code == code


def test_off_day_and_strip_off_rule_accepted():
    hrs = hours_block()
    hrs["days"]["sun"] = "off"
    doc = v4(schedule=[{"days": list(H.WEEKDAY_KEYS), "start": "17:00", "end": "19:00", "level": "off"}], hrs=hrs)
    assert controls.validate(doc, profile="ruby")["hours"]["days"]["sun"] == "off"
    bad = v4(schedule=[{"days": ["sun"], "start": "10:00", "end": "11:00", "level": "balanced"}], hrs=hrs)
    with pytest.raises(controls.ControlsError) as e:
        controls.validate(bad, profile="ruby")
    assert e.value.code == "invalid:intensity_outside_hours"


def test_above_close_needs_previewed_digest(data):
    for doc in (v4(default="max"), v4(schedule=[JON_RULE]),
                v4(override={"level": "max", "set_at": "2026-12-07T09:00:00-05:00",
                             "expires_at": "2026-12-07T11:00:00-05:00"})):
        with pytest.raises(controls.ControlsError) as e:
            controls.save(data, doc, base_revision=0, now=et(*MON, 9))
        assert e.value.code == "digest_required"
    assert controls.save(data, v4(default="balanced"), base_revision=0, now=et(*MON, 9))["revision"] == 1


def test_override_cannot_start_in_future(data):
    doc = v4(override={"level": "max", "set_at": "2026-12-07T12:00:00-05:00",
                       "expires_at": "2026-12-07T14:00:00-05:00"})
    with pytest.raises(controls.ControlsError) as e:
        save(data, doc, et(*MON, 9))
    assert e.value.code == "invalid:override"


# ---------------------------------------------------------------- downgrade guard (decision 1)

def _v3(**kw):
    return {"schema": "ruby-controls/v3", "profile": "ruby",
            "support": {"preset": "close", "checks": "close", "nudges": "close"},
            "support_boost": None, "support_schedule": {"level": "max", "start": "08:00", "end": "22:00"}, **kw}


def test_downgrade_refused_unless_explicit(data):
    save(data, v4(schedule=[JON_RULE]), et(*MON, 7))
    v1 = {"schema": "ruby-controls/v1", "profile": "ruby"}
    with pytest.raises(controls.ControlsError) as e:
        controls.save(data, v1, base_revision=1, now=et(*MON, 8))
    assert (e.value.code, e.value.detail) == ("schema_downgrade", {"stored_schema": "ruby-controls/v4"})
    with pytest.raises(controls.ControlsError):
        save(data, _v3(), et(*MON, 8))
    assert controls.save(data, v1, base_revision=1, now=et(*MON, 8), allow_downgrade=True)["revision"] == 2
    with pytest.raises(controls.ControlsError) as e:
        controls.save(data, v1, base_revision=2, now=et(*MON, 8), allow_downgrade="yes")
    assert e.value.code == "invalid:allow_downgrade"


def test_old_page_v1_save_over_v3_refused(data):
    save(data, _v3(), et(*MON, 7))
    with pytest.raises(controls.ControlsError) as e:
        controls.save(data, {"schema": "ruby-controls/v1", "profile": "ruby"}, base_revision=1, now=et(*MON, 8))
    assert e.value.code == "schema_downgrade"
    assert controls.read_settings(data)[0]["support_schedule"] is not None   # nothing silently dropped


def test_upgrade_and_same_schema_saves_allowed(data):
    save(data, _v3(), et(*MON, 7))
    save(data, _v3(), et(*MON, 7, 5))
    assert save(data, v4(), et(*MON, 7, 10))["revision"] == 3


# ---------------------------------------------------------------- resolver precedence

def _eff(data, doc, at, save_at=None):
    save(data, doc, save_at or et(*MON, 7))
    return controls.effective(data, at)


def test_max_level_numbers_unchanged_and_looks_every_30(data):
    e = _eff(data, v4(schedule=[JON_RULE], default="quiet"), et(*MON, 12))
    assert e.level == "max" and e.boost_active and e.nudges == {"weekday": 16, "weekend": 8, "hour": 4, "gap_min": 20}
    assert e.checks == {"weekday": 30, "evening": 30, "weekend": 30}     # v4 Max looks every 30 min
    assert e.nudges_level == "quiet" and e.max_until == et(*MON, 22)


def test_override_beats_schedule_and_off_beats_override(data):
    ov = {"level": "balanced", "set_at": "2026-12-07T09:00:00-05:00", "expires_at": "2026-12-07T13:00:00-05:00"}
    off = {"days": ["mon"], "start": "17:00", "end": "19:00", "level": "off"}
    rules = [{**JON_RULE, "end": "17:00"}, off, {**JON_RULE, "start": "19:00"}]
    e = _eff(data, v4(schedule=rules, override=ov), et(*MON, 10), save_at=et(*MON, 9))
    assert (e.level, e.level_source, e.boost_active) == ("balanced", "override", False)
    e = controls.effective(data, et(*MON, 14))
    assert (e.level, e.level_source) == ("max", "schedule")
    e = controls.effective(data, et(*MON, 17, 30))
    assert e.off_now and not e.hours_open and e.level == "off"
    e = controls.effective(data, et(*MON, 19))
    assert e.level == "max" and e.hours_open


def test_hold_and_stop_void_max(data):
    save(data, v4(schedule=[JON_RULE]), et(*MON, 7))
    controls.control(data, "pause", now=et(*MON, 9), hours=2)
    e = controls.effective(data, et(*MON, 10))
    assert not e.boost_active and e.nudges_level == "close"
    controls.control(data, "resume", now=et(*MON, 10))
    controls.control(data, "stop_today", now=et(*MON, 11))
    (data / "HOLD").unlink()
    assert not controls.effective(data, et(*MON, 15)).boost_active        # rest of that day: nothing above Close
    assert controls.effective(data, et(2026, 12, 8, 9)).boost_active         # next day's hours start again


def test_default_max_falls_back_to_close_after_stop(data):
    save(data, v4(default="max"), et(*MON, 7))
    from ruby import phone
    phone.write_stop(data, command="stop", now=et(*MON, 9), source={"chat_id": "ui", "message_id": "0",
                                                                     "user_id": "ui"}, by="ui")
    e = controls.effective(data, et(*MON, 12))
    assert (e.level, e.nudges_level, e.boost_active) == ("close", "close", False)


# ---------------------------------------------------------------- P1.5 options

def test_pause_length_refusal_and_enforcement(data):
    for bad in (0, 25, "2", None):
        with pytest.raises(controls.ControlsError):
            controls.control(data, "pause", now=et(*MON, 9), hours=bad)
    r = controls.control(data, "pause", now=et(*MON, 9), hours=3)
    assert r["expires_at"] == et(*MON, 12).isoformat(timespec="seconds")
    with pytest.raises(controls.ControlsError):
        controls.control(data, "pause_1h", now=et(*MON, 9), hours=2)


def test_stop_today_ends_at_next_days_start(data):
    hrs = hours_block()
    hrs["days"]["tue"] = {"start": "09:30", "end": "21:00"}
    save(data, v4(hrs=hrs), et(*MON, 7))
    r = controls.control(data, "stop_today", now=et(*MON, 15))
    assert r["expires_at"] == et(2026, 12, 8, 9, 30).isoformat(timespec="seconds")


def _ledger(conn, at, kind="offer"):
    assert caps.global_claim(conn, at, surface="interrupt", kind=kind) is None


def test_one_thing_window_option(data):
    from ruby import backlog
    save(data, v4(ft={"one_thing": True, "timings": {"one_thing_window_min": 60}}), et(*MON, 7))
    conn = store.open_store(data)
    _ledger(conn, et(*MON, 9))
    assert backlog._one_thing(conn, et(*MON, 9, 50)) is not None          # inside 60 min
    assert backlog._one_thing(conn, et(*MON, 10, 30)) is None             # 90 min later: window over
    assert controls.one_thing_window({"timings": {"one_thing_window_min": 60}}) == timedelta(minutes=60)
    assert controls.one_thing_window(dict(controls.FOLLOW_DEFAULTS)) == controls.ONE_THING_WINDOW


def test_reminder_delay_option(data):
    save(data, v4(ft={"timings": {"reminder_after_min": 30}}), et(*MON, 7))
    conn = store.open_store(data)
    assert followups.reminder_after(conn, et(*MON, 9)) == timedelta(minutes=30)
    with pytest.raises(controls.ControlsError):
        controls.validate(v4(ft={"timings": {"reminder_after_min": 20}}), profile="ruby")


def test_daily_message_times_must_sit_inside_hours(data):
    (data / "digest.json").write_text(json.dumps({"schema": "ruby-digest/v1", "time": "21:30"}))
    with pytest.raises(controls.ControlsError) as e:
        save(data, v4(hrs=hours_block("08:00", "21:00")), et(*MON, 7))
    assert e.value.code == "invalid:hours_conflict" and "digest.mon" in e.value.detail["conflicts"]
    assert save(data, v4(hrs=hours_block("08:00", "22:00")), et(*MON, 7))["revision"] == 1


# ---------------------------------------------------------------- views

def test_describe_v4_and_older_unchanged():
    d = controls.describe("ruby-controls/v4")
    assert d["levels"] == ["quiet", "balanced", "active", "close", "max"]
    assert d["strip_levels"][0] == "off" and d["level_table"]["max"]["nudges"]["hour"] == 4
    assert d["hard_ceiling"] == {"weekday": 18, "weekend": 9, "per_hour": 4, "min_gap_min": 20}
    assert d["contract_sha256"] == controls.CONTRACT_V4_SHA256 and "ruby-controls/v4" in d["schemas"]
    assert "v4" not in json.dumps(controls.describe(None))


def test_preview_week_summary_and_status_view(data):
    rules = [{**JON_RULE, "end": "17:00"}, {"days": list(H.DAYS), "start": "17:00", "end": "19:00",
                                           "level": "balanced"}, {**JON_RULE, "start": "19:00"}]
    pv = controls.preview(data, v4(schedule=rules), now=et(*MON, 7))
    assert pv["effects"]["week"]["mon"] == ["8 am\u20135 pm: Max", "5\u20137 pm: Balanced", "7\u201310 pm: Max"]
    assert pv["effects"]["above_close"] and pv["effects"]["permissions_change"] is False
    save(data, v4(schedule=rules), et(*MON, 7))
    st = controls.status(data, et(*MON, 17, 30))
    assert st["v4"]["level"] == "balanced" and st["v4"]["hours_open"] and st["v4"]["timezone"] == "America/New_York"
    assert st["v4"]["today"]["end"] == et(*MON, 22).isoformat(timespec="seconds")


# ---------------------------------------------------------------- P1.3 migration (a typical live shape)

def test_migration_of_owner_v3_shape(tmp_path):
    old = tmp_path / "a" / "ruby" / "workspace"
    new = tmp_path / "b" / "ruby" / "workspace"
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    save(old, _v3(), et(*MON, 7))
    norm = controls.read_settings(old)[0]
    doc = controls.to_v4(norm, et(*MON, 7))
    assert doc["intensity"] == {"default": "close", "schedule": [JON_RULE], "custom": None}
    assert doc["hours"]["days"] == every_day("08:00", "22:00") and doc["override"] is None
    save(new, doc, et(*MON, 7))
    diffs = set()
    t = et(*MON).astimezone(timezone.utc)
    while t < et(2026, 12, 14).astimezone(timezone.utc):
        a, b = controls.effective(old, t), controls.effective(new, t)
        loc = t.astimezone(ET)
        inside = 8 <= loc.hour < 22
        if inside:
            assert (a.nudges, a.checks, a.boost_active, a.max_until, a.dnd_active) == \
                   (b.nudges, b.checks, b.boost_active, b.max_until, b.dnd_active), t
            assert b.hours_open and a.hours_open
        else:
            assert not b.hours_open
            if a.hours_open:
                diffs.add(loc.strftime("%H:%M"))
        t += timedelta(minutes=30)
    assert diffs == {"22:00", "22:30"}        # decision 2: the 22:00 / 22:30 ticks no longer run


def test_migration_carries_running_boost_drops_ended_and_dnd_zone():
    boost = {"level": "max", "set_at": "2026-12-07T08:00:00-05:00", "expires_at": "2026-12-07T16:00:00-05:00"}
    n = controls.validate({"schema": "ruby-controls/v2", "profile": "ruby", "support_boost": boost}, profile="ruby")
    assert controls.to_v4(n, et(*MON, 9))["override"]["level"] == "max"
    assert controls.to_v4(n, et(*MON, 17))["override"] is None
    d = controls.validate({"schema": "ruby-controls/v1", "profile": "ruby", "dnd": {
        "enabled": True, "timezone": "Europe/London", "weekday": {"start": "12:00", "end": "13:00"},
        "weekend": None}}, profile="ruby")
    with pytest.raises(controls.ControlsError) as e:
        controls.to_v4(d, et(*MON, 9))
    assert e.value.code == "dnd_timezone_differs"


def test_upgrade_view_is_rubys_own_to_v4_with_dnd_and_running_override(data, monkeypatch):
    """review R3/F3: the 0.4.0 page shows and saves Ruby's own upgrade (status {"contract": v4}), never its own."""
    dnd = {"enabled": True, "timezone": "America/New_York", "weekday": {"start": "12:00", "end": "13:00"},
           "weekend": {"start": "23:00", "end": "08:00"}}
    ovr = {"level": "quiet", "set_at": "2026-12-07T07:00:00-05:00", "expires_at": "2026-12-07T15:00:00-05:00"}
    save(data, _v3(dnd=dnd, override=ovr), et(*MON, 7))
    now = et(*MON, 8)
    view = controls.upgrade_view(data, now)
    want = controls.to_v4(controls.read_settings(data)[0], now)
    assert view == {"v4_upgrade": want, "v4_upgrade_refused": None}
    assert want["hours"]["quiet_extra"] == [{"days": list(H.WEEKDAY_KEYS), "start": "12:00", "end": "13:00"},
                                            {"days": list(H.WEEKEND_KEYS), "start": "23:00", "end": "08:00"}]
    assert want["override"]["level"] == "quiet" and want["override"]["expires_at"] == ovr["expires_at"]
    controls.preview(data, want, now=now)                     # Ruby accepts its own upgrade as a page save
    # through the entry: only with the v4 contract payload; plain `status` bytes are unchanged
    import ruby_controls
    monkeypatch.setenv("HERMES_HOME", str(data.parent))
    monkeypatch.setenv("RUBY_NOW", now.isoformat())
    plain = ruby_controls.run("status", {})
    assert "v4_upgrade" not in plain and "v4_upgrade_refused" not in plain
    withc = ruby_controls.run("status", {"contract": "ruby-controls/v4"})
    assert withc["v4_upgrade"] == json.loads(json.dumps(want)) and withc["v4_upgrade_refused"] is None
    # Phase A: the v4 payload also adds the read-only ``acceptance`` summary (and only that); plain status is unchanged
    assert "acceptance" not in plain and withc["acceptance"]["ok"] in (True, False)
    assert {k: v for k, v in withc.items() if not k.startswith("v4_upgrade") and k != "acceptance"} == plain
    # a v4 file: nothing to upgrade
    doc = controls.to_v4(controls.read_settings(data)[0], now)
    save(data, doc, now, base=None)
    assert controls.upgrade_view(data, now) == {}


def test_upgrade_view_refuses_what_ruby_cannot_upgrade(data):
    d = {"enabled": True, "timezone": "Europe/London", "weekday": {"start": "12:00", "end": "13:00"}, "weekend": None}
    save(data, {"schema": "ruby-controls/v1", "profile": "ruby", "dnd": d}, et(*MON, 7))
    assert controls.upgrade_view(data, et(*MON, 8)) == {"v4_upgrade": None, "v4_upgrade_refused": "dnd_timezone_differs"}
    (data / "controls" / "settings.json").write_text("{not json")
    v = controls.upgrade_view(data, et(*MON, 8))
    assert v["v4_upgrade"] is None and v["v4_upgrade_refused"]


def test_contract_and_json_schema_hashes_pinned():
    import hashlib
    from conftest import REPO
    doc = (REPO / "docs" / "design" / "controls-contract-v4.md").read_bytes()
    js = (REPO / "ruby" / "schema" / "controls-v4.schema.json").read_bytes()
    assert hashlib.sha256(doc).hexdigest() == controls.CONTRACT_V4_SHA256
    assert hashlib.sha256(js).hexdigest() == controls.SCHEMA_V4_FILE_SHA256
    schema = json.loads(js)
    assert schema["properties"]["schema"]["const"] == "ruby-controls/v4"
    assert set(schema["required"]) == controls.V4_INPUT_KEYS
