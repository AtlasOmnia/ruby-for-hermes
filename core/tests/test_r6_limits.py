"""R6 A -- the Controls level is the single source of Ruby's nudge limits (design decision 2026-12-05).

While valid Controls v4 settings are loaded and the level in force is a chosen one, the Controls numbers are the only
day / gap limits for pilot interrupt offers and hands reports (``caps.offer_limits``): the day cap of that local day
(weekday or weekend) counted over the whole day (evening included: Controls has one daily end time), the Controls gap
as spacing. The legacy ramp (per band, 30 min spacing) is only the fallback: no settings, invalid settings, legacy
v1-v3 files, the Installed level. Nothing exceeds ``support_budget.HARD_CEILING``. Invented data only."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from ruby import acting, caps, controls, paths, store, support_budget as sb
from ruby.schedule import band_at
from test_controls_v4 import JON_RULE, hours_block, save, v4

ET = ZoneInfo("America/New_York")
MON = (2026, 12, 7)
SAT = (2026, 12, 12)
LEVELS = ("quiet", "balanced", "active", "close", "max")


def et(d, hh, mm=0):
    return datetime(*d, hh, mm, tzinfo=ET)


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME"):
        monkeypatch.delenv(k, raising=False)
    paths.set_mode(d, "pilot", by="test", now=et((2026, 11, 20), 12))
    paths.set_ramp(d, "ceiling", by="test", now=et((2026, 11, 20), 12))
    return d


def _level(data, level, when):
    if level == "max":       # the live shape: default Close + every-day Max rule 08:00-22:00
        doc = v4(default="close", schedule=[JON_RULE])
    else:
        doc = v4(default=level)
    save(data, doc, when)


def _offers(conn, at, n, band="weekday"):
    for _ in range(n):
        store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="todoist:1",
                           text="Invented offer.", now=at, band=band, expires_at=at + timedelta(hours=20),
                           kind="offer", shadow=False)


def _cap(level, day):
    n = sb.clamp(sb.NUDGES) if level == "max" else controls.NUDGES[level]
    return n["weekend" if day == SAT else "weekday"]


def _tick_cap(level, day):
    """R6 r2 (owner 2026-12-05): the tick offers' share = day cap - 25 % kept for day-plan nudges / check-ins."""
    cap = _cap(level, day)
    return cap - (cap // 4 if cap >= 4 else 0)


def _gate(data, now):
    """(the real gate's verdict, the limits view). The verdict comes first and only from ``acting.send_gate`` (the same
    caps path as a judged offer), so these tests also run, as behaviour, against a tree without ``offer_limits``."""
    conn = store.open_store(data)
    try:
        why = acting.send_gate(conn, paths.load_config(data), now)
        fn = getattr(caps, "offer_limits", None)
        return why, (fn(conn, paths.load_config(data), band_at(now), now) if fn else {})
    finally:
        conn.close()


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("day", [MON, SAT], ids=["weekday", "weekend"])
@pytest.mark.parametrize("hh", [14, 21], ids=["daytime", "evening"])
def test_offer_cap_is_the_controls_day_cap_for_each_level(data, level, day, hh):
    _level(data, level, et(day, 7))
    cap = _tick_cap(level, day)                 # R6 r2 recorded pin edit: the tick share (was the whole day cap)
    conn = store.open_store(data)
    _offers(conn, et(day, 8), cap - 1)          # earlier today, long before: spacing passes for every level
    conn.close()
    now = et(day, hh)
    why, lim = _gate(data, now)
    assert why is None, (level, why)
    assert lim and (lim["source"], lim["scope"], lim["cap"], lim["level"]) == ("controls", "day", cap, level)
    assert lim["day_cap"] == _cap(level, day) and lim["reserve"] + lim.get("urgent", 0) == _cap(level, day) - cap
    assert ("urgent" in lim) == (level == "max")                            # issue #24: only Max keeps urgent texts
    conn = store.open_store(data)
    _offers(conn, et(day, 8, 30), 1)
    conn.close()
    why, _ = _gate(data, now)
    assert why == "cap_reached"


def test_max_weekday_ticks_reach_12_of_16_where_the_ramp_stopped_at_10_plus_2(data):
    # R6 r2 recorded pin edit (was ..._reaches_16_...): ticks get 12 of Max's 16; 4 are kept for plan nudges / check-ins
    _level(data, "max", et(MON, 7))
    conn = store.open_store(data)
    _offers(conn, et(MON, 8), 10, band="weekday")       # the ramp ceiling's whole weekday band
    _offers(conn, et(MON, 19), 1, band="evening")       # and one more in the evening
    conn.close()
    assert _gate(data, et(MON, 20, 30))[0] is None      # 11 sent today: the ramp would refuse (evening cap 2 is not hit
    conn = store.open_store(data)                       # here, but the weekday band was)
    _offers(conn, et(MON, 19, 10), 1, band="evening")
    conn.close()
    assert _gate(data, et(MON, 21))[0] == "cap_reached"   # 12 = Max weekday tick share


def test_max_weekend_reaches_8_not_the_ramp_5(data):
    _level(data, "max", et(SAT, 7))                     # R6 r2 recorded pin edit: ticks get 6 of 8 (was 8)
    conn = store.open_store(data)
    _offers(conn, et(SAT, 9), 5, band="weekend")
    conn.close()
    assert _gate(data, et(SAT, 15))[0] is None
    conn = store.open_store(data)
    _offers(conn, et(SAT, 9, 30), 1, band="weekend")
    conn.close()
    assert _gate(data, et(SAT, 15, 30))[0] == "cap_reached"


@pytest.mark.parametrize("level,gap", [("max", 20), ("close", 30), ("balanced", 60), ("quiet", 120)])
def test_spacing_is_the_controls_gap(data, level, gap):
    _level(data, level, et(MON, 7))
    conn = store.open_store(data)
    _offers(conn, et(MON, 13), 1)
    conn.close()
    assert _gate(data, et(MON, 13) + timedelta(minutes=gap - 1))[0] == "spacing"
    assert _gate(data, et(MON, 13) + timedelta(minutes=gap))[0] is None


def _ramp_checks(data):
    """Legacy ramp (ceiling): weekday band 10, evening band 2, counted per band; 30 min spacing."""
    conn = store.open_store(data)
    _offers(conn, et(MON, 8), 10, band="weekday")
    conn.close()
    why, lim = _gate(data, et(MON, 15))
    assert (why, lim["source"], lim["scope"], lim["cap"]) == ("cap_reached", "ramp", "band", 10)
    why, lim = _gate(data, et(MON, 19, 30))              # a fresh band: the evening's own 2
    assert (why, lim["cap"]) == (None, 2)
    conn = store.open_store(data)
    _offers(conn, et(MON, 19, 30), 2, band="evening")
    conn.close()
    assert _gate(data, et(MON, 21))[0] == "cap_reached"
    conn = store.open_store(data)
    _offers(conn, et(SAT, 9), 1, band="weekend")
    conn.close()
    assert _gate(data, et(SAT, 9, 25))[0] == "spacing"     # 30 min, not a Controls gap


def test_no_settings_fall_back_to_the_ramp(data):
    _ramp_checks(data)


def test_installed_level_falls_back_to_the_ramp(data):
    save(data, v4(default="current"), et(MON, 7))
    _ramp_checks(data)


def test_invalid_settings_fall_back_to_the_ramp(data):
    d = data / "controls"
    d.mkdir(exist_ok=True)
    (d / "settings.json").write_text("{not json")
    _ramp_checks(data)


def test_legacy_v3_settings_keep_the_ramp(data):
    doc = {"schema": controls.SCHEMA_V3, "profile": "ruby",
           "support": {"preset": "close", "checks": "close", "nudges": "close"},
           "support_schedule": {"level": "max", "start": "08:00", "end": "22:00"}}
    dg = controls.preview(data, doc, now=et(MON, 7))["digest"]
    controls.save(data, doc, base_revision=controls.read_revision(data), now=et(MON, 7), digest=dg)
    _ramp_checks(data)


def test_week1_ramp_without_controls_still_4_weekday(data):
    paths.set_ramp(data, "week1", by="test", now=et(MON, 7))
    conn = store.open_store(data)
    _offers(conn, et(MON, 8), 4)
    conn.close()
    why, lim = _gate(data, et(MON, 15))
    assert (why, lim["cap"], lim["ramp"]) == ("cap_reached", 4, "week1")


def test_held_max_falls_back_to_the_base_level_not_the_ramp(data):
    _level(data, "max", et(MON, 7))
    paths.hold_path(data).write_text("hold")
    conn = store.open_store(data)
    eff, _ = controls.for_conn(conn, et(MON, 14))
    lim = caps.limits_for(eff, et(MON, 14), band_at(et(MON, 14)), "pilot", "ceiling")
    conn.close()
    assert (lim["source"], lim["level"], lim["cap"], lim["spacing_min"]) == ("controls", "close", 9, 30)   # r2: 12 - 3


def test_first_day_guard_still_applies_under_max(data):
    _level(data, "max", et(MON, 7))
    raw = json.loads((data / "config.json").read_text())
    raw["installed_on"] = "2026-12-07"
    (data / "config.json").write_text(json.dumps(raw))
    conn = store.open_store(data)
    _offers(conn, et(MON, 8), 2)
    conn.close()
    assert _gate(data, et(MON, 15))[0] == "first_day_cap"


def test_shadow_stays_uncapped(data):
    _level(data, "max", et(MON, 7))
    paths.set_mode(data, "shadow", by="test", now=et(MON, 7))
    conn = store.open_store(data)
    _offers(conn, et(MON, 8), 30)
    conn.close()
    assert _gate(data, et(MON, 15))[0] is None


# ---------------------------------------------------------------- hard ceilings

def test_no_level_and_no_limit_exceeds_the_hard_ceiling(data):
    hc = sb.HARD_CEILING
    for lvl in LEVELS:
        n = sb.clamp(sb.NUDGES) if lvl == "max" else controls.NUDGES[lvl]
        assert n["weekday"] <= hc["weekday"] and n["weekend"] <= hc["weekend"]
        assert n["hour"] <= hc["per_hour"] and n["gap_min"] >= hc["min_gap_min"]
    for table in caps.RAMP_CAPS.values():               # the fallback is below the ceiling too
        assert max(table.values()) <= hc["weekday"] and table["weekend"] <= hc["weekend"]
    assert caps.GLOBAL["weekday"] <= hc["weekday"] and caps.GLOBAL["per_hour"] <= hc["per_hour"]


def test_limits_are_clamped_even_if_a_level_said_more():
    eff = SimpleNamespace(source_state="ok", v4=True, max_on=True, nudges_level="close",
                          nudges={"weekday": 99, "weekend": 99, "hour": 99, "gap_min": 1})
    lim = caps.limits_for(eff, et(MON, 14), band_at(et(MON, 14)), "pilot", "ceiling")
    assert (lim["day_cap"], lim["hour_cap"], lim["spacing_min"]) == (18, 4, 20)   # r2: day_cap (cap = 18 - 4)
    assert lim["cap"] == 14
    lim = caps.limits_for(eff, et(SAT, 14), band_at(et(SAT, 14)), "pilot", "ceiling")
    assert (lim["day_cap"], lim["cap"]) == (9, 7)


@pytest.mark.parametrize("level", LEVELS)
def test_global_budget_follows_the_level_and_stays_inside_the_ceiling(data, level):
    for day in (MON, SAT):
        _level(data, level, et(day, 7))
        conn = store.open_store(data)
        u = caps.global_used(conn, et(day, 14))
        conn.close()
        assert u["day_cap"] == _cap(level, day)
        assert u["day_cap"] <= sb.HARD_CEILING["weekend" if day == SAT else "weekday"]
        assert u["hour_cap"] == (4 if level == "max" else controls.NUDGES[level]["hour"]) <= sb.HARD_CEILING["per_hour"]


# ---------------------------------------------------------------- status shows what applies

def test_status_shows_the_limit_in_force(data):
    _level(data, "max", et(MON, 7))
    st = controls.status(data, et(MON, 20))
    lim = st["limits"]
    assert (lim["source"], lim["level"], lim["cap"], lim["hour_cap"], lim["spacing_min"]) == \
        ("controls", "max", 12, 4, 20)                                   # R6 r2: the tick share (was 16)
    # issue #24 recorded pin edit (was: reserve 4): 3 of those 4 are for urgent offers only
    assert (lim["day_cap"], lim["reserve"], lim["urgent"]) == (16, 1, 3) and lim["global_budget"]["reserve"] == 1
    assert lim["band"] == "evening" and lim["scope"] == "day" and lim["weekend"] is False
    assert lim["hard_ceiling"] == sb.HARD_CEILING and lim["mode"] == "pilot"
    assert lim["global_budget"]["source"] == "controls" and lim["global_budget"]["day_cap"] == 16
    assert st["v4"]["level"] == "max" and st["v4"]["source"] == "schedule"


def test_status_shows_the_ramp_when_installed(data):
    save(data, v4(default="current"), et(MON, 7))
    lim = controls.status(data, et(SAT, 12))["limits"]
    assert (lim["source"], lim["cap"], lim["ramp"], lim["band"], lim["scope"]) == ("ramp", 5, "ceiling", "weekend",
                                                                                  "band")
    assert lim["global_budget"]["source"] == "installed" and lim["global_budget"]["day_cap"] == 6


def test_legacy_status_has_no_limits_block(data):
    assert "limits" not in controls.status(data, et(MON, 12))     # v1-v3 / absent: byte-identical status


# ---------------------------------------------------------------- end to end through the real tick

def _busy_monday(monkeypatch, W):
    """Twenty invented personal tasks, a new one every 30 min from 07:00 on Monday 2026-11-23 (ticks 07:00-16:30)."""
    from judge_helpers import task
    world = []
    for i in range(20):
        at = datetime(2026, 11, 23, 7, tzinfo=ET) + timedelta(minutes=30 * i)
        ref = f"todoist:{100 + i}"
        world.append((ref, at, task(100 + i, "2026-11-23", title=f"Invented chore {i}"),
                      f"Invented chore {i} is due today.", f"Invented chore {i} is due today."))
    monkeypatch.setattr(W, "WORLD", world)
    monkeypatch.setattr(W, "TEXT", {r: x for r, _, _, x, _ in world})
    monkeypatch.setattr(W, "WHY", {r: y for r, _, _, _, y in world})
    monkeypatch.setattr(W, "ORDER", [r for r, *_ in world])
    monkeypatch.setattr(W, "DAYS", ((2026, 11, 23),))


@pytest.mark.parametrize("setting", [None, "close", "max"])
def test_tick_world_sends_what_the_level_allows(tmp_path, monkeypatch, setting):
    """Through the real tick, a busy invented Monday: no Controls settings = the installed week-1 ramp (4 offers on a
    weekday, stopped by ``cap_reached``); Close = its 12 / day; Max (rule 08:00-22:00) = the 16 / day budget (offers
    plus Max's own support reset, all counted in the one ledger), never more."""
    import interrupt_world as W
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME"):
        monkeypatch.delenv(k, raising=False)
    _busy_monday(monkeypatch, W)
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    if setting is not None:
        save(d, v4(default="close", schedule=[JON_RULE] if setting == "max" else [],
                   hrs=hours_block("07:00", "22:00")), datetime(2026, 11, 20, 12, tzinfo=ET))
    r = W.run_world(d, "off")
    offers = [t for t in r["ticks"] if t[1] == "offer" and t[2] == "sent"]
    reasons = {t[2] for t in r["ticks"]}
    conn = store.open_store(d)
    counted = conn.execute("SELECT count(*) FROM send_ledger WHERE counted = 1").fetchone()[0]
    conn.close()
    # R6 r2 recorded pin edit (was Close 12 / 12, Max > 12 / 16): a quarter of the day is kept for day-plan nudges and
    # agreed check-ins, so ticks (and Max's own reset, also unreserved) stop at 9 (Close) / 12 (Max)
    if setting is None:
        assert len(offers) == 4 and "cap_reached" in reasons
    elif setting == "close":
        assert len(offers) == 9 and counted == 9
    else:
        # F9 recorded pin edit (was: len(offers) <= 12 and counted == 12): judge offers are now also at least an hour
        # apart, so this world's half-hourly Max checks send every other one (10) plus Max's own reset
        assert len(offers) == 10 and counted == 11 and "judge_spacing" in reasons
    assert counted <= sb.HARD_CEILING["weekday"]
