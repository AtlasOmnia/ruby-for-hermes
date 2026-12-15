"""W4 gatefix (engine): the daily cap counts the user's local day (UTC split, DST both ways), retention drops
old terminal metadata with or without cleanup consent and keeps learning evidence consistent. Synthetic, offline."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from ruby.missions import engine, feedback, worker
from test_engine_support import ET, Prep, event, make_data, missions, rows, settings

UTC = timezone.utc


def _run(data, s, evs, now):
    return engine.run_once(data, s, evs, now=now, gate=lambda: True, prepare=Prep(), day_zone=ET)


def _evs(prefix, now, n=4):
    return [event(f"{prefix}-{i}", hours=24 + i, now=now) for i in range(n)]


@pytest.mark.parametrize("first,same,nextday", [
    ("2026-12-15T23:30:00", "2026-12-16T00:30:00", "2026-12-16T05:30:00"),     # 18:30 / 19:30 EST, then 00:30
    ("2026-11-01T04:30:00", "2026-11-02T04:30:00", "2026-11-02T05:30:00"),     # fall back: a 25-hour local day
    ("2027-03-14T05:30:00", "2027-03-15T03:30:00", "2027-03-15T04:30:00"),     # spring forward: 23 hours
])
def test_daily_cap_is_local_day(tmp_path, first, same, nextday):
    data = make_data(tmp_path)
    s = settings()
    t1, t2, t3 = (datetime.fromisoformat(x).replace(tzinfo=UTC) for x in (first, same, nextday))
    assert t1.astimezone(ET).date() == t2.astimezone(ET).date() != t3.astimezone(ET).date()
    assert t1.date() != t2.date() or t2.date() == t3.date()
    assert len(_run(data, s, _evs("a", t1), t1)["admitted"]) == 3
    out = _run(data, s, _evs("a", t1) + _evs("b", t2), t2)
    assert out["admitted"] == [] and set(out["deferred"].values()) == {"daily_cap"}
    assert len(_run(data, s, _evs("a", t1) + _evs("b", t2), t3)["admitted"]) == 3
    days = {r["day"] for r in rows(data, "SELECT day FROM reservations WHERE kind = 'mission_slot'")}
    assert days == {t1.astimezone(ET).date().isoformat(), t3.astimezone(ET).date().isoformat()}


def test_worker_passes_runtime_zone(monkeypatch):
    from ruby import hours
    assert worker._zone().key == hours.RUNTIME_TZ


def _complete_three(data, s, now):
    evs = [event(f"o{i}", hours=24 + i, now=now) for i in range(3)]
    out = _run(data, s, evs, now)
    assert len(out["completed"]) == 3
    for m in missions(data):
        assert feedback.record_feedback(data, s, m["id"], "useful", now=now, gate=lambda: True)["ok"]
    return evs


@pytest.mark.parametrize("consent", [False, True])
def test_old_metadata_is_dropped(tmp_path, consent):
    data = make_data(tmp_path)
    s = settings(retention={"cleanup_consent": consent})
    now = datetime(2026, 12, 15, 14, 0, tzinfo=UTC)
    _complete_three(data, s, now)
    assert [p["evidence"] for p in feedback.proposals(data)] == [3]
    if consent:                                       # one packet file edited outside Ruby: retained, not removed
        art = rows(data, "SELECT filename FROM artifacts ORDER BY filename LIMIT 1")[0]["filename"]
        p = data / "missions" / "artifacts" / art
        p.write_bytes(p.read_bytes() + b"edited by the user\n")
    _run(data, s, [], now + timedelta(days=8))        # packets expire (and, with consent, intact files go)
    states = {r["state"] for r in rows(data, "SELECT state FROM artifacts")}
    assert states == ({"purged", "retained_changed"} if consent else {"unlisted"})
    _run(data, s, [], now + timedelta(days=20))
    assert len(missions(data)) == 3                   # inside metadata_days: kept
    _run(data, s, [], now + timedelta(days=39))
    assert missions(data) == [] and rows(data, "SELECT * FROM artifacts") == []
    assert rows(data, "SELECT * FROM feedback") == [] and feedback.proposals(data) == []   # evidence re-derived
    assert rows(data, "SELECT status FROM proposals") == [{"status": "withdrawn"}]
    if consent:
        assert len(list((data / "missions" / "artifacts").iterdir())) == 1     # the user's edited file stays


def test_metadata_waits_for_locked_file(tmp_path, monkeypatch):
    data = make_data(tmp_path)
    s = settings(retention={"cleanup_consent": True})
    now = datetime(2026, 12, 15, 14, 0, tzinfo=UTC)
    _run(data, s, [event("o1", now=now)], now)
    monkeypatch.setattr(engine.artifacts, "remove_if_intact", lambda *a: "locked")
    _run(data, s, [], now + timedelta(days=8))
    _run(data, s, [], now + timedelta(days=39))
    assert len(missions(data)) == 1                   # a file still awaiting removal keeps its metadata
    monkeypatch.undo()
    _run(data, s, [], now + timedelta(days=40))
    _run(data, s, [], now + timedelta(days=71))
    assert missions(data) == []
