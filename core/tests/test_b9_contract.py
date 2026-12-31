"""Ruby Beta 9 frozen simulation contract (``rubysim.contract``).

These tests pin the shared vocabulary, strict validation, persistence and locking rules,
plus cross-module safety invariants: live Hands bytes unchanged, every simulated action refused by the
real Hands boundary, ``rubysim`` unreachable from shipped code, and no approval produced outside the consent path.
All data is fictional. Nothing here touches a real profile, the network or a Hermes host.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import textwrap
from contextlib import contextmanager
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
SIM = CORE / "rubysim"
UTC = timezone.utc
NOW = datetime(2027, 3, 9, 15, 0, tzinfo=UTC)


def C():
    from rubysim import contract
    return contract


# ---------------------------------------------------------------- fixtures (fictional)

def actor(**kw):
    c = C()
    base = dict(profile="sim-owner", channel="cli", user_id="owner-1")
    base.update(kw)
    return c.Actor(**base)


def terms(**kw):
    c = C()
    base = dict(
        terms_id="H2-q1", kind="reservation", vendor="harborview-test-inn",
        item={"property_ref": "harborview-test-inn", "check_in": "2027-03-14", "check_out": "2027-03-17",
              "room": "two_queen", "occupancy": {"adults": 2, "children": 0, "rooms": 1}},
        amount_cents=86100, currency="USD", taxes_included=True, refundable=True,
        cancel_deadline=datetime(2027, 3, 12, 23, 0, tzinfo=UTC), penalty_cents=0,
        recovery=("Look up booking by reference in the simulated vendor.",
                  "If absent after confirmation, keep the original stay."),
        quoted_at=NOW - timedelta(minutes=5), valid_until=NOW + timedelta(hours=2))
    base.update(kw)
    return c.Terms(**base)


PARAMS = {
    "task.create": {"task_ref": "task-7", "title": "Pack the test kit", "due_date": "2027-03-10"},
    "task.reschedule": {"task_ref": "task-7", "seen": "0123456789abcdef", "due_date": "2027-03-11"},
    "email.draft": {"draft_ref": "d-1", "to": ["sam@example.com"], "subject": "Draft for review",
                    "body": "Hi Sam,\nThis is a fictional draft."},
    "document.organize": {"batch_ref": "b-1", "moves": [{"doc_ref": "doc-1", "seen": "0123456789abcdef",
                                                         "to_folder": "Receipts"}]},
    "calendar.hold": {"hold_ref": "h-1", "start": "2027-03-10T14:00:00Z", "end": "2027-03-10T15:00:00Z",
                      "title": "Focus block"},
    "calendar.release": {"hold_ref": "h-1", "seen": "0123456789abcdef"},
    "meeting.materials": {"meeting_ref": "m-1", "sources": ["doc-1", "doc-2"], "title": "Planning notes"},
    "delivery.track": {"shipment_ref": "s-1", "status": "shipped", "observed_at": "2027-03-09T14:00:00Z"},
    "return.track": {"return_ref": "r-1", "status": "label_ready", "observed_at": "2027-03-09T14:00:00Z"},
    "reservation.book": {"itinerary_ref": "stay-1", "offer_ref": "H2", "terms_digest": "a" * 64},
    "reservation.cancel": {"itinerary_ref": "stay-1", "booking_ref": "H1", "replacement_ref": "bk-2",
                           "terms_digest": "b" * 64},
    "purchase.place": {"order_ref": "o-1", "offer_ref": "P1", "terms_digest": "c" * 64},
    "purchase.cancel": {"order_ref": "o-1", "terms_digest": "d" * 64},
}


def proposal(action="task.create", **kw):
    c = C()
    params = dict(PARAMS[action])
    params.update(kw.pop("params", {}))
    spec = c.ACTIONS[action]
    base = dict(proposal_id="p" + "1" * 32, action=action, params=params, target=params[spec.target_param],
                profile="sim-owner", route="sim-memory", lane="personal", evidence=("user",),
                created_at=NOW - timedelta(minutes=1), expires_at=NOW + timedelta(hours=1), world_digest="e" * 64)
    base.update(kw)
    return c.Proposal(**base)


def approval_for(p, **kw):
    c = C()
    base = dict(approval_id="a" + "2" * 32, proposal_digest=p.digest(), action=p.action, target=p.target,
                terms_digest=p.params.get("terms_digest"), actor=actor(), issued_at=NOW - timedelta(minutes=1),
                expires_at=NOW + timedelta(minutes=30), nonce="3" * 32)
    base.update(kw)
    return c.Approval(**base)


def gate(**kw):
    c = C()
    base = dict(held=False, hold_reason="", stop_id=None, stop_at=None, revoked=frozenset(),
                config_digest="f" * 64, read_at=NOW)
    base.update(kw)
    return c.Gate(**base)


def code_of(fn, *a, **kw):
    c = C()
    with pytest.raises(c.SimRefusal) as info:
        fn(*a, **kw)
    assert str(info.value) == "sim:" + info.value.code
    return info.value.code


# ---------------------------------------------------------------- vocabulary

def test_levels_actions_and_codes_are_frozen():
    c = C()
    assert c.SCHEMA == "ruby-sim/v1"
    assert c.LEVELS == ("observe", "prepare", "ask", "routine", "restricted")
    assert {a: s.min_level for a, s in c.ACTIONS.items()} == {
        "task.create": "ask", "task.reschedule": "ask", "email.draft": "ask", "document.organize": "ask",
        "calendar.hold": "ask", "calendar.release": "ask", "meeting.materials": "prepare",
        "delivery.track": "observe", "return.track": "observe",
        "reservation.book": "restricted", "reservation.cancel": "restricted",
        "purchase.place": "restricted", "purchase.cancel": "restricted"}
    assert c.SENSITIVE == {"reservation.book", "reservation.cancel", "purchase.place", "purchase.cancel"}
    assert set(PARAMS) == set(c.ACTIONS)
    tools = [s.tool for s in c.ACTIONS.values()]
    assert len(set(tools)) == len(tools) and all(re.fullmatch(r"sim_[a-z]+_[a-z]+", t) for t in tools)
    assert dict(c.TOOLS) == {s.tool: a for a, s in c.ACTIONS.items()}
    assert not any("send" in t or "delete" in t for t in tools)          # email is draft-only, no delete tool
    assert set(c.ADMIT_ORDER) <= c.CODES and len(set(c.ADMIT_ORDER)) == len(c.ADMIT_ORDER)
    assert set(c.COMMIT_ORDER) <= c.CODES and len(set(c.COMMIT_ORDER)) == len(c.COMMIT_ORDER)
    assert c.ADMIT_ORDER[0] == "not_approval" and c.ADMIT_ORDER[-1] == "ambiguous"
    assert c.MAX_EVIDENCE_AGE == timedelta(minutes=15)
    assert c.FRESH_WINDOW == timedelta(minutes=10)
    for code in ("malformed", "schema", "missing", "stale", "changed", "revoked", "replayed", "ambiguous",
                 "expired", "wrong_actor", "wrong_target", "wrong_profile", "wrong_route", "held", "stopped",
                 "level", "needs_fresh_approval", "approval_scope", "terms_changed", "replacement_unconfirmed",
                 "duplicate", "uncertain", "not_simulable", "unsafe_dir", "config_invalid", "not_approval",
                 "stale_evidence", "cancellation_worse", "withdrawn", "handled", "work_lane", "busy",
                 "past_deadline", "port_failed", "store_full"):
        assert code in c.CODES
    with pytest.raises(ValueError):
        c.SimRefusal("no_such_code")


def test_every_simulated_action_is_refused_by_the_real_hands_boundary():
    c = C()
    from ruby.hands import protocol
    expected_never = {"email.draft": "never:email_send", "reservation.book": "never:booking",
                      "reservation.cancel": "never:booking", "purchase.place": "never:purchase",
                      "purchase.cancel": "never:purchase"}
    for action in c.ACTIONS:
        for version in (protocol.PROTOCOL, protocol.MISSION_PROTOCOL, 4):
            code = c.hands_fence(action, now=NOW, version=version)
            assert code == expected_never.get(action, "not_allowlisted"), (action, version, code)
    assert protocol.ALLOWLIST == ("todoist.reschedule", "todoist.set_priority")
    # The fence helper is real: an allowlisted name with a v4 doc is still refused (rollback fence).
    assert c.hands_fence("todoist.reschedule", now=NOW, version=4) == "schema:v"


def test_tool_schemas_are_closed_and_match_the_params():
    c = C()
    for action, spec in c.ACTIONS.items():
        schema = c.tool_schema(action)
        assert schema["name"] == spec.tool
        params = schema["parameters"]
        assert params["additionalProperties"] is False
        assert set(params["properties"]) == set(params["required"]) == {p.name for p in spec.params}
        assert "simulat" in schema["description"].lower()
        json.dumps(schema, allow_nan=False)
    with pytest.raises(KeyError):
        c.tool_schema("email.send")


def test_action_state_machines_have_no_send_confirm_delete_or_pay_state():
    c = C()
    assert set(c.TRANSITIONS) == {s.state for s in c.ACTIONS.values()}
    states = {s for pairs in c.TRANSITIONS.values() for pair in pairs for s in pair}
    assert not states & {"sent", "confirmed_hold", "invited", "deleted", "trashed", "paid", "charged"}
    assert c.transition_code("drafts", "absent", "draft") is None
    assert c.transition_code("drafts", "draft", "sent") == "malformed"
    assert c.transition_code("calendar", "hold", "confirmed") == "malformed"
    assert c.transition_code("calendar", "released", "hold") == "malformed"
    assert c.transition_code("documents", "inbox", "filed") is None
    assert c.transition_code("documents", "filed", "absent") == "malformed"
    assert c.transition_code("shipments", "ordered", "delivered") is None
    assert c.transition_code("shipments", "delivered", "shipped") == "stale"
    assert c.transition_code("shipments", "shipped", "shipped") == "stale"
    assert c.transition_code("returns", "in_transit", "label_ready") == "stale"
    assert c.transition_code("returns", "received", "refunded") is None
    assert c.transition_code("reservations", "confirmed", "cancelled") is None
    assert c.transition_code("reservations", "cancelled", "confirmed") == "malformed"
    assert c.transition_code("nowhere", "absent", "x") == "malformed"
    assert c.JOURNAL_STATES == ("intent", "submitted", "confirmed", "failed", "unknown")
    assert c.JOURNAL_TRANSITIONS["confirmed"] == () and "submitted" not in c.JOURNAL_TRANSITIONS["unknown"]


def test_transaction_identity_is_exact_and_independent_of_proposal_and_approval():
    c = C()
    t = terms()
    p1 = proposal("reservation.book", params={"terms_digest": t.digest()})
    p2 = proposal("reservation.book", params={"terms_digest": t.digest()}, proposal_id="p" + "9" * 32,
                  created_at=NOW - timedelta(minutes=3))
    assert p1.digest() != p2.digest()
    assert c.proposal_txn_key(p1) == c.proposal_txn_key(p2) == c.txn_key("reservation.book", "stay-1", t.digest())
    other = terms(amount_cents=86000)
    assert c.txn_key("reservation.book", "stay-1", other.digest()) != c.proposal_txn_key(p1)
    assert c.txn_key("reservation.cancel", "stay-1", t.digest()) != c.proposal_txn_key(p1)
    key = c.proposal_txn_key(p1)
    assert c.vendor_ref("reservation.book", key) == "bk-" + key[:20]
    assert c.vendor_ref("purchase.place", key) == "od-" + key[:20]
    assert code_of(c.vendor_ref, "reservation.cancel", key) == "not_simulable"
    assert code_of(c.txn_key, "task.create", "task-7", t.digest()) == "not_simulable"
    assert code_of(c.txn_key, "reservation.book", "stay-1", "short") == "malformed"
    assert c.RECOMMENDATION_SCHEMA == "ruby.b9.recommendation/1" and c.MAX_RECOMMENDATION_BYTES == 16384


# ---------------------------------------------------------------- strict JSON and time

@pytest.mark.parametrize("raw", [
    '{"a": 1, "a": 2}', '{"a": NaN}', '{"a": Infinity}', '{"a": -Infinity}', '{"a": 1e999}', '{"a": 1.5}',
    '[1]', '"x"', '{"a": "\\ud800"}', b'{"a": "\xff"}', '{"a": ' * 9 + '1' + '}' * 9, '',
])
def test_strict_json_refuses_ambiguous_documents(raw):
    c = C()
    assert code_of(c.loads_strict, raw) == "malformed"


def test_strict_json_size_cap_and_canonical_form_reuse_hands():
    c = C()
    from ruby.hands import authority
    big = json.dumps({"a": "x" * (c.MAX_DOC_BYTES)})
    assert code_of(c.loads_strict, big) == "malformed"
    doc = {"b": [1, "é", None, True], "a": {"z": 0}}
    assert c.dumps(doc) == authority.canonical_json(doc)
    assert c.digest(doc) == hashlib.sha256(authority.canonical_json(doc)).hexdigest()
    assert c.loads_strict(c.dumps(doc)) == doc
    assert code_of(c.dumps, {"a": 1.0}) == "malformed"
    assert code_of(c.dumps, {"a": float("nan")}) == "malformed"
    assert code_of(c.dumps, {1: "x"}) == "malformed"
    assert code_of(c.dumps, {"a": "x" * 20000}) == "malformed"
    assert len(c.fingerprint({"a": 1})) == 16


def test_times_are_aware_whole_seconds_and_canonical_utc():
    c = C()
    t = c.parse_time("2027-03-09T10:00:00-05:00")
    assert t == NOW and c.time_text(t) == "2027-03-09T15:00:00Z"
    for bad in ("2027-03-09T15:00:00", "2027-03-09", "2027-03-09T15:00:00.5Z", 5, "x" * 50):
        assert code_of(c.parse_time, bad) == "malformed"
    with pytest.raises(ValueError):
        c.time_text(datetime(2027, 3, 9, 15, 0))
    assert c.stamp(NOW.replace(microsecond=999)) == "2027-03-09T15:00:00Z"


# ---------------------------------------------------------------- action parameters

def test_every_action_accepts_its_exact_parameters():
    c = C()
    for action, params in PARAMS.items():
        out = c.validate_params(action, params)
        assert dict(out) == dict(c.validate_params(action, json.loads(json.dumps(params))))
        assert set(out) == set(params)


@pytest.mark.parametrize("action,mutate,code", [
    ("task.create", {"extra": 1}, "malformed"),
    ("task.create", {"title": ""}, "malformed"),
    ("task.create", {"title": "x" * 121}, "malformed"),
    ("task.create", {"title": "bad\x00title"}, "malformed"),
    ("task.create", {"title": " padded"}, "malformed"),
    ("task.create", {"due_date": "2027-02-30"}, "malformed"),
    ("task.create", {"task_ref": "../etc"}, "malformed"),
    ("task.reschedule", {"seen": "XYZ"}, "malformed"),
    ("task.reschedule", {"due_date": None}, "malformed"),
    ("email.draft", {"to": ["sam@realmail.com"]}, "malformed"),
    ("email.draft", {"to": []}, "malformed"),
    ("email.draft", {"to": ["sam@example.com", "sam@example.com"]}, "malformed"),
    ("email.draft", {"body": "x" * 4001}, "malformed"),
    ("document.organize", {"moves": [{"doc_ref": "doc-1", "seen": "0123456789abcdef", "to_folder": "inbox"}]},
     "malformed"),
    ("document.organize", {"moves": [{"doc_ref": "doc-1", "seen": "0123456789abcdef", "to_folder": "A"},
                                     {"doc_ref": "doc-1", "seen": "0123456789abcdef", "to_folder": "B"}]},
     "malformed"),
    ("document.organize", {"moves": [{"doc_ref": "doc-1", "seen": "0123456789abcdef", "to_folder": "A",
                                      "delete": True}]}, "malformed"),
    ("calendar.hold", {"end": "2027-03-10T14:00:00Z"}, "malformed"),
    ("calendar.hold", {"end": "2027-03-11T03:00:00Z"}, "malformed"),
    ("calendar.hold", {"start": "2027-03-10T14:00:00"}, "malformed"),
    ("delivery.track", {"status": "refunded"}, "malformed"),
    ("return.track", {"status": "out_for_delivery"}, "malformed"),
    ("meeting.materials", {"sources": []}, "malformed"),
    ("reservation.book", {"terms_digest": "A" * 64}, "malformed"),
    ("reservation.cancel", {"replacement_ref": "H1"}, "malformed"),
    ("purchase.place", {"quantity": 1}, "malformed"),
])
def test_parameter_refusals(action, mutate, code):
    c = C()
    params = dict(PARAMS[action])
    params.update(mutate)
    assert code_of(c.validate_params, action, params) == code


def test_parameter_types_are_exact():
    c = C()
    p = dict(PARAMS["task.create"], title=True)
    assert code_of(c.validate_params, "task.create", p) == "malformed"
    p = dict(PARAMS["task.create"])
    del p["due_date"]
    assert code_of(c.validate_params, "task.create", p) == "malformed"
    assert code_of(c.validate_params, "email.send", {}) == "not_simulable"
    assert code_of(c.validate_params, "task.create", ["x"]) == "malformed"
    out = c.validate_params("calendar.hold", dict(PARAMS["calendar.hold"], start="2027-03-10T09:00:00-05:00"))
    assert out["start"] == "2027-03-10T14:00:00Z"                   # times are normalised to canonical UTC


# ---------------------------------------------------------------- typed documents

def test_proposal_validation_digest_and_roundtrip():
    c = C()
    p = proposal()
    with pytest.raises(FrozenInstanceError):
        p.action = "task.reschedule"
    with pytest.raises(TypeError):
        p.params["title"] = "x"
    assert c.Proposal.from_doc(p.to_doc()) == p
    assert c.Proposal.from_doc(json.loads(c.dumps(p.to_doc()))).digest() == p.digest()
    assert p.taint == "none" and proposal(evidence=("mail",)).taint == "external"
    changed = {replace(p, world_digest="0" * 64).digest(),
               replace(p, expires_at=p.expires_at - timedelta(minutes=1)).digest(),
               replace(p, route="sim-registry").digest(), replace(p, lane="business").digest(), p.digest()}
    assert len(changed) == 5
    assert code_of(proposal, target="task-8") == "malformed"
    assert code_of(proposal, lane="work") == "work_lane"
    assert code_of(proposal, route="hands") == "malformed"
    assert code_of(proposal, evidence=("user", "calendar")) == "malformed"      # must be sorted unique
    assert code_of(proposal, expires_at=NOW - timedelta(minutes=2)) == "malformed"
    assert code_of(proposal, expires_at=NOW + timedelta(hours=25)) == "malformed"
    assert code_of(proposal, created_at=datetime(2027, 3, 9, 15, 0)) == "malformed"
    assert code_of(proposal, proposal_id="p-short") == "malformed"
    doc = p.to_doc()
    assert code_of(c.Proposal.from_doc, dict(doc, extra=1)) == "malformed"
    assert code_of(c.Proposal.from_doc, dict(doc, schema="ruby-sim/v2")) == "schema"
    assert code_of(c.Proposal.from_doc, dict(doc, action="email.send")) == "not_simulable"


def test_terms_validation_freshness_and_exclusive_cancel_end():
    c = C()
    t = terms()
    assert c.Terms.from_doc(t.to_doc()) == t and len(t.digest()) == 64
    assert t.to_doc()["cancel_end"] == "exclusive"
    assert t.fresh(NOW) and t.fresh(t.quoted_at + c.MAX_EVIDENCE_AGE)
    assert not t.fresh(t.quoted_at + c.MAX_EVIDENCE_AGE + timedelta(seconds=1))
    assert not t.fresh(t.quoted_at - timedelta(minutes=10))                   # evidence from the future
    assert t.free_cancel_open(t.cancel_deadline - timedelta(seconds=1))
    assert not t.free_cancel_open(t.cancel_deadline)                           # exclusive end
    assert terms(amount_cents=86101).digest() != t.digest()
    assert code_of(terms, refundable=False) == "malformed"                    # non-refundable has no deadline
    assert not terms(refundable=False, cancel_deadline=None, penalty_cents=86100).free_cancel_open(NOW)
    assert code_of(terms, penalty_cents=90000) == "malformed"
    assert code_of(terms, currency="usd") == "malformed"
    assert code_of(terms, amount_cents=-1) == "malformed"
    assert code_of(terms, amount_cents=True) == "malformed"
    assert code_of(terms, recovery=()) == "malformed"
    assert code_of(terms, item=dict(terms().item, check_out="2027-03-14")) == "malformed"
    assert code_of(terms, item=dict(terms().item, room="penthouse")) == "malformed"
    assert code_of(terms, kind="purchase") == "malformed"
    assert terms(kind="purchase", item={"item_ref": "kettle-1", "quantity": 1}).kind == "purchase"
    assert code_of(terms, valid_until=NOW - timedelta(hours=1)) == "malformed"


def test_approval_binds_exact_proposal_terms_and_actor():
    c = C()
    t = terms()
    p = proposal("reservation.book", params={"terms_digest": t.digest()})
    a = c.Approval.issue(p, actor=actor(), now=NOW, nonce="4" * 32, approval_id="a" + "5" * 32, terms=t)
    assert a.proposal_digest == p.digest() and a.terms_digest == t.digest()
    assert a.expires_at - a.issued_at <= c.APPROVAL_TTL and a.expires_at <= p.expires_at
    assert c.Approval.from_doc(a.to_doc()) == a
    assert code_of(c.Approval.issue, p, actor=actor(), now=NOW, terms=terms(amount_cents=1)) == "terms_changed"
    assert code_of(c.Approval.issue, p, actor=actor(), now=NOW) == "missing"
    assert code_of(c.Approval.issue, p, actor=actor(), now=p.expires_at, terms=t) == "expired"
    assert code_of(approval_for, p, terms_digest=None) == "malformed"
    q = proposal()
    assert code_of(c.Approval.issue, q, actor=actor(), now=NOW, terms=t) == "malformed"
    assert code_of(approval_for, q, terms_digest="a" * 64) == "malformed"
    assert code_of(approval_for, q, expires_at=NOW + timedelta(hours=3)) == "malformed"
    assert code_of(approval_for, q, nonce="xyz") == "malformed"


@pytest.mark.parametrize("value", ["9" * 48, "a" * 64, {"reason": "preview"}, {"b8_verdict": "recommend"}, b"yes",
                                   "yes", "go", 1])
def test_upstream_artefacts_are_never_an_approval(value):
    c = C()
    assert code_of(c.require_approval, value) == "not_approval"
    assert code_of(c.Approval.from_doc, value) == "not_approval"
    assert c.require_approval(None) is None


def test_decision_preview_outcome_invariants():
    c = C()
    p = proposal()
    d = c.Decision.allow(p, level="ask", via="approval", approval_id="a" + "2" * 32, now=NOW)
    assert d.ok and d.code == "ok" and d.proposal_digest == p.digest()
    r = c.Decision.refuse(p, "held", level="ask", now=NOW)
    assert not r.ok and r.via == "refused"
    with pytest.raises(ValueError):
        c.Decision(ok=True, code="held", level="ask", via="approval", proposal_digest=p.digest(),
                   approval_id=None, decided_at=NOW)
    with pytest.raises(ValueError):
        c.Decision.allow(p, level="ask", via="approval", approval_id=None, now=NOW)
    o = c.Outcome(status="simulated", code="ok", action="task.create", proposal_digest=p.digest(),
                  world_digest="e" * 64, journal_seq=0, ref="task-7")
    assert c.Outcome.from_doc(o.to_doc()) == o
    for status, code in (("simulated", "held"), ("refused", "ok"), ("unknown", "held"), ("done", "ok")):
        with pytest.raises(ValueError):
            c.Outcome(status=status, code=code, action="task.create", proposal_digest=p.digest(),
                      world_digest="e" * 64, journal_seq=0, ref=None)
    t = terms()
    pv = c.Preview(action="reservation.book", proposal_digest=p.digest(), summary="Book the cheaper stay",
                   changes=(c.Change("stay", "Harborview USD 1,047.00", "Harborview USD 861.00"),),
                   terms=t, needs="fresh_approval")
    lines = pv.lines()
    assert lines[0] == "Simulated reservation.book: Book the cheaper stay"
    assert "  stay: Harborview USD 1,047.00 -> Harborview USD 861.00" in lines
    assert any("USD 861.00" in x and "taxes included" in x for x in lines)
    assert any("free cancellation until 2027-03-12T23:00:00Z (exclusive)" in x for x in lines)
    assert any(x.startswith("Recovery 1: Look up booking") for x in lines)
    assert any("fresh approval" in x for x in lines)
    assert lines[-1] == c.SIM_FOOTER
    assert all(len(x) <= c.MAX_LINE for x in lines)
    assert c.money(104700, "USD") == "USD 1,047.00" and c.money(5, "EUR") == "EUR 0.05"
    with pytest.raises(ValueError):
        c.Preview(action="task.create", proposal_digest=p.digest(), summary="x", changes=(), terms=t,
                  needs="approval")                                     # terms belong only to sensitive actions


def test_tool_results_are_closed_and_bounded():
    c = C()
    ok = {"ok": True, "code": "ok", "action": "task.create", "ref": "task-7", "state": {"state": "open"}}
    assert c.check_tool_result(ok) == ok
    bad = [dict(ok, extra=1), dict(ok, code="held"), dict(ok, ok=False), dict(ok, action="email.send"),
           {"error": "Unknown tool"}, "x", dict(ok, state={"a": 1.5})]
    for doc in bad:
        assert code_of(c.check_tool_result, doc) == "malformed"
    refused = {"ok": False, "code": "missing", "action": "task.create", "ref": None, "state": None}
    assert c.check_tool_result(refused)["code"] == "missing"


# ---------------------------------------------------------------- gate order

def test_gate_code_order_and_stop_epoch():
    c = C()
    p = proposal()
    a = approval_for(p)
    assert c.gate_code(gate(), proposal=p, approval=a, now=NOW) is None
    stop_at = NOW - timedelta(seconds=30)
    everything = gate(held=True, hold_reason="held", stop_id="s" + "0" * 16, stop_at=stop_at,
                      revoked=frozenset({"all"}), config_digest="0" * 64)
    assert c.gate_code(everything, proposal=p, approval=a, now=NOW, entry=gate()) == "held"
    assert c.gate_code(replace(everything, held=False, hold_reason=""), proposal=p, approval=a, now=NOW) == "stopped"
    # A STOP is an epoch: work created and consent given after it is unaffected.
    later = replace(p, created_at=NOW - timedelta(seconds=10))
    assert c.gate_code(gate(stop_id="s" + "0" * 16, stop_at=stop_at), proposal=later,
                       approval=replace(approval_for(later), issued_at=NOW - timedelta(seconds=5)), now=NOW) is None
    assert c.gate_code(gate(stop_id="s" + "0" * 16, stop_at=stop_at), proposal=later, approval=a, now=NOW) == "stopped"
    for key in ("all", "action:task.create", "target:task-7", "proposal:" + p.proposal_id,
                "approval:" + a.approval_id):
        assert c.gate_code(gate(revoked=frozenset({key})), proposal=p, approval=a, now=NOW) == "revoked", key
    assert c.gate_code(gate(revoked=frozenset({"action:task.reschedule"})), proposal=p, approval=a, now=NOW) is None
    assert c.gate_code(gate(), proposal=p, approval=a, now=p.expires_at) == "expired"
    assert c.gate_code(gate(), proposal=p, approval=a, now=a.expires_at) == "expired"
    assert c.gate_code(gate(config_digest="0" * 64), proposal=p, approval=a, now=NOW, entry=gate()) == "changed"
    with pytest.raises(ValueError):
        gate(config_digest=None)                         # a gate without a config is held, never open
    assert gate(config_digest=None, held=True, hold_reason="config_missing").held
    with pytest.raises(ValueError):
        gate(revoked=frozenset({"everything"}))


# ---------------------------------------------------------------- sim dir: safety, persistence, locking

def fresh_dir(tmp_path, name="sim"):
    c = C()
    path = tmp_path / name
    return c.SimDir.open(path, create=True), path


def tree(path):
    return sorted((str(p.relative_to(path)), p.read_bytes() if p.is_file() else None) for p in path.rglob("*"))


@contextmanager
def broaden_read(path):
    """Grant read access only on this disposable fixture, then restore privacy."""
    from ruby.missions import permissions
    directory = path.is_dir()
    check = permissions.check_dir if directory else permissions.check_file
    check(path, private=True)
    if os.name == "nt":
        tool = Path(os.environ["SYSTEMROOT"]) / "System32" / "icacls.exe"
        everyone = "*S-1-1-0"
        try:
            subprocess.run([tool, path, "/grant", everyone + ":R"], check=True)
            with pytest.raises(permissions.UnsafeStorage) as exc:
                check(path, private=True)
            assert exc.value.code == "unsafe_acl"
            yield
        finally:
            subprocess.run([tool, path, "/remove:g", everyone], check=True)
            check(path, private=True)
    else:
        os.chmod(path, 0o750 if directory else 0o644)
        try:
            yield
        finally:
            os.chmod(path, 0o700 if directory else 0o600)


def test_sim_dir_is_created_private_and_marked(tmp_path):
    c = C()
    sim, path = fresh_dir(tmp_path)
    from ruby.missions import permissions
    for directory in (path, path / "control"):
        permissions.check_dir(directory, private=True)
        if os.name != "nt":
            assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert (path / c.MARKER).read_bytes() == c.dumps({"schema": c.SCHEMA})
    again = c.SimDir.open(path)
    assert again.path == path
    with sim.locked():
        sim.replace_json("world.json", {"schema": c.SCHEMA})
        assert sim.append_record("ledger.jsonl", {"kind": "consumed", "key": "k1"}) == 1
        assert sim.append_record("ledger.jsonl", {"kind": "consumed", "key": "k2"}) == 2
    for store in (path / "world.json", path / "ledger.jsonl"):
        assert permissions.check_file(store, private=True)
        if os.name != "nt":
            assert stat.S_IMODE(store.stat().st_mode) == 0o600
    reopened = c.SimDir.open(path)
    assert reopened.read_json("world.json") == {"schema": c.SCHEMA}
    assert [r["key"] for r in reopened.read_records("ledger.jsonl")] == ["k1", "k2"]
    assert reopened.read_json("config.json") is None
    assert reopened.read_records("journal.jsonl") == ()


def test_sim_dir_writes_need_the_lock_and_known_names(tmp_path):
    c = C()
    sim, _ = fresh_dir(tmp_path)
    with pytest.raises(RuntimeError):
        sim.replace_json("world.json", {})
    with pytest.raises(RuntimeError):
        sim.append_record("ledger.jsonl", {"kind": "x"})
    with sim.locked():
        with sim.locked():                       # re-entrant inside one process
            assert code_of(sim.replace_json, "../escape.json", {}) == "unsafe_dir"
            assert code_of(sim.append_record, "notes.jsonl", {}) == "unsafe_dir"
            assert code_of(sim.append_record, "ledger.jsonl", {"seq": 9}) == "malformed"
            assert code_of(sim.append_record, "ledger.jsonl", {"blob": "x" * 3000, "more": ["y" * 3000] * 5}) \
                == "malformed"


@pytest.mark.parametrize("marker", ["ruby.db", "hands.db", "queue", "grants", "HOLD", "STOP", ".env", "config.yaml"])
def test_sim_dir_refuses_ruby_or_hands_state_and_writes_nothing(tmp_path, marker):
    c = C()
    path = tmp_path / "ws"
    path.mkdir(mode=0o700)
    target = path / marker
    target.mkdir() if marker in ("queue", "grants") else target.write_text("x")
    before = tree(path)
    assert code_of(c.SimDir.open, path, create=True) == "unsafe_dir"
    assert tree(path) == before


def test_sim_dir_refuses_symlink(tmp_path):
    _, path = fresh_dir(tmp_path)
    link = tmp_path / "link"
    try:
        link.symlink_to(path, target_is_directory=True)
    except OSError as exc:
        if os.name == "nt" and exc.winerror == 1314:
            pytest.skip("Windows symlink privilege unavailable")
        raise
    assert code_of(C().SimDir.open, link) == "unsafe_dir"


def test_sim_dir_refusals(tmp_path, monkeypatch):
    c = C()
    assert code_of(c.SimDir.open, "relative/sim", create=True) == "unsafe_dir"
    assert code_of(c.SimDir.open, tmp_path / "missing" / "sim", create=True) == "unsafe_dir"
    assert code_of(c.SimDir.open, tmp_path / "absent") == "unsafe_dir"
    unmarked = tmp_path / "unmarked"
    unmarked.mkdir(mode=0o700)
    (unmarked / "notes.txt").write_text("x")
    assert code_of(c.SimDir.open, unmarked, create=True) == "unsafe_dir"
    sim, path = fresh_dir(tmp_path)
    assert code_of(c.SimDir.open, str(path) + "/../sim") == "unsafe_dir"
    (path / "unknown.bin").write_text("x")
    assert code_of(c.SimDir.open, path) == "unsafe_dir"
    (path / "unknown.bin").unlink()
    with broaden_read(path):
        assert code_of(c.SimDir.open, path) == "unsafe_dir"
    (path / c.MARKER).chmod(0o600)
    (path / c.MARKER).write_bytes(b'{"schema":"ruby-sim/v0"}')
    assert code_of(c.SimDir.open, path) == "unsafe_dir"
    # inside a Ruby workspace, or under the (synthetic) Hermes home
    ws = tmp_path / "workspace"
    ws.mkdir(mode=0o700)
    (ws / "ruby.db").write_text("")
    assert code_of(c.SimDir.open, ws / "sim", create=True) == "unsafe_dir"
    assert not (ws / "sim").exists()
    home = tmp_path / "home"
    (home / ".hermes" / "profiles" / "ruby").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    assert code_of(c.SimDir.open, home / ".hermes" / "profiles" / "ruby" / "sim", create=True) == "unsafe_dir"
    other = tmp_path / "hermes-home"
    other.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(other))
    assert code_of(c.SimDir.open, other / "sim", create=True) == "unsafe_dir"


def test_sim_dir_store_files_must_be_private(tmp_path):
    c = C()
    sim, path = fresh_dir(tmp_path)
    with sim.locked():
        sim.replace_json("world.json", {"a": 1})
    with broaden_read(path / "world.json"):
        assert code_of(sim.read_json, "world.json") == "unsafe_dir"
    assert sim.read_json("world.json") == {"a": 1}
    os.link(path / "world.json", tmp_path / "hardlink")
    assert code_of(sim.read_json, "world.json") == "unsafe_dir"


def test_append_uses_checked_end_under_lock(tmp_path, monkeypatch):
    c = C()
    sim, path = fresh_dir(tmp_path)
    target = path / "journal.jsonl"
    opened = []
    real_open = c._authority.open_nofollow

    def tracked_open(p, flags, mode=0o600):
        if p == target and flags & os.O_WRONLY:
            opened.append(flags)
        return real_open(p, flags, mode)

    monkeypatch.setattr(c._authority, "open_nofollow", tracked_open)
    with sim.locked():
        assert sim.append_record(target.name, {"kind": "first"}) == 1
        assert len(opened) == 1 and bool(opened[0] & os.O_APPEND) == (os.name != "nt")
        before = target.read_bytes()
        if os.name == "nt":
            with monkeypatch.context() as m:
                m.setattr(os, "lseek", lambda fd, offset, whence: len(before) + 1)
                assert code_of(sim.append_record, target.name, {"kind": "second"}) == "uncertain"
            assert target.read_bytes() == before
        assert sim.append_record(target.name, {"kind": "second"}) == 2
        assert target.read_bytes() == before + c.dumps({"kind": "second", "seq": 2}) + b"\n"


def test_torn_tail_is_uncertain_until_sealed_and_sequence_is_checked(tmp_path):
    c = C()
    sim, path = fresh_dir(tmp_path)
    with sim.locked():
        sim.append_record("journal.jsonl", {"kind": "intent"})
    with open(path / "journal.jsonl", "ab") as fh:
        fh.write(b'{"kind":"subm')
    assert code_of(sim.read_records, "journal.jsonl") == "uncertain"
    with pytest.raises(RuntimeError):
        sim.seal_torn("journal.jsonl")
    with sim.locked():
        assert code_of(sim.append_record, "journal.jsonl", {"kind": "x"}) == "uncertain"
        assert sim.seal_torn("journal.jsonl") is True
        assert sim.seal_torn("journal.jsonl") is False
        assert sim.append_record("journal.jsonl", {"kind": "submitted"}) == 2
    assert [r["seq"] for r in sim.read_records("journal.jsonl")] == [1, 2]
    data = (path / "journal.jsonl").read_bytes().replace(b'"seq":2', b'"seq":3')
    (path / "journal.jsonl").write_bytes(data)
    assert code_of(sim.read_records, "journal.jsonl") == "malformed"


def child_env(tmp_path):
    home = tmp_path / "child-home"
    home.mkdir(exist_ok=True)
    return {"HOME": str(home), "TMPDIR": str(tmp_path), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(CORE), "LANG": "C.UTF-8"}


def test_cross_process_lock_excludes_a_second_writer(tmp_path):
    c = C()
    sim, path = fresh_dir(tmp_path)
    script = textwrap.dedent("""
        import sys
        from rubysim import contract as c
        sim = c.SimDir.open(sys.argv[1])
        with sim.locked():
            print("locked", flush=True)
            sys.stdin.readline()
    """)
    child = subprocess.Popen([sys.executable, "-B", "-c", script, str(path)], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, env=child_env(tmp_path), cwd=str(tmp_path), text=True)
    try:
        assert child.stdout.readline().strip() == "locked"
        with pytest.raises(c.SimRefusal) as info:
            with sim.locked(timeout=0.3):
                pass
        assert info.value.code == "busy"
    finally:
        child.stdin.write("\n")
        child.stdin.flush()
        assert child.wait(timeout=20) == 0
    with sim.locked(timeout=2):
        assert sim.append_record("ledger.jsonl", {"kind": "after"}) == 1


# ---------------------------------------------------------------- gate files (Hands HOLD/STOP formats reused)

def test_read_gate_reuses_hands_hold_and_stop_and_latches_revocations(tmp_path):
    c = C()
    sim, path = fresh_dir(tmp_path)
    g = c.read_gate(sim, now=NOW)
    assert g.held and g.hold_reason == "config_missing"            # no config yet: fail closed
    with sim.locked():
        sim.replace_json("config.json", {"schema": c.SCHEMA})
    g = c.read_gate(sim, now=NOW)
    assert not g.held and g.stop_at is None and g.revoked == frozenset()
    assert g.config_digest == hashlib.sha256((path / "config.json").read_bytes()).hexdigest()
    with sim.locked():
        c.set_hold(sim, now=NOW)
    assert c.read_gate(sim, now=NOW).held
    from ruby.hands import authority
    assert authority.hold_state(path / "control", NOW) == (True, "held")
    with sim.locked():
        c.clear_hold(sim)
        stop_id = c.set_stop(sim, now=NOW)
        c.latch_revocation(sim, "target:task-7", now=NOW)
        c.latch_revocation(sim, "all", now=NOW)
    assert authority.read_stop(path / "control") == {"stop_id": stop_id, "at": NOW}
    g = c.read_gate(c.SimDir.open(path), now=NOW)
    assert not g.held and g.stop_id == stop_id and g.stop_at == NOW
    assert g.revoked == frozenset({"target:task-7", "all"})
    with sim.locked():
        with pytest.raises(ValueError):
            c.latch_revocation(sim, "nothing", now=NOW)
        sim.replace_json("config.json", {"schema": c.SCHEMA, "changed": 1})
    assert c.read_gate(sim, now=NOW).config_digest != g.config_digest
    (path / "control" / "STOP").write_text("{broken")
    g = c.read_gate(sim, now=NOW)
    assert g.held and g.hold_reason == "stop_invalid"


# ---------------------------------------------------------------- cross-module invariants

PROTECTED = {   # Beta 8 anchors; Beta 10.4 adds the TickTick gate in tick, state paths and matching Controls pins;
    # Beta 11.13 only adds functions to paths.py (hermes_agent_dir, attach_hermes_packages), and gives handsctl.py
    # rubyctl's default Hermes home. Beta 14 adds goal help to rubyctl.py: two entries in the install list and the
    # ``goals help`` switch command; nothing it had is changed. (29 December 2026: the words of the offers line only.)
    # Beta 15.5: opt-in autonomy tick, CLI additions and Controls updates, including
    # the TickTick metadata fix and the notices import closure. Hands anchors unchanged.
    "ruby/hands/__init__.py": "768a98ab973ba6d09bc1b2d57bf19c1ae943261259d67242df05168c9880ea81",
    "ruby/hands/authority.py": "a815e9da753df21947f47ff1145a1fd8c627a1acd4fa557a1008a24c6e21973b",
    "ruby/hands/executor.py": "a2a4d0a961e2eed8c9e89b2ba2e6041844867ef7becb220c3e71aa08c1e2b8f0",
    "ruby/hands/log.py": "095fcfc74c92b9df1c9cd2394a92e4f7f820ebb1375bc290711bfaf0f9c7e8d4",
    "ruby/hands/mission_guard.py": "bfa9bd5c239dfaed9ad3c880d6da444c1858a2e620d296f27629c3bbbbb8af33",
    "ruby/hands/protocol.py": "83335b34f8abc5e2a01daae7bc53d43be6b5078b550ee83f1c3eec4bf6802dd3",
    "ruby/hands/queue.py": "6dfaf35424808a4ecda4a89abf4e263e04abf8dfec4d8ad23c9f360fd1b81a43",
    "ruby/hands/todoist.py": "7f1b07adf6471e47a1582dcee10a12824fd10ab6261feb9602798a5fa3fee103",
    "ruby/hands/winacl.py": "e370327f8426b9a9611801334b8787509329a81216580d2504263bc1f96d266f",
    "handsctl.py": "b4b11e3077e3713d6003309d5ac95f9a35720b71a08ae2069a90eaf30417151d",
    "rubyctl.py": "ce0b8ffa2d88efbcde615caf75d7fa97e9b16a5c52817dc4895fd53a1008b659",
    "scripts/ruby_hands.py": "cab17b1cd1d90398e1ea43171f06cc67759f5dac78f462aafeda0adbaa627abe",
    "jobs/hands.json": "3ece3a527f397c4ba8da739406a7c9cb1f159712f8fc1b7a972b61a23ab1a9d6",
    "ruby/missions/permissions.py": "2125b8502e7f63362d1d76275147aa36c7a90de791490fed7a559719a90a3432",
    "ruby/win_io.py": "8bf300ad51c41cb7ea85ee920a349e285e6fea7ec58363e2c8c14c2c4c47fb2d",
    "ruby/paths.py": "69b577e85cf3fd3726f2ffbba73ee76ec3d1259cd62eca6eeb1c10145eefc63c",
    "ruby/tick.py": "183b9e8c10e97b21360d73aec99ce71db063b4b82d99341f3384b2e88bc55e9d",
    "ruby/mission_bridge.py": "03f347762bfb2428adf6b87aca184774bdb4047b6a0bcc4a078dfefefb6624fd",
    "ruby/mission_issuer.py": "2ba5f63434318f61cc45555e9eef9caf23256244fa8aa3ba4a0d0fed3fa201e6",
    "ruby/missions/policy.py": "79b9fe12b29c482de1d47cdcd4aa2ef4e1fdeea45bd8d3c5c617e4ba9832a72f",
    "../controls/dashboard/mission_trust.json": "d988b06117bebef1209bc99630d18c2cf3dbf6862d1e9f37303d2009a1dd3113",
    "../controls/dashboard/plugin_api.py": "a36fe922e7a5dd2fd17de5d7116106aa13f8a0a63b9c0c098ea00129bf0d537b",
    "tests/test_hands_isolation.py": "4899a9ce1fcb08ba5e0f7b6e62219a02cb61a141bd5431b692e16bbc6c0628f6",
}


def test_protected_live_bytes_are_unchanged():
    drift = {rel: hashlib.sha256((CORE / rel).read_bytes()).hexdigest() for rel in PROTECTED}
    assert drift == PROTECTED


def _sim_sources():
    return sorted(SIM.rglob("*.py"))


ALLOWED_IMPORTS = {   # rubysim/** may import only these (plus the stdlib); legacy.py alone may add the executor
    "ruby", "ruby.hands", "ruby.hands.authority", "ruby.hands.protocol", "ruby.missions",
    "ruby.missions.permissions", "ruby.win_io",
}
LEGACY_EXTRA = {"ruby.hands.executor", "ruby.hands.log", "ruby.hands.queue", "ruby.hands.todoist",
                "ruby.hands.mission_guard", "ruby.hands.winacl"}
BANNED_STDLIB = {"socket", "ssl", "http", "urllib", "ftplib", "smtplib", "imaplib", "poplib", "telnetlib",
                 "subprocess", "asyncio", "webbrowser", "xmlrpc", "multiprocessing", "ctypes"}


def _imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                out.add("rubysim" + ("." + node.module if node.module else ""))
            else:
                out.add(node.module or "")
                out.update(f"{node.module}.{a.name}" for a in node.names
                           if node.module in ("ruby", "ruby.hands", "ruby.missions"))
    return out


def test_rubysim_imports_only_the_stdlib_and_reviewed_hands_contract_modules():
    stdlib = set(sys.stdlib_module_names)
    assert (SIM / "contract.py").exists() and (SIM / "__init__.py").exists()
    for path in _sim_sources():
        allowed = ALLOWED_IMPORTS | (LEGACY_EXTRA if path.name == "legacy.py" else set())
        for name in _imports(path):
            top = name.split(".")[0]
            assert top not in BANNED_STDLIB, (path.name, name)
            if top == "ruby":
                assert name in allowed, (path.name, name)
            elif top != "rubysim":
                assert top in stdlib or top == "__future__", (path.name, name)


def test_contract_module_closure_is_exactly_the_reviewed_set():
    env = child_env_plain()
    out = subprocess.run([sys.executable, "-B", "-c",
                          "import sys, rubysim.contract; "
                          "print('\\n'.join(sorted(m for m in sys.modules if m.split('.')[0] in ('ruby','rubysim'))))"],
                         env=env, cwd=str(CORE), capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == sorted(["ruby", "ruby.hands", "ruby.hands.authority", "ruby.hands.protocol",
                                         "ruby.missions", "ruby.missions.permissions", "ruby.win_io",
                                         "rubysim", "rubysim.contract"])


def child_env_plain():
    return {"HOME": "/nonexistent-ruby9-home", "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(CORE), "LANG": "C.UTF-8"}


def test_shipped_code_never_reaches_rubysim():
    files = [*sorted((CORE / "ruby").rglob("*.py")), *sorted((CORE / "plugins").rglob("*.py")),
             *sorted((CORE / "scripts").rglob("*.py")), *sorted(CORE.glob("*.py"))]
    assert files
    hits = [str(p.relative_to(CORE)) for p in files if re.search(r"\brubysim\b", p.read_text(encoding="utf-8"))]
    assert hits == []
    jobs = [str(p.relative_to(CORE)) for p in (CORE / "jobs").glob("*") if b"rubysim" in p.read_bytes()]
    assert jobs == []


def test_rubysim_sources_pass_the_legacy_sweeps():
    for path in _sim_sources():
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"triage", text, re.I), path.name
        assert "%-" not in text, path.name
        for node in ast.walk(ast.parse(text)):
            names = []
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.append(node.name)
            elif isinstance(node, ast.Name):
                names.append(node.id)
            elif isinstance(node, ast.Attribute):
                names.append(node.attr)
            elif isinstance(node, ast.arg):
                names.append(node.arg)
            assert not any("approve" in n.lower() for n in names), (path.name, names)


CONSENT_FILES = {"contract.py", "cli.py", "demo.py"}   # the only modules that may mint an Approval


def test_only_the_consent_path_constructs_an_approval():
    for path in _sim_sources():
        if path.name in CONSENT_FILES:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                f = node.func
                name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
                owner = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else ""
                assert not (name == "Approval" or (owner == "Approval" and name in ("issue", "from_doc"))), \
                    (path.name, ast.dump(node)[:120])


def test_action_port_protocol_is_structural():
    c = C()

    class Port:
        route = "sim-memory"

        def call(self, tool, args):
            return {"ok": False, "code": "not_simulable", "action": None, "ref": None, "state": None}

    assert isinstance(Port(), c.ActionPort)
    assert not isinstance(object(), c.ActionPort)
