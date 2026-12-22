"""What happens to stored local dates when the user changes Ruby's time zone, and the dream window on clock-change days.

The rule: a local date keeps whatever was recorded under it. After a zone change a text or action counts for today when
it was recorded under today's date or happened since today began in the new zone. So nothing daily runs twice for one
date, a daily limit never starts over just because the date moved, and a date the move skipped is not filled in later.
All clocks are pinned and all records are synthetic.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from datetime import time as dtime
from zoneinfo import ZoneInfo

import pytest

from ruby import acting, anticipate, asks, caps, controls, digest, dream, hours as H, judge_tick
from ruby import questions, rhythm, schedule, sender, store
from ruby.dayplan import driver
from ruby.missions import proactive

UTC = timezone.utc
NY, LONDON, KOLKATA = "America/New_York", "Europe/London", "Asia/Kolkata"
HOWE, AUCKLAND, APIA, PAGO = "Australia/Lord_Howe", "Pacific/Auckland", "Pacific/Apia", "Pacific/Pago_Pago"


def at(tz, *parts, fold=0):
    return datetime(*parts, tzinfo=ZoneInfo(tz), fold=fold)


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "profiles" / "ruby" / "workspace"
    d.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(d))
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME"):
        monkeypatch.delenv(k, raising=False)
    return d


def save_zone(data, tz, now):
    doc = {"schema": "ruby-controls/v4", "profile": "ruby",
           "intensity": {"default": "close", "schedule": [], "custom": None}, "override": None,
           "hours": {"timezone": tz, "days": {d: {"start": "00:00", "end": "24:00"} for d in H.DAYS},
                     "evening_from": "19:00", "quiet_extra": [], "busy_suppression": False}, "follow_through": {}}
    dg = controls.preview(data, doc, now=now)["digest"]
    controls.save(data, doc, base_revision=controls.read_revision(data), now=now, digest=dg)


def tick_row(conn, data, now):
    """The row every check leaves: its instant and the local date in force then."""
    with controls.zone_scope(data, now):
        day = schedule.to_local(now).date().isoformat()
    conn.execute("INSERT INTO ticks(tick_id, started_at, local_date, mode, decision, reason, outcome) "
                 "VALUES (?,?,?,'shadow','gated_off_band','test','silent')", (store.iso(now), store.iso(now), day))


def fill_cap(conn, now, hours=5):
    """Real claims, one every 30 minutes up to ``now``, until the day's limit refuses."""
    t, why = now - timedelta(hours=hours), None
    while t < now and why != "global_day_cap":
        why = caps.global_claim(conn, t, surface="t", kind="offer")
        t += timedelta(minutes=30)
    assert why == "global_day_cap"


# ---------------------------------------------------------------- limits

# (old zone, new zone, instant of the change). The date goes forward, stays, or goes back.
MOVES = [
    (NY, AUCKLAND, at(NY, 2026, 12, 8, 20)),            # forward one date
    (AUCKLAND, NY, at(AUCKLAND, 2026, 12, 9, 14)),      # back one date
    (PAGO, APIA, at(PAGO, 2026, 12, 8, 18)),            # across the date line, same clock time, date + 1
    (APIA, PAGO, at(APIA, 2026, 12, 9, 18)),            # across the date line, same clock time, date - 1
    (NY, KOLKATA, at(NY, 2026, 12, 8, 21)),
    (KOLKATA, HOWE, at(KOLKATA, 2026, 12, 8, 19)),
    (LONDON, NY, at(LONDON, 2026, 12, 8, 18)),
    (HOWE, LONDON, at(HOWE, 2026, 12, 9, 20)),
]


@pytest.mark.parametrize("old,new,when", MOVES)
def test_no_date_gets_more_than_its_limit_by_the_recorded_date_or_by_the_new_clock(data, old, new, when):
    """Ruby tries to send every half hour for three days before and after the change."""
    save_zone(data, old, when - timedelta(days=4))
    conn = store.open_store(data)
    t = when.astimezone(UTC) - timedelta(days=3)
    while t < when + timedelta(days=3):
        if t == when:
            save_zone(data, new, when)
        caps.global_claim(conn, t, surface="t", kind="offer")
        t += timedelta(minutes=30)
    recorded, by_new, by_old = {}, {}, {}
    for r in conn.execute("SELECT at, local_date FROM send_ledger"):
        sent = datetime.fromisoformat(r["at"])
        for counts, key in ((recorded, r["local_date"]), (by_new, sent.astimezone(ZoneInfo(new)).date().isoformat())):
            if counts is recorded or sent >= when:
                counts[key] = counts.get(key, 0) + 1
        if sent < when:
            day = sent.astimezone(ZoneInfo(new)).date()
            by_old[day.isoformat()] = by_old.get(day.isoformat(), 0) + 1
    limit = recorded[(when.date() - timedelta(days=1)).isoformat()]        # a full day before the change
    assert limit > 5 and max(recorded.values()) <= limit
    first = when.astimezone(ZoneInfo(new)).date().isoformat()              # the day the change lands on
    assert by_new.get(first, 0) == 0 or by_new[first] + by_old.get(first, 0) <= limit


@pytest.mark.parametrize("old,new,when", [m for m in MOVES if m[:2] != (KOLKATA, HOWE)])   # there it is past midnight
def test_a_full_daily_limit_stays_full_until_midnight_in_the_new_zone(data, old, new, when):
    save_zone(data, old, when - timedelta(days=2))
    conn = store.open_store(data)
    fill_cap(conn, when, hours=7)
    save_zone(data, new, when)
    now, today = when, when.astimezone(ZoneInfo(new)).date()
    while now.astimezone(ZoneInfo(new)).date() == today:
        assert caps.global_claim(conn, now, surface="t", kind="offer") == "global_day_cap", now
        now = now.astimezone(UTC) + timedelta(hours=1)


@pytest.mark.parametrize("old,new,when", [m for m in MOVES if m[0] in (AUCKLAND, APIA)])
def test_a_date_that_comes_round_again_keeps_its_count(data, old, new, when):
    save_zone(data, old, when - timedelta(days=2))
    conn = store.open_store(data)
    fill_cap(conn, when, hours=7)
    recorded = when.date()
    save_zone(data, new, when)
    noon = datetime.combine(recorded, dtime(12), tzinfo=ZoneInfo(new))
    assert noon > when
    assert caps.global_claim(conn, noon, surface="t", kind="offer") == "global_day_cap"
    assert caps.global_claim(conn, noon + timedelta(days=1), surface="t", kind="offer") is None


def test_recorded_dates_are_never_rewritten(data):
    when = at(AUCKLAND, 2026, 12, 9, 14)
    save_zone(data, AUCKLAND, when - timedelta(days=2))
    conn = store.open_store(data)
    fill_cap(conn, when, hours=7)
    before = [tuple(r) for r in conn.execute("SELECT id, at, local_date FROM send_ledger")]
    save_zone(data, NY, when)
    caps.global_claim(conn, when, surface="t", kind="offer")
    assert [tuple(r) for r in conn.execute("SELECT id, at, local_date FROM send_ledger")][:len(before)] == before


def test_support_and_reserved_limits_follow_the_same_rule(data):
    when = at(NY, 2026, 12, 8, 20)
    save_zone(data, NY, when - timedelta(days=2))
    conn = store.open_store(data)
    for h in (9, 11, 13, 15):
        assert caps.global_claim(conn, at(NY, 2026, 12, 8, h), surface="s", kind="checkin") is None
    assert caps.global_claim(conn, at(NY, 2026, 12, 8, 16), surface="d", kind="digest") is None
    save_zone(data, AUCKLAND, when)                        # Wednesday 14:00 there
    assert caps.global_claim(conn, when, surface="s", kind="checkin") == "checkin_day_cap"
    used = caps.global_used(conn, when)
    assert used["counted_today"] == 4 and used["support"]["checkin"] == 4 and used["reserved_today"] == {"digest": 1}


def test_limits_without_a_stored_date_use_the_same_day(data):
    """Questions and look-ups store only an instant. Ruby's own check rows say when a date first began."""
    when = at(AUCKLAND, 2026, 12, 9, 14)
    save_zone(data, AUCKLAND, when - timedelta(days=2))
    conn = store.open_store(data)
    for h in (8, 10):
        tick_row(conn, data, at(AUCKLAND, 2026, 12, 9, h))
        conn.execute("INSERT INTO offers(tag, lane, item_ref, text, created_at, updated_at, kind, band, shadow) VALUES "
                     "('Q', 'personal', 'q', 'synthetic?', ?, ?, 'question', 'weekday', 0)",
                     (store.iso(at(AUCKLAND, 2026, 12, 9, h, 1)),) * 2)
        conn.execute("INSERT INTO asks(target, question, status, asked_at) VALUES ('main', 'q', 'answered', ?)",
                     (store.iso(at(AUCKLAND, 2026, 12, 9, h, 1)),))
    sent = store.iso(at(AUCKLAND, 2026, 12, 9, 10, 1))
    conn.execute("INSERT INTO deliveries(offer_id, transport, status, attempted_at) VALUES (1, 'telegram', ?, ?)",
                 (sender.DELIVERED[0], sent))
    conn.execute("INSERT INTO digest_items(local_date, kind, text, state, created_at, updated_at) "
                 "VALUES ('2026-12-09', 'gated_silent', 'x', ?, ?, ?)", (digest.SENT_STATES[0], sent, sent))
    save_zone(data, NY, when)
    for now in (when, at(NY, 2026, 12, 9, 10)):           # the evening before, then December 9 again
        with controls.zone_scope(data, now):
            assert questions.questions_asked_today(conn, now) == 2, now
            assert asks.budget(conn, now)["used"] == 2, now
            assert judge_tick._live_today(conn, now) == 2, now
            assert judge_tick._pilot_counts(conn, "weekday", now)[0] == 2, now
            assert digest._sent_today(conn, now) == 1, now
            assert sender.delivered_today(conn, "synthetic?", now) is True, now
    with controls.zone_scope(data, at(NY, 2026, 12, 10, 10)):
        assert questions.questions_asked_today(conn, at(NY, 2026, 12, 10, 10)) == 0


def test_action_rhythm_and_day_plan_budgets_do_not_start_over(data):
    when = at(NY, 2026, 12, 8, 20)
    sent = store.iso(at(NY, 2026, 12, 8, 10))
    conn = store.open_store(data)
    conn.execute("INSERT INTO proposals(kind, action_type, level, local_date, status, origin_lane, task_count, plan, "
                 "created_at, updated_at) VALUES ('t','todoist.reschedule','ask','2026-12-08','offered','personal',2,"
                 "'[]',?,?)", (sent, sent))
    conn.execute("INSERT INTO rhythm_runs(run_id, local_date, slot, day_type, scheduled_for, mode, outcome, consumed, "
                 "created_at) VALUES ('r','2026-12-08','brief','weekday','08:00','live',?,1,?)",
                 (rhythm.DELIVERED[0], sent))
    conn.execute("INSERT INTO day_events(local_date, plan_id, kind, ping_kind, mode, outcome, at) "
                 "VALUES ('2026-12-08','p','ping','start_nudge','live',?,?)", (driver.PINGED[0], sent))
    save_zone(data, AUCKLAND, when)
    for now, n in ((when, 1), (at(AUCKLAND, 2026, 12, 10, 9), 0)):
        with controls.zone_scope(data, now):
            assert acting.budget_used(conn, "todoist.reschedule", now) == {"requests": n, "tasks": 2 * n}
            assert rhythm.delivered_today(conn, now, "live") == n
            assert len(driver._would_pings(conn, now)) == n


def test_prepared_preview_limit_counts_since_local_midnight():
    when = at(NY, 2026, 12, 8, 20).astimezone(ZoneInfo(AUCKLAND))
    led = {"days": {"2026-12-08": 2}, "items": {k: {"state": "ready", "at": at(NY, 2026, 12, 8, h).isoformat()}
                                                for k, h in (("a", 9), ("b", 11))}}
    assert proactive._used_today(led, when) == 2                       # December 9 there, nothing recorded under it
    assert proactive._used_today(led, at(AUCKLAND, 2026, 12, 10, 9)) == 0
    assert proactive._used_today({"days": {"2026-12-09": 3}, "items": {}}, when) == 3


@pytest.mark.parametrize("tz", (NY, LONDON, KOLKATA, HOWE, AUCKLAND, APIA))
def test_without_a_change_the_day_is_exactly_the_local_day(data, tz):
    now = at(tz, 2026, 12, 8, 15)
    save_zone(data, tz, now - timedelta(days=2))
    conn = store.open_store(data)
    for h in (0, 8, 14):
        tick_row(conn, data, at(tz, 2026, 12, 8, h, 30))
    tick_row(conn, data, at(tz, 2026, 12, 7, 23, 30))
    with controls.zone_scope(data, now):
        assert store.counted_day(conn, now) == schedule.local_day_bounds(now)


# ---------------------------------------------------------------- once-a-day actions

def test_a_digest_date_already_done_is_not_repeated_and_a_skipped_one_is_not_made_up(data):
    cfg = digest.load_config(data)
    save_zone(data, AUCKLAND, at(AUCKLAND, 2026, 12, 7, 9))
    conn = store.open_store(data)
    with controls.zone_scope(data, at(AUCKLAND, 2026, 12, 9, 21)):
        digest._record_run(conn, at(AUCKLAND, 2026, 12, 9, 21), "scheduled",
                           {"outcome": "empty", "posted": 0, "unconfirmed": 0, "skipped_validator": 0, "not_shown": 0})
    save_zone(data, NY, at(AUCKLAND, 2026, 12, 9, 22))
    assert digest.due(conn, at(NY, 2026, 12, 9, 21), cfg) is False      # recorded in Auckland
    assert digest.due(conn, at(NY, 2026, 12, 10, 21), cfg) is True
    # forward over the evening of December 11: nothing is due for it on December 12, only December 12's own evening
    save_zone(data, AUCKLAND, at(NY, 2026, 12, 11, 12))
    assert digest.due(conn, at(AUCKLAND, 2026, 12, 12, 9), cfg) is False
    assert digest.due(conn, at(AUCKLAND, 2026, 12, 12, 21), cfg) is True
    assert not conn.execute("SELECT 1 FROM digest_runs WHERE local_date = '2026-12-11'").fetchone()


def test_a_check_slot_that_ran_is_not_run_again_for_the_same_date(data):
    slots = {}
    for tz in (AUCKLAND, NY):
        save_zone(data, tz, at(NY, 2026, 12, 1, 9))
        with controls.zone_scope(data, at(tz, 2026, 12, 9, 9)):
            slots[tz] = schedule.slot_at(at(tz, 2026, 12, 9, 9)).key
    assert slots[AUCKLAND] == slots[NY]                                  # the unique key ``ticks`` consumes


def test_a_night_already_dreamed_is_not_dreamed_again(data):
    save_zone(data, NY, at(NY, 2026, 12, 1, 9))
    doc = {"window": dict(H.DREAM_WINDOW)}
    for tz in (AUCKLAND, NY):
        with schedule.scoped({"timezone": tz}):
            assert dream.night_of(at(tz, 2026, 12, 9, 23, 45), doc) == ("2026-12-09", "in")


# ---------------------------------------------------------------- dream window on clock-change days

def bounds(tz, night, start="23:30", end="07:00"):
    with schedule.scoped({"timezone": tz}):
        lo, hi = dream.window_bounds(night, {"window": {"start": start, "end": end}})
        assert anticipate.window_end(night, dtime.fromisoformat(end)) == hi
        return lo.astimezone(UTC), hi.astimezone(UTC)


@pytest.mark.parametrize("tz,night,end,want", [
    # inside the gap: the first minute that exists after it, which is the clock change itself
    (NY, "2027-03-13", "02:30", at(NY, 2027, 3, 14, 3)),
    (LONDON, "2027-03-27", "01:30", at(LONDON, 2027, 3, 28, 2)),
    (HOWE, "2026-10-03", "02:15", at(HOWE, 2026, 10, 4, 2, 30)),          # a 30-minute gap
    (AUCKLAND, "2026-09-26", "02:30", at(AUCKLAND, 2026, 9, 27, 3)),
    (APIA, "2011-12-29", "07:00", at(APIA, 2011, 12, 31, 0)),             # December 30 2011 did not exist
    # repeated hour: the first time the clock shows it
    (NY, "2026-10-31", "01:30", at(NY, 2026, 11, 1, 1, 30, fold=0)),
    (LONDON, "2026-10-24", "01:30", at(LONDON, 2026, 10, 25, 1, 30, fold=0)),
    (HOWE, "2027-04-03", "01:45", at(HOWE, 2027, 4, 4, 1, 45, fold=0)),
    (AUCKLAND, "2027-04-03", "02:30", at(AUCKLAND, 2027, 4, 4, 2, 30, fold=0)),
    # no clock change
    (KOLKATA, "2026-12-08", "02:30", at(KOLKATA, 2026, 12, 9, 2, 30)),
    (NY, "2026-12-08", "07:00", at(NY, 2026, 12, 9, 7)),
])
def test_window_end_is_one_real_instant(tz, night, end, want):
    lo, hi = bounds(tz, night, end=end)
    assert hi == want.astimezone(UTC) and lo < hi
    back = hi.astimezone(ZoneInfo(tz))
    assert back.astimezone(UTC).astimezone(ZoneInfo(tz)).replace(tzinfo=None) == back.replace(tzinfo=None)


@pytest.mark.parametrize("tz,night,end", [
    (NY, "2027-03-13", "02:30"), (LONDON, "2027-03-27", "01:30"), (HOWE, "2026-10-03", "02:15"),
    (AUCKLAND, "2026-09-26", "02:30"), (NY, "2026-10-31", "01:30"), (LONDON, "2026-10-24", "01:30"),
    (HOWE, "2027-04-03", "01:45"), (AUCKLAND, "2027-04-03", "02:30"), (KOLKATA, "2026-12-08", "02:30"),
    (APIA, "2026-12-08", "07:00"), (NY, "2026-12-08", "07:00"),
])
def test_the_window_opens_once_closes_once_and_both_dream_stages_agree(tz, night, end):
    cfg = {"window": {"start": "23:30", "end": end}}
    lo, hi = bounds(tz, night, end=end)
    t, inside = lo - timedelta(minutes=45), []
    with schedule.scoped({"timezone": tz}):
        while t < hi + timedelta(hours=3):
            got = dream.night_of(t, cfg)
            assert (got == (night, "in")) is (lo <= t < hi), t
            assert anticipate.in_window(t, night, dtime(23, 30), dtime.fromisoformat(end)) is (lo <= t < hi), t
            if t >= hi:
                assert got == (night, "after"), t                         # never open again in the repeated hour
            inside.append(got[1] == "in")
            t += timedelta(minutes=5)
    assert sum(a != b for a, b in zip(inside, inside[1:])) == 2           # one opening, one closing


def test_instant_covers_a_skipped_date():
    assert H.instant(APIA, date(2011, 12, 30), 7 * 60) == at(APIA, 2011, 12, 31, 0)
    assert H.instant(APIA, date(2011, 12, 30), 0) == at(APIA, 2011, 12, 31, 0)
