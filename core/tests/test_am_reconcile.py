"""Synthetic conflict cases, exercised through both model output paths."""
import pytest

from conftest import et
from judge_helpers import decision, mail, task
from rhythm_helpers import Routed, q, rdoc, run, setup
from ruby import prompt

NOW = et(2026, 11, 23, 8, 0)
ASK = task(1, "2026-11-23", title="Prepare the onboarding packet")
OTHER = task(2, "2026-11-23", title="Prepare the onboarding agenda")
MISSING = "You still need to create the onboarding packet from scratch."
DONE = "The onboarding packet is complete and approved."


@pytest.mark.parametrize("evidence,claim,expected", [
    ("The onboarding packet is already prepared.", MISSING, "prepared"),
    ("Onboarding packet has already been prepared.", MISSING, "prepared"),
    ("The onboarding packet has been drafted and is awaiting approval.", DONE, "approval"),
    ("The onboarding packet is a draft.", DONE, "draft"),
    ("Onboarding packet ready, awaiting approval.", DONE, "approval"),
    ("Onboarding packet drafted but not yet approved.", DONE, "approval"),
    ("Onboarding packet: draft attached for review.", MISSING, "draft"),
    ("Onboarding packet prepared but reopened for edits.", DONE, "reopened"),
])
def test_shadow_brief(data_dir, evidence, claim, expected):
    setup(data_dir, ruby_mode="shadow", rhythm_mode="shadow")
    other = "The onboarding agenda is due today."
    router = Routed(rhythm_docs=[rdoc("brief", [(ASK["ref"], claim), (OTHER["ref"], other)])])
    run(NOW, {"todoist": [ASK, OTHER], "mail": [mail(3, evidence)]}, router, None)
    text = q(data_dir, "SELECT text FROM rhythm_runs")[0]["text"]
    assert claim not in text and other in text
    assert "onboarding packet" in text.lower() and expected in text.lower()
    assert "confirm" in text.lower() and "awaiting approval" in router.rhythm_user().lower()


@pytest.mark.parametrize("claim", [MISSING, DONE, "Start from scratch today."])
def test_shadow_offer(data_dir, claim):
    setup(data_dir, ruby_mode="shadow", rhythm_mode=None)
    router = Routed(interrupt=[decision("offer", ASK["ref"], claim)])
    run(NOW, {"todoist": [ASK], "mail": [mail(3, "Onboarding packet", body="Draft ready for review.")]},
        router, None)
    text = q(data_dir, "SELECT text FROM offers")[0]["text"]
    assert claim not in text and "draft" in text.lower() and "confirm" in text.lower()
    assert "awaiting approval" in router.posts[0][1]["messages"][-1]["content"].lower()


def test_scope_and_budget():
    def build(records, facts=(), **kw):
        return prompt.build([ASK, *records], NOW, band="weekday", facts=facts, **kw).reconciliation

    ready = mail(3, "Onboarding packet prepared")
    assert ASK["ref"] in build([ready])
    assert not build([dict(ready, local_only=True)])
    assert not build([dict(ready, lane="work")])
    assert not build([dict(ready, body="x" * 4000)], max_chars=1200)
    assert not build([mail(4, "Onboarding agenda prepared")])
    assert not build([mail(4, "Onboarding packet not yet prepared")])
    assert not build([mail(4, "Is the onboarding packet ready?")])
    fact = {"lane": "personal", "fact": "Onboarding packet drafted"}
    assert ASK["ref"] in build([], [fact])
    assert not build([], [fact], profile_chars=0)
    assert not build([], [dict(fact, local_only=True)])


@pytest.mark.parametrize("subject,body", [
    ("Onboarding packet is far from ready.", ""),
    ("Onboarding packet still missing, but the travel itinerary is ready.", ""),
    ("Travel itinerary prepared and onboarding packet outstanding.", ""),
    ("Onboarding packet is almost ready.", ""),
    ("Onboarding packet is anything but prepared.", ""),
    ("Onboarding packet cover sheet is ready.", ""),
    ("Onboarding packet", "Itinerary ready."),
    ("Onboarding packet", "Far from ready."),
    ("Onboarding packet", "Draft ready?"),
])
def test_only_affirmative_evidence_for_requested_item(subject, body):
    p = prompt.build([ASK, mail(3, subject, body=body)], NOW, band="weekday", facts=[])
    assert not p.reconciliation


def test_scan_want_is_request_not_preparation():
    from ruby import am_reconcile
    want = {"ref": "scan:1", "source": "session_scan", "kind": "want", "lane": "personal",
            "text": "User needs the onboarding packet ready today."}
    claim = "The onboarding packet is finished."

    def render(evidence):
        p = prompt.build([want, evidence], NOW, band="weekday", facts=[])
        return am_reconcile.wording(claim, want["ref"], p.reconciliation)

    draft = mail(3, "Onboarding packet drafted")
    assert "draft" in render(draft)
    assert render(dict(draft, lane="work")) == "Onboarding packet: Confirm what's ready and what remains."


def test_request_in_mail_body_and_visible_note():
    ask = mail(11, "New cohort", body="Please prepare the onboarding packet.")
    note = {"ref": "note:1", "source": "notes", "lane": "personal", "title": "Onboarding packet",
            "body": "Prepared, awaiting approval."}
    p = prompt.build([ask, note], NOW, band="weekday", facts=[])
    assert set(p.reconciliation) == {ask["ref"], note["ref"]}


def test_draft_request_is_not_proof_of_a_draft():
    p = prompt.build([ASK, mail(11, "Onboarding packet", body="Please create a draft.")],
                     NOW, band="weekday", facts=[])
    assert not p.reconciliation


def test_rhythm_does_not_launder_invalid_text(data_dir):
    setup(data_dir, ruby_mode="shadow", rhythm_mode="shadow")
    router = Routed(rhythm_docs=[rdoc("brief", [(ASK["ref"], "I sent the onboarding packet.")])])
    run(NOW, {"todoist": [ASK], "mail": [mail(3, "Onboarding packet ready")]}, router, None)
    assert q(data_dir, "SELECT items_shown FROM rhythm_runs")[0]["items_shown"] == 0