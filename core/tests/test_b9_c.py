"""Ruby Beta 9: the simulated world, the everyday (lower-risk) action flows, and their durable, restart-safe
coordination through ``SimDir``.

All data is fictional (``fixtures/b9/c_world.json``). The tests use a port double that calls
``SimWorld.apply`` (the provider method both ports use)
and decisions built with the contract's ``Decision.allow`` and sealed with ``rubysim.seal.issue``, standing in for
``admit``. An unsealed decision never commits. Crash and race tests run real child
processes.
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import textwrap
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import MappingProxyType

import pytest

from rubysim import contract as c
from rubysim import flows
from rubysim import seal
from rubysim import world as W

CORE = Path(__file__).resolve().parents[1]
FIXTURE = CORE / "tests" / "fixtures" / "b9" / "c_world.json"
UTC = timezone.utc
NOW = datetime(2027, 3, 9, 15, 0, tzinfo=UTC)
ACTOR = c.Actor(profile="sim-owner", channel="cli", user_id="owner-1")
LOWER_RISK = sorted(set(c.ACTIONS) - c.SENSITIVE)
_UNSET = object()


# ---------------------------------------------------------------- helpers and doubles

def seed():
    return c.loads_strict(FIXTURE.read_bytes())


def fresh(doc=None):
    return W.SimWorld(seed() if doc is None else doc)


class Port:
    """Test double for SimPort: one ``SimWorld.apply`` per call, recorded."""

    def __init__(self, world, route="sim-memory", now=NOW):
        self.world, self.route, self.now, self.calls = world, route, now, []

    def call(self, tool, args):
        self.calls.append((tool, json.loads(json.dumps(args))))
        return self.world.apply(c.TOOLS[tool], args, now=self.now)


def open_gate(**kw):
    base = dict(held=False, hold_reason="", stop_id=None, stop_at=None, revoked=frozenset(),
                config_digest="f" * 64, read_at=NOW)
    base.update(kw)
    return c.Gate(**base)


_IDS = iter(range(1, 10 ** 6))


def prop(world, action, params, **kw):
    spec = c.ACTIONS[action]
    base = dict(proposal_id="p%032x" % next(_IDS), action=action, params=params, target=params[spec.target_param],
                profile="sim-owner", route="sim-memory", lane="personal", evidence=("user",),
                created_at=NOW - timedelta(minutes=1), expires_at=NOW + timedelta(hours=1),
                world_digest=world.digest())
    base.update(kw)
    return c.Proposal(**base)


def consent(p, *, level=None, issued=None):
    level = level or p.spec.min_level
    if level in ("observe", "prepare"):
        return None, c.Decision.allow(p, level=level, via="none", approval_id=None, now=NOW)
    a = c.Approval.issue(p, actor=ACTOR, now=issued or NOW - timedelta(minutes=1))
    return a, c.Decision.allow(p, level=level, via="approval", approval_id=a.approval_id, now=NOW)


def run(world, p, *, port=None, gate=None, entry=None, level=None, issued=None, approval=_UNSET, decision=None,
        now=NOW):
    port = port or Port(world)
    a, d = consent(p, level=level, issued=issued) if decision is None else (None, decision)
    if approval is not _UNSET:
        a = approval
    reads = []

    def gate_fn():
        g = gate() if callable(gate) else (gate or open_gate())
        reads.append(g)
        return g

    out = flows.execute(world, p, seal.issue(d), port=port, gate=gate_fn, entry=entry or open_gate(), approval=a,
                        now=now)
    return out, port, reads


def fp(world, collection, ref):
    return c.fingerprint(world.snapshot()[collection][ref])


def happy(world):
    return {
        "task.create": {"task_ref": "task-9", "title": "Buy test batteries", "due_date": "2027-03-11"},
        "task.reschedule": {"task_ref": "task-7", "seen": fp(world, "tasks", "task-7"), "due_date": "2027-03-13"},
        "email.draft": {"draft_ref": "d-1", "to": ["sam@example.com", "lee@test.example"], "subject": "Trip notes",
                        "body": "Hi Sam,\nFictional notes for the test trip."},
        "document.organize": {"batch_ref": "b-1", "moves": [
            {"doc_ref": "doc-1", "seen": fp(world, "documents", "doc-1"), "to_folder": "Receipts"},
            {"doc_ref": "doc-2", "seen": fp(world, "documents", "doc-2"), "to_folder": "Travel"}]},
        "calendar.hold": {"hold_ref": "h-1", "start": "2027-03-10T14:00:00Z", "end": "2027-03-10T15:00:00Z",
                          "title": "Focus block"},
        "calendar.release": {"hold_ref": "h-old", "seen": fp(world, "calendar", "h-old")},
        "meeting.materials": {"meeting_ref": "m-1", "sources": ["doc-1", "doc-3"], "title": "Planning notes"},
        "delivery.track": {"shipment_ref": "s-1", "status": "shipped", "observed_at": "2027-03-09T14:00:00Z"},
        "return.track": {"return_ref": "r-1", "status": "label_ready", "observed_at": "2027-03-09T14:00:00Z"},
    }


def sensitive_params(world):
    snap = world.snapshot()
    return {
        "reservation.book": {"itinerary_ref": "stay-1", "offer_ref": "O-stay",
                             "terms_digest": c.Terms.from_doc(snap["offers"]["O-stay"]).digest()},
        "reservation.cancel": {"itinerary_ref": "stay-1", "booking_ref": "H1", "replacement_ref": None,
                               "terms_digest": c.Terms.from_doc(snap["reservations"]["H1"]["cancel_terms"]).digest()},
        "purchase.place": {"order_ref": "o-1", "offer_ref": "O-kit",
                           "terms_digest": c.Terms.from_doc(snap["offers"]["O-kit"]).digest()},
    }


def state_of(record):
    if record is None:
        return c.ABSENT
    return record["state"] if "state" in record else record["status"]


def changed_records(before, after):
    return {(name, ref) for name in W.RECORD_COLLECTIONS for ref in set(before[name]) | set(after[name])
            if before[name].get(ref) != after[name].get(ref)}


def child_env(tmp_path):
    home = tmp_path / "child-home"
    home.mkdir(exist_ok=True)
    return {"HOME": str(home), "TMPDIR": str(tmp_path), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(CORE), "LANG": "C.UTF-8"}


def bound(tmp_path, doc=None, *, config=True):
    path = tmp_path / "sim"
    sim = c.SimDir.open(path, create=True)
    with sim.locked():
        if config:
            sim.replace_json("config.json", {"schema": c.SCHEMA})
        world = W.SimWorld(seed() if doc is None else doc, sim=sim)
    return sim, world, path


def tree(path):
    return sorted((str(p.relative_to(path)), p.read_bytes() if p.is_file() else None) for p in path.rglob("*"))


# ---------------------------------------------------------------- the world: strict seed, snapshot, digest

def test_fixture_is_strict_fictional_and_its_snapshot_is_exact():
    raw = FIXTURE.read_bytes()
    doc = c.loads_strict(raw, limit=c.MAX_STORE_BYTES)
    assert b"@example.com" in raw and b"gmail" not in raw
    w = W.SimWorld(doc)
    snap = w.snapshot()
    assert set(snap) == set(W.SNAPSHOT_KEYS) == {
        "schema", "tasks", "drafts", "documents", "folders", "calendar", "materials", "shipments", "returns",
        "offers", "reservations", "orders", "faults"}
    assert snap == doc
    assert w.digest() == c.digest(snap)
    snap["tasks"]["task-7"]["title"] = "mutated"                    # a snapshot is a copy, never a handle
    assert w.snapshot() == doc and w.digest() == c.digest(doc)
    rec = w.lookup("tasks", "task-7")
    assert isinstance(rec, MappingProxyType) and rec["title"] == "Pack the test kit"
    with pytest.raises(TypeError):
        rec["title"] = "x"
    assert w.lookup("tasks", "task-404") is None
    assert w.lookup("offers", "O-stay")["amount_cents"] == 86100
    with pytest.raises(c.SimRefusal) as info:
        w.lookup("nowhere", "task-7")
    assert info.value.code == "malformed"


def _mut(fn):
    def make():
        doc = seed()
        fn(doc)
        return doc
    return make


BAD_SEEDS = {
    "not_a_mapping": lambda: ["schema"],
    "extra_key": _mut(lambda d: d.update(extra={})),
    "missing_key": _mut(lambda d: d.pop("faults")),
    "schema": _mut(lambda d: d.update(schema="ruby-sim/v0")),
    "float": _mut(lambda d: d["tasks"]["task-7"].update(due_date=1.5)),
    "bad_ref": _mut(lambda d: d["tasks"].update({"a..b": dict(d["tasks"]["task-7"])})),
    "task_done": _mut(lambda d: d["tasks"]["task-7"].update(state="done")),
    "task_extra": _mut(lambda d: d["tasks"]["task-7"].update(priority=1)),
    "sent_email": _mut(lambda d: d["drafts"]["d-old"].update(state="sent")),
    "real_recipient": _mut(lambda d: d["drafts"]["d-old"].update(to=["sam@gmail.com"])),
    "unknown_folder": _mut(lambda d: d["documents"]["doc-3"].update(folder="Archive")),
    "inbox_doc_filed_folder": _mut(lambda d: d["documents"]["doc-1"].update(folder="Receipts")),
    "deleted_doc": _mut(lambda d: d["documents"]["doc-1"].update(state="deleted")),
    "inbox_as_folder": _mut(lambda d: d["folders"].append("Inbox")),
    "duplicate_folder": _mut(lambda d: d["folders"].append("Travel")),
    "confirmed_hold": _mut(lambda d: d["calendar"]["h-old"].update(state="confirmed")),
    "non_canonical_time": _mut(lambda d: d["calendar"]["h-old"].update(start="2027-03-10T04:00:00-05:00")),
    "unknown_status": _mut(lambda d: d["shipments"]["s-1"].update(status="lost")),
    "paid_reservation": _mut(lambda d: d["reservations"]["H1"].update(state="paid")),
    "offer_extra": _mut(lambda d: d["offers"]["O-kit"].update(extra=1)),
    "offer_wrong_kind_terms": _mut(lambda d: d["reservations"]["H1"].update(cancel_terms=d["offers"]["O-kit"])),
    "material_bad_digest": _mut(lambda d: d["materials"].update(
        {"m-0": {"title": "x", "sources": ["doc-1"], "digest": "nope", "state": "prepared"}})),
    "fault_unknown_tool": _mut(lambda d: d["faults"]["apply_fail"].append("sim_email_send")),
    "fault_duplicate": _mut(lambda d: d["faults"]["lookup_unavailable"].extend(["H1", "H1"])),
}


@pytest.mark.parametrize("name", sorted(BAD_SEEDS))
def test_seed_validation_is_strict(name):
    with pytest.raises(c.SimRefusal) as info:
        W.SimWorld(BAD_SEEDS[name]())
    assert info.value.code == "malformed"


# ---------------------------------------------------------------- every lower-risk action, end to end

EXPECT = {
    "task.create": {"title": "Buy test batteries", "due_date": "2027-03-11", "state": "open"},
    "task.reschedule": {"title": "Pack the test kit", "due_date": "2027-03-13", "state": "open"},
    "email.draft": {"to": ["sam@example.com", "lee@test.example"], "subject": "Trip notes",
                    "body": "Hi Sam,\nFictional notes for the test trip.", "state": "draft"},
    "calendar.hold": {"start": "2027-03-10T14:00:00Z", "end": "2027-03-10T15:00:00Z", "title": "Focus block",
                      "state": "hold"},
    "calendar.release": {"start": "2027-03-10T09:00:00Z", "end": "2027-03-10T10:00:00Z",
                         "title": "Placeholder block", "state": "released"},
    "delivery.track": {"status": "shipped", "observed_at": "2027-03-09T14:00:00Z"},
    "return.track": {"status": "label_ready", "observed_at": "2027-03-09T14:00:00Z"},
}


def test_the_lane_covers_exactly_the_lower_risk_actions():
    assert set(happy(fresh())) == set(LOWER_RISK)
    assert not any(c.ACTIONS[a].sensitive for a in LOWER_RISK)


@pytest.mark.parametrize("action", LOWER_RISK)
def test_each_lower_risk_action_commits_once_reads_back_and_changes_only_its_records(action):
    w = fresh()
    before = w.snapshot()
    p = prop(w, action, happy(w)[action])
    out, port, reads = run(w, p)
    assert (out.status, out.code, out.action, out.ref, out.journal_seq) == ("simulated", "ok", action, p.target, 0)
    assert out.proposal_digest == p.digest()
    assert out.world_digest == w.digest() != p.world_digest
    assert [t for t, _ in port.calls] == [c.ACTIONS[action].tool] and len(reads) == 1
    after = w.snapshot()
    changed = changed_records(before, after)
    spec = c.ACTIONS[action]
    if action == "document.organize":
        assert changed == {("documents", "doc-1"), ("documents", "doc-2")}
        assert after["documents"]["doc-1"] == {"folder": "Receipts", "state": "filed"}
        assert after["documents"]["doc-2"] == {"folder": "Travel", "state": "filed"}
    else:
        assert changed == {(spec.state, p.target)}
    if action in EXPECT:
        assert after[spec.state][p.target] == EXPECT[action]
    if action == "meeting.materials":
        assert after["materials"]["m-1"] == {
            "title": "Planning notes", "sources": ["doc-1", "doc-3"], "state": "prepared",
            "digest": c.digest({"doc-1": before["documents"]["doc-1"], "doc-3": before["documents"]["doc-3"]})}
    for name, ref in changed:              # every change walks the frozen per-collection state machine
        assert c.transition_code(name, state_of(before[name].get(ref)), state_of(after[name][ref])) is None
    for name in ("reservations", "orders", "offers"):
        assert after[name] == before[name]


@pytest.mark.parametrize("action", LOWER_RISK)
def test_the_same_proposal_never_commits_twice(action):
    w = fresh()
    p = prop(w, action, happy(w)[action])
    assert run(w, p)[0].status == "simulated"
    digest = w.digest()
    out, port, _ = run(w, p)
    assert (out.status, out.code, port.calls) == ("refused", "stale", [])
    assert w.digest() == digest


def test_observe_level_tracking_runs_without_an_approval_but_ask_level_needs_one():
    w = fresh()
    p = prop(w, "delivery.track", happy(w)["delivery.track"])
    a, d = consent(p)
    assert a is None and d.via == "none"
    assert run(w, p)[0].status == "simulated"
    p = prop(w, "task.create", happy(w)["task.create"])
    none = c.Decision.allow(p, level="ask", via="none", approval_id=None, now=NOW)
    out, port, _ = run(w, p, decision=none, approval=None)
    assert (out.status, out.code, port.calls) == ("refused", "malformed", [])


# ---------------------------------------------------------------- action-specific safety

def test_email_is_only_ever_a_draft():
    assert all("send" not in t for t in c.TOOLS)
    assert {s for pair in c.TRANSITIONS["drafts"] for s in pair} == {c.ABSENT, "draft"}
    w = fresh()
    params = dict(happy(w)["email.draft"], draft_ref="d-old")            # a second save never overwrites
    before = w.snapshot()
    out, port, _ = run(w, prop(w, "email.draft", params))
    assert (out.status, out.code, len(port.calls)) == ("failed", "duplicate", 1)
    assert w.snapshot() == before
    pv = flows.preview(w, prop(w, "email.draft", happy(w)["email.draft"]), now=NOW)
    text = "\n".join(pv.lines())
    assert "not sent" in text and "draft" in text and pv.needs == "approval"


@pytest.mark.parametrize("moves,code", [
    ([{"doc_ref": "doc-404", "seen": "0" * 16, "to_folder": "Receipts"}], "changed"),        # unlisted document
    ([{"doc_ref": "doc-1", "seen": "0" * 16, "to_folder": "Receipts"}], "changed"),          # stale fingerprint
    ([{"doc_ref": "doc-1", "seen": "FP:doc-1", "to_folder": "Archive"}], "missing"),         # unknown folder
    ([{"doc_ref": "doc-3", "seen": "FP:doc-3", "to_folder": "Travel"}], "malformed"),        # already filed
    ([{"doc_ref": "doc-1", "seen": "FP:doc-1", "to_folder": "Receipts"},                     # all or nothing
      {"doc_ref": "doc-404", "seen": "0" * 16, "to_folder": "Travel"}], "changed"),
])
def test_document_organize_moves_only_the_listed_current_documents_all_or_nothing(moves, code):
    w = fresh()
    moves = [dict(m, seen=fp(w, "documents", m["seen"][3:]) if m["seen"].startswith("FP:") else m["seen"])
             for m in moves]
    before = w.snapshot()
    out, port, _ = run(w, prop(w, "document.organize", {"batch_ref": "b-2", "moves": moves}))
    assert (out.status, out.code, len(port.calls)) == ("failed", code, 1)
    assert w.snapshot() == before


@pytest.mark.parametrize("move", [
    {"doc_ref": "doc-1", "seen": "0" * 16, "to_folder": "inbox"},
    {"doc_ref": "doc-1", "seen": "0" * 16, "to_folder": "Receipts", "delete": True},
    {"doc_ref": "doc-1", "seen": "0" * 16},
])
def test_document_organize_has_no_delete_or_inbox_move(move):
    w = fresh()
    before = w.snapshot()
    assert w.apply("document.organize", {"batch_ref": "b-3", "moves": [move]}, now=NOW) == {
        "ok": False, "code": "malformed", "action": "document.organize", "ref": None, "state": None}
    with pytest.raises(c.SimRefusal):
        prop(w, "document.organize", {"batch_ref": "b-3", "moves": [move]})
    assert w.snapshot() == before


def test_calendar_holds_stay_tentative_and_release_only_once():
    assert c.TRANSITIONS["calendar"] == frozenset({(c.ABSENT, "hold"), ("hold", "released")})
    w = fresh()
    first = happy(w)["calendar.release"]
    assert run(w, prop(w, "calendar.release", first))[0].status == "simulated"
    out = run(w, prop(w, "calendar.release", first))[0]                               # old fingerprint
    assert (out.status, out.code) == ("failed", "changed")
    out = run(w, prop(w, "calendar.release", {"hold_ref": "h-old", "seen": fp(w, "calendar", "h-old")}))[0]
    assert (out.status, out.code) == ("failed", "malformed")                          # released is final
    hold = dict(happy(w)["calendar.hold"], hold_ref="h-old")
    assert run(w, prop(w, "calendar.hold", hold))[0].code == "duplicate"              # never re-opened
    past = dict(happy(w)["calendar.hold"], start="2027-03-09T14:00:00Z", end="2027-03-09T14:30:00Z")
    out, port, _ = run(w, prop(w, "calendar.hold", past))
    assert (out.status, out.code, port.calls) == ("refused", "past_deadline", [])
    assert w.apply("calendar.hold", past, now=NOW)["code"] == "past_deadline"          # vendor side agrees
    assert {r["state"] for r in w.snapshot()["calendar"].values()} <= {"hold", "released"}


def test_tasks_create_once_and_reschedule_only_the_current_record_into_the_future():
    w = fresh()
    dup = dict(happy(w)["task.create"], task_ref="task-7")
    assert run(w, prop(w, "task.create", dup))[0].code == "duplicate"
    gone = {"task_ref": "task-404", "seen": "0" * 16, "due_date": "2027-03-13"}
    assert run(w, prop(w, "task.reschedule", gone))[0].code == "missing"
    stale = dict(happy(w)["task.reschedule"], seen="0" * 16)
    assert run(w, prop(w, "task.reschedule", stale))[0].code == "changed"
    past = dict(happy(w)["task.reschedule"], due_date="2027-03-08")
    out, port, _ = run(w, prop(w, "task.reschedule", past))
    assert (out.status, out.code, port.calls) == ("refused", "past_deadline", [])
    assert w.apply("task.reschedule", past, now=NOW)["code"] == "past_deadline"
    today = dict(happy(w)["task.reschedule"], due_date="2027-03-09")
    assert run(w, prop(w, "task.reschedule", today))[0].status == "simulated"
    undated = {"task_ref": "task-10", "title": "Someday item", "due_date": None}
    assert run(w, prop(w, "task.create", undated))[0].status == "simulated"
    assert w.snapshot()["tasks"]["task-10"]["due_date"] is None


def test_meeting_materials_need_every_source_and_bind_their_digest():
    w = fresh()
    out = run(w, prop(w, "meeting.materials", {"meeting_ref": "m-2", "sources": ["doc-1", "doc-404"],
                                               "title": "Notes"}))[0]
    assert (out.status, out.code) == ("failed", "changed")
    assert "m-2" not in w.snapshot()["materials"]


@pytest.mark.parametrize("collection,action,refkey,steps", [
    ("shipments", "delivery.track", "shipment_ref", [
        ("s-1", "shipped", "2027-03-09T10:00:00Z", None),
        ("s-1", "delivered", "2027-03-09T11:00:00Z", None),             # skipping forward is allowed
        ("s-1", "shipped", "2027-03-09T12:00:00Z", "stale"),            # regression
        ("s-1", "delivered", "2027-03-09T12:00:00Z", "stale"),          # repeat
        ("s-2", "exception", "2027-03-09T12:00:00Z", "malformed"),      # an exception needs a known shipment
        ("s-2", "ordered", "2027-03-09T12:00:00Z", None),
        ("s-2", "shipped", "2027-03-09T11:59:59Z", "stale"),            # older observation
        ("s-2", "shipped", "2027-03-09T15:10:00Z", "malformed"),        # observed in the future
        ("s-2", "exception", "2027-03-09T12:30:00Z", None),
    ]),
    ("returns", "return.track", "return_ref", [
        ("r-1", "in_transit", "2027-03-09T10:00:00Z", None),
        ("r-1", "label_ready", "2027-03-09T11:00:00Z", "stale"),
        ("r-1", "refunded", "2027-03-09T11:00:00Z", None),
        ("r-1", "rejected", "2027-03-09T12:00:00Z", "stale"),            # terminal is final
    ]),
])
def test_tracking_is_monotonic_status_ingestion(collection, action, refkey, steps):
    w = fresh()
    for ref, status, observed, code in steps:
        before = w.snapshot()
        res = w.apply(action, {refkey: ref, "status": status, "observed_at": observed}, now=NOW)
        if code is None:
            assert res == {"ok": True, "code": "ok", "action": action, "ref": ref,
                           "state": {"status": status, "observed_at": observed}}
        else:
            assert (res["ok"], res["code"], res["state"]) == (False, code, None)
            assert w.snapshot() == before


def test_collections_are_bounded_store_full_not_malformed():
    doc = seed()
    doc["tasks"] = {f"t-{i}": {"title": f"Item {i}", "due_date": None, "state": "open"} for i in range(c.MAX_KEYS)}
    w = fresh(doc)
    res = w.apply("task.create", {"task_ref": "t-x", "title": "One more", "due_date": None}, now=NOW)
    assert (res["ok"], res["code"]) == (False, "store_full")
    assert "t-x" not in w.snapshot()["tasks"]


# ---------------------------------------------------------------- commit order: every refusal calls nothing

def _reschedule(w):
    return prop(w, "task.reschedule", happy(w)["task.reschedule"])


def test_commit_refusals_call_nothing_and_change_nothing():
    cases = {}
    w = fresh()
    p = _reschedule(w)
    cases["not_approval"] = run(w, p, approval="yes")
    other = _reschedule(w)
    a, d = consent(other)
    cases["malformed:other_decision"] = run(w, p, decision=d, approval=a)
    mine = consent(p)[0]                                  # a valid approval for p, decision bound elsewhere
    cases["malformed:decision_for_other"] = run(w, p, approval=mine, decision=c.Decision.allow(
        other, level="ask", via="approval", approval_id=mine.approval_id, now=NOW))
    cases["malformed:approval_mismatch"] = run(w, p, approval=consent(_reschedule(w))[0])
    a1, a2 = consent(p)[0], consent(p)[0]                 # two approvals for p: the decision names a1
    cases["malformed:approval_id_mismatch"] = run(w, p, approval=a2, decision=c.Decision.allow(
        p, level="ask", via="approval", approval_id=a1.approval_id, now=NOW))
    cases["malformed:no_approval"] = run(w, p, approval=None)
    cases["malformed:level_below_min"] = run(w, p, decision=c.Decision.allow(
        p, level="prepare", via="none", approval_id=None, now=NOW), approval=None)
    cases["malformed:routine_via_at_ask"] = run(w, p, decision=c.Decision.allow(
        p, level="ask", via="routine", approval_id=None, now=NOW), approval=None)
    cases["revoked:refused_decision"] = run(w, p, decision=c.Decision.refuse(p, "revoked", level="ask", now=NOW))
    cases["wrong_route"] = run(w, p, port=Port(w, route="sim-registry"))
    cases["held"] = run(w, p, gate=open_gate(held=True, hold_reason="held"))
    cases["stopped"] = run(w, p, gate=open_gate(stop_id="s0123456789abcdef", stop_at=NOW - timedelta(seconds=30)))
    cases["revoked"] = run(w, p, gate=open_gate(revoked=frozenset({"target:task-7"})))
    cases["expired"] = run(w, p, now=NOW + timedelta(hours=2))
    cases["changed"] = run(w, p, entry=open_gate(config_digest="e" * 64))
    cases["needs_fresh_approval"] = run(w, p, level="restricted", issued=NOW - timedelta(minutes=11))
    book = prop(w, "reservation.book", sensitive_params(w)["reservation.book"])
    offer = c.Terms.from_doc(w.snapshot()["offers"]["O-stay"])
    consented = c.Approval.issue(book, actor=ACTOR, now=NOW, terms=offer)          # otherwise a valid commit
    cases["malformed:sensitive_action"] = run(w, book, approval=consented, decision=c.Decision.allow(
        book, level="restricted", via="approval", approval_id=consented.approval_id, now=NOW))
    before = w.snapshot()
    for name, (out, port, _reads) in cases.items():
        assert (out.status, out.code) == ("refused", name.split(":")[0]), name
        assert port.calls == [], name
        assert out.journal_seq == 0
    assert w.snapshot() == before
    fresh_ok = run(w, p, level="restricted", issued=NOW - timedelta(minutes=9))[0]       # fresh enough: commits
    assert fresh_ok.status == "simulated"
    stale_out, port, _ = run(w, _reschedule(fresh()))
    assert (stale_out.status, stale_out.code, port.calls) == ("refused", "stale", [])


def test_commit_order_first_failing_check_wins():
    w = fresh()
    p = _reschedule(w)
    run(w, prop(w, "task.create", happy(w)["task.create"]))         # the world moved: p is now stale too
    held = open_gate(held=True, hold_reason="held")
    combos = [
        (dict(port=Port(w, route="sim-registry"), gate=held), "wrong_route"),
        (dict(gate=held, entry=open_gate(config_digest="e" * 64)), "held"),
        (dict(gate=open_gate(revoked=frozenset({"all"})), now=NOW + timedelta(hours=2)), "revoked"),
        (dict(now=NOW + timedelta(hours=2)), "expired"),
        (dict(entry=open_gate(config_digest="e" * 64)), "changed"),
        (dict(level="restricted", issued=NOW - timedelta(minutes=30)), "stale"),
    ]
    for kw, code in combos:
        out, port, _ = run(w, p, **kw)
        assert (out.code, port.calls) == (code, []), code
    order = [code for code in c.COMMIT_ORDER if code in {k for _, k in combos}]
    assert order == [k for _, k in combos]


def test_the_gate_is_read_fresh_once_immediately_before_the_port_call():
    w = fresh()
    p = _reschedule(w)
    events = []

    class Watch(Port):
        def call(self, tool, args):
            events.append("port")
            return super().call(tool, args)

    def gate():
        events.append("gate")
        return open_gate()

    out, _, reads = run(w, p, port=Watch(w), gate=gate)
    assert out.status == "simulated" and events == ["gate", "port"] and len(reads) == 1


def test_durable_gate_changes_after_entry_refuse_before_the_port_call(tmp_path):
    sim, w, _ = bound(tmp_path)
    clock = lambda: NOW                                                 # noqa: E731
    gate = lambda: c.read_gate(sim, now=clock())                        # noqa: E731
    results = {}
    for name, act in [
        ("held", lambda p: c.set_hold(sim, now=NOW)),
        ("revoked", lambda p: c.latch_revocation(sim, "proposal:" + p.proposal_id, now=NOW)),
        ("changed", lambda p: sim.replace_json("config.json", {"schema": c.SCHEMA, "policy": 2})),
        ("stopped", lambda p: c.set_stop(sim, now=NOW)),
    ]:
        p = _reschedule(w)
        entry = c.read_gate(sim, now=NOW)
        assert not entry.held and entry.stop_at is None
        with sim.locked():
            act(p)
            results[name] = run(w, p, gate=gate, entry=entry)
            c.clear_hold(sim)
    before = w.snapshot()
    for name, (out, port, reads) in results.items():
        assert (out.status, out.code, port.calls) == ("refused", name, []), name
        assert len(reads) == 1
    assert w.snapshot() == before


# ---------------------------------------------------------------- faults and misbehaving ports: never guess

def test_injected_port_failure_changes_nothing():
    doc = seed()
    doc["faults"]["apply_fail"] = ["sim_task_create"]
    w = fresh(doc)
    before = w.snapshot()
    out, port, _ = run(w, prop(w, "task.create", happy(w)["task.create"]))
    assert (out.status, out.code, len(port.calls)) == ("failed", "port_failed", 1)
    assert w.snapshot() == before


def test_lost_response_is_read_back_and_never_resubmitted():
    """The lost answer is settled by a read-only lookup (the task is there exactly
    as requested), so the run reports ``simulated``; the call is never made again."""
    doc = seed()
    doc["faults"]["response_lost"] = ["sim_task_create"]
    w = fresh(doc)
    p = prop(w, "task.create", happy(w)["task.create"])
    out, port, _ = run(w, p)
    assert (out.status, out.code, len(port.calls)) == ("simulated", "ok", 1)
    assert w.lookup("tasks", "task-9")["title"] == "Buy test batteries"     # it did happen at the vendor
    again, port2, _ = run(w, p)
    assert (again.status, again.code, port2.calls) == ("refused", "stale", [])
    retry, port3, _ = run(w, prop(w, "task.create", happy(w)["task.create"]))
    assert (retry.status, retry.code, len(port3.calls)) == ("failed", "duplicate", 1)
    assert list(w.snapshot()["tasks"]).count("task-9") == 1


def test_unavailable_read_back_is_unknown():
    doc = seed()
    doc["faults"]["lookup_unavailable"] = ["task-9"]
    w = fresh(doc)
    out, port, _ = run(w, prop(w, "task.create", happy(w)["task.create"]))
    assert (out.status, out.code, len(port.calls)) == ("unknown", "uncertain", 1)
    with pytest.raises(c.SimRefusal) as info:
        w.lookup("tasks", "task-9")
    assert info.value.code == "uncertain"
    assert "task-9" in w.snapshot()["tasks"]


class Raising(Port):
    def call(self, tool, args):
        super().call(tool, args)
        raise OSError("connection reset")


class HostError(Port):
    def call(self, tool, args):
        super().call(tool, args)
        return {"error": "tool failed"}


class Liar(Port):
    def call(self, tool, args):
        res = super().call(tool, args)
        return dict(res, state=dict(res["state"], due_date="2027-12-31"))


class WrongRef(Port):
    def call(self, tool, args):
        return dict(super().call(tool, args), ref="task-8")


class SilentChange(Port):
    def call(self, tool, args):
        super().call(tool, args)
        return {"ok": False, "code": "port_failed", "action": None, "ref": None, "state": None}


class Ignores(Port):
    def call(self, tool, args):
        self.calls.append((tool, args))
        return {"ok": True, "code": "ok", "action": "task.reschedule", "ref": "task-7",
                "state": {"title": "Pack the test kit", "due_date": "2027-03-13", "state": "open"}}


class LostBeforeTheVendor(Port):
    def call(self, tool, args):
        self.calls.append((tool, args))
        raise OSError("connection reset before the vendor saw it")


@pytest.mark.parametrize("cls", [Liar, WrongRef, SilentChange, Ignores])
def test_a_misbehaving_port_yields_unknown_never_a_false_success(cls):
    w = fresh()
    p = _reschedule(w)
    out, port, _ = run(w, p, port=cls(w))
    assert (out.status, out.code, len(port.calls)) == ("unknown", "uncertain", 1)


@pytest.mark.parametrize("cls, want", [(Raising, ("simulated", "ok")), (HostError, ("simulated", "ok")),
                                       (LostBeforeTheVendor, ("failed", "missing"))])
def test_a_lost_or_garbled_answer_is_settled_by_read_back_never_resubmitted(cls, want):
    """A lost or unreadable answer is settled read-only against the records as
    they were just before the call: the exact requested change is there -> ``simulated``; nothing changed ->
    ``failed``/``missing``. The port is never called again (an unreadable vendor stays ``unknown``: above)."""
    w = fresh()
    p = _reschedule(w)
    before = w.snapshot()
    out, port, _ = run(w, p, port=cls(w))
    assert (out.status, out.code, len(port.calls)) == (*want, 1)
    assert (w.snapshot() == before) is (want[0] == "failed")


def test_a_non_port_is_refused_before_any_call():
    w = fresh()
    p = _reschedule(w)

    class NoRoute:
        calls = []

        def call(self, tool, args):
            self.calls.append(tool)
            return w.apply(c.TOOLS[tool], args, now=NOW)

    out, port, _ = run(w, p, port=NoRoute())
    assert (out.status, out.code, port.calls) == ("refused", "malformed", [])


# ---------------------------------------------------------------- previews: pure, exact, bounded

def _all_proposals(w):
    params = {**happy(w), **sensitive_params(w)}
    return {a: prop(w, a, v) for a, v in params.items()}


def test_preview_is_pure_and_renders_every_action_within_bounds(tmp_path):
    sim, w, path = bound(tmp_path)
    files, digest, snap = tree(path), w.digest(), w.snapshot()
    proposals = _all_proposals(w)
    assert set(proposals) == set(c.ACTIONS) - {"purchase.cancel"}
    for action, p in proposals.items():
        pv = flows.preview(w, p, now=NOW)
        assert type(pv) is c.Preview and pv.action == action and pv.proposal_digest == p.digest()
        lines = pv.lines()
        assert lines[-1] == c.SIM_FOOTER and all(len(x) <= c.MAX_LINE for x in lines)
        assert lines[0].startswith(f"Simulated {action}: ") and pv.changes
        if action in c.SENSITIVE:
            assert pv.needs == "fresh_approval" and pv.terms is not None
            assert pv.terms.digest() == p.params["terms_digest"]
            assert any(x.startswith("Recovery 1: ") for x in lines)
        else:
            assert pv.terms is None
            assert pv.needs == ("none" if c.ACTIONS[action].min_level in ("observe", "prepare") else "approval")
    assert tree(path) == files and w.digest() == digest and w.snapshot() == snap


def test_preview_shows_exact_before_and_after():
    w = fresh()
    pv = flows.preview(w, prop(w, "task.reschedule", happy(w)["task.reschedule"]), now=NOW)
    assert "  due date: 2027-03-12 -> 2027-03-13" in pv.lines()
    pv = flows.preview(w, prop(w, "document.organize", happy(w)["document.organize"]), now=NOW)
    assert [(ch.before, ch.after) for ch in pv.changes] == [("doc-1 in inbox", "doc-1 in Receipts"),
                                                         ("doc-2 in inbox", "doc-2 in Travel")]
    pv = flows.preview(w, prop(w, "calendar.hold", happy(w)["calendar.hold"]), now=NOW)
    assert "no invitations" in pv.summary
    pv = flows.preview(w, prop(w, "reservation.book", sensitive_params(w)["reservation.book"]), now=NOW)
    text = "\n".join(pv.lines())
    assert "USD 861.00" in text and "(exclusive)" in text and "Needs: a fresh approval" in text


def test_preview_refuses_what_the_commit_would_refuse():
    w = fresh()
    p = _reschedule(w)
    expired = prop(w, "task.create", happy(w)["task.create"], expires_at=NOW + timedelta(minutes=1))
    stale_seen = prop(w, "task.reschedule", dict(happy(w)["task.reschedule"], seen="0" * 16))
    changed_terms = prop(w, "reservation.book", dict(sensitive_params(w)["reservation.book"], terms_digest="9" * 64))
    run(w, prop(w, "task.create", happy(w)["task.create"]))
    cases = [
        (lambda: flows.preview(w, p, now=NOW), "stale"),
        (lambda: flows.preview(w, prop(w, "task.create", happy(w)["task.create"]), now=NOW), "duplicate"),
        (lambda: flows.preview(fresh(), expired, now=NOW + timedelta(minutes=2)), "expired"),
        (lambda: flows.preview(w, replace(stale_seen, world_digest=w.digest()), now=NOW), "changed"),
        (lambda: flows.preview(w, replace(changed_terms, world_digest=w.digest()), now=NOW), "terms_changed"),
        (lambda: flows.preview(w, "not a proposal", now=NOW), "malformed"),
    ]
    for fn, code in cases:
        with pytest.raises(c.SimRefusal) as info:
            fn()
        assert info.value.code == code


# ---------------------------------------------------------------- vendor side of transactions

def test_vendor_side_bookings_are_idempotent_by_transaction_identity():
    w = fresh()
    sp = sensitive_params(w)
    book = sp["reservation.book"]
    res = w.apply("reservation.book", book, now=NOW)
    vref = c.vendor_ref("reservation.book", c.txn_key("reservation.book", "stay-1", book["terms_digest"]))
    assert (res["ok"], res["ref"], res["state"]["state"]) == (True, vref, "confirmed")
    ct = c.Terms.from_doc(res["state"]["cancel_terms"])
    assert (ct.amount_cents, ct.penalty_cents, ct.refundable, ct.quoted_at) == (86100, 0, True, NOW)
    assert ct.free_cancel_open(NOW) and ct.fresh(NOW)
    assert c.dumps(w.lookup("reservations", vref)) == c.dumps(res["state"])
    assert w.apply("reservation.book", book, now=NOW)["code"] == "duplicate"
    assert w.apply("reservation.book", dict(book, terms_digest="9" * 64), now=NOW)["code"] == "terms_changed"
    assert w.apply("reservation.book", book, now=NOW + timedelta(hours=3))["code"] == "expired"
    assert w.apply("reservation.book", dict(book, offer_ref="O-kit"), now=NOW)["code"] == "malformed"
    assert w.apply("reservation.book", dict(book, offer_ref="O-none"), now=NOW)["code"] == "missing"
    cancel = sp["reservation.cancel"]
    assert w.apply("reservation.cancel", dict(cancel, replacement_ref="bk-00000000000000000000"),
                   now=NOW)["code"] == "replacement_unconfirmed"
    assert w.apply("reservation.cancel", dict(cancel, itinerary_ref="stay-2"), now=NOW)["code"] == "wrong_target"
    assert w.apply("reservation.cancel", dict(cancel, terms_digest="9" * 64), now=NOW)["code"] == "terms_changed"
    done = w.apply("reservation.cancel", dict(cancel, replacement_ref=vref), now=NOW)
    assert (done["ok"], done["ref"], done["state"]["state"]) == (True, "H1", "cancelled")
    assert w.apply("reservation.cancel", dict(cancel, replacement_ref=vref), now=NOW)["code"] == "malformed"
    place = sp["purchase.place"]
    res = w.apply("purchase.place", place, now=NOW)
    oref = c.vendor_ref("purchase.place", c.txn_key("purchase.place", "o-1", place["terms_digest"]))
    assert (res["ref"], res["state"]["state"], res["state"]["order_ref"]) == (oref, "placed", "o-1")
    ct = c.Terms.from_doc(res["state"]["cancel_terms"])
    assert (ct.refundable, ct.penalty_cents, ct.amount_cents) == (False, 2499, 2499)      # non-refundable
    pc = {"order_ref": oref, "terms_digest": ct.digest()}
    pv = flows.preview(w, prop(w, "purchase.cancel", pc), now=NOW)
    assert pv.needs == "fresh_approval" and pv.terms.digest() == ct.digest()
    assert w.apply("purchase.cancel", pc, now=NOW)["state"]["state"] == "cancelled"
    assert c.check_tool_result(w.apply("sim_nope", {}, now=NOW))["code"] == "not_simulable"


# ---------------------------------------------------------------- durable storage

def test_bound_world_persists_only_under_the_lock_and_reloads_exactly(tmp_path):
    path = tmp_path / "sim"
    sim = c.SimDir.open(path, create=True)
    with pytest.raises(RuntimeError):
        W.SimWorld(seed(), sim=sim)
    assert not (path / "world.json").exists()
    with pytest.raises(c.SimRefusal) as info:
        W.SimWorld.load(sim)
    assert info.value.code == "missing"
    with sim.locked():
        w = W.SimWorld(seed(), sim=sim)
    assert (path / "world.json").read_bytes() == c.dumps(w.snapshot(), limit=c.MAX_STORE_BYTES)
    from ruby.missions import permissions
    assert permissions.check_file(path / "world.json", private=True)
    if os.name != "nt":
        assert stat.S_IMODE((path / "world.json").stat().st_mode) == 0o600
    assert W.SimWorld.load(c.SimDir.open(path)).digest() == w.digest()
    assert W.SimWorld(seed(), sim=sim).digest() == w.digest()                 # idempotent re-init
    other = seed()
    other["tasks"].pop("task-8")
    with pytest.raises(c.SimRefusal) as info:
        W.SimWorld(other, sim=sim)                                            # never clobbers durable state
    assert info.value.code == "changed"


def test_bound_world_never_changes_without_the_lock_and_refusals_write_nothing(tmp_path):
    sim, w, path = bound(tmp_path)
    files, digest = tree(path), w.digest()
    params = happy(w)["task.create"]
    with pytest.raises(RuntimeError):
        w.apply("task.create", params, now=NOW)
    assert tree(path) == files and w.digest() == digest
    with sim.locked():
        assert w.apply("task.create", dict(params, task_ref="task-7"), now=NOW)["code"] == "duplicate"
    assert tree(path) == files
    with sim.locked():
        out = run(w, prop(w, "task.create", params))[0]
    assert out.status == "simulated"
    reloaded = W.SimWorld.load(c.SimDir.open(path))
    assert reloaded.digest() == out.world_digest == w.digest()
    assert reloaded.lookup("tasks", "task-9")["title"] == "Buy test batteries"


def test_a_damaged_world_file_fails_closed(tmp_path):
    sim, w, path = bound(tmp_path)
    doc = json.loads((path / "world.json").read_bytes())
    doc["drafts"]["d-old"]["state"] = "sent"
    with open(path / "world.json", "w") as fh:                       # keeps the private mode and single link
        fh.write(json.dumps(doc))
    with pytest.raises(c.SimRefusal) as info:
        W.SimWorld.load(sim)
    assert info.value.code == "malformed"
    with pytest.raises(c.SimRefusal) as info:
        w.lookup("tasks", "task-7")
    assert info.value.code == "uncertain"
    with sim.locked():
        assert w.apply("task.create", happy(fresh())["task.create"], now=NOW)["code"] == "port_failed"
    with pytest.raises(c.SimRefusal):
        w.digest()
    os.unlink(path / "world.json")
    with pytest.raises(c.SimRefusal) as info:
        w.lookup("tasks", "task-7")
    assert info.value.code == "uncertain"


# ---------------------------------------------------------------- cross-process races and crashes

CHILD = textwrap.dedent("""
    import json, os, sys
    from datetime import datetime, timedelta, timezone
    from rubysim import contract as c, flows, seal, world as W

    NOW = datetime(2027, 3, 9, 15, 0, tzinfo=timezone.utc)
    ACTOR = c.Actor(profile="sim-owner", channel="cli", user_id="owner-1")
    mode, path, arg = sys.argv[1], sys.argv[2], sys.argv[3]
    sim = c.SimDir.open(path)

    class Port:
        route = "sim-memory"
        def __init__(self, world):
            self.world = world
        def call(self, tool, args):
            return self.world.apply(c.TOOLS[tool], args, now=NOW)

    def gate():
        return c.read_gate(sim, now=NOW)

    if mode == "crash":
        world = W.SimWorld.load(sim)
        if arg == "replace":
            from ruby import win_io
            win_io.replace = lambda *a, **k: os._exit(78)   # the one rename call, on every platform
        else:
            W._checkpoint = lambda name: os._exit(77) if name == arg else None
        with sim.locked():
            world.apply("task.create", {"task_ref": "task-9", "title": "Buy test batteries",
                                        "due_date": "2027-03-11"}, now=NOW)
        print("survived", flush=True)
        sys.exit(0)

    world = W.SimWorld.load(sim)                       # loaded BEFORE the other process commits
    if mode == "race":
        params = {"task_ref": "task-7", "seen": c.fingerprint(world.snapshot()["tasks"]["task-7"]),
                  "due_date": arg}
        p = c.Proposal(proposal_id=c.new_id("p"), action="task.reschedule", params=params, target="task-7",
                       profile="sim-owner", route="sim-memory", lane="personal", evidence=("user",),
                       created_at=NOW - timedelta(minutes=1), expires_at=NOW + timedelta(hours=1),
                       world_digest=world.digest())
        a = c.Approval.issue(p, actor=ACTOR, now=NOW - timedelta(minutes=1))
        d = seal.issue(c.Decision.allow(p, level="ask", via="approval", approval_id=a.approval_id, now=NOW))
        entry = gate()
    print("ready", flush=True)
    sys.stdin.readline()
    with sim.locked(timeout=20):
        if mode == "race":
            out = flows.execute(world, p, d, port=Port(world), gate=gate, entry=entry, approval=a, now=NOW)
            print(json.dumps(out.to_doc()), flush=True)
        else:
            res = world.apply("task.create", {"task_ref": arg, "title": "Child item", "due_date": None}, now=NOW)
            print(json.dumps(res), flush=True)
""")


def spawn(tmp_path, mode, path, arg):
    return subprocess.Popen([sys.executable, "-B", "-c", CHILD, mode, str(path), arg], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=child_env(tmp_path),
                            cwd=str(tmp_path), text=True)


def finish(child):
    out, err = child.communicate(timeout=60)
    return child.returncode, out, err


def test_two_processes_racing_on_one_task_commit_exactly_once(tmp_path):
    sim, w, path = bound(tmp_path)
    kids = [spawn(tmp_path, "race", path, d) for d in ("2027-03-13", "2027-03-14")]
    try:
        for k in kids:
            assert k.stdout.readline().strip() == "ready"
        for k in kids:
            k.stdin.write("go\n")
            k.stdin.flush()
        results = [finish(k) for k in kids]
    finally:
        for k in kids:
            if k.poll() is None:
                k.kill()
    assert [r[0] for r in results] == [0, 0], [r[2] for r in results]
    docs = [json.loads(r[1].strip().splitlines()[-1]) for r in results]
    assert sorted((d["status"], d["code"]) for d in docs) == [("refused", "stale"), ("simulated", "ok")]
    winner = next(i for i, d in enumerate(docs) if d["status"] == "simulated")
    final = W.SimWorld.load(c.SimDir.open(path))
    assert final.snapshot()["tasks"]["task-7"]["due_date"] == ("2027-03-13", "2027-03-14")[winner]
    assert final.digest() == docs[winner]["world_digest"]


def test_a_stale_in_memory_world_never_loses_another_process_change(tmp_path):
    sim, w, path = bound(tmp_path)
    kid = spawn(tmp_path, "lost", path, "task-b")
    try:
        assert kid.stdout.readline().strip() == "ready"
        with sim.locked():                                           # this process commits first
            assert w.apply("task.create", {"task_ref": "task-a", "title": "Parent item", "due_date": None},
                           now=NOW)["ok"]
        kid.stdin.write("go\n")
        kid.stdin.flush()
        code, out, err = finish(kid)
    finally:
        if kid.poll() is None:
            kid.kill()
    assert code == 0, err
    assert json.loads(out.strip().splitlines()[-1])["ok"] is True
    tasks = W.SimWorld.load(c.SimDir.open(path)).snapshot()["tasks"]
    assert {"task-a", "task-b", "task-7", "task-8"} <= set(tasks)
    assert w.lookup("tasks", "task-b")["title"] == "Child item"          # readers re-sync from disk


@pytest.mark.parametrize("point,applied", [("before_persist", False), ("replace", False), ("persisted", True)])
def test_a_crash_mid_commit_leaves_the_old_or_the_new_world_never_a_torn_or_doubled_one(tmp_path, point, applied):
    sim, w, path = bound(tmp_path)
    original = (path / "world.json").read_bytes()
    p = prop(w, "task.create", happy(w)["task.create"])                # built before the crash
    code, out, err = finish(spawn(tmp_path, "crash", path, point))
    assert code == (78 if point == "replace" else 77), err
    assert "survived" not in out
    reopened = c.SimDir.open(path)                                       # crash leftovers never block a reopen
    if point == "replace":
        assert any(n.startswith(".tmp-world.json") for n in os.listdir(path))
    with reopened.locked(timeout=2):                                     # the crashed holder released the lock
        world = W.SimWorld.load(reopened)
        assert ("task-9" in world.snapshot()["tasks"]) is applied
        assert ((path / "world.json").read_bytes() == original) is not applied
        out, port, _ = run(world, p)
    if applied:
        assert (out.status, out.code, port.calls) == ("refused", "stale", [])     # never applied twice
        with reopened.locked():
            again = run(world, prop(world, "task.create", happy(world)["task.create"]))[0]
        assert (again.status, again.code) == ("failed", "duplicate")
    else:
        assert out.status == "simulated"
    assert list(W.SimWorld.load(c.SimDir.open(path)).snapshot()["tasks"]).count("task-9") == 1
