"""Issue #24: at Max Ruby still checks every 30 minutes but asks her model only for a real reason, and the last texts of
the day are for urgent items only. The real tick with a scripted model and a fake Telegram; invented data."""
from __future__ import annotations

from contextlib import closing
from datetime import timedelta

import pytest

from acting_helpers import T0
from judge_helpers import bill, cal, decision, mail, task, travel
from ruby import caps, store, wake
from send_helpers import FakeTelegram
from test_day_suggestion import qroot  # noqa: F401
from test_tuning_r2 import HALF, PLANTS, PLANTS_TEXT, SHELVES, offer, one_tick, texts, world

SILENT = decision("silent")
NEWS = {**mail(1, "Weekly newsletter", body="News."), "needs_reply": False, "flagged": False}
DENTIST = cal("dentist", "2026-11-27T15:00:00-05:00", title="Dentist checkup")
DENTIST_TEXT = "Dentist checkup starts at 3:00 PM."
AT = T0.replace(hour=14, minute=30)          # half an hour before it; T0 is 09:00 on a Friday


def note(n):
    return {"source": "notes_obsidian", "ref": f"note:{n}", "lane": "personal", "pointer_only": True, "title_hash": f"h{n}",
            "modified": "2026-11-27T09:00:00-05:00", "fetched_at": "2026-11-27T09:00:00-05:00"}


def scan(n, due=None):
    return {"source": "session_scan", "ref": f"scan:{n}", "lane": "personal", "kind": "want", "text": f"Idea {n}",
            "due": due, "fetched_at": "2026-11-27T09:00:00-05:00"}


def day(data, steps):
    """One check per records dict, 30 minutes apart, the model always silent -> [(model calls, gate reasons)]."""
    out = []
    for i, records in enumerate(steps):
        row, m = one_tick(data, SILENT, records, now=T0 + i * HALF)
        out.append((len(m.posts), row["gate_reason"]))
    return out


# ---------------------------------------------------------------- the rule

def test_an_unchanged_day_is_silent_except_after_three_quiet_hours(data_dir):
    world(data_dir)
    got = day(data_dir, [{"todoist": [PLANTS, SHELVES]}] * 13)
    assert [calls for calls, _ in got] == [1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1]
    assert got[1][1] == "no_change" and got[6][1] == "max_silence"


def test_routine_mail_is_no_reason_and_is_seen_at_the_next_judgment(data_dir):
    world(data_dir)
    base, more = {"todoist": [PLANTS]}, {"mail": [NEWS]}
    got = day(data_dir, [base, {**base, **more}, {**base, **more}])
    assert [calls for calls, _ in got] == [1, 0, 0]
    row, m = one_tick(data_dir, SILENT, {"todoist": [PLANTS, SHELVES], **more}, now=T0 + 3 * HALF)
    assert len(m.posts) == 1 and f'<record ref="{NEWS["ref"]}" changed="true">' in str(m.posts[0]["messages"]), row


@pytest.mark.parametrize("extra,reasons", [(note(1), ["no_change"]), (scan(1), ["no_change"]),
                                           (scan(1, due="2026-12-04"), ["real_change"])],
                         ids=["note", "undated-idea", "dated-commitment"])
def test_notes_and_undated_ideas_are_no_reason(extra, reasons):
    def gate(prev, records, now):
        return wake.evaluate(prev, records=records, coverage=[], now=now, band="weekday", profile_hash="p",
                             rules_version="r", real_only=True)
    first = gate(None, [PLANTS], T0)
    g = gate(first.state, [PLANTS, extra], T0 + HALF)
    assert g.reasons == reasons and extra["ref"] in g.changed


def test_a_newly_learned_fact_alone_is_no_reason():
    def gate(prev, profile, **kw):
        return wake.evaluate(prev, records=[PLANTS], coverage=[], now=T0, band="weekday", profile_hash=profile,
                             rules_version="r", **kw)
    first = gate(None, "p1", real_only=True)
    assert gate(first.state, "p2", real_only=True).wake is False
    assert gate(first.state, "p2").reasons == ["profile_changed"]


@pytest.mark.parametrize("extra", [
    {"todoist": [PLANTS, SHELVES]}, {"todoist": [{**PLANTS, "priority": "p1"}]},
    {"calendar": [cal("later", "2026-11-28T15:00:00-05:00")]}, {"bills": [bill("water", "2026-12-20")]},
    {"mail": [{**mail(1, "Can you confirm Tuesday?"), "needs_reply": True}]},
], ids=["new-task", "changed-task", "event", "bill", "mail-to-answer"])
def test_a_real_change_asks_the_model(data_dir, extra):
    world(data_dir)
    got = day(data_dir, [{"todoist": [PLANTS]}, {"todoist": [PLANTS], **extra}])
    assert [calls for calls, _ in got] == [1, 1] and "real_change" in got[1][1]


def test_a_finished_task_is_no_reason(data_dir):
    world(data_dir)
    assert [c for c, _ in day(data_dir, [{"todoist": [PLANTS, SHELVES]}, {"todoist": [PLANTS]}])] == [1, 0]


def test_something_within_the_hour_is_a_reason_at_every_check_until_it_starts(data_dir):
    world(data_dir)
    records = {"todoist": [PLANTS], "calendar": [cal("soon", "2026-11-27T10:15:00-05:00", title="Piano lesson")]}
    got = day(data_dir, [records] * 5)
    assert [calls for calls, _ in got] == [1, 1, 1, 0, 0]
    assert "time_near" in got[2][1]


def test_travel_weather_and_unknown_undated_records_are_no_reason():
    assert not wake.real_change(travel("trip", "2026-11-27T14:30:00-05:00"))
    assert not wake.real_change({"source": "weather", "ref": "w", "alerts": ["Wind advisory"]})
    assert not wake.real_change({"source": "dream_connect", "ref": "d", "due": None})
    assert wake.real_change({"source": "task_0123456789abcdef", "ref": "t"})
    assert wake.real_change({**mail(1, "Newsletter"), "flagged": True})


def test_below_max_routine_mail_still_wakes(data_dir):
    world(data_dir, level="close")
    base = {"todoist": [PLANTS]}
    got = day(data_dir, [base, {**base, "mail": [NEWS]}])
    assert [calls for calls, _ in got] == [1, 1] and "material_change" in got[1][1]


# ---------------------------------------------------------------- the last texts of the day are for urgent items

def spend(data, n, at=AT):
    """``n`` counted texts earlier today, an hour or more before the check."""
    with closing(store.open_store(data)) as conn, conn:
        for i in range(n):
            t = at - timedelta(hours=2, minutes=5 * i)
            conn.execute("INSERT INTO send_ledger(at, local_date, surface, kind, counted, ref) VALUES (?,?,?,?,1,?)",
                         (store.iso(t), t.date().isoformat(), "dayplan", "ping", f"x{i}"))


@pytest.mark.parametrize("used,sent", [(11, True), (12, False), (15, False)])
def test_an_ordinary_offer_stops_at_twelve_and_then_the_model_is_not_asked(data_dir, qroot, used, sent):
    world(data_dir, mode="pilot")
    spend(data_dir, used)
    tg = FakeTelegram()
    row, m = one_tick(data_dir, offer(PLANTS_TEXT, ref="todoist:102"), {"todoist": [PLANTS]}, now=AT, telegram=tg)
    assert (len(m.posts), len(tg.calls)) == ((1, 1) if sent else (0, 0)), row
    if not sent:
        assert (row["decision"], row["reason"]) == ("gated_silent", "all_held_back:allowance_used"), row
        with closing(store.open_store(data_dir)) as conn:
            assert store.get_wake_state(conn) is None                    # nothing was used up: judged tomorrow


@pytest.mark.parametrize("used,outcome", [(12, "sent"), (15, "sent")])
def test_an_urgent_item_late_on_a_busy_day_is_still_sent(data_dir, qroot, used, outcome):
    world(data_dir, mode="pilot")
    spend(data_dir, used)
    tg = FakeTelegram()
    row, m = one_tick(data_dir, offer(DENTIST_TEXT, ref="cal:dentist"), {"todoist": [PLANTS], "calendar": [DENTIST]},
                      now=AT, telegram=tg)
    assert len(m.posts) == 1 and row["outcome"] == outcome, row
    assert len(tg.calls) == (1 if outcome == "sent" else 0)
    assert "- todoist:102: only urgent messages can still go out today" in str(m.posts[0]["messages"])


def test_the_models_own_urgency_flag_opens_nothing(data_dir, qroot):
    world(data_dir, mode="pilot")
    spend(data_dir, 13)
    tg = FakeTelegram()
    row, _ = one_tick(data_dir, offer(PLANTS_TEXT, ref="todoist:102", time_critical=True),
                      {"todoist": [PLANTS], "calendar": [DENTIST]}, now=AT, telegram=tg)
    # the pick is held, so the model is asked once more (for the urgent event); the script then answers with silence
    assert tg.calls == [] and row["decision"] == "model_silent" and "refocus" in row["gate_reason"], row


def test_practice_mode_and_other_levels_keep_no_urgent_texts(data_dir):
    world(data_dir)                                                      # practice: uncapped, the model is asked
    spend(data_dir, 16)
    row, m = one_tick(data_dir, offer(PLANTS_TEXT, ref="todoist:102"), {"todoist": [PLANTS]}, now=AT)
    assert len(m.posts) == 1 and row["outcome"] == "prepared", row
    world(data_dir, mode="pilot", level="close")
    with closing(store.open_store(data_dir)) as conn:
        assert caps.offers_spent(conn, AT) is False
        assert caps.global_claim(conn, AT, surface="offer", kind="offer", urgent=True) == "global_day_cap"


@pytest.mark.parametrize("cap,max_on,kept", [(16, True, 3), (8, True, 1), (4, True, 0), (16, False, 0), (None, True, 0)])
def test_the_share_for_urgent_items(cap, max_on, kept):
    assert caps.urgent_for(cap, max_on) == kept


@pytest.mark.parametrize("sent,urgent,want", [(11, False, "ok"), (12, False, "cap_reached"), (12, True, "ok"),
                                              (15, True, "ok"), (16, True, "cap_reached")])
def test_the_offer_limit_itself_lets_an_urgent_offer_use_the_whole_day_cap(data_dir, sent, urgent, want):
    from ruby.schedule import band_at
    world(data_dir, mode="pilot")
    cfg = {"mode": "pilot", "ramp": "ceiling"}
    with closing(store.open_store(data_dir)) as conn:
        lim = caps.offer_limits(conn, cfg, band_at(AT), AT)
    assert caps.send_decision(AT, band_at(AT), sent, None, "pilot", "ceiling", urgent, limits=lim)[1] == want


# ---------------------------------------------------------------- found in review: nothing that matters comes late

def two(first, second):
    """A model that answers ``first``, then ``second``, within one check."""
    from test_level_tick import Model
    return Model(first, second)


def test_a_wrong_pick_with_only_urgent_texts_left_still_gets_the_urgent_event_out(data_dir, qroot):
    from test_level_tick import run
    world(data_dir, mode="pilot")
    spend(data_dir, 12)
    tg, m = FakeTelegram(), two(offer(PLANTS_TEXT, ref="todoist:102"), offer(DENTIST_TEXT, ref="cal:dentist"))
    row = run(AT, m, {"todoist": [PLANTS], "calendar": [DENTIST]}, telegram=tg)
    assert (len(m.posts), row["outcome"], len(tg.calls)) == (2, "sent", 1), row
    assert texts(data_dir) == [DENTIST_TEXT]


@pytest.mark.parametrize("times,reason", [((10,), "controls_gap"), ((25, 30, 35, 40), "send_refused:global_cap")])
def test_an_item_refused_only_because_of_recent_texts_is_judged_again_at_the_next_check(data_dir, qroot, times, reason):
    world(data_dir, mode="pilot")
    one_tick(data_dir, SILENT, {"todoist": [PLANTS]}, now=T0)
    with closing(store.open_store(data_dir)) as conn, conn:
        for i, minutes in enumerate(times):
            t = T0 + HALF - timedelta(minutes=minutes)
            conn.execute("INSERT INTO send_ledger(at, local_date, surface, kind, counted, ref) VALUES (?,?,?,?,1,?)",
                         (store.iso(t), t.date().isoformat(), "dayplan", "ping", f"p{i}"))
    both, tg = {"todoist": [PLANTS, SHELVES]}, FakeTelegram()
    doc = offer("Sort the garage shelves is still open.", ref="todoist:103")
    row, _ = one_tick(data_dir, doc, both, now=T0 + HALF, telegram=tg)
    assert (row["reason"], tg.calls) == (reason, []), row
    row, _ = one_tick(data_dir, doc, both, now=T0 + 2 * HALF, telegram=tg)
    assert row["outcome"] == "sent" and len(tg.calls) == 1, row


def test_a_trip_already_mentioned_is_no_reason_at_every_check(data_dir):
    world(data_dir)
    trip = travel("far", "2026-11-27T08:55:00-05:00", minutes=360)
    records = {"calendar": [cal("far", "2026-11-27T16:00:00-05:00", title="Harbor concert")], "travel": [trip],
               "todoist": [PLANTS]}                        # something else to talk about, but no reason to
    row, _ = one_tick(data_dir, offer("Time to leave for the Harbor concert.", ref=trip["ref"], trigger="leave_by"), records)
    assert row["outcome"] == "prepared", row
    calls = [len(one_tick(data_dir, SILENT, records, now=T0 + i * HALF)[1].posts) for i in range(1, 6)]
    assert calls == [0] * 5


def test_a_trip_not_yet_mentioned_stays_a_reason(data_dir):
    world(data_dir)
    records = {"calendar": [cal("far", "2026-11-27T16:00:00-05:00", title="Harbor concert")],
               "travel": [travel("far", "2026-11-27T08:55:00-05:00", minutes=360)]}
    assert [c for c, _ in day(data_dir, [records] * 4)] == [1] * 4


def test_nothing_is_asked_once_the_whole_day_is_used_up(data_dir, qroot):
    world(data_dir, mode="pilot")
    spend(data_dir, 16)
    row, m = one_tick(data_dir, offer(DENTIST_TEXT, ref="cal:dentist"), {"todoist": [PLANTS], "calendar": [DENTIST]},
                      now=AT, telegram=FakeTelegram())
    assert m.posts == [] and row["reason"] == "all_held_back:allowance_used", row


def test_an_hour_of_quiet_means_an_hour_even_when_the_judgment_ended_late(data_dir):
    world(data_dir, judge_cfg={"max_silence_h": 1})
    records = {"todoist": [PLANTS]}
    one_tick(data_dir, SILENT, records, now=T0 + timedelta(seconds=90))
    asked = [len(one_tick(data_dir, SILENT, records, now=T0 + i * HALF)[1].posts) for i in (1, 2, 3)]
    assert asked == [0, 1, 0]


def test_flagged_mail_and_a_source_that_works_again_are_reasons():
    def gate(prev, records, coverage=()):
        return wake.evaluate(prev, records=records, coverage=coverage, now=T0, band="weekday", profile_hash="p",
                             rules_version="r", real_only=True).reasons
    down, up = [{"source": "todoist", "ok": False}], [{"source": "todoist", "ok": True}]
    state = wake.evaluate(None, records=[PLANTS], coverage=down, now=T0, band="weekday", profile_hash="p",
                          rules_version="r", real_only=True).state
    assert gate(state, [PLANTS], down) == ["no_change"] and gate(state, [PLANTS], up) == ["source_recovery"]
    assert gate(state, [PLANTS, {**NEWS, "flagged": True}], down) == ["real_change"]
