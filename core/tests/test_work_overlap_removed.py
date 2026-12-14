"""2026-12-04 — an explicit design decision (Ruby runs on a local model; chosen: remove the check entirely, so work
details may appear in Ruby's messages): the ``work_content_overlap`` validator rule and the
dream's ``work_tokens`` deny source are removed. Every other outbound rule still blocks. Invented data."""
from __future__ import annotations

import pytest

from judge_helpers import cal, mail, task
from ruby import patterns, validate
from ruby.collectors import base

FETCHED = "2026-11-23T14:00:00+00:00"
WORK_MAIL = mail(11, "Fall incident report for Lakeside wing", lane="work",
                body="Please complete the incident review for resident in room 214 before the 3 PM huddle.")
WORK_FACT = validate.fact_records([{"id": 7, "lane": "work", "local_only": 1,
                                   "fact": "Keeps the Halvorsen sprinkler binder for audits", "topic": "binder"}])
SHIFT = cal("S1", "2026-11-23T08:00:00-05:00", lane="business", title="Shift: Marisol Quintero - Riverside office",
            location="Riverside", calendar="Shift Schedules")
ADDR = cal("P2", "2026-11-23T16:00:00-05:00", title="Pick up order", location="4417 Juniper Crest Ave, Springfield")
PERSONAL = task(1, "2026-11-23", title="Renew library card")
RECORDS = [WORK_MAIL, SHIFT, ADDR, PERSONAL] + WORK_FACT
WORK_PHRASE = "the Lakeside incident review and the Halvorsen sprinkler binder"   # shares words with WORK records and facts


def check(text, item=PERSONAL, kind="offer", **kw):
    return validate.validate(text, kind=kind, item=item, records=RECORDS, lane_label="WORK", **kw)


@pytest.mark.parametrize("kind", ["offer", "question"])
def test_personal_offer_sharing_words_with_work_records_and_facts_passes(kind):
    v = check(f"Before you renew the library card, want a hand with {WORK_PHRASE}?", kind=kind)
    assert (v.ok, v.rule) == (True, None)
    assert check("Fall incident report for Lakeside wing", kind=kind).ok      # even a verbatim WORK subject


def test_rule_is_gone():
    assert "work_content_overlap" not in validate.RULES and not hasattr(validate, "_work_overlap")


@pytest.mark.parametrize("text,item,kind,kw,rule", [
    (f"{WORK_PHRASE}: token ghp_" + "a1B2c3D4e5" * 4, PERSONAL, "offer", {}, "secret"),
    (f"{WORK_PHRASE} — Marisol is on the Riverside shift.", PERSONAL, "offer", {}, "employee_name"),
    (f"{WORK_PHRASE} — ask Oksana.", PERSONAL, "offer", {"employee_names": ["Oksana"]}, "employee_name"),
    (f"{WORK_PHRASE} at 4417 Juniper Crest Ave.", PERSONAL, "offer", {}, "street_address"),
    (f"{WORK_PHRASE} then home to 88 Sandpiper.", PERSONAL, "offer", {"home_addresses": ["88 Sandpiper, Springfield"]},
     "street_address"),
    ("A WORK item needs you before 3 PM — check WORK mail.", WORK_MAIL, "question", {}, "pointer_only_question"),
    # R6 recorded pin edit: the template rule now covers local_only items only (WORK-lane items are free text)
    (f"A WORK item needs you before 3 PM — {WORK_PHRASE}.", dict(WORK_MAIL, local_only=True), "offer", {},
     "pointer_only_template"),
    (f"I booked {WORK_PHRASE} for you.", PERSONAL, "offer", {}, "completed_action_claim"),
])
def test_other_rules_still_block(text, item, kind, kw, rule):
    v = check(text, item=item, kind=kind, **kw)
    assert (v.ok, v.rule) == (False, rule)


def test_pointer_template_still_passes_for_work_items():
    assert check("A WORK item needs you before 3 PM — check WORK mail.", item=WORK_MAIL).ok


def test_dream_deny_has_no_work_tokens_source():
    assert "work_tokens" not in patterns.DENY_SOURCES
    assert patterns.DENY_SOURCES == ("config_names", "fact_propernouns", "employees", "address", "lane_label")
