"""Output validator (spec §4/§6, ruby/validate.py): per-lane output policy enforced in code on every offer/question."""
from __future__ import annotations

import pytest

from judge_helpers import cal, mail, task
from ruby import validate
from ruby.collectors import base

FETCHED = "2026-11-23T14:00:00+00:00"
WORK_MAIL = mail(11, "Fall incident report for Lakeside wing", lane="work",
                body="Please complete the incident review for resident in room 214 before the 3 PM huddle.")
WORK_CAL = cal("U1", "2026-11-23T15:00:00-05:00", lane="work", title="Quarterly compliance walkthrough")
PERSONAL = task(1, "2026-11-23", title="Renew library card")
SCAN_LOCAL = base.record("work", "session_scan", "scan:abc", FETCHED, kind="deadline",
                         text="Wants the audit binder finished before Thursday", due="2026-11-26", local_only=True)
SHIFT = cal("S1", "2026-11-23T08:00:00-05:00", lane="business", title="Shift: Marisol Quintero - Riverside office",
            location="Riverside", calendar="Shift Schedules")
STAFF = base.record("business", "todoist", "todoist:9", FETCHED, title="Approve timesheet", due="2026-11-23",
                    due_has_time=False, overdue=False, employees=["Dmitri Valk"])
BUSINESS_JOB = task(5, "2026-11-23", lane="business", title="Send quote to new office client")
ADDR = cal("P2", "2026-11-23T16:00:00-05:00", title="Pick up order", location="4417 Juniper Crest Ave, Springfield")
RECORDS = [WORK_MAIL, WORK_CAL, PERSONAL, SCAN_LOCAL, SHIFT, STAFF, BUSINESS_JOB, ADDR]


def check(text, item, kind="offer", **kw):
    return validate.validate(text, kind=kind, item=item, records=RECORDS, **kw)


# ---------- WORK / local_only: pointer only ----------

@pytest.mark.parametrize("text", ["A WORK item needs you before 3 PM — check WORK mail.",
                                  "A WORK item needs you before 2:30 pm - check WORK calendar",
                                  "A WORK item needs you today — check WORK mail/calendar."])
def test_pointer_template_allowed(text):
    v = check(text, WORK_MAIL)
    assert v.ok and v.rule is None


def test_work_free_text_now_passes():
    # R6 recorded pin edit (was test_work_free_text_rejected_by_template_rule, pointer_only_template): WORK-lane items
    # are no longer held to the fixed pointer template (approved 2026-12-05, after the 2026-12-04 decision).
    v = check("Heads up: something at work needs you before 3 PM.", WORK_CAL)
    assert (v.ok, v.rule) == (True, None)


def test_work_content_in_work_item_now_passes():
    # R6 recorded pin edit (was test_work_content_in_pointer_item_still_blocked_by_template_rule): a WORK-lane mail item
    # (its pointer_only flag only mirrors the lane) may carry its own content; every other rule still applies.
    v = check("A WORK item needs you before 3 PM — check the Lakeside incident in WORK mail.", WORK_MAIL)
    assert (v.ok, v.rule) == (True, None)


def test_personal_offer_sharing_work_words_now_passes():
    # 2026-12-04 (an explicit design decision: remove the check entirely, work details may appear in messages):
    # a personal offer that shares (paraphrased) words with a WORK record is no longer refused.
    v = check("Don't forget the incident write-up for the Lakeside residents today.", PERSONAL)
    assert v.ok and v.rule is None


def test_personal_offer_using_its_own_words_ok():
    v = check("Your library card renewal is due today.", PERSONAL)
    assert v.ok


def test_local_only_candidate_is_pointer_only():
    assert check("A WORK item needs you before 5 PM — check WORK mail.", SCAN_LOCAL).ok
    v = check("Reminder: finish the binder before Thursday.", SCAN_LOCAL)
    assert (v.ok, v.rule) == (False, "pointer_only_template")
    v = check("Reminder: something is due before Thursday.", SCAN_LOCAL)
    assert (v.ok, v.rule) == (False, "pointer_only_template")


def test_pointer_only_lane_never_gets_a_question():
    v = check("A WORK item needs you before 3 PM — check WORK mail.", WORK_MAIL, kind="question")
    assert (v.ok, v.rule) == (False, "pointer_only_question")


def test_pointer_only_flag_on_non_work_record_is_respected():
    rec = dict(PERSONAL, pointer_only=True, ref="todoist:77")
    assert check("Your library card renewal is due today.", rec).rule == "pointer_only_template"  # its own content
    assert check("Something needs you today.", rec).rule == "pointer_only_template"


# ---------- Business: no employee names ----------

def test_business_shift_employee_name_blocked():
    v = check("Marisol is on the Riverside shift this morning.", SHIFT)
    assert (v.ok, v.rule) == (False, "employee_name")


def test_business_explicit_employee_field_blocked_and_city_allowed():
    assert check("Approve Dmitri's timesheet today.", STAFF).rule == "employee_name"
    assert check("The Riverside shift starts at 8 AM.", SHIFT).ok


def test_configured_employee_names_blocked():
    v = check("Send the quote to the new office client; ask Oksana.", BUSINESS_JOB, employee_names=["Oksana"])
    assert v.rule == "employee_name"
    assert check("Send the quote to the new office client today.", BUSINESS_JOB).ok


# ---------- addresses ----------

@pytest.mark.parametrize("text", ["Pick up the order at 4417 Juniper Crest Ave before 4.",
                                  "Leave for 12 Harbor View Rd now.", "Meet at 9 N Main St."])
def test_street_address_blocked(text):
    assert check(text, ADDR).rule == "street_address"


def test_city_allowed_and_drive_minutes_not_an_address():
    assert check("Pick up the order in Springfield at 4 PM; it's a 25 minute drive.", ADDR).ok


def test_home_address_blocked_even_without_suffix():
    v = check("Head home to 88 Sandpiper by six.", PERSONAL, home_addresses=["88 Sandpiper, Springfield"])
    assert v.rule == "street_address"


# ---------- no claims of completed actions ----------

@pytest.mark.parametrize("text", ["I booked the table for 7.", "I've already emailed them.",
                                  "I have scheduled the pickup.", "Done for you: the bill is paid."])
def test_completed_action_claim_blocked(text):
    assert check(text, PERSONAL).rule == "completed_action_claim"


def test_offer_to_help_is_not_a_claim():
    assert check("Want me to draft a reply to the pickup question?", PERSONAL).ok


def test_rules_are_named():
    # R6 r2 recorded pin edit: + work_location (a WORK event's own place never leaves; tests/test_r6_work_offer.py)
    assert set(validate.RULES) == {"secret", "pointer_only_template", "pointer_only_question", "work_location",
                                   "employee_name", "street_address", "completed_action_claim"}
    assert "work_content_overlap" not in validate.RULES and not hasattr(validate, "_work_overlap")  # removed 2026-12-04


def test_single_distinctive_work_word_in_personal_offer_now_passes():
    # 2026-12-04 (an explicit design decision): a shared WORK word no longer blocks a personal offer.
    v = check("Swing by Lakeside on the way home tonight?", PERSONAL)
    assert v.ok and v.rule is None
    assert check("Want me to draft a reply to the pickup question?", PERSONAL).ok   # no WORK-distinctive words
