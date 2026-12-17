"""Pure shadow revalidation and intervention scoring for mail-discovered watches (FR2, FR4).

``assess`` is a point-in-time simulation over one in-memory snapshot. It performs no I/O and
no writes. Evidence never grants authority: a ``Choice`` is never a send token, and only the
loop's own gates (controls, coverage, receipts, budget) may act on it. Day-only, ambiguous or
uncorroborated terms can never reach ``preview``. Malformed input is held closed with a reason,
never raised past the caller. Reasons and ``why`` tokens are fixed vocabularies, so a decision
can be explained per key without carrying message content.

Authentication: a ``Proof`` is trusted only when the trusted record source that built it set
``authenticated=True`` explicitly. The default is ``False``; anything other than the boolean
``True`` (missing, ``1``, ``"true"``) is ``unverified``. Trust is never inferred from terms,
text, confidence, corroboration or any label.

Clock contract (fail-closed by design): ``now`` is the evaluation instant, and every proof must be
observed at ``signal.checked_at <= proof.checked_at <= now``. A proof stamped before the watch's own
observation may predate a correction and is ``chronology``. A proof stamped after ``now`` cannot be
ordered against the evaluation clock (skew, or a different clock) and is ``stale``. There is no
tolerance window. A snapshot adapter must therefore stamp ``checked_at`` from the same clock the
loop evaluates with, no later than that evaluation's ``now``, and not from its own later wall clock.
It is fresh while ``now < min(checked_at + fresh_s, valid_until)``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hmac
import re
from typing import Callable

from . import responsibilities as ledger
from .hotel_watch import MAX_AGE

KINDS = ("hotel", "return", "renewal")
# Check order. The first failing gate names the reason.
REASONS = ("unverified", "chronology", "stale", "disagreement", "unknown", "handled", "permission",
           "review_only", "early", "confidence", "value", "preview")
WHY = frozenset({"exact_terms", "corroborated", "value_ok", "value_unknown", "within_lead", "urgent",
                 "day_only", "uncorroborated", "older_generation", "terms_conflict"})
LEAD_MIN, LEAD_MAX = 3600, 14 * 86400
RECEIPT_S = 48 * 3600   # frozen receipt expiry: min(deadline, surfaced_at + 48h)
_DAY_S = 86400          # a day-only deadline is the start of its local day (fixture span is DST-free)


def _int(value) -> bool:
    return type(value) is int


def _aware(value) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


@dataclass(frozen=True)
class Policy:
    minimum_confidence: int     # 0..100
    minimum_minor: int          # >= 0; holds only a KNOWN amount below it
    lead_s: int                 # default urgency window before the deadline
    urgent_s: int               # 0 < urgent_s <= every lead
    leads: tuple[tuple[str, int], ...] = ()   # per-kind lead override, e.g. (("hotel", 259200),)
    fresh_s: int = 900          # proof freshness, never above hotel_watch.MAX_AGE

    def __post_init__(self):
        leads = self.leads
        ok = (_int(self.minimum_confidence) and 0 <= self.minimum_confidence <= 100
              and _int(self.minimum_minor) and self.minimum_minor >= 0
              and _int(self.lead_s) and LEAD_MIN <= self.lead_s <= LEAD_MAX
              and _int(self.fresh_s) and 0 < self.fresh_s <= MAX_AGE.total_seconds()
              and type(leads) is tuple
              and all(type(p) is tuple and len(p) == 2 and p[0] in KINDS and type(p[0]) is str
                      and _int(p[1]) and LEAD_MIN <= p[1] <= LEAD_MAX for p in leads)
              and len({p[0] for p in leads}) == len(leads))
        if not ok or not _int(self.urgent_s) or not 0 < self.urgent_s <= min(
                [self.lead_s, *(p[1] for p in leads)]):
            raise ValueError("invalid shadow policy")

    def lead_for(self, kind: str) -> int:
        return dict(self.leads).get(kind, self.lead_s)


@dataclass(frozen=True)
class Proof:
    """One coherent snapshot of an independent trusted record for one watch.

    ``authenticated`` is appended with a closed default. Only the trusted record source sets it,
    after it has itself verified where the record came from. Every other constructor leaves it
    ``False``, and such a proof never verifies.
    """
    key: ledger.Key
    revision: int
    evidence: str
    terms: object = field(repr=False)   # mail_watch.Terms (duck typed); must hash back to ``evidence``
    handled: bool | None                # None means unknown
    permitted: bool                     # the source still allows a reminder
    corroborated: bool                  # exact terms confirmed by an independent source
    confidence: int                     # 0..100
    checked_at: datetime                # observation instant on the loop's evaluation clock (see module doc)
    valid_until: datetime
    authenticated: bool = False         # explicit True from the trusted source only; never inferred


@dataclass(frozen=True)
class Choice:
    """Simulation only; never authority or a send token."""
    reason: str
    kind: str | None = None
    value_minor: int | None = None
    urgency: str | None = None          # 'urgent' | 'routine'
    notify_at: datetime | None = None   # hypothetical release time
    decide_by: datetime | None = None
    why: tuple[str, ...] = ()
    receipt: str | None = field(default=None, repr=False)


def _terms(t) -> bool:
    try:
        return (type(t.kind) is str and t.kind in KINDS and _int(t.deadline) and 0 <= t.deadline < 2**63
                and type(t.exact) is bool
                and (t.value_minor is None or (_int(t.value_minor) and t.value_minor >= 0)))
    except AttributeError:
        return False


def _signal(s) -> bool:
    return (type(s) is ledger.Signal and type(s.key) is ledger.Key and s.key.shadow is True
            and all(_int(v) and 0 <= v < 2**63 for v in (s.revision, s.checked_at, s.deadline))
            and s.revision > 0 and type(s.evidence) is str
            and re.fullmatch(r"[0-9a-f]{64}", s.evidence) is not None)


def _same(a, b) -> bool:
    return type(a) is str and type(b) is str and a.isascii() and b.isascii() and hmac.compare_digest(a, b)


def _bound(check, terms, evidence) -> bool:
    try:
        digest = check(terms)
    except Exception:
        return False
    return _same(digest, evidence)


def _utc(epoch: int) -> datetime:
    return datetime.fromtimestamp(epoch, timezone.utc)


def _fresh(proof: Proof, policy: Policy, at: float) -> bool:
    if not (_aware(proof.checked_at) and _aware(proof.valid_until)):
        return False
    seen = proof.checked_at.timestamp()
    return seen <= at < min(seen + policy.fresh_s, proof.valid_until.timestamp())


def _proof_shape(proof) -> bool:
    # An unauthenticated proof is not evidence at all: it fails the first gate, as malformed input does.
    return (type(proof) is Proof and type(proof.revision) is int and _terms(proof.terms)
            and (proof.handled is None or type(proof.handled) is bool) and proof.authenticated is True)


def _day_only(signal, observed, proof, policy, at) -> Choice:
    """Mail terms not upgraded to an exact instant: review at best, never actionable."""
    kind = observed.kind
    if proof is None:
        return Choice("review_only", kind, why=("day_only", "uncorroborated"))
    if not _proof_shape(proof) or proof.key != signal.key:
        return Choice("unverified", kind)
    t = proof.terms
    if (proof.corroborated is True and t.exact is True and proof.revision == signal.revision
            and _fresh(proof, policy, at)
            and (t.kind != kind or not observed.deadline <= t.deadline < observed.deadline + _DAY_S
                 or None not in (t.value_minor, observed.value_minor) and t.value_minor != observed.value_minor)):
        return Choice("disagreement", kind, why=("day_only", "terms_conflict"))
    why = ("day_only",) if proof.corroborated is True else ("day_only", "uncorroborated")
    return Choice("review_only", kind, why=why)


def assess(signal: ledger.Signal, proof: Proof | None, policy: Policy, now: datetime,
           *, check: Callable[[object], str], observed=None) -> Choice:
    """Revalidate one due watch against one snapshot proof and score it.

    ``check`` maps terms to their evidence digest (``mail_watch.evidence_of`` bound to the
    secret and scope by the caller). ``observed`` optionally passes the terms the watch was
    discovered from; they must hash to ``signal.evidence``. Non-exact observed terms are only
    ever ``review_only`` or ``disagreement``: corroboration upgrades happen in intake, not here.
    """
    if type(policy) is not Policy or not _aware(now) or not _signal(signal) or not callable(check):
        return Choice("unverified")
    at = now.timestamp()
    if observed is not None:
        if not _terms(observed) or not _bound(check, observed, signal.evidence):
            return Choice("unverified")
        if observed.deadline != signal.deadline:
            return Choice("chronology", observed.kind)
        if not observed.exact:
            return _day_only(signal, observed, proof, policy, at)
    if not _proof_shape(proof) or proof.key != signal.key:
        return Choice("unverified")
    t = proof.terms
    if proof.revision < signal.revision:
        return Choice("stale", t.kind, why=("older_generation",))
    if proof.revision != signal.revision or not _same(proof.evidence, signal.evidence):
        return Choice("unverified", t.kind)
    if not _bound(check, t, proof.evidence):
        return Choice("unverified", t.kind)
    if t.deadline != signal.deadline or not _aware(proof.checked_at) \
            or proof.checked_at.timestamp() < signal.checked_at:
        return Choice("chronology", t.kind)
    if not _fresh(proof, policy, at) or at >= t.deadline:
        return Choice("stale", t.kind)
    if proof.handled is None:
        return Choice("unknown", t.kind)
    if proof.handled:
        return Choice("handled", t.kind)
    if proof.permitted is not True:
        return Choice("permission", t.kind)
    if not t.exact or proof.corroborated is not True:
        why = tuple(w for w, bad in (("day_only", not t.exact), ("uncorroborated", proof.corroborated is not True)) if bad)
        return Choice("review_only", t.kind, why=why)
    start = t.deadline - policy.lead_for(t.kind)
    if at < start:
        return Choice("early", t.kind, t.value_minor, notify_at=_utc(start),
                      why=("exact_terms", "corroborated"))
    if not _int(proof.confidence) or not policy.minimum_confidence <= proof.confidence <= 100:
        return Choice("confidence", t.kind, why=("exact_terms", "corroborated", "within_lead"))
    if t.value_minor is not None and t.value_minor < policy.minimum_minor:
        return Choice("value", t.kind, t.value_minor, why=("exact_terms", "corroborated", "within_lead"))
    urgent = t.deadline - at <= policy.urgent_s
    why = ("exact_terms", "corroborated", "value_unknown" if t.value_minor is None else "value_ok",
           "within_lead") + (("urgent",) if urgent else ())
    return Choice("preview", t.kind, t.value_minor, "urgent" if urgent else "routine",
                  notify_at=now.astimezone(timezone.utc),
                  decide_by=min(_utc(t.deadline), now.astimezone(timezone.utc) + timedelta(seconds=RECEIPT_S)),
                  why=why)
