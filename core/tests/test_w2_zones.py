"""W2 zones: validated IANA hours zones through the real Controls settings path into the runtime.

Every test saves (or hand-writes) a real ``ruby-controls/v4`` file and drives a public entry point: ``tick.run``,
``caps.global_claim`` / ``global_used``, ``controls.status`` / ``next_check``, ``dream.run`` / ``plan``,
``digest_tick.main``. Synthetic data only (invented chat ids, fake transport); no network, no process TZ, no global
clock: zones come from the settings via the scoped day shape (``schedule.current_zone``).
"""
import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, available_timezones

import pytest

from judge_helpers import task
from send_helpers import FakeTelegram, write_env
from ruby import caps, controls, dream, followups, hours as H, judge_tick, phone, rhythm, schedule, store, tick
from ruby import cooldown, digest, sender
from ruby import support_budget as sb

UTC = timezone.utc
NY = "America/New_York"


def every_day(s, e):
    return {d: {"start": s, "end": e} for d in H.DAYS}


def hours_block(tz, s="08:00", e="22:00", days=None):
    return {"timezone": tz, "days": days or every_day(s, e), "evening_from": "19:00", "quiet_extra": [],
            "busy_suppression": False}


def v4(tz, s="08:00", e="22:00", days=None):
    return {"schema": "ruby-controls/v4", "profile": "ruby",
            "intensity": {"default": "close", "schedule": [], "custom": None}, "override": None,
            "hours": hours_block(tz, s, e, days), "follow_through": {}}


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    monkeypatch.setenv("RUBY_NO_NETWORK", "1")
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR", "TZ"):
        monkeypatch.delenv(k, raising=False)
    yield d
    assert schedule.get_shape() is None, "a zone scope leaked out of the test"


def save(data, doc, at=datetime(2026, 12, 1, tzinfo=UTC)):
    dg = controls.preview(data, doc, now=at)["digest"]
    return controls.save(data, doc, base_revision=controls.read_revision(data), now=at, digest=dg)


def claim(conn, at, kind="offer"):
    return caps.global_claim(conn, at, surface="support" if kind in sb.SUPPORT_KINDS else "x", kind=kind)


# ---------------------------------------------------------------- API: zone_for / current_zone / scoped

def test_zone_api_defaults_to_legacy_new_york_and_explicit_hours_win():
    assert isinstance(schedule.TZ, ZoneInfo) and schedule.TZ.key == NY == schedule.TZ_NAME
    assert schedule.zone_for(None) is schedule.TZ and schedule.current_zone() is schedule.TZ
    la, ny = H.validate(hours_block("America/Los_Angeles")), H.validate(hours_block(NY))
    assert schedule.zone_for(la) == ZoneInfo("America/Los_Angeles")
    for bad in ({"timezone": "Mars/Base"}, {"timezone": None}, {}, "x"):
        with pytest.raises(H.HoursError):
            schedule.zone_for(bad)
    at = datetime(2026, 12, 7, 17, 0, tzinfo=UTC)               # NY Mon 12:00, LA Mon 09:00
    with schedule.scoped(la):
        assert schedule.current_zone().key == "America/Los_Angeles"
        assert schedule.to_local(at).hour == 9
        assert schedule.slot_in(at, None, ny).key == "2026-12-07/weekday/8"      # explicit NY hours win
        assert schedule.band_in(at, None).name == "weekday" and \
            schedule.slot_in(at, None, None).start.tzinfo is schedule.TZ         # None = legacy NY bands
        assert schedule.slot_at(at).key == "2026-12-07/weekday/2"                # the scope: LA 09:00
    assert schedule.current_zone() is schedule.TZ


def test_scopes_nest_and_restore_on_error():
    la, ist = H.validate(hours_block("America/Los_Angeles")), H.validate(hours_block("Asia/Kolkata"))
    with schedule.scoped(la):
        with pytest.raises(RuntimeError):
            with schedule.scoped(ist):
                assert schedule.current_zone().key == "Asia/Kolkata"
                raise RuntimeError("boom")
        assert schedule.get_shape() is la
    assert schedule.get_shape() is None
    with pytest.raises(H.HoursError):
        schedule.set_shape({"timezone": "../etc"})               # an unusable zone is never installed
    assert schedule.get_shape() is None


@pytest.mark.parametrize("tz, d, hours_long", [
    ("Europe/London", date(2026, 3, 29), 23), ("Europe/London", date(2026, 10, 25), 25),
    ("America/Santiago", date(2026, 9, 6), 23),                  # midnight itself does not exist: day starts 01:00
    ("Australia/Lord_Howe", date(2026, 10, 4), 23.5), ("Australia/Lord_Howe", date(2026, 4, 5), 24.5),
    ("Asia/Kathmandu", date(2026, 12, 7), 24), ("Pacific/Chatham", date(2026, 12, 7), 24),
])
def test_local_day_bounds_follow_the_zone_across_dst(tz, d, hours_long):
    with schedule.scoped(H.validate(hours_block(tz))):
        lo, hi = schedule.local_day_bounds(datetime(d.year, d.month, d.day, 12, tzinfo=ZoneInfo(tz)))
    assert lo.date() == d and hi.date() == d + timedelta(days=1)
    assert (hi.astimezone(UTC) - lo.astimezone(UTC)) == timedelta(hours=hours_long)


# ---------------------------------------------------------------- validated settings

def test_real_settings_accept_iana_zones_and_refuse_invalid_ones(data):
    # Backward links such as US/Eastern exist only where the tz database ships them (Debian 13 moved them to
    # tzdata-legacy); where the host lacks the link, the strict validator must refuse it.
    links = ("US/Eastern",) if "US/Eastern" in available_timezones() else ()
    if not links:
        with pytest.raises(H.HoursError):
            H.zone("US/Eastern")
    for tz in ("Asia/Kathmandu", "Pacific/Chatham", "Australia/Lord_Howe", "UTC") + links:
        assert save(data, v4(tz))["revision"] >= 1
        assert controls.effective(data, datetime(2026, 12, 7, tzinfo=UTC)).hours["timezone"] == tz
    rev = controls.read_revision(data)
    for bad in ("Mars/Base", "Europe/../UTC", "posix/Asia/Tokyo", "right/UTC", "Factory", "localtime", "posixrules",
                "/etc/localtime", "asia/kolkata ", 5, None):
        with pytest.raises(controls.ControlsError) as e:
            controls.save(data, v4(bad), base_revision=rev, now=datetime(2026, 12, 7, tzinfo=UTC), digest="x" * 64)
        assert e.value.code in ("invalid:hours_timezone", "invalid:hours"), bad
    assert controls.read_revision(data) == rev


def test_defaults_stay_new_york(data):
    at = datetime(2026, 12, 7, 17, tzinfo=UTC)
    assert H.DEFAULT["timezone"] == H.RUNTIME_TZ == H.LEGACY_TZ == NY
    assert controls.describe_v4()["runtime_timezone"] == NY
    eff = controls.effective(data, at)                           # no settings at all
    assert controls.shape_of(eff) is None
    with controls.zone_scope(data, at):
        assert schedule.current_zone().key == NY


# ---------------------------------------------------------------- tick (real settings -> tick.run)

def test_tick_runs_on_the_users_clock_in_kolkata(data):
    save(data, v4("Asia/Kolkata"))
    ist_noon = datetime(2026, 12, 7, 6, 30, tzinfo=UTC)          # IST Mon 12:00 = NY Mon 01:30 (NY: closed)
    r = tick.run(now=ist_noon)
    assert r["decision"] != "off_hours"
    assert (r["local_date"], r["band"]) == ("2026-12-07", "weekday")
    assert r["slot_key"].startswith("2026-12-07/weekday")
    assert schedule.get_shape() is None                          # end_tick cleared the scope
    again = tick.run(now=ist_noon + timedelta(minutes=1))
    assert again["reason"] == "slot_already_ran"                  # same user slot: no second check
    ist_2230 = datetime(2026, 12, 7, 17, 0, tzinfo=UTC)          # IST 22:30 (closed) = NY 12:00 (NY: open)
    assert tick.run(now=ist_2230)["decision"] == "off_hours"


def test_tick_quarter_hour_zone_slots_start_at_local_eight(data):
    save(data, v4("Asia/Kathmandu"))
    assert tick.run(now=datetime(2026, 12, 7, 2, 0, tzinfo=UTC))["decision"] == "off_hours"     # NPT 07:45
    r = tick.run(now=datetime(2026, 12, 7, 2, 15, tzinfo=UTC))                                # NPT 08:00
    assert (r["local_date"], r["band"], r["slot_key"]) == ("2026-12-07", "weekday", "2026-12-07/weekday/0")
    nxt = controls.next_check(data, datetime(2026, 12, 7, 2, 20, tzinfo=UTC))
    assert nxt is not None and nxt.utcoffset() == timedelta(hours=5, minutes=45)
    assert (nxt.hour, nxt.minute) == (8, 30)                     # the next local :00/:30 slot


def test_tick_repeated_hour_in_london_runs_one_slot(data):
    save(data, v4("Europe/London", "01:00", "03:00"), datetime(2026, 10, 1, tzinfo=UTC))
    first = tick.run(now=datetime(2026, 10, 25, 0, 30, tzinfo=UTC))      # 01:30 BST
    second = tick.run(now=datetime(2026, 10, 25, 1, 30, tzinfo=UTC))     # 01:30 GMT (same wall time)
    assert first["slot_key"] == second["slot_key"] and first["slot_key"].startswith("2026-10-25/weekend")
    assert second["reason"] == "slot_already_ran"


def test_tick_spring_gap_in_london_opens_at_the_first_existing_minute(data):
    save(data, v4("Europe/London", "01:30", "05:00"), datetime(2026, 3, 1, tzinfo=UTC))
    assert tick.run(now=datetime(2026, 3, 29, 0, 59, tzinfo=UTC))["decision"] == "off_hours"   # 00:59 GMT
    r = tick.run(now=datetime(2026, 3, 29, 1, 0, tzinfo=UTC))                                 # 02:00 BST
    assert r["decision"] != "off_hours" and r["local_date"] == "2026-03-29" and r["band"] == "weekend"


def test_tick_hold_still_wins_in_a_foreign_zone(data):
    save(data, v4("Asia/Kolkata"))
    (data / "HOLD").write_text("operator")
    r = tick.run(now=datetime(2026, 12, 7, 6, 30, tzinfo=UTC))
    assert (r["decision"], r["reason"], r["local_date"]) == ("held", "HOLD", "2026-12-07")


def test_stop_today_ends_at_the_users_next_start(data):
    save(data, v4("America/Los_Angeles"))
    la = ZoneInfo("America/Los_Angeles")
    out = controls.control(data, "stop_today", now=datetime(2026, 12, 7, 21, 0, tzinfo=la))
    until = datetime.fromisoformat(out.get("expires_at") or phone.read_hold(data)["expires_at"])
    assert until == datetime(2026, 12, 8, 8, 0, tzinfo=la)


# ---------------------------------------------------------------- send gates, caps, quiet (real settings)

def test_send_floor_and_day_ledger_follow_kolkata(data):
    save(data, v4("Asia/Kolkata"))
    conn = store.open_store(data)
    assert claim(conn, datetime(2026, 12, 7, 18, 30, tzinfo=UTC)) == "controls_off_hours"   # IST 00:00, NY 13:30
    assert claim(conn, datetime(2026, 12, 7, 3, 30, tzinfo=UTC)) is None                    # IST 09:00, NY Sun 22:30
    assert claim(conn, datetime(2026, 12, 7, 5, 30, tzinfo=UTC)) is None                    # IST 11:00, NY 00:30
    assert [r[0] for r in conn.execute("SELECT local_date FROM send_ledger ORDER BY id")] == ["2026-12-07"] * 2


def test_day_cap_resets_at_the_users_midnight_not_new_yorks(data):
    save(data, v4("Asia/Kolkata"))
    conn = store.open_store(data)
    noon = datetime(2026, 12, 7, 6, 30, tzinfo=UTC)               # IST Mon 12:00
    cap = caps.global_used(conn, noon)["day_cap"]
    conn.executemany("INSERT INTO send_ledger(at, local_date, surface, kind, counted, ref) VALUES (?,?,?,?,?,?)",
                     [("2026-12-06T00:00:00+00:00", "2026-12-07", "x", "offer", 1, None)] * cap)
    assert caps.global_used(conn, noon)["counted_today"] == cap
    assert claim(conn, noon) == "global_day_cap"
    ist_tue_0900 = datetime(2026, 12, 8, 3, 30, tzinfo=UTC)       # IST Tue 09:00 = NY Mon 22:30 (still NY Monday)
    assert caps.global_used(conn, ist_tue_0900)["counted_today"] == 0
    assert claim(conn, ist_tue_0900) is None


def test_weekend_caps_use_the_users_weekday(data):
    save(data, v4("Asia/Tokyo"))
    conn = store.open_store(data)
    sat = datetime(2026, 12, 12, 1, 0, tzinfo=UTC)               # Tokyo Sat 10:00 = NY Fri 20:00
    fri = datetime(2026, 12, 11, 1, 0, tzinfo=UTC)               # Tokyo Fri 10:00 = NY Thu 20:00
    eff = controls.effective(data, sat)
    assert caps.global_used(conn, sat)["day_cap"] == min(caps.GLOBAL["weekend"], eff.nudges["weekend"])
    assert caps.global_used(conn, fri)["day_cap"] == min(caps.GLOBAL["weekday"], eff.nudges["weekday"])
    assert caps.limits_for(eff, sat, None, "pilot", "week1")["weekend"] is False   # pure: no scope = legacy clock
    with controls.zone_scope(data, sat):
        assert caps.limits_for(eff, sat, None, "pilot", "week1")["weekend"] is True


def test_support_quiet_and_night_on_the_users_clock(data):
    save(data, v4("Asia/Kolkata", "08:00", "24:00"))
    conn = store.open_store(data)
    assert claim(conn, datetime(2026, 12, 7, 6, 30, tzinfo=UTC), "checkin") is None          # IST 12:00, NY 01:30
    assert claim(conn, datetime(2026, 12, 7, 17, 30, tzinfo=UTC), "checkin") == "quiet"      # IST 23:00, NY 12:30
    at = datetime(2026, 12, 7, 17, 30, tzinfo=UTC)
    with controls.zone_scope(data, at):
        nt = followups.next_tick(at)                              # next support-eligible tick: IST 08:00
        assert nt.utcoffset() == timedelta(hours=5, minutes=30) and (nt.hour, nt.minute) == (8, 0)
        assert phone.next_0400(at).utcoffset() == timedelta(hours=5, minutes=30)
        assert rhythm.day_type(datetime(2026, 12, 12, 20, 0, tzinfo=UTC)) == "weekend"     # IST Sun 01:30
    noon = datetime(2026, 12, 7, 6, 30, tzinfo=UTC)               # IST Mon 12:00: offers expire at the band end
    with controls.zone_scope(data, noon):
        assert judge_tick._expires({}, {}, noon) == datetime(2026, 12, 7, 19, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


def test_quiet_extra_and_status_views_follow_the_zone(data):
    doc = v4("Asia/Kathmandu")
    doc["hours"]["quiet_extra"] = [{"days": ["mon"], "start": "12:00", "end": "13:00"}]
    save(data, doc)
    conn = store.open_store(data)
    lunch = datetime(2026, 12, 7, 6, 30, tzinfo=UTC)              # NPT Mon 12:15
    assert claim(conn, lunch) == "controls_dnd"
    assert claim(conn, lunch + timedelta(hours=1)) is None        # NPT 13:15
    conn.close()
    st = controls.status(data, datetime(2026, 12, 7, 1, 0, tzinfo=UTC))                 # NPT 06:45
    assert st["v4"]["timezone"] == "Asia/Kathmandu"
    nxt = datetime.fromisoformat(st["next_check"])
    assert nxt == datetime(2026, 12, 7, 8, 0, tzinfo=ZoneInfo("Asia/Kathmandu"))


def test_day_helpers_use_the_scoped_zone(data):
    save(data, v4("America/Los_Angeles"))
    at = datetime(2026, 12, 8, 6, 0, tzinfo=UTC)                 # LA Mon 22:00 = NY Tue 01:00
    with controls.zone_scope(data, at):
        assert sb.schedule_window({"start": "08:00", "end": "09:00"}, at)[0] == \
            datetime(2026, 12, 7, 8, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
        assert cooldown._when("2026-12-07") == datetime(2026, 12, 8, 7, 59, 59, 999999, tzinfo=UTC)
        assert followups._dt("2026-12-07T10:00:00").utcoffset() == timedelta(hours=-8)
        lo, hi = schedule.local_day_bounds(at)
        assert lo == datetime(2026, 12, 7, 0, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
    assert schedule.local_day_bounds(at)[0] == datetime(2026, 12, 8, 0, 0, tzinfo=ZoneInfo(NY))   # no bleed


def test_duplicate_text_guard_uses_the_users_day(data):
    save(data, v4("Asia/Kolkata"))
    conn = store.open_store(data)
    a = datetime(2026, 12, 7, 3, 30, tzinfo=UTC)                 # IST Mon 09:00 = NY Sun 22:30
    with controls.conn_zone_scope(conn, a):
        assert schedule.local_day_bounds(a)[0].date() == date(2026, 12, 7)
    assert sender.delivered_today(conn, "never sent", a) is False


# ---------------------------------------------------------------- standalone dream / digest

def test_standalone_dream_fire_uses_the_users_night(data, monkeypatch):
    save(data, v4("Asia/Kolkata"))
    (data / "dream.json").write_text("{")                       # unreadable config: the fire records a skip, no work
    ist_2330 = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)          # IST 23:30 = NY 13:00
    out = dream.run(now=ist_2330)
    assert out == {"outcome": "config_invalid", "night": "2026-12-07"}
    assert schedule.get_shape() is None
    conn = store.open_store(data)
    assert [tuple(r) for r in conn.execute("SELECT night, status FROM dream_runs")] == [("2026-12-07", "skipped")]
    save(data, v4(NY))
    assert dream.run(now=ist_2330 + timedelta(days=1))["outcome"] == "not_in_window"     # NY 13:00: before


def _seed_offer(conn, now):
    tid = f"o{now:%H%M%S}"
    store.record_tick(conn, {"tick_id": tid, "started_at": store.iso(now), "finished_at": store.iso(now),
                             "local_date": "2026-12-07", "band": "weekday", "slot_key": f"s{tid}", "mode": "shadow",
                             "decision": "offer", "reason": "x", "outcome": "silent", "gate": "wake",
                             "gate_reason": "material_change",
                             "coverage": {"total": 1, "by_lane": {"personal": 1, "business": 0, "work": 0}}})
    store.save_snapshot(conn, tid, now, "weekday", [task(1, "2026-12-07", title="Renew library card")], [])
    return store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="todoist:1",
                              text="Your library card renewal is due today.", now=now, band="weekday", tick_id=tid,
                              expires_at=now + timedelta(hours=12), shadow=True, kind="offer", trigger="due_today")


def test_standalone_digest_posts_on_the_users_evening(data, monkeypatch):
    from ruby import digest_tick
    write_env(data.parent)
    save(data, v4("Asia/Kolkata", "08:00", "23:00"))
    conn = store.open_store(data)
    _seed_offer(conn, datetime(2026, 12, 7, 4, 0, tzinfo=UTC))   # IST 09:30
    cfg = digest.load_config(data)
    ist_2100 = datetime(2026, 12, 7, 15, 30, tzinfo=UTC)          # IST 21:00 = NY 10:30
    assert digest.due(conn, ist_2100, cfg) and not digest.due(conn, ist_2100 - timedelta(minutes=30), cfg)
    conn.close()
    calls = []
    monkeypatch.setattr(digest_tick, "_transport", lambda: FakeTelegram(on_call=lambda u, p: calls.append(p)))
    monkeypatch.setenv("RUBY_NOW", (ist_2100 - timedelta(minutes=30)).isoformat())
    assert digest_tick.main() == 0 and calls == []                # IST 20:30: not due
    monkeypatch.setenv("RUBY_NOW", ist_2100.isoformat())
    assert digest_tick.main() == 0 and len(calls) == 1
    assert schedule.get_shape() is None
    conn = store.open_store(data)
    assert [r[0] for r in conn.execute("SELECT local_date FROM digest_runs")] == ["2026-12-07"]
    assert [r[0] for r in conn.execute("SELECT local_date FROM digest_items")] == ["2026-12-07"]
    assert not digest.due(conn, ist_2100 + timedelta(minutes=30), cfg)       # once per user day
