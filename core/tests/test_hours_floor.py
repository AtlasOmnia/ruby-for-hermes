"""Controls v4 P1.4 floor tests (review risks: P1.4 must not ship without them; design decision 3: no fixed
overnight quiet, the user's off-hours ARE the quiet, enforced twice). Each barrier is tested with the OTHER one
deliberately broken: no send outside the hours with the tick gate forced open, and zero writes on an off-hours fire
with the send floor forced open. DST matrix: New York, London, Kolkata (half-hour offset, no DST), Sydney (southern
hemisphere), UTC."""
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from conftest import REPO
from ruby import caps, controls, hours as H, schedule, store, tick

ET = ZoneInfo("America/New_York")
SEND_KINDS = ("offer", "ping", "brief", "plan", "digest", "rhythm", "reset", "checkin", "conversation", "mute")


def et(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


def every_day(s, e):
    return {d: {"start": s, "end": e} for d in H.DAYS}


def v4(s="08:00", e="22:00", rules=(), default="close"):
    return {"schema": "ruby-controls/v4", "profile": "ruby",
            "intensity": {"default": default, "schedule": list(rules), "custom": None}, "override": None,
            "hours": {"timezone": "America/New_York", "days": every_day(s, e), "evening_from": "19:00",
                      "quiet_extra": [], "busy_suppression": False}, "follow_through": {}}


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME"):
        monkeypatch.delenv(k, raising=False)
    return d


def _save(data, doc, at):
    dg = controls.preview(data, doc, now=at)["digest"]
    controls.save(data, doc, base_revision=controls.read_revision(data), now=at, digest=dg)


def _claim(conn, at, kind, reply_at=None):
    return caps.global_claim(conn, at, surface="support" if kind in ("reset", "checkin", "conversation") else "x",
                             kind=kind, reply_at=reply_at)


# ---------------------------------------------------------------- send floor, tick gate broken

@pytest.mark.parametrize("kind", SEND_KINDS)
def test_no_send_outside_hours_even_with_tick_gate_broken(data, monkeypatch, kind):
    _save(data, v4("08:00", "22:00", rules=[{"days": list(H.DAYS), "start": "08:00", "end": "22:00",
                                              "level": "max"}]), et(2026, 12, 7, 7))
    monkeypatch.setattr(H, "is_open", lambda h, now: True)          # the tick gate is broken
    monkeypatch.setattr(controls, "tick_gate", lambda d, now: True)
    conn = store.open_store(data)
    for at in (et(2026, 12, 7, 22, 0), et(2026, 12, 7, 22, 30), et(2026, 12, 8, 3), et(2026, 12, 8, 7, 59)):
        assert _claim(conn, at, kind, reply_at=at - timedelta(minutes=1)) == "controls_off_hours", (kind, at)
    n = conn.execute("SELECT count(*) FROM send_ledger").fetchone()[0]
    assert n == 0
    assert _claim(conn, et(2026, 12, 8, 8, 0), "offer") is None      # inside hours the floor is open


def test_floor_blocks_an_hour_stepped_down_to_off(data, monkeypatch):
    off = {"days": ["mon"], "start": "17:00", "end": "19:00", "level": "off"}
    _save(data, v4(rules=[off]), et(2026, 12, 7, 7))
    monkeypatch.setattr(H, "is_open", lambda h, now: True)
    conn = store.open_store(data)
    assert _claim(conn, et(2026, 12, 7, 17, 30), "offer") == "controls_off_hours"
    assert _claim(conn, et(2026, 12, 7, 19, 0), "offer") is None


def test_floor_fails_closed_on_a_broken_hours_block():
    assert H.floor_allows({"timezone": "Mars/Base", "days": {}}, et(2026, 12, 7, 12)) is False
    assert H.floor_allows({}, et(2026, 12, 7, 12)) is False
    assert H.floor_allows(None, et(2026, 12, 7, 12)) is False


def test_confirmations_are_not_blocked_by_the_floor(data):
    """STOP / pause confirmations answer the user's own command (documented exemption, unchanged from v1)."""
    _save(data, v4(), et(2026, 12, 7, 7))
    conn = store.open_store(data)
    assert caps.global_claim(conn, et(2026, 12, 8, 2), surface="phone", kind="confirm") is None


def test_legacy_floor_is_the_old_cron_grid(data):
    conn = store.open_store(data)               # no settings: installed behaviour
    assert _claim(conn, et(2026, 12, 7, 23, 0), "offer") == "controls_off_hours"
    assert _claim(conn, et(2026, 12, 7, 7, 59), "offer") == "controls_off_hours"
    assert _claim(conn, et(2026, 12, 7, 22, 59), "offer") is None


# ---------------------------------------------------------------- tick gate, send floor broken

def test_off_hours_fire_writes_nothing_even_with_floor_broken(data, monkeypatch):
    _save(data, v4("08:00", "22:00"), et(2026, 12, 7, 7))
    store.open_store(data).close()
    monkeypatch.setattr(H, "floor_allows", lambda *a, **k: True)       # the send floor is broken
    db = data / "ruby.db"
    before = db.read_bytes()
    calls = []
    for name in ("open_store", "open_existing", "acquire_lease", "record_tick"):
        real = getattr(store, name)
        monkeypatch.setattr(store, name, lambda *a, _n=name, _r=real, **k: calls.append(_n) or _r(*a, **k))
    for at in (et(2026, 12, 7, 22, 0), et(2026, 12, 7, 22, 30), et(2026, 12, 8, 0, 30), et(2026, 12, 8, 7, 30)):
        r = tick.run(now=at)
        assert (r["decision"], r["writes"]) == ("off_hours", 0)
    assert calls == [] and db.read_bytes() == before
    assert not (data / "controls" / "effective.json").exists()         # not even the acknowledgement
    assert tick.run(now=et(2026, 12, 8, 8, 0))["decision"] != "off_hours"


def test_tick_gate_closed_in_an_off_rule(data):
    _save(data, v4(rules=[{"days": ["mon"], "start": "17:00", "end": "19:00", "level": "off"}]), et(2026, 12, 7, 7))
    assert tick.run(now=et(2026, 12, 7, 17, 30))["decision"] == "off_hours"
    assert tick.run(now=et(2026, 12, 7, 19, 0))["decision"] != "off_hours"


def test_widened_hours_run_outside_the_old_grid(data):
    _save(data, v4("06:00", "24:00"), et(2026, 12, 7, 5))
    assert controls.tick_gate(data, et(2026, 12, 7, 6, 30)) and controls.tick_gate(data, et(2026, 12, 7, 23, 30))
    assert not controls.tick_gate(data, et(2026, 12, 8, 5, 30))
    conn = store.open_store(data)
    assert _claim(conn, et(2026, 12, 7, 23, 30), "offer") is None


def test_bands_follow_hours(data):
    hrs = v4("07:00", "21:00")
    hrs["hours"]["days"]["sat"] = {"start": "10:00", "end": "16:00"}
    schedule.set_shape(controls.validate(hrs, profile="ruby")["hours"])
    try:
        assert schedule.band_at(et(2026, 12, 7, 7, 0)).name == "weekday"
        assert schedule.band_at(et(2026, 12, 7, 19, 30)).name == "evening"
        assert schedule.band_at(et(2026, 12, 7, 21, 0)) is None
        assert schedule.band_at(et(2026, 12, 12, 9, 30)) is None
        assert schedule.slot_at(et(2026, 12, 12, 10, 0)).key == "2026-12-12/weekend/0"
    finally:
        schedule.set_shape(None)
    assert schedule.band_at(et(2026, 12, 12, 9, 30)).name == "weekend"


# ---------------------------------------------------------------- cron grid + dream

def test_jobs_full_day_tick_grid_with_timezone():
    spec = json.loads((REPO / "jobs" / "jobs.json").read_text())
    jobs = {j["key"]: j for j in spec["jobs"]}
    assert jobs["tick"]["schedule"] == "*/30 * * * *" == schedule.CRON_SCHEDULE
    assert all(j["timezone"] == "America/New_York" for j in jobs.values())
    assert jobs["digest"]["schedule"] == "*/30 19-22 * * *" and jobs["dream"]["schedule"] == "*/30 0-8,22-23 * * *"


def test_dream_runs_only_in_a_long_enough_gap(data):
    assert controls.dream_gate(data, et(2026, 12, 7, 23, 30)) is None            # legacy: unchanged
    _save(data, v4("08:00", "22:00"), et(2026, 12, 7, 7))
    assert controls.dream_gate(data, et(2026, 12, 7, 23, 30)) is None
    _save(data, v4("06:00", "24:00"), et(2026, 12, 7, 7))
    assert controls.dream_gate(data, et(2026, 12, 7, 23, 30)) == "inside_hours"
    doc = v4("05:00", "24:00")
    doc["hours"]["days"]["mon"] = {"start": "01:00", "end": "24:00"}
    _save(data, doc, et(2026, 12, 7, 7))
    assert controls.dream_gate(data, et(2026, 12, 7, 0, 30)) == "gap_too_short"   # Sun 24:00 -> Mon 01:00


# ---------------------------------------------------------------- DST matrix (both gates agree, edges)

ZONES = ("America/New_York", "Europe/London", "Asia/Kolkata", "Australia/Sydney", "UTC")
DST_DAYS = {"America/New_York": ((2026, 3, 8), (2026, 11, 1)), "Europe/London": ((2026, 3, 29), (2026, 10, 25)),
            "Asia/Kolkata": ((2026, 3, 8), (2026, 11, 1)), "Australia/Sydney": ((2026, 4, 5), (2026, 10, 4)),
            "UTC": ((2026, 3, 8), (2026, 11, 1))}


def _h(tz, s, e):
    return H.validate({"timezone": tz, "days": every_day(s, e), "evening_from": "19:00", "quiet_extra": [],
                       "busy_suppression": False}, runtime_tz=None)


@pytest.mark.parametrize("tz", ZONES)
@pytest.mark.parametrize("win", [("01:30", "03:30"), ("08:00", "22:00"), ("00:00", "24:00"), ("02:00", "02:30")])
def test_gate_and_floor_agree_across_dst(tz, win):
    h = _h(tz, *win)
    z = ZoneInfo(tz)
    for day in DST_DAYS[tz]:
        t = datetime(*day, tzinfo=z).astimezone(timezone.utc) - timedelta(hours=2)
        end = t + timedelta(hours=30)
        while t < end:
            a, b = H.is_open(h, t), H.floor_allows(h, t)
            assert a == b, (tz, win, t)
            loc = t.astimezone(z)
            assert a == (H.mins(win[0]) <= loc.hour * 60 + loc.minute < H.mins(win[1])), (tz, t)
            t += timedelta(minutes=15)


def test_spring_forward_start_opens_at_next_existing_minute():
    h = _h("America/New_York", "02:30", "05:00")
    assert H.instant("America/New_York", datetime(2026, 3, 8).date(), H.mins("02:30")) == \
        datetime(2026, 3, 8, 3, 0, tzinfo=ET)
    assert H.is_open(h, datetime(2026, 3, 8, 7, 0, tzinfo=timezone.utc))         # 03:00 EDT
    assert not H.is_open(h, datetime(2026, 3, 8, 6, 59, tzinfo=timezone.utc))    # 01:59 EST


def test_fall_back_repeated_hour_open_both_times_and_one_slot():
    h = _h("America/New_York", "01:00", "02:00")
    first, second = datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc), datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc)
    assert H.is_open(h, first) and H.is_open(h, second) and H.floor_allows(h, second)


def test_next_start_and_stop_today_across_dst():
    h = _h("America/New_York", "08:00", "22:00")
    nxt = H.next_start(h, datetime(2026, 3, 7, 23, 0, tzinfo=ET), next_day=True)
    assert nxt == datetime(2026, 3, 8, 8, 0, tzinfo=ET) and nxt.utcoffset() == timedelta(hours=-4)
    g = H.gap(h, datetime(2026, 11, 1, 3, 0, tzinfo=ET))
    assert (g[1].astimezone(timezone.utc) - g[0].astimezone(timezone.utc)) == timedelta(hours=11)          # 22:00 EDT -> 08:00 EST: one extra hour
