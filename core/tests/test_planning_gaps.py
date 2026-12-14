"""Planning gaps logic (``ruby.planning_gaps``): real missed scheduled slots are detected after the fact and never replayed
(sleep, off-band, HOLD / DND / Off rules and DST handled), per-source coverage with missing evidence and verified
recovery, and one compact coalesced fault line. Synthetic data only; no network, no sends."""
from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace as NS

import pytest

from conftest import et
from ruby import controls, outage, schedule, store, tick
from ruby import hours as H
from ruby import planning_gaps as G
from ruby.collectors import config as collectors_config

MON = (2026, 12, 14)          # Monday
SPRING = (2027, 3, 14)        # Sunday, 02:00 -> 03:00
FALL = (2027, 11, 7)          # Sunday, 02:00 -> 01:00
SECRET = "SECRET /Users/example/Inbox private-subject"


def mon(hh, mm=0):
    return et(*MON, hh, mm)


def policy(*, hours=None, level="current", off=(), dnd=(), interval=None):
    """Synthetic controls: the Effective-like shape ``planning_gaps`` reads (hours / v4 / off_now / dnd_active / interval)."""
    def at(t):
        inside = lambda spans: any(store.to_utc(a) <= store.to_utc(t) < store.to_utc(b) for a, b in spans)  # noqa: E731
        return NS(hours=hours or H.legacy_hours(), v4=hours is not None, off_now=inside(off), dnd_active=inside(dnd),
                  interval=lambda band: interval or controls.CHECKS[level][band])
    return at


def all_day():
    return {"timezone": "America/New_York", "days": {d: {"start": "00:00", "end": "23:30"} for d in H.DAYS},
            "evening_from": "19:00", "quiet_extra": [], "busy_suppression": False}


@pytest.fixture
def conn(data_dir):
    schedule.set_shape(None)
    c = store.open_store(data_dir)
    yield c
    c.close()


def add_tick(conn, at, decision="ran_noop", *, key=None, reason="t", coverage=None):
    slot = schedule.slot_at(at)
    store.record_tick(conn, {"tick_id": f"t{at.timestamp()}{decision}", "started_at": store.iso(at),
                             "finished_at": store.iso(at), "local_date": schedule.to_local(at).date().isoformat(),
                             "slot_key": key if key is not None else (slot.key if slot else None),
                             "decision": decision, "reason": reason, "outcome": "x", "coverage": coverage})


def slots(conn):
    return {r["slot_key"]: dict(r) for r in conn.execute("SELECT * FROM planning_gaps_slots ORDER BY start_at")}


def by_status(conn, *status):
    return [k for k, r in slots(conn).items() if r["status"] in status]


def tick_count(conn):
    return conn.execute("SELECT COUNT(*) FROM ticks").fetchone()[0]


def dump(conn):
    out = []
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'planning_gaps_%'"):
        out += [tuple(r) for r in conn.execute(f"SELECT * FROM {name}")]
    return json.dumps(out, default=str)


# ---------- schedule: pure slot maths for an explicit shape ----------

def test_slot_in_matches_slot_at_for_legacy_and_v4_shapes():
    h = all_day()
    for t in (mon(8), mon(9, 30), mon(19), mon(22, 30), mon(23), et(*SPRING, 3), et(*SPRING, 9)):
        schedule.set_shape(None)
        want = schedule.slot_at(t)
        assert (schedule.slot_in(t, None, None) or NS(key=None)).key == (want or NS(key=None)).key
        schedule.set_shape(h)
        try:
            want = schedule.slot_at(t, 30)
        finally:
            schedule.set_shape(None)
        assert (schedule.slot_in(t, 30, h) or NS(key=None)).key == (want or NS(key=None)).key


# ---------- missed slots: sleep, no replay, verified recovery ----------

def test_sleep_gap_is_missed_once_and_never_replayed(conn):
    pol = policy()
    G.scan(conn, mon(8), policy=pol)                       # first scan: watermark only, nothing judged
    add_tick(conn, mon(8))
    add_tick(conn, mon(8, 30))
    before = tick_count(conn)
    G.scan(conn, mon(10, 59), policy=pol)                  # laptop asleep 09:00-11:00: no tick rows at all
    missed = by_status(conn, "missed")
    assert missed == [f"2026-12-14/weekday/{i}" for i in (2, 3, 4)]   # 10:30 slot still open until 11:00
    assert by_status(conn, "ran") == ["2026-12-14/weekday/0", "2026-12-14/weekday/1"]
    assert all(slots(conn)[k]["cause"] == "no_tick" and slots(conn)[k]["recovered_at"] is None for k in missed)
    assert tick_count(conn) == before                       # detection never writes or replays ticks
    assert not any(store.slot_ran(conn, k) for k in missed)
    assert G.fault_line(conn, mon(10, 59)) == "Gaps: missed 3 checks 09:00-10:30, still out."
    G.scan(conn, mon(11, 59), policy=pol)                  # a later gap with no checks is not recovery
    assert slots(conn)[missed[0]]["recovered_at"] is None
    add_tick(conn, mon(12))                                 # the first evaluated check verifies recovery
    G.scan(conn, mon(12, 5), policy=pol)
    s = slots(conn)
    assert {s[k]["recovered_at"] for k in by_status(conn, "missed")} == {store.iso(mon(12))}
    assert len(by_status(conn, "missed")) == 6              # 11:00 and 11:30 joined the same gap
    assert G.fault_line(conn, mon(12, 5)) == "Gaps: missed 6 checks 09:00-12:00, back 12:00."
    n = len(s)
    G.scan(conn, mon(12, 5), policy=pol)
    G.scan(conn, mon(12, 6), policy=pol)
    assert len(slots(conn)) == n and slots(conn) == s       # idempotent; finalised slots never change


def test_tick_run_after_sleep_evaluates_only_the_current_slot_end_to_end(data_dir):
    from test_snapshot import fakes
    from test_tick_snapshot import write_cfg
    write_cfg(data_dir)
    fns, _ = fakes()
    for t in (mon(8), mon(8, 30), mon(11)):
        tick.run(now=t, collectors=fns)  # exercise the real hook, not a manual replay
    c = store.open_store(data_dir)
    try:
        keys = [r[0] for r in c.execute("SELECT slot_key FROM ticks ORDER BY id")]
        assert keys == ["2026-12-14/weekday/0", "2026-12-14/weekday/1", "2026-12-14/weekday/6"]
        missed = by_status(c, "missed")
        assert missed == [f"2026-12-14/weekday/{i}" for i in (2, 3, 4, 5)]
        assert not any(store.slot_ran(c, k) for k in missed)
        assert {slots(c)[k]["recovered_at"] for k in missed} == {store.iso(mon(11))}
        assert all(v["state"] == "ok" for v in G.summary(c, mon(11))["sources"].values())
        assert G.fault_line(c, mon(11)) == "Gaps: missed 4 checks 09:00-11:00, back 11:00."
    finally:
        c.close()


def test_failed_attempts_and_missed_slots_coalesce_into_one_gap(conn):
    pol = policy()
    G.scan(conn, mon(9), policy=pol)
    add_tick(conn, mon(9), "failed", reason="router:timeout")
    add_tick(conn, mon(9, 30), "lease", reason="tick_in_flight")
    add_tick(conn, mon(10, 30))
    G.scan(conn, mon(11, 5), policy=pol)
    s = slots(conn)
    assert (s["2026-12-14/weekday/2"]["status"], s["2026-12-14/weekday/2"]["cause"]) == ("attempted", "failed")
    assert (s["2026-12-14/weekday/3"]["status"], s["2026-12-14/weekday/3"]["cause"]) == ("attempted", "lease")
    assert s["2026-12-14/weekday/4"]["status"] == "missed"
    assert G.fault_line(conn, mon(11, 5)) == "Gaps: missed/failed 3 checks 09:00-10:30, back 10:30."
    assert G.summary(conn, mon(11, 5))["slots"] == {"expected": 4, "ran": 1, "missed": 1, "attempted": 2,
                                                    "intentional": 0, "coverage": 0.25}


def test_many_gaps_compress_and_old_watermark_is_bounded(conn):
    pol = policy()
    G.scan(conn, mon(8) - timedelta(days=30), policy=pol)
    for hh in (8, 10, 12, 14):
        add_tick(conn, mon(hh))
    G.scan(conn, mon(15, 5), policy=pol)
    starts = [store.parse_iso(r["start_at"]) for r in slots(conn).values()]
    assert min(starts) >= mon(15, 5) - G.MAX_LOOKBACK
    line = G.fault_line(conn, mon(15, 5))
    assert line.startswith("Gaps: missed ") and "checks in " in line and len(line) <= G.LINE_MAX
    assert "\n" not in line


# ---------- intentional skips are not faults ----------

def test_off_band_overnight_and_weekend_morning_are_not_expected(conn):
    pol = policy()
    fri, sat = et(2026, 12, 11, 22), et(2026, 12, 12, 9)
    G.scan(conn, fri, policy=pol)
    add_tick(conn, fri)
    add_tick(conn, et(2026, 12, 12, 8), "gated_off_band", reason="overnight", key="")  # weekend 08:00 fire
    add_tick(conn, sat)
    G.scan(conn, et(2026, 12, 12, 10, 35), policy=pol)
    assert by_status(conn, "missed", "attempted") == []
    assert sorted(slots(conn)) == ["2026-12-11/evening/3", "2026-12-12/weekend/0"]
    assert G.fault_line(conn, et(2026, 12, 12, 10, 35)) is None


def test_hold_dnd_and_disabled_checks_are_intentional_not_missing(conn):
    off = [(mon(10), mon(11))]                           # an hour stepped down to Off: tick_gate exits, no rows
    dnd = [(mon(11), mon(11, 30))]                       # v4 extra quiet window without any fire recorded
    pol = policy(off=off, dnd=dnd)
    G.scan(conn, mon(9), policy=pol)
    add_tick(conn, mon(9), "held", reason="HOLD")
    add_tick(conn, mon(9, 30), "gated_off_band", reason="controls_dnd")
    add_tick(conn, mon(11, 30))
    G.scan(conn, mon(12), policy=pol)
    s = {k: v["status"] for k, v in slots(conn).items()}
    assert s == {"2026-12-14/weekday/2": "held", "2026-12-14/weekday/3": "dnd", "2026-12-14/weekday/4": "off",
                 "2026-12-14/weekday/5": "off", "2026-12-14/weekday/6": "dnd", "2026-12-14/weekday/7": "ran"}
    assert G.fault_line(conn, mon(12)) is None
    assert G.summary(conn, mon(12))["slots"]["intentional"] == 5


def test_slower_checks_level_uses_its_own_slot_keys(conn):
    pol = policy(level="quiet")                           # weekday every 90 min
    G.scan(conn, mon(8), policy=pol)
    add_tick(conn, mon(8), key="2026-12-14/weekday@90/0")
    G.scan(conn, mon(11, 5), policy=pol)
    s = slots(conn)
    assert s["2026-12-14/weekday@90/0"]["status"] == "ran"   # 08:30 / 09:00 fires belong to the same slot
    assert s["2026-12-14/weekday@90/1"]["status"] == "missed"
    assert len(s) == 2


# ---------- DST ----------

def test_spring_forward_nonexistent_slots_are_never_expected(conn):
    h = all_day()
    pol = policy(hours=h, interval=30)
    start = et(*SPRING, 0)
    G.scan(conn, start, policy=pol)
    t = start
    while store.to_utc(t) < store.to_utc(et(*SPRING, 4)):
        add_tick(conn, t, key=schedule.slot_in(t, 30, h).key)
        t = (store.to_utc(t) + timedelta(minutes=30)).astimezone(schedule.TZ)
    G.scan(conn, et(*SPRING, 4), policy=pol)
    keys = sorted(slots(conn), key=lambda k: int(k.rsplit("/", 1)[1]))
    assert [int(k.rsplit("/", 1)[1]) for k in keys] == [0, 1, 2, 3, 6, 7]     # no 02:00 / 02:30 slot exists
    assert by_status(conn, "missed", "attempted") == []


def test_spring_forward_legacy_weekend_sleep_counts_real_slots(conn):
    pol = policy()
    G.scan(conn, et(*SPRING, 9), policy=pol)
    add_tick(conn, et(*SPRING, 12))
    G.scan(conn, et(*SPRING, 12, 5), policy=pol)
    assert by_status(conn, "missed") == [schedule.slot_at(et(*SPRING, 9)).key, schedule.slot_at(et(*SPRING, 10, 30)).key]


def test_fall_back_repeated_hour_is_one_slot(conn):
    h = all_day()
    pol = policy(hours=h, interval=30)
    first_one = et(*FALL, 1)                              # 01:00 EDT
    second_one = (store.to_utc(first_one) + timedelta(hours=1)).astimezone(schedule.TZ)   # 01:00 EST
    assert second_one.hour == 1 and second_one.utcoffset() != first_one.utcoffset()
    G.scan(conn, et(*FALL, 0), policy=pol)
    for t in (et(*FALL, 0), et(*FALL, 0, 30), second_one, et(*FALL, 2)):    # asleep at 01:00 EDT and both 01:30s
        add_tick(conn, t, key=schedule.slot_in(t, 30, h).key)
    G.scan(conn, et(*FALL, 2, 30), policy=pol)
    s = slots(conn)
    assert s[schedule.slot_in(first_one, 30, h).key]["status"] == "ran"
    assert by_status(conn, "missed") == [schedule.slot_in(et(*FALL, 1, 30), 30, h).key]
    assert G.fault_line(conn, et(*FALL, 2, 30)) == "Gaps: missed 1 check 01:30-02:00, back 02:00."


# ---------- per-source coverage ----------

def cov(*items):
    return {"sources": [{"source": s, "ok": ok, "error": None if ok else SECRET, "n": 1 if ok else 0}
                        for s, ok in items]}


def test_source_missing_evidence_failure_and_verified_recovery(conn):
    exp = ("calendar", "mail", "weather")
    G.observe_sources(conn, {"coverage": cov(("calendar", True), ("mail", False))}, mon(9), expected=exp)
    src = G.summary(conn, mon(9))["sources"]
    assert {k: v["state"] for k, v in src.items()} == {"calendar": "ok", "mail": "failing", "weather": "missing"}
    assert src["mail"]["cause"] == "error" and src["weather"]["cause"] == "no_evidence"
    assert G.fault_line(conn, mon(9)) == "Gaps: mail failing since 09:00; weather no data since 09:00."
    G.observe_sources(conn, {"coverage": None}, mon(9, 30), expected=exp)          # no snapshot = no evidence
    G.observe_sources(conn, {"coverage": json.dumps(cov(("calendar", True), ("mail", False)))}, mon(10),
                      expected=exp)                                                  # ticks-row JSON form
    src = G.summary(conn, mon(10))["sources"]
    assert src["weather"]["state"] == "missing" and src["weather"]["recovered_at"] is None
    assert src["mail"]["bad_checks"] == 2 and src["mail"]["since"] == store.iso(mon(9))
    G.observe_sources(conn, {"coverage": cov(("calendar", True), ("mail", True), ("weather", True))}, mon(10, 30),
                      expected=exp)
    src = G.summary(conn, mon(10, 30))["sources"]
    assert all(v["state"] == "ok" for v in src.values())
    assert src["mail"]["recovered_at"] == src["weather"]["recovered_at"] == store.iso(mon(10, 30))
    assert src["calendar"]["recovered_at"] is None
    assert G.fault_line(conn, mon(10, 30)) is None
    assert SECRET not in dump(conn) and "Users" not in dump(conn)


def test_disabled_source_is_not_missing_and_never_counts_as_recovered(conn):
    G.observe_sources(conn, {"coverage": cov(("mail", False))}, mon(9), expected=("mail", "todoist"))
    G.observe_sources(conn, {"coverage": cov(("todoist", True))}, mon(9, 30), expected=("todoist",))
    src = G.summary(conn, mon(9, 30))["sources"]
    assert src["mail"]["state"] == "disabled" and src["mail"]["recovered_at"] is None
    assert G.fault_line(conn, mon(9, 30)) is None
    assert G.enabled_sources({"calendar": {}, "mail": {"enabled": False}, "weather": {}}) == ("calendar", "weather")
    assert G.enabled_sources(None) == ()


# ---------- compact coalesced line ----------

def test_one_line_coalesces_gaps_sources_and_model_outage(conn, data_dir):
    pol = policy()
    G.scan(conn, mon(8, 30), policy=pol)
    add_tick(conn, mon(8, 30))
    exp = ("calendar", "mail", "todoist")
    for i in range(3):
        at = mon(9) + timedelta(minutes=30 * i)
        outage.observe(conn, {"decision": "skipped_offline", "reason": "connect", "judge_outcome": "offline"}, at)
        G.observe_sources(conn, {"coverage": cov(("calendar", True), ("mail", False), ("todoist", False))}, at,
                          expected=exp)
    G.scan(conn, mon(10, 5), policy=pol)
    line = G.fault_line(conn, mon(10, 5))
    assert line == ("Gaps: missed 2 checks 09:00-10:00, still out; mail, todoist failing since 09:00; "
                    "model unreachable since 09:00.")
    assert len(line) <= G.LINE_MAX and SECRET not in line
    assert G.fault_line(conn, et(2026, 12, 15, 8, 0)).startswith("Gaps: missed 2 checks Mon 09:00-10:00")


# ---------- hook safety ----------

def test_step_never_raises_and_never_commits_the_caller_transaction(conn, data_dir):
    G.step(conn, {"coverage": None}, data=data_dir, ccfg=None, now=mon(9))
    conn.execute("CREATE TABLE IF NOT EXISTS caller_scratch (v INTEGER)")
    conn.execute("BEGIN")
    conn.execute("INSERT INTO caller_scratch VALUES (1)")
    G.step(conn, {"coverage": cov(("calendar", True))}, data=data_dir, ccfg={"calendar": {}}, now=mon(9, 30))
    assert conn.in_transaction

    def boom(at):
        raise RuntimeError("policy broke")
    G.step(conn, {"coverage": cov(("calendar", True))}, data=data_dir, ccfg={"calendar": {}}, now=mon(10),
           policy=boom)
    assert conn.in_transaction
    assert conn.execute("SELECT COUNT(*) FROM caller_scratch").fetchone()[0] == 1
    conn.execute("ROLLBACK")
    assert conn.execute("SELECT COUNT(*) FROM caller_scratch").fetchone()[0] == 0


def test_tables_are_lazy_prefixed_and_schema_version_is_unchanged(conn, data_dir):
    version = store.schema_version(conn)
    names = lambda: {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}  # noqa: E731
    before = names()
    assert not any(n.startswith("planning_gaps") for n in before)
    assert G.fault_line(conn, mon(9)) is None and G.summary(conn, mon(9))["slots"]["expected"] == 0  # read-only
    assert names() == before
    G.step(conn, {"coverage": cov(("calendar", True))}, data=data_dir, ccfg={"calendar": {}}, now=mon(9))
    added = names() - before
    assert added and all(n.startswith("planning_gaps_") for n in added)
    assert store.schema_version(conn) == version
