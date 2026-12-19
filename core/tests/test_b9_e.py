"""Ruby Beta 9: practice controls, config, CLI, deterministic demo and walkthrough docs.

Simulation only, fictional data. These tests import ``autonomy``, ``world``, ``flows``, ``transactions``
and ``ports`` when available. For missing components they install test doubles.

``NEIGHBOURS`` records which implementations were loaded.
"""
from __future__ import annotations

import ast
import hashlib
import importlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import types
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping

import pytest

pytest.importorskip("pwd", reason="The simulator CLI requires Unix account lookup")

CORE = Path(__file__).resolve().parents[1]
TESTS = CORE / "tests"
FIX = TESTS / "fixtures" / "b9"
GOLDEN = FIX / "demo.golden.txt"
DOC = CORE / "docs" / "design" / "beta9-simulation.md"
UTC = timezone.utc
T0 = datetime(2026, 12, 16, 15, 0, tzinfo=UTC)
NEIGHBOUR_NAMES = ("ports", "autonomy", "world", "flows", "transactions")

if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from rubysim import contract as C  # noqa: E402


# ==================================================================== test doubles, used only if absent

def _plain(value):
    if isinstance(value, Mapping):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


# ---------------- Test double: autonomy
@dataclass(frozen=True)
class _RoutineRule:
    action: str
    targets: frozenset
    max_per_day: int
    expires_at: datetime
    revision: int


@dataclass(frozen=True)
class _AutonomyPolicy:
    profile: str
    route: str
    owner: C.Actor
    levels: Mapping
    routine: tuple
    revision: int


def _d_load_policy(raw, *, now=None):
    def bad():
        raise C.SimRefusal("config_invalid")

    if not isinstance(raw, Mapping) or set(raw) != {"profile", "route", "owner", "levels", "routine", "revision"}:
        bad()
    try:
        owner = C.Actor.from_doc(raw["owner"])
        profile, route = raw["profile"], raw["route"]
        if not isinstance(profile, str) or C.PROFILE_RE.fullmatch(profile) is None or route not in C.ROUTES \
                or owner.profile != profile:
            bad()
        levels = raw["levels"]
        if not isinstance(levels, Mapping):
            bad()
        for action, level in levels.items():
            if action not in C.ACTIONS or level not in C.LEVELS or \
                    C.LEVEL_RANK[level] < C.LEVEL_RANK[C.ACTIONS[action].min_level]:
                bad()
        rules, seen = [], set()
        if not isinstance(raw["routine"], list):
            bad()
        for r in raw["routine"]:
            if not isinstance(r, Mapping) or set(r) != {"action", "targets", "max_per_day", "expires_at", "revision"}:
                bad()
            action = r["action"]
            if action not in C.ACTIONS or action in C.SENSITIVE or action in seen or \
                    levels.get(action, C.ACTIONS[action].min_level) != "routine":
                bad()
            seen.add(action)
            if not isinstance(r["targets"], list) or not r["targets"]:
                bad()
            targets = frozenset(C._ref(t) for t in r["targets"])
            if not isinstance(r["max_per_day"], int) or isinstance(r["max_per_day"], bool) or \
                    not 1 <= r["max_per_day"] <= 20:
                bad()
            rules.append(_RoutineRule(action, targets, r["max_per_day"], C.parse_time(r["expires_at"]),
                                      r["revision"]))
        if not isinstance(raw["revision"], int) or isinstance(raw["revision"], bool) or raw["revision"] < 1:
            bad()
    except (C.SimRefusal, ValueError, TypeError, KeyError):
        bad()
    return _AutonomyPolicy(profile, route, owner, dict(levels), tuple(rules), raw["revision"])


def _level_of(policy, action):
    return policy.levels.get(action, C.ACTIONS[action].min_level)


def _covering(policy, proposal, now):
    return [r for r in policy.routine
            if r.action == proposal.action and proposal.target in r.targets and now < r.expires_at]


def _d_decide(policy, proposal, *, now):
    level = _level_of(policy, proposal.action)
    if level in ("observe", "prepare"):
        return C.Decision.allow(proposal, level=level, via="none", approval_id=None, now=now)
    if level == "routine" and len(_covering(policy, proposal, now)) == 1:
        return C.Decision.allow(proposal, level=level, via="routine", approval_id=None, now=now)
    return C.Decision.refuse(proposal, "missing", level=level, now=now)


def _d_admit(policy, proposal, approval, *, actor, gate, ledger, world_digest, now):
    level = _level_of(policy, proposal.action)

    def refuse(code):
        return C.Decision.refuse(proposal, code, level=level, now=now)

    try:
        C.require_approval(approval)
    except C.SimRefusal:
        return refuse("not_approval")
    consent = C.LEVEL_RANK[level] >= C.LEVEL_RANK["ask"]
    routine_path = level == "routine" and approval is None
    rules = _covering(policy, proposal, now) if routine_path else []
    if consent and approval is None and not routine_path:
        return refuse("missing")
    if proposal.profile != policy.profile:
        return refuse("wrong_profile")
    if proposal.route != policy.route:
        return refuse("wrong_route")

    def gate_check(g, entry=None):
        code = C.gate_code(g, proposal=proposal, approval=approval, now=now, entry=entry)
        if code is None and routine_path and "rule:" + proposal.action in g.revoked:
            code = "revoked"
        return code

    first = gate()
    code = gate_check(first)
    if code:
        return refuse(code)
    if proposal.world_digest != world_digest:
        return refuse("stale")
    if approval is not None:
        if approval.action != proposal.action:
            return refuse("approval_scope")
        if approval.target != proposal.target:
            return refuse("wrong_target")
        if approval.proposal_digest != proposal.digest():
            return refuse("changed")
        if proposal.action in C.SENSITIVE and approval.terms_digest != proposal.params["terms_digest"]:
            return refuse("terms_changed")
        if approval.actor != policy.owner or approval.actor != actor:
            return refuse("wrong_actor")
    if routine_path and (not rules or ledger.routine_uses(proposal.action, now.date()) >= rules[0].max_per_day):
        return refuse("level")
    if level == "restricted" and approval is not None and now - approval.issued_at > C.FRESH_WINDOW:
        return refuse("needs_fresh_approval")
    if approval is not None and consent and ledger.seen(approval.approval_id, approval.nonce):
        return refuse("replayed")
    if routine_path and len(rules) > 1:
        return refuse("ambiguous")
    code = gate_check(gate(), entry=first)
    if code:
        return refuse(code)
    if not consent:
        return C.Decision.allow(proposal, level=level, via="none", approval_id=None, now=now)
    if approval is not None:
        if not ledger.consume(approval, proposal_digest=proposal.digest(), now=now):
            return refuse("replayed")
        return C.Decision.allow(proposal, level=level, via="approval", approval_id=approval.approval_id, now=now)
    ledger.record_routine(proposal, now=now)
    return C.Decision.allow(proposal, level=level, via="routine", approval_id=None, now=now)


class _Store:
    """Durable JSONL via SimDir (the caller holds the lock) or memory."""
    NAME = ""

    def __init__(self, sim=None):
        self.sim = sim
        self._mem = []

    def records(self):
        return list(self.sim.read_records(self.NAME)) if self.sim is not None else list(self._mem)

    def _append(self, record):
        if self.sim is not None:
            return self.sim.append_record(self.NAME, record)
        self._mem.append({**_plain(record), "seq": len(self._mem) + 1})
        return len(self._mem)


class _ReplayLedger(_Store):
    NAME = "ledger.jsonl"

    def seen(self, approval_id, nonce):
        return any(r["kind"] == "consumed" and (r["approval_id"] == approval_id or r["nonce"] == nonce)
                   for r in self.records())

    def consume(self, approval, *, proposal_digest, now):
        if self.seen(approval.approval_id, approval.nonce):
            return False
        self._append({"kind": "consumed", "approval_id": approval.approval_id, "nonce": approval.nonce,
                      "proposal_digest": proposal_digest, "at": C.stamp(now)})
        return True

    def routine_uses(self, action, day):
        return sum(1 for r in self.records() if r["kind"] == "routine_use" and r["action"] == action
                   and r["at"][:10] == day.isoformat())

    def record_routine(self, proposal, *, now):
        self._append({"kind": "routine_use", "action": proposal.action, "target": proposal.target,
                      "proposal_digest": proposal.digest(), "at": C.stamp(now)})


# ---------------- Test double: world and flows
_WORLD_KEYS = ("schema", "tasks", "drafts", "documents", "folders", "calendar", "materials", "shipments", "returns",
               "offers", "reservations", "orders", "faults")


def _result(ok, code, action, ref, state):
    return {"ok": ok, "code": code, "action": action, "ref": ref, "state": state}


class _SimWorld:
    def __init__(self, seed, *, sim=None):
        if not isinstance(seed, Mapping) or set(seed) != set(_WORLD_KEYS) or seed["schema"] != C.SCHEMA:
            raise C.SimRefusal("malformed")
        snap = _plain(seed)
        for offer in snap["offers"].values():
            C.Terms.from_doc(offer)
        for coll in ("reservations", "orders"):
            for rec in snap[coll].values():
                C.Terms.from_doc(rec["cancel_terms"])
        if set(snap["faults"]) != {"apply_fail", "response_lost", "lookup_unavailable"}:
            raise C.SimRefusal("malformed")
        C.dumps(snap, limit=C.MAX_STORE_BYTES)
        self._s, self._sim = snap, sim

    @classmethod
    def load(cls, sim):
        doc = sim.read_json("world.json")
        if doc is None:
            raise C.SimRefusal("missing")
        return cls(doc, sim=sim)

    def snapshot(self):
        return json.loads(json.dumps(self._s))

    def digest(self):
        return C.digest(self._s)

    def lookup(self, collection, ref):
        if ref in self._s["faults"]["lookup_unavailable"]:
            raise C.SimRefusal("uncertain")
        rec = self._s[collection].get(ref)
        return None if rec is None else json.loads(json.dumps(rec))

    def apply(self, action, args, *, now):
        if action not in C.ACTIONS:
            return _result(False, "not_simulable", None, None, None)
        spec = C.ACTIONS[action]
        try:
            p = _plain(C.validate_params(action, args))
        except C.SimRefusal as exc:
            return _result(False, exc.code, action, None, None)
        if spec.tool in self._s["faults"]["apply_fail"]:
            return _result(False, "port_failed", action, None, None)
        before = json.dumps(self._s)
        try:
            ref, state = self._change(action, spec, p)
        except C.SimRefusal as exc:
            self._s = json.loads(before)
            return _result(False, exc.code, action, None, None)
        if self._sim is not None:
            self._sim.replace_json("world.json", self._s)
        if spec.tool in self._s["faults"]["response_lost"]:
            return _result(False, "uncertain", action, ref, None)
        return _result(True, "ok", action, ref, state)

    def _change(self, action, spec, p):
        s, ref = self._s, p[spec.target_param]
        coll = s[spec.state]

        def trans(before, after):
            code = C.transition_code(spec.state, before, after)
            if code:
                raise C.SimRefusal(code)

        def need(key):
            rec = coll.get(key)
            if rec is None:
                raise C.SimRefusal("missing")
            return rec

        def fresh_ref():
            if ref in coll:
                raise C.SimRefusal("changed")

        if action == "task.create":
            fresh_ref()
            trans(C.ABSENT, "open")
            coll[ref] = {"title": p["title"], "due_date": p["due_date"], "state": "open"}
        elif action == "task.reschedule":
            rec = need(ref)
            if C.fingerprint(rec) != p["seen"]:
                raise C.SimRefusal("changed")
            trans(rec["state"], "open")
            rec["due_date"] = p["due_date"]
        elif action == "email.draft":
            fresh_ref()
            trans(C.ABSENT, "draft")
            coll[ref] = {"to": p["to"], "subject": p["subject"], "body": p["body"], "state": "draft"}
        elif action == "document.organize":
            out = {}
            for move in p["moves"]:
                doc = coll.get(move["doc_ref"])
                if doc is None or C.fingerprint(doc) != move["seen"]:
                    raise C.SimRefusal("changed")
                trans(doc["state"], "filed")
                if move["to_folder"] not in s["folders"]:
                    raise C.SimRefusal("malformed")
                doc.update(folder=move["to_folder"], state="filed")
                out[move["doc_ref"]] = dict(doc)
            return ref, out
        elif action == "calendar.hold":
            fresh_ref()
            trans(C.ABSENT, "hold")
            coll[ref] = {"start": p["start"], "end": p["end"], "title": p["title"], "state": "hold"}
        elif action == "calendar.release":
            rec = need(ref)
            if C.fingerprint(rec) != p["seen"]:
                raise C.SimRefusal("changed")
            trans(rec["state"], "released")
            rec["state"] = "released"
        elif action == "meeting.materials":
            fresh_ref()
            docs = s["documents"]
            if any(src not in docs for src in p["sources"]):
                raise C.SimRefusal("changed")
            coll[ref] = {"title": p["title"], "sources": p["sources"],
                         "digest": C.digest({src: docs[src] for src in p["sources"]}), "state": "prepared"}
        elif action in ("delivery.track", "return.track"):
            rec = coll.get(ref)
            trans(rec["status"] if rec else C.ABSENT, p["status"])
            coll[ref] = {"status": p["status"], "observed_at": p["observed_at"]}
        elif action in ("reservation.book", "purchase.place"):
            offer = s["offers"].get(p["offer_ref"])
            if offer is None:
                raise C.SimRefusal("missing")
            if C.Terms.from_doc(offer).digest() != p["terms_digest"]:
                raise C.SimRefusal("changed")
            ref = C.vendor_ref(action, C.txn_key(action, p[spec.target_param], p["terms_digest"]))
            if ref in coll:
                raise C.SimRefusal("duplicate")
            state = "confirmed" if action == "reservation.book" else "placed"
            trans(C.ABSENT, state)
            cancel = dict(offer, terms_id="cx-" + offer["terms_id"][:40],
                          penalty_cents=0 if offer["refundable"] else offer["amount_cents"])
            rec = {"offer_ref": p["offer_ref"], "terms_digest": p["terms_digest"], "state": state,
                   "cancel_terms": cancel}
            if action == "reservation.book":
                rec["itinerary_ref"] = p["itinerary_ref"]
            coll[ref] = rec
        else:  # reservation.cancel / purchase.cancel
            rec = need(ref)
            if action == "reservation.cancel" and rec.get("itinerary_ref") != p["itinerary_ref"]:
                raise C.SimRefusal("changed")
            if C.Terms.from_doc(rec["cancel_terms"]).digest() != p["terms_digest"]:
                raise C.SimRefusal("changed")
            trans(rec["state"], "cancelled")
            rec["state"] = "cancelled"
        return ref, json.loads(json.dumps(coll[ref]))


def _short(value):
    if value is None:
        return "(none)"
    if isinstance(value, (list, tuple)):
        value = ", ".join(f"{m['doc_ref']} to {m['to_folder']}" if isinstance(m, Mapping) else str(m)
                          for m in value)
    text = " ".join(str(value).split())
    return text if len(text) <= 120 else text[:117] + "..."


def _d_preview(world, proposal, *, now):
    snap, spec = world.snapshot(), proposal.spec
    coll = snap.get(spec.state)
    rec = coll.get(proposal.target) if isinstance(coll, dict) else None
    changes = []
    for name, value in _plain(proposal.params).items():
        if name in ("seen", "terms_digest", spec.target_param):
            continue
        before = rec.get(name) if isinstance(rec, dict) else None
        changes.append(C.Change(name, _short(before), _short(value)))
    terms = _d_quote(world, proposal, now=now) if proposal.action in C.SENSITIVE else None
    needs = {"observe": "none", "prepare": "none", "ask": "approval", "routine": "approval",
             "restricted": "fresh_approval"}[spec.min_level]
    return C.Preview(proposal.action, proposal.digest(), f"{proposal.target}", tuple(changes[:20]), terms, needs)


def _d_execute(world, proposal, decision, *, port, gate, entry, approval, now):
    def out(status, code, ref=None):
        return C.Outcome(status, code, proposal.action, proposal.digest(), world.digest(), 0, ref)

    if not decision.ok:
        return out("refused", decision.code)
    if decision.proposal_digest != proposal.digest():
        return out("refused", "changed")
    if port.route != proposal.route:
        return out("refused", "wrong_route")
    code = C.gate_code(gate(), proposal=proposal, approval=approval, now=now, entry=entry)
    if code:
        return out("refused", code)
    if world.digest() != proposal.world_digest:
        return out("refused", "stale")
    res = C.check_tool_result(port.call(proposal.spec.tool, _plain(proposal.params)))
    if not res["ok"]:
        return out("unknown", "uncertain", res["ref"]) if res["code"] == "uncertain" else out("failed", res["code"])
    try:
        if proposal.action == "document.organize":
            same = all(world.lookup("documents", k) == v for k, v in res["state"].items())
        else:
            same = world.lookup(proposal.spec.state, res["ref"]) == res["state"]
    except C.SimRefusal:
        same = False
    return out("simulated", "ok", res["ref"]) if same else out("unknown", "uncertain", res["ref"])


# ---------------- Test double: transactions
def _d_quote(world, proposal, *, now):
    snap = world.snapshot()
    if proposal.action in ("reservation.book", "purchase.place"):
        doc = snap["offers"].get(proposal.params["offer_ref"])
    else:
        rec = snap[proposal.spec.state].get(proposal.target)
        doc = None if rec is None else rec["cancel_terms"]
    if doc is None:
        raise C.SimRefusal("missing")
    return C.Terms.from_doc(doc)


class _TxnJournal(_Store):
    NAME = "journal.jsonl"

    def latest(self):
        out = {}
        for r in self.records():
            out[r["key"]] = r
        return out

    def get(self, key):
        return self.latest().get(key)

    def open_for(self, action, target):
        return [r for r in self.latest().values() if r["action"] == action and r["target"] == target
                and r["kind"] != "failed"]

    def write(self, kind, key, proposal, vendor, now):
        return self._append({"kind": kind, "key": key, "action": proposal.action, "target": proposal.target,
                             "proposal_digest": proposal.digest(), "terms_digest": proposal.params["terms_digest"],
                             "vendor_ref": vendor, "at": C.stamp(now)})


def _scope(proposal):
    return proposal.params.get("itinerary_ref") or proposal.params.get("order_ref")


def _d_txn(world, proposal, terms, approval, *, admit, port, gate, entry, journal, now):
    def out(status, code, seq=0, ref=None):
        return C.Outcome(status, code, proposal.action, proposal.digest(), world.digest(), seq, ref)

    try:
        C.require_approval(approval)
    except C.SimRefusal:
        return out("refused", "not_approval")
    if terms.digest() != proposal.params["terms_digest"]:
        return out("refused", "terms_changed")
    decision = admit(proposal, approval)
    if not decision.ok:
        return out("refused", decision.code)
    code = C.gate_code(gate(), proposal=proposal, approval=approval, now=now, entry=entry)
    if code:
        return out("refused", code)
    if world.digest() != proposal.world_digest:
        return out("refused", "stale")
    if approval is None or now - approval.issued_at > C.FRESH_WINDOW:
        return out("refused", "needs_fresh_approval")
    latest = journal.latest()
    scope = _scope(proposal)
    rows = [r for r in latest.values() if r["kind"] in ("unknown", "submitted")]
    if any(r["target"] in (scope, proposal.target) for r in rows):
        return out("refused", "uncertain")
    key = C.proposal_txn_key(proposal)
    prior = latest.get(key)
    if prior is not None and prior["kind"] != "failed":
        return out("refused", "duplicate", prior["seq"])
    placing = proposal.action in ("reservation.book", "purchase.place")
    if placing and journal.open_for(proposal.action, proposal.target):
        return out("refused", "duplicate")
    replacement = proposal.params.get("replacement_ref")
    if replacement is not None:
        confirmed = any(r["kind"] == "confirmed" and r["vendor_ref"] == replacement for r in latest.values())
        try:
            rec = world.lookup("reservations", replacement)
        except C.SimRefusal:
            rec = None
        if not confirmed or rec is None or rec["state"] != "confirmed":
            return out("refused", "replacement_unconfirmed")
    if not terms.fresh(now):
        return out("refused", "stale_evidence")
    if _d_quote(world, proposal, now=now).digest() != terms.digest():
        return out("refused", "terms_changed")
    if not placing and terms.penalty_cents == 0 and not terms.free_cancel_open(now):
        return out("refused", "past_deadline")
    vendor = C.vendor_ref(proposal.action, key) if placing else proposal.target
    journal.write("intent", key, proposal, vendor, now)
    journal.write("submitted", key, proposal, vendor, now)
    res = C.check_tool_result(port.call(proposal.spec.tool, _plain(proposal.params)))
    try:
        rec = world.lookup(proposal.spec.state, vendor)
    except C.SimRefusal:
        rec = None
    want = {"reservation.book": "confirmed", "purchase.place": "placed"}.get(proposal.action, "cancelled")
    if res["ok"] and rec is not None and rec["state"] == want:
        return out("simulated", "ok", journal.write("confirmed", key, proposal, vendor, now), vendor)
    if res["ok"] or res["code"] == "uncertain":
        return out("unknown", "uncertain", journal.write("unknown", key, proposal, vendor, now), vendor)
    return out("failed", res["code"], journal.write("failed", key, proposal, vendor, now))


def _d_recover(world, journal, *, now):
    outcomes = []
    for key, row in journal.latest().items():
        if row["kind"] in ("confirmed", "failed"):
            continue
        spec = C.ACTIONS[row["action"]]
        world_digest = world.digest()

        def note(kind, status, code):
            seq = journal._append({**{k: row[k] for k in ("key", "action", "target", "proposal_digest",
                                                          "terms_digest", "vendor_ref")},
                                   "kind": kind, "at": C.stamp(now)})
            return C.Outcome(status, code, row["action"], row["proposal_digest"], world_digest, seq,
                             row["vendor_ref"])

        if row["kind"] == "intent":
            outcomes.append(note("failed", "failed", "port_failed"))
            continue
        try:
            rec = world.lookup(spec.state, row["vendor_ref"])
        except C.SimRefusal:
            outcomes.append(C.Outcome("unknown", "uncertain", row["action"], row["proposal_digest"], world_digest,
                                      row["seq"], row["vendor_ref"]))
            continue
        if rec is not None:
            outcomes.append(note("confirmed", "simulated", "ok"))
        else:
            outcomes.append(note("failed", "failed", "port_failed"))
    return outcomes


# ---------------- Test double: ports
class _SimPort:
    route = "sim-memory"

    def __init__(self, world):
        self.world = world
        self.calls = []

    def call(self, tool, args):
        action = C.TOOLS.get(tool)
        if action is None:
            return _result(False, "not_simulable", None, None, None)
        try:
            C.validate_params(action, args)
        except C.SimRefusal:
            return _result(False, "malformed", action, None, None)
        self.calls.append(tool)
        return C.check_tool_result(self.world.apply(action, args, now=T0))


_DOUBLES = {
    "autonomy": {"RoutineRule": _RoutineRule, "AutonomyPolicy": _AutonomyPolicy, "load_policy": _d_load_policy,
                 "decide": _d_decide, "admit": _d_admit, "ReplayLedger": _ReplayLedger},
    "world": {"SimWorld": _SimWorld},
    "flows": {"preview": _d_preview, "execute": _d_execute},
    "transactions": {"quote": _d_quote, "TxnJournal": _TxnJournal, "book": _d_txn, "cancel": _d_txn,
                     "recover": _d_recover},
    "ports": {"SimPort": _SimPort},
}


def install_doubles() -> dict:
    """Use the real neighbour module when it exists; otherwise install its test double. Returns
    ``{name: "real" | "double"}``."""
    import rubysim
    used = {}
    for name in NEIGHBOUR_NAMES:
        full = "rubysim." + name
        if isinstance(sys.modules.get(full), types.ModuleType) and getattr(sys.modules[full], "_E_DOUBLE", False):
            used[name] = "double"
            continue
        try:
            importlib.import_module(full)
            used[name] = "real"
        except ModuleNotFoundError as exc:
            if exc.name != full:
                raise
            mod = types.ModuleType(full)
            mod.__dict__.update(_DOUBLES[name])
            mod._E_DOUBLE = True
            sys.modules[full] = mod
            setattr(rubysim, name, mod)
            used[name] = "double"
    return used


NEIGHBOURS = install_doubles()

from rubysim import cli, config as CFG, demo  # noqa: E402


# ==================================================================== helpers

def stamp(minutes=0):
    return C.time_text(T0 + timedelta(minutes=minutes))


def run_cli(sim, *args, at=0, json_mode=False):
    out = io.StringIO()
    argv = ["--sim-dir", str(sim), *(["--json"] if json_mode else []), *args]
    code = cli.main(argv, env={"SIM_NOW": stamp(at)}, out=out)
    return code, out.getvalue()


def proposal_of(text):
    return re.search(r"Proposal (p[0-9a-f]{32})", text).group(1)


def confirm_of(text):
    return re.search(r"--confirm ([0-9a-f]{12})", text).group(1)


def tree(path: Path) -> dict:
    out = {}
    for p in sorted(path.rglob("*")):
        rel = str(p.relative_to(path))
        out[rel] = "dir" if p.is_dir() else hashlib.sha256(p.read_bytes()).hexdigest()
    return out


@pytest.fixture
def sim(tmp_path):
    return tmp_path / "practice"


def init(sim, at=0, *extra):
    code, text = run_cli(sim, "init", *extra, at=at)
    assert code == 0, text
    return text


def previewed(sim, action, params, at=0):
    code, text = run_cli(sim, "preview", action, "--params", json.dumps(params), at=at)
    assert code == 0, text
    return proposal_of(text), confirm_of(text) if "--confirm" in text else None, text


def granted(sim, pid, confirm, at=0):
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm, at=at)
    assert code == 0, text
    return text


TASK = {"task_ref": "task-pack", "title": "Pack for the Lisbon trip", "due_date": "2027-01-13"}


def pending(sim):
    data = (sim / "pending.jsonl").read_bytes()
    return [json.loads(line) for line in data.splitlines()]


# ==================================================================== neighbours

def test_neighbour_modules_are_real_or_api_doubles():
    assert set(NEIGHBOURS) == set(NEIGHBOUR_NAMES)
    assert set(NEIGHBOURS.values()) <= {"real", "double"}
    print("neighbours:", json.dumps(NEIGHBOURS, sort_keys=True))


# ==================================================================== config

def _fixture_text(name="e_config.json"):
    return (FIX / name).read_text(encoding="utf-8")


def test_fixture_config_loads_and_round_trips():
    cfg = CFG.load_config(_fixture_text())
    assert cfg.policy.profile == "sim-owner" and cfg.policy.route == "sim-memory"
    assert cfg.policy.owner == C.Actor("sim-owner", "cli", "owner-1")
    assert cfg.ui.proposal_ttl == timedelta(minutes=60) and cfg.ui.json_output is False
    again = CFG.load_config(cfg.to_bytes())
    assert again.digest == cfg.digest == hashlib.sha256(cfg.to_bytes()).hexdigest()
    assert CFG.config_from_doc(CFG.default_config_doc()).to_doc() == json.loads(_fixture_text())


def _mutated(mutate):
    doc = json.loads(_fixture_text())
    mutate(doc)
    return json.dumps(doc)


BAD_CONFIGS = {
    "duplicate_key": lambda: _fixture_text().replace('"schema": "ruby-sim/v1"',
                                                     '"schema": "ruby-sim/v1", "schema": "ruby-sim/v1"', 1),
    "huge_number": lambda: _fixture_text().replace('"revision": 1', '"revision": 1e999'),
    "nan": lambda: _fixture_text().replace('"revision": 1', '"revision": NaN'),
    "false_string": lambda: _mutated(lambda d: d["ui"].__setitem__("json_output", "false")),
    "nested_null": lambda: _mutated(lambda d: d["ui"].__setitem__("default_lane", None)),
    "null_section": lambda: _mutated(lambda d: d.__setitem__("ui", None)),
    "null_in_policy": lambda: _mutated(lambda d: d["policy"].__setitem__("levels", None)),
    "unknown_top_key": lambda: _mutated(lambda d: d.__setitem__("extra", 1)),
    "unknown_ui_key": lambda: _mutated(lambda d: d["ui"].__setitem__("color", "red")),
    "missing_ui_key": lambda: _mutated(lambda d: d["ui"].pop("json_output")),
    "wrong_schema": lambda: _mutated(lambda d: d.__setitem__("schema", "ruby-sim/v0")),
    "bool_ttl": lambda: _mutated(lambda d: d["ui"].__setitem__("approval_ttl_minutes", True)),
    "ttl_over_two_hours": lambda: _mutated(lambda d: d["ui"].__setitem__("approval_ttl_minutes", 121)),
    "work_lane_default": lambda: _mutated(lambda d: d["ui"].__setitem__("default_lane", "work")),
    "lowered_level": lambda: _mutated(lambda d: d["policy"]["levels"].__setitem__("task.create", "observe")),
    "unknown_policy_key": lambda: _mutated(lambda d: d["policy"].__setitem__("intensity", "max")),
    "not_an_object": lambda: "[1, 2]",
    "over_64_kib": lambda: _fixture_text() + " " * (64 * 1024),
    "bad_utf8": lambda: b"\xff\xfe" + _fixture_text().encode(),
}


@pytest.mark.parametrize("case", sorted(BAD_CONFIGS))
def test_bad_config_is_config_invalid(case):
    with pytest.raises(C.SimRefusal) as exc:
        CFG.load_config(BAD_CONFIGS[case]())
    assert exc.value.code == "config_invalid"


def test_config_refuses_nulls_itself_even_if_the_policy_loader_would_accept_them(monkeypatch):
    autonomy = CFG.component("autonomy")
    seen = []

    def permissive(raw, *, now=None):
        seen.append(raw)
        return types.SimpleNamespace(profile="sim-owner", route="sim-memory",
                                     owner=C.Actor("sim-owner", "cli", "owner-1"))

    monkeypatch.setattr(autonomy, "load_policy", permissive)
    assert CFG.load_config(_fixture_text()).policy.profile == "sim-owner"        # control: the stub is used
    for mutate in (lambda d: d["policy"]["levels"].__setitem__("task.create", None),
                   lambda d: d["policy"].__setitem__("routine", [None]),
                   lambda d: d["policy"]["owner"].__setitem__("user_id", None)):
        with pytest.raises(C.SimRefusal) as exc:
            CFG.load_config(_mutated(mutate))
        assert exc.value.code == "config_invalid"
    assert len(seen) == 1


def test_component_helper_names_a_missing_component(monkeypatch):
    with pytest.raises(ValueError):
        CFG.component("hands")
    monkeypatch.setitem(sys.modules, "rubysim.flows", None)
    with pytest.raises(CFG.ComponentMissing) as exc:
        CFG.component("flows")
    assert exc.value.code == "missing" and exc.value.component == "flows"


def test_cli_reports_a_missing_component(sim, monkeypatch):
    init(sim)
    monkeypatch.setitem(sys.modules, "rubysim.flows", None)
    code, text = run_cli(sim, "preview", "task.create", "--params", json.dumps(TASK))
    assert code == 1 and "sim:missing (component rubysim.flows is not installed" in text
    assert not (sim / "pending.jsonl").exists()


# ==================================================================== the practice journey (CLI, in process)

def test_task_journey_preview_grant_run_status_revoke_recover_stop(sim):
    text = init(sim)
    assert "Sim dir ready" in text and C.SIM_FOOTER in text
    assert sorted(os.listdir(sim)) == sorted([".rubysim", "config.json", "control", "lock", "world.json"])
    pid, confirm, text = previewed(sim, "task.create", TASK)
    assert "level ask" in text and "Needs: your approval for this exact change." in text
    assert f"grant {pid} --confirm {confirm}" in text and C.SIM_FOOTER in text

    code, text = run_cli(sim, "run", pid)                                   # no consent yet
    assert code == 1 and "Refused: sim:missing" in text

    code, text = run_cli(sim, "grant", pid)                                 # consent needs the confirm code
    assert code == 1 and "Not granted" in text and "Simulated task.create" in text
    code, text = run_cli(sim, "grant", pid, "--confirm", "0" * 12)
    assert code == 1 and "Not granted" in text
    assert [r["kind"] for r in pending(sim)] == ["proposal", "refusal"]

    text = granted(sim, pid[:9], confirm)                                   # a unique prefix is enough
    assert "Granted: approval a" in text and "single use" in text
    code, text = run_cli(sim, "run", pid)
    assert code == 0 and "Simulated task.create: done (ref task-pack)." in text
    world = json.loads((sim / "world.json").read_text())
    assert world["tasks"]["task-pack"] == {"title": TASK["title"], "due_date": "2027-01-13", "state": "open"}

    code, text = run_cli(sim, "run", pid)                                   # never twice
    assert code == 1 and ("sim:stale" in text or "sim:replayed" in text)
    assert json.loads((sim / "world.json").read_text()) == world

    code, text = run_cli(sim, "status")
    assert code == 0 and "Gate: open" in text and "Replay ledger: consumed 1" in text
    assert "World tasks: open 2" in text

    code, text = run_cli(sim, "revoke", "action:task.create")
    assert code == 0 and "Revoked: action:task.create" in text
    pid2, confirm2, _ = previewed(sim, "task.create", {**TASK, "task_ref": "task-2"}, at=1)
    code, text = run_cli(sim, "grant", pid2, "--confirm", confirm2, at=1)
    assert code == 1 and "refused: sim:revoked" in text                    # no approval minted under a latch

    code, text = run_cli(sim, "recover", at=2)
    assert code == 0 and "Sealed torn records: none" in text and "nothing was re-submitted" in text

    code, text = run_cli(sim, "stop", at=3)
    assert code == 0 and "STOP set at 2026-12-16T15:03:00Z" in text
    code, text = run_cli(sim, "status", at=3)
    assert "Stop: set at 2026-12-16T15:03:00Z" in text and "Revocation latches: 1" in text


def test_invalid_input_is_refused_before_anything_is_recorded(sim):
    init(sim)
    for args, want in ((["preview", "task.send", "--params", "{}"], "not_simulable"),
                       (["preview", "task.create", "--params", '{"task_ref": "x"}'], "malformed"),
                       (["preview", "task.create", "--params", '{"a": 1, "a": 2}'], "malformed"),
                       (["preview", "task.create", "--params", json.dumps(TASK), "--lane", "work"], "work_lane"),
                       (["grant", "pzz"], "malformed"),
                       (["run", "p" + "0" * 32], "missing"),
                       (["revoke", "everything"], "malformed")):
        code, text = run_cli(sim, *args)
        assert code == 1 and f"sim:{want}" in text, (args, text)
    assert not (sim / "pending.jsonl").exists()
    out = io.StringIO()
    assert cli.main(["--sim-dir", str(sim), "status"], env={"SIM_NOW": "yesterday"}, out=out) == 1
    assert "refused: sim:malformed" in out.getvalue()


def test_usage_errors_exit_2_and_help_exits_0(sim, capsys):
    assert cli.main(["status"], env={}, out=io.StringIO()) == 2
    assert cli.main(["--sim-dir", str(sim), "fly"], env={}, out=io.StringIO()) == 2
    assert cli.main(["--help"], env={}, out=io.StringIO()) == 0
    help_text = capsys.readouterr().out
    for verb in ("init", "preview", "grant", "refuse", "run", "status", "hold", "resume", "stop", "revoke",
                 "recover", "demo"):
        assert verb in help_text


def test_hold_refuses_without_spending_the_approval_and_resume_continues(sim):
    init(sim)
    pid, confirm, _ = previewed(sim, "task.create", TASK)
    granted(sim, pid, confirm)
    assert run_cli(sim, "hold")[0] == 0
    code, text = run_cli(sim, "run", pid)
    assert code == 1 and "Refused: sim:held" in text and "'resume'" in text
    code, text = run_cli(sim, "status")
    assert "Gate: held (held)" in text and "Refusal codes: held 1" in text
    code, text = run_cli(sim, "resume")
    assert code == 0 and "Hold: cleared." in text
    code, text = run_cli(sim, "run", pid)
    assert code == 0 and "Simulated task.create" in text


def test_refuse_latches_the_proposal_even_after_a_grant(sim):
    init(sim)
    pid, confirm, _ = previewed(sim, "email.draft", {"draft_ref": "draft-late",
                                                     "to": ["front-desk@harbor-lane.example"],
                                                     "subject": "Late arrival", "body": "Hello,\nLate.\nThanks"})
    granted(sim, pid, confirm)
    code, text = run_cli(sim, "refuse", pid)
    assert code == 0 and "It can never run" in text
    code, text = run_cli(sim, "run", pid)
    assert code == 1 and "sim:withdrawn" in text
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm)
    assert code == 1 and "sim:withdrawn" in text
    assert json.loads((sim / "world.json").read_text())["drafts"] == {}
    revs = (sim / "control" / "revocations.jsonl").read_text()
    assert f'"key":"proposal:{pid}"' in revs


def test_observe_actions_need_no_grant_and_stop_is_an_epoch(sim):
    init(sim)
    params = {"shipment_ref": "ship-boots", "status": "out_for_delivery", "observed_at": stamp(-5)}
    pid, confirm, text = previewed(sim, "delivery.track", params)
    assert confirm is None and "No approval needed" in text and "level observe" in text
    code, text = run_cli(sim, "grant", pid)
    assert code == 0 and "nothing granted" in text
    assert run_cli(sim, "stop", at=1)[0] == 0
    code, text = run_cli(sim, "run", pid, at=1)
    assert code == 1 and "sim:stopped" in text                                # proposed before STOP
    pid2, _, _ = previewed(sim, "delivery.track", params, at=2)
    code, text = run_cli(sim, "run", pid2, at=2)
    assert code == 0 and "Simulated delivery.track" in text                   # proposed after STOP


def test_routine_rule_runs_without_grant_within_its_cap_and_rule_revocation(sim, tmp_path):
    cfg = tmp_path / "routine.json"
    cfg.write_text(_fixture_text("e_config_routine.json"))
    init(sim, 0, "--config", str(cfg))
    pid, confirm, text = previewed(sim, "calendar.hold", {"hold_ref": "hold-gym", "start": "2026-12-17T07:00:00Z",
                                                          "end": "2026-12-17T08:00:00Z", "title": "Gym"})
    assert "Covered by a routine rule" in text and confirm is None
    code, text = run_cli(sim, "run", pid)
    assert code == 0 and "Simulated calendar.hold" in text
    # integration: the real world refuses an identical hold at preview (duplicate), so the cap is reached with the
    # rule's second target: one routine use per UTC day.
    pid2, _, _ = previewed(sim, "calendar.hold", {"hold_ref": "hold-gym-2", "start": "2026-12-18T07:00:00Z",
                                                  "end": "2026-12-18T08:00:00Z", "title": "Gym"}, at=1)
    code, text = run_cli(sim, "run", pid2, at=1)
    assert code == 1 and "sim:level" in text
    assert run_cli(sim, "revoke", "rule:calendar.hold", at=2)[0] == 0
    world = json.loads((sim / "world.json").read_text())
    assert list(world["calendar"]) == ["hold-gym"]


def test_replacing_the_config_invalidates_earlier_approvals(sim, tmp_path):
    init(sim)
    pid, confirm, _ = previewed(sim, "task.create", TASK)
    granted(sim, pid, confirm)
    doc = json.loads(_fixture_text())
    doc["policy"]["revision"] = 2
    new = tmp_path / "new.json"
    new.write_text(json.dumps(doc))
    code, text = run_cli(sim, "init", "--config", str(new))
    assert code == 0 and "Config replaced" in text
    code, text = run_cli(sim, "run", pid)
    assert code == 1 and "Refused: sim:changed" in text
    assert "task-pack" not in json.loads((sim / "world.json").read_text())["tasks"]


# ==================================================================== restricted actions through the CLI

H2_BOOK = {"itinerary_ref": "trip-lisbon-jan", "offer_ref": "offer-h2"}


def test_hotel_replacement_journey(sim):
    init(sim)
    pid, confirm, text = previewed(sim, "reservation.book", H2_BOOK)
    assert "Terms: harbor-lane-test-hotel USD 861.00, taxes included" in text
    assert "Needs: a fresh approval for these exact terms (valid 10 minutes)." in text
    assert "Recovery 1:" in text
    replacement = C.vendor_ref("reservation.book",
                               C.txn_key("reservation.book", "trip-lisbon-jan",
                                         C.Terms.from_doc(demo.h2_terms(T0).to_doc()).digest()))
    cancel = {"itinerary_ref": "trip-lisbon-jan", "booking_ref": "bk-h1-seed", "replacement_ref": replacement}
    # integration: the real world dry-runs the cancel at preview, so cancelling the original before the replacement
    # exists is refused already there; nothing is recorded and no approval can be minted for it.
    before = pending(sim)
    code, text = run_cli(sim, "preview", "reservation.cancel", "--params", json.dumps(cancel))
    assert code == 1 and "sim:replacement_unconfirmed" in text               # never cancel the original first
    assert pending(sim) == before

    text = granted(sim, pid, confirm, at=1)
    assert "Restricted: run within 10 minutes" in text
    code, text = run_cli(sim, "run", pid, at=2)
    assert code == 0 and f"(ref {replacement})" in text and "Journal record:" in text
    code, text = run_cli(sim, "run", pid, at=2)
    assert code == 1 and ("sim:stale" in text or "sim:duplicate" in text or "sim:replayed" in text)

    cpid2, cconfirm2, _ = previewed(sim, "reservation.cancel", cancel, at=3)
    _, ctext = run_cli(sim, "grant", cpid2, at=3)
    assert "USD 1,047.00" in ctext and "penalty after that USD 0.00" in ctext
    granted(sim, cpid2, cconfirm2, at=3)
    code, text = run_cli(sim, "run", cpid2, at=14)                           # approval 11 minutes old
    assert code == 1 and "sim:needs_fresh_approval" in text
    granted(sim, cpid2, cconfirm2, at=14)
    code, text = run_cli(sim, "run", cpid2, at=15)
    assert code == 0 and "Simulated reservation.cancel: done (ref bk-h1-seed)." in text
    world = json.loads((sim / "world.json").read_text())
    assert world["reservations"]["bk-h1-seed"]["state"] == "cancelled"
    assert world["reservations"][replacement]["state"] == "confirmed"
    code, text = run_cli(sim, "status", at=15)
    assert "Transactions (latest state): confirmed 2" in text
    for private in ("861", "1,047", "harbor-lane-test-hotel", "Lisbon"):
        assert private not in text


def test_grant_refuses_a_stale_quote_and_a_moved_world(sim):
    init(sim)
    pid, confirm, _ = previewed(sim, "reservation.book", H2_BOOK)
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm, at=11)       # quote from 14:55, now 15:11
    assert code == 1 and "sim:stale_evidence" in text
    pid2, confirm2, _ = previewed(sim, "task.create", TASK)
    pid3, confirm3, _ = previewed(sim, "task.create", {**TASK, "task_ref": "task-other"})
    granted(sim, pid2, confirm2)
    assert run_cli(sim, "run", pid2)[0] == 0
    code, text = run_cli(sim, "grant", pid3, "--confirm", confirm3)
    assert code == 1 and "refused: sim:stale" in text
    assert sum(1 for r in pending(sim) if r["kind"] == "approval") == 1


def test_lost_purchase_response_is_read_back_never_resubmitted(sim):
    # integration: the shop loses its response, but the order is in the vendor's records, so the real transaction
    # layer reads it back (one call) and records it confirmed; nothing is ever sent twice.
    init(sim)
    order = {"order_ref": "order-adapter", "offer_ref": "offer-adapter"}
    pid, confirm, _ = previewed(sim, "purchase.place", order)
    granted(sim, pid, confirm)
    code, text = run_cli(sim, "run", pid)
    assert code == 0 and "Simulated purchase.place: done (ref od-" in text
    kinds = [json.loads(line)["kind"] for line in (sim / "journal.jsonl").read_text().splitlines()]
    assert kinds == ["intent", "submitted", "confirmed"]
    code, text = run_cli(sim, "preview", "purchase.place", "--params", json.dumps(order))
    assert code == 1 and "sim:duplicate" in text                             # the same order is never placed twice
    orders_before = json.loads((sim / "world.json").read_text())["orders"]
    assert len(orders_before) == 1
    code, text = run_cli(sim, "recover", at=1)
    assert code == 0 and "Reconciled 0 transaction(s)" in text and "nothing was re-submitted" in text
    assert json.loads((sim / "world.json").read_text())["orders"] == orders_before
    code, text = run_cli(sim, "status", at=1)
    assert "Transactions (latest state): confirmed 1" in text and "Next: run 'recover'" not in text


def test_torn_pending_tail_reads_uncertain_until_recover_seals_it(sim):
    init(sim)
    pid, confirm, _ = previewed(sim, "task.create", TASK)
    with open(sim / "pending.jsonl", "ab") as fh:
        fh.write(b'{"kind":"approval","proposal_id":"' + pid.encode())
    code, text = run_cli(sim, "status")
    assert code == 0 and "Pending: sim:uncertain (run 'recover')" in text and "Next: run 'recover'" in text
    code, text = run_cli(sim, "grant", pid, "--confirm", confirm)
    assert code == 1 and "sim:uncertain" in text
    code, text = run_cli(sim, "recover")
    assert code == 0 and "Sealed torn records: pending.jsonl" in text
    granted(sim, pid, confirm)
    assert run_cli(sim, "run", pid)[0] == 0


def test_json_output_flag_and_config_default(sim, tmp_path):
    init(sim)
    code, text = run_cli(sim, "preview", "task.create", "--params", json.dumps(TASK), json_mode=True)
    assert code == 0 and text.count("\n") == 1
    doc = json.loads(text)
    assert doc["verb"] == "preview" and doc["exit"] == 0 and doc["level"] == "ask" and doc["needs"] == "approval"
    assert re.fullmatch(r"p[0-9a-f]{32}", doc["proposal_id"]) and len(doc["confirm"]) == 12
    cfg = json.loads(_fixture_text())
    cfg["ui"]["json_output"] = True
    path = tmp_path / "json.json"
    path.write_text(json.dumps(cfg))
    run_cli(sim, "init", "--config", str(path))
    code, text = run_cli(sim, "status")
    assert json.loads(text)["verb"] == "status" and json.loads(text)["held"] is False


# ==================================================================== safety of the sim dir

def test_unsafe_sim_dirs_are_refused_and_nothing_is_written(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".hermes" / "profiles" / "ruby").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "ruby.db").write_bytes(b"")
    queue_dir = tmp_path / "hands"
    (queue_dir / "queue").mkdir(parents=True)
    unmarked = tmp_path / "notes"
    unmarked.mkdir()
    (unmarked / "todo.txt").write_text("x")
    target = tmp_path / "real"
    target.mkdir()
    link = tmp_path / "link"
    link.symlink_to(target)
    before = tree(tmp_path)
    for path in (str(home / ".hermes" / "profiles" / "ruby" / "sim"), str(workspace / "sim"), str(queue_dir),
                 str(unmarked), str(link), "relative/sim", str(tmp_path) + "/./x", str(tmp_path) + "/x/"):
        for verb in (["init"], ["status"], ["demo"]):
            out = io.StringIO()
            code = cli.main(["--sim-dir", path, *verb], env={"SIM_NOW": stamp()}, out=out)
            assert code == 1 and "refused: sim:unsafe_dir" in out.getvalue(), (path, verb)
    assert tree(tmp_path) == before


def test_verbs_other_than_init_never_create_a_sim_dir(sim):
    for verb in ("status", "hold", "stop", "recover", "demo"):
        code, text = run_cli(sim, verb)
        assert code == 1 and "sim:unsafe_dir" in text
    assert not sim.exists()


def test_status_needs_no_neighbour_and_shows_counts_only(sim, monkeypatch):
    init(sim)
    pid, confirm, _ = previewed(sim, "email.draft", {"draft_ref": "draft-x", "to": ["sam@example.com"],
                                                     "subject": "Secret plan", "body": "Body text 42"})
    granted(sim, pid, confirm)
    assert run_cli(sim, "run", pid)[0] == 0
    for name in NEIGHBOUR_NAMES:
        monkeypatch.setitem(sys.modules, "rubysim." + name, None)
    code, text = run_cli(sim, "status")
    assert code == 0 and "World drafts: draft 1" in text
    for private in ("Secret plan", "Body text", "sam@example.com", "Renew passport", "861", "1,047", pid):
        assert private not in text
    assert all(len(line) <= C.MAX_LINE for line in text.splitlines())


def test_a_second_process_holding_the_lock_makes_verbs_busy(sim):
    init(sim)
    code = ("import sys, time; sys.path.insert(0, sys.argv[1]); from rubysim import contract as C\n"
            "s = C.SimDir.open(sys.argv[2])\n"
            "with s.locked():\n    print('locked', flush=True); time.sleep(30)\n")
    env = {"HOME": os.environ["HOME"], "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8",
           "TMPDIR": os.environ.get("TMPDIR", "/nonexistent")}
    child = subprocess.Popen([sys.executable, "-B", "-c", code, str(CORE), str(sim)], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "locked"
        out = io.StringIO()
        started = datetime.now()
        rc = cli.main(["--sim-dir", str(sim), "hold"], env={"SIM_NOW": stamp()}, out=out)
        assert rc == 1 and "refused: sim:busy" in out.getvalue()
        assert (datetime.now() - started).total_seconds() >= 4
        assert not (sim / "control" / "HOLD").exists()
    finally:
        child.kill()
        child.wait(timeout=10)


def test_the_journey_writes_only_inside_the_sim_dir(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "keep.txt").write_text("untouched")
    monkeypatch.setenv("HOME", str(home))
    sim = tmp_path / "practice"
    before = tree(tmp_path)
    init(sim)
    pid, confirm, _ = previewed(sim, "task.create", TASK)
    granted(sim, pid, confirm)
    run_cli(sim, "run", pid)
    run_cli(sim, "status")
    run_cli(sim, "hold")
    run_cli(sim, "resume")
    run_cli(sim, "revoke", "all")
    run_cli(sim, "recover")
    run_cli(sim, "demo")
    run_cli(sim, "stop")
    after = tree(tmp_path)
    assert {k: v for k, v in after.items() if not k.startswith("practice")} == before
    assert set(os.listdir(sim)) <= C.ROOT_ENTRIES
    assert set(os.listdir(sim / "control")) <= C.CONTROL_ENTRIES


# ==================================================================== demo

def test_demo_is_deterministic_and_matches_the_golden_bytes():
    lines = demo.run_demo()
    assert lines == demo.run_demo(datetime(2026, 12, 16, 15, 0, 0, tzinfo=UTC))
    text = "".join(line + "\n" for line in lines)
    assert text == GOLDEN.read_text(encoding="utf-8")
    assert all(len(line) <= C.MAX_LINE for line in lines)


def test_cli_demo_prints_the_golden_and_writes_nothing(sim):
    init(sim)
    before = tree(sim)
    out = io.StringIO()
    assert cli.main(["--sim-dir", str(sim), "demo"], env={}, out=out) == 0
    assert out.getvalue() == GOLDEN.read_text(encoding="utf-8")
    assert tree(sim) == before


def test_golden_walks_every_control_and_claims_nothing_live():
    text = GOLDEN.read_text(encoding="utf-8")
    for want in ("simulated ok (task.create, ref task-pack)", "sim:held", "hold cleared", "sim:revoked",
                 "unknown sim:uncertain (purchase.place)", "recover: simulated ok (purchase.place",
                 "sim:replacement_unconfirmed", "simulated ok (reservation.book, ref bk-",
                 "sim:approval_scope", "sim:needs_fresh_approval", "simulated ok (reservation.cancel, ref bk-h1-seed)",
                 "saving: USD 186.00", "sim:stopped", "simulated ok (delivery.track, ref ship-boots)",
                 "Terms: harbor-lane-test-hotel USD 861.00", "Rollback: delete core/rubysim/", C.SIM_FOOTER):
        assert want in text, want
    assert "Beta 10" not in text and "@" not in text.replace("@harbor-lane.example", "")
    body = text.replace(C.SIM_FOOTER, "")
    # the real preview says a draft is "not sent" / "never sent"; only those negations may use the word
    assert not re.search(r"(?<!not )(?<!never )\bsent\b|\b(was booked|charged|paid)\b", body)


def test_python_dash_m_rubysim_entry_point(sim):
    env = {"HOME": os.environ["HOME"], "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8",
           "PYTHONPATH": str(CORE), "TMPDIR": os.environ.get("TMPDIR", "/nonexistent")}
    out = subprocess.run([sys.executable, "-B", "-m", "rubysim", "--help"], env=env, cwd=str(CORE),
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and "python -m rubysim" in out.stdout and "grant" in out.stdout
    init(sim)
    boot = ("import runpy, sys; sys.path[:0] = [sys.argv[1], sys.argv[2]]; import test_b9_e as t; "
            "t.install_doubles(); sys.argv = ['rubysim'] + sys.argv[3:]; runpy.run_module('rubysim', "
            "run_name='__main__')")
    out = subprocess.run([sys.executable, "-B", "-c", boot, str(CORE), str(TESTS), "--sim-dir", str(sim), "demo"],
                         env={**env, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, cwd=str(CORE), capture_output=True,
                         text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout == GOLDEN.read_text(encoding="utf-8")


def test_only_the_clock_helper_reads_real_time_and_grant_is_the_cli_consent_site():
    for name in ("demo.py", "config.py", "__main__.py"):
        assert "datetime.now" not in (CORE / "rubysim" / name).read_text(encoding="utf-8"), name
    tree_ = ast.parse((CORE / "rubysim" / "cli.py").read_text(encoding="utf-8"))
    now_calls, issue_sites = [], []
    for fn in [n for n in ast.walk(tree_) if isinstance(n, ast.FunctionDef)]:
        for node in ast.walk(fn):
            if isinstance(node, ast.Attribute) and node.attr == "now" and \
                    isinstance(node.value, ast.Name) and node.value.id == "datetime":
                now_calls.append(fn.name)
            if isinstance(node, ast.Attribute) and node.attr == "issue":
                issue_sites.append(fn.name)
    assert set(now_calls) == {"_clock"}
    assert issue_sites == ["_grant"]


# ==================================================================== docs and the reproducible walkthrough

def _blocks():
    text = DOC.read_text(encoding="utf-8")
    return re.findall(r"<!-- walkthrough:(\w+) -->\n```sh\n(.*?)```", text, re.S)


def run_documented(block: str, sim: Path, transcript: list) -> list:
    env = {"SIM_NOW": stamp()}
    bound = {}
    codes = []
    for raw in block.splitlines():
        if not raw.startswith("$ "):
            continue
        line = raw[2:]
        want = 0
        m = re.search(r"\s+# exit (\d)$", line)
        if m:
            want, line = int(m.group(1)), line[:m.start()]
        else:
            line = re.sub(r"\s+#.*$", "", line)
        transcript.append("$ " + line)
        if line.startswith("export "):
            name, _, value = line[len("export "):].partition("=")
            if name == "SIM_NOW":
                env["SIM_NOW"] = value
            continue
        if line.startswith("cd ") or line.startswith("SIM="):
            continue
        if line == 'rm -rf "$SIM"':
            shutil.rmtree(sim)
            assert not sim.exists()
            transcript.append("(sim dir removed)")
            continue
        for key, value in bound.items():
            line = line.replace(key, value)
        argv = [sim.as_posix() if tok == "$SIM" else tok for tok in shlex.split(line)]
        assert argv[:3] == ["python", "-m", "rubysim"], line
        out = io.StringIO()
        code = cli.main(argv[3:], env=env, out=out)
        text = out.getvalue()
        transcript.extend(text.splitlines())
        assert code == want, (line, text)
        codes.append(code)
        if "Proposal p" in text:
            bound["<proposal-id>"] = proposal_of(text)
            if "--confirm" in text:
                bound["<confirm-code>"] = confirm_of(text)
        m = re.search(r"done \(ref (bk-[0-9a-f]{20})\)", text)
        if m:
            bound["<booking-ref>"] = m.group(1)
    return codes


def test_documented_walkthroughs_run_exactly_as_written(tmp_path):
    blocks = dict(_blocks())
    assert set(blocks) == {"basics", "hotel", "recovery"}
    transcript = [f"neighbours: {json.dumps(NEIGHBOURS, sort_keys=True)}"]
    for name in ("basics", "hotel", "recovery"):
        transcript.append(f"#### walkthrough:{name}")
        codes = run_documented(blocks[name], tmp_path / f"sim-{name}", transcript)
        assert codes, name
    print("\n".join(transcript))
    basics = blocks["basics"]
    order = [basics.index(f'"$SIM" {verb}') for verb in ("preview", "grant", "run", "status", "revoke", "recover",
                                                          "hold", "stop")]
    assert order == sorted(order)
    assert 'rm -rf "$SIM"' in basics


def test_docs_say_simulated_and_explain_controls_rollback_and_limits():
    text = DOC.read_text(encoding="utf-8")
    assert "Beta 10" not in text
    for want in ("simulat", "python -m rubysim", "SIM_NOW", "grant", "--confirm", "refuse", "hold", "resume",
                 "stop", "revoke", "recover", "status", "demo", "config_invalid", "unsafe_dir", "delete `core/rubysim/`",
                 "Ruby and Hands state", "never re-submit", C.SIM_FOOTER):
        assert want in text, want
