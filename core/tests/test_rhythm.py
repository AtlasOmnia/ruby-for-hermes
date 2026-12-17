"""S15a Daily Rhythm (docs/design/s15-daily-rhythm.md §8, contract docs/design/s15-rhythm-contract.md): three slot
messages inside the existing tick — morning brief, midday delta, early wrap — with their own budget, cooldown
dedupe with interrupts in both directions, per-slot feedback + auto-mute, and ``rhythm.mode`` off | shadow | live
(ships off). Everything here is invented."""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime

import pytest

from conftest import REPO, et
from judge_helpers import mail, task
from rhythm_helpers import Routed, decision, q, rdoc, run, setup
from send_helpers import CHAT, Boom, FakeTelegram
from ruby import digest, feedback, judge_tick, paths, prompt, store


def _imsg(data_dir, tmp_path, monkeypatch):
    """R6 r2 (owner decision 3): a brief with a WORK line goes by iMessage only -- these tests bind a synthetic iMessage
    channel (fake imsg) instead of the Telegram-only harness."""
    from imsg_helpers import FakeImsg, write_binding
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    write_binding(data_dir.parent, fake, fallback="telegram")
    fake.set({"send": {"ok": "G1"}})
    return fake

MON = (2026, 11, 23)
SAT = (2026, 11, 28)
TASK = task(1, "2026-11-23", title="Renew library card")
TASK2 = task(2, "2026-11-23", title="Return the drill")
BUSINESS = task(3, "2026-11-23", lane="business", title="Quote follow-up for the office job")
WORK = mail(5, "Resident incident review", lane="work")


def rh():
    from ruby import rhythm
    return rhythm


def runs(data) -> list[dict]:
    return q(data, "SELECT * FROM rhythm_runs ORDER BY id")


# ---------- schedule ----------

def test_slot_schedule_weekday_brief_midday_wrap():
    cfg = rh().parse_config({})
    at = lambda hh, mm: rh().slot_at(et(*MON, hh, mm), cfg)  # noqa: E731
    assert at(8, 0) == ("brief", "08:00") and at(8, 29) == ("brief", "08:00")
    assert at(7, 59) is None and at(8, 30) is None
    assert at(11, 30) == ("midday", "11:30") and at(12, 0) is None
    assert at(14, 30) == ("wrap", "14:30") and at(23, 0) is None


def test_slot_schedule_weekend_brief_at_band_start_and_no_wrap():
    cfg = rh().parse_config({})
    at = lambda hh, mm: rh().slot_at(et(*SAT, hh, mm), cfg)  # noqa: E731
    assert at(8, 0) is None  # 08:00 is outside the weekend band
    assert at(9, 0) == ("brief", "09:00")
    assert at(11, 30) == ("midday", "11:30")
    assert at(14, 30) is None  # no weekend wrap


def test_config_ships_off_with_section8_defaults(data_dir):
    cfg = rh().load_config(data_dir)
    assert cfg["mode"] == "off" and cfg["morning_empty"] == "line"
    assert cfg["slots"] == {"brief": {"weekday": "08:00", "weekend": "09:00"},
                            "midday": {"weekday": "11:30", "weekend": "11:30"},
                            "wrap": {"weekday": "14:30", "weekend": None}}
    assert cfg["budget"] == {"weekday": 3, "weekend": 2}


@pytest.mark.parametrize("block", [
    {"mode": "loud"},
    {"mode": "live"},                                            # live without the rubyctl stamp
    {"slots": {"brief": {"weekday": "07:30"}}},                  # before the weekday band
    {"slots": {"brief": {"weekend": "08:30"}}},                  # before the weekend band
    {"slots": {"wrap": {"weekday": "23:30"}}},                   # overnight
    {"slots": {"wrap": {"weekday": "19:30"}}},                   # outside the day band
    {"slots": {"midday": {"weekday": "07:00"}}},
    {"slots": {"midday": {"weekday": "8:5"}}},                   # not HH:MM
    {"slots": {"wrap": {"weekday": "10:00"}}},                   # wrap before midday
    {"slots": {"nap": {"weekday": "13:00"}}},                    # unknown slot
    {"morning_empty": "maybe"},
    {"budget": {"weekday": 4}},
    {"window_min": 5},
    {"mute": {"last": 5, "threshold": 6}},
    {"surprise": 1},
])
def test_config_validation_refuses(block):
    with pytest.raises(rh().ConfigError):
        rh().parse_config(block)


def test_invalid_rhythm_block_holds_the_tick(data_dir):
    setup(data_dir, rhythm_mode=None)
    raw = json.loads((data_dir / "config.json").read_text())
    raw["rhythm"] = {"mode": "shadow", "slots": {"brief": {"weekday": "06:00"}}}
    (data_dir / "config.json").write_text(json.dumps(raw))
    rec = run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(), Boom())
    assert (rec["decision"], rec["reason"]) == ("held", "config_invalid")


# ---------- mode ----------

@pytest.mark.parametrize("explicit_off", [False, True])
def test_mode_off_sends_nothing_and_writes_nothing(data_dir, explicit_off):
    setup(data_dir, rhythm_mode="off" if explicit_off else None)
    r, t = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")])]), Boom()
    rec = run(et(*MON, 8, 0), {"todoist": [TASK]}, r, t)
    assert rec["decision"] == "model_silent"  # the interrupt ran as before
    assert r.rhythm_posts() == [] and t.calls == []
    assert runs(data_dir) == [] and rec.get("rhythm_slot") is None


def test_shadow_logs_only_and_shows_in_the_digest(data_dir):
    setup(data_dir, ruby_mode="pilot", rhythm_mode="shadow")
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")])])
    rec = run(et(*MON, 8, 0), {"todoist": [TASK]}, r, Boom())
    row = runs(data_dir)[0]
    assert (row["slot"], row["mode"], row["outcome"], row["items_shown"]) == ("brief", "shadow", "shadow", 1)
    assert rec["rhythm_slot"] == "brief" and rec["rhythm_outcome"] == "shadow"
    topics = q(data_dir, "SELECT topic, shadow, offer_id FROM offer_topics")
    assert topics == [{"topic": "todoist:1", "shadow": 1, "offer_id": None}]
    # the existing digest shows it (Ruby is in pilot: only rhythm lines are posted)
    conn = store.open_store(data_dir)
    try:
        tg = FakeTelegram()
        out = digest.run(conn, data_dir, et(*MON, 21, 0), trigger="manual", transport=tg)
        assert out["posted"] == 1, out
        assert tg.texts()[0].startswith("[shadow] [R1] rhythm brief 08:00")
        assert "Library card renewal is due today." in tg.texts()[0]
        kinds = [r["kind"] for r in conn.execute("SELECT kind FROM digest_items")]
        assert kinds == ["rhythm"]
        # a reaction on the digest line labels the slot run; rhythm lines are never bench cases
        mid = conn.execute("SELECT chat_id, message_id FROM digest_items").fetchone()
        out = feedback.record_reaction(conn, chat_id=mid["chat_id"], message_id=mid["message_id"], emojis=["👎"],
                                       now=et(*MON, 21, 5))
        assert out["target"] == "digest"
        assert conn.execute("SELECT label FROM rhythm_runs").fetchone()[0] == "not_useful"
        counts = feedback.export_bench(conn, data_dir / "bench" / "x.jsonl")
        assert counts["exported"] == 0 and counts["skipped_no_snapshot"] == 0
    finally:
        conn.close()


def test_live_rhythm_runs_as_shadow_while_ruby_is_in_shadow(data_dir):
    setup(data_dir, ruby_mode="shadow", rhythm_mode="live")
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")])])
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, Boom())
    assert (runs(data_dir)[0]["mode"], runs(data_dir)[0]["outcome"]) == ("shadow", "shadow")


# ---------- brief ----------

def _seed_queue(data, now):
    conn = store.open_store(data)
    try:
        cid = conn.execute(
            "INSERT INTO candidates(item_ref, lane, source, status, kind, text, created_at) "
            "VALUES ('scan:plumber', 'personal', 'session_scan', 'open', 'follow_up', "
            "'Call the plumber back about the quote', ?)", (store.iso(now),)).lastrowid
        conn.execute("INSERT INTO dream_queue(for_date, candidate_id, rank, score, night) VALUES (?,?,?,?,?)",
                     (now.date().isoformat(), cid, 1, 0.9, "2026-11-22"))
    finally:
        conn.close()


def test_brief_live_sends_items_from_the_prepare_queue(data_dir):
    setup(data_dir)
    _seed_queue(data_dir, et(*MON, 2, 0))
    r = Routed(rhythm_docs=[rdoc("brief", [("scan:plumber", "Call the plumber back about the quote today."),
                                           ("todoist:1", "Library card renewal is due today.")])])
    tg = FakeTelegram()
    rec = run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg)
    assert tg.texts() == ["[R1] Morning brief\n• Call the plumber back about the quote today.\n"
                          "• Library card renewal is due today."]
    # R6 r3 recorded pin edit: rhythm-v2 (WORK records without place fields; shown facts saved for the digest's taint)
    assert "rhythm-v2" in r.rhythm_system() and "morning brief" in r.rhythm_user().lower()
    assert '"prepared_rank": 1' in r.rhythm_user()
    row = runs(data_dir)[0]
    assert (row["slot"], row["outcome"], row["state"], row["items_shown"], row["day_type"]) == (
        "brief", "sent", "confirmed", 2, "weekday")
    assert [i["status"] for i in json.loads(row["items"])] == ["item", "item"]
    assert rec["rhythm_slot"] == "brief" and rec["rhythm_items"] == 2 and rec["rhythm_silent_reason"] is None
    # rhythm texts are not offers: interrupt caps / spacing never see them
    assert q(data_dir, "SELECT count(*) n FROM offers")[0]["n"] == 0


def test_clear_day_line_when_the_morning_is_empty(data_dir):
    setup(data_dir)
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [])]), tg)
    assert tg.texts() == ["[R1] Morning brief: clear day — nothing needs you today.\n"     # §7.1 recorded pin edit:
                          "Checked at 08:00: bills, calendar, mail, reminders, tasks, travel times, and "
                          "weather."]                                   # a verified zero names sources + time
    row = runs(data_dir)[0]
    assert (row["outcome"], row["clear_day"], row["items_shown"]) == ("sent", 1, 0)


def test_empty_morning_skip_is_silent(data_dir):
    setup(data_dir, morning_empty="skip")
    t = Boom()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [])]), t)
    row = runs(data_dir)[0]
    assert (row["outcome"], row["silent_reason"]) == ("silent", "model_empty") and t.calls == []


def test_brief_runs_once_per_day(data_dir):
    setup(data_dir)
    r, tg = Routed(rhythm_docs=[rdoc("brief", [])]), FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg)
    run(et(*MON, 8, 15), {"todoist": [TASK]}, r, tg)  # same window: already consumed
    assert len(r.rhythm_posts()) == 1 and len(tg.calls) == 1


def test_unknown_ref_fails_and_does_not_consume_the_slot(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:99", "Something invented.")]), rdoc("brief", [])])
    t = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, t)
    row = runs(data_dir)[0]
    assert (row["outcome"], row["reason"], row["consumed"]) == ("failed", "invalid:unknown_ref", 0)
    assert t.calls == []
    run(et(*MON, 8, 15), {"todoist": [TASK]}, r, t)  # retried inside the window
    assert [x["outcome"] for x in runs(data_dir)] == ["failed", "sent"]


def test_brief_limits_items_to_three(data_dir):
    setup(data_dir)
    recs = [task(i, "2026-11-23", title=f"Chore number {i}") for i in range(1, 6)]
    items = [(f"todoist:{i}", f"Chore {i} is due today.") for i in range(1, 6)]
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": recs}, Routed(rhythm_docs=[rdoc("brief", items)]), tg)
    assert tg.texts()[0].count("\n• ") == 3
    row = runs(data_dir)[0]
    assert row["items_proposed"] == 5 and row["items_shown"] == 3 and json.loads(row["dropped"])["limit"] == 2


def test_work_plain_wording_now_shown_in_the_brief(data_dir, tmp_path, monkeypatch):
    # R6 recorded pin edit (was test_work_is_pointer_only_in_the_brief: dropped validator / all_dropped): a WORK-lane
    # item's brief line is no longer held to the pointer template (work details may appear, 2026-12-04 / R6).
    # R6 r2 recorded pin edit: sent over the (synthetic) iMessage binding -- WORK lines never go by Telegram.
    setup(data_dir)
    fake = _imsg(data_dir, tmp_path, monkeypatch)
    r = Routed(rhythm_docs=[rdoc("brief", [("mail:5", "Resident incident review needs a reply.")])])
    tg = Boom()
    run(et(*MON, 8, 0), {"mail": [WORK]}, r, tg)
    row = runs(data_dir)[0]
    assert json.loads(row["dropped"])["validator"] == 0
    assert fake.texts() == ["RUBY [R1] Morning brief\n• Resident incident review needs a reply."] and tg.calls == []


def test_work_pointer_template_passes_in_the_brief(data_dir, tmp_path, monkeypatch):
    setup(data_dir)
    fake = _imsg(data_dir, tmp_path, monkeypatch)                  # R6 r2 recorded pin edit: iMessage, not Telegram
    r = Routed(rhythm_docs=[rdoc("brief", [("mail:5", "A WORK item needs you today — check WORK mail.")])])
    tg = Boom()
    run(et(*MON, 8, 0), {"mail": [WORK]}, r, tg)
    assert fake.texts() == ["RUBY [R1] Morning brief\n• A WORK item needs you today — check WORK mail."]


def test_weekend_brief_shows_no_work_lanes(data_dir):
    setup(data_dir)
    sat_task = task(1, "2026-11-28", title="Renew library card")
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")])])
    tg = FakeTelegram()
    run(et(*SAT, 9, 0), {"todoist": [sat_task, task(3, "2026-11-28", lane="business", title="Office quote")],
                         "mail": [WORK]}, r, tg)
    user = r.rhythm_user()
    assert "todoist:1" in user and "todoist:3" not in user and "mail:5" not in user
    assert runs(data_dir)[0]["day_type"] == "weekend" and len(tg.calls) == 1


# ---------- midday ----------

def test_midday_is_silent_on_an_unchanged_day(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK, BUSINESS]}, r, tg)
    rec = run(et(*MON, 11, 30), {"todoist": [TASK, BUSINESS]}, r, tg)  # busy but unchanged
    assert len(r.rhythm_posts()) == 1 and len(tg.calls) == 1  # no model call, no message
    mid = runs(data_dir)[1]
    assert (mid["slot"], mid["outcome"], mid["silent_reason"]) == ("midday", "silent", "no_change")
    assert rec["rhythm_silent_reason"] == "no_change"


def test_midday_shows_only_what_changed_since_the_brief(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")]),
                            rdoc("midday", [("todoist:2", "The drill return was added for today.")])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg)
    run(et(*MON, 11, 30), {"todoist": [TASK, TASK2]}, r, tg)
    user = r.rhythm_user()
    assert "todoist:2" in user and "todoist:1" not in user
    assert tg.texts()[-1] == "[R2] Midday check\n• The drill return was added for today."


def test_midday_without_a_brief_is_silent(data_dir):
    setup(data_dir)
    t = Boom()
    run(et(*MON, 11, 30), {"todoist": [TASK]}, Routed(), t)
    row = runs(data_dir)[0]
    assert (row["slot"], row["silent_reason"]) == ("midday", "no_brief") and t.calls == []


# ---------- wrap ----------

def test_wrap_is_personal_only_with_done_and_slid(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[
        rdoc("brief", [("todoist:1", "Library card renewal is due today."),
                       ("todoist:2", "The drill return is due today.")]),
        rdoc("wrap", [("todoist:1", "Library card renewal is off the list."),
                      ("todoist:2", "The drill return is still open.")],
             suggestion="Drop the drill off on the way out tomorrow morning.")])
    tg = FakeTelegram()
    # R6 r3 recorded pin edit: no WORK record in the MORNING brief's input (a brief whose prompt shows WORK content is
    # iMessage-only, owner decision 3 / review R2 finding 2, and this harness is Telegram-only, so it would be held and
    # never become the wrap's "earlier" list). The wrap's own input still has the WORK mail: it must stay out of the wrap.
    run(et(*MON, 8, 0), {"todoist": [TASK, TASK2, BUSINESS]}, r, tg)
    run(et(*MON, 14, 30), {"todoist": [TASK2, BUSINESS], "mail": [WORK]}, r, tg)  # TASK is done
    user = r.rhythm_user()
    assert "todoist:1" in user and "todoist:2" in user
    assert "todoist:3" not in user and "mail:5" not in user  # wrap: personal lane only
    assert tg.texts()[-1] == ("[R2] Wrap-up\nDone:\n• Library card renewal is off the list.\n"
                              "Slid:\n• The drill return is still open.\n"
                              "Next: Drop the drill off on the way out tomorrow morning.")
    items = q(data_dir, "SELECT item_ref, status FROM rhythm_items WHERE run_id = "
                        "(SELECT run_id FROM rhythm_runs WHERE slot = 'wrap') ORDER BY pos")
    assert items == [{"item_ref": "todoist:1", "status": "done"}, {"item_ref": "todoist:2", "status": "slid"}]


def test_wrap_refuses_a_work_lane_ref(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")]),
                            rdoc("wrap", [("todoist:3", "The office quote slid.")])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK, BUSINESS]}, r, tg)
    run(et(*MON, 14, 30), {"todoist": [TASK, BUSINESS]}, r, tg)
    wrap = runs(data_dir)[1]
    assert (wrap["outcome"], wrap["reason"]) == ("failed", "invalid:unknown_ref") and len(tg.calls) == 1


def test_wrap_with_nothing_done_or_open_is_silent(data_dir):
    setup(data_dir)
    t = Boom()
    run(et(*MON, 14, 30), {"todoist": [BUSINESS]}, Routed(), t)
    row = runs(data_dir)[0]
    assert (row["slot"], row["silent_reason"]) == ("wrap", "nothing_to_wrap") and t.calls == []


# ---------- dedupe with interrupts ----------

def test_rhythm_item_cools_down_the_same_interrupt(data_dir):
    setup(data_dir)
    r = Routed(interrupt=[decision("silent"),
                          decision("offer", "todoist:1", "Your library card renewal is due today.")],
               rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg)
    rec = run(et(*MON, 8, 30), {"todoist": [TASK, TASK2]}, r, tg)  # TASK2 wakes the gate
    # tick focus: todoist:1 is held back (cooldown from the brief); the judge still picked it, so it is re-judged once
    # without it (the script has no third answer: silent) — no send either way
    assert (rec["decision"], rec["outcome"]) == ("model_silent", "silent") and "refocus" in rec["gate_reason"]
    assert len(tg.calls) == 1


def test_interrupt_offer_cools_down_the_same_rhythm_item(data_dir):
    from judge_helpers import cal
    setup(data_dir)
    event = cal("visit", "2026-11-23T08:40:00-05:00")
    r = Routed([decision("offer", "cal:visit", "Dentist appointment in forty minutes.")],
               [rdoc("brief", [("cal:visit", "Dentist appointment this morning.")])])
    tg = FakeTelegram()
    rec = run(et(*MON, 8, 0), {"calendar": [event]}, r, tg)
    assert rec["reason"] == "sent" and len(tg.calls) == 1
    row = runs(data_dir)[0]
    assert (row["outcome"], row["silent_reason"]) == ("silent", "all_dropped")
    assert json.loads(row["dropped"])["cooldown"] == 1


# ---------- budget ----------

def test_rhythm_has_its_own_budget_and_never_uses_interrupt_caps(data_dir):
    setup(data_dir)
    conn = store.open_store(data_dir)
    for i in range(4):  # week-1 weekday interrupt cap is 4: interrupts are capped for today
        store.create_offer(conn, tag=f"X{i}", lane="personal", item_ref=f"seed:{i}", text="seed",
                           now=et(*MON, 7, 0), band="weekday")
    conn.close()
    r = Routed(interrupt=[decision("offer", "todoist:2", "The drill return is due today.")],
               rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")])])
    tg = FakeTelegram()
    rec = run(et(*MON, 8, 0), {"todoist": [TASK, TASK2]}, r, tg)
    assert rec["reason"] == "cap_reached"           # interrupt caps unchanged
    assert tg.texts() == ["[R1] Morning brief\n• Library card renewal is due today."]
    conn = store.open_store(data_dir)
    try:
        assert judge_tick._pilot_counts(conn, "weekday", et(*MON, 8, 5))[0] == 4  # rhythm never counted
    finally:
        conn.close()


def test_rhythm_budget_silences_further_slots(data_dir):
    setup(data_dir, budget={"weekday": 1, "weekend": 1})
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg)
    run(et(*MON, 11, 30), {"todoist": [TASK, TASK2]}, r, tg)
    mid = runs(data_dir)[1]
    assert (mid["outcome"], mid["silent_reason"]) == ("silent", "budget") and len(tg.calls) == 1


# ---------- feedback + auto-mute ----------

def _seed_sent(data, n):
    conn = store.open_store(data)
    try:
        for i in range(1, n + 1):
            day = f"2026-11-{10 + i:02d}"
            at = store.iso(datetime.fromisoformat(f"{day}T08:00:00-05:00"))
            conn.execute("INSERT INTO rhythm_runs(run_id, local_date, slot, day_type, scheduled_for, mode, outcome, "
                         "consumed, state, chat_id, message_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (f"seed{i}", day, "brief", "weekday", "08:00", "live", "sent", 1, "confirmed", CHAT,
                          f"m{i}", at))
    finally:
        conn.close()


def test_reaction_labels_the_rhythm_run_and_three_thumbs_down_mute_the_slot(data_dir):
    setup(data_dir)
    _seed_sent(data_dir, 5)
    conn = store.open_store(data_dir)
    try:
        out = feedback.record_reaction(conn, chat_id=CHAT, message_id="m1", emojis=["👍"], now=et(*MON, 7, 0))
        assert out["target"] == "rhythm" and out["label"] == "useful"
        for m in ("m2", "m3"):
            feedback.record_reaction(conn, chat_id=CHAT, message_id=m, emojis=["👎"], now=et(*MON, 7, 0))
        assert conn.execute("SELECT count(*) FROM rhythm_mutes WHERE cleared_at IS NULL").fetchone()[0] == 0
        feedback.record_reaction(conn, chat_id=CHAT, message_id="m4", emojis=["👎"], now=et(*MON, 7, 0))
        assert [r["slot"] for r in conn.execute("SELECT slot FROM rhythm_mutes WHERE cleared_at IS NULL")] == ["brief"]
    finally:
        conn.close()
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(), tg)  # no rhythm model call while muted
    assert len(tg.calls) == 1 and "paused" in tg.texts()[0] and "rhythm unmute brief" in tg.texts()[0]
    today = [r for r in runs(data_dir) if r["local_date"] == "2026-11-23"]
    assert (today[0]["outcome"], today[0]["silent_reason"]) == ("silent", "muted")
    run(et(2026, 11, 24, 8, 0), {"todoist": [TASK]}, Routed(), tg)  # notified once only
    assert len(tg.calls) == 1
    conn = store.open_store(data_dir)
    try:
        rh().unmute(conn, "brief", et(2026, 11, 24, 9, 0))
    finally:
        conn.close()
    run(et(2026, 11, 25, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [])]), tg)
    assert "Morning brief: clear day — nothing needs you today.\nChecked at 08:00: bills" in tg.texts()[-1]  # §7.1 pin


# ---------- store, views, CLI, versions ----------

def test_store_v18_forward_migration_keeps_digest_rows(tmp_path):
    conn = store.connect(tmp_path / "ruby.db")
    for version, sql in enumerate(store.MIGRATIONS[:17], start=1):
        for statement in sql.split(";"):
            if statement.strip():
                conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {version}")
    conn.execute("INSERT INTO digest_items(local_date, kind, text, state, created_at, updated_at) "
                 "VALUES ('2026-11-22', 'overflow', '[shadow] +1 more', 'confirmed', 'x', 'x')")
    assert store.migrate(conn) == store.SCHEMA_VERSION >= 18  # S16b: v19 added on top
    assert conn.execute("SELECT kind FROM digest_items").fetchone()[0] == "overflow"
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    assert {"rhythm_runs", "rhythm_items", "rhythm_mutes", "export_v1_rhythm_runs",
            "export_v1_rhythm_items"} <= tables
    cols = {r[1] for r in conn.execute("PRAGMA table_info(ticks)")}
    assert {"rhythm_slot", "rhythm_outcome", "rhythm_items", "rhythm_silent_reason"} <= cols
    conn.close()


def test_export_rhythm_items_excludes_work(data_dir, tmp_path, monkeypatch):
    setup(data_dir)
    _imsg(data_dir, tmp_path, monkeypatch)        # R6 r2 recorded pin edit: a brief with a WORK line is iMessage-only
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today."),
                                           ("mail:5", "A WORK item needs you today — check WORK mail.")])])
    run(et(*MON, 8, 0), {"todoist": [TASK], "mail": [WORK]}, r, Boom())
    rows = q(data_dir, "SELECT item_ref, item_source, item_key, status FROM export_v1_rhythm_items")
    assert rows == [{"item_ref": "todoist:1", "item_source": "todoist", "item_key": "1", "status": "item"}]
    runs_v = q(data_dir, "SELECT slot, outcome, items_shown FROM export_v1_rhythm_runs")
    assert runs_v == [{"slot": "brief", "outcome": "sent", "items_shown": 2}]


def test_rubyctl_rhythm_status_and_set_mode(tmp_path):
    data = tmp_path / "workspace"
    data.mkdir()

    def ctl(*args):
        return subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "rhythm", *args, "--data-dir", str(data),
                               "--hermes-home", str(tmp_path)], capture_output=True, text=True, timeout=60)
    r = ctl("status")
    assert r.returncode == 0 and "rhythm mode off" in r.stdout, r.stdout + r.stderr
    r = ctl("set-mode", "shadow", "--by", "tester")
    assert r.returncode == 0, r.stdout + r.stderr
    cfg = json.loads((data / "config.json").read_text())["rhythm"]
    assert (cfg["mode"], cfg["mode_set_by"], cfg["mode_set_via"]) == ("shadow", "tester", "rubyctl")
    assert "rhythm mode shadow" in ctl("status").stdout
    assert "brief 08:00" in ctl("status").stdout
    assert ctl("set-mode", "loud").returncode == 2
    assert paths.load_config(data)["mode"] == "shadow"  # Ruby's own mode is untouched


def test_interrupt_prompt_unchanged_and_rhythm_prompt_has_its_own_id():
    assert prompt.PROMPT_VERSION == "judge-v7"
    assert rh().PROMPT_VERSION == "rhythm-v2"     # R6 r3 recorded pin edit (was rhythm-v1)
