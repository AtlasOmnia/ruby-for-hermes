"""Ruby Beta 9: autonomy levels, routine rules, consent admission, actor binding, revocation and replay.

Everything is fictional and simulated. ``rubysim.autonomy`` must fail closed on stale, changed, revoked, replayed,
ambiguous, wrong actor/target/profile/route, STOP/HOLD, malformed or missing data, in the frozen ``ADMIT_ORDER``
(first failing check wins), and must never read proactivity (intensity, steering, offers, model text).
"""
from __future__ import annotations

import ast
import inspect
import json
import subprocess
import sys
import textwrap
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from rubysim import contract as c

CORE = Path(__file__).resolve().parents[1]
FIX = CORE / "tests" / "fixtures" / "b9"
UTC = timezone.utc
NOW = datetime(2027, 3, 9, 15, 0, tzinfo=UTC)
WORLD = "e" * 64
OWNER = c.Actor("sim-owner", "cli", "owner-1")
INTRUDER = c.Actor("sim-owner", "cli", "intruder-9")


def B():
    from rubysim import autonomy
    return autonomy


# ---------------------------------------------------------------- fixtures (fictional)

PARAMS = {
    "task.create": {"task_ref": "task-7", "title": "Pack the test kit", "due_date": "2027-03-10"},
    "task.reschedule": {"task_ref": "task-7", "seen": "0123456789abcdef", "due_date": "2027-03-11"},
    "email.draft": {"draft_ref": "d-1", "to": ["sam@example.com"], "subject": "Draft for review",
                    "body": "Hi Sam,\nThis is a fictional draft."},
    "calendar.hold": {"hold_ref": "h-1", "start": "2027-03-10T14:00:00Z", "end": "2027-03-10T15:00:00Z",
                      "title": "Focus block"},
    "meeting.materials": {"meeting_ref": "m-1", "sources": ["doc-1", "doc-2"], "title": "Planning notes"},
    "delivery.track": {"shipment_ref": "s-1", "status": "shipped", "observed_at": "2027-03-09T14:00:00Z"},
    "return.track": {"return_ref": "r-1", "status": "label_ready", "observed_at": "2027-03-09T14:00:00Z"},
    "reservation.book": {"itinerary_ref": "stay-1", "offer_ref": "H2", "terms_digest": "a" * 64},
    "purchase.place": {"order_ref": "o-1", "offer_ref": "P1", "terms_digest": "c" * 64},
}


def terms(**kw):
    base = dict(
        terms_id="H2-q1", kind="reservation", vendor="harborview-test-inn",
        item={"property_ref": "harborview-test-inn", "check_in": "2027-03-14", "check_out": "2027-03-17",
              "room": "two_queen", "occupancy": {"adults": 2, "children": 0, "rooms": 1}},
        amount_cents=86100, currency="USD", taxes_included=True, refundable=True,
        cancel_deadline=datetime(2027, 3, 12, 23, 0, tzinfo=UTC), penalty_cents=0,
        recovery=("Look up booking by reference in the simulated vendor.",),
        quoted_at=NOW - timedelta(minutes=5), valid_until=NOW + timedelta(hours=2))
    base.update(kw)
    return c.Terms(**base)


def proposal(action="task.create", **kw):
    params = dict(PARAMS[action])
    params.update(kw.pop("params", {}))
    spec = c.ACTIONS[action]
    base = dict(proposal_id="p" + "1" * 32, action=action, params=params, target=params[spec.target_param],
                profile="sim-owner", route="sim-memory", lane="personal", evidence=("user",),
                created_at=NOW - timedelta(minutes=1), expires_at=NOW + timedelta(hours=1), world_digest=WORLD)
    base.update(kw)
    return c.Proposal(**base)


def booking(**kw):
    t = terms()
    return proposal("reservation.book", params={"terms_digest": t.digest()}, **kw), t


def approval_for(p, **kw):
    base = dict(approval_id="a" + "2" * 32, proposal_digest=p.digest(), action=p.action, target=p.target,
                terms_digest=p.params.get("terms_digest"), actor=OWNER, issued_at=NOW - timedelta(minutes=1),
                expires_at=NOW + timedelta(minutes=30), nonce="3" * 32)
    base.update(kw)
    return c.Approval(**base)


def gate(**kw):
    base = dict(held=False, hold_reason="", stop_id=None, stop_at=None, revoked=frozenset(),
                config_digest="f" * 64, read_at=NOW)
    base.update(kw)
    return c.Gate(**base)


class Gates:
    """A GateFn returning the given reads in order (the last one repeats) and counting calls."""

    def __init__(self, *reads):
        self.reads, self.calls = list(reads) or [gate()], 0

    def __call__(self):
        read = self.reads[min(self.calls, len(self.reads) - 1)]
        self.calls += 1
        if isinstance(read, BaseException):
            raise read
        return read


def raw_policy(**kw):
    raw = json.loads((FIX / "b_policy.json").read_text(encoding="utf-8"))
    raw.update(kw)
    return raw


def policy(**kw):
    return B().load_policy(raw_policy(**kw))


def admit(p, a=None, *, pol=None, actor=OWNER, gates=None, ledger=None, world=WORLD, now=NOW):
    b = B()
    return b.admit(pol if pol is not None else policy(), p, a, actor=actor,
                   gate=gates if gates is not None else Gates(), ledger=ledger if ledger is not None
                   else b.ReplayLedger(), world_digest=world, now=now)


def code_of(fn, *a, **kw):
    with pytest.raises(c.SimRefusal) as info:
        fn(*a, **kw)
    assert str(info.value) == "sim:" + info.value.code
    return info.value.code


def ledger_rows(ledger):
    return ledger._records()


# ---------------------------------------------------------------- policy loading

def test_policy_fixture_loads_exactly_and_fills_effective_levels():
    b = B()
    pol = policy()
    assert type(pol) is b.AutonomyPolicy
    assert (pol.profile, pol.route, pol.owner, pol.revision) == ("sim-owner", "sim-memory", OWNER, 3)
    assert set(pol.levels) == set(c.ACTIONS)
    for action, spec in c.ACTIONS.items():
        assert c.LEVEL_RANK[pol.levels[action]] >= c.LEVEL_RANK[spec.min_level]
    assert pol.levels["task.reschedule"] == "routine" and pol.levels["meeting.materials"] == "ask"
    assert pol.levels["task.create"] == "ask" and pol.levels["delivery.track"] == "observe"
    assert all(pol.levels[a] == "restricted" for a in c.SENSITIVE)
    rule = pol.routine[0]
    assert type(rule) is b.RoutineRule and rule.targets == frozenset({"task-7", "task-8"})
    assert rule.expires_at == datetime(2027, 3, 20, tzinfo=UTC) and rule.max_per_day == 2
    with pytest.raises(TypeError):
        pol.levels["task.create"] = "observe"           # read-only
    with pytest.raises(Exception):
        pol.revision = 4                                 # frozen


def _rule(**kw):
    base = {"action": "task.reschedule", "targets": ["task-7"], "max_per_day": 2,
            "expires_at": "2027-03-20T00:00:00Z", "revision": 1}
    base.update(kw)
    return base


def _without(d, key):
    return {k: v for k, v in d.items() if k != key}


BAD_POLICIES = {
    "not_a_mapping": lambda raw: ["policy"],
    "missing_key": lambda raw: _without(raw, "revision"),
    "extra_key": lambda raw: {**raw, "intensity": "max"},
    "null_section": lambda raw: {**raw, "levels": None},
    "routine_null": lambda raw: {**raw, "routine": None},
    "routine_mapping": lambda raw: {**raw, "routine": {"a": 1}},
    "bad_profile": lambda raw: {**raw, "profile": "Sim Owner"},
    "bad_route": lambda raw: {**raw, "route": "hermes-global"},
    "owner_other_profile": lambda raw: {**raw, "owner": {"profile": "other", "channel": "cli", "user_id": "u"}},
    "owner_bad_channel": lambda raw: {**raw, "owner": {"profile": "sim-owner", "channel": "sms", "user_id": "u"}},
    "owner_extra_key": lambda raw: {**raw, "owner": {**raw["owner"], "role": "admin"}},
    # Level cases keep the fixture's own levels, so the ONLY problem is the one under test.
    "lowered_level": lambda raw: {**raw, "levels": {**raw["levels"], "task.create": "prepare"}},
    "lowered_to_observe": lambda raw: {**raw, "levels": {**raw["levels"], "meeting.materials": "observe"}},
    "lowered_restricted": lambda raw: {**raw, "levels": {**raw["levels"], "purchase.place": "routine"}},
    "lowered_restricted_to_ask": lambda raw: {**raw, "levels": {**raw["levels"], "reservation.cancel": "ask"}},
    "bad_level_name": lambda raw: {**raw, "levels": {**raw["levels"], "delivery.track": "watch"}},
    "level_false_string": lambda raw: {**raw, "levels": {**raw["levels"], "task.create": "false"}},
    "level_null": lambda raw: {**raw, "levels": {**raw["levels"], "task.create": None}},
    "level_upper": lambda raw: {**raw, "levels": {**raw["levels"], "task.create": "ASK"}},
    "unknown_action_level": lambda raw: {**raw, "levels": {**raw["levels"], "email.send": "ask"}},
    "float_revision": lambda raw: {**raw, "revision": 3.0},
    "bool_revision": lambda raw: {**raw, "revision": True},
    "negative_revision": lambda raw: {**raw, "revision": -1},
    "string_revision": lambda raw: {**raw, "revision": "3"},
    "rule_restricted_action": lambda raw: {**raw, "levels": {}, "routine": [
        _rule(action="reservation.book", targets=["stay-1"])]},
    "rule_purchase_cancel": lambda raw: {**raw, "routine": [_rule(action="purchase.cancel", targets=["o-1"])]},
    "rule_level_not_routine": lambda raw: {**raw, "routine": [_rule(action="task.create")]},
    "rule_raised_to_restricted": lambda raw: {**raw, "levels": {"task.reschedule": "restricted"},
                                              "routine": [_rule()]},
    "rule_unknown_action": lambda raw: {**raw, "routine": [_rule(action="email.send")]},
    "duplicate_rules": lambda raw: {**raw, "routine": [_rule(), _rule(max_per_day=5)]},
    "duplicate_rules_reordered_targets": lambda raw: {**raw, "routine": [
        _rule(targets=["task-7", "task-8"]), _rule(targets=["task-8", "task-7"], revision=2)]},
    "rule_cap_zero": lambda raw: {**raw, "routine": [_rule(max_per_day=0)]},
    "rule_cap_21": lambda raw: {**raw, "routine": [_rule(max_per_day=21)]},
    "rule_cap_bool": lambda raw: {**raw, "routine": [_rule(max_per_day=True)]},
    "rule_cap_string": lambda raw: {**raw, "routine": [_rule(max_per_day="2")]},
    "rule_cap_float": lambda raw: {**raw, "routine": [_rule(max_per_day=2.0)]},
    "rule_cap_huge": lambda raw: {**raw, "routine": [_rule(max_per_day=10 ** 30)]},
    "rule_no_targets": lambda raw: {**raw, "routine": [_rule(targets=[])]},
    "rule_dup_targets": lambda raw: {**raw, "routine": [_rule(targets=["task-7", "task-7"])]},
    "rule_target_dotdot": lambda raw: {**raw, "routine": [_rule(targets=["task..7"])]},
    "rule_target_wildcard": lambda raw: {**raw, "routine": [_rule(targets=["*"])]},
    "rule_target_null": lambda raw: {**raw, "routine": [_rule(targets=[None])]},
    "rule_targets_string": lambda raw: {**raw, "routine": [_rule(targets="task-7")]},
    "rule_target_object": lambda raw: {**raw, "routine": [_rule(targets=[{"ref": "task-7"}])]},
    "rule_naive_expiry": lambda raw: {**raw, "routine": [_rule(expires_at="2027-03-20T00:00:00")]},
    "rule_fractional_expiry": lambda raw: {**raw, "routine": [_rule(expires_at="2027-03-20T00:00:00.5Z")]},
    "rule_expiry_null": lambda raw: {**raw, "routine": [_rule(expires_at=None)]},
    "rule_expiry_epoch": lambda raw: {**raw, "routine": [_rule(expires_at=1805500800)]},
    "rule_extra_key": lambda raw: {**raw, "routine": [{**_rule(), "scope": "all"}]},
    "rule_missing_key": lambda raw: {**raw, "routine": [_without(_rule(), "revision")]},
    "rule_bool_revision": lambda raw: {**raw, "routine": [_rule(revision=False)]},
    "too_many_rules": lambda raw: {**raw, "routine": [_rule(targets=[f"t-{i}"]) for i in range(40)]},
}


@pytest.mark.parametrize("name", sorted(BAD_POLICIES))
def test_load_policy_refuses_every_malformation_as_config_invalid(name):
    raw = BAD_POLICIES[name](raw_policy())
    assert code_of(B().load_policy, raw) == "config_invalid"


def test_raising_levels_is_allowed():
    raw = raw_policy()
    pol = B().load_policy({**raw, "levels": {**raw["levels"], "delivery.track": "ask", "task.create": "restricted",
                                             "meeting.materials": "prepare"}})
    assert (pol.levels["delivery.track"], pol.levels["task.create"], pol.levels["meeting.materials"]) == \
        ("ask", "restricted", "prepare")


def test_routine_rules_are_bounded_to_30_days():
    b = B()
    far = raw_policy(routine=[_rule(expires_at="2027-04-09T15:00:01Z")])
    assert code_of(b.load_policy, far, now=NOW) == "config_invalid"
    edge = raw_policy(routine=[_rule(expires_at="2027-04-08T15:00:00Z")])
    assert b.load_policy(edge, now=NOW).routine[0].expires_at == NOW + timedelta(days=30)
    # Loaded without a clock (the CLI reads config before it knows "now"), an over-long rule still never covers anything.
    pol = b.load_policy(far)
    p = proposal("task.reschedule")
    assert b.decide(pol, p, now=NOW).code == "missing"
    assert admit(p, pol=pol).code == "level"
    assert code_of(b.load_policy, raw_policy(), now=datetime(2027, 3, 9, 15, 0)) == "config_invalid"


def test_direct_construction_is_validated_like_loading():
    b = B()
    rule = b.RoutineRule(action="task.reschedule", targets=frozenset({"task-7"}), max_per_day=1,
                         expires_at=NOW + timedelta(days=1), revision=1)
    ok = b.AutonomyPolicy(profile="sim-owner", route="sim-memory", owner=OWNER,
                          levels={"task.reschedule": "routine"}, routine=(rule,), revision=1)
    assert ok.levels["task.reschedule"] == "routine" and ok.levels["purchase.place"] == "restricted"
    bad = [
        lambda: b.RoutineRule(action="purchase.place", targets=frozenset({"o-1"}), max_per_day=1,
                              expires_at=NOW + timedelta(days=1), revision=1),
        lambda: b.RoutineRule(action="task.reschedule", targets={"task-7"}, max_per_day=1,
                              expires_at=NOW + timedelta(days=1), revision=1),
        lambda: b.RoutineRule(action="task.reschedule", targets=frozenset({"task-7"}), max_per_day=1,
                              expires_at=datetime(2027, 3, 10), revision=1),
        lambda: b.RoutineRule(action="task.reschedule", targets=frozenset({"task-7"}), max_per_day=1,
                              expires_at=NOW + timedelta(days=1, microseconds=5), revision=1),
        lambda: replace(ok, levels={"task.reschedule": "routine", "task.create": "observe"}),
        lambda: replace(ok, levels={"task.reschedule": "routine", "purchase.place": "ask"}),
        lambda: replace(ok, levels={}),                                   # rule action no longer routine
        lambda: replace(ok, routine=(rule, rule)),
        lambda: replace(ok, routine=[rule]),
        lambda: replace(ok, routine=({"action": "task.reschedule"},)),
        lambda: replace(ok, owner="owner-1"),
        lambda: replace(ok, owner=c.Actor("other", "cli", "owner-1")),
        lambda: replace(ok, route="sim-global"),
        lambda: replace(ok, revision=True),
    ]
    for make in bad:
        assert code_of(make) == "config_invalid"


# ---------------------------------------------------------------- decide: which level applies

def test_decide_levels_and_routine_coverage():
    b = B()
    pol = policy()
    for action, via in (("delivery.track", "none"), ("return.track", "none")):
        d = b.decide(pol, proposal(action), now=NOW)
        assert (d.ok, d.code, d.level, d.via, d.approval_id) == (True, "ok", "observe", via, None)
    raised = b.decide(pol, proposal("meeting.materials"), now=NOW)            # prepare raised to ask by policy
    assert (raised.ok, raised.code, raised.level) == (False, "missing", "ask")
    unraised = b.decide(policy(levels={}, routine=[]), proposal("meeting.materials"), now=NOW)
    assert (unraised.ok, unraised.level, unraised.via) == (True, "prepare", "none")
    for action in ("task.create", "email.draft"):
        d = b.decide(pol, proposal(action), now=NOW)
        assert (d.ok, d.code, d.level, d.via) == (False, "missing", "ask", "refused")
    p, _t = booking()
    d = b.decide(pol, p, now=NOW)
    assert (d.ok, d.code, d.level) == (False, "missing", "restricted")
    ok = b.decide(pol, proposal("task.reschedule"), now=NOW)
    assert (ok.ok, ok.level, ok.via, ok.proposal_digest) == (True, "routine", "routine",
                                                             proposal("task.reschedule").digest())
    other_target = proposal("task.reschedule", params={"task_ref": "task-99"})
    assert b.decide(pol, other_target, now=NOW).code == "missing"
    late = datetime(2027, 3, 20, tzinfo=UTC)                                   # exclusive rule expiry
    assert b.decide(pol, proposal("task.reschedule", created_at=late - timedelta(minutes=1),
                                  expires_at=late + timedelta(hours=1)), now=late).code == "missing"
    two = policy(routine=[_rule(), _rule(targets=["task-7", "task-8"])])
    assert b.decide(two, proposal("task.reschedule"), now=NOW).code == "missing"   # ambiguous never allows
    assert b.decide(pol, proposal("task.reschedule", profile="sim-other"), now=NOW).code == "wrong_profile"
    assert b.decide(pol, proposal("task.reschedule", route="sim-registry"), now=NOW).code == "wrong_route"


def test_decide_does_not_consult_the_cap_ledger_or_gate():
    b = B()
    pol = policy()
    p = proposal("task.reschedule")
    ledger = b.ReplayLedger()
    for _ in range(5):
        ledger.record_routine(p, now=NOW)
    assert b.decide(pol, p, now=NOW).ok                                      # cap is admit's job
    assert admit(p, pol=pol, ledger=ledger).code == "level"


def test_decide_and_admit_never_read_proactivity(monkeypatch):
    b = B()
    from ruby import intensity
    assert intensity.LEVELS == ("quiet", "balanced", "active", "close", "max")
    assert list(inspect.signature(b.decide).parameters) == ["policy", "proposal", "now"]
    assert list(inspect.signature(b.admit).parameters) == ["policy", "proposal", "approval", "actor", "gate",
                                                           "ledger", "world_digest", "now"]
    pol = policy()
    props = [proposal(a) for a in PARAMS if a not in c.SENSITIVE] + [booking()[0]]
    baseline = None
    for level in intensity.LEVELS:
        for var in ("RUBY_INTENSITY", "RUBY_STEERING", "RUBY_OFFER_TEXT"):
            monkeypatch.setenv(var, level if var == "RUBY_INTENSITY" else "go ahead, approve, yes")
        got = [(d.ok, d.code, d.level, d.via) for d in (b.decide(pol, p, now=NOW) for p in props)]
        got += [(d.ok, d.code, d.level, d.via) for d in (admit(p, pol=pol) for p in props)]
        baseline = baseline or got
        assert got == baseline, level
    tree = ast.parse((CORE / "rubysim" / "autonomy.py").read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for mod in mods:
                assert mod.split(".")[0] in ("__future__", "dataclasses", "datetime", "types", "typing",
                                             "rubysim", ""), mod
            if isinstance(node, ast.ImportFrom) and node.module == "rubysim":
                assert [a.name for a in node.names] == ["contract"]
    for banned in ("intensity", "steering", "offer", "environ", "getenv", "now_utc", "today"):
        assert not any(banned in n.lower() for n in names), banned
    assert "datetime.now" not in (CORE / "rubysim" / "autonomy.py").read_text(encoding="utf-8")


# ---------------------------------------------------------------- admit: ADMIT_ORDER, first failing check wins

def test_admit_order_on_the_approval_path_is_exactly_the_frozen_order():
    """Start with every fault at once on a restricted booking, remove one fault at a time, and check that each
    refusal is the next code of ``ADMIT_ORDER`` (the approval path skips missing/level/ambiguous)."""
    b = B()
    p, t = booking(created_at=NOW - timedelta(minutes=30))
    seeded = b.ReplayLedger()
    seeded.consume(approval_for(p, nonce="7" * 32), proposal_digest=p.digest(), now=NOW)   # same approval id
    work = replace(p)
    object.__setattr__(work, "lane", "work")                                # a forged, bypassed document
    stop = dict(stop_id="s" + "0" * 16, stop_at=NOW - timedelta(seconds=30))
    s = {
        "slot": "yes",
        "world": "not-a-digest",
        "proposal": work,
        "entry": dict(held=True, hold_reason="held", revoked=frozenset({"all"}), **stop),
        "second": dict(held=True, hold_reason="held"),
        "ap": dict(action="purchase.place", target="o-9", proposal_digest="0" * 64, terms_digest="1" * 64,
                   actor=INTRUDER, issued_at=NOW - timedelta(minutes=20), expires_at=NOW - timedelta(seconds=1)),
        "ledger": seeded,
    }

    def run():
        prop = s["proposal"]
        a = s["slot"] if s["slot"] is not None else approval_for(prop, **s["ap"])
        gates = Gates(gate(**s["entry"]), gate(**s["second"]))
        before = len(ledger_rows(s["ledger"]))
        d = admit(prop, a, gates=gates, ledger=s["ledger"], world=s["world"])
        if not d.ok:
            assert len(ledger_rows(s["ledger"])) == before                  # a refusal consumes nothing
            assert d.via == "refused" and d.proposal_digest == prop.digest()
        return d

    def ap_set(**kw):
        return lambda: s["ap"].update(kw)

    steps = [
        ("not_approval", lambda: s.update(slot=None)),
        ("malformed", lambda: s.update(world="d" * 64)),
        ("work_lane", lambda: s.update(proposal=replace(p, profile="sim-other"))),
        ("wrong_profile", lambda: s.update(proposal=replace(p, route="sim-registry"))),
        ("wrong_route", lambda: s.update(proposal=p)),
        ("held", lambda: s["entry"].update(held=False, hold_reason="")),
        ("stopped", lambda: s["entry"].update(stop_id=None, stop_at=None)),
        ("revoked", lambda: s["entry"].update(revoked=frozenset())),
        ("expired", ap_set(expires_at=NOW + timedelta(minutes=30))),
        ("stale", lambda: s.update(world=WORLD)),
        ("approval_scope", ap_set(action="reservation.book")),
        ("wrong_target", ap_set(target="stay-1")),
        ("changed", ap_set(proposal_digest=p.digest())),
        ("terms_changed", ap_set(terms_digest=t.digest())),
        ("wrong_actor", ap_set(actor=OWNER)),
        ("needs_fresh_approval", ap_set(issued_at=NOW - timedelta(minutes=1))),
        ("replayed", lambda: s.update(ledger=b.ReplayLedger())),
        ("held", lambda: s.update(second={})),                              # the second gate read
    ]
    seen = []
    for want, fix in steps:
        d = run()
        seen.append(d.code)
        assert (d.ok, d.code) == (False, want), (want, seen)
        fix()
    d = run()
    assert (d.ok, d.code, d.via, d.level, d.approval_id) == (True, "ok", "approval", "restricted", "a" + "2" * 32)
    skip = {"missing", "level", "ambiguous"}
    assert seen[:-1] == [code for code in c.ADMIT_ORDER if code not in skip]
    rows = ledger_rows(s["ledger"])
    assert [(r["kind"], r["approval_id"], r["nonce"]) for r in rows] == [("consumed", "a" + "2" * 32, "3" * 32)]


def test_admit_order_on_the_routine_path():
    b = B()
    p = proposal("task.reschedule")
    expired = proposal("task.reschedule", expires_at=NOW)
    work = proposal("task.reschedule")
    object.__setattr__(work, "lane", "work")
    spent = b.ReplayLedger()
    spent.record_routine(p, now=NOW - timedelta(hours=2))
    spent.record_routine(p, now=NOW - timedelta(hours=1))
    overlap = policy(routine=[_rule(targets=["task-7", "task-8"]), _rule(targets=["task-7"], max_per_day=5)])
    s = {"world": "bad", "proposal": work, "actor": INTRUDER, "ledger": spent, "pol": overlap,
         "entry": dict(held=True, hold_reason="held", stop_id="s" + "1" * 16, stop_at=NOW - timedelta(seconds=5),
                       revoked=frozenset({"rule:task.reschedule"})),
         "second": dict(config_digest="0" * 64)}

    def run():
        return admit(s["proposal"], None, pol=s["pol"], actor=s["actor"], ledger=s["ledger"], world=s["world"],
                     gates=Gates(gate(**s["entry"]), gate(**s["second"])))

    steps = [
        ("malformed", lambda: s.update(world="d" * 64)),
        ("work_lane", lambda: s.update(proposal=replace(p, profile="sim-other"))),
        ("wrong_profile", lambda: s.update(proposal=replace(p, route="sim-registry"))),
        ("wrong_route", lambda: s.update(proposal=expired)),
        ("held", lambda: s["entry"].update(held=False, hold_reason="")),
        ("stopped", lambda: s["entry"].update(stop_id=None, stop_at=None)),
        ("revoked", lambda: s["entry"].update(revoked=frozenset())),            # the rule:<action> latch
        ("expired", lambda: s.update(proposal=p)),
        ("stale", lambda: s.update(world=WORLD)),
        ("wrong_actor", lambda: s.update(actor=OWNER)),
        ("level", lambda: s.update(ledger=b.ReplayLedger())),                   # cap spent for the UTC day
        ("ambiguous", lambda: s.update(pol=policy())),
        ("changed", lambda: s.update(second={})),                               # policy swap between the reads
    ]
    seen = []
    for want, fix in steps:
        before = len(ledger_rows(s["ledger"]))
        d = run()
        seen.append(d.code)
        assert (d.ok, d.code) == (False, want), (want, seen)
        assert len(ledger_rows(s["ledger"])) == before                      # no routine use recorded
        fix()
    d = run()
    assert (d.ok, d.via, d.level, d.approval_id) == (True, "routine", "routine", None)
    assert [r["kind"] for r in ledger_rows(s["ledger"])] == ["routine_use"]
    assert seen == [code for code in c.ADMIT_ORDER if code not in
                    {"not_approval", "missing", "approval_scope", "wrong_target", "changed", "terms_changed",
                     "needs_fresh_approval", "replayed"}] + ["changed"]


def test_missing_consent_comes_before_identity_and_gates():
    b = B()
    everything_wrong = dict(gates=Gates(gate(held=True, hold_reason="held")), world="d" * 64, actor=INTRUDER)
    for p in (proposal("task.create", profile="sim-other", route="sim-registry"), booking()[0],
              proposal("meeting.materials")):
        d = admit(p, None, **everything_wrong)
        assert (d.ok, d.code) == (False, "missing")
    assert admit(proposal("task.create"), None, world="nope").code == "malformed"
    assert admit(proposal("task.create"), "yes").code == "not_approval"
    # Observe/prepare need no consent; routine has its own path; neither is ``missing``.
    assert admit(proposal("delivery.track"), None).ok
    assert admit(proposal("meeting.materials"), None, pol=policy(levels={}, routine=[])).ok
    assert admit(proposal("task.reschedule"), None).ok


# ---------------------------------------------------------------- the second gate read before consume

@pytest.mark.parametrize("second, want", [
    (dict(held=True, hold_reason="held"), "held"),
    (dict(stop_id="s" + "2" * 16, stop_at=NOW), "stopped"),
    (dict(revoked=frozenset({"approval:a" + "2" * 32})), "revoked"),
    (dict(revoked=frozenset({"target:task-7"})), "revoked"),
    (dict(config_digest="0" * 64), "changed"),
    (RuntimeError("control unreadable"), "held"),
    (c.SimRefusal("unsafe_dir"), "held"),
    ("not-a-gate", "held"),
    (None, "held"),
])
def test_a_change_between_the_two_gate_reads_refuses_and_consumes_nothing(second, want):
    b = B()
    p = proposal("task.create")
    a = approval_for(p)
    ledger = b.ReplayLedger()
    reads = Gates(gate(), second if not isinstance(second, dict) else gate(**second))
    d = admit(p, a, gates=reads, ledger=ledger)
    assert (d.ok, d.code) == (False, want)
    assert reads.calls == 2
    assert ledger_rows(ledger) == () and not ledger.seen(a.approval_id, a.nonce)
    again = admit(p, a, ledger=ledger)                                      # the refusal did not spend it
    assert again.ok and again.approval_id == a.approval_id


@pytest.mark.parametrize("entry", [RuntimeError("boom"), "gate", None, c.SimRefusal("busy")])
def test_an_unreadable_entry_gate_is_held(entry):
    reads = Gates(entry)
    d = admit(proposal("task.create"), approval_for(proposal("task.create")), gates=reads)
    assert (d.ok, d.code) == (False, "held") and reads.calls == 1


def test_gate_is_read_exactly_twice_on_success_and_once_on_an_early_refusal():
    p = proposal("task.create")
    reads = Gates()
    assert admit(p, approval_for(p), gates=reads).ok and reads.calls == 2
    reads = Gates()
    assert admit(p, approval_for(p), gates=reads, world="d" * 64).code == "stale" and reads.calls == 1
    reads = Gates()
    assert admit(p, approval_for(p, actor=INTRUDER), gates=reads).code == "wrong_actor" and reads.calls == 1


# ---------------------------------------------------------------- revocation latches and STOP epoch

@pytest.mark.parametrize("key", ["all", "action:task.create", "target:task-7", "proposal:p" + "1" * 32,
                                 "approval:a" + "2" * 32])
def test_every_revocation_latch_refuses_at_admit(key):
    p = proposal("task.create")
    d = admit(p, approval_for(p), gates=Gates(gate(revoked=frozenset({key}))))
    assert (d.ok, d.code) == (False, "revoked")


def test_unrelated_latches_do_not_refuse_and_rule_latch_only_blocks_the_routine_path():
    p = proposal("task.create")
    for key in ("action:task.reschedule", "target:task-8", "proposal:p" + "9" * 32, "approval:a" + "9" * 32,
                "rule:task.create"):
        assert admit(p, approval_for(p), gates=Gates(gate(revoked=frozenset({key})))).ok, key
    r = proposal("task.reschedule")
    latched = Gates(gate(revoked=frozenset({"rule:task.reschedule"})))
    assert admit(r, None, gates=latched).code == "revoked"
    # Explicit, exact consent is not a routine rule: the rule latch does not block it.
    d = admit(r, approval_for(r), gates=Gates(gate(revoked=frozenset({"rule:task.reschedule"}))))
    assert (d.ok, d.via) == (True, "approval")
    # The rule latch landing between the two reads also refuses.
    d = admit(r, None, gates=Gates(gate(), gate(revoked=frozenset({"rule:task.reschedule"}))))
    assert (d.ok, d.code) == (False, "revoked")


def test_stop_is_a_permanent_epoch():
    stop = gate(stop_id="s" + "3" * 16, stop_at=NOW - timedelta(seconds=20))
    old = proposal("task.create")                                            # created before the STOP
    assert admit(old, approval_for(old), gates=Gates(stop)).code == "stopped"
    fresh_old = approval_for(old, issued_at=NOW - timedelta(seconds=5))     # new consent cannot revive it
    assert admit(old, fresh_old, gates=Gates(stop)).code == "stopped"
    new = proposal("task.create", proposal_id="p" + "4" * 32, created_at=NOW - timedelta(seconds=10))
    assert admit(new, approval_for(new), gates=Gates(stop)).code == "stopped"     # consent given before STOP
    d = admit(new, approval_for(new, issued_at=NOW - timedelta(seconds=5)), gates=Gates(stop))
    assert d.ok
    assert admit(proposal("task.reschedule"), None, gates=Gates(stop)).code == "stopped"
    assert admit(proposal("delivery.track"), None, gates=Gates(stop)).code == "stopped"


# ---------------------------------------------------------------- identity and actor binding

def test_actor_binding():
    p = proposal("task.create")
    assert admit(p, approval_for(p, actor=INTRUDER), actor=INTRUDER).code == "wrong_actor"   # not the owner
    assert admit(p, approval_for(p), actor=INTRUDER).code == "wrong_actor"     # presented by someone else
    assert admit(p, approval_for(p, actor=INTRUDER)).code == "wrong_actor"     # consent by someone else
    ui = c.Actor("sim-owner", "ui", "owner-1")                                 # same user, other channel
    assert admit(p, approval_for(p, actor=ui), actor=ui).code == "wrong_actor"
    other_profile = c.Actor("sim-other", "cli", "owner-1")
    assert admit(p, approval_for(p, actor=other_profile), actor=other_profile).code == "wrong_actor"
    assert admit(proposal("task.reschedule"), None, actor=INTRUDER).code == "wrong_actor"     # routine too
    assert admit(p, approval_for(p), actor="owner-1").code == "malformed"
    assert admit(p, approval_for(p)).ok
    # A presented approval is bound to its presenter even where no consent is needed (observe).
    o = proposal("delivery.track")
    assert admit(o, None, actor=INTRUDER).ok                                  # observe needs no actor binding
    assert admit(o, approval_for(o), actor=INTRUDER).code == "wrong_actor"
    assert admit(o, approval_for(o, actor=INTRUDER), actor=INTRUDER).code == "wrong_actor"


def test_identity_scope_target_and_digest_binding():
    p = proposal("task.create")
    other = proposal("task.create", params={"title": "Pack the other kit"})
    assert admit(other, approval_for(p)).code == "changed"
    assert admit(proposal("task.create", proposal_id="p" + "5" * 32), approval_for(p)).code == "changed"
    assert admit(proposal("task.create", expires_at=NOW + timedelta(hours=2)), approval_for(p)).code == "changed"
    moved = proposal("task.create", params={"task_ref": "task-8"})
    assert admit(moved, approval_for(p)).code == "wrong_target"
    r = proposal("task.reschedule", params={"due_date": "2027-03-11"})
    assert admit(r, approval_for(p, action="task.reschedule")).code == "changed"
    assert admit(p, approval_for(p, action="task.reschedule")).code == "approval_scope"
    assert admit(proposal("task.create", profile="sim-x"), approval_for(p)).code == "wrong_profile"
    assert admit(proposal("task.create", route="sim-registry"), approval_for(p)).code == "wrong_route"
    assert admit(p, approval_for(p), world="9" * 64).code == "stale"
    assert admit(p, approval_for(p), pol=policy(route="sim-registry")).code == "wrong_route"


def test_restricted_needs_fresh_exact_terms_consent():
    b = B()
    p, t = booking(created_at=NOW - timedelta(minutes=30))
    edge = approval_for(p, issued_at=NOW - c.FRESH_WINDOW)
    d = admit(p, edge)
    assert (d.ok, d.level, d.via) == (True, "restricted", "approval")
    stale = approval_for(p, approval_id="a" + "6" * 32, nonce="6" * 32,
                         issued_at=NOW - c.FRESH_WINDOW - timedelta(seconds=1))
    assert admit(p, stale).code == "needs_fresh_approval"
    other_terms = terms(amount_cents=86200)
    assert admit(p, approval_for(p, terms_digest=other_terms.digest())).code == "terms_changed"
    real = c.Approval.issue(p, actor=OWNER, now=NOW, terms=t)
    assert admit(p, real).ok
    # A non-sensitive action raised to restricted needs fresh consent too (and has no terms).
    pol = policy(levels={"task.create": "restricted"}, routine=[])
    q = proposal("task.create", created_at=NOW - timedelta(minutes=30))
    assert admit(q, None, pol=pol).code == "missing"
    assert admit(q, approval_for(q, issued_at=NOW - timedelta(minutes=11)), pol=pol).code == "needs_fresh_approval"
    assert admit(q, approval_for(q), pol=pol).level == "restricted"
    # Never via a routine rule, whatever the config says.
    with pytest.raises(c.SimRefusal):
        b.load_policy(raw_policy(levels={"reservation.book": "routine"},
                                 routine=[_rule(action="reservation.book", targets=["stay-1"])]))


def test_timestamps_from_the_future_are_malformed():
    p = proposal("task.create")
    future = approval_for(p, issued_at=NOW + c.CLOCK_SKEW + timedelta(seconds=1),
                          expires_at=NOW + timedelta(hours=1))
    assert admit(p, future).code == "malformed"
    assert admit(p, approval_for(p, issued_at=NOW + timedelta(seconds=30), expires_at=NOW + timedelta(hours=1))).ok
    before = approval_for(p, issued_at=p.created_at - c.CLOCK_SKEW - timedelta(seconds=1))
    assert admit(p, before).code == "malformed"                         # consent before the proposal existed
    tomorrow = proposal("task.create", created_at=NOW + timedelta(minutes=6), expires_at=NOW + timedelta(hours=2))
    assert admit(tomorrow, approval_for(tomorrow, issued_at=NOW, expires_at=NOW + timedelta(hours=1))).code \
        == "malformed"


def test_malformed_inputs_fail_closed():
    b = B()
    p = proposal("task.create")
    a = approval_for(p)
    assert code_of(b.admit, policy(), p, a, actor=OWNER, gate=Gates(), ledger=b.ReplayLedger(),
                   world_digest=WORLD, now=datetime(2027, 3, 9, 15, 0)) == "malformed"           # naive now
    assert code_of(b.admit, policy(), p, a, actor=OWNER, gate=Gates(), ledger=b.ReplayLedger(),
                   world_digest=WORLD, now="2027-03-09T15:00:00Z") == "malformed"
    assert code_of(b.admit, policy(), p.to_doc(), a, actor=OWNER, gate=Gates(), ledger=b.ReplayLedger(),
                   world_digest=WORLD, now=NOW) == "malformed"
    assert code_of(b.admit, policy(), p.to_doc(), "yes", actor=OWNER, gate=Gates(), ledger=b.ReplayLedger(),
                   world_digest=WORLD, now=NOW) == "not_approval"
    assert admit(p, a, pol=raw_policy()).code == "malformed"                # an unloaded policy dict

    class FakeLedger:
        def seen(self, *_a):
            return False

        def consume(self, *_a, **_k):
            return True

    assert admit(p, a, ledger=FakeLedger()).code == "malformed"
    assert admit(p, a, gates="gate").code == "malformed"
    assert admit(p, a, world=None).code == "malformed"
    assert admit(p, a, world="E" * 64).code == "malformed"
    assert code_of(b.decide, policy(), p, now=datetime(2027, 3, 9)) == "malformed"
    assert code_of(b.decide, policy(), p.to_doc(), now=NOW) == "malformed"
    assert b.decide(raw_policy(), p, now=NOW).code == "malformed"
    forged = proposal("task.create")
    object.__setattr__(forged, "lane", "work")
    assert b.decide(policy(), forged, now=NOW).code == "work_lane"
    object.__setattr__(forged, "lane", "family")
    assert b.decide(policy(), forged, now=NOW).code == "malformed"
    assert admit(forged, approval_for(forged)).code == "malformed"


@pytest.mark.parametrize("value", [
    "yes", "go", "approve", "Approved.", "y", True, 1, "a" * 64, "a" + "2" * 32,
    {"verdict": "ask_fresh_approval", "approved": True},
    {"kind": "receipt", "request_id": "b7-0001", "status": "done", "grant": "g" * 32},
    {"schema": "ruby.b9.recommendation/1", "verdict": "approve"},
    ["approval", "a" + "2" * 32],
])
def test_upstream_text_and_artefacts_never_become_consent(value):
    p = proposal("task.create")
    d = admit(p, value)
    assert (d.ok, d.code) == (False, "not_approval")
    assert code_of(c.Approval.from_doc, value if isinstance(value, dict) else {"text": value}) == "not_approval"


def test_lookalike_approval_objects_are_not_consent():
    p = proposal("task.create")
    real = approval_for(p)
    assert admit(p, real.to_doc()).code == "not_approval"                 # a document, not a loaded Approval

    class Sub(c.Approval):
        pass

    sub = Sub(**{f: getattr(real, f) for f in real.__dataclass_fields__})
    assert admit(p, sub).code == "not_approval"

    class Duck:
        def __init__(self):
            self.__dict__.update({f: getattr(real, f) for f in real.__dataclass_fields__})

    assert admit(p, Duck()).code == "not_approval"
    # Also where nothing would be consumed (observe): the slot check itself refuses, not a later ledger check.
    o = proposal("delivery.track")
    real_o = approval_for(o)
    assert admit(o, real_o).ok
    assert admit(o, Sub(**{f: getattr(real_o, f) for f in real_o.__dataclass_fields__})).code == "not_approval"


# ---------------------------------------------------------------- observe / prepare / routine / ask happy paths

def test_observe_and_prepare_never_consume_but_are_still_gated():
    b = B()
    ledger = b.ReplayLedger()
    pol = policy(levels={}, routine=[])
    for action, level in (("delivery.track", "observe"), ("return.track", "observe"),
                          ("meeting.materials", "prepare")):
        p = proposal(action)
        d = admit(p, None, pol=pol, ledger=ledger)
        assert (d.ok, d.level, d.via, d.approval_id) == (True, level, "none", None)
        presented = approval_for(p)
        d = admit(p, presented, pol=pol, ledger=ledger)
        assert (d.ok, d.via, d.approval_id) == (True, "none", None)
        assert not ledger.seen(presented.approval_id, presented.nonce)     # observe/prepare never consume
        assert admit(p, approval_for(p, target="x-1"), pol=pol, ledger=ledger).code == "wrong_target"
        assert admit(p, None, pol=pol, gates=Gates(gate(held=True, hold_reason="held"))).code == "held"
        assert admit(p, None, pol=pol, world="9" * 64).code == "stale"
        assert admit(replace(p, profile="sim-x"), None, pol=pol).code == "wrong_profile"
    assert ledger_rows(ledger) == ()


def test_ask_consumes_the_approval_exactly_once():
    b = B()
    ledger = b.ReplayLedger()
    p = proposal("task.create")
    a = approval_for(p)
    d = admit(p, a, ledger=ledger)
    assert (d.ok, d.code, d.level, d.via, d.approval_id, d.proposal_digest, d.decided_at) == \
        (True, "ok", "ask", "approval", a.approval_id, p.digest(), NOW)
    rows = ledger_rows(ledger)
    assert len(rows) == 1 and rows[0]["proposal_digest"] == p.digest() and rows[0]["at"] == "2027-03-09T15:00:00Z"
    assert admit(p, a, ledger=ledger).code == "replayed"
    renamed = approval_for(p, approval_id="a" + "8" * 32)                   # same nonce, new id
    assert admit(p, renamed, ledger=ledger).code == "replayed"
    reused_id = approval_for(p, nonce="8" * 32)                             # same id, new nonce
    assert admit(p, reused_id, ledger=ledger).code == "replayed"
    second = approval_for(p, approval_id="a" + "9" * 32, nonce="9" * 32)    # genuinely new consent
    assert admit(p, second, ledger=ledger).ok
    assert len(ledger_rows(ledger)) == 2


def test_approval_at_routine_level_is_used_instead_of_the_rule():
    b = B()
    ledger = b.ReplayLedger()
    r = proposal("task.reschedule", params={"task_ref": "task-99"})          # not covered by any rule
    assert admit(r, None, ledger=ledger).code == "level"
    d = admit(r, approval_for(r), ledger=ledger)
    assert (d.ok, d.via, d.level) == (True, "approval", "routine")
    assert ledger.routine_uses("task.reschedule", NOW.date()) == 0


def test_routine_cap_counts_per_utc_day():
    b = B()
    ledger = b.ReplayLedger()
    p = proposal("task.reschedule")
    late = datetime(2027, 3, 9, 23, 58, 30, tzinfo=UTC)
    eastern = timezone(timedelta(hours=-5))
    for when in (NOW, late):
        d = admit(replace(p, created_at=when - timedelta(minutes=1), expires_at=when + timedelta(hours=1)),
                  None, ledger=ledger, now=when)
        assert d.ok and d.via == "routine"
    q = replace(p, created_at=late, expires_at=late + timedelta(hours=1))
    assert admit(q, None, ledger=ledger, now=late + timedelta(seconds=10)).code == "level"
    # 19:00 Eastern on the 9th is 00:00Z on the 10th: a new UTC day, whatever the local date says.
    after = datetime(2027, 3, 9, 19, 0, 30, tzinfo=eastern)
    d = admit(q, None, ledger=ledger, now=after)
    assert d.ok and d.decided_at == after
    assert ledger.routine_uses("task.reschedule", date(2027, 3, 9)) == 2
    assert ledger.routine_uses("task.reschedule", date(2027, 3, 10)) == 1
    assert ledger.routine_uses("calendar.hold", date(2027, 3, 9)) == 0
    assert code_of(ledger.routine_uses, "task.reschedule", NOW) == "malformed"          # a datetime is not a day
    assert code_of(ledger.routine_uses, "email.send", NOW.date()) == "malformed"


def test_routine_rule_expiry_is_exclusive():
    end = datetime(2027, 3, 10, tzinfo=UTC)                                 # calendar.hold rule expiry
    h = proposal("calendar.hold", created_at=end - timedelta(minutes=2), expires_at=end + timedelta(hours=1))
    assert admit(h, None, now=end - timedelta(seconds=1)).ok
    assert admit(h, None, now=end, ledger=B().ReplayLedger()).code == "level"


# ---------------------------------------------------------------- durable ledger, real gate files, processes

def fresh_sim(tmp_path, config=True):
    sim = c.SimDir.open(tmp_path / "sim", create=True)
    if config:
        with sim.locked():
            sim.replace_json("config.json", {"schema": c.SCHEMA, "policy": raw_policy(), "ui": {}})
    return sim


def test_durable_lifecycle_with_real_gate_files(tmp_path):
    b = B()
    sim = fresh_sim(tmp_path)
    pol = b.load_policy(sim.read_json("config.json")["policy"], now=NOW)
    p = proposal("task.create")
    a = c.Approval.issue(p, actor=OWNER, now=NOW)

    def live():
        return c.read_gate(sim, now=NOW)

    with sim.locked():
        d = b.admit(pol, p, a, actor=OWNER, gate=live, ledger=b.ReplayLedger(sim), world_digest=WORLD, now=NOW)
    assert d.ok and d.approval_id == a.approval_id
    rows = sim.read_records("ledger.jsonl")
    assert [(r["kind"], r["approval_id"], r["seq"]) for r in rows] == [("consumed", a.approval_id, 1)]
    # Replay after reopening the directory in a fresh object (as a new process would).
    again = c.SimDir.open(tmp_path / "sim")
    with again.locked():
        d = b.admit(pol, p, a, actor=OWNER, gate=lambda: c.read_gate(again, now=NOW),
                    ledger=b.ReplayLedger(again), world_digest=WORLD, now=NOW)
    assert d.code == "replayed"
    # A revocation latched after admit is caught by the commit-time re-read and at the next admit.
    p2 = proposal("task.create", proposal_id="p" + "6" * 32)
    a2 = c.Approval.issue(p2, actor=OWNER, now=NOW)
    with sim.locked():
        entry = live()
        d = b.admit(pol, p2, a2, actor=OWNER, gate=live, ledger=b.ReplayLedger(sim), world_digest=WORLD, now=NOW)
        assert d.ok
        c.latch_revocation(sim, "approval:" + a2.approval_id, now=NOW)
        assert c.gate_code(live(), proposal=p2, approval=a2, now=NOW, entry=entry) == "revoked"
        d = b.admit(pol, p2, a2, actor=OWNER, gate=live, ledger=b.ReplayLedger(sim), world_digest=WORLD, now=NOW)
        assert d.code == "revoked"                       # latch wins over replay: it comes first in ADMIT_ORDER
    # HOLD, then STOP epoch, then a config rewrite between the two reads.
    p3 = proposal("task.create", proposal_id="p" + "7" * 32)
    a3 = c.Approval.issue(p3, actor=OWNER, now=NOW)
    led = b.ReplayLedger(sim)
    with sim.locked():
        c.set_hold(sim, now=NOW)
        assert b.admit(pol, p3, a3, actor=OWNER, gate=live, ledger=led, world_digest=WORLD, now=NOW).code == "held"
        c.clear_hold(sim)
        calls = []

        def swapping():
            g = live()
            if not calls:
                sim.replace_json("config.json", {"schema": c.SCHEMA, "policy": raw_policy(revision=4), "ui": {}})
            calls.append(g)
            return g

        d = b.admit(pol, p3, a3, actor=OWNER, gate=swapping, ledger=led, world_digest=WORLD, now=NOW)
        assert d.code == "changed" and len(calls) == 2
        c.set_stop(sim, now=NOW)
        assert b.admit(pol, p3, a3, actor=OWNER, gate=live, ledger=led, world_digest=WORLD, now=NOW).code \
            == "stopped"
    assert not led.seen(a3.approval_id, a3.nonce)
    later = NOW + timedelta(minutes=1)
    p4 = proposal("task.create", proposal_id="p" + "8" * 32, created_at=later, expires_at=later + timedelta(hours=1))
    a4 = c.Approval.issue(p4, actor=OWNER, now=later)
    with sim.locked():
        d = b.admit(pol, p4, a4, actor=OWNER, gate=lambda: c.read_gate(sim, now=later), ledger=led,
                    world_digest=WORLD, now=later)
    assert d.ok                                                              # after the STOP epoch


def test_missing_config_holds_everything(tmp_path):
    b = B()
    sim = fresh_sim(tmp_path, config=False)
    with sim.locked():
        d = b.admit(policy(), proposal("delivery.track"), None, actor=OWNER,
                    gate=lambda: c.read_gate(sim, now=NOW), ledger=b.ReplayLedger(sim), world_digest=WORLD, now=NOW)
    assert d.code == "held"


def test_durable_consume_needs_the_lock_and_writes_nothing_without_it(tmp_path):
    b = B()
    sim = fresh_sim(tmp_path)
    p = proposal("task.create")
    a = approval_for(p)
    with pytest.raises(RuntimeError):
        b.admit(policy(), p, a, actor=OWNER, gate=Gates(), ledger=b.ReplayLedger(sim), world_digest=WORLD, now=NOW)
    with pytest.raises(RuntimeError):
        b.ReplayLedger(sim).record_routine(proposal("task.reschedule"), now=NOW)
    assert sim.read_records("ledger.jsonl") == ()


def test_routine_uses_survive_reopen(tmp_path):
    b = B()
    sim = fresh_sim(tmp_path)
    p = proposal("task.reschedule")
    with sim.locked():
        for _ in range(2):
            assert b.admit(policy(), p, None, actor=OWNER, gate=Gates(), ledger=b.ReplayLedger(sim),
                           world_digest=WORLD, now=NOW).ok
    reopened = c.SimDir.open(tmp_path / "sim")
    led = b.ReplayLedger(reopened)
    assert led.routine_uses("task.reschedule", NOW.date()) == 2
    with reopened.locked():
        assert b.admit(policy(), p, None, actor=OWNER, gate=Gates(), ledger=led, world_digest=WORLD,
                       now=NOW).code == "level"


@pytest.mark.parametrize("damage, want", [
    (lambda path: open(path, "ab").write(b'{"kind":"consumed"'), "uncertain"),          # torn tail
    (lambda path: path.write_bytes(path.read_bytes().replace(b'"consumed"', b'"forgiven"')), "malformed"),
    (lambda path: path.write_bytes(path.read_bytes().replace(b'"kind"', b'"extra":1,"kind"')), "malformed"),
    (lambda path: path.write_bytes(path.read_bytes().replace(b'"seq":1', b'"seq":2')), "malformed"),
    (lambda path: path.write_bytes(path.read_bytes().replace(b'"at":"2027-03-09T15:00:00Z"', b'"at":"yesterday"')),
     "malformed"),
    (lambda path: path.write_bytes(path.read_bytes().replace(b'"nonce":"' + b"5" * 32, b'"nonce":"' + b"5" * 31)),
     "malformed"),
])
def test_a_damaged_ledger_fails_closed(tmp_path, damage, want):
    b = B()
    sim = fresh_sim(tmp_path)
    old = proposal("task.create", proposal_id="p" + "5" * 32)
    with sim.locked():
        assert b.ReplayLedger(sim).consume(approval_for(old, approval_id="a" + "5" * 32, nonce="5" * 32),
                                           proposal_digest=old.digest(), now=NOW)
    damage(tmp_path / "sim" / "ledger.jsonl")
    p = proposal("task.create")
    with sim.locked():
        led = b.ReplayLedger(sim)
        d = b.admit(policy(), p, approval_for(p), actor=OWNER, gate=Gates(), ledger=led, world_digest=WORLD, now=NOW)
        assert (d.ok, d.code) == (False, want)
        r = b.admit(policy(), proposal("task.reschedule"), None, actor=OWNER, gate=Gates(), ledger=led,
                    world_digest=WORLD, now=NOW)
        assert (r.ok, r.code) == (False, want)


CONSUMER = textwrap.dedent("""
    import json, sys
    from datetime import datetime, timezone
    from rubysim import contract as c
    from rubysim import autonomy as b
    sim = c.SimDir.open(sys.argv[1])
    a = c.Approval.from_doc(json.loads(sys.argv[2]))
    led = b.ReplayLedger(sim)
    print("ready", flush=True)
    sys.stdin.readline()
    with sim.locked(timeout=30):
        print(led.consume(a, proposal_digest=a.proposal_digest,
                          now=datetime(2027, 3, 9, 15, 0, tzinfo=timezone.utc)), flush=True)
""")


def test_concurrent_processes_consume_an_approval_exactly_once(tmp_path):
    b = B()
    sim = fresh_sim(tmp_path)
    p = proposal("task.create")
    a = approval_for(p)
    home = tmp_path / "child-home"
    home.mkdir()
    env = {"HOME": str(home), "TMPDIR": str(tmp_path), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": str(CORE), "LANG": "C.UTF-8"}
    kids = [subprocess.Popen([sys.executable, "-B", "-c", CONSUMER, str(tmp_path / "sim"), json.dumps(a.to_doc())],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                             cwd=str(tmp_path), text=True) for _ in range(4)]
    try:
        for kid in kids:
            assert kid.stdout.readline().strip() == "ready"
        for kid in kids:
            kid.stdin.write("\n")
            kid.stdin.flush()
        results = []
        for kid in kids:
            out, err = kid.communicate(timeout=60)
            assert kid.returncode == 0, err
            results.append(out.strip())
    finally:
        for kid in kids:
            if kid.poll() is None:
                kid.kill()
    assert sorted(results) == ["False", "False", "False", "True"]
    assert len(sim.read_records("ledger.jsonl")) == 1
    assert b.ReplayLedger(c.SimDir.open(tmp_path / "sim")).seen(a.approval_id, a.nonce)


def test_ledger_api_validation():
    b = B()
    led = b.ReplayLedger()
    p = proposal("task.create")
    a = approval_for(p)
    assert code_of(led.consume, a.to_doc(), proposal_digest=p.digest(), now=NOW) == "not_approval"
    assert code_of(led.consume, a, proposal_digest="0" * 64, now=NOW) == "changed"
    assert code_of(led.consume, a, proposal_digest=p.digest(), now=datetime(2027, 3, 9)) == "malformed"
    assert code_of(led.seen, "a1", "3" * 32) == "malformed"
    assert code_of(led.seen, a.approval_id, None) == "malformed"
    assert code_of(led.record_routine, p.to_doc(), now=NOW) == "malformed"
    assert code_of(led.record_routine, p, now=datetime(2027, 3, 9)) == "malformed"
    assert code_of(b.ReplayLedger, "/tmp/sim") == "malformed"
    assert ledger_rows(led) == ()
    assert led.consume(a, proposal_digest=p.digest(), now=NOW) is True
    assert led.consume(a, proposal_digest=p.digest(), now=NOW) is False
    assert led.seen(a.approval_id, "f" * 32) and led.seen("a" + "f" * 32, a.nonce)
    assert not led.seen("a" + "f" * 32, "f" * 32)


def test_a_consumed_approval_stays_spent_when_the_commit_is_refused():
    b = B()
    ledger = b.ReplayLedger()
    p = proposal("task.create")
    a = approval_for(p)
    assert admit(p, a, ledger=ledger).ok
    # Commit-time re-read finds a HOLD: nothing executes, and the approval is still spent.
    assert c.gate_code(gate(held=True, hold_reason="held"), proposal=p, approval=a, now=NOW) == "held"
    assert admit(p, a, ledger=ledger).code == "replayed"
