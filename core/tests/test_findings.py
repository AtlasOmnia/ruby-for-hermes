"""goals-ideas-v1 §7.1 Empty results + Open faults on the existing proactive messages (morning brief, interrupt
check-ins, model-outage record). Everything is invented: fake collectors, fake router, fake Telegram, no network.

- A "clear day" / "nothing" finding is shown only from a verified zero: every enabled source reported, no wanted body
  missing, nothing omitted from the prompt, the candidates read worked; it names the sources and the check time.
- Otherwise the brief says what it couldn't check, in one compact dated line (first failure, last verified OK or
  "unknown"), from the existing tick receipts; a tick that did not check a source is not recovery.
- Model absence wording is dropped while a run has a coverage gap; unrelated negatives are untouched.
- A verified (degraded) model outage stays open across a gap with no checks; only an ``ok`` check recovers it.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import ROUTER_CFG, collectors, decision, mail, task
from rhythm_helpers import Routed, q, rdoc, setup
from router_helpers import FakeClock
from send_helpers import FakeTelegram
from ruby import digest, judge_tick, outage, router, store, tick
from ruby.collectors import base

MON = (2026, 11, 23)
FRI = (2026, 11, 20)
TASK = task(1, "2026-11-23", title="Renew library card")
WHY = "Library card renewal is due today."


def run(now, recs, routed, tg, failing=()):
    cols = collectors(recs)
    for s in failing:
        cols[s] = (lambda src: (lambda cfg, at, *rest: base.failed(src, "http_503")))(s)
    clock = FakeClock()
    r = router.Router(dict(ROUTER_CFG), transport=routed, clock=clock.monotonic, sleep=clock.sleep)
    return tick.run(now=now, collectors=cols, judge_router=r, clock=clock.monotonic, transport=tg)


def runs(data):
    return q(data, "SELECT * FROM rhythm_runs ORDER BY id")


ALL_OK = ("Checked 7 of 7 sources at 08:00: bills, calendar, mail, reminders, tasks, travel times, weather.")


# ---------- Empty results: the clear-day line ----------

def test_clear_day_only_from_a_verified_zero_and_it_names_sources_and_time(data_dir):
    setup(data_dir)
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [])]), tg)
    assert tg.texts() == ["[R1] Morning brief: clear day — nothing needs you today.\n" + ALL_OK]
    row = runs(data_dir)[0]
    assert (row["outcome"], row["clear_day"]) == ("sent", 1)
    assert json.loads(row["dropped"])["coverage_gaps"] == {"checked": 7, "failed": [], "bodies_missing": {},
                                                           "prompt_dropped": 0, "candidates_failed": False}


def test_failed_source_is_couldnt_check_never_a_clear_day(data_dir):
    setup(data_dir)
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [])]), tg, failing=("todoist",))
    (text,) = tg.texts()
    assert "clear day" not in text and "nothing needs you" not in text
    assert text.split("\n") == [
        "[R1] Morning brief: nothing flagged from what I checked, but I couldn't check everything.",
        "Checked 6 of 7 sources at 08:00: bills, calendar, mail, reminders, travel times, weather.",
        "Couldn't check: tasks (failing since today 08:00; last OK unknown)."]
    assert "http_503" not in text                      # fixed labels only, never an error code
    row = runs(data_dir)[0]
    assert (row["outcome"], row["clear_day"]) == ("sent", 0)
    assert json.loads(row["dropped"])["coverage_gaps"]["failed"] == ["todoist"]


def test_missing_mail_body_is_named_and_blocks_the_clear_day(data_dir):
    setup(data_dir)
    m = dict(mail(7, "Quarterly statement", body=None), body_status="unavailable")
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"mail": [m]}, Routed(rhythm_docs=[rdoc("brief", [])]), tg)
    (text,) = tg.texts()
    assert "clear day" not in text and text.endswith("Couldn't check: 1 mail body.")
    assert "Quarterly statement" not in text


def test_disabled_bodies_are_the_owners_setting_not_a_gap(data_dir):
    setup(data_dir)
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"mail": [mail(7, "Hello", body=None)]}, Routed(rhythm_docs=[rdoc("brief", [])]), tg)
    assert tg.texts()[0].startswith("[R1] Morning brief: clear day")


def test_couldnt_check_empty_brief_is_fixed_text_and_keeps_the_channel_fallback(data_dir):
    """Like the clear-day line, the "couldn't check" empty brief carries no model or record text, so a prompt that
    showed a WORK record does not make it iMessage-only (the Telegram-only harness would hold a tainted text)."""
    setup(data_dir)
    work = mail(5, "Resident incident review", lane="work")
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK], "mail": [work]}, Routed(rhythm_docs=[rdoc("brief", [])]), tg,
        failing=("weather",))
    (text,) = tg.texts()
    assert text.startswith("[R1] Morning brief: nothing flagged from what I checked")
    assert "Resident" not in text and runs(data_dir)[0]["outcome"] == "sent"


def test_candidates_read_failing_is_not_a_verified_zero(data_dir, monkeypatch):
    setup(data_dir)

    def boom(*a, **kw):
        raise RuntimeError("synthetic")
    monkeypatch.setattr(judge_tick, "candidate_records", boom)
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [])]), tg)
    (text,) = tg.texts()
    assert "clear day" not in text and text.endswith("Couldn't check: saved follow-ups.")


def test_items_brief_with_a_gap_carries_exactly_one_couldnt_check_line(data_dir):
    setup(data_dir)
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [("todoist:1", WHY)])]), tg,
        failing=("weather", "bills"))
    assert tg.texts() == ["[R1] Morning brief\n• " + WHY + "\nCouldn't check: bills (failing since today 08:00; "
                          "last OK unknown); weather (failing since today 08:00; last OK unknown)."]


def test_items_brief_with_full_coverage_is_unchanged(data_dir):
    setup(data_dir)
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [("todoist:1", WHY)])]), tg)
    assert tg.texts() == ["[R1] Morning brief\n• " + WHY]


def test_shadow_brief_with_a_gap_reaches_the_digest_revalidated(data_dir):
    setup(data_dir, rhythm_mode="shadow")
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [])]), FakeTelegram(),
        failing=("todoist",))
    conn = store.open_store(data_dir)
    try:
        tg = FakeTelegram()
        out = digest.run(conn, data_dir, et(*MON, 21, 0), trigger="manual", transport=tg)
        assert out["posted"] == 1, out
        assert "Couldn't check: tasks (failing since today 08:00; last OK unknown)." in tg.texts()[0]
        assert "clear day" not in tg.texts()[0]
    finally:
        conn.close()


# ---------- Empty results: model absence wording ----------

BILLS_DOWN = "Couldn't check: bills (failing since today 08:00; last OK unknown)."
TASK2 = task(2, "2026-11-23", title="Return drill")


def test_model_absence_claim_is_suppressed_but_the_verified_item_and_fault_stay(data_dir):
    """REVIEW B1: the unsupported clause goes, the verified finding stays (saferender title + due, validated), and the
    open fault is still shown; the run is not silently consumed."""
    setup(data_dir)
    doc = rdoc("brief", [("todoist:1", "Library card renewal is due today; nothing else is due.")])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[doc]), tg, failing=("bills",))
    assert tg.texts() == ["[R1] Morning brief\n• Renew library card — due today.\n" + BILLS_DOWN]
    row = runs(data_dir)[0]
    assert (row["outcome"], row["silent_reason"], row["clear_day"]) == ("sent", None, 0)
    d = json.loads(row["dropped"])
    assert (d["absence"], d["absence_rendered"]) == (1, 1)
    run(et(*MON, 8, 15), {"todoist": [TASK]}, Routed(), tg, failing=("bills",))   # same window: one brief only
    assert len(tg.calls) == 1


def test_mixed_brief_keeps_both_verified_items_when_one_has_an_absence_clause(data_dir):
    setup(data_dir)
    doc = rdoc("brief", [("todoist:1", WHY), ("todoist:2", "The drill return is due today; nothing else is pressing.")])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK, TASK2]}, Routed(rhythm_docs=[doc]), tg, failing=("bills",))
    assert tg.texts() == ["[R1] Morning brief\n• " + WHY + "\n• Return drill — due today.\n" + BILLS_DOWN]


@pytest.mark.parametrize("rec", [
    dict(task(3, "2026-11-23", title="Pharmacy pickup slip"), local_only=True),   # pointer-only: no title, ever
    task(3, "2026-11-23", title="No meetings Friday"),                            # the title itself claims absence
])
def test_unrenderable_absence_item_never_silences_the_couldnt_check_line(data_dir, rec):
    setup(data_dir)
    doc = rdoc("brief", [("todoist:3", "This one is due today; nothing else is.")])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [rec]}, Routed(rhythm_docs=[doc]), tg, failing=("bills",))
    row = runs(data_dir)[0]
    assert row["outcome"] == "sent" and row["silent_reason"] is None and row["clear_day"] == 0
    assert row["text"].split("\n") == [
        "[R1] Morning brief: I couldn't check everything, so I left out what I couldn't confirm.",
        "Checked 6 of 7 sources at 08:00: calendar, mail, reminders, tasks, travel times, weather.", BILLS_DOWN]
    assert rec["title"] not in row["text"] and "nothing" not in row["text"].lower()
    assert json.loads(row["dropped"])["absence"] == 1


def test_midday_absence_clause_keeps_the_verified_item(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", WHY)]),
                            rdoc("midday", [("todoist:2", "The drill return was added for today; nothing else is new.")])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg, failing=("bills",))
    run(et(*MON, 11, 30), {"todoist": [TASK, TASK2]}, r, tg, failing=("bills",))
    assert tg.texts()[-1] == "[R2] Midday check\n• Return drill — due today."


def test_model_absence_claim_with_full_coverage_is_kept(data_dir):
    setup(data_dir)
    doc = rdoc("brief", [("todoist:1", "Library card renewal is due today; nothing else is due.")])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[doc]), tg)
    assert tg.texts() == ["[R1] Morning brief\n• Library card renewal is due today; nothing else is due."]


@pytest.mark.parametrize("text", [
    "Nothing else is due today.", "No other bills this week.", "None of your tasks are overdue.",
    "Your inbox is clear.", "All clear for the morning.", "No new mail since last night.", "Clear day ahead.",
    "There's nothing on your calendar until 3 pm.", "No meetings today.", "Your calendar is empty this afternoon.",
    # REVIEW B2: the plain forms
    "Nothing is due today.", "Nothing's due today.", "Nothing\u2019s due today.", "Nothing is overdue.",
    "Nothing was flagged overnight.", "No overdue tasks or bills.", "There are no overdue bills.",
    "That's the only bill due this week.", "The only meeting today is at 3 pm.", "Only one task is due today.",
    "You have zero meetings today.", "Zero new emails since last night.",
])
def test_absence_phrases_match(text):
    from ruby import findings
    assert findings.absence_claim(text)


@pytest.mark.parametrize("text", [
    WHY, "No rush: the library card renewal is due Friday.", "No need to reply before Monday.",
    "Nothing was added to your calendar.", "Nothing changes until you say go.",
    "When do you think you'll get to it?", "Paused for 2 h. Nothing will be sent or changed until then.",
    "The drill return is due today, no later than 6 pm.",
    "Nothing has changed since you set it.", "You only need to reply yes.", "This task has no due date yet.",
    "Zero-based budget review is due today.",
])
def test_unrelated_negatives_do_not_match(text):
    from ruby import findings
    assert not findings.absence_claim(text)


# ---------- Empty results: interrupt check-ins ----------

@pytest.mark.parametrize("text", ["Your library card renewal is due today; nothing else is.",
                                  "Your library card renewal is due today; nothing is overdue."])   # REVIEW P2b
def test_checkin_absence_claim_is_refused_while_a_source_failed(data_dir, text):
    setup(data_dir, rhythm_mode=None)
    r = Routed(interrupt=[decision("offer", "todoist:1", text)])
    tg = FakeTelegram()
    rec = run(et(*MON, 10, 0), {"todoist": [TASK]}, r, tg, failing=("bills",))
    assert tg.calls == []
    assert (rec["decision"], rec["reason"]) == ("failed", "validator:absence_unchecked")
    assert q(data_dir, "SELECT count(*) n FROM offers")[0]["n"] == 0


def test_checkin_without_absence_wording_still_sends_with_a_gap(data_dir):
    setup(data_dir, rhythm_mode=None)
    r = Routed(interrupt=[decision("offer", "todoist:1", "No rush: your library card renewal is due today.")])
    tg = FakeTelegram()
    rec = run(et(*MON, 10, 0), {"todoist": [TASK]}, r, tg, failing=("bills",))
    assert rec["reason"] == "sent" and len(tg.calls) == 1


def test_checkin_absence_claim_with_full_coverage_sends(data_dir):
    setup(data_dir, rhythm_mode=None)
    r = Routed(interrupt=[decision("offer", "todoist:1", "Your library card renewal is due today; nothing else is.")])
    tg = FakeTelegram()
    rec = run(et(*MON, 10, 0), {"todoist": [TASK]}, r, tg)
    assert rec["reason"] == "sent" and len(tg.calls) == 1


# ---------- Open faults: dated, from receipts, missed checks are not recovery ----------

def test_open_fault_dates_come_from_tick_receipts_and_missed_checks_are_not_recovery(data_dir):
    setup(data_dir)
    quiet = Routed()
    run(et(*FRI, 12, 0), {"todoist": [TASK]}, quiet, FakeTelegram())                         # verified OK
    run(et(*FRI, 12, 30), {"todoist": [TASK]}, quiet, FakeTelegram(), failing=("todoist",))  # first failure
    run(et(*FRI, 23, 30), {"todoist": [TASK]}, quiet, FakeTelegram())    # overnight: no check (not recovery)
    (data_dir / "HOLD").write_text("synthetic")
    run(et(2026, 11, 21, 10, 0), {"todoist": [TASK]}, quiet, FakeTelegram())                 # held: no check
    (data_dir / "HOLD").unlink()
    ticks = q(data_dir, "SELECT decision, coverage FROM ticks ORDER BY id")
    assert sum(t["coverage"] is not None for t in ticks) == 2 and len(ticks) >= 3   # only 2 real checks
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [])]), tg, failing=("todoist",))
    assert tg.texts()[-1].split("\n")[-1] == "Couldn't check: tasks (failing since Nov 20 12:30; last OK Nov 20 12:00)."


def test_verified_ok_in_the_brief_itself_closes_the_fault(data_dir):
    setup(data_dir)
    run(et(*FRI, 12, 30), {"todoist": [TASK]}, Routed(), FakeTelegram(), failing=("todoist",))
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [])]), tg)
    assert tg.texts() == ["[R1] Morning brief: clear day — nothing needs you today.\n" + ALL_OK]


def test_fault_line_is_one_line_and_capped():
    from ruby import findings
    now = et(*MON, 8, 0)
    g = findings.gaps([{"source": s, "ok": False} for s in ("bills", "mail", "reminders", "todoist", "weather")],
                      dropped=4)
    faults = findings.open_faults(None, g["failed"], now)
    line = findings.fault_line(g, faults, now)
    assert "\n" not in line and line.count("failing since") == 3 and "+2 more" in line
    assert line.endswith("4 more items (too many to review).")
    assert findings.fault_line(findings.gaps([{"source": "mail", "ok": True}]), [], now) is None


# ---------- Open faults: the model-outage record ----------

OFFLINE = {"decision": "skipped_offline", "reason": "connect", "judge_outcome": "offline"}
OK = {"decision": "model_silent", "reason": "model", "judge_outcome": "ok"}
T0 = et(*MON, 9, 0)


def _feed(conn, recs, start, step_min=30):
    at = start
    for r in recs:
        outage.observe(conn, dict(r), at)
        at += timedelta(minutes=step_min)
    return at


def test_degraded_outage_stays_open_across_a_gap_with_no_checks(data_dir):
    conn = store.open_store(data_dir)
    try:
        _feed(conn, [OFFLINE] * 4, T0)
        v = outage.view(conn, T0 + timedelta(hours=2))
        assert v["state"] == "degraded"
        since, episode = v["since"], conn.execute("SELECT episode FROM model_outage").fetchone()[0]
        later = T0 + timedelta(hours=20)                  # no checks overnight: not recovery
        v = outage.view(conn, later)
        assert v["state"] == "degraded" and v["since"] == since and v["last_ok_at"] is None
        outage.observe(conn, dict(OFFLINE), later)        # the next failure continues the same open fault
        assert conn.execute("SELECT episode FROM model_outage").fetchone()[0] == episode
        assert outage.view(conn, later)["since"] == since
        outage.observe(conn, dict(OK), later + timedelta(minutes=30))   # only a verified OK check recovers
        v = outage.view(conn, later + timedelta(minutes=30))
        assert v["state"] == "ok" and v["recovered_at"] is not None
    finally:
        conn.close()


def test_unverified_failing_blip_still_expires(data_dir):
    conn = store.open_store(data_dir)
    try:
        _feed(conn, [OFFLINE] * 2, T0)
        assert outage.view(conn, T0 + timedelta(hours=20))["state"] == "ok"
    finally:
        conn.close()
