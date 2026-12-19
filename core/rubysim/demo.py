"""The deterministic Ruby Beta 9 practice demo. Simulation only, fictional data, fixed clock.

``run_demo(now)`` walks one fictional user through every control the simulation offers: preview, grant, run,
replay refusal, hold and resume, refusing a proposal, an uncertain purchase and its read-only recovery, the $186
hotel replacement (book the cheaper stay first, cancel the original only after the replacement is confirmed, each
with its own fresh approval), revocation and STOP. Everything runs in memory (world, replay ledger, transaction
journal, gate); nothing is written anywhere. The same ``now`` always gives the same lines (``demo.golden.txt``).

The seed world (:func:`seed_world`) is also what ``init`` installs by default, so the documented walkthrough and
the demo practise on the same fictional data.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from rubysim import contract as C
from rubysim import config as CFG

DEFAULT_NOW = "2026-12-16T15:00:00Z"
PROFILE = CFG.DEFAULT_PROFILE
USER = CFG.DEFAULT_USER
STOP_ID = "s" + "5" * 16

ITINERARY = "trip-lisbon-jan"
H1_BOOKING = "bk-h1-seed"
H2_OFFER = "offer-h2"
ADAPTER_OFFER = "offer-adapter"
HOTEL_ITEM = {"property_ref": "harbor-lane-test-hotel", "check_in": "2027-01-14", "check_out": "2027-01-17",
              "room": "one_king", "occupancy": {"adults": 2, "children": 0, "rooms": 1}}
STATE_KEYS = {"shipments": "status", "returns": "status"}


def _t(base: datetime, minutes: int) -> datetime:
    return base + timedelta(minutes=minutes)


def _base(now: datetime | None) -> datetime:
    return C.parse_time(DEFAULT_NOW) if now is None else C.parse_time(C.stamp(now))


def _terms(**kw) -> C.Terms:
    return C.Terms(**kw)


def h1_terms(t0: datetime) -> C.Terms:
    """The original (seed) booking H1: USD 1,047.00, refundable until 2027-01-12T23:00Z."""
    return _terms(terms_id="h1-original", kind="reservation", vendor="harbor-lane-test-hotel", item=HOTEL_ITEM,
                  amount_cents=104700, currency="USD", taxes_included=True, refundable=True,
                  cancel_deadline=datetime(2027, 1, 12, 23, 0, tzinfo=C.UTC), penalty_cents=34900,
                  recovery=("Look up the booking by its reference in the simulated vendor.",),
                  quoted_at=_t(t0, -60 * 24 * 14), valid_until=_t(t0, -60 * 24 * 14 + 60))


def h1_cancel_terms(t0: datetime) -> C.Terms:
    """Cancelling H1 now: full refund, no penalty (free cancellation still open)."""
    return _terms(terms_id="h1-cancel", kind="reservation", vendor="harbor-lane-test-hotel", item=HOTEL_ITEM,
                  amount_cents=104700, currency="USD", taxes_included=True, refundable=True,
                  cancel_deadline=datetime(2027, 1, 12, 23, 0, tzinfo=C.UTC), penalty_cents=0,
                  recovery=("Cancel the original only after the replacement is confirmed.",
                            "If the cancellation is not confirmed, keep the original and look it up again."),
                  quoted_at=_t(t0, 2), valid_until=_t(t0, 60 * 23))


def h2_terms(t0: datetime) -> C.Terms:
    """The replacement offer H2: same stay, USD 861.00 (USD 186.00 less), free cancellation one day longer."""
    return _terms(terms_id="h2-offer", kind="reservation", vendor="harbor-lane-test-hotel", item=HOTEL_ITEM,
                  amount_cents=86100, currency="USD", taxes_included=True, refundable=True,
                  cancel_deadline=datetime(2027, 1, 13, 23, 0, tzinfo=C.UTC), penalty_cents=28700,
                  recovery=("Look up the new booking by its reference in the simulated vendor.",
                            "If it is missing, keep the original booking; nothing is cancelled."),
                  quoted_at=_t(t0, -5), valid_until=_t(t0, 60 * 23))


def adapter_terms(t0: datetime) -> C.Terms:
    """A small non-refundable purchase whose simulated vendor loses one response (practise recovery)."""
    return _terms(terms_id="adapter-offer", kind="purchase", vendor="gadget-test-shop",
                  item={"item_ref": "travel-adapter", "quantity": 1}, amount_cents=2400, currency="USD",
                  taxes_included=True, refundable=False, cancel_deadline=None, penalty_cents=2400,
                  recovery=("Look up the order by its reference in the simulated vendor.",
                            "If it is missing, nothing was bought; do not order again until checked."),
                  quoted_at=_t(t0, -2), valid_until=_t(t0, 60 * 23))


def seed_world(now: datetime | None = None) -> dict:
    """The fictional practice world (SimWorld snapshot shape). Quotes are relative to ``now``
    (default :data:`DEFAULT_NOW`); restricted actions need ``SIM_NOW`` within 15 minutes of their quote."""
    t0 = _base(now)
    return {
        "schema": C.SCHEMA,
        "tasks": {"task-passport": {"title": "Renew passport photo", "due_date": "2026-12-20", "state": "open"}},
        "drafts": {},
        "documents": {"doc-receipt-1": {"folder": "inbox", "state": "inbox"},
                      "doc-itinerary": {"folder": "inbox", "state": "inbox"}},
        "folders": ["Receipts", "Travel"],                 # filing destinations; "inbox" is the unfiled state
        "calendar": {},
        "materials": {},
        "shipments": {"ship-boots": {"status": "shipped", "observed_at": C.time_text(_t(t0, -60 * 30))}},
        "returns": {},
        "offers": {H2_OFFER: h2_terms(t0).to_doc(), ADAPTER_OFFER: adapter_terms(t0).to_doc()},
        "reservations": {H1_BOOKING: {"itinerary_ref": ITINERARY, "offer_ref": "offer-h1",
                                      "terms_digest": h1_terms(t0).digest(), "state": "confirmed",
                                      "cancel_terms": h1_cancel_terms(t0).to_doc()}},
        "orders": {},
        "faults": {"apply_fail": [], "response_lost": ["sim_purchase_place"], "lookup_unavailable": []},
    }


def demo_config_doc() -> dict:
    return CFG.default_config_doc(PROFILE, USER)


def adapter_order_ref(t0: datetime) -> str:
    """The simulated vendor's reference for the practice adapter order (``purchase.place`` of ``order-adapter``)."""
    return C.vendor_ref("purchase.place", C.txn_key("purchase.place", "order-adapter", adapter_terms(t0).digest()))


def world_counts(snapshot) -> list:
    """``collection: state count, ...`` lines of a world snapshot: counts only, never titles or bodies."""
    out = []
    for name in ("tasks", "drafts", "documents", "calendar", "materials", "shipments", "returns", "reservations",
                 "orders"):
        records = snapshot.get(name)
        if not isinstance(records, dict) or not records:
            continue
        key = STATE_KEYS.get(name, "state")
        counts: dict = {}
        for record in records.values():
            state = record.get(key) if isinstance(record, dict) else None
            state = state if isinstance(state, str) and len(state) <= 24 else "?"
            counts[state] = counts.get(state, 0) + 1
        out.append(f"{name}: " + ", ".join(f"{s} {n}" for s, n in sorted(counts.items())))
    offers = snapshot.get("offers")
    if isinstance(offers, dict) and offers:
        out.append(f"offers: {len(offers)}")
    return out


class _Demo:
    """In-memory practice session: the same seams the CLI binds, with deterministic ids and a scripted clock."""

    def __init__(self, t0: datetime):
        world_mod, flows, transactions, ports, autonomy = (CFG.component(n) for n in
                                                           ("world", "flows", "transactions", "ports", "autonomy"))
        self.flows, self.transactions, self.autonomy = flows, transactions, autonomy
        self.t0 = t0
        self.now = t0
        self.config = CFG.config_from_doc(demo_config_doc(), now=t0)
        self.policy = self.config.policy
        self.actor = C.Actor(PROFILE, "cli", USER)
        self.world_mod, self.ports = world_mod, ports
        seed = seed_world(t0)
        # The demo's vendor is also briefly unreachable for the adapter order, so the lost response cannot be
        # read back at once: the outcome is unknown until the vendor answers again and recovery looks it up.
        seed["faults"]["lookup_unavailable"] = [adapter_order_ref(t0)]
        self.bind(world_mod.SimWorld(seed))
        self.ledger = autonomy.ReplayLedger(None)
        self.journal = transactions.TxnJournal(None)
        self.held = False
        self.stop_at = None
        self.revoked: set = set()
        self.n = 0
        self.lines: list = []

    def bind(self, world) -> None:
        self.world = world
        self.port = self.ports.SimPort(world, clock=lambda: self.now)     # the provider sees the demo clock

    def vendor_back(self) -> None:
        """The simulated vendor answers lookups again (same records, the lookup fault cleared)."""
        snapshot = self.world.snapshot()
        snapshot["faults"]["lookup_unavailable"] = []
        self.bind(self.world_mod.SimWorld(snapshot))

    # ---- deterministic ids and clock
    def _id(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}{self.n:032x}"

    def at(self, minutes: int) -> None:
        self.now = _t(self.t0, minutes)

    def gate(self) -> C.Gate:
        return C.Gate(held=self.held, hold_reason="held" if self.held else "",
                      stop_id=STOP_ID if self.stop_at else None, stop_at=self.stop_at,
                      revoked=frozenset(self.revoked), config_digest=self.config.digest, read_at=self.now)

    # ---- output
    def say(self, text: str = "") -> None:
        self.lines.append(text)

    def section(self, title: str) -> None:
        self.say()
        self.say(f"== {title} [{C.time_text(self.now)}]")

    # ---- the consent path
    def propose(self, action: str, params: dict) -> C.Proposal:
        spec = C.spec_of(action)
        if action in C.SENSITIVE and "terms_digest" not in params:
            draft = C.Proposal(proposal_id="p" + "0" * 32, action=action,
                               params={**params, "terms_digest": "0" * 64},
                               target=params[spec.target_param], profile=PROFILE, route="sim-memory",
                               lane="personal", evidence=("user",), created_at=self.now,
                               expires_at=self.now + self.config.ui.proposal_ttl, world_digest=self.world.digest())
            params = {**params, "terms_digest": self.transactions.quote(self.world, draft, now=self.now).digest()}
        return C.Proposal(proposal_id=self._id("p"), action=action, params=params,
                          target=params[spec.target_param], profile=PROFILE, route="sim-memory", lane="personal",
                          evidence=("user",), created_at=self.now,
                          expires_at=self.now + self.config.ui.proposal_ttl, world_digest=self.world.digest())

    def preview(self, proposal: C.Proposal) -> None:
        for line in self.flows.preview(self.world, proposal, now=self.now).lines():
            self.say("  | " + line)

    def grant(self, proposal: C.Proposal) -> C.Approval:
        terms = None
        if proposal.action in C.SENSITIVE:
            terms = self.transactions.quote(self.world, proposal, now=self.now)
        approval = C.Approval.issue(proposal, actor=self.actor, now=self.now, terms=terms,
                                    ttl=self.config.ui.approval_ttl, approval_id=self._id("a"),
                                    nonce=self._id(""))
        self.say(f"  grant: you consent to exactly this preview (single use, until "
                 f"{C.time_text(approval.expires_at)})")
        return approval

    def run(self, proposal: C.Proposal, approval, label: str = "run") -> C.Outcome:
        def admit(p, a):
            return self.autonomy.admit(self.policy, p, a, actor=self.actor, gate=self.gate, ledger=self.ledger,
                                       world_digest=self.world.digest(), now=self.now)

        entry = self.gate()
        if proposal.action in C.SENSITIVE:
            fn = self.transactions.book if proposal.action in ("reservation.book", "purchase.place") \
                else self.transactions.cancel
            terms = self.transactions.quote(self.world, proposal, now=self.now)
            outcome = fn(self.world, proposal, terms, approval, admit=admit, port=self.port, gate=self.gate,
                         entry=entry, journal=self.journal, now=self.now)
        else:
            decision = admit(proposal, approval)
            if not decision.ok:
                outcome = C.Outcome("refused", decision.code, proposal.action, proposal.digest(),
                                    self.world.digest(), 0, None)
            else:
                outcome = self.flows.execute(self.world, proposal, decision, port=self.port, gate=self.gate,
                                             entry=entry, approval=approval, now=self.now)
        self.say(f"  {label}: {describe(outcome)}")
        return outcome


def describe(outcome: C.Outcome) -> str:
    """One short, content-free line for an outcome."""
    if outcome.status == "simulated":
        return f"simulated ok ({outcome.action}, ref {outcome.ref})"
    if outcome.status == "unknown":
        return f"unknown sim:uncertain ({outcome.action}): may have happened; recover, never re-submit"
    if outcome.status == "refused":
        return f"refused sim:{outcome.code} ({outcome.action}); nothing was called"
    return f"failed sim:{outcome.code} ({outcome.action}); the simulated provider changed nothing"


def run_demo(now: datetime | None = None) -> list:
    """The full deterministic practice transcript (list of lines)."""
    t0 = _base(now)
    d = _Demo(t0)
    d.say("Ruby Beta 9 practice demo: simulation only, fictional data, fixed clock.")
    d.say(f"Clock: {C.time_text(t0)}. Profile: {PROFILE}. Route: sim-memory. Nothing leaves this process.")

    d.section("1. Preview, grant and run a task (level ask)")
    p1 = d.propose("task.create", {"task_ref": "task-pack", "title": "Pack for the Lisbon trip",
                                   "due_date": "2027-01-13"})
    d.preview(p1)
    a1 = d.grant(p1)
    d.run(p1, a1)
    d.run(p1, a1, "run again with the same approval")

    d.at(1)
    d.section("2. Hold, resume and refuse")
    p2 = d.propose("calendar.hold", {"hold_ref": "hold-flight", "start": "2027-01-14T08:00:00Z",
                                     "end": "2027-01-14T10:00:00Z", "title": "Flight to Lisbon (practice)"})
    a2 = d.grant(p2)
    d.held = True
    d.say("  hold: on (every run is refused while held)")
    d.run(p2, a2, "run while held")
    d.held = False
    d.say("  resume: hold cleared")
    d.run(p2, a2, "run after resume")
    p3 = d.propose("email.draft", {"draft_ref": "draft-late", "to": ["front-desk@harbor-lane.example"],
                                   "subject": "Late arrival", "body": "Hello,\nWe will arrive after 22:00.\nThanks"})
    d.preview(p3)
    a3 = d.grant(p3)
    d.revoked.add("proposal:" + p3.proposal_id)
    d.say("  refuse: you change your mind; the proposal is latched refused, nothing is drafted")
    d.run(p3, a3, "run after refuse (the earlier grant no longer counts)")

    d.at(2)
    d.section("3. An uncertain purchase and read-only recovery")
    p4 = d.propose("purchase.place", {"order_ref": "order-adapter", "offer_ref": ADAPTER_OFFER})
    d.preview(p4)
    a4 = d.grant(p4)
    d.run(p4, a4)
    p4b = d.propose("purchase.place", {"order_ref": "order-adapter", "offer_ref": ADAPTER_OFFER})
    a4b = d.grant(p4b)
    d.run(p4b, a4b, "try again before recovery")
    d.vendor_back()
    d.say("  the simulated vendor answers lookups again")
    for outcome in d.transactions.recover(d.world, d.journal, now=d.now):
        d.say(f"  recover: {describe(outcome)}")
    d.say("  recover looked the order up read-only; it never re-submitted the purchase")

    d.at(3)
    d.section("4. The $186 hotel replacement (restricted: fresh approval each, exact terms)")
    p5 = d.propose("reservation.book", {"itinerary_ref": ITINERARY, "offer_ref": H2_OFFER})
    d.preview(p5)
    replacement = C.vendor_ref("reservation.book", C.proposal_txn_key(p5))
    p6 = d.propose("reservation.cancel", {"itinerary_ref": ITINERARY, "booking_ref": H1_BOOKING,
                                          "replacement_ref": replacement})
    a6 = d.grant(p6)
    d.run(p6, a6, "cancel the original before the replacement is confirmed")
    d.at(4)
    a5 = d.grant(p5)
    d.at(5)
    d.run(p5, a5, "book the replacement")
    p7 = d.propose("reservation.cancel", {"itinerary_ref": ITINERARY, "booking_ref": H1_BOOKING,
                                         "replacement_ref": replacement})
    d.preview(p7)
    d.run(p7, a5, "cancel using the booking's approval")
    a7 = d.grant(p7)
    d.at(16)
    d.run(p7, a7, "cancel with an approval 11 minutes old")
    a7b = d.grant(p7)
    done = d.run(p7, a7b, "cancel with a fresh approval")
    if done.status == "simulated":
        saving = h1_terms(t0).amount_cents - h2_terms(t0).amount_cents
        d.say(f"  saving: {C.money(saving, 'USD')} (simulated; the original was cancelled only after the "
              f"replacement was confirmed)")

    d.at(17)
    d.section("5. Revoke and STOP")
    seen = C.fingerprint(d.world.snapshot()["tasks"]["task-passport"])
    p8 = d.propose("task.reschedule", {"task_ref": "task-passport", "seen": seen, "due_date": "2026-12-22"})
    a8 = d.grant(p8)
    d.revoked.add("action:task.reschedule")
    d.say("  revoke action:task.reschedule: deny-only latch, permanent")
    d.run(p8, a8, "run after revoke")
    p9 = d.propose("delivery.track", {"shipment_ref": "ship-boots", "status": "out_for_delivery",
                                      "observed_at": C.time_text(_t(t0, 10))})
    d.at(18)
    d.stop_at = d.now
    d.say("  stop: STOP epoch set; everything proposed or approved at or before it stays refused")
    d.run(p9, None, "observe-only run of an earlier proposal")
    d.at(19)
    p10 = d.propose("delivery.track", {"shipment_ref": "ship-boots", "status": "out_for_delivery",
                                       "observed_at": C.time_text(_t(t0, 10))})
    d.run(p10, None, "observe-only run proposed after STOP")

    d.section("6. Status (counts and codes only)")
    for line in world_counts(d.world.snapshot()):
        d.say("  " + line)
    d.say()
    d.say("Rollback: delete core/rubysim/ and the sim dir; Ruby and Hands state are never touched.")
    d.say(C.SIM_FOOTER)
    return [bounded(line) for line in d.lines]


def bounded(text: str) -> str:
    """One display line of at most :data:`contract.MAX_LINE` characters, inner whitespace collapsed."""
    text = str(text)
    indent = text[:len(text) - len(text.lstrip(" "))]
    text = indent + " ".join(text.split()) if text.strip() else ""
    return text if len(text) <= C.MAX_LINE else text[:C.MAX_LINE - 3] + "..."
