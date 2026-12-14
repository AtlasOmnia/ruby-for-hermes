"""S17b — one global send budget across every Ruby surface (plan Phase 2.3; owner decision 2026-12-01):
weekday <= 12/day, weekend <= 6/day, <= 3 per rolling hour; the morning brief and the Day Driver plan message are
reserved (one each per local day, not counted); anything beyond a reservation counts; command confirmations are
bounded separately. Invented world; Telegram is a fake."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from send_helpers import CHAT, FakeTelegram, write_env

MON = (2026, 11, 23)
SAT = (2026, 11, 28)


@pytest.fixture
def conn(data_dir):
    from ruby import store
    c = store.open_store(data_dir)
    yield c
    c.close()


def claim(conn, at, kind="offer", surface="interrupt"):
    from ruby import caps
    return caps.global_claim(conn, at, surface=surface, kind=kind)


def test_decided_numbers():
    from ruby import caps
    assert caps.GLOBAL == {"weekday": 12, "weekend": 6, "per_hour": 3}
    assert caps.RESERVED == {"brief": 1, "plan": 1, "digest": 1}


def test_hourly_cap_is_global_across_surfaces(conn):
    at = et(*MON, 9, 0)
    assert claim(conn, at, "offer", "interrupt") is None
    assert claim(conn, at + timedelta(minutes=10), "ping", "dayplan") is None
    assert claim(conn, at + timedelta(minutes=20), "rhythm", "rhythm") is None
    assert claim(conn, at + timedelta(minutes=30), "offer", "interrupt") == "global_hour_cap"
    assert claim(conn, at + timedelta(minutes=30), "ping", "dayplan") == "global_hour_cap"
    assert claim(conn, at + timedelta(minutes=61), "ping", "dayplan") is None     # rolling 60 minutes


@pytest.mark.parametrize("day,cap", [(MON, 12), (SAT, 6)])
def test_daily_cap_weekday_and_weekend(conn, day, cap):
    at = et(*day, 8, 0)
    for i in range(cap):
        assert claim(conn, at + timedelta(minutes=25 * i), "ping", "dayplan") is None, i
    assert claim(conn, at + timedelta(minutes=25 * cap), "offer", "interrupt") == "global_day_cap"
    assert claim(conn, at + timedelta(days=1, minutes=1), "offer") is None


def test_brief_and_plan_are_reserved_once_and_extra_ones_count(conn):
    from ruby import caps
    at = et(*MON, 8, 0)
    for i in range(3):
        assert claim(conn, at + timedelta(minutes=i), "offer") is None
    assert claim(conn, at + timedelta(minutes=5), "brief", "rhythm") is None          # reserved: not counted
    assert claim(conn, at + timedelta(minutes=6), "plan", "dayplan") is None          # reserved: not counted
    assert claim(conn, at + timedelta(minutes=7), "brief", "rhythm") == "global_hour_cap"   # 2nd brief counts
    assert claim(conn, at + timedelta(minutes=8), "plan", "dayplan") == "global_hour_cap"
    used = caps.global_used(conn, at + timedelta(minutes=9))
    assert used["counted_today"] == 3 and used["reserved_today"] == {"brief": 1, "plan": 1}


def test_unknown_kind_is_counted_never_reserved(conn):
    at = et(*MON, 8, 0)
    for i in range(3):
        assert claim(conn, at + timedelta(minutes=i), "briefing") is None
    assert claim(conn, at + timedelta(minutes=4), "briefing") == "global_hour_cap"


def test_confirmations_are_uncounted_but_bounded(conn):
    from ruby import caps
    at = et(*MON, 8, 0)
    for i in range(caps.CONFIRM_PER_HOUR):
        assert claim(conn, at + timedelta(minutes=i), "confirm", "control") is None
    assert claim(conn, at + timedelta(minutes=30), "confirm", "control") == "confirm_cap"
    assert claim(conn, at + timedelta(minutes=31), "offer") is None                   # did not use the budget


def test_ledger_rows_carry_no_text(conn):
    claim(conn, et(*MON, 9, 0), "offer")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(send_ledger)")]
    assert set(cols) == {"id", "at", "local_date", "surface", "kind", "counted", "ref"}


# ---------- integration: the real send paths consult the global budget ----------

def _fill(conn, at, n, kind="ping", surface="dayplan"):
    from ruby import store
    from ruby.schedule import to_local
    for i in range(n):
        conn.execute("INSERT INTO send_ledger(at, local_date, surface, kind, counted, ref) VALUES (?,?,?,?,1,NULL)",
                     (store.iso(at), to_local(at).date().isoformat(), surface, kind))


def test_interrupt_send_is_refused_when_other_surfaces_used_the_hour(data_dir, conn):
    from ruby import paths, sender, store
    from ruby.validate import Verdict
    at = et(*MON, 9, 0)
    paths.set_mode(data_dir, "pilot", by="t", now=at - timedelta(days=30))
    write_env(data_dir.parent)
    _fill(conn, at - timedelta(minutes=20), 3)
    oid = store.create_offer(conn, tag="H1", lane="personal", item_ref="todoist:1", text="An invented offer",
                             now=at, band="weekday", expires_at=at + timedelta(hours=2))
    tg = FakeTelegram()
    out = sender.deliver_offer(conn, oid, data=data_dir, now=at, transport=tg, revalidate=lambda x: Verdict(True))
    assert out == "refused:global_cap" and tg.calls == []
    assert conn.execute("SELECT state FROM offers WHERE id = ?", (oid,)).fetchone()[0] == "expired"


def test_day_driver_ping_is_suppressed_by_the_global_day_cap(data_dir, tmp_path, monkeypatch):
    from dayplan_helpers import events, run, t
    from ruby import store
    from ruby.hands import queue as hq
    from test_dayplan_live import plan_msg, planned
    from test_s17_consent import go
    calq, handq = tmp_path / "rq", tmp_path / "hq"
    hq.ensure(calq)
    hq.ensure(handq)
    monkeypatch.setenv("RUBY_CALENDAR_QUEUE", str(calq))
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(handq))
    w, r, tg = planned(data_dir)
    go(data_dir, plan_msg(data_dir), t(8, 5))
    c = store.open_store(data_dir)
    try:
        _fill(c, t(7, 0), 12, kind="offer", surface="interrupt")
    finally:
        c.close()
    n = len(tg.calls)
    run(t(9, 10), w, r, tg)
    assert len(tg.calls) == n
    sup = [e for e in events(data_dir, "ping") if e["outcome"] == "suppressed" and e["reason"] == "global_cap"]
    assert sup


def test_plan_message_is_reserved_even_when_the_hour_is_full(data_dir, tmp_path, monkeypatch):
    from dayplan_helpers import Routed, events, run, t
    from ruby import store
    from ruby.hands import queue as hq
    from test_dayplan_live import live, plan_doc, world
    calq = tmp_path / "rq"
    hq.ensure(calq)
    monkeypatch.setenv("RUBY_CALENDAR_QUEUE", str(calq))
    live(data_dir)
    c = store.open_store(data_dir)
    try:
        _fill(c, t(7, 40), 3, kind="offer", surface="interrupt")
    finally:
        c.close()
    tg = FakeTelegram()
    run(t(8, 0), world(), Routed(plans=[plan_doc()]), tg)
    assert len(events(data_dir, "ping", ping_kind="plan_offer", outcome="sent")) == 1


def test_rhythm_brief_is_reserved_and_counted_rhythm_uses_the_budget(data_dir):
    from rhythm_helpers import Routed, rdoc, run, setup
    from judge_helpers import task
    from ruby import store
    setup(data_dir)
    c = store.open_store(data_dir)
    try:
        _fill(c, et(*MON, 7, 30), 3, kind="offer", surface="interrupt")
    finally:
        c.close()
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [task(1, "2026-11-23")]}, Routed(rhythm_docs=[rdoc("brief", [])]), tg)
    assert len(tg.calls) == 1                                    # the brief is reserved
    c = store.open_store(data_dir)
    try:
        kinds = [r["kind"] for r in c.execute("SELECT kind FROM send_ledger WHERE surface = 'rhythm'")]
    finally:
        c.close()
    assert kinds == ["brief"]
