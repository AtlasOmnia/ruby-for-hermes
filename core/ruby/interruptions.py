"""Shadow-only interruption review. No offer creation, delivery or durable send claim.

The trusted harness supplies in-memory, nonblocking evidence snapshots, not a network
adapter. Review runs inside detection's write transaction. The return value is a
point-in-time simulation and is never a token authorizing a later notification.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Callable

from . import caps, responsibilities as ledger, schedule
from . import watch_feedback
from .hotel_watch import MAX_AGE, Rate, compare


@dataclass(frozen=True)
class Policy:
    minimum_confidence: int
    minimum_minor: int

    def __post_init__(self):
        if (type(self.minimum_confidence) is not int or not 0 <= self.minimum_confidence <= 100
                or type(self.minimum_minor) is not int or self.minimum_minor < 0):
            raise ValueError("invalid practice thresholds")


@dataclass(frozen=True)
class Evidence:
    key: ledger.Key
    revision: int
    evidence: str
    handled: bool | None
    confidence: int
    quote: Rate | None
    checked_at: datetime
    valid_until: datetime


@dataclass(frozen=True)
class Review:
    policy: Policy
    # One coherent in-memory view per phase. Never assemble release evidence
    # by visiting providers one at a time: a later visit can invalidate an earlier one.
    snapshot: Callable[[tuple[ledger.Key, ...]], dict[ledger.Key, Evidence | None]]
    clock: Callable[[], datetime]


@dataclass(frozen=True)
class Decision:
    reason: str
    savings_minor: int | None = None
    decide_by: datetime | None = None
    receipt: str | None = field(default=None, repr=False)


_PREVIEWS = """CREATE TABLE IF NOT EXISTS practice_previews (
    scope TEXT NOT NULL, item TEXT NOT NULL, at TEXT NOT NULL, local_date TEXT NOT NULL,
    PRIMARY KEY(scope,item)) WITHOUT ROWID"""


def _budget(conn, now, key):
    """Replay recent practice receipts under the actual caps, then undo all claims."""
    conn.execute(_PREVIEWS)
    if conn.execute("SELECT 1 FROM practice_previews WHERE scope=? AND item=?",
                    (key.scope, key.item)).fetchone():
        return "duplicate"
    conn.execute("SAVEPOINT practice_budget")
    try:
        conn.execute("""INSERT INTO send_ledger(at,local_date,surface,kind,counted)
            SELECT at,local_date,'tick','offer',1 FROM practice_previews WHERE local_date=? OR at>?""",
            (schedule.to_local(now).date().isoformat(), caps._iso(schedule.to_utc(now) - caps.HOUR * 2)))
        if watch_feedback._exists(conn):
            conn.execute("""INSERT INTO send_ledger(at,local_date,surface,kind,counted)
                SELECT at,local_date,'tick','offer',1 FROM practice_replies
                WHERE label='later' AND (local_date=? OR at>?)""",
                (schedule.to_local(now).date().isoformat(), caps._iso(schedule.to_utc(now) - caps.HOUR * 2)))
        last = conn.execute("SELECT max(at) FROM send_ledger WHERE counted=1").fetchone()[0]
        blocked = caps.global_claim(conn, now, surface="tick", kind="offer")
        if blocked:
            return blocked
        if last and not caps.spacing_ok(now, datetime.fromisoformat(last), False):
            return "gap"
    finally:
        conn.execute("ROLLBACK TO practice_budget")
        conn.execute("RELEASE practice_budget")
    return None


def _assess(s, rate, proof, policy, now):
    if (type(proof) is not Evidence or proof.key != s.key or proof.key.shadow is not True
            or type(proof.revision) is not int or proof.revision != s.revision or proof.evidence != s.evidence):
        return Decision("unverified")
    if proof.handled is None or type(proof.handled) is not bool:
        return Decision("unknown")
    if (type(proof.confidence) is not int or not policy.minimum_confidence <= proof.confidence <= 100):
        return Decision("confidence")
    if not all(isinstance(t, datetime) and t.utcoffset() is not None for t in (proof.checked_at, proof.valid_until)):
        return Decision("stale")
    seen = schedule.to_utc(proof.checked_at)
    if (not seen <= now < min(seen + MAX_AGE, schedule.to_utc(proof.valid_until))
            or seen.timestamp() < s.checked_at or now.timestamp() >= s.deadline):
        return Decision("stale")
    if proof.handled:
        return Decision("handled")
    if type(proof.quote) is not Rate:
        return Decision("unverified")
    match = compare(rate, proof.quote, now=now, checked_at=seen, valid_until=proof.valid_until,
                    handled=False, minimum_minor=0)
    if match is None:
        return Decision("ineligible")
    if match.savings_minor < policy.minimum_minor:
        return Decision("value")
    return Decision("preview", match.savings_minor, min(match.decide_by, seen + MAX_AGE))


def evaluate(conn, due, records, review, now, permitted):
    """Match only a currently observed exact revision. Earlier deadlines go first."""
    if not conn.in_transaction or type(review) is not Review or type(review.policy) is not Policy:
        raise ValueError("invalid review context")
    rates = {(b.signal.key, b.signal.revision, b.signal.evidence): b.rate for b in records if b}
    keys = tuple(s.key for s in due if s.key.shadow is True and
                 (s.key, s.revision, s.evidence) in rates)
    if not permitted():
        return None
    initial = review.snapshot(keys).copy() if keys else {}
    pending = []
    for s in due:
        rate = rates.get((s.key, s.revision, s.evidence))
        if rate is None or s.key.shadow is not True:
            pending.append((s, rate, None, Decision("unverified")))
            continue
        proof = initial.get(s.key)
        choice = _assess(s, rate, proof, review.policy, schedule.to_utc(now))
        pending.append((s, rate, proof, choice))

    # No tentative choices survive a slow batch without checking the release clock.
    candidates = tuple(s.key for s, _, _, choice in pending if choice.reason in ("preview", "handled"))
    if not permitted():
        return None
    refreshed = review.snapshot(candidates).copy() if candidates else {}
    at = review.clock()
    if at.utcoffset() is None or schedule.to_utc(at) < schedule.to_utc(now) or not permitted():
        return None
    results = []
    for s, rate, proof, choice in pending:
        if s.key in candidates:
            fresh = refreshed.get(s.key)
            choice = _assess(s, rate, fresh, review.policy, schedule.to_utc(at))
            if (choice.reason in ("handled", "preview")
                    and schedule.to_utc(fresh.checked_at) < schedule.to_utc(proof.checked_at)):
                choice = Decision("stale")
            elif choice.reason == "handled":
                if not ledger.finish(conn, s.key, revision=s.revision, reason="handled"):
                    return None
            elif choice.reason == "preview":
                if fresh != proof:
                    choice = Decision("changed")
                else:
                    block = _budget(conn, at, s.key)
                    if block:
                        choice = Decision(block)
                    else:
                        conn.execute("INSERT INTO practice_previews VALUES(?,?,?,?)",
                                     (s.key.scope, s.key.item, caps._iso(at), schedule.to_local(at).date().isoformat()))
                        token = watch_feedback.issue(conn, s, at, choice.decide_by, caps._iso(at),
                                                     schedule.to_local(at).date().isoformat())
                        choice = replace(choice, receipt=token)
        results.append(choice)
    return tuple(results)