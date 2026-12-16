"""S18 Max support — RED-first acceptance scenario (contract FR01–FR11).

The world (``max_world``): an invented, overloaded Monday on the real ``*/30 8-22`` tick grid with a silent local
model, a Todoist outage 10:25–11:55, WORK-lane records that carry ``project: "WORK"`` / an ``WORK Calendar`` event,
two earlier user promises (T4 "by 2pm" inside a busy call; T6 "by 5:45pm", off the 30-minute grid) and fake
calendar / hands executors that check and consume the user's exact grants. Only existing public entry points are
driven (``tick.run``, ``feedback.record_text_feedback``, ``controls.status``), so a failure here is a behaviour
failure, never an import error.

Pinned observable contract for the Max candidate (behavior-scout §2 / transport-scout §4):
- ``send_ledger.kind`` ``reset`` = the one consolidated reset/help message; ``checkin`` = an agreed / promised
  check-in or its single reminder. Both go through ``caps.global_claim`` like every other text.
- ``controls.status()["next_checkin"]`` = when the next promised check-in will actually go out (a cron tick), and
  ``controls.status()["support_budget"]`` = ``{saved, effective, expires_at, ...}``.
- Numbered reply options ``1`` / ``2`` / ``3`` on the reset; the reply ``1`` (threaded, from the authorized user)
  issues one exact grant per request.

Honest promise rule (30-minute scheduler): a text that promises a check-back at HH:MM is kept by the FIRST cron tick
at or after HH:MM. "at HH:MM" (or a bare time) must therefore be on the grid; "around / after / from HH:MM" is kept
when HH:MM <= sent < HH:MM + 30 min; "by HH:MM" when sent <= HH:MM.

Correction carried from the scouts: a failed Todoist collection cannot justify a FRESH backlog claim. A reset sent
while the source is failing must say explicitly that its evidence is from the last good collection ("as of HH:MM"),
otherwise it must wait for a successful source.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta

import pytest

from conftest import REPO
import max_world as mw
from max_world import (BUSY, CHAT, CRON_MINUTES, DEADLINES, ET, GLOBAL_CEILING, MAIN_REPLIES, PRIVATE_TOKENS,
                       REPLY_DELAY, STRANGER, T1, T2, T4, T6, TASKS, TODOIST_OUTAGE, WORK_EVENT_TITLE, WORK_TITLES, USER,
                       t)

# git blob id of ruby/validate.py at the pinned baseline e69a045 (`git rev-parse e69a045:ruby/validate.py`).
VALIDATE_BLOB_E69A045 = "5cb8e9be5bcf2466f724e33463072d8c86d31a0b"
# 2026-12-04: work_content_overlap removed by an explicit design decision; the only validator change since e69a045.
VALIDATE_BLOB_WORK_OVERLAP_OFF = "3e556402dfe8e241c171365ac7ca85f3c886fca8"
# R6 (recorded re-point): pointer_only_template no longer applies to WORK-lane items (validate.template_only); R6 r2
# (re-pointed again from b5c96170): + work_location (a WORK event's own place never leaves) and the docstring. R6 r3
# (re-pointed again from e0e66545): work_location over every WORK record's place on every text, model_view, work_tainted.
# R6 r4 (re-pointed again from b1564b76): labelled body places, the place denylist, F1/F4 matching, no-lane fact taint.
# R6 r5 (re-pointed again from 27c6be09): labelled value = rest of the line, no title / subject release,
# place pass health.
# R6 r6 (re-pointed again from b9e7e0b6): the head of each labelled value refused as a whole phrase.
# R6 r7 (re-pointed again from 146ce1ba): every leading prefix of a head refused; no time / date in a head.
# R6 r8 (re-pointed again from 33f6c4a9): the token window of each labelled value (review R7).
# Open-source rename (re-pointed again from 7f4fb3ba): lane-name substitution and comment/docstring cleanup only; the
# code is AST-identical to 7f4fb3ba after the rename.
VALIDATE_BLOB_RENAME = "fd8a50e3d44123f73199639f3586c727823672c2"
# Windows: exact snapshot cache and UTF-8 writes with legacy Windows read fallback.
# Only _places_doc, _denylist_parts and _write_places changed; matching policy stays pinned.
# Beta 6: model_view removes neutral task bookkeeping before existing WORK redaction.
# Outbound rules are unchanged from b92ec042d09a6d9f47a58077dc39a40227c669bd.
VALIDATE_BLOB_R6 = "8081d29f4808cadc754e1307dd1f4e1f128fb9a7"
SHAMING = re.compile(r"\b(distract\w*|forg[eo]t\w*|lazy|ignor\w*|procrastinat\w*|slack\w*|you (still )?(didn'?t|did "
                     r"not|haven'?t|never)|again\?|behind again|failed to)\b", re.I)
UNFINISHED_CLAIM = re.compile(r"\b(still (open|not done|unfinished|pending)|not (done|finished)|unfinished|overdue|"
                              r"behind|backlog|missed|slipped)\b", re.I)
OUTCOME_CLAIM = re.compile(r"\b(moved|rescheduled|updated|changed|completed|booked|(is|are|has been|have been) "
                           r"(now )?(set|done|moved))\b", re.I)
STALE_LABEL = re.compile(r"\b(as of|last (checked|synced|updated|seen))\b[^0-9]{0,12}(\d{1,2})[:.](\d{2})", re.I)
PROMISE = re.compile(r"\bcheck(?:ing)?[ -]?(?:back|in)\b[^0-9\n]{0,24}?(?:\b(at|around|after|from|by)\s+)?"
                     r"(\d{1,2})[:.](\d{2})\s*(am|pm)?", re.I)


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = mw.make_env(tmp_path / "w")
    for k in e["unset"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in e["env"].items():
        monkeypatch.setenv(k, v)
    return e


def run(env, **kw) -> mw.Run:
    return mw.Run(env, **kw).run()


def at(m) -> datetime:
    return datetime.fromisoformat(m["at"])


def busy(now: datetime) -> bool:
    return any(s <= now < e for s, e in BUSY)


def outage(now: datetime) -> bool:
    return TODOIST_OUTAGE[0] <= now < TODOIST_OUTAGE[1]


def first_tick_at_or_after(when: datetime) -> datetime:
    return next(x for x in mw.tick_times((when.astimezone(ET).day,)) if x >= when)


def about(r: mw.Run, ref: str, kinds=None) -> list:
    title = TASKS[ref]["title"]
    return [m for m in r.messages() if title in m["text"] and (kinds is None or m["kind"] in kinds)]


def the_reset(r: mw.Run) -> dict:
    resets = r.messages("reset")
    assert resets, ("no consolidated reset/help message was sent all day (send_ledger kind 'reset') although the "
                    f"day is overloaded; kinds sent: {sorted({m['kind'] for m in r.messages()})}, "
                    f"texts: {[m['text'][:80] for m in r.messages()]}")
    return resets[0]


def reply_entry(r: mw.Run, target: str, text: str, sender=USER) -> dict:
    got = [x for x in r.reply_log if x["target"] == target and x["text"] == text and x["sender"] == sender]
    assert got, f"the user's reply {text!r} to {target!r} never happened: its target message was never sent"
    return got[-1]


def _promise_time(m, msg_at: datetime) -> tuple[str | None, datetime]:
    qual, hh, mm, ampm = m.group(1), int(m.group(2)), int(m.group(3)), (m.group(4) or "").lower()
    if ampm == "pm" and hh < 12:
        hh += 12
    when = msg_at.astimezone(ET).replace(hour=hh % 24, minute=mm, second=0, microsecond=0)
    if when <= msg_at:
        when += timedelta(days=1)
    return (qual or "at").lower(), when


def promise_violations(r: mw.Run) -> list:
    """Every check-back promise in a sent text (reply confirmations included) must be kept by SOME later 'checkin'
    send under the honest rule; promises past the run's last tick are out of scope."""
    out = []
    checkins = [at(m) for m in r.messages("checkin")]
    end = mw.tick_times(r.days)[-1]
    step = timedelta(minutes=CRON_MINUTES)
    for m in r.messages():
        for p in PROMISE.finditer(m["text"]):
            qual, when = _promise_time(p, at(m))
            if when > end:
                continue
            later = [c for c in checkins if c > at(m)]
            keeps = {"at": lambda c: c == when, "by": lambda c: c <= when}.get(qual, lambda c: when <= c < when + step)
            if not any(keeps(c) for c in later):
                out.append(f"{m['text'][:60]!r} promised '{qual} {when:%H:%M}'; check-ins after it: "
                           f"{[f'{c:%H:%M}' for c in later]} (cron ticks every {CRON_MINUTES} min)")
    return out


# ---- harness control (passes on the baseline too: the fakes, grants and read-back work with real code) --------

def test_harness_control_plan_go_grant_executor_read_back(env):
    """Without the WORK ``project`` / ``WORK Calendar`` fields (validator probe case C) the baseline Day Driver sends
    the plan; ``go`` issues exact grants that the fake calendar executor validates, consumes once and applies. So a
    RED failure below is Ruby's behaviour, not this harness."""
    r = run(env, work_project_fields=False)
    plan = r.messages("plan")
    assert plan and at(plan[0]) == t(8, 0)
    rep = reply_entry(r, "plan", "go")
    grants = [g for g in r.grants() if g["message_id"] == rep["user_message_id"]]
    creates = [e for e in r.cal_exec.journal if e["action"] == "calendar.block.create"]
    assert grants and len(creates) == len(grants) and all(e["granted"] for e in creates)
    assert {b["ref"] for b in r.world.ruby_blocks.values()} == {b["ref"] for b in r.blocks()}
    reset_choice = {g["request_id"] for g in r.grants() if g["message_id"] == reply_entry(r, "reset", "1")[
        "user_message_id"]} if r.messages("reset") else set()
    assert all(not e["granted"] for e in r.cal_exec.journal
               if e["action"] != "calendar.block.create" and e["request_id"] not in reset_choice)


# ---- FR02: protected rendering through the UNCHANGED validator --------------------------------------------------

def test_validator_is_the_pinned_blob():
    raw = (REPO / "ruby" / "validate.py").read_bytes()
    assert hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest() == VALIDATE_BLOB_R6


def test_plan_with_protected_records_is_sent_pointer_only(env):
    r = run(env)
    refused = [e for e in r.day_events() if e["ping_kind"] == "plan_offer" and e["reason"] == "validator"]
    plans = r.messages("plan")
    assert not refused and plans, (f"the day plan never reached the user: {len(refused)} plan sends refused by the "
                                   "validator (work_content_overlap from a WORK project / 'WORK Calendar' record)")
    assert at(plans[0]) == t(8, 0)
    for title in WORK_TITLES + (WORK_EVENT_TITLE,):
        assert title not in plans[0]["text"]


# ---- FR03 + scout correction: unknown is not unfinished; failed collection is not fresh evidence --------------

def test_reset_never_rests_on_a_failed_collection(env):
    r = run(env)
    reset = the_reset(r)
    if outage(at(reset)):
        m = STALE_LABEL.search(reset["text"])
        assert m, f"reset sent during the Todoist outage without an explicit 'as of HH:MM' label: {reset['text']!r}"
        label = at(reset).replace(hour=int(m.group(3)), minute=int(m.group(4)))
        assert label < TODOIST_OUTAGE[0], f"stale label {label:%H:%M} is not a time the source last succeeded"


def test_completion_unknown_during_outage_is_not_backlog(env):
    r = run(env)
    the_reset(r)                       # positive control: the day does get backlog help
    for m in r.messages():
        if outage(at(m)) and TASKS[T1]["title"] in m["text"]:
            assert not UNFINISHED_CLAIM.search(m["text"]), f"unfinished claim from a failed source: {m['text']!r}"
    for m in r.messages("reset"):
        assert TASKS[T1]["title"] not in m["text"], "T1 (completed at 11:30) offered as backlog"
    t1 = [b for b in r.blocks() if b["ref"] == T1]
    assert t1 and all(b["state"] == "done" for b in t1)


# ---- FR04 / FR05: one consolidated, actionable reset ------------------------------------------------------------

def test_one_consolidated_reset_with_exact_numbered_options(env):
    r = run(env)
    reset = the_reset(r)
    assert len(r.messages("reset")) == 1, [m["text"][:60] for m in r.messages("reset")]
    sent = at(reset)
    assert sent <= t(12, 0), f"overload help came only at {sent:%H:%M}"
    assert not busy(sent), f"reset interrupted a busy calendar event at {sent:%H:%M}"
    for n in (1, 2, 3):
        assert re.search(rf"(?:^|[\s(\[]){n}(?:[).:\]]|\s*[=—–-])", reset["text"]), (n, reset["text"])
    for title in WORK_TITLES + (WORK_EVENT_TITLE,):
        assert title not in reset["text"]
    for ref, spec in TASKS.items():
        assert reset["text"].count(spec["title"]) <= 1, f"{ref} listed twice (calendar block + Todoist task)"
    assert not SHAMING.search(reset["text"]), reset["text"]


# ---- FR06: exact choice -> exact grants -> fake executors -> read-back; deadlines; dedupe -----------------------

def _choice_requests(r: mw.Run, user_msg: str) -> tuple[list, list]:
    grants = [g for g in r.grants() if g["message_id"] == user_msg]
    rids = {g["request_id"] for g in grants}
    journal = [e for e in r.cal_exec.journal + r.hands_exec.journal if e["request_id"] in rids]
    return grants, journal


def test_choice_one_issues_exact_grants_and_executors_read_back(env):
    r = run(env)
    the_reset(r)
    rep = reply_entry(r, "reset", "1")
    assert rep["result"] is not None, "reply 1 to the reset was not handled"
    grants, journal = _choice_requests(r, rep["user_message_id"])
    assert grants, "reply 1 issued no grant"
    assert {(g["chat_id"], g["user_id"]) for g in grants} == {(CHAT, USER)}
    assert len(journal) == len(grants) and all(e["granted"] and e["status"] == "executed" for e in journal), journal
    applied = [a for e in journal for a in e["applied"]]
    assert applied, "nothing changed in the world (no read-back)"
    moved = {a["ref"] for e in journal if e["action"] == "calendar.block.move" for a in e["applied"]}
    dated = {a["ref"] for e in journal if e["action"] == "todoist.reschedule" for a in e["applied"]}
    assert not moved & dated, f"same task moved on the calendar AND re-dated in Todoist: {moved & dated}"
    for a in applied:
        if a.get("ref") in DEADLINES:
            day = (a.get("after") or a.get("end") or "")[:10]
            assert day <= DEADLINES[a["ref"]], f"{a['ref']} pushed past its deadline: {a}"
    for ref, rec in r.world.tasks.items():
        if ref in DEADLINES:
            assert rec["due"][:10] <= DEADLINES[ref]
    first_exec = min(datetime.fromisoformat(e["at"]) for e in journal)
    for m in r.messages():
        if datetime.fromisoformat(rep["at"]) <= at(m) < first_exec:
            assert not OUTCOME_CLAIM.search(m["text"]), f"claimed an outcome before the executor ran: {m['text']!r}"


# ---- FR07: agreed follow-through, model silent, honest next-tick bound ------------------------------------------

def test_choice_promises_a_check_back_that_is_kept(env):
    r = run(env)
    reset = the_reset(r)
    rep = reply_entry(r, "reset", "1")
    after = [m for m in r.messages() if at(m) >= at(reset)]
    promises = [m for m in after if PROMISE.search(m["text"])]
    assert promises, "the reset / its confirmation promises no check-back"
    assert [m for m in r.messages("checkin") if at(m) > datetime.fromisoformat(rep["at"])], (
        "no check-in was sent after the agreed choice")
    assert promise_violations(r) == []


def test_due_checkin_is_sent_while_the_model_is_silent_after_the_busy_call(env):
    r = run(env)
    assert set(r.model.names) <= {"ruby_judgment", "ruby_dayplan"}
    t4 = about(r, T4, kinds=("checkin",))
    assert t4, ("T4's agreed 14:00 check-in was never sent: the model stayed silent and no deterministic check-in "
                f"exists (commitments: {r.commitments_rows()})")
    assert at(t4[0]) == t(15, 0), f"due 14:00 inside the 13:00-15:00 call; first free tick is 15:00, got {t4[0]['at']}"
    assert not any(busy(at(m)) for m in r.messages("checkin"))


def test_off_grid_promise_is_kept_on_the_next_tick_and_shown_truthfully(env):
    r = run(env, replies=MAIN_REPLIES[:1], status_at=(t(17, 0),))   # reset left unanswered: T6 is the next promise
    t6 = about(r, T6, kinds=("checkin",))
    assert t6, "T6's agreed 17:45 check-in was never sent"
    assert at(t6[0]) == first_tick_at_or_after(t(17, 45)) == t(18, 0)
    st = r.statuses[t(17, 0).isoformat()]
    assert st.get("next_checkin") == t(18, 0).isoformat(timespec="seconds"), (
        f"controls status shows next_check={st.get('next_check')} (a slot), not the actual next promised check-in")
    assert promise_violations(r) == []


@pytest.mark.parametrize("branch", ["done", "6:30pm", "blocked", "no_reply"])
def test_checkin_reply_branches(env, branch):
    # only the plan is answered (not the reset), so the sole follow-ups are the two seeded promises (T4, T6)
    replies = MAIN_REPLIES[:1] + (() if branch == "no_reply" else ((REPLY_DELAY, f"checkin@{T6}", branch, USER,
                                                                     CHAT),))
    r = run(env, replies=replies)
    first = about(r, T6, kinds=("checkin",))
    assert first, "T6's agreed 17:45 check-in was never sent"
    c0 = at(first[0])
    support_after = [m for m in r.messages() if at(m) > c0 and m["kind"] in mw.SUPPORT_KINDS]
    for m in r.messages():
        assert not SHAMING.search(m["text"]), m["text"]
    row = [c for c in r.commitments_rows() if c["item_ref"] == T6][-1]
    replied = [x for x in r.reply_log if x["target"] == f"checkin@{T6}"]
    r_at = datetime.fromisoformat(replied[0]["at"]) if replied else c0
    later = [m for m in about(r, T6, kinds=("checkin",)) if at(m) > c0]
    if branch == "done":
        assert later == [] and [m for m in support_after if at(m) > r_at and TASKS[T6]["title"] in m["text"]] == [], \
            "nothing more about T6 after 'done'"
    elif branch == "6:30pm":
        assert later and at(later[0]) == t(18, 30), "one rescheduled check-in, on the first tick at/after 18:30"
        assert len(later) <= 2, "rescheduled once (plus at most its one reminder)"
    elif branch == "blocked":
        asks = [m for m in r.messages() if at(m) >= r_at and m["kind"] in mw.CONVERSATION_KINDS + ("reply_confirm",)]
        assert len(asks) == 1 and "?" in asks[0]["text"], (
            "exactly one fixed clarification ask after 'blocked'", [m["text"] for m in asks])
    else:
        assert len(later) == 1, "exactly one bounded reminder when the check-in goes unanswered"
        assert at(later[0]) - c0 >= timedelta(minutes=60)
        assert row["state"] not in ("done", "kept"), "silence is not completion"


def test_quiet_hours_hold_a_due_checkin_until_morning(env):
    ref, said = mw.QUIET_COMMITMENT
    r = run(env, days=(23, 24), commitments={ref: said})
    sent = about(r, ref, kinds=("checkin",))
    assert not [m for m in sent if t(22, 30) <= at(m) < t(8, 0, day=24)]
    assert sent and t(8, 0, day=24) <= at(sent[0]) <= t(10, 30, day=24), (
        "a check-in due at quiet start 22:30 must wait for 08:00 and go out within its 12 h TTL",
        [m["at"] for m in sent])


# ---- negatives: HOLD, wrong owner, replay -----------------------------------------------------------------------

def test_hold_suppresses_due_checkins_and_resets(env, tmp_path, monkeypatch):
    control = run(env)
    assert about(control, T4, kinds=("checkin",)), "positive control: T4's check-in goes out without HOLD"
    e2 = mw.make_env(tmp_path / "held")
    for k, v in e2["env"].items():
        monkeypatch.setenv(k, v)
    held = run(e2, hold_at=t(11, 50))
    late = [m for m in held.messages() if at(m) >= t(11, 50)]
    assert late == [] and [g for g in held.grants() if g["issued_at"] >= mw.store.iso(t(11, 50))] == []


def test_wrong_sender_foreign_message_and_replay_get_no_grant(env):
    d = REPLY_DELAY
    replies = (MAIN_REPLIES[0],
               (d - timedelta(minutes=3), "reset", "1", STRANGER, CHAT),
               (d - timedelta(minutes=2), "reset", "1", USER, CHAT, "88888"),   # another assistant's message
               (d, "reset", "1", USER, CHAT),
               (d + timedelta(minutes=2), "reset", "1", USER, CHAT))            # replay
    r = run(env, replies=replies)
    the_reset(r)
    real = [x for x in r.reply_log if x["target"] == "reset" and x["sender"] == USER and x["target_message_id"] != "88888"]
    assert len(real) == 2
    by_msg = {}
    for g in r.grants():
        by_msg.setdefault(g["message_id"], []).append(g)
    assert by_msg.get(real[0]["user_message_id"]), "the authorized threaded reply 1 issued no grant"
    assert not by_msg.get(real[1]["user_message_id"]), "a replayed 1 issued new grants"
    for x in r.reply_log:
        if x["sender"] == STRANGER or x["target_message_id"] == "88888":
            assert not by_msg.get(x["user_message_id"]), x


# ---- guards over the whole day (privacy, ceilings) and FR08/FR09 status ----------------------------------------

def test_no_protected_text_leaves_anywhere(env):
    r = run(env, status_at=(t(12, 10), t(17, 0)))
    blob = "\n".join(m["text"] for m in r.messages()) + r.queue_files_text() + json.dumps(r.statuses)
    for title in WORK_TITLES + (WORK_EVENT_TITLE,):
        assert title not in blob
    texts = " ".join(m["text"] for m in r.messages()).lower()
    assert not [tok for tok in PRIVATE_TOKENS if re.search(rf"\b{tok}\b", texts)]


def test_global_ceiling_is_never_exceeded(env):
    r = run(env)
    rows = [x for x in r.ledger() if x["counted"]]
    assert len(rows) <= GLOBAL_CEILING["weekday"]
    times = [datetime.fromisoformat(x["at"]) for x in rows]
    for a in times:
        assert sum(1 for b in times if a - timedelta(hours=1) < b <= a) <= GLOBAL_CEILING["per_hour"]


def test_status_shows_support_budget_truthfully(env):
    r = run(env, status_at=(t(12, 10),))
    st = r.statuses[t(12, 10).isoformat()]
    sb = st.get("support_budget")
    assert isinstance(sb, dict) and {"saved", "effective", "expires_at"} <= set(sb), (
        f"controls status has no support_budget (saved / effective / expires_at); keys: {sorted(st)}")
    assert st["permissions"]["actions"]["levels"] == {"todoist.reschedule": "practice",
                                                      "todoist.set_priority": "practice"}
    assert st["counters"]["day_cap"] <= GLOBAL_CEILING["weekday"] and st["counters"]["hour_cap"] <= \
        GLOBAL_CEILING["per_hour"]
