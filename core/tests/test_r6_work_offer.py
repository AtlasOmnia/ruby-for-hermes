"""R6 C -- WORK-lane items are no longer held to the fixed pointer template (``pointer_only_template``).

Owner, 2026-12-04: work (WORK) details may appear in Ruby's messages; R6 approval: WORK items may be nudged in normal
wording like other items (every other validator rule still applies), and when the model's wording fails the
validator the tick falls back to the deterministic safe ladder (``saferender.offer_ladder``: the record's own title +
due, then the fixed pointer template) instead of dropping the nudge. ``local_only`` items and ``pointer_only`` items
outside the WORK lane keep the template; questions about WORK items stay refused. Invented data only; shadow mode, so
nothing is sent anywhere."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et  # noqa: F401
from imsg_helpers import NOT_STARTED, FakeImsg, write_binding
from judge_helpers import MODEL, cal, collectors, decision, mail, make_router, ready_script, task
from send_helpers import Boom, FakeTelegram, write_env
from ruby import paths, prompt, rhythm, saferender, sender, tick, validate
from ruby.collectors import base
from ruby.dayplan import driver as dp_driver
from test_tick_judge import T0, rows, run, setup  # noqa: F401  (setup = fixture)

WORK_CAL = cal("U", "2026-11-23T09:45:00-05:00", lane="work", title="Corrective action review Lakeside")
WORK_TASK = task(7, "2026-11-23", lane="work", title="Submit the staffing grid")
WORK_MAIL = mail(11, "Fall incident report for Lakeside wing", lane="work", body="Room 214 incident before the huddle.")
LOCAL = base.record("work", "session_scan", "scan:abc", "2026-11-23T14:00:00+00:00", kind="deadline",
                    text="Wants the audit binder finished before Thursday", due="2026-11-26", local_only=True)
PERSONAL = task(1, "2026-11-23", title="Renew library card")


def check(text, item, kind="offer"):
    return validate.validate(text, kind=kind, item=item, records=[WORK_CAL, WORK_TASK, WORK_MAIL, LOCAL, PERSONAL],
                             lane_label="WORK")


# ---------------------------------------------------------------- validator

@pytest.mark.parametrize("item,text", [
    (WORK_CAL, "Corrective action review at Lakeside at 9:45 today."),
    (WORK_TASK, "The staffing grid is due today."),
    (WORK_MAIL, "The Lakeside fall incident report needs your reply."),
])
def test_work_items_may_be_worded_like_any_item(item, text):
    assert check(text, item) == validate.Verdict(True)


@pytest.mark.parametrize("text,rule", [
    ("Staffing grid: token ghp_" + "a1B2c3D4e5" * 4, "secret"),
    ("Drop the staffing grid at 4417 Juniper Crest Ave.", "street_address"),
    ("I submitted the staffing grid for you.", "completed_action_claim"),
])
def test_work_items_still_meet_every_other_rule(text, rule):
    assert check(text, WORK_TASK) == validate.Verdict(False, rule)


def test_questions_about_work_items_stay_refused():
    assert check("Want to do the staffing grid now?", WORK_TASK, kind="question").rule == "pointer_only_question"


def test_local_only_and_non_work_pointer_only_keep_the_template():
    assert check("Finish the audit binder before Thursday.", LOCAL).rule == "pointer_only_template"
    assert check("A WORK item needs you soon — check WORK tasks.", LOCAL).ok
    flagged = dict(PERSONAL, pointer_only=True, ref="todoist:77")
    assert check("Your library card renewal is due today.", flagged).rule == "pointer_only_template"
    assert validate.template_only(LOCAL) and validate.template_only(flagged)
    assert not validate.template_only(WORK_MAIL) and not validate.template_only(WORK_CAL)


def test_rule_set_unchanged():
    # R6 r2 recorded pin edit: + work_location (a WORK event's own place never leaves; it never did before R6)
    assert set(validate.RULES) == {"secret", "pointer_only_template", "pointer_only_question", "work_location",
                                   "employee_name", "street_address", "completed_action_claim"}


# ---------------------------------------------------------------- deterministic ladder

def test_offer_ladder_uses_only_title_and_due():
    # R6 r2 recorded pin edit: [:2] / [:1] -- fixed pointer variants follow (finding 8; test_r2_offer_ladder_...)
    lad = saferender.offer_ladder(WORK_CAL, "WORK", T0)
    assert lad[:2] == [("title_due", "Corrective action review Lakeside — today at 9:45 AM."),
                       ("pointer", "A WORK item needs you at 9:45 AM — check WORK calendar.")]
    lad = saferender.offer_ladder(WORK_TASK, "WORK", T0)
    assert lad[:2] == [("title_due", "Submit the staffing grid — due today."),
                       ("pointer", "A WORK item needs you today — check WORK tasks.")]
    lad = saferender.offer_ladder(WORK_MAIL, "WORK", T0)          # mail has no title: the pointer only
    assert lad[:1] == [("pointer", "A WORK item needs you soon — check WORK mail.")]
    assert all(s == "pointer_alt" for s, _ in lad[1:])
    for item in (WORK_CAL, WORK_TASK, WORK_MAIL):
        for _, text in saferender.offer_ladder(item, "WORK", T0):
            assert "214" not in text and "incident" not in text.lower()     # never body / subject content
    assert validate.pointer_re("WORK").match(saferender.offer_ladder(WORK_CAL, "WORK", T0)[-1][1])


@pytest.mark.parametrize("due,phrase,pp", [("2026-11-22", "overdue", "today"), ("2026-11-24", "due tomorrow", "tomorrow"),
                                           ("2026-11-27", "due Fri Nov 27", "soon")])
def test_offer_ladder_due_phrases(due, phrase, pp):
    lad = saferender.offer_ladder(task(8, due, lane="work", title="Staff memo"), "WORK", T0)
    assert lad[0][1] == f"Staff memo — {phrase}." and lad[1][1] == f"A WORK item needs you {pp} — check WORK tasks."
    assert all(validate.pointer_re("WORK").match(t) for s, t in lad if s == "pointer")


# ---------------------------------------------------------------- tick (shadow: prepared, never sent)

def _offer(data):
    return rows(data, "SELECT lane, text, item_ref FROM offers")


def test_tick_plain_work_wording_is_prepared_as_written(setup):
    data = setup()
    rec, _ = run(T0, {"calendar": [WORK_CAL]}, ready_script(decision("offer", "cal:U", "Lakeside review at 9:45.",
                                                                    lane="work")))
    assert rec["decision"] == "offer" and "render_step" not in rec
    assert _offer(data)[0]["text"] == "Lakeside review at 9:45."


def test_tick_failing_work_wording_falls_back_to_title_and_due(setup):
    data = setup()
    rec, _ = run(T0, {"calendar": [WORK_CAL]}, ready_script(decision("offer", "cal:U", "I booked the Lakeside review.",
                                                                    lane="work")))
    assert rec["decision"] == "offer" and rec.get("validator_rule") is None
    assert (rec["render_step"], rec["render_from_rule"]) == ("title_due", "completed_action_claim")
    assert _offer(data)[0]["text"] == "Corrective action review Lakeside — today at 9:45 AM."


def test_tick_falls_back_to_the_pointer_when_the_title_fails_too(setup):
    data = setup()
    bad = task(9, "2026-11-23", lane="work", title="Drop forms at 4417 Juniper Crest Ave")
    rec, _ = run(T0, {"todoist": [bad]}, ready_script(decision("offer", "todoist:9", "Drop forms at 4417 Juniper Crest Ave.",
                                                               lane="work")))
    assert (rec["decision"], rec["render_step"], rec["render_from_rule"]) == ("offer", "pointer", "street_address")
    assert _offer(data)[0]["text"] == "A WORK item needs you today — check WORK tasks."


def test_tick_personal_failure_still_fails(setup):
    setup()
    rec, _ = run(T0, {"todoist": [PERSONAL]}, ready_script(decision("offer", "todoist:1", "I booked a renewal slot.")))
    assert (rec["decision"], rec["validator_rule"]) == ("failed", "completed_action_claim")
    assert "render_step" not in rec


def test_tick_work_question_still_refused(setup):
    data = setup()
    rec, _ = run(T0, {"todoist": [WORK_TASK]}, ready_script(decision("question", "todoist:7", "Staffing grid now?",
                                                                    lane="work")))
    assert (rec["decision"], rec["validator_rule"]) == ("failed", "pointer_only_question")
    assert _offer(data) == []


# ================================================================ R6 r2 (owner decisions 2026-12-05, R6 review)
# The owner confirmed the full reach: every WORK-lane record may be worded plainly,
# content and names included -- WORK mail subject + body, WORK notes, records WORK only because their source is unmapped.
# Explicit pins for that reach, the one new rule (a WORK event's own location never leaves), the prompts, the fallback
# variants (finding 8) and a fallback really sent (iMessage only: owner decision 3).

WORK_MAIL_BODY = mail(12, "Fall incident report", lane="work",
                     body="Marisol Quintero in room 214 fell before the huddle; Dr. Okafor wants the form by 3 PM.")
WORK_NOTE = base.record("work", "notes_obsidian", "note:obsidian:abc123", "2026-11-23T14:00:00+00:00",
                       title="Zebulon case", title_hash="t1", body="Resident Zebulon fall incident follow-up",
                       pointer_only=True, untrusted_content=True)
UNMAPPED = cal("X", "2026-11-23T11:00:00-05:00", lane="work", title="Book club with Marisol")   # unmapped default lane
WORK_CAL_AT = cal("L", "2026-11-23T09:45:00-05:00", lane="work", title="Corrective action review",
                 location="Lakeside wing Room 214")


@pytest.mark.parametrize("item,text", [
    (WORK_MAIL_BODY, "Marisol Quintero in room 214 fell before the huddle; Dr. Okafor wants the form by 3 PM."),
    (WORK_MAIL_BODY, "The fall incident report needs your reply today."),
    (WORK_NOTE, "Zebulon fall incident follow-up is still open."),
    (UNMAPPED, "Book club with Marisol at 11 AM."),
])
def test_r2_mail_body_notes_and_unmapped_text_pass_by_owner_decision(item, text):
    assert check(text, item) == validate.Verdict(True)


@pytest.mark.parametrize("text", ["Corrective action review in the Lakeside wing at 9:45.",
                                  "Corrective action review, Room 214, at 9:45."])
def test_r2_a_work_event_location_never_leaves(text):
    v = validate.validate(text, kind="offer", item=WORK_CAL_AT, records=[WORK_CAL_AT], lane_label="WORK")
    assert v == validate.Verdict(False, "work_location")
    assert validate.validate("Corrective action review at 9:45 AM.", kind="offer", item=WORK_CAL_AT,
                             records=[WORK_CAL_AT], lane_label="WORK").ok
    personal = dict(WORK_CAL_AT, lane="personal", ref="cal:P")        # unchanged for other lanes
    assert validate.validate(text, kind="offer", item=personal, records=[personal], lane_label="WORK").ok


@pytest.mark.parametrize("rules", [prompt.RULES, rhythm.RULES, dp_driver.RULES], ids=["tick", "rhythm", "dayplan"])
def test_r2_prompts_no_longer_say_work_is_pointer_only(rules):
    flat = " ".join(rules.split())
    assert 'Records in lane "work", or marked pointer_only or local_only' not in flat
    assert 'Records in lane "work" (work tasks, events, mail, notes) may be named in normal words like any other ' \
           'record, but never the location of a "work" calendar event.' in flat
    assert 'Records marked local_only, or marked pointer_only outside lane "work"' in flat


def test_r2_tick_prompt_still_refuses_questions_about_work():
    assert 'Never ask a question about records in lane "work" or marked local_only or pointer_only.' in \
        " ".join(prompt.RULES.split())


def test_r2_offer_ladder_pointer_variants_differ():
    lad = saferender.offer_ladder(WORK_TASK, "WORK", T0)
    assert [t for _, t in lad[1:]] == ["A WORK item needs you today — check WORK tasks.",
                                       "A WORK item needs attention today — check WORK tasks.",
                                       "A WORK item needs you soon — check WORK tasks.",
                                       "A WORK item needs attention soon — check WORK tasks."]
    assert [s for s, _ in lad] == ["title_due", "pointer", "pointer_alt", "pointer_alt", "pointer_alt"]
    assert all(validate.pointer_re("WORK").match(t) for _, t in lad[1:])


def test_r2_tick_event_location_falls_back_to_title_and_time(setup):
    data = setup()
    rec, _ = run(T0, {"calendar": [WORK_CAL_AT]}, ready_script(decision("offer", "cal:L", "Review in Room 214 at 9:45.",
                                                                       lane="work")))
    assert (rec["decision"], rec["render_step"], rec["render_from_rule"]) == ("offer", "title_due", "work_location")
    assert _offer(data)[0]["text"] == "Corrective action review — today at 9:45 AM."


def test_r2_tick_skips_honestly_when_every_safe_wording_already_went_out(setup, monkeypatch):
    data = setup()
    monkeypatch.setattr(sender, "delivered_today", lambda conn, body, now: True)
    rec, _ = run(T0, {"todoist": [WORK_TASK]}, ready_script(decision("offer", "todoist:7", "I submitted the grid.",
                                                                    lane="work")))
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "fallback_duplicate", "dropped")
    assert rec["render_from_rule"] == "completed_action_claim" and _offer(data) == []


# ---------------------------------------------------------------- pilot: really sent (iMessage, owner decision 3)

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}


@pytest.fixture
def pilot(data_dir, tmp_path, monkeypatch):
    (data_dir / "collectors.json").write_text(json.dumps(CCFG))
    (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.set_mode(data_dir, "pilot", by="test", now=T0 - timedelta(days=30))
    write_env(data_dir.parent)
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    write_binding(data_dir.parent, fake, fallback="telegram")
    return fake


def prun(now, recs, docs, telegram):
    r, _t, c = make_router(ready_script(*docs))
    return tick.run(now=now, collectors=collectors(recs), judge_router=r, clock=c.monotonic, transport=telegram)


def _body(t):
    return t.split("\n")[0].split("] ", 1)[1]


def test_r2_pilot_fallback_is_actually_sent_over_imessage(pilot):
    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    rec = prun(T0, {"todoist": [WORK_TASK]}, [decision("offer", "todoist:7", "I submitted the grid.", lane="work")], tg)
    assert (rec["decision"], rec["reason"], rec["render_step"]) == ("offer", "sent", "title_due")
    assert [_body(t) for t in pilot.texts()] == ["Submit the staffing grid — due today."] and tg.calls == []


def test_r2_pilot_two_pointer_fallbacks_on_one_day_do_not_collide(pilot):
    """Finding 8: two WORK tasks whose titles fail too (a street address) both fall back to the pointer on one day; the
    second gets the next fixed variant instead of the sender's ``duplicate`` refusal."""
    pilot.set({"send": {"ok": "G1"}})
    a = task(21, "2026-11-23", lane="work", title="Drop forms at 4417 Juniper Crest Ave")
    b = task(22, "2026-11-23", lane="work", title="Bring keys to 12 Harbor View Rd")
    tg = Boom()
    r1 = prun(T0, {"todoist": [a]}, [decision("offer", "todoist:21", "Drop forms at 4417 Juniper Crest Ave.",
                                              lane="work")], tg)
    pilot.set({"send": {"ok": "G2"}})                      # the fake imsg is one process per send
    r2 = prun(T0 + timedelta(minutes=60), {"todoist": [a, b]},      # F9: an hour apart (was 45 minutes)
              [decision("offer", "todoist:22", "Bring keys to 12 Harbor View Rd.", lane="work")], tg)
    assert (r1["reason"], r1["render_step"], r2["reason"], r2["render_step"]) == ("sent", "pointer", "sent",
                                                                                  "pointer_alt")
    assert [_body(t) for t in pilot.texts()] == ["A WORK item needs you today — check WORK tasks.",
                                                 "A WORK item needs attention today — check WORK tasks."]


@pytest.mark.parametrize("proposed", [True, False])
def test_work_fallback_skips_unverifiable_date_before_send(pilot, data_dir, proposed):
    from test_proposed_action import pa

    pilot.set({"send": {"ok": "G1"}})
    tg = Boom()
    doc = decision("offer", "todoist:7", "I submitted the grid.", lane="work")
    if proposed:
        doc["proposed_action"] = pa(tasks=[{"ref": "todoist:7", "due_date": "2026-11-30"}], reason_ref="todoist:7")
    rec = prun(T0, {"todoist": [dict(WORK_TASK, due="2026-11-27")]}, [doc], tg)
    assert not paths.hold_path(data_dir).exists()
    assert (rec["reason"], rec["render_step"]) == ("sent", "pointer")
    assert [_body(t) for t in pilot.texts()] == ["A WORK item needs you soon — check WORK tasks."]
    assert not tg.calls and not rows(data_dir, "SELECT * FROM proposals")
    if proposed:
        assert rec["action_outcome"] == "rejected:validator:completed_action_claim"
