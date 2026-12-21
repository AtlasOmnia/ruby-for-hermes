"""Cooling return timing: the single retry boundary of a cooling deferral is the
first cadence start at or after the cooling end, never a cadence still held.

Invented data only, real shadow tick via the r8 learning probe. No provider,
delivery or proposal. Reply instants are deliberately off the cadence grid.
"""
from datetime import timedelta
import json

import r8_learning_probe as p
from test_loop_ledger import at


def run(tmp_path, monkeypatch, delay, times):
    t = p.single(p.arm(tmp_path, monkeypatch, "fb"), "fb", delay=delay, cooled=times[0])
    for k, when in enumerate(times[1:], 1):
        t.frame(when, probe=f"t{k}")
    print(json.dumps(t.trace(), sort_keys=True))
    held = t.probe("single")
    assert (held["hold"], held["probe_offers"], held["reason"]) == ("cooling", 0, "defer")
    return [t.probe("cooled")] + [t.probe(f"t{k}") for k in range(1, len(times))]


def test_one_minute_late_reply_returns_at_first_eligible_cadence(tmp_path, monkeypatch):
    # Vote 1/4 09:31 -> cooling ends 1/5 09:31; first eligible cadence 10:00.
    times = [at(1, 5, 9, 30), at(1, 5, 10), at(1, 5, 10, 30), at(1, 5, 11), at(1, 5, 12), at(1, 5, 12, 30)]
    frames = run(tmp_path, monkeypatch, timedelta(minutes=1), times)
    assert frames[0]["hold"] == "cooling" and frames[0]["probe_offers"] == 0   # never early
    assert frames[1]["hold"] is None and frames[1]["probe_offers"] == 1
    assert "not_before_reached" in frames[1]["gate"]
    assert [f["probe_offers"] for f in frames] == [0, 1, 0, 0, 0, 0]          # exactly once


def test_late_reply_without_intermediate_tick(tmp_path, monkeypatch):
    # The r8 learning gap shape: no tick between the deferral and 10:00.
    frames = run(tmp_path, monkeypatch, timedelta(minutes=1), [at(1, 5, 10), at(1, 5, 10, 30)])
    assert (frames[0]["hold"], frames[0]["probe_offers"]) == (None, 1)
    assert "not_before_reached" in frames[0]["gate"] and frames[1]["probe_offers"] == 0


def test_cooling_end_later_in_the_block_keeps_one_target(tmp_path, monkeypatch):
    # Vote 1/4 11:01 -> cooling ends 1/5 11:01 (family block 08:00-12:00).
    # Intermediate no-change ticks retain the same single target, 11:30.
    times = [at(1, 5, 9, 30), at(1, 5, 10), at(1, 5, 11), at(1, 5, 11, 30), at(1, 5, 12)]
    frames = run(tmp_path, monkeypatch, timedelta(hours=1, minutes=31), times)
    assert all(f["hold"] == "cooling" for f in frames[:3])
    assert frames[3]["hold"] is None and "not_before_reached" in frames[3]["gate"]
    assert [f["probe_offers"] for f in frames] == [0, 0, 0, 1, 0]


def test_aligned_reply_still_returns_at_next_cadence(tmp_path, monkeypatch):
    # Control: cooling ends exactly on the 09:30 boundary; unchanged behaviour.
    frames = run(tmp_path, monkeypatch, timedelta(0), [at(1, 5, 9, 30), at(1, 5, 10)])
    assert (frames[0]["hold"], frames[0]["probe_offers"]) == (None, 1)
    assert frames[1]["probe_offers"] == 0
