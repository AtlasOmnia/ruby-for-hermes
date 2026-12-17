"""Synthetic, personal hotel confirmation detector. No transport, model or file reads.

The trusted practice harness supplies provenance separately from message content,
a stable per-workspace secret, account, grant generation and a current consent check.
Only a single supported confirmation format is recognized; no free-form guessing.
"""
from dataclasses import dataclass, field
from datetime import date, datetime
import hmac
import re
from typing import Callable

from . import interruptions, responsibilities as ledger, watch_feedback
from .hotel_watch import Rate


_HEADER = r"Reservation ([A-Z0-9]{4,24}) confirmed at ([A-Z0-9]{2,32})\n"
_FORMAT = re.compile(
    _HEADER +
    r"Stay: (\d{4}-\d\d-\d\d) to (\d{4}-\d\d-\d\d); ([1-9]) guests; "
    r"(1 king|2 queens); (breakfast included|room only)\n"
    r"Total including taxes and fees: USD (\d{1,7})\.(\d\d)\n"
    r"Free cancellation before (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:Z|[+-](?:(?:0\d|1[0-3]):[0-5]\d|14:00)))",
    re.ASCII,
)


@dataclass(frozen=True)
class Confirmation:
    lane: str
    protected: bool
    revision: int
    body: str = field(repr=False)


@dataclass(frozen=True)
class Booking:
    signal: ledger.Signal
    rate: Rate


@dataclass(frozen=True)
class Counts:
    admitted: int
    due: int
    rejected: int
    decisions: tuple[interruptions.Decision, ...] = ()


@dataclass
class PracticeFeed:
    secret: bytes = field(repr=False)
    account: str = field(repr=False)
    generation: int
    consent: Callable[[], bool]
    read: Callable[[], tuple[Confirmation, ...]]
    review: interruptions.Review | None = None
    # None means a synchronous fresh practice read, not a cached snapshot.
    verified_at: int | None = None
    grant: str | None = field(default=None, repr=False)
    revoke: bool = False
    health: object | None = field(default=None, init=False)
    result: Counts | None = field(default=None, init=False)

    def _ref(self, label, value):
        return hmac.digest(self.secret, f"{label}:{value}".encode(), "sha256").hex()

    def _scope(self):
        if (type(self.secret) is not bytes or len(self.secret) != 32 or type(self.account) is not str
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", self.account)
                or type(self.generation) is not int or not 0 < self.generation < 2**63):
            raise ValueError("invalid practice identity")
        return self._ref("synthetic-hotel", f"{self.account}:{self.generation}")

    def extract(self, item, now):
        booking = self._parse(item, now)
        if booking and booking.signal.deadline > booking.signal.checked_at:
            return booking
        return None

    def _parse(self, item, now):
        if (type(item) is not Confirmation or item.lane != "personal" or item.protected is not False
                or type(item.revision) is not int or not 0 < item.revision < 2**63
                or type(item.body) is not str or len(item.body) > 512 or now.utcoffset() is None):
            return None
        match = _FORMAT.fullmatch(item.body)
        if not match or item.body.endswith("-00:00"):
            return None
        ref, hotel, start, end, party, beds, terms, dollars, cents, limit = match.groups()
        try:
            arrive, depart = date.fromisoformat(start), date.fromisoformat(end)
            cutoff = datetime.fromisoformat(limit.replace("Z", "+00:00"))
        except ValueError:
            return None
        stamp, deadline = int(now.timestamp()), int(cutoff.timestamp())
        if stamp < 0 or deadline < 0 or cutoff.date() > arrive:
            return None
        scope = self._scope()
        key = ledger.Key(scope, self._ref(scope, f"booking:{hotel}:{ref}"), True)
        evidence = self._ref(scope, "confirmation:" + item.body)
        rate = Rate(hotel, arrive, depart, int(party), beds, terms, "USD", int(dollars+cents), True, cutoff, evidence)
        if not rate.complete():
            return None
        signal = ledger.Signal(key, item.revision, evidence, stamp, min(stamp + 1800, deadline - 1), deadline)
        return Booking(signal, rate)

    def process(self, conn, now, allowed):
        """One bounded practice snapshot. Due is read-only: only T4 may consume work."""
        from . import watch_controls, watch_health
        self.result = self.health = None
        scope = self._scope()
        stamp = int(now.timestamp())
        review = self.review
        grant = self.grant

        def authorized():
            # Disposable fixtures without a Controls record use the explicit
            # in-process consent callback. Once configured, both gates apply.
            state, current = watch_controls._state(conn)
            return (self.grant == grant and ((state == "off" and grant is None)
                                            or (state == "on" and current == grant)))

        def permitted():
            return (self.consent() is True and allowed() is True and self._scope() == scope
                    and self.review is review and self.revoke is False
                    and authorized() and not watch_health.revoked(conn, scope))

        if conn.in_transaction or not allowed() or not authorized() or watch_health.revoked(conn, scope):
            return
        if self.revoke is True:
            conn.execute("BEGIN IMMEDIATE")
            try:
                result = watch_health.record(conn, scope, now=stamp, status="revoked", verified_at=None)
                if authorized() and allowed() and self._scope() == scope and self.revoke is True:
                    conn.commit()
                    self.health = result
            finally:
                if conn.in_transaction:
                    conn.rollback()
            return
        if self.revoke is not False or not permitted():
            return
        try:
            items = self.read()
        except (OSError, TimeoutError):
            items = None
        if not permitted():
            return
        verified = stamp if self.verified_at is None else self.verified_at
        if (type(items) is not tuple or len(items) > 64 or type(verified) is not int or verified != stamp):
            conn.execute("BEGIN IMMEDIATE")
            try:
                result = watch_health.record(conn, scope, now=stamp, status="lost", verified_at=None)
                if permitted():
                    conn.commit()
                    self.health = result
            finally:
                if conn.in_transaction:
                    conn.rollback()
            return
        # Resolve identities and conflicts before deciding which deadlines are still useful.
        records = [self._parse(item, now) for item in items]
        # Resolve the highest revision per occurrence first. A lower-revision
        # conflict cannot veto a later cancellation, regardless of input order.
        latest = {}
        conflicts = set()
        unreadable = False
        veto = {}
        for item, booking in zip(items, records):
            if booking is None:
                if type(item) is Confirmation and item.lane == "personal" and item.protected is False:
                    unreadable = True
                    # A known header can veto only its own expiry. Without an
                    # identity the same-or-newer uncertainty applies to all keys.
                    header = re.match(_HEADER, item.body) if type(item.body) is str else None
                    target = None
                    if header:
                        ref, hotel = header.groups()
                        target = self._ref(scope, f"booking:{hotel}:{ref}")
                    rev = item.revision
                    veto[target] = max(veto.get(target, -1), rev if type(rev) is int and rev > 0 else 2**63)
                continue
            signal = booking.signal
            prior = latest.get(signal.key)
            if prior is None or signal.revision > prior.revision:
                latest[signal.key] = signal
                conflicts.discard(signal.key)
            elif signal.revision == prior.revision and signal.evidence != prior.evidence:
                conflicts.add(signal.key)
        stamp = int(now.timestamp())
        if conn.in_transaction:
            raise RuntimeError("practice requires its own transaction")
        conn.execute("BEGIN IMMEDIATE")
        try:
            if watch_health.revoked(conn, scope):
                return
            existing = set()
            if ledger._exists(conn):
                for key, signal in latest.items():
                    row = conn.execute("""SELECT revision,evidence FROM responsibilities
                        WHERE scope=? AND item=? AND shadow=1 AND status='watching'""",
                        (scope, key.item)).fetchone()
                    if row:
                        existing.add(key)
                    if row and row[0] > signal.revision:
                        conflicts.discard(key)  # already superseded on disk
                    elif row and row[0] == signal.revision and row[1] != signal.evidence:
                        conflicts.add(key)
            # Even a refused batch can reconcile independently verified updates
            # to watched bookings. Never start a new watch or preview on refusal.
            # Keep all effects tentative until the final consent check.
            refused = unreadable or bool(conflicts)
            health = watch_health.record(conn, scope, now=stamp, status="lost" if refused else "ok",
                                         verified_at=None if refused else verified)
            if not refused and health.status != "ok":
                return
            admitted = 0
            for s in latest.values():
                if s.key in conflicts or s.revision <= max(veto.get(None, -1), veto.get(s.key.item, -1)):
                    continue
                if s.deadline <= stamp:
                    ledger.expire_revision(conn, s.key, revision=s.revision, deadline=s.deadline, now=stamp)
                elif not refused or s.key in existing:
                    admitted += ledger.observe(conn, s, now=stamp)
            # First reconcile newly verified extensions at the exact cutoff.
            # A terminal key is never reopened, even if a stale replay arrives later.
            ledger.purge(conn, scope, shadow=True, now=stamp)
            due = ledger.due(conn, scope, shadow=True, now=stamp)
            due = [s for s in due if watch_feedback.ready(conn, s, stamp)]
            decisions = ()
            if not refused and review is not None:
                decisions = interruptions.evaluate(conn, due, records, review, now, permitted)
            if decisions is None or not permitted() or self.review is not review:
                return
            conn.commit()
            self.health = health
            if refused:
                return
            rejected = sum(b is None or b.signal.deadline <= stamp for b in records)
            self.result = Counts(admitted, len(due), rejected, decisions)
        finally:
            if conn.in_transaction:
                conn.rollback()