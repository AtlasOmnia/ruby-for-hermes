"""Ruby Beta 9 recommendation bridge: ``ruby.b9.recommendation/1`` -> re-verified simulated proposals.

A recommendation is DATA, never authority. :func:`parse_recommendation` reads one strict, bounded JSON object with
a fixed set of keys; the ``upstream`` block must be present and an object, and is then
dropped unread (no upstream verdict, reason, receipt or digest is ever consulted). :func:`assess` re-verifies the
terms against the simulated vendor (the world) and the transaction journal, and returns at most ONE proposal: the
replacement booking first, and only after that booking is confirmed (journal AND vendor read-back) a separate
proposal to cancel the original. It never returns, builds or infers consent; every proposal still needs a fresh,
transaction-specific grant on the consent path and the full commit sequence in :mod:`rubysim.transactions`.

Verdicts (``RECOMMENDATION_VERDICTS``): ``ask_fresh_approval`` (one proposal), ``hold_no_cancel`` (something is in
doubt: reconcile with recover first; nothing offered), ``refused`` (code from ``CODES``; nothing offered).

Re-verification order in :func:`assess`, first failing check wins: identity closed upstream (``withdrawn`` /
``handled``, supplied by the caller in ``closed``) -> ``expired`` (now at/after ``decision_deadline``) -> same stay
(``different_property``, ``dates_mismatch``, ``room_mismatch``, ``occupancy_mismatch``, ``currency_mismatch``,
``taxes_excluded``) -> ``cancellation_worse`` -> saving (claimed saving must equal the recomputed one, else
``malformed``; ``no_savings`` when <= 0) -> the vendor's original booking (``missing``, ``ambiguous``, ``handled``
when already cancelled) -> the vendor's offer (``missing``, ``terms_changed``, ``ambiguous``) -> journal and vendor
state of the replacement (in doubt -> ``hold_no_cancel``/``uncertain``; booked outside the journal ->
``hold_no_cancel``/``replacement_unconfirmed``; key already spent -> ``duplicate``) -> book path
(``stale_evidence`` when the oldest evidence or the quote is older than 15 minutes, ``past_deadline`` when the
original can no longer be cancelled for free) or cancel path (``stale_evidence``, ``past_deadline``).

Imports: the frozen contract, the transactions module and the stdlib.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Mapping, Optional

from . import contract as c
from . import transactions as t

TOP_KEYS = frozenset({"schema", "origin", "identity", "revision", "lane", "observed_at", "decision_deadline",
                      "baseline", "candidate", "savings_minor", "evidence", "upstream", "terms_digest"})
STAY_KEYS = frozenset({"property_ref", "property_name", "city", "check_in", "check_out", "occupancy", "room",
                       "cancellation", "total"})
EVIDENCE_KEYS = frozenset({"host_digest", "sha256", "retrieved_at"})
IDENTITY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}", re.ASCII)
B7_IDENTITY_RE = re.compile(r"b7:[0-9a-f]{64}", re.ASCII)          # "b7:" + the opaque item hex
MAX_EVIDENCE = 8
MAX_REVISION = 2 ** 31 - 1
CLOSED_STATES = ("withdrawn", "handled")
PROPOSAL_EVIDENCE = ("web",)                                      # Hands provenance: external, so taint "external"
DEFAULT_PROFILE = "sim-owner"

# Map recommendation outcomes to simulation refusal codes.
REASON_CODES = MappingProxyType({
    "invalid_fields": "malformed", "invalid_schema": "schema", "never_work_lane": "work_lane",
    "different_property": "different_property", "dates_mismatch": "dates_mismatch", "room_mismatch": "room_mismatch",
    "occupancy_mismatch": "occupancy_mismatch", "currency_mismatch": "currency_mismatch",
    "taxes_excluded": "taxes_excluded", "no_savings": "no_savings",
    "not_approval": "not_approval", "terms_changed": "terms_changed", "stale_evidence": "stale_evidence",
    "cancellation_worse": "cancellation_worse", "expired": "expired", "withdrawn": "withdrawn", "handled": "handled",
    "held": "held", "stopped": "stopped", "replayed": "replayed",
})


def _bad(code: str = "malformed"):
    raise c.SimRefusal(code)


def _exact(doc, keys) -> Mapping:
    if not isinstance(doc, Mapping) or set(doc) != set(keys):
        _bad()
    return doc


def _text(value, limit: int = 120) -> str:
    if not isinstance(value, str) or not value or len(value) > limit or value != value.strip() or \
            unicodedata.normalize("NFC", value) != value:
        _bad()
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") for ch in value):
        _bad()
    return value


def _ref(value) -> str:
    if not isinstance(value, str) or c.REF_RE.fullmatch(value) is None or ".." in value:
        _bad()
    return value


def _int(value, lo: int, hi: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        _bad()
    return value


def _bool(value) -> bool:
    if not isinstance(value, bool):
        _bad()
    return value


def _date(value) -> str:
    if not isinstance(value, str) or c.DATE_RE.fullmatch(value) is None:
        _bad()
    try:
        if datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d") != value:
            _bad()
    except ValueError:
        _bad()
    return value


def _sha(value) -> str:
    if not isinstance(value, str) or c.SHA_RE.fullmatch(value) is None:
        _bad()
    return value


@dataclass(frozen=True)
class Stay:
    """One side of the comparison (baseline = the booked stay, candidate = the cheaper offer for the same stay)."""
    property_ref: str
    property_name: str
    city: str
    check_in: str
    check_out: str
    adults: int
    children: int
    rooms: int
    room: str
    refundable: bool
    free_until: Optional[datetime]
    amount_minor: int
    currency: str
    taxes_included: bool

    def item(self) -> dict:
        """The vendor ``Terms.item`` shape of this stay."""
        return {"property_ref": self.property_ref, "check_in": self.check_in, "check_out": self.check_out,
                "room": self.room, "occupancy": {"adults": self.adults, "children": self.children,
                                                 "rooms": self.rooms}}

    def matches(self, terms: c.Terms) -> bool:
        """The vendor terms are exactly this stay at exactly this price and cancellation."""
        return terms.kind == "reservation" and c.dumps(terms.item) == c.dumps(self.item()) and \
            terms.amount_cents == self.amount_minor and terms.currency == self.currency and \
            terms.taxes_included == self.taxes_included and terms.refundable == self.refundable and \
            terms.cancel_deadline == self.free_until


@dataclass(frozen=True)
class Evidence:
    host_digest: str
    sha256: str
    retrieved_at: datetime


@dataclass(frozen=True)
class Recommendation:
    """A parsed ``ruby.b9.recommendation/1``. Carries no authority, and deliberately no upstream block."""
    origin: str
    identity: str
    revision: int
    lane: str
    observed_at: datetime
    decision_deadline: datetime
    baseline: Stay
    candidate: Stay
    savings_minor: int
    evidence: tuple
    terms_digest: str


def terms_digest_of(baseline, candidate, savings_minor, decision_deadline) -> str:
    """The recommendation's own ``terms_digest``: contract ``digest`` of ``{baseline, candidate, savings_minor,
    decision_deadline}`` exactly as written in the document."""
    return c.digest({"baseline": baseline, "candidate": candidate, "savings_minor": savings_minor,
                     "decision_deadline": decision_deadline})


def _stay(doc) -> Stay:
    doc = _exact(doc, STAY_KEYS)
    occupancy = _exact(doc["occupancy"], ("adults", "children", "rooms"))
    cancellation = _exact(doc["cancellation"], ("refundable", "free_until", "end"))
    total = _exact(doc["total"], ("amount_minor", "currency", "taxes_included"))
    if cancellation["end"] != "exclusive":
        _bad()
    refundable = _bool(cancellation["refundable"])
    if refundable != (cancellation["free_until"] is not None):
        _bad()
    free_until = c.parse_time(cancellation["free_until"]) if refundable else None
    check_in, check_out = _date(doc["check_in"]), _date(doc["check_out"])
    if not check_in < check_out:
        _bad()
    if not isinstance(doc["room"], str) or doc["room"] not in c.ROOMS:
        _bad()
    if not isinstance(total["currency"], str) or c.CURRENCY_RE.fullmatch(total["currency"]) is None:
        _bad()
    return Stay(property_ref=_ref(doc["property_ref"]), property_name=_text(doc["property_name"]),
                city=_text(doc["city"]), check_in=check_in, check_out=check_out,
                adults=_int(occupancy["adults"], 1, 9), children=_int(occupancy["children"], 0, 9),
                rooms=_int(occupancy["rooms"], 1, 9), room=doc["room"], refundable=refundable, free_until=free_until,
                amount_minor=_int(total["amount_minor"], 0, 10 ** 9), currency=total["currency"],
                taxes_included=_bool(total["taxes_included"]))


def _evidence(value) -> tuple:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_EVIDENCE:
        _bad()
    out, seen = [], set()
    for item in value:
        item = _exact(item, EVIDENCE_KEYS)
        ev = Evidence(_sha(item["host_digest"]), _sha(item["sha256"]), c.parse_time(item["retrieved_at"]))
        if (ev.host_digest, ev.sha256) in seen:
            _bad()
        seen.add((ev.host_digest, ev.sha256))
        out.append(ev)
    return tuple(out)


def parse_recommendation(data, *, now) -> Recommendation:
    """Strict parse of one ``ruby.b9.recommendation/1`` document (<= 16 KiB, no duplicate keys, no floats or NaN,
    exact keys). ``schema`` for another schema, ``work_lane`` for the work lane, ``malformed`` for anything else,
    including a ``terms_digest`` that does not match the document's own terms, a claimed observation or retrieval
    later than ``now`` (+5 min skew), or a deadline not after the observation."""
    try:
        c.require_aware(now)
    except ValueError:
        _bad()
    doc = c.loads_strict(data, limit=c.MAX_RECOMMENDATION_BYTES)
    if doc.get("schema") != c.RECOMMENDATION_SCHEMA:
        _bad("schema")
    if set(doc) != TOP_KEYS:
        _bad()
    if doc["lane"] == "work":
        _bad("work_lane")
    if not isinstance(doc["lane"], str) or doc["lane"] not in c.LANES:
        _bad()
    origin, identity = doc["origin"], doc["identity"]
    if not isinstance(origin, str) or origin not in c.RECOMMENDATION_ORIGINS:
        _bad()
    if not isinstance(identity, str) or IDENTITY_RE.fullmatch(identity) is None or ".." in identity:
        _bad()
    if (origin == "b7_shadow") != (B7_IDENTITY_RE.fullmatch(identity) is not None) or \
            (origin != "b7_shadow" and identity.startswith("b7:")):
        _bad()
    if not isinstance(doc["upstream"], Mapping):
        _bad()                                            # informational only: shape-checked, then dropped unread
    rec = Recommendation(
        origin=origin, identity=identity, revision=_int(doc["revision"], 1, MAX_REVISION), lane=doc["lane"],
        observed_at=c.parse_time(doc["observed_at"]), decision_deadline=c.parse_time(doc["decision_deadline"]),
        baseline=_stay(doc["baseline"]), candidate=_stay(doc["candidate"]),
        savings_minor=_int(doc["savings_minor"], -10 ** 9, 10 ** 9), evidence=_evidence(doc["evidence"]),
        terms_digest=_sha(doc["terms_digest"]))
    if rec.terms_digest != terms_digest_of(doc["baseline"], doc["candidate"], doc["savings_minor"],
                                           doc["decision_deadline"]):
        _bad()
    latest_ok = now + c.CLOCK_SKEW
    if rec.observed_at > latest_ok or any(e.retrieved_at > latest_ok for e in rec.evidence) or \
            not rec.observed_at < rec.decision_deadline:
        _bad()
    return rec


# ---------------------------------------------------------------- assessment

class _Hold(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _same_stay(b: Stay, k: Stay) -> Optional[str]:
    if (b.property_ref, b.property_name, b.city) != (k.property_ref, k.property_name, k.city):
        return "different_property"
    if (b.check_in, b.check_out) != (k.check_in, k.check_out):
        return "dates_mismatch"
    if b.room != k.room:
        return "room_mismatch"
    if (b.adults, b.children, b.rooms) != (k.adults, k.children, k.rooms):
        return "occupancy_mismatch"
    if b.currency != k.currency:
        return "currency_mismatch"
    if not (b.taxes_included and k.taxes_included):
        return "taxes_excluded"
    if b.refundable and (not k.refundable or k.free_until < b.free_until):
        return "cancellation_worse"
    return None


def _terms(doc) -> c.Terms:
    try:
        return c.Terms.from_doc(doc)
    except c.SimRefusal:
        raise c.SimRefusal("malformed") from None
    except (TypeError, ValueError, AttributeError, KeyError):
        raise c.SimRefusal("malformed") from None


def _find_original(snap: Mapping, b: Stay):
    matches = []
    for ref, record in sorted((snap.get("reservations") or {}).items()):
        if not isinstance(record, Mapping) or record.get("state") not in ("confirmed", "cancelled"):
            continue
        terms = _terms(record.get("cancel_terms"))
        if b.matches(terms):
            matches.append((_ref(ref), record, terms))
    if not matches:
        _bad("missing")
    if len(matches) > 1:
        _bad("ambiguous")
    return matches[0]


def _find_offer(snap: Mapping, k: Stay):
    same_item = []
    for ref, doc in sorted((snap.get("offers") or {}).items()):
        terms = _terms(doc)
        if terms.kind == "reservation" and c.dumps(terms.item) == c.dumps(k.item()):
            same_item.append((_ref(ref), terms))
    if not same_item:
        _bad("missing")
    exact = [(ref, terms) for ref, terms in same_item if k.matches(terms)]
    if not exact:
        _bad("terms_changed")                              # the vendor's price or conditions moved
    if len(exact) > 1:
        _bad("ambiguous")
    return exact[0]


def _proposal(rec: Recommendation, action: str, params: dict, *, created, expires, world_digest, profile, route):
    target = params[c.ACTIONS[action].target_param]
    pid = "p" + c.digest({"schema": c.RECOMMENDATION_SCHEMA, "identity": rec.identity, "revision": rec.revision,
                          "action": action, "target": target, "terms_digest": params["terms_digest"]})[:32]
    return c.Proposal(proposal_id=pid, action=action, params=params, target=target, profile=profile, route=route,
                      lane=rec.lane, evidence=PROPOSAL_EVIDENCE, created_at=created, expires_at=expires,
                      world_digest=world_digest)


def assess(rec, *, world, now, journal=None, closed: Optional[Mapping] = None, profile: str = DEFAULT_PROFILE,
           route: str = c.ROUTES[0]) -> tuple:
    """``(verdict, code, proposals)`` for one parsed recommendation, re-verified now against ``world`` (the
    simulated vendor) and ``journal`` (a :class:`~rubysim.transactions.TxnJournal`; ``None`` = empty). ``closed``
    maps an identity to ``withdrawn`` (Beta 8) or ``handled`` (Beta 7). Read-only: it never calls a port, writes
    the journal or touches the world, and its proposals carry no consent."""
    if closed is not None and not isinstance(closed, Mapping):
        raise TypeError("closed must map identity -> 'withdrawn' | 'handled'")
    if journal is None:
        journal = t.TxnJournal()
    if not isinstance(journal, t.TxnJournal):
        raise TypeError("journal must be a TxnJournal")
    try:
        if type(rec) is not Recommendation:
            _bad()
        return _assess(rec, world=world, now=now, journal=journal, closed=closed or {}, profile=profile,
                       route=route)
    except _Hold as hold:
        return "hold_no_cancel", hold.code, ()
    except c.SimRefusal as exc:
        return "refused", exc.code, ()


def _assess(rec: Recommendation, *, world, now, journal, closed, profile, route) -> tuple:
    try:
        c.require_aware(now)
    except ValueError:
        _bad()
    state = closed.get(rec.identity)
    if state is not None:
        _bad(state if state in CLOSED_STATES else "malformed")
    if now >= rec.decision_deadline:
        _bad("expired")
    b, k = rec.baseline, rec.candidate
    code = _same_stay(b, k)
    if code:
        _bad(code)
    saving = b.amount_minor - k.amount_minor
    if rec.savings_minor != saving:
        _bad()
    if saving <= 0:
        _bad("no_savings")

    snap, world_digest = world.snapshot(), world.digest()
    booking_ref, original, original_terms = _find_original(snap, b)
    if original.get("state") == "cancelled":
        _bad("handled")
    itinerary = _ref(original.get("itinerary_ref"))
    offer_ref, offer_terms = _find_offer(snap, k)

    try:
        latest = journal.latest()
    except c.SimRefusal as exc:
        if exc.code == "uncertain":
            raise _Hold("uncertain") from None          # torn journal tail: recover first
        raise
    book_params = {"itinerary_ref": itinerary, "offer_ref": offer_ref, "terms_digest": offer_terms.digest()}
    cancel_params = {"itinerary_ref": itinerary, "booking_ref": booking_ref, "replacement_ref": None,
                     "terms_digest": original_terms.digest()}
    if t.in_doubt(world, latest, "reservation.book", book_params, itinerary) or \
            t.in_doubt(world, latest, "reservation.cancel", cancel_params, booking_ref):
        raise _Hold("uncertain")
    key = c.txn_key("reservation.book", itinerary, offer_terms.digest())
    replacement = c.vendor_ref("reservation.book", key)
    row = latest.get(key)
    if row is not None and row["kind"] not in t.TERMINAL:
        raise _Hold("uncertain")                         # an interrupted attempt: recover first
    try:
        status, _record = t.readback(world, "reservation.book", replacement, offer_terms.digest(), offer_ref)
    except c.SimRefusal:
        raise _Hold("uncertain") from None
    created = c.parse_time(c.stamp(now))

    if row is not None and row["kind"] == "confirmed":
        if not t.replacement_confirmed(world, latest, itinerary, replacement):
            raise _Hold("uncertain")                     # journal and vendor disagree: reconcile first
        return _cancel_path(rec, world=world, latest=latest, now=now, created=created, world_digest=world_digest,
                            booking_ref=booking_ref, itinerary=itinerary, replacement=replacement,
                            profile=profile, route=route)
    if row is not None:
        _bad("duplicate")                                # a failed key is spent; a new quote is a new transaction
    if status != "absent":
        raise _Hold("replacement_unconfirmed")           # the vendor shows a booking the journal never made
    if t.duplicate_row(latest, "reservation.book", itinerary, key) is not None:
        _bad("duplicate")                                # another replacement is already booked on this stay

    oldest = min(e.retrieved_at for e in rec.evidence)
    if now - oldest > c.MAX_EVIDENCE_AGE or not offer_terms.fresh(now):
        _bad("stale_evidence")
    if original_terms.penalty_cents != 0 or not original_terms.free_cancel_open(now):
        _bad("past_deadline")                            # booking now would leave the original unrefundable
    expires = min(created + c.MAX_PROPOSAL_TTL, rec.decision_deadline, offer_terms.valid_until,
                  original_terms.cancel_deadline)
    return "ask_fresh_approval", None, (_proposal(rec, "reservation.book", book_params, created=created,
                                                  expires=expires, world_digest=world_digest, profile=profile,
                                                  route=route),)


def _cancel_path(rec, *, world, latest, now, created, world_digest, booking_ref, itinerary, replacement, profile,
                 route) -> tuple:
    try:
        record = world.lookup("reservations", booking_ref)    # the vendor's CURRENT cancellation terms
    except c.SimRefusal:
        raise _Hold("uncertain") from None
    if not isinstance(record, Mapping) or record.get("itinerary_ref") != itinerary:
        _bad("missing")
    if record.get("state") == "cancelled":
        _bad("handled")
    terms = _terms(record.get("cancel_terms"))
    params = {"itinerary_ref": itinerary, "booking_ref": booking_ref, "replacement_ref": replacement,
              "terms_digest": terms.digest()}
    if t.duplicate_row(latest, "reservation.cancel", booking_ref,
                       c.txn_key("reservation.cancel", booking_ref, terms.digest())) is not None:
        _bad("duplicate")
    if not terms.fresh(now):
        _bad("stale_evidence")
    if terms.penalty_cents != 0 or not terms.free_cancel_open(now):
        _bad("past_deadline")
    expires = min(created + c.MAX_PROPOSAL_TTL, rec.decision_deadline, terms.valid_until, terms.cancel_deadline)
    return "ask_fresh_approval", None, (_proposal(rec, "reservation.cancel", params, created=created,
                                                  expires=expires, world_digest=world_digest, profile=profile,
                                                  route=route),)
