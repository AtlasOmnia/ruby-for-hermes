"""W2 boundaries: approvals (plan grants, reschedule options) and Missions use the user's local midnight.

Baseline ``hours.validate`` refuses every zone but New York, so foreign zones reach the runtime only through a
TEST-ONLY synthetic double of ``controls.effective`` (a real Effective with ``v4=True`` and a different
``hours.timezone``). Nothing here touches the network, a real profile, or the process TZ. Synthetic data only.
"""
from __future__ import annotations

import dataclasses
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from ruby import controls, ideas, issuer, mission_bridge as mb, reschedule, store
from ruby.hands import authority
from ruby.missions import worker
from test_dayplan_live import queues  # noqa: F401  (the Day Driver journey's calendar / hands queues)

UTC = timezone.utc
NY, LA = "America/New_York", "America/Los_Angeles"
CHAT, USER = "1001", "2002"
ZONES = (NY, LA, "Europe/London", "Asia/Kolkata", "Asia/Kathmandu", "Australia/Lord_Howe", "America/Santiago",
         "America/Havana", "Pacific/Chatham", "UTC")
BAD_ZONES = ("Not/AZone", "", None, 5, "../etc/passwd", "/etc/localtime", "America/New_York\n", "a" * 200)


def la(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=ZoneInfo(LA))


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    monkeypatch.setenv("RUBY_NO_NETWORK", "1")
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME"):
        monkeypatch.delenv(k, raising=False)
    return d


def effective_double(monkeypatch, tz, *, v4=True):
    """TEST-ONLY: the real resolver's Effective, re-labelled as a v4 file whose hours zone is ``tz``."""
    real = controls.effective
    calls = []

    def fake(data, now):
        calls.append((Path(data), now))
        eff = real(data, now)
        return dataclasses.replace(eff, v4=v4, hours=dict(eff.hours, timezone=tz))
    monkeypatch.setattr(controls, "effective", fake)
    return calls


# ================================================================ 1. plan_grant_expiry (isolated Hands package)

def test_la_2330_plan_grant_stops_at_la_midnight_not_two_hours_later():
    now = la(2026, 12, 7, 23, 30)                                  # NY 02:30 Dec 8
    exp = authority.plan_grant_expiry(now, timezone_name=LA)
    assert exp == la(2026, 12, 8) and exp - now == timedelta(minutes=30)
    legacy = authority.plan_grant_expiry(now)                      # default stays New York (legacy)
    assert legacy == now + authority.GRANT_TTL


def test_rollover_and_ttl_cap_in_the_users_zone():
    assert authority.plan_grant_expiry(la(2026, 12, 7, 22, 30), timezone_name=LA) == la(2026, 12, 8)
    assert authority.plan_grant_expiry(la(2026, 12, 7, 21, 0), timezone_name=LA) == la(2026, 12, 7, 23, 0)
    assert authority.plan_grant_expiry(la(2026, 12, 8, 0, 0), timezone_name=LA) == la(2026, 12, 8, 2, 0)
    ist = ZoneInfo("Asia/Kolkata")
    now = datetime(2026, 12, 8, 10, 0, tzinfo=ist)                 # NY 23:30: no longer cut at NY midnight
    assert authority.plan_grant_expiry(now, timezone_name="Asia/Kolkata") == now + authority.GRANT_TTL


def test_default_is_legacy_new_york():
    assert authority.LOCAL_TZ == NY
    now = datetime(2026, 12, 8, 4, 0, tzinfo=UTC)                  # NY 23:00
    assert authority.plan_grant_expiry(now) == authority.plan_grant_expiry(now, timezone_name=NY)
    assert authority.plan_grant_expiry(now) == datetime(2026, 12, 8, tzinfo=ZoneInfo(NY))


@pytest.mark.parametrize("bad", BAD_ZONES)
def test_invalid_zone_is_rejected(bad):
    with pytest.raises(ValueError):
        authority.plan_grant_expiry(datetime(2026, 12, 8, 4, 0, tzinfo=UTC), timezone_name=bad)


def test_naive_now_is_rejected():
    with pytest.raises(ValueError):
        authority.plan_grant_expiry(datetime(2026, 12, 8, 4, 0), timezone_name=LA)


@pytest.mark.parametrize("tz", ZONES)
@pytest.mark.parametrize("start", [datetime(2026, 3, 7, tzinfo=UTC), datetime(2026, 4, 3, tzinfo=UTC),
                                   datetime(2026, 9, 4, tzinfo=UTC), datetime(2026, 10, 31, tzinfo=UTC),
                                   datetime(2027, 3, 13, tzinfo=UTC)])
def test_cap_never_past_ttl_or_the_local_day_across_dst(tz, start):
    """Every 15 min for 72 h around DST changes: exp <= now + 2 h real time, never in the next local day, and when
    it is shorter than the TTL it is exactly the first instant of the next local day (spring gaps included)."""
    zone = ZoneInfo(tz)
    for i in range(72 * 4):
        now = start + timedelta(minutes=15 * i)
        for shown in (now, now.astimezone(zone)):                  # UTC or local wall input: same instants
            exp = authority.plan_grant_expiry(shown, timezone_name=tz)
            e, n = exp.astimezone(UTC), now.astimezone(UTC)
            assert n < e <= n + authority.GRANT_TTL
            today = n.astimezone(zone).date()
            assert (e - timedelta(seconds=1)).astimezone(zone).date() == today
            if e < n + authority.GRANT_TTL:
                assert e.astimezone(zone).date() > today


def test_spring_forward_with_local_wall_input_is_two_real_hours_not_three():
    ny = ZoneInfo(NY)
    now = datetime(2027, 3, 14, 1, 30, tzinfo=ny)                  # 01:30 EST; 02:00 does not exist
    exp = authority.plan_grant_expiry(now, timezone_name=NY)
    assert exp.astimezone(UTC) - now.astimezone(UTC) == authority.GRANT_TTL
    fall = datetime(2026, 11, 1, 0, 30, tzinfo=ny)                 # 00:30 EDT; 01:00-02:00 repeats
    exp = authority.plan_grant_expiry(fall, timezone_name=NY)
    assert exp.astimezone(UTC) - fall.astimezone(UTC) == authority.GRANT_TTL


def test_midnight_spring_gap_ends_at_the_real_start_of_the_next_day():
    scl = ZoneInfo("America/Santiago")
    now = datetime(2026, 9, 5, 23, 30, tzinfo=scl)                 # 24:00 -> 01:00 on 2026-09-06
    exp = authority.plan_grant_expiry(now, timezone_name="America/Santiago").astimezone(UTC)
    assert exp - now.astimezone(UTC) == timedelta(minutes=30)
    assert exp.astimezone(scl).date() == date(2026, 9, 6)
    assert (exp - timedelta(seconds=1)).astimezone(scl).date() == date(2026, 9, 5)


# ================================================================ 2. the trusted resolver (ideas.tz_name)

def test_resolver_default_legacy_and_v4_trusted(data, monkeypatch):
    now = datetime(2026, 12, 8, 7, 30, tzinfo=UTC)
    assert ideas.tz_name() == NY and ideas.tz_name(data, now) == NY          # no settings -> legacy
    calls = effective_double(monkeypatch, LA)
    assert ideas.tz_name(data, now) == LA and calls == [(data, now)]
    effective_double(monkeypatch, LA, v4=False)                               # v1-v3: legacy zone only
    assert ideas.tz_name(data, now) == NY


@pytest.mark.parametrize("bad", ["Not/AZone", "../x", None])
def test_resolver_rejects_invalid_v4_zone(data, monkeypatch, bad):
    effective_double(monkeypatch, bad)
    with pytest.raises(ideas.IdeasError) as exc:
        ideas.tz_name(data, datetime(2026, 12, 8, tzinfo=UTC))
    assert exc.value.code == "invalid:hours_timezone"


def test_resolver_needs_an_aware_now(data):
    with pytest.raises(ValueError):
        ideas.tz_name(data, None)


# ================================================================ 3. producer: the grant issuer

def _issue_plan(data, now, request_id="rq-boundaries-1", params=None):
    conn = store.open_store(data)
    root = data / "q"
    (root / "grants").mkdir(parents=True, exist_ok=True)
    doc = {"request_id": request_id, "action_type": "calendar.block.create",
           "params": params if params is not None else {"blocks": [1]}}
    try:
        gid = issuer.issue(conn, root, doc, source={"chat_id": CHAT, "message_id": "9", "user_id": USER}, now=now,
                           queue="calendar", plan=True)
        conn.commit()
        grant = json.loads((root / "grants" / f"{gid}.json").read_text())
        row = conn.execute("SELECT expires_at FROM grants_issued WHERE grant_id = ?", (gid,)).fetchone()
        return grant, row[0]
    finally:
        conn.close()


def test_issuer_plan_grant_uses_the_trusted_v4_zone(data, monkeypatch):
    effective_double(monkeypatch, LA)
    now = la(2026, 12, 7, 23, 30).astimezone(UTC)
    grant, recorded = _issue_plan(data, now, params={"timezone": "Asia/Kolkata"})   # request zone is ignored
    exp = authority.parse_ts(grant["expires_at"])
    assert exp == la(2026, 12, 8) and authority.parse_ts(recorded) == exp


def test_issuer_plan_grant_default_is_new_york(data):
    now = la(2026, 12, 7, 23, 30).astimezone(UTC)                  # no settings file: legacy zone
    grant, _ = _issue_plan(data, now)
    assert authority.parse_ts(grant["expires_at"]) == now + authority.GRANT_TTL
    now = datetime(2026, 12, 8, 4, 30, tzinfo=UTC)                 # NY 23:30
    grant, _ = _issue_plan(data, now, request_id="rq-boundaries-2")
    assert authority.parse_ts(grant["expires_at"]) == datetime(2026, 12, 8, tzinfo=ZoneInfo(NY))


def test_issuer_refuses_invalid_zone_and_writes_nothing(data, monkeypatch):
    effective_double(monkeypatch, "Not/AZone")
    with pytest.raises(issuer.IssueError):
        _issue_plan(data, datetime(2026, 12, 8, 7, 30, tzinfo=UTC))
    assert list((data / "q" / "grants").iterdir()) == []
    conn = store.open_store(data)
    try:
        assert conn.execute("SELECT COUNT(*) FROM grants_issued").fetchone()[0] == 0
    finally:
        conn.close()


def test_non_plan_grant_keeps_the_plain_ttl(data, monkeypatch):
    effective_double(monkeypatch, LA)
    conn = store.open_store(data)
    root = data / "q"
    (root / "grants").mkdir(parents=True)
    now = la(2026, 12, 7, 23, 30).astimezone(UTC)
    doc = {"request_id": "rq-boundaries-3", "action_type": "todoist.reschedule", "params": {}}
    gid = issuer.issue(conn, root, doc, source={"chat_id": CHAT, "message_id": "9", "user_id": USER}, now=now,
                       queue="hands")
    conn.close()
    grant = json.loads((root / "grants" / f"{gid}.json").read_text())
    assert authority.parse_ts(grant["expires_at"]) == now + authority.GRANT_TTL


@pytest.mark.parametrize("tz,minute,minutes,count", [
    ("Asia/Tokyo", 9, 51, 3), (None, 9, 120, 3),
    ("Asia/Tokyo", 30, 30, 2), (None, 30, 120, 2),
])
def test_day_driver_go_reply_grants_end_at_the_users_midnight(data_dir, queues, monkeypatch, tz, minute, minutes, count):
    """Check local midnight and the default TTL both before and during the first block."""
    from dayplan_helpers import t
    from test_dayplan_live import plan_msg, planned
    from test_s17_consent import go, grants
    calq, _ = queues
    planned(data_dir)
    if tz:
        effective_double(monkeypatch, tz)
    out = go(data_dir, plan_msg(data_dir), t(9, minute))
    assert out["accepted"] is True and out["blocks"] == count, out
    assert out["partial"] is (count < 3)
    gs = grants(calq)
    assert len(gs) == count
    for g in gs:
        issued, expires = (authority.parse_ts(g[k]) for k in ("issued_at", "expires_at"))
        assert issued == t(9, minute) and expires - issued == timedelta(minutes=minutes)


# ================================================================ 4. producer: reschedule options

def _task(**kw):
    rec = {"source": "todoist", "ref": "todoist:101", "lane": "personal", "fp": "0123456789abcdef",
           "due": "2026-12-07", "due_has_time": False, "recurring": False, "deadline_state": "none",
           "deadline": None, "evidence_sources": ["todoist"]}
    rec.update(kw)
    return rec


def test_reschedule_option_expires_at_the_users_midnight_and_uses_their_today():
    now = la(2026, 12, 7, 23, 30)                                  # LA Dec 7, NY Dec 8
    o = reschedule.propose_todoist_date(_task(), "2026-12-07", now=now, timezone_name=LA)
    assert isinstance(o, reschedule.Refusal) and o.code == "no_change"        # LA today accepted (not past_date)
    o = reschedule.propose_todoist_date(_task(), "2026-12-08", now=now, timezone_name=LA)
    assert isinstance(o, reschedule.Option), o
    assert authority.parse_ts(o.expires_at) == la(2026, 12, 8)
    legacy = reschedule.propose_todoist_date(_task(due="2026-12-06"), "2026-12-07", now=now)
    assert isinstance(legacy, reschedule.Refusal) and legacy.code == "past_date"   # NY default: already Dec 8
    with pytest.raises(ValueError):
        reschedule.propose_todoist_date(_task(), "2026-12-08", now=now, timezone_name="Not/AZone")


# ================================================================ 5. Missions

def test_worker_zone_follows_trusted_settings(data, monkeypatch):
    now = datetime(2026, 12, 8, 7, 30, tzinfo=UTC)
    assert worker._zone().key == NY and worker._zone(data, now).key == NY
    effective_double(monkeypatch, LA)
    assert worker._zone(data, now).key == LA


def _mission_ws(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parent / "missions"))
    from test_runtime_support import NOW, enroll, make_ws
    ws = make_ws(tmp_path)
    enroll(ws)
    return ws, NOW


def test_worker_run_passes_the_users_day_zone_to_the_engine(tmp_path, monkeypatch):
    from ruby.missions import configuration as C, engine
    ws, now = _mission_ws(tmp_path)
    seen = {}
    monkeypatch.setattr(C, "gate_state", lambda *a, **k: None)              # synthetic: gate open
    monkeypatch.setattr(engine, "run_once", lambda *a, **k: seen.update(k) or {"status": "ran"})
    effective_double(monkeypatch, LA)
    assert worker.run(ws, now=now) == {"status": "ran"}
    assert seen["day_zone"].key == LA
    effective_double(monkeypatch, "Not/AZone")
    seen.clear()
    assert worker.run(ws, now=now) == {"status": "refused", "reason": "invalid:hours_timezone"}
    assert seen == {}                                                        # nothing ran


def test_engine_day_cap_rolls_over_at_la_midnight_not_ny(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parent / "missions"))
    from test_engine_support import Prep, event, make_data, settings
    from ruby.missions import engine
    t1 = la(2026, 12, 15, 20, 0).astimezone(UTC)                    # LA Tue 20:00 = NY Tue 23:00
    t2 = la(2026, 12, 15, 22, 0).astimezone(UTC)                    # LA Tue 22:00 = NY Wed 01:00
    evs = [event(f"a-{i}", hours=24 + i, now=t1) for i in range(4)]
    evs_b = [event(f"b-{i}", hours=24 + i, now=t2) for i in range(4)]
    for name, zone, second in ((NY, ZoneInfo(NY), 3), (LA, ZoneInfo(LA), 0)):
        base = tmp_path / name.replace("/", "_")
        base.mkdir()
        data, s = make_data(base), settings()

        def run(e, now):
            return engine.run_once(data, s, e, now=now, gate=lambda: True, prepare=Prep(), day_zone=zone)
        assert len(run(evs, t1)["admitted"]) == 3
        out = run(evs + evs_b, t2)                       # NY: a new day (cap reset); LA: same day, still capped
        assert len(out["admitted"]) == second, (name, out)


def test_mission_offer_text_shows_the_users_zone():
    view = {"confirm_code": "ABC123", "expires_at": "2026-12-08T08:00:00+00:00", "kind": "undo"}
    assert "before Tue Dec 08 00:00" in mb.offer_text(view, timezone_name=LA)
    assert "before Tue Dec 08 03:00" in mb.offer_text(view)                   # legacy New York
    with pytest.raises(ValueError):
        mb.offer_text(view, timezone_name="Not/AZone")


@pytest.mark.parametrize("tz", ["Europe/London", "Not/AZone"])
def test_mission_offer_delivery_uses_the_trusted_zone_or_refuses_before_sending(tmp_path, monkeypatch, tz):
    """Public entry point ``mission_bridge.deliver`` (Ruby's real sender, injected offline Telegram) at 09:30 ET =
    14:30 London, inside the double's hours. The offer deadline is worded on the user's clock."""
    sys.path.insert(0, str(Path(__file__).resolve().parent / "missions"))
    from test_reply_support import T0, ReplyWorld
    w = ReplyWorld(tmp_path, monkeypatch)
    w.enroll(T0)
    view = w.propose(w.mission(), now=T0)
    effective_double(monkeypatch, tz)
    out = w.deliver(view["offer_id"], T0)
    if tz != "Not/AZone":
        assert out["ok"] and out["delivery"] == "confirmed", out
        until = authority.parse_ts(view["expires_at"]).astimezone(ZoneInfo(tz))
        assert until.utcoffset() != ZoneInfo(NY).utcoffset(until.replace(tzinfo=None))
        sent = [c["payload"].get("text", "") for c in w.tg.calls]
        assert len(sent) == 1 and f"before {until:%a %b %d %H:%M} " in sent[0]
    else:
        assert out == {"ok": False, "offer_id": view["offer_id"], "code": "invalid:hours_timezone"}
        assert w.conn.execute("SELECT COUNT(*) FROM offers").fetchone()[0] == 0     # nothing created or sent
        assert w.tg.calls == []
