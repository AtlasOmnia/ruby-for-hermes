"""Snapshot assembly (ruby/snapshot.py): per-source timeouts, containment, partial-calendar skip, stable hash."""
from __future__ import annotations

import json
import random
import time
from pathlib import Path

import pytest

from collector_helpers import NOW
from ruby import snapshot
from ruby.collectors import base, config as ccfg

REPO = Path(__file__).resolve().parents[1]
FETCHED = "2026-11-23T14:00:00+00:00"


def cal_rec(eid, start, lane="personal", title="Thing", fetched=FETCHED):
    return base.record(lane, "calendar", f"cal:{eid}", fetched, event_id=eid, occurrence=start, title=title,
                       start=start, end=start, all_day=False, busy=True, location=None, virtual=False)


def ok(source, records):
    return base.Result(records, base.coverage(source, True, None, len(records)))


def fakes(**over):
    cal = [cal_rec("E2", "2026-11-23T12:00:00-05:00"), cal_rec("E1", "2026-11-23T10:00:00-05:00", lane="work")]
    seen = {}

    def travel(cfg, now, events):
        seen["travel_events"] = [e["event_id"] for e in events]
        return ok("travel", [])
    fns = {
        "calendar": lambda cfg, now: ok("calendar", list(cal)),
        "travel": travel,
        "todoist": lambda cfg, now: ok("todoist", [base.record("business", "todoist", "todoist:1", FETCHED, title="T",
                                                               due="2026-11-23", due_has_time=False, overdue=False,
                                                               priority="p2")]),
        "reminders": lambda cfg, now: ok("reminders", []),
        "weather": lambda cfg, now: ok("weather", []),
        "bills": lambda cfg, now: ok("bills", []),
        "mail": lambda cfg, now: ok("mail", []),
    }
    fns.update(over)
    return fns, seen


CONFIG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2}, **{k: {} for k in
          ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}


def test_assembles_sorted_records_and_coverage():
    fns, seen = fakes()
    snap = snapshot.build(CONFIG, NOW, collectors=fns)
    assert [c["source"] for c in snap["coverage"]] == sorted(fns)
    assert [(r["source"], r["ref"]) for r in snap["records"]] == sorted((r["source"], r["ref"]) for r in snap["records"])
    assert snap["skip_tick"] is False and snap["skip_reason"] is None
    assert seen["travel_events"] == ["E1", "E2"]           # travel gets the calendar records, start-ordered
    assert snap["by_lane"] == {"personal": 1, "business": 1, "work": 1} and snap["total"] == 3
    assert snap["freshness"]["calendar"] == FETCHED


def test_per_source_timeout_is_bounded():
    def slow(cfg, now):
        time.sleep(3)
        return ok("weather", [])
    fns, _ = fakes(weather=slow)
    cfg = dict(CONFIG, timeouts_s={"default": 2, "weather": 0.2})
    t0 = time.monotonic()
    snap = snapshot.build(cfg, NOW, collectors=fns)
    assert time.monotonic() - t0 < 1.5
    cov = {c["source"]: c for c in snap["coverage"]}
    assert cov["weather"] == {"source": "weather", "ok": False, "error": "timeout", "n": 0}
    assert snap["skip_tick"] is False


def test_collector_exception_contained():
    def boom(cfg, now):
        raise ValueError("secret content in message")
    fns, _ = fakes(todoist=boom)
    snap = snapshot.build(CONFIG, NOW, collectors=fns)
    cov = {c["source"]: c for c in snap["coverage"]}
    assert cov["todoist"]["ok"] is False and cov["todoist"]["error"] == "ValueError"
    assert "secret" not in json.dumps(snap["coverage"])


@pytest.mark.parametrize("failure", ["error", "timeout", "raise"])
def test_partial_calendar_failure_sets_skip_tick(failure):
    def bad(cfg, now):
        if failure == "timeout":
            time.sleep(2)
        if failure == "raise":
            raise RuntimeError("x")
        return base.Result([], base.coverage("calendar", False, "truncated", 0))
    fns, seen = fakes(calendar=bad)
    cfg = dict(CONFIG, timeouts_s={"default": 2, "calendar": 0.2})
    snap = snapshot.build(cfg, NOW, collectors=fns)
    assert snap["skip_tick"] is True and snap["skip_reason"] == "calendar_partial"
    assert "travel_events" not in seen                      # never judge travel on partial calendar data


def test_disabled_and_absent_sources_omitted():
    fns, _ = fakes()
    cfg = {k: v for k, v in CONFIG.items() if k != "mail"}
    cfg["bills"] = {"enabled": False}
    snap = snapshot.build(cfg, NOW, collectors=fns)
    assert {c["source"] for c in snap["coverage"]} == {"calendar", "travel", "todoist", "reminders", "weather"}


def test_hash_order_independent_and_timestamp_insensitive():
    recs = [cal_rec("E1", "2026-11-23T10:00:00-05:00"), cal_rec("E2", "2026-11-23T12:00:00-05:00"),
            base.record("personal", "weather", "weather:1", FETCHED, block_start="x", block_end="y",
                        precip_bucket="low", temp_bucket="mild", temp_min_f=70, temp_max_f=72, precip_prob_max=30,
                        alerts=["heat", "high_wind"])]
    h = snapshot.decision_hash(recs)
    shuffled = list(recs)
    random.Random(4).shuffle(shuffled)
    assert snapshot.decision_hash(shuffled) == h
    later = [dict(r, fetched_at="2026-11-23T14:30:00+00:00") for r in recs]
    assert snapshot.decision_hash(later) == h
    wobble = [dict(r, temp_min_f=71, temp_max_f=73, precip_prob_max=34, alerts=["high_wind", "heat"])
              if r["source"] == "weather" else r for r in recs]
    assert snapshot.decision_hash(wobble) == h              # same buckets, alert order -> no material change
    moved = [dict(r, start="2026-11-23T10:30:00-05:00") if r["ref"] == "cal:E1" else r for r in recs]
    assert snapshot.decision_hash(moved) != h
    bucket = [dict(r, precip_bucket="high") if r["source"] == "weather" else r for r in recs]
    assert snapshot.decision_hash(bucket) != h


def test_hash_travel_minutes_rounded_and_mail_received_ignored():
    t = base.record("personal", "almanac_travel", "travel:a", FETCHED, event_id="a", event_ref="cal:a", minutes=26,
                    depart_by="2026-11-23T09:34:00-05:00", provider="apple_maps", origin_kind="home", reason=None)
    m = base.record("work", "mail", "mail:work:x", FETCHED, pointer_only=True, count=2, unread=1, flagged=0,
                    needs_reply=0, subject_hashes=["a", "b"], latest_received="2026-11-23T08:00:00-05:00")
    h = snapshot.decision_hash([t, m])
    assert snapshot.decision_hash([dict(t, minutes=27, depart_by="2026-11-23T09:33:00-05:00"),
                                   dict(m, latest_received="2026-11-23T08:05:00-05:00")]) == h
    assert snapshot.decision_hash([dict(t, minutes=41), m]) != h
    assert snapshot.decision_hash([t, dict(m, count=3, subject_hashes=["a", "b", "c"])]) != h


def test_summary_is_counts_and_coverage_only():
    fns, _ = fakes()
    snap = snapshot.build(CONFIG, NOW, collectors=fns)
    s = snapshot.summary(snap)
    assert set(s) == {"sources", "by_lane", "total", "skip_tick", "skip_reason"}
    assert "Thing" not in json.dumps(s) and "cal:" not in json.dumps(s)


# ---------- collectors config ----------

def test_example_config_loads_and_is_generic():
    path = REPO / "config" / "collectors.example.json"
    cfg = ccfg.parse(json.loads(path.read_text()))
    assert cfg["weather"].get("lat") is None and cfg["weather"].get("lon") is None
    assert cfg["travel"]["osrm"].get("home_coords") is None
    assert cfg["bills"].get("path") is None
    assert cfg["calendar"]["unmapped_lane"] == "work" and cfg["mail"]["unmapped_lane"] == "work"


@pytest.mark.parametrize("bad", [
    {"calendar": {"lanes": {"X": "office"}}},
    {"mail": {"unmapped_lane": "public"}},
    {"schema": "other/v9"},
    [],
])
def test_config_rejects_invalid(bad):
    doc = bad if not isinstance(bad, dict) else {"schema": "ruby-collectors/v1", **bad}
    with pytest.raises(ccfg.ConfigError):
        ccfg.parse(doc)


def test_config_defaults_strict_unmapped_lane():
    cfg = ccfg.parse({"schema": "ruby-collectors/v1", "calendar": {}, "todoist": {}, "mail": {}, "reminders": {}})
    assert {cfg[s]["unmapped_lane"] for s in ("calendar", "todoist", "mail", "reminders")} == {"work"}


def test_mail_body_defaults_and_hash_ignores_body():
    cfg = ccfg.parse({"schema": "ruby-collectors/v1", "mail": {}})
    assert cfg["mail"]["bodies"] == {"enabled": True, "per_message_chars": 2000, "total_chars": 20000,
                                     "max_messages": 50}
    m = base.record("personal", "mail", "mail:1", FETCHED, subject="s", subject_hash="h", unread=True,
                    flagged=False, needs_reply=False, pointer_only=False, body="text one", untrusted_content=True)
    assert snapshot.decision_hash([m]) == snapshot.decision_hash([dict(m, body="text two")])
