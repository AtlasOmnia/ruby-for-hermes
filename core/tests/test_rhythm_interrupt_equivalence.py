"""S15a.1: the Daily Rhythm must not change ordinary interrupts except through the documented cooldown dedupe
(contract docs/design/s15-rhythm-contract.md §6). The invented three-day world in ``interrupt_world`` is ticked every
30 min through every slot minute; ``fixtures/interrupt_equivalence_pre_s15.json`` is the same driver's output recorded
against Ruby 0.14.5 (no rhythm layer)."""
from __future__ import annotations

import json

import pytest

from conftest import REPO
from interrupt_world import TEXT, run_world
from rhythm_helpers import q

FIXTURE = REPO / "tests" / "fixtures" / "interrupt_equivalence_pre_s15.json"
INTERRUPT_KEYS = ("ticks", "offers", "sent", "judge_calls")


def pre_s15() -> dict:
    """The recording, with one documented Controls v4 change (P1.4): the driver also ticks at times the old
    ``*/30 8-22`` cron never fired (before 08:00 / after 22:30); on the v4 full-day grid such a fire exits at the
    hours gate (``off_hours``, no row content) instead of recording ``gated_off_band/overnight``."""
    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for row in doc["ticks"]:
        if list(row[1:4]) == ["gated_off_band", "overnight", "silent"] and not 8 <= int(row[0][11:13]) <= 22:
            row[1:4] = ["off_hours", "controls_hours", "exit"]
    return doc


def test_fixture_is_the_pre_s15_recording():
    meta = pre_s15()["_meta"]
    assert meta["ruby_version"] == "0.14.5"
    assert meta["ruby_commit"].startswith("d467ecc")


@pytest.mark.parametrize("rhythm_mode", [None, "off", "shadow"])
def test_interrupts_identical_to_pre_s15_when_rhythm_is_absent_off_or_shadow(data_dir, rhythm_mode):
    """Absent block / explicit off: no rhythm code path runs. Shadow: rhythm items are remembered as *shadow* topics,
    which never gate a pilot interrupt. Every tick row, offer, send and judge call matches the pre-S15 recording."""
    got = run_world(data_dir, rhythm_mode)
    want = pre_s15()
    for key in INTERRUPT_KEYS:
        assert got[key] == want[key], key
    if rhythm_mode == "shadow":
        assert got["rhythm_texts"] == []
        assert q(data_dir, "SELECT count(*) n FROM rhythm_runs WHERE mode = 'shadow'")[0]["n"] > 0
    else:
        assert q(data_dir, "SELECT count(*) n FROM rhythm_runs")[0]["n"] == 0


@pytest.mark.parametrize("rhythm_mode", [None, "off", "shadow"])
@pytest.mark.parametrize("dayplan_mode", ["off", "shadow"])
def test_s16b_interrupts_identical_to_pre_s15_with_dayplan_off_or_shadow(data_dir, rhythm_mode, dayplan_mode):
    """S16b guard: the Day Driver in ``off`` or ``shadow`` changes no tick row, offer, send or interrupt judge call
    (with the rhythm absent, off or shadow); shadow logs a plan + would-pings and sends nothing."""
    got = run_world(data_dir, rhythm_mode, dayplan_mode)
    want = pre_s15()
    for key in INTERRUPT_KEYS:
        assert got[key] == want[key], key
    assert got["rhythm_texts"] == []
    n = q(data_dir, "SELECT count(*) n FROM day_plans")[0]["n"]
    assert (n > 0) == (dayplan_mode == "shadow")


@pytest.mark.parametrize("rhythm_mode", [None, "off", "shadow"])
def test_s16c_interrupts_identical_to_pre_s15_with_dayplan_live(data_dir, rhythm_mode, tmp_path, monkeypatch):
    """S16c guard: the Day Driver LIVE (plan message sent, no 👍 so no block pings) changes no tick row, offer,
    interrupt send or interrupt judge call; its own sends are tagged ``[D…]`` and counted apart."""
    monkeypatch.setenv("RUBY_CALENDAR_QUEUE", str(tmp_path / "no-queue"))
    got = run_world(data_dir, rhythm_mode, "live")
    want = pre_s15()
    for key in INTERRUPT_KEYS:
        assert got[key] == want[key], key
    assert got["rhythm_texts"] == []
    assert got["dayplan_texts"] and all(t.startswith("[D") for t in got["dayplan_texts"])
    assert q(data_dir, "SELECT count(*) n FROM day_plans WHERE mode = 'live'")[0]["n"] > 0


def test_s16b_live_rhythm_unchanged_by_shadow_dayplan(data_dir, tmp_path):
    """Rhythm live: the same ticks, offers, sends and rhythm texts with the Day Driver off and in shadow."""
    a = run_world(data_dir, "live", "off")
    other = tmp_path / "other"
    other.mkdir()
    import os
    os.environ["RUBY_DATA"] = str(other)
    try:
        b = run_world(other, "live", "shadow")
        third = tmp_path / "third"
        third.mkdir()
        os.environ["RUBY_DATA"] = str(third)
        c = run_world(third, "live", "live")      # S16c: and with the Day Driver live
    finally:
        os.environ["RUBY_DATA"] = str(data_dir)
    for key in (*INTERRUPT_KEYS, "rhythm_texts"):
        assert a[key] == b[key] == c[key], key


def test_interrupt_runs_at_every_slot_minute_with_rhythm_live(data_dir):
    """A rhythm slot never consumes or short-circuits the tick: at 08:00 (weekday brief), 09:00 (weekend brief),
    11:30 (midday) and 14:30 (wrap) the interrupt step still judges and sends, and the same tick row carries the
    rhythm slot it evaluated afterwards."""
    got = run_world(data_dir, "live")
    by_minute = {t[0]: t for t in got["ticks"]}
    # tick focus: the 10:00 pick cooled by the brief is re-judged at once, so each later item moves one tick earlier
    for minute, ref in (("2026-11-23 08:00", "todoist:1"), ("2026-11-23 11:30", "todoist:7"),
                        ("2026-11-23 14:30", "todoist:8"), ("2026-11-24 08:00", "todoist:4"),
                        ("2026-11-28 09:00", "todoist:5")):
        assert by_minute[minute][1:] == ["offer", "sent", "sent", ref], minute
    slots = {(r["rhythm_slot"], r["decision"]) for r in q(
        data_dir, "SELECT decision, rhythm_slot FROM ticks WHERE rhythm_slot IS NOT NULL")}
    assert {("brief", "offer"), ("midday", "offer"), ("wrap", "offer")} <= slots
    assert got["rhythm_texts"]


def test_live_rhythm_changes_interrupts_only_by_cooldown_dedupe(data_dir):
    """No lost ticks: the same tick minutes as pre-S15. Tick focus (2026-12-04): an item a rhythm message already
    delivered is cooling down, so the tick re-asks the judge once without it (``refocus``) instead of dropping the
    offer. The interrupts therefore send exactly the pre-S15 items in the same order minus the rhythm-delivered ones,
    the next item moves earlier, and every extra judge call is one of those re-asks."""
    got = run_world(data_dir, "live")
    want = pre_s15()
    assert [t[0] for t in got["ticks"]] == [t[0] for t in want["ticks"]]
    sent = lambda doc: [t[4] for t in doc["ticks"] if list(t[1:3]) == ["offer", "sent"]]  # noqa: E731
    dedup = [r for r in sent(want) if r not in sent(got)]
    assert dedup, "the world must exercise the dedupe at least once"
    assert sent(got) == [r for r in sent(want) if r not in dedup]
    assert not [t for t in got["ticks"] if t[2] == "cooldown"]          # no tick lost to a cooled pick
    delivered = {i["ref"] for r in q(data_dir, "SELECT items FROM rhythm_runs WHERE outcome = 'sent'")
                 for i in json.loads(r["items"] or "[]")}
    assert set(dedup) <= delivered, "cooled down by something other than a rhythm delivery"
    refocus = q(data_dir, "SELECT tick_id FROM ticks WHERE gate_reason LIKE '%refocus%'")
    assert len(refocus) == len(dedup)
    assert got["judge_calls"] == want["judge_calls"] + len(refocus)
    assert [t for t in want["offers"] if t not in got["offers"]] == [TEXT[r] for r in TEXT if r in dedup]
