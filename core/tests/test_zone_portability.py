"""T1 zone portability characterization (first wave, clock) as migrated by W2 zones.

Three parts:

1. New York stays the default everywhere. W2 zones: a ``ruby-controls/v4`` file whose hours name any other valid IANA
   zone is now ACCEPTED at validate / preview / save (and read as ``ok`` when hand-written); invalid zones are still
   refused and then the runtime falls back to the legacy New York grid.
2. The two hours enforcements (the tick gate that decides whether a check runs, and the send floor in
   ``caps.global_claim``) are exercised through the real Controls save / read path in foreign zones (no test seam
   any more). Covered: half-hour and 45-minute offsets, spring gap, repeated hour, local day rollover.
3. Consumers migrated by W2 zones (bands / slot keys, repeated-hour dedupe, daily limits, support quiet, dream
   window) are pinned on the user's zone (``test_follows_hours_zone_*``). Consumers owned by other W2 lanes still
   compute on New York and stay pinned as ``test_still_new_york_*`` (grants and Missions / ideas: boundaries lane;
   the */30 cron grid: surfaces lane); see ``evidence-zones/report.md``.
"""
import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from conftest import REPO
from ruby import caps, controls, dream, hours as H, ideas, schedule, store
from ruby import support_budget as sb
from ruby.hands import authority

NY = "America/New_York"
UTC = timezone.utc
FOREIGN = ("Europe/London", "Asia/Kolkata", "Asia/Kathmandu", "America/Los_Angeles", "Australia/Sydney",
           "Australia/Lord_Howe", "UTC")


def every_day(s, e):
    return {d: {"start": s, "end": e} for d in H.DAYS}


def hours_block(tz, s="08:00", e="22:00", days=None):
    return {"timezone": tz, "days": days or every_day(s, e), "evening_from": "19:00", "quiet_extra": [],
            "busy_suppression": False}


def v4(tz, s="08:00", e="22:00", days=None):
    return {"schema": "ruby-controls/v4", "profile": "ruby",
            "intensity": {"default": "close", "schedule": [], "custom": None}, "override": None,
            "hours": hours_block(tz, s, e, days), "follow_through": {}}


def wall_open(tz, t, s, e):
    loc = t.astimezone(ZoneInfo(tz))
    return H.mins(s) <= loc.hour * 60 + loc.minute < H.mins(e)


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    monkeypatch.setenv("RUBY_NO_NETWORK", "1")
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME"):
        monkeypatch.delenv(k, raising=False)
    return d


@pytest.fixture
def foreign_zones():
    """W2 zones: no seam any more; foreign zones go through the real ``hours.validate`` and Controls save path."""
    assert H.validate(hours_block("Asia/Kolkata"))["timezone"] == "Asia/Kolkata"


def save(data, doc, at):
    dg = controls.preview(data, doc, now=at)["digest"]
    return controls.save(data, doc, base_revision=controls.read_revision(data), now=at, digest=dg)


def tick_gate(data, t):
    return controls.tick_gate(data, t)


def send_floor(data, t):
    return controls.floor_open(controls.effective(data, t), t)


# ================================================================ 1. defaults + settings acceptance (W2 zones)

def test_new_york_is_still_the_default_everywhere():
    assert H.LEGACY_TZ == H.RUNTIME_TZ == H.DEFAULT["timezone"] == schedule.TZ_NAME == NY
    assert H.legacy_hours()["timezone"] == NY
    assert controls.DND_DEFAULT["timezone"] == NY
    assert controls.describe_v4()["runtime_timezone"] == NY
    assert authority.LOCAL_TZ == NY
    assert ideas.tz_name() == NY
    jobs = json.loads((REPO / "jobs" / "jobs.json").read_text())["jobs"]
    assert jobs and all(j["timezone"] == NY for j in jobs)


@pytest.mark.parametrize("tz", FOREIGN)
def test_settings_accept_every_valid_foreign_zone(data, tz):
    at = datetime(2026, 12, 7, 12, tzinfo=UTC)
    assert H.validate(hours_block(tz))["timezone"] == tz
    assert controls.validate(v4(tz), profile="ruby")["hours"]["timezone"] == tz
    assert controls.preview(data, v4(tz), now=at)["digest"]
    assert save(data, v4(tz), at)["revision"] == 1
    eff = controls.effective(data, at)
    assert (eff.source_state, eff.v4, eff.hours["timezone"]) == ("ok", True, tz)


@pytest.mark.parametrize("tz", ("Mars/Base", "../etc/passwd", "posix/Europe/London", "Factory", "localtime", ""))
def test_settings_still_refuse_invalid_zones_and_write_nothing(data, tz):
    at = datetime(2026, 12, 7, 12, tzinfo=UTC)
    with pytest.raises(H.HoursError) as e:
        H.validate(hours_block(tz))
    assert e.value.code == "invalid:hours_timezone"
    for call in (lambda: controls.validate(v4(tz), profile="ruby"),
                 lambda: controls.preview(data, v4(tz), now=at),
                 lambda: controls.save(data, v4(tz), base_revision=0, now=at, digest="x" * 64)):
        with pytest.raises(controls.ControlsError) as e:
            call()
        assert e.value.code == "invalid:hours_timezone"
    assert controls.read_revision(data) == 0
    assert not (data / "controls" / controls.SETTINGS).exists()


def test_new_york_v4_settings_still_accepted(data):
    at = datetime(2026, 12, 7, 12, tzinfo=UTC)
    assert save(data, v4(NY), at)["revision"] == 1
    eff = controls.effective(data, at)
    assert eff.v4 and eff.hours["timezone"] == NY and eff.source_state == "ok"


def _hand_write(data, tz, s="08:00", e="22:00"):
    d = controls._cdir(data, create=True)
    doc = {**v4(tz, s, e), "revision": 1, "saved_at": "2026-12-07T00:00:00+00:00", "saved_via": "test"}
    (d / controls.SETTINGS).write_text(json.dumps(doc))


def test_hand_written_foreign_zone_file_is_read_and_runs_the_users_grid(data):
    _hand_write(data, "Asia/Kolkata", "08:00", "22:00")
    at = datetime(2026, 12, 7, 4, 30, tzinfo=UTC)               # Kolkata 10:00, New York 23:30
    eff = controls.effective(data, at)
    assert (eff.source_state, eff.code, eff.v4, eff.hours["timezone"]) == ("ok", None, True, "Asia/Kolkata")
    assert tick_gate(data, at) and send_floor(data, at)          # the user's 10:00 is open
    conn = store.open_store(data)
    assert caps.global_claim(conn, at, surface="x", kind="offer") is None


def test_hand_written_invalid_zone_file_is_invalid_and_runs_the_new_york_grid(data):
    _hand_write(data, "Mars/Base", "00:00", "24:00")
    at = datetime(2026, 12, 7, 4, 30, tzinfo=UTC)               # New York 23:30
    eff = controls.effective(data, at)
    assert (eff.source_state, eff.code, eff.v4) == ("invalid", "invalid:hours_timezone", False)
    assert eff.hours == H.legacy_hours()
    assert not tick_gate(data, at) and not send_floor(data, at)   # NY legacy grid [08:00, 23:00) is closed
    conn = store.open_store(data)
    assert caps.global_claim(conn, at, surface="x", kind="offer") == "controls_off_hours"


# ================================================================ 2. both gates in foreign zones (real settings)

@pytest.mark.parametrize("tz", ("Europe/London", "Asia/Kolkata", "Asia/Kathmandu", "America/Los_Angeles",
                                "Australia/Sydney", "Australia/Lord_Howe"))
def test_tick_gate_and_send_floor_follow_the_hours_zone_over_two_days(data, foreign_zones, tz):
    save(data, v4(tz, "08:00", "22:00"), datetime(2026, 12, 6, tzinfo=UTC))
    t = datetime(2026, 12, 7, tzinfo=UTC)
    end, disagree_with_ny = t + timedelta(hours=48), 0
    while t < end:
        want = wall_open(tz, t, "08:00", "22:00")
        assert tick_gate(data, t) is want, (tz, t)
        assert send_floor(data, t) is want, (tz, t)
        disagree_with_ny += want != wall_open(NY, t, "08:00", "22:00")
        t += timedelta(minutes=15)
    assert disagree_with_ny > 0                                    # the zone really is exercised


def test_final_send_gate_follows_kolkata_not_new_york(data, foreign_zones):
    save(data, v4("Asia/Kolkata", "08:00", "22:00"), datetime(2026, 12, 6, tzinfo=UTC))
    conn = store.open_store(data)
    ist_open_ny_night = datetime(2026, 12, 7, 6, 30, tzinfo=UTC)   # IST 12:00, NY 01:30
    ist_night_ny_open = datetime(2026, 12, 7, 18, 30, tzinfo=UTC)  # IST 00:00, NY 13:30
    assert caps.global_claim(conn, ist_night_ny_open, surface="x", kind="offer") == "controls_off_hours"
    assert caps.global_claim(conn, ist_open_ny_night, surface="x", kind="offer") is None
    assert conn.execute("SELECT count(*) FROM send_ledger").fetchone()[0] == 1


def test_half_hour_zone_edges(data, foreign_zones):
    save(data, v4("Asia/Kolkata", "08:00", "22:00"), datetime(2026, 12, 6, tzinfo=UTC))
    for at, want in ((datetime(2026, 12, 7, 2, 29, tzinfo=UTC), False),   # IST 07:59
                     (datetime(2026, 12, 7, 2, 30, tzinfo=UTC), True),    # IST 08:00
                     (datetime(2026, 12, 7, 16, 29, tzinfo=UTC), True),   # IST 21:59
                     (datetime(2026, 12, 7, 16, 30, tzinfo=UTC), False)):  # IST 22:00
        assert tick_gate(data, at) is want and send_floor(data, at) is want, at


def test_spring_gap_start_opens_at_next_existing_minute_in_london(data, foreign_zones):
    save(data, v4("Europe/London", "01:30", "05:00"), datetime(2026, 3, 1, tzinfo=UTC))
    # 2026-03-29: 01:00 GMT -> 02:00 BST; 01:30 does not exist
    assert H.instant("Europe/London", date(2026, 3, 29), H.mins("01:30")) == \
        datetime(2026, 3, 29, 2, 0, tzinfo=ZoneInfo("Europe/London"))
    before, first = datetime(2026, 3, 29, 0, 59, tzinfo=UTC), datetime(2026, 3, 29, 1, 0, tzinfo=UTC)
    assert not tick_gate(data, before) and not send_floor(data, before)    # 00:59 GMT
    assert tick_gate(data, first) and send_floor(data, first)              # 02:00 BST


def test_repeated_hour_in_london_both_gates_open_both_times_one_ledger_day(data, foreign_zones):
    save(data, v4("Europe/London", "01:00", "02:00"), datetime(2026, 10, 1, tzinfo=UTC))
    bst, gmt = datetime(2026, 10, 25, 0, 30, tzinfo=UTC), datetime(2026, 10, 25, 1, 30, tzinfo=UTC)  # 01:30 x2
    for at in (bst, gmt):
        assert tick_gate(data, at) and send_floor(data, at), at
    after = datetime(2026, 10, 25, 2, 0, tzinfo=UTC)                        # 02:00 GMT
    assert not tick_gate(data, after) and not send_floor(data, after)
    # The open span is two real hours on the repeated day (the hours do not shrink or stretch further).
    w = H.window_instants(controls.effective(data, bst).hours, date(2026, 10, 25))
    assert w[0].astimezone(UTC) == datetime(2026, 10, 25, 0, 0, tzinfo=UTC)
    assert w[1].astimezone(UTC) == datetime(2026, 10, 25, 2, 0, tzinfo=UTC)


def test_day_rollover_uses_the_users_weekday(data, foreign_zones):
    days = every_day("08:00", "22:00")
    days["mon"] = "off"
    save(data, v4("Asia/Tokyo", days=days), datetime(2026, 12, 1, tzinfo=UTC))
    tokyo_mon_10 = datetime(2026, 12, 7, 1, 0, tzinfo=UTC)     # Tokyo Mon 10:00 = NY Sun 20:00
    tokyo_sun_10 = datetime(2026, 12, 6, 1, 0, tzinfo=UTC)     # Tokyo Sun 10:00 = NY Sat 20:00
    assert not tick_gate(data, tokyo_mon_10) and not send_floor(data, tokyo_mon_10)
    assert tick_gate(data, tokyo_sun_10) and send_floor(data, tokyo_sun_10)
    la = "America/Los_Angeles"
    save(data, v4(la, "08:00", "22:00"), datetime(2026, 12, 1, tzinfo=UTC))
    la_sun_2130 = datetime(2026, 12, 7, 5, 30, tzinfo=UTC)     # LA Sun 21:30 = NY Mon 00:30
    assert tick_gate(data, la_sun_2130) and send_floor(data, la_sun_2130)


def test_still_new_york_45_minute_zone_never_sees_a_fire_on_its_own_half_hour_grid():
    """SURFACES LANE (jobs.json): the installed cron grid fires on New York's */30 (UTC :00/:30); Kathmandu (+05:45)
    hours sit on a 30-minute grid, so every fire lands at :15/:45 local unless the job runs in the user's zone."""
    t, minutes = datetime(2026, 12, 7, tzinfo=ZoneInfo(NY)), set()
    for _ in range(48):
        minutes.add(t.astimezone(ZoneInfo("Asia/Kathmandu")).minute)
        t = (t.astimezone(UTC) + timedelta(minutes=30)).astimezone(ZoneInfo(NY))
    assert minutes == {15, 45}


# ================================================================ 3. consumers on the user's zone (W2 zones)

def test_follows_hours_zone_bands_and_slot_keys(foreign_zones):
    """``schedule._band_v4`` / ``slot_in`` take the day shape AND the wall clock from the explicit hours."""
    h = H.validate(hours_block("Asia/Kolkata", "08:00", "22:00"))
    ist_0900_mon = datetime(2026, 12, 7, 3, 30, tzinfo=UTC)    # IST Mon 09:00 = NY Sun 22:30
    assert H.is_open(h, ist_0900_mon) and H.floor_allows(h, ist_0900_mon)
    assert schedule.band_in(ist_0900_mon, h).name == "weekday"
    assert schedule.slot_in(ist_0900_mon, None, h).key == "2026-12-07/weekday/2"
    ist_0530_tue = datetime(2026, 12, 8, 0, 0, tzinfo=UTC)     # IST Tue 05:30 (closed) = NY Mon 19:00
    assert not H.is_open(h, ist_0530_tue)
    assert schedule.band_in(ist_0530_tue, h) is None and schedule.slot_in(ist_0530_tue, None, h) is None


def test_follows_hours_zone_repeated_hour_slot_dedupe_holds_in_london():
    ny = H.validate(hours_block(NY, "01:00", "02:00"))
    a, b = datetime(2026, 11, 1, 5, 30, tzinfo=UTC), datetime(2026, 11, 1, 6, 30, tzinfo=UTC)   # 01:30 EDT / EST
    assert schedule.slot_in(a, None, ny).key == schedule.slot_in(b, None, ny).key      # one slot: no duplicate
    ldn = H.validate(hours_block("Europe/London", "01:00", "02:00"))
    a, b = datetime(2026, 10, 25, 0, 30, tzinfo=UTC), datetime(2026, 10, 25, 1, 30, tzinfo=UTC)  # 01:30 BST / GMT
    assert H.is_open(ldn, a) and H.is_open(ldn, b)
    ka, kb = schedule.slot_in(a, None, ldn), schedule.slot_in(b, None, ldn)
    assert ka is not None and ka.key == kb.key == "2026-10-25/weekend/0"   # one slot for both 01:30s


def test_follows_hours_zone_daily_limits_roll_over_at_the_users_midnight(data, foreign_zones):
    save(data, v4("Asia/Kolkata", "08:00", "22:00"), datetime(2026, 12, 6, tzinfo=UTC))
    conn = store.open_store(data)
    one_ist_day = (datetime(2026, 12, 7, 3, 30, tzinfo=UTC), datetime(2026, 12, 7, 5, 30, tzinfo=UTC))  # 09:00, 11:00
    for at in one_ist_day:
        assert caps.global_claim(conn, at, surface="x", kind="offer") is None
    days = [r[0] for r in conn.execute("SELECT local_date FROM send_ledger ORDER BY id")]
    assert days == ["2026-12-07", "2026-12-07"]       # one user day = one ledger day


def test_follows_hours_zone_support_quiet_on_the_users_clock(data, foreign_zones):
    save(data, v4("Asia/Kolkata", "08:00", "24:00"), datetime(2026, 12, 6, tzinfo=UTC))
    at = datetime(2026, 12, 7, 6, 30, tzinfo=UTC)                # IST 12:00 (open), NY 01:30
    assert send_floor(data, at)
    conn = store.open_store(data)
    assert caps.global_claim(conn, at, surface="support", kind="checkin") is None
    late = datetime(2026, 12, 7, 17, 30, tzinfo=UTC)             # IST 23:00 (open hours, support quiet), NY 12:30
    assert send_floor(data, late)
    assert caps.global_claim(conn, late, surface="support", kind="checkin") == "quiet"
    with controls.zone_scope(data, at):
        assert not sb.in_support_quiet(at) and sb.in_support_quiet(late)
    assert sb.in_support_quiet(at) and not sb.in_support_quiet(late)   # outside any scope: the legacy NY clock


def test_follows_hours_zone_dream_window_agrees_with_the_dream_gate(data, foreign_zones):
    save(data, v4("Asia/Kolkata", "08:00", "22:00"), datetime(2026, 12, 6, tzinfo=UTC))
    at = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)                # IST 23:30 (user's night), NY 13:00
    assert controls.dream_gate(data, at) is None                 # gate: off-hours gap, may run
    with controls.zone_scope(data, at):
        assert dream.night_of(at, {"window": dict(H.DREAM_WINDOW)}) == ("2026-12-07", "in")
        start, _ = dream.window_bounds("2026-12-07", {"window": dict(H.DREAM_WINDOW)})
    assert start.tzinfo == ZoneInfo("Asia/Kolkata")
    assert dream.plan(at, data)["night"] == "2026-12-07" and dream.plan(at, data)["phase"] == "in"
    assert schedule.get_shape() is None                          # no zone bleeds out of the scopes


def test_still_new_york_plan_grants_can_outlive_the_users_local_day():
    """BOUNDARIES LANE (hands/authority.py): not migrated by zones."""
    la = ZoneInfo("America/Los_Angeles")
    now = datetime(2026, 12, 7, 23, 30, tzinfo=la)               # NY 02:30 Dec 8
    exp = authority.plan_grant_expiry(now)
    assert exp == now + authority.GRANT_TTL
    assert exp > datetime(2026, 12, 8, 0, 0, tzinfo=la)          # extended past the LA user's midnight
    ist = ZoneInfo("Asia/Kolkata")
    now = datetime(2026, 12, 8, 10, 0, tzinfo=ist)               # NY 23:30 Dec 7
    assert authority.plan_grant_expiry(now) == datetime(2026, 12, 8, 10, 30, tzinfo=ist)   # cut at NY midnight
    ny = ZoneInfo(NY)
    assert authority.plan_grant_expiry(datetime(2026, 12, 7, 23, 30, tzinfo=ny)) == datetime(2026, 12, 8, tzinfo=ny)


def test_mission_uses_workspace_zone_but_legacy_routine_identity_is_stable(data, foreign_zones):
    from ruby.missions import worker
    save(data, v4("Asia/Kolkata", "08:00", "22:00"), datetime(2026, 12, 6, tzinfo=UTC))
    assert controls.effective(data, datetime(2026, 12, 7, tzinfo=UTC)).hours["timezone"] == "Asia/Kolkata"
    assert str(worker._zone(data, datetime(2026, 12, 7, tzinfo=UTC))) == "Asia/Kolkata"
    assert str(worker._zone()) == NY and str(ideas._tz()) == NY
