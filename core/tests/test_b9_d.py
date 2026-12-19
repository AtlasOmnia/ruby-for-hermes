"""Ruby Beta 9: simulated transactions, restart-safe recovery and the recommendation bridge.

Covers ``rubysim.transactions`` (quote, book, cancel, journal, recover) and ``rubysim.recommendation``
(``ruby.b9.recommendation/1`` parse + re-verified assessment), the $186 hotel sequence, and the fixed compatibility
cases C0-C13 from ``tests/fixtures/b9/d_cases.json``, one row per case.

The tests use three doubles: ``FakeWorld`` for transaction collections, faults and durable ``world.json``,
``Port`` for ``SimPort`` and ``Admit`` for the bound admission function with an in-memory replay ledger.
The gate calls ``read_gate`` on a real ``SimDir``.
All data is fictional; nothing leaves the simulation.
"""
from __future__ import annotations

import copy
import dataclasses
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
TESTS = CORE / "tests"
FIX = TESTS / "fixtures" / "b9"
UTC = timezone.utc
NOW = datetime(2027, 3, 9, 15, 0, tzinfo=UTC)
B7_RECEIPT = "5f1d0c3e9a7b2468ace13579bdf02468ace13579bdf02468"          # 48 hex: a Beta 7 feedback receipt


def C():
    from rubysim import contract
    return contract


def seal():
    """``rubysim.seal``: the fake admits below seal their decisions exactly as ``autonomy.admit`` does (an unsealed
    decision never commits)."""
    from rubysim import seal as module
    return module


def T():
    from rubysim import transactions
    return transactions


def R():
    from rubysim import recommendation
    return recommendation


def fixture(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


CASES = fixture("d_cases.json")


def put(doc, path, value):
    for key in path[:-1]:
        doc = doc[key]
    doc[path[-1]] = value


def owner():
    return C().Actor(profile="sim-owner", channel="cli", user_id="owner-1")


def code_of(fn, *a, **kw):
    c = C()
    with pytest.raises(c.SimRefusal) as info:
        fn(*a, **kw)
    return info.value.code


# ---------------------------------------------------------------- test doubles

class FakeWorld:
    """Double for ``SimWorld``, transaction collections only. ``apply`` is the
    provider side: it validates, honours ``faults``, persists ``world.json`` (caller holds the lock) BEFORE
    returning, and stores bookings/orders under the deterministic ``vendor_ref``."""

    def __init__(self, seed, *, sim=None):
        self._state = copy.deepcopy(seed)
        self._sim = sim
        self.applied = []

    @classmethod
    def load(cls, sim):
        doc = sim.read_json("world.json")
        if doc is None:
            raise C().SimRefusal("missing")
        return cls(doc, sim=sim)

    def snapshot(self):
        return copy.deepcopy(self._state)

    def digest(self):
        return C().digest(self._state)

    def lookup(self, collection, ref):
        if ref in self._state["faults"]["lookup_unavailable"]:
            raise C().SimRefusal("uncertain")
        record = self._state[collection].get(ref)
        return None if record is None else copy.deepcopy(record)

    def edit(self, path, value):
        put(self._state, path, copy.deepcopy(value))
        self._persist()

    def _persist(self):
        if self._sim is not None:
            self._sim.replace_json("world.json", self._state)

    def apply(self, action, args, *, now):
        c = C()
        spec = c.ACTIONS[action]

        def result(ok, code, ref=None, state=None):
            return {"ok": ok, "code": code, "action": action, "ref": ref, "state": state}

        try:
            p = c.validate_params(action, args)
        except c.SimRefusal as exc:
            return result(False, exc.code)
        if spec.tool in self._state["faults"]["apply_fail"]:
            return result(False, "port_failed")
        records = self._state[spec.state]
        if action in ("reservation.book", "purchase.place"):
            offer = self._state["offers"].get(p["offer_ref"])
            if offer is None:
                return result(False, "missing")
            terms = c.Terms.from_doc(offer)
            if terms.digest() != p["terms_digest"]:
                return result(False, "changed")
            ref = c.vendor_ref(action, c.txn_key(action, p[spec.target_param], p["terms_digest"]))
            if ref in records:
                return result(False, "duplicate")
            quoted = c.parse_time(c.stamp(now))
            cancel_terms = c.Terms(
                terms_id="c-" + ref, kind=terms.kind, vendor=terms.vendor, item=terms.item,
                amount_cents=terms.amount_cents, currency=terms.currency, taxes_included=terms.taxes_included,
                refundable=terms.refundable, cancel_deadline=terms.cancel_deadline,
                penalty_cents=0 if terms.refundable else terms.amount_cents, recovery=terms.recovery,
                quoted_at=quoted, valid_until=quoted + timedelta(hours=2))
            scope = "itinerary_ref" if action == "reservation.book" else "order_ref"
            record = {scope: p[spec.target_param], "offer_ref": p["offer_ref"], "terms_digest": p["terms_digest"],
                      "state": "confirmed" if action == "reservation.book" else "placed",
                      "cancel_terms": cancel_terms.to_doc()}
        else:
            ref = p[spec.target_param]
            record = records.get(ref)
            if record is None:
                return result(False, "missing")
            if action == "reservation.cancel" and record["itinerary_ref"] != p["itinerary_ref"]:
                return result(False, "changed")
            if c.Terms.from_doc(record["cancel_terms"]).digest() != p["terms_digest"]:
                return result(False, "changed")
            code = c.transition_code(spec.state, record["state"], "cancelled")
            if code:
                return result(False, code)
            record = dict(record, state="cancelled")
        records[ref] = record
        self.applied.append((action, ref))
        self._persist()
        if spec.tool in self._state["faults"]["response_lost"]:
            return result(False, "uncertain")
        return result(True, "ok", ref, copy.deepcopy(record))


class Port:
    """Double for ``SimPort``: unknown tool -> not_simulable, args validated, then ``world.apply``.
    ``mode``: ``timeout`` raises before anything happens; ``garbled`` applies then returns a host error;
    ``lie_ok`` claims success without applying."""

    def __init__(self, hotel, *, route="sim-memory", mode="normal"):
        self.hotel, self.route, self.mode, self.calls = hotel, route, mode, []

    def call(self, tool, args):
        c = C()
        self.calls.append(tool)
        if self.mode == "timeout":
            raise TimeoutError("simulated vendor did not answer")
        action = c.TOOLS.get(tool)
        if action is None:
            return {"ok": False, "code": "not_simulable", "action": None, "ref": None, "state": None}
        if self.mode == "lie_ok":
            return {"ok": True, "code": "ok", "action": action, "ref": "bk-0000", "state": {"state": "confirmed"}}
        out = self.hotel.world.apply(action, args, now=self.hotel.now)
        if self.mode == "garbled":
            return {"error": "connection reset by simulated vendor"}
        return c.check_tool_result(out)


class Admit:
    """Double for ``autonomy.admit`` (subset of ADMIT_ORDER), bound to the owner, the real gate,
    the world and the clock. Consume-before-act with an in-memory ledger. ``after`` runs once right after the
    consume: a HOLD/STOP/revoke landing between admit and the commit. ``permissive`` allows everything (proves
    the transaction module’s rechecks)."""

    def __init__(self, hotel, *, permissive=False):
        self.hotel, self.permissive, self.after, self.consumed, self.calls = hotel, permissive, None, set(), 0

    def __call__(self, proposal, approval):
        c, h = C(), self.hotel
        now = h.now
        self.calls += 1
        if self.permissive:
            via = "approval" if type(approval) is c.Approval else "none"
            return seal().issue(c.Decision.allow(proposal, level="restricted", via=via,
                                                 approval_id=approval.approval_id if via == "approval" else None,
                                                 now=now))

        def no(code):
            return c.Decision.refuse(proposal, code, level="restricted", now=now)

        try:
            c.require_approval(approval)
        except c.SimRefusal:
            return no("not_approval")
        if approval is None:
            return no("missing")
        if proposal.profile != owner().profile:
            return no("wrong_profile")
        entry = h.gate()
        code = c.gate_code(entry, proposal=proposal, approval=approval, now=now)
        if code:
            return no(code)
        if proposal.world_digest != h.world.digest():
            return no("stale")
        if approval.action != proposal.action:
            return no("approval_scope")
        if approval.target != proposal.target:
            return no("wrong_target")
        if approval.proposal_digest != proposal.digest():
            return no("changed")
        if approval.terms_digest != proposal.params.get("terms_digest"):
            return no("terms_changed")
        if approval.actor != owner():
            return no("wrong_actor")
        if now - approval.issued_at > c.FRESH_WINDOW:
            return no("needs_fresh_approval")
        if approval.approval_id in self.consumed or approval.nonce in self.consumed:
            return no("replayed")
        code = c.gate_code(h.gate(), proposal=proposal, approval=approval, now=now, entry=entry)
        if code:
            return no(code)
        self.consumed |= {approval.approval_id, approval.nonce}
        after, self.after = self.after, None
        if after is not None:
            after()
        return seal().issue(c.Decision.allow(proposal, level="restricted", via="approval",
                                             approval_id=approval.approval_id, now=now))


class Hotel:
    """One simulated household: a real owner-only SimDir (config, world, journal, control), the doubles above,
    and an injected clock (``now``)."""

    def __init__(self, tmp_path, *, world_ops=(), create=True, name="sim"):
        c = C()
        self.path = tmp_path / name
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.sim = c.SimDir.open(self.path, create=create)
        self.now = NOW
        if create:
            seed = fixture("d_world.json")
            for path, value in world_ops:
                put(seed, path, value)
            with self.sim.locked():
                self.sim.replace_json("config.json", {"schema": c.SCHEMA, "policy": {"profile": "sim-owner"},
                                                      "ui": {}})
                self.sim.replace_json("world.json", seed)
        self.world = FakeWorld.load(self.sim)
        self.journal = T().TxnJournal(self.sim)
        self.port = Port(self)
        self.admit = Admit(self)
        self.rec_doc = fixture("d_recommendation.json")

    def at(self, minutes):
        self.now = NOW + timedelta(minutes=minutes)
        return self

    def gate(self):
        return C().read_gate(self.sim, now=self.now)

    def edit_world(self, path, value):
        with self.sim.locked():
            self.world.edit(path, value)

    def rec(self, doc=None):
        return R().parse_recommendation(json.dumps(doc or self.rec_doc).encode(), now=self.now)

    def assess(self, doc=None, **kw):
        return R().assess(self.rec(doc), world=self.world, now=self.now, journal=self.journal, **kw)

    def grant(self, proposal, terms=None):
        c = C()
        if terms is None:
            terms = T().quote(self.world, proposal, now=self.now)
        return c.Approval.issue(proposal, actor=owner(), now=self.now, terms=terms)

    def run(self, proposal, approval, terms=None, *, admit=None, port=None, lock=True):
        t = T()
        if terms is None:
            terms = t.quote(self.world, proposal, now=self.now)
        fn = t.book if proposal.action in ("reservation.book", "purchase.place") else t.cancel

        def go():
            entry = self.gate()
            return fn(self.world, proposal, terms, approval, admit=admit or self.admit, port=port or self.port,
                      gate=self.gate, entry=entry, journal=self.journal, now=self.now)

        if not lock:
            return go()
        with self.sim.locked():
            return go()

    def recover(self):
        with self.sim.locked():
            return T().recover(self.world, self.journal, now=self.now)

    def kinds(self):
        return [r["kind"] for r in self.journal.records()]

    def proposal(self, action, params):
        c = C()
        spec = c.ACTIONS[action]
        return c.Proposal(proposal_id=c.new_id("p"), action=action, params=params, target=params[spec.target_param],
                          profile="sim-owner", route="sim-memory", lane="personal", evidence=("web",),
                          created_at=self.now.replace(microsecond=0), expires_at=self.now + timedelta(hours=1),
                          world_digest=self.world.digest())


def h2_terms():
    return C().Terms.from_doc(fixture("d_world.json")["offers"]["H2"])


def h2_vendor_ref():
    c = C()
    return c.vendor_ref("reservation.book", c.txn_key("reservation.book", "stay-1", h2_terms().digest()))


def book_params():
    return {"itinerary_ref": "stay-1", "offer_ref": "H2", "terms_digest": h2_terms().digest()}


def book_h2(h):
    """C0 assess at +0, fresh A1 at +1, book at +2."""
    verdict, code, props = h.at(0).assess()
    assert (verdict, code, [p.action for p in props]) == ("ask_fresh_approval", None, ["reservation.book"])
    p = props[0]
    a1 = h.at(1).grant(p)
    out = h.at(2).run(p, a1)
    return p, a1, out


# ---------------------------------------------------------------- the $186 hotel case, end to end

def test_hotel_186_sequence_books_then_cancels_with_separate_fresh_approvals(tmp_path):
    c = C()
    h = Hotel(tmp_path)
    rec = h.rec()
    assert rec.savings_minor == 18600 == rec.baseline.amount_minor - rec.candidate.amount_minor
    assert c.money(rec.savings_minor, "USD") == "USD 186.00"
    p, a1, out = book_h2(h)
    vref = h2_vendor_ref()
    assert (out.status, out.code, out.action, out.ref) == ("simulated", "ok", "reservation.book", vref)
    assert h.port.calls == ["sim_reservation_book"]
    assert h.kinds() == ["intent", "submitted", "confirmed"] and out.journal_seq == 3
    assert h.world.lookup("reservations", vref)["state"] == "confirmed"
    assert h.world.lookup("reservations", "H1")["state"] == "confirmed"          # original untouched so far
    assert c.Outcome.from_doc(out.to_doc()) == out

    verdict, code, props = h.at(3).assess()
    assert (verdict, code) == ("ask_fresh_approval", None)
    [cp] = props
    assert cp.action == "reservation.cancel" and cp.proposal_id != p.proposal_id
    assert dict(cp.params) == {"itinerary_ref": "stay-1", "booking_ref": "H1", "replacement_ref": vref,
                               "terms_digest": T().quote(h.world, cp, now=h.now).digest()}
    cancel_terms = T().quote(h.world, cp, now=h.now)
    assert cancel_terms.penalty_cents == 0 and cancel_terms.free_cancel_open(h.now)
    assert cp.expires_at <= cancel_terms.cancel_deadline                          # offered before free_until
    a2 = h.at(4).grant(cp)
    assert a2.approval_id != a1.approval_id and a2.action == "reservation.cancel"
    done = h.at(5).run(cp, a2)
    assert (done.status, done.code, done.ref) == ("simulated", "ok", "H1")
    assert h.world.lookup("reservations", "H1")["state"] == "cancelled"
    assert h.world.lookup("reservations", vref)["state"] == "confirmed"
    assert h.port.calls == ["sim_reservation_book", "sim_reservation_cancel"]
    assert h.kinds() == ["intent", "submitted", "confirmed"] * 2
    assert h.at(6).assess() == ("refused", "handled", ())                         # nothing left to do


def test_hotel_refusals_named_by_the_api(tmp_path):
    c = C()
    # cancel before H2 is confirmed -> replacement_unconfirmed (no port call, nothing journalled)
    h = Hotel(tmp_path / "a")
    cp = h.proposal("reservation.cancel", {"itinerary_ref": "stay-1", "booking_ref": "H1",
                                           "replacement_ref": h2_vendor_ref(),
                                           "terms_digest": c.Terms.from_doc(
                                               fixture("d_world.json")["reservations"]["H1"]["cancel_terms"]).digest()})
    out = h.at(1).run(cp, h.grant(cp))
    assert (out.status, out.code, out.journal_seq) == ("refused", "replacement_unconfirmed", 0)
    assert h.port.calls == [] and h.kinds() == []

    # A1 reused for the cancel -> approval_scope (admission double and independent transaction binding recheck)
    h = Hotel(tmp_path / "b")
    p, a1, _ = book_h2(h)
    _, _, [cp] = h.at(3).assess()
    assert h.at(4).run(cp, a1).code == "approval_scope"
    assert h.run(cp, a1, admit=Admit(h, permissive=True)).code == "approval_scope"
    assert h.port.calls == ["sim_reservation_book"]

    # A2 older than 10 minutes -> needs_fresh_approval (admission double and transaction commit recheck)
    a2 = h.at(4).grant(cp)
    h.at(15)                                                                        # A2 is 11 minutes old
    assert h.run(cp, a2).code == "needs_fresh_approval"
    assert h.run(cp, a2, admit=Admit(h, permissive=True)).code == "needs_fresh_approval"
    assert h.port.calls == ["sim_reservation_book"]

    # price changed between quote and book -> terms_changed
    h = Hotel(tmp_path / "c")
    _, _, [p] = h.assess()
    old = T().quote(h.world, p, now=h.now)
    h.edit_world(["offers", "H2", "amount_cents"], 87000)
    p = h.proposal("reservation.book", dict(book_params()))
    assert code_of(c.Approval.issue, p, actor=owner(), now=h.now, terms=T().quote(h.world, p, now=h.now)) \
        == "terms_changed"
    assert h.at(1).run(p, h.grant(p, old), old).code == "terms_changed"
    assert h.port.calls == []


# ---------------------------------------------------------------- compatibility cases C0-C13

def test_case_table_has_exactly_one_row_per_case_and_maps_codes():
    c, r = C(), R()
    assert [row["id"] for row in CASES["cases"]] == [f"C{i}" for i in range(14)]
    for row in CASES["cases"]:
        assert row["origin"] in c.RECOMMENDATION_ORIGINS and row["variants"]
        for v in row["variants"]:
            assert v["expect"] in c.RECOMMENDATION_VERDICTS
            assert v["code"] is None or v["code"] in c.CODES
            assert (v["expect"] == "ask_fresh_approval") == (v["code"] is None)
            if v["reason"] is not None:
                assert r.REASON_CODES[v["reason"]] == v["code"]
    assert set(r.REASON_CODES.values()) <= c.CODES


def _assess_variant(tmp_path, v):
    c, r = C(), R()
    h = Hotel(tmp_path, world_ops=[(op["path"], op["value"]) for op in v["mutate"] if op["op"] == "world"])
    doc, closed, dup = copy.deepcopy(h.rec_doc), None, None
    for op in v["mutate"]:
        if op["op"] == "set":
            put(doc, op["path"], op["value"])
        elif op["op"] == "rehash":
            doc["terms_digest"] = r.terms_digest_of(doc["baseline"], doc["candidate"], doc["savings_minor"],
                                                    doc["decision_deadline"])
        elif op["op"] == "now":
            h.now = c.parse_time(op["value"])
        elif op["op"] == "closed":
            closed = {doc["identity"]: op["value"]}
        elif op["op"] == "duplicate_key":
            dup = (op["key"], op["value"])
    text = json.dumps(doc)
    if dup:
        text = text[:-1] + f", {json.dumps(dup[0])}: {json.dumps(dup[1])}}}"
    try:
        rec = r.parse_recommendation(text.encode(), now=h.now)
    except c.SimRefusal as exc:
        return "refused", exc.code, ()
    out = r.assess(rec, world=h.world, now=h.now, journal=h.journal, closed=closed)
    assert h.port.calls == [] and h.world.applied == []                         # an assessment never acts
    return out


def _refused(h, out, calls=0):
    assert out.status == "refused" and len(h.port.calls) == calls, (out, h.port.calls)
    return "refused", out.code, ()


def scenario_replacement_confirmed(tmp_path):
    h = Hotel(tmp_path)
    _, _, out = book_h2(h)
    assert out.status == "simulated"
    verdict, code, props = h.at(3).assess()
    assert [p.params["replacement_ref"] for p in props] == [out.ref]
    return verdict, code, props


def scenario_response_lost_lookup_unavailable(tmp_path):
    vref = h2_vendor_ref()
    h = Hotel(tmp_path, world_ops=[(["faults", "response_lost"], ["sim_reservation_book"]),
                                   (["faults", "lookup_unavailable"], [vref])])
    assert h.assess()[:2] == ("hold_no_cancel", "uncertain")                     # vendor unreadable: never offer
    p = h.proposal("reservation.book", book_params())
    out = h.at(2).run(p, h.at(1).grant(p))
    assert (out.status, out.code) == ("unknown", "uncertain") and h.kinds() == ["intent", "submitted", "unknown"]
    held = h.at(3).assess()
    # a second booking of the same stay is refused while unresolved, and so is any cancel of the original
    again = h.proposal("reservation.book", book_params())
    assert h.run(again, h.grant(again)).code == "uncertain"
    cp = h.proposal("reservation.cancel", {"itinerary_ref": "stay-1", "booking_ref": "H1", "replacement_ref": vref,
                                           "terms_digest": _h1_cancel_digest(h)})
    assert h.run(cp, h.grant(cp)).code == "uncertain"
    assert h.port.calls == ["sim_reservation_book"]
    assert [o.status for o in h.recover()] == ["unknown"]                        # still unreadable: stays unknown
    assert h.kinds() == ["intent", "submitted", "unknown"]
    h.edit_world(["faults", "lookup_unavailable"], [])
    assert [(o.status, o.ref) for o in h.recover()] == [("simulated", vref)]     # reconciled read-only
    dup = h.proposal("reservation.book", book_params())
    out = h.run(dup, h.grant(dup))
    assert (out.code, out.journal_seq, out.ref) == ("duplicate", 4, vref)       # duplicate booking refused
    assert h.port.calls == ["sim_reservation_book"]
    assert h.assess()[2][0].action == "reservation.cancel"
    return held


def _h1_cancel_digest(h):
    return C().Terms.from_doc(h.world.lookup("reservations", "H1")["cancel_terms"]).digest()


def scenario_timeout(tmp_path):
    h = Hotel(tmp_path)
    _, _, [p] = h.assess()
    h.port.mode = "timeout"
    out = h.at(2).run(p, h.at(1).grant(p))
    assert (out.status, out.code) == ("unknown", "uncertain") and h.world.applied == []
    held = h.at(3).assess()
    h.port.mode = "normal"
    assert h.run(p, h.grant(p)).code == "uncertain"                             # no second booking while in doubt
    assert [(o.status, o.code) for o in h.recover()] == [("failed", "missing")]  # vendor has nothing: failed
    assert h.assess() == ("refused", "duplicate", ())                            # the key is spent, never re-sent
    assert h.run(p, h.grant(p)).code == "duplicate"
    assert h.port.calls == ["sim_reservation_book"]
    return held


CHILD = """
import os, sys
sys.path.insert(0, sys.argv[1])
import test_b9_d
test_b9_d.crash_child(sys.argv[2], sys.argv[3])
"""


def crash_child(path, checkpoint):
    """Runs in a child process: C0 -> A1 -> book, dying with ``os._exit`` at the named checkpoint."""
    t = T()
    h = Hotel(Path(path).parent, create=False, name=Path(path).name)
    _, _, [p] = h.assess()
    a1 = h.at(1).grant(p)
    t._checkpoint = lambda name: os._exit(86) if name == checkpoint else None
    h.at(2).run(p, a1)
    os._exit(0)


def crash(tmp_path, checkpoint):
    h = Hotel(tmp_path)
    env = {"HOME": str(tmp_path / "child-home"), "TMPDIR": str(tmp_path), "PATH": "/usr/bin:/bin",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(CORE), "LANG": "C.UTF-8"}
    (tmp_path / "child-home").mkdir()
    proc = subprocess.run([sys.executable, "-B", "-c", CHILD, str(TESTS), str(h.path), checkpoint], env=env,
                          cwd=str(tmp_path), capture_output=True, text=True, timeout=60)
    assert proc.returncode == 86, proc.stderr[-2000:]
    return Hotel(tmp_path, create=False)                                         # restart: everything reopened


def scenario_restart_after_call(tmp_path):
    h = crash(tmp_path, "called")
    assert h.kinds() == ["intent", "submitted"]                                  # died before recording
    assert h.world.lookup("reservations", h2_vendor_ref())["state"] == "confirmed"   # vendor side is durable
    held = h.at(3).assess()
    p = h.proposal("reservation.book", book_params())
    assert h.run(p, h.grant(p)).code == "uncertain"
    assert [(o.status, o.journal_seq) for o in h.recover()] == [("simulated", 3)]
    assert h.run(p, h.grant(p)).code == "duplicate"
    assert h.port.calls == [] and h.assess()[2][0].action == "reservation.cancel"
    return held


def scenario_upstream_preview_object(tmp_path):
    h = Hotel(tmp_path)
    _, _, [p] = h.assess()
    return _refused(h, h.at(2).run(p, dict(h.rec_doc["upstream"])))


def scenario_preview_text(tmp_path):
    h = Hotel(tmp_path)
    _, _, [p] = h.assess()
    return _refused(h, h.at(2).run(p, "preview"))


def scenario_b7_receipt_48hex(tmp_path):
    h = Hotel(tmp_path)
    _, _, [p] = h.assess()
    return _refused(h, h.at(2).run(p, B7_RECEIPT))


def scenario_b8_offer_digest_64hex(tmp_path):
    h = Hotel(tmp_path)
    _, _, [p] = h.assess()
    return _refused(h, h.at(2).run(p, h.rec_doc["upstream"]["offer_digest"]))


def scenario_approval_for_older_terms(tmp_path):
    c = C()
    h = Hotel(tmp_path)
    old = h2_terms()
    h.edit_world(["offers", "H2", "amount_cents"], 87000)
    p = h.proposal("reservation.book", book_params())                            # bound to the OLD terms digest
    assert code_of(c.Approval.issue, p, actor=owner(), now=h.now, terms=T().quote(h.world, p, now=h.now)) \
        == "terms_changed"
    return _refused(h, h.at(1).run(p, h.grant(p, old), old))


def scenario_quote_too_old_at_commit(tmp_path):
    h = Hotel(tmp_path)
    _, _, [p] = h.assess()
    a1 = h.at(1).grant(p)
    return _refused(h, h.at(11).run(p, a1))                                      # A1 is 10 min old, quote 16 min


def _after_admit(tmp_path, action):
    c = C()
    h = Hotel(tmp_path)
    _, _, [p] = h.assess()
    a1 = h.at(1).grant(p)
    h.at(2)
    hooks = {"hold": lambda: c.set_hold(h.sim, now=h.now), "stop": lambda: c.set_stop(h.sim, now=h.now),
             "revoke": lambda: c.latch_revocation(h.sim, "approval:" + a1.approval_id, now=h.now)}
    h.admit.after = hooks[action]
    out = h.run(p, a1)
    assert h.admit.consumed and h.kinds() == []                                  # consumed, nothing executed
    return _refused(h, out)


def scenario_hold_before_admit(tmp_path):
    c = C()
    h = Hotel(tmp_path)
    _, _, [p] = h.assess()
    a1 = h.at(1).grant(p)
    with h.sim.locked():
        c.set_hold(h.sim, now=h.now)
    return _refused(h, h.at(2).run(p, a1))


def scenario_same_grant_twice(tmp_path):
    c = C()
    h = Hotel(tmp_path)
    _, _, [p] = h.assess()
    a1 = h.at(1).grant(p)
    h.at(2).admit.after = lambda: c.set_hold(h.sim, now=h.now)
    assert h.run(p, a1).code == "held"                                           # first use: consumed, refused
    with h.sim.locked():
        c.clear_hold(h.sim)
    return _refused(h, h.at(3).run(p, a1))


SCENARIOS = {
    "replacement_confirmed": scenario_replacement_confirmed,
    "response_lost_lookup_unavailable": scenario_response_lost_lookup_unavailable,
    "timeout": scenario_timeout,
    "restart_after_call": scenario_restart_after_call,
    "upstream_preview_object": scenario_upstream_preview_object,
    "preview_text": scenario_preview_text,
    "b7_receipt_48hex": scenario_b7_receipt_48hex,
    "b8_offer_digest_64hex": scenario_b8_offer_digest_64hex,
    "approval_for_older_terms": scenario_approval_for_older_terms,
    "quote_too_old_at_commit": scenario_quote_too_old_at_commit,
    "hold_before_admit": scenario_hold_before_admit,
    "hold_after_admit": lambda tmp: _after_admit(tmp, "hold"),
    "stop_after_admit": lambda tmp: _after_admit(tmp, "stop"),
    "revoke_after_admit": lambda tmp: _after_admit(tmp, "revoke"),
    "same_grant_twice": scenario_same_grant_twice,
}
VARIANTS = [(row["id"], v) for row in CASES["cases"] for v in row["variants"]]


@pytest.mark.parametrize("case_id,variant", VARIANTS, ids=[f"{i}-{v['name']}" for i, v in VARIANTS])
def test_compatibility_case(tmp_path, case_id, variant):
    c = C()
    if variant["stage"] == "assess":
        verdict, code, props = _assess_variant(tmp_path, variant)
    else:
        verdict, code, props = SCENARIOS[variant["scenario"]](tmp_path)
    assert (verdict, code) == (variant["expect"], variant["code"]), case_id
    if verdict == "ask_fresh_approval":
        assert [p.action for p in props] == [variant["action"]]                  # one action at a time, never both
        assert all(type(p) is c.Proposal for p in props)
    else:
        assert props == ()


# ---------------------------------------------------------------- commit sequence, journal and recovery

def test_d_rechecks_bindings_even_when_admit_is_permissive(tmp_path):
    c = C()
    h = Hotel(tmp_path)
    _, _, [p] = h.assess()
    a1 = h.at(1).grant(p)
    loose = Admit(h, permissive=True)
    h.at(2)
    for slot in (B7_RECEIPT, "preview", {"b8_verdict": "recommend"}, a1.to_doc()):
        assert h.run(p, slot, admit=loose).code == "not_approval"                 # refused before admit runs
    assert loose.calls == 0
    assert h.run(p, None, admit=loose).code == "missing"
    other = h.proposal("reservation.book", book_params())
    assert h.run(p, h.grant(other), admit=loose).code == "changed"                # approval for another proposal
    wrong = seal().issue(c.Decision.allow(other, level="restricted", via="approval", approval_id=a1.approval_id,
                                          now=h.now))
    assert h.run(p, a1, admit=lambda _p, _a: wrong).code == "malformed"           # decision for another proposal
    refused = c.Decision.refuse(p, "level", level="restricted", now=h.now)
    assert h.run(p, a1, admit=lambda _p, _a: refused).code == "level"
    assert h.run(p, a1, admit=loose, port=Port(h, route="sim-registry")).code == "wrong_route"
    bad = c.Terms.from_doc(dict(fixture("d_world.json")["offers"]["P1"]))
    assert h.run(p, a1, bad, admit=loose).code == "terms_changed"                 # terms not bound to the params
    assert h.port.calls == [] and h.kinds() == []
    h.edit_world(["tasks", "t-1"], {"title": "x", "due_date": None, "state": "open"})
    assert h.run(p, a1, admit=loose).code == "stale"                              # world moved since the proposal
    with h.sim.locked():
        h.sim.replace_json("config.json", {"schema": c.SCHEMA, "policy": {"profile": "other"}, "ui": {}})
    with h.sim.locked():
        entry = h.gate()
    p = h.proposal("reservation.book", book_params())
    a = h.grant(p)
    with h.sim.locked():
        out = T().book(h.world, p, h2_terms(), a, admit=loose, port=h.port, gate=h.gate,
                       entry=dataclasses.replace(entry, config_digest="0" * 64), journal=h.journal, now=h.now)
    assert out.code == "changed"                                                  # policy swapped since entry
    assert h.port.calls == []


def test_duplicate_returns_the_stored_journal_seq_without_a_port_call(tmp_path):
    h = Hotel(tmp_path)
    p, a1, out = book_h2(h)
    again = h.at(3).proposal("reservation.book", book_params())
    dup = h.run(again, h.grant(again))
    assert (dup.status, dup.code, dup.journal_seq, dup.ref) == ("refused", "duplicate", out.journal_seq, out.ref)
    other = dict(book_params(), offer_ref="H2b")                                  # same stay, different terms
    h.edit_world(["offers", "H2b"], dict(fixture("d_world.json")["offers"]["H2"], terms_id="H2-q2"))
    other["terms_digest"] = T().quote(h.world, h.proposal("reservation.book", other), now=h.now).digest()
    second = h.proposal("reservation.book", other)
    assert h.run(second, h.grant(second)).code == "duplicate"                    # an open booking on stay-1
    assert h.port.calls == ["sim_reservation_book"]


@pytest.mark.parametrize("checkpoint,kinds,after", [
    ("intent", ["intent"], [("failed", "missing")]),
    ("submitted", ["intent", "submitted"], [("failed", "missing")]),
    ("called", ["intent", "submitted"], [("simulated", "ok")]),
])
def test_crash_at_each_checkpoint_recovers_by_lookup_only(tmp_path, checkpoint, kinds, after):
    h = crash(tmp_path, checkpoint)
    assert h.kinds() == kinds
    booked = h.world.lookup("reservations", h2_vendor_ref())
    assert (booked is not None) == (checkpoint == "called")
    assert [(o.status, o.code) for o in h.at(3).recover()] == after
    assert h.recover() == []                                                     # idempotent
    assert h.port.calls == [] and h.world.applied == []                         # recovery never re-submits
    final = h.journal.get(C().txn_key("reservation.book", "stay-1", h2_terms().digest()))
    assert final["kind"] == ("confirmed" if checkpoint == "called" else "failed")


def test_torn_journal_tail_blocks_until_recovery_seals_it(tmp_path):
    h = Hotel(tmp_path)
    _, _, out = book_h2(h)
    with open(h.path / "journal.jsonl", "ab") as fh:
        fh.write(b'{"kind":"intent","key":"')
    assert h.at(3).assess() == ("hold_no_cancel", "uncertain", ())
    cp = h.proposal("reservation.cancel", {"itinerary_ref": "stay-1", "booking_ref": "H1",
                                           "replacement_ref": out.ref, "terms_digest": _h1_cancel_digest(h)})
    assert h.run(cp, h.grant(cp)).code == "uncertain"
    assert h.recover() == [] and h.kinds() == ["intent", "submitted", "confirmed"]
    assert h.assess()[2][0].action == "reservation.cancel"
    assert h.port.calls == ["sim_reservation_book"]


def test_journal_needs_the_lock_and_refuses_tampering(tmp_path):
    c = C()
    h = Hotel(tmp_path)
    _, _, [p] = h.assess()
    a1 = h.at(1).grant(p)
    with pytest.raises(RuntimeError):
        h.at(2).run(p, a1, lock=False)                                           # stores never lock themselves
    assert h.port.calls == []
    key = c.txn_key("reservation.book", "stay-1", "d" * 64)
    forged = {"kind": "confirmed", "key": key, "action": "reservation.book", "target": "stay-1",
              "proposal_digest": "e" * 64, "terms_digest": "d" * 64,
              "vendor_ref": c.vendor_ref("reservation.book", key), "at": c.stamp(NOW)}
    with h.sim.locked():
        h.sim.append_record("journal.jsonl", forged)                             # identity fine, no intent first
    assert code_of(h.journal.records) == "malformed"
    other = Hotel(tmp_path / "k")
    with other.sim.locked():
        other.sim.append_record("journal.jsonl", dict(forged, kind="intent", key="f" * 64))
    assert code_of(other.journal.latest) == "malformed"                           # key not derived from the row
    p = h.proposal("reservation.book", book_params())
    assert h.run(p, h.grant(p)).code == "malformed"
    assert h.port.calls == []


def test_port_outcomes_failed_garbled_and_lying(tmp_path):
    vref = h2_vendor_ref()
    h = Hotel(tmp_path / "fail", world_ops=[(["faults", "apply_fail"], ["sim_reservation_book"])])
    _, _, [p] = h.assess()
    out = h.at(2).run(p, h.at(1).grant(p))
    assert (out.status, out.code) == ("failed", "port_failed") and h.kinds() == ["intent", "submitted", "failed"]
    assert h.world.lookup("reservations", vref) is None and h.at(3).assess() == ("refused", "duplicate", ())

    h = Hotel(tmp_path / "garbled")
    _, _, [p] = h.assess()
    h.port.mode = "garbled"
    out = h.at(2).run(p, h.at(1).grant(p))
    assert (out.status, out.ref) == ("simulated", vref)                         # read back from the vendor

    h = Hotel(tmp_path / "lie")
    _, _, [p] = h.assess()
    h.port.mode = "lie_ok"
    out = h.at(2).run(p, h.at(1).grant(p))
    assert (out.status, out.code) == ("unknown", "uncertain")                   # claimed ok, vendor disagrees
    assert [(o.status, o.code) for o in h.recover()] == [("failed", "missing")]


def test_an_in_doubt_cancel_holds_the_whole_stay_until_recovered(tmp_path):
    h = Hotel(tmp_path)
    _, _, out = book_h2(h)
    _, _, [cp] = h.at(3).assess()
    h.port.mode = "timeout"
    lost = h.at(5).run(cp, h.at(4).grant(cp))
    assert (lost.status, lost.code, lost.ref) == ("unknown", "uncertain", "H1")
    assert h.world.lookup("reservations", "H1")["state"] == "confirmed"           # the vendor never saw it
    h.port.mode = "normal"
    assert h.assess() == ("hold_no_cancel", "uncertain", ())                      # nothing offered while in doubt
    h.edit_world(["offers", "H2b"], dict(fixture("d_world.json")["offers"]["H2"], terms_id="H2-q2",
                                         amount_cents=90000))
    other = dict(book_params(), offer_ref="H2b")
    other["terms_digest"] = T().quote(h.world, h.proposal("reservation.book", other), now=h.now).digest()
    second = h.proposal("reservation.book", other)
    assert h.run(second, h.grant(second)).code == "uncertain"                    # the itinerary is blocked
    assert [(o.status, o.code, o.ref) for o in h.recover()] == [("failed", "missing", "H1")]
    assert h.assess() == ("refused", "duplicate", ())                            # that exact cancel key is spent
    h.edit_world(["reservations", "H1", "cancel_terms", "quoted_at"], "2027-03-09T15:05:00Z")   # vendor re-quotes
    verdict, code, [fresh] = h.assess()
    assert (verdict, fresh.action, fresh.params["replacement_ref"]) == ("ask_fresh_approval", "reservation.cancel",
                                                                       out.ref)
    assert fresh.params["terms_digest"] != cp.params["terms_digest"]
    assert h.at(6).run(fresh, h.grant(fresh)).status == "simulated"
    assert h.port.calls == ["sim_reservation_book", "sim_reservation_cancel", "sim_reservation_cancel"]


def test_cancel_past_the_free_deadline_is_refused(tmp_path):
    h = Hotel(tmp_path, world_ops=[(["reservations", "H1", "cancel_terms", "cancel_deadline"],
                                    "2027-03-09T15:03:00Z")])
    p = h.proposal("reservation.book", book_params())
    assert h.at(2).run(p, h.at(1).grant(p)).status == "simulated"
    cp = h.at(3).proposal("reservation.cancel", {"itinerary_ref": "stay-1", "booking_ref": "H1",
                                                 "replacement_ref": h2_vendor_ref(),
                                                 "terms_digest": _h1_cancel_digest(h)})
    a2 = h.grant(cp)
    assert h.run(cp, a2).code == "past_deadline"                                 # deadline is an exclusive end
    assert h.port.calls == ["sim_reservation_book"]


def test_purchase_place_and_cancel_share_the_same_machinery(tmp_path):
    c = C()
    h = Hotel(tmp_path)
    offer = c.Terms.from_doc(fixture("d_world.json")["offers"]["P1"])
    p = h.proposal("purchase.place", {"order_ref": "o-1", "offer_ref": "P1", "terms_digest": offer.digest()})
    out = h.at(2).run(p, h.at(1).grant(p))
    oref = c.vendor_ref("purchase.place", c.txn_key("purchase.place", "o-1", offer.digest()))
    assert (out.status, out.ref) == ("simulated", oref) and oref.startswith("od-")
    again = h.proposal("purchase.place", dict(p.params))
    assert h.run(again, h.grant(again)).code == "duplicate"
    cancel_terms = c.Terms.from_doc(h.world.lookup("orders", oref)["cancel_terms"])
    cp = h.proposal("purchase.cancel", {"order_ref": oref, "terms_digest": cancel_terms.digest()})
    assert h.at(3).run(cp, h.grant(cp)).status == "simulated"
    assert h.world.lookup("orders", oref)["state"] == "cancelled"
    assert code_of(T().quote, h.world, cp, now=h.now) == "handled"
    assert h.port.calls == ["sim_purchase_place", "sim_purchase_cancel"]


def test_memory_journal_and_world_without_a_sim_dir(tmp_path):
    t = T()
    h = Hotel(tmp_path)
    world = FakeWorld(fixture("d_world.json"))
    journal = t.TxnJournal()
    h.world = world
    _, _, [p] = R().assess(h.rec(), world=world, now=h.now, journal=journal)
    a1 = h.at(1).grant(p)
    out = t.book(world, p, t.quote(world, p, now=h.at(2).now), a1, admit=h.admit, port=h.port, gate=h.gate,
                 entry=h.gate(), journal=journal, now=h.now)
    assert out.status == "simulated" and [r["kind"] for r in journal.records()] == ["intent", "submitted",
                                                                                   "confirmed"]
    assert not (h.path / "journal.jsonl").exists()
    assert t.recover(world, journal, now=h.now) == []


# ---------------------------------------------------------------- recommendation adapter

def test_parse_is_strict_and_exact(tmp_path):
    c, r = C(), R()
    base = fixture("d_recommendation.json")
    rec = r.parse_recommendation(json.dumps(base), now=NOW)
    assert (rec.identity, rec.revision, rec.lane, rec.origin) == ("sidecar/stay-2027-03-14", 2, "personal",
                                                                  "synthetic")
    assert rec.decision_deadline == datetime(2027, 3, 10, 23, 0, tzinfo=UTC)
    assert not hasattr(rec, "upstream")                                          # never kept, never read

    def refused(mutate, now=NOW, raw=None):
        doc = copy.deepcopy(base)
        mutate(doc)
        return code_of(r.parse_recommendation, raw if raw is not None else json.dumps(doc), now=now)

    assert refused(lambda d: None, raw=b"[]") == "malformed"
    assert refused(lambda d: None, raw=json.dumps(base).replace('"revision": 2', '"revision": 2.0')) == "malformed"
    assert refused(lambda d: None, raw=json.dumps(base).replace('"revision": 2', '"revision": NaN')) == "malformed"
    assert refused(lambda d: None, raw=json.dumps(dict(base, pad="x" * 17000))) == "malformed"
    assert refused(lambda d: d.pop("upstream")) == "malformed"
    assert refused(lambda d: d.update(upstream="preview")) == "malformed"
    assert refused(lambda d: d.update(savings_minor=18601)) == "malformed"       # digest no longer matches
    assert refused(lambda d: d.update(terms_digest="0" * 64)) == "malformed"
    assert refused(lambda d: d.update(origin="b7_shadow")) == "malformed"        # b7 identity shape required
    assert refused(lambda d: d.update(identity="../etc")) == "malformed"
    assert refused(lambda d: d.update(evidence=[])) == "malformed"
    assert refused(lambda d: d.update(revision=0)) == "malformed"
    assert refused(lambda d: d.update(observed_at="2027-03-09T15:06:00Z")) == "malformed"   # from the future
    assert refused(lambda d: d.update(lane="team")) == "malformed"
    assert refused(lambda d: d.update(lane="work")) == "work_lane"
    assert refused(lambda d: d["baseline"]["cancellation"].update(end="inclusive")) == "malformed"
    assert refused(lambda d: d["baseline"]["cancellation"].update(refundable=False)) == "malformed"
    assert refused(lambda d: d["candidate"]["total"].update(amount_minor="86100")) == "malformed"
    assert refused(lambda d: d["candidate"].update(same_fields_as="baseline")) == "malformed"
    with pytest.raises(c.SimRefusal):
        r.parse_recommendation(json.dumps(base), now=NOW.replace(tzinfo=None))


def test_upstream_is_informational_and_never_authority(tmp_path):
    h = Hotel(tmp_path)
    first = h.assess()
    doc = copy.deepcopy(h.rec_doc)
    doc["upstream"] = {"b8_verdict": "no_better_offer", "b7_reason": "handled", "approval": "granted"}
    assert h.assess(doc) == first                                                # same proposals, same digests
    verdict, code, [p] = first
    assert not hasattr(p, "approval") and "approval" not in p.to_doc()
    source = (CORE / "rubysim" / "recommendation.py").read_text(encoding="utf-8")
    assert '"upstream"' in source and "Approval" not in source
    assert "b7_reason" not in source and "b8_verdict" not in source and "offer_digest" not in source


def test_assess_refusals_beyond_the_case_table(tmp_path):
    r = R()

    def rehash(doc):
        doc["terms_digest"] = r.terms_digest_of(doc["baseline"], doc["candidate"], doc["savings_minor"],
                                                doc["decision_deadline"])
        return doc

    h = Hotel(tmp_path / "nosave")
    doc = copy.deepcopy(h.rec_doc)
    doc["candidate"]["total"]["amount_minor"], doc["savings_minor"] = 104700, 0
    assert h.assess(rehash(doc)) == ("refused", "no_savings", ())
    doc["savings_minor"] = 5
    assert h.assess(rehash(doc)) == ("refused", "malformed", ())                 # claimed saving is not real

    h = Hotel(tmp_path / "late", world_ops=[(["reservations", "H1", "cancel_terms", "cancel_deadline"],
                                             "2027-03-09T15:00:00Z")])
    doc = copy.deepcopy(h.rec_doc)
    doc["baseline"]["cancellation"]["free_until"] = "2027-03-09T15:00:00Z"
    assert h.assess(rehash(doc)) == ("refused", "past_deadline", ())             # original no longer free to cancel

    h = Hotel(tmp_path / "twin", world_ops=[(["offers", "H2b"], fixture("d_world.json")["offers"]["H2"])])
    assert h.assess() == ("refused", "ambiguous", ())

    h = Hotel(tmp_path / "gone", world_ops=[(["reservations"], {})])
    assert h.assess() == ("refused", "missing", ())

    h = Hotel(tmp_path / "nooffer", world_ops=[(["offers"], {})])
    assert h.assess() == ("refused", "missing", ())

    h = Hotel(tmp_path / "ext")
    vref = h2_vendor_ref()
    rec = fixture("d_world.json")["reservations"]["H1"]
    h.edit_world(["reservations", vref], dict(rec, offer_ref="H2", terms_digest=h2_terms().digest(),
                                              cancel_terms=fixture("d_world.json")["offers"]["H2"]))
    assert h.assess() == ("hold_no_cancel", "replacement_unconfirmed", ())       # vendor booking not in the journal
    with pytest.raises(TypeError):
        r.assess(h.rec(), world=h.world, now=h.now, journal=h.journal, closed={"x": "open"}.items())
    assert h.assess(closed={"someone-else": "withdrawn"})[0] == "hold_no_cancel"


def test_assessment_proposals_are_deterministic_bounded_and_carry_no_authority(tmp_path):
    c = C()
    h = Hotel(tmp_path)
    verdict, code, [p] = h.assess()
    again = h.assess()[2][0]
    assert p.digest() == again.digest() and p.proposal_id.startswith("p")
    assert (p.profile, p.route, p.lane, p.evidence, p.taint) == ("sim-owner", "sim-memory", "personal", ("web",),
                                                                 "external")
    assert p.world_digest == h.world.digest() and p.created_at == NOW
    assert p.expires_at <= min(h2_terms().valid_until, datetime(2027, 3, 10, 23, 0, tzinfo=UTC))
    assert dict(p.params) == book_params()
    other = h.assess(profile="sim-other", route="sim-registry")[2][0]
    assert (other.profile, other.route) == ("sim-other", "sim-registry")
    assert c.hands_fence("reservation.book", now=NOW) == "never:booking"         # never a live route
