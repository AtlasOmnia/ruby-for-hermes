"""Opt-in shadow follow-through for mail-discovered watches. No transport, offer or delivery.

Reached only through the existing ``tick.run(practice_feed=MailFeed(...))`` seam, so the tick's
own gates (shadow mode, current slot, no DND/HOLD/STOP, strict synthetic firewall) apply first.
State lives in the existing practice tables: ``responsibilities`` (watches), ``practice_watch_health``
(coverage), ``practice_previews`` and ``practice_replies`` (receipts), plus ``practice_holds``: the
newest held (review-only) revision per occurrence, so a held correction keeps fencing the older
generation after its mail has left the read batch. Nothing raw is stored:
only opaque digests, epoch times and fixed reason tokens. A ``Choice`` is a point-in-time
simulation, never a send token; no ``offers``, ``deliveries`` or ``send_ledger`` row survives.
"""
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Callable

from . import caps, mail_watch, responsibilities as ledger, schedule, shadow_policy, watch_feedback
from .interruptions import _PREVIEWS

_RESERVED = ("bad_metadata",)          # an unreadable trusted record refuses the batch
_LABELS = {"dismiss": "irrelevant", "correction": "correct"}   # frozen reply vocabulary
_KEEP_S = shadow_policy.LEAD_MAX       # a held occurrence with nothing left to fence is kept this long
# One row per held occurrence: its three kind items, the newest held revision, the observation
# time, keyed claim digests (never the claimed date) and which kinds a record already lifted.
_HOLDS = """CREATE TABLE IF NOT EXISTS practice_holds (
    scope TEXT NOT NULL, item0 TEXT NOT NULL, item1 TEXT NOT NULL, item2 TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0), checked_at INTEGER NOT NULL CHECK(checked_at>=0),
    expires INTEGER NOT NULL, claimed INTEGER NOT NULL CHECK(claimed BETWEEN 0 AND 7),
    lifted INTEGER NOT NULL CHECK(lifted BETWEEN 0 AND 7), claims TEXT NOT NULL,
    PRIMARY KEY(scope,item0)) WITHOUT ROWID"""
# Forget and revoke run outside the loop (watch_controls, watch_health): drop held rows in the
# same transaction, so no hold outlives the payload of its occurrence or its scope.
_HOLD_FENCES = tuple(f"""CREATE TRIGGER IF NOT EXISTS practice_holds_{name} AFTER {event} ON {table}
    WHEN NEW.status='{status}' BEGIN DELETE FROM practice_holds WHERE {where}; END""" for name, event, table, status, where in (
    ("forget_new", "INSERT", "responsibilities", "forgotten", "scope=NEW.scope AND NEW.item IN (item0,item1,item2)"),
    ("forget", "UPDATE OF status", "responsibilities", "forgotten", "scope=NEW.scope AND NEW.item IN (item0,item1,item2)"),
    ("revoke_new", "INSERT", "practice_watch_health", "revoked", "scope=NEW.scope"),
    ("revoke", "UPDATE OF status", "practice_watch_health", "revoked", "scope=NEW.scope")))


@dataclass(frozen=True)
class _Held:
    items: tuple[str, str, str]
    revision: int
    checked_at: int
    expires: int
    claimed: int
    lifted: int
    claims: tuple[str, ...] = field(repr=False)


@dataclass(frozen=True)
class Counts:
    admitted: int
    due: int
    rejected: int
    review: int
    decisions: tuple[shadow_policy.Choice, ...] = ()     # one per due watch, deadline order
    keys: tuple[ledger.Key, ...] = ()                     # keys[i] is the watch of decisions[i]
    waiting: tuple[tuple[ledger.Key, shadow_policy.Choice], ...] = ()   # watching, not due now


@dataclass
class MailFeed:
    secret: bytes = field(repr=False)
    account: str = field(repr=False)
    generation: int
    zone: tzinfo
    consent: Callable[[], bool]
    read: Callable[[], tuple]                 # <= 64 mail_watch.MailItem; OSError/TimeoutError = outage
    policy: shadow_policy.Policy
    snapshot: Callable | None = None          # (keys) -> {Key: shadow_policy.Proof | None}, in memory
    clock: Callable[[], datetime] | None = None
    verified_at: int | None = None
    grant: str | None = field(default=None, repr=False)
    revoke: bool = False
    complete: Callable[[], bool] = lambda: True
    quiet: tuple[time, time] = (time(21), time(8))   # local [start, end): hypothetical release waits
    daily_budget: int = 2                     # practice receipts per local day, all practice scopes
    reconsider: int = 1                       # extra surfaces per generation after an accepted later
    health: object | None = field(default=None, init=False)
    result: Counts | None = field(default=None, init=False)

    def _scope(self):
        return mail_watch.scope_of(self.secret, self.account, self.generation)

    def _settings(self):
        quiet = self.quiet
        return (isinstance(self.zone, tzinfo) and type(self.policy) is shadow_policy.Policy
                and type(quiet) is tuple and len(quiet) == 2 and all(type(t) is time and t.tzinfo is None for t in quiet)
                and quiet[0] != quiet[1]
                and type(self.daily_budget) is int and 0 <= self.daily_budget <= 64
                and type(self.reconsider) is int and 0 <= self.reconsider <= 4)

    def _quiet_until(self, at):
        """None when ``at`` is outside quiet hours, else the next local end of quiet hours."""
        local = at.astimezone(self.zone)
        start, end = self.quiet
        now = local.time().replace(tzinfo=None)
        inside = (start <= now or now < end) if start > end else start <= now < end
        if not inside:
            return None
        day = local.date() if now < end else local.date() + timedelta(days=1)
        return datetime.combine(day, end, tzinfo=self.zone)

    def _hold_budget(self, conn, at, local_date):
        """Fixed-size daily practice budget, then the actual caps (claims always rolled back)."""
        used = 0
        if watch_feedback._exists(conn):
            used = conn.execute("SELECT count(*) FROM practice_replies WHERE local_date=?",
                                (local_date,)).fetchone()[0]
        if used >= self.daily_budget:
            return "budget"
        conn.execute("SAVEPOINT shadow_budget")
        try:
            if watch_feedback._exists(conn):
                conn.execute("""INSERT INTO send_ledger(at,local_date,surface,kind,counted)
                    SELECT at,local_date,'tick','offer',1 FROM practice_replies WHERE local_date=? OR at>?""",
                             (local_date, caps._iso(at - caps.HOUR * 2)))
            # Hypothetical surfaces are never sent, so the live 30 minute spacing between real
            # texts is not replayed here: the frozen daily budget may release two at one check-in.
            return caps.global_claim(conn, at, surface="tick", kind="offer")
        finally:
            conn.execute("ROLLBACK TO shadow_budget")
            conn.execute("RELEASE shadow_budget")

    def process(self, conn, now, allowed):
        """One bounded shadow check-in. Every effect commits together or not at all."""
        from . import watch_controls, watch_health
        self.result = self.health = None
        if not self._settings() or not isinstance(now, datetime) or now.utcoffset() is None:
            return
        scope = self._scope()
        stamp = int(now.timestamp())
        policy, snapshot, grant = self.policy, self.snapshot, self.grant
        check = lambda terms: mail_watch.evidence_of(self.secret, scope, terms)

        def authorized():
            state, current = watch_controls._state(conn)
            return (self.grant == grant and ((state == "off" and grant is None)
                                            or (state == "on" and current == grant)))

        def permitted():
            return (self.consent() is True and allowed() is True and self._scope() == scope
                    and self.policy is policy and self.snapshot is snapshot and self.revoke is False
                    and authorized() and not watch_health.revoked(conn, scope))

        def lost():
            conn.execute("BEGIN IMMEDIATE")
            try:
                result = watch_health.record(conn, scope, now=stamp, status="lost", verified_at=None)
                if permitted():
                    conn.commit()
                    self.health = result
            finally:
                if conn.in_transaction:
                    conn.rollback()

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
            whole = self.complete() is True
        except (OSError, TimeoutError):
            items, whole = None, False
        if not permitted():
            return
        verified = stamp if self.verified_at is None else self.verified_at
        if type(items) is not tuple or len(items) > 64 or not whole or type(verified) is not int or verified != stamp:
            lost()
            return

        # Read phase: classify every item, then keep the newest revision per occurrence and kind.
        latest, conflicts, holds = {}, set(), []
        refused = False
        rejected = review = 0
        for item in items:
            try:
                found = mail_watch.discover(item, now=now, secret=self.secret, scope=scope, zone=self.zone,
                                            lead_s=policy.lead_s, consent=True)
            except (ValueError, TypeError, OverflowError):
                found = mail_watch.Ignore("bad_metadata")
            if type(found) is mail_watch.Ignore:
                rejected += 1
                refused = refused or found.state in _RESERVED
            elif type(found) is mail_watch.Hold:
                review += 1
                holds.append(found)
            elif type(found) is mail_watch.Discovery:
                s = found.signal
                prior = latest.get(s.key)
                if prior is None or s.revision > prior.signal.revision:
                    latest[s.key] = found
                    conflicts.discard(s.key)
                elif s.revision == prior.signal.revision and s.evidence != prior.signal.evidence:
                    conflicts.add(s.key)
            else:
                rejected += 1
                refused = True

        # Corroboration phase: one coherent snapshot of the discovered keys (and of the kinds a held,
        # ambiguous mail states a term for) before anything is scheduled.
        # Held occurrences persisted by earlier check-ins may still be lifted by a record that arrives late.
        claimed, kept = {}, {}
        for hold in holds:
            if hold.state in mail_watch.REVIEWABLE and type(hold.claims) is tuple and len(hold.occurrence_items) == 3:
                for kind in sorted({c[0] for c in hold.claims if type(c) is tuple and c and c[0] in mail_watch.KINDS}):
                    key = ledger.Key(scope, hold.occurrence_items[mail_watch.KINDS.index(kind)], True)
                    claimed.setdefault(key, []).append(hold)
        for h in _held(conn, scope):
            for i, target in enumerate(h.items):
                if h.claimed >> i & 1 and not h.lifted >> i & 1:
                    kept.setdefault(ledger.Key(scope, target, True), []).append(h)
        keys = tuple(sorted(set(latest) | set(claimed) | set(kept), key=lambda k: k.item))
        records = {}
        if keys and snapshot is not None:
            if not permitted():
                return
            records = snapshot(keys)
            if type(records) is not dict or not permitted():
                return
        lifted, upgraded_from = set(), {}

        def take(key, hold, record):
            """Lift one held occurrence for one kind when the record corroborates it (pure, in memory)."""
            _, upgraded = mail_watch.hold_corroboration(hold, record, secret=self.secret, zone=self.zone, now=now)
            if upgraded is None:
                return False
            lifted.add((key.item, hold.revision))
            prior = latest.get(key)
            same_day = (prior is not None and not prior.terms.exact
                        and _day(prior.terms.deadline, self.zone) == _day(upgraded.terms.deadline, self.zone))
            if (prior is None or upgraded.signal.revision > prior.signal.revision
                    or (upgraded.signal.revision == prior.signal.revision and same_day)):
                if prior is not None and same_day and upgraded.signal.revision == prior.signal.revision:
                    upgraded_from[key] = (prior.signal.evidence, prior.signal.deadline)
                latest[key] = upgraded   # record-bound exact terms outrank a same-day, same-revision day-only read
                conflicts.discard(key)
            elif (upgraded.signal.revision == prior.signal.revision and prior.terms.exact
                  and upgraded.signal.evidence != prior.signal.evidence):
                conflicts.add(key)
            return True

        for key, held in sorted(claimed.items(), key=lambda kv: kv[0].item):
            record = records.get(key)
            if record is None or getattr(record, "key", None) != key:
                continue
            for hold in held:
                if take(key, hold, record):
                    review -= 1
        for key, held in sorted(kept.items(), key=lambda kv: kv[0].item):
            record = records.get(key)
            if record is None or getattr(record, "key", None) != key:
                continue
            try:
                kind, day = record.terms.kind, _day(record.terms.deadline, self.zone)
            except (AttributeError, TypeError, ValueError, OverflowError, OSError):
                continue
            for h in held:
                i = h.items.index(key.item)
                # The stored claim is a keyed digest: only the record's own kind and local day can match it.
                if (kind == mail_watch.KINDS[i] and (h.items[i], h.revision) not in lifted
                        and _claim(self.secret, scope, h.items[i], h.revision, day) in h.claims):
                    take(key, mail_watch.Hold(h.items, h.revision, mail_watch.REVIEWABLE[0], h.checked_at,
                                              ((kind, day),)), record)
        keys = tuple(sorted(latest, key=lambda k: k.item))
        notes, stale = {}, set()
        for key in keys:
            found = latest[key]
            record = records.get(key)
            if record is not None:
                reason, upgraded = mail_watch.corroboration(found, record, secret=self.secret, zone=self.zone, now=now)
                if upgraded is not None:
                    if not found.terms.exact:
                        upgraded_from.setdefault(key, (found.signal.evidence, found.signal.deadline))
                    found = upgraded
                elif reason == "superseded":   # the trusted record already moved past this mail
                    notes[key] = shadow_policy.Choice("stale", found.terms.kind, why=("older_generation",))
                    stale.add(key)
            s, t = found.signal, found.terms
            if not t.exact:
                review += 1
            # Each kind has its own lead; a corroborated exact deadline moves the next check.
            next_check = min(max(s.checked_at, s.deadline - policy.lead_for(t.kind)), s.deadline - 1)
            latest[key] = replace(found, signal=replace(s, next_check=next_check))

        if conn.in_transaction:
            raise RuntimeError("practice requires its own transaction")
        conn.execute("BEGIN IMMEDIATE")
        try:
            if watch_health.revoked(conn, scope):
                return
            # A held occurrence vetoes every kind at its revision (this batch and every persisted,
            # newer hold), except a kind whose exact record already lifted it at that revision.
            stored = _held(conn, scope)
            lifted.update((h.items[i], h.revision) for h in stored for i in range(3) if h.lifted >> i & 1)
            veto = {}
            for hold in holds:
                rev = hold.revision if type(hold.revision) is int and hold.revision > 0 else 2**63
                for target in hold.occurrence_items:
                    if (target, rev) not in lifted:
                        veto[target] = max(veto.get(target, -1), rev)
            for h in stored:
                for target in h.items:
                    if (target, h.revision) not in lifted:
                        veto[target] = max(veto.get(target, -1), h.revision)
            existing, blocked = set(), set()
            if ledger._exists(conn):
                for key, found in latest.items():
                    row = conn.execute("""SELECT revision,evidence,checked_at,next_check,deadline FROM responsibilities
                        WHERE scope=? AND item=? AND shadow=1 AND status='watching'""",
                        (scope, key.item)).fetchone()
                    if not row:
                        continue
                    existing.add(key)
                    if row[0] > found.signal.revision:
                        conflicts.discard(key)      # already superseded on disk
                        notes[key] = shadow_policy.Choice("stale", found.terms.kind, why=("older_generation",))
                    elif (row[0] == found.signal.revision and row[1] != found.signal.evidence
                          and found.terms.exact):
                        if (upgraded_from.get(key) == (row[1], row[4]) and found.signal.revision > veto.get(key.item, -1)
                                and _upgrade(conn, ledger.Signal(key, *row), found.signal, stamp)):
                            continue    # the same day-only generation, now corroborated by an exact record
                        # Same generation, different exact terms. Keep the watched terms and keep
                        # this key silent for this check-in. A day-only replay never overrides.
                        blocked.add(key)
            health = watch_health.record(conn, scope, now=stamp, status="lost" if refused or conflicts else "ok",
                                         verified_at=None if refused or conflicts else verified)
            refused = refused or bool(conflicts)
            if not refused and health.status != "ok":
                return
            admitted = 0
            for key, found in latest.items():
                s = found.signal
                if (key in conflicts or key in blocked or key in stale
                        or s.revision <= veto.get(key.item, -1)):
                    continue
                if s.deadline <= stamp:
                    ledger.expire_revision(conn, key, revision=s.revision, deadline=s.deadline, now=stamp)
                elif not refused or key in existing:
                    admitted += ledger.observe(conn, s, now=stamp)
            ledger.purge(conn, scope, shadow=True, now=stamp)
            self._keep(conn, scope, holds, lifted, latest, veto, stamp)
            if refused:
                if not permitted():
                    return
                conn.commit()
                self.health = health
                return
            due = ledger.due(conn, scope, shadow=True, now=stamp)
            observed = {k: f.terms for k, f in latest.items() if f.signal == _current(due, k)}

            # Receipt gates: deferral, one surface per generation, one reconsideration after later.
            pending, gated = [], {}
            for s in due:
                if s.key in blocked:
                    gated[s.key] = shadow_policy.Choice("disagreement", why=("terms_conflict",))
                elif veto.get(s.key.item, -1) >= s.revision:
                    gated[s.key] = shadow_policy.Choice("review_only")
                elif not _ready(conn, s, stamp):
                    gated[s.key] = shadow_policy.Choice("deferred", notify_at=_until(conn, s))
                else:
                    labels = _receipts(conn, s)
                    if not labels:
                        pending.append((s, False))
                    elif set(labels) != {"later"}:
                        gated[s.key] = shadow_policy.Choice("duplicate")
                    elif len(labels) > self.reconsider:
                        gated[s.key] = shadow_policy.Choice("reconsidered")
                    else:
                        pending.append((s, True))

            # Decision phase: one coherent snapshot, then pure assessment.
            asked = tuple(s.key for s, _ in pending)
            initial = {}
            if asked and snapshot is not None:
                if not permitted():
                    return
                initial = snapshot(asked)
                if type(initial) is not dict:
                    return
            tentative = []
            for s, again in pending:
                proof = initial.get(s.key)
                if s.key not in observed and proof is not None:
                    seen = _recovered(s, proof, check)
                    if seen is not None and not seen.exact:
                        # A record that arrives after the day-only mail, at the same revision.
                        late = self._late(conn, s, seen, proof, now, stamp)
                        if late is not None:
                            s, seen = late.signal, late.terms
                            if s.next_check > stamp:
                                gated[s.key] = shadow_policy.Choice(
                                    "early", seen.kind, seen.value_minor, notify_at=datetime.fromtimestamp(s.next_check, timezone.utc),
                                    why=("exact_terms", "corroborated"))
                                continue
                    if seen is not None:
                        observed[s.key] = seen
                choice = shadow_policy.assess(s, proof, policy, now, check=check, observed=observed.get(s.key))
                tentative.append((s, again, proof, choice))

            # Release phase: refetch the candidates, read the release clock, recheck everything.
            release = tuple(s.key for s, _, _, c in tentative if c.reason in ("preview", "handled"))
            if not permitted():
                return
            refreshed = {}
            if release:
                refreshed = snapshot(release)
                if type(refreshed) is not dict:
                    return
            at = (self.clock or (lambda: now))()
            if (not isinstance(at, datetime) or at.utcoffset() is None
                    or schedule.to_utc(at) < schedule.to_utc(now) or not permitted()):
                return
            for s, again, proof, choice in tentative:
                if s.key in release:
                    fresh = refreshed.get(s.key)
                    choice = shadow_policy.assess(s, fresh, policy, at, check=check, observed=observed.get(s.key))
                    if choice.reason in ("handled", "preview") and fresh.checked_at < proof.checked_at:
                        choice = shadow_policy.Choice("stale", choice.kind)
                    elif choice.reason == "handled":
                        if not ledger.finish(conn, s.key, revision=s.revision, reason="handled"):
                            return
                    elif choice.reason == "preview":
                        choice = self._release(conn, s, proof, fresh, choice, at, again)
                gated[s.key] = choice
            decisions = tuple(gated[s.key] for s in due)
            waiting = tuple(_waiting(conn, scope, stamp, notes, latest, records, policy, now, check, veto,
                                    {s.key for s in due}))
            if not permitted() or self.policy is not policy or self.snapshot is not snapshot:
                return
            conn.commit()
            self.health = health
            self.result = Counts(admitted, len(due), rejected, review, decisions,
                                 tuple(s.key for s in due), waiting)
        finally:
            if conn.in_transaction:
                conn.rollback()

    def _late(self, conn, s, seen, proof, now, stamp):
        """Upgrade a due day-only watch in place when an exact record now corroborates it (same revision)."""
        _, up = mail_watch.corroboration(mail_watch.Discovery(s, seen), proof, secret=self.secret, zone=self.zone, now=now)
        if up is None:
            return None
        u = up.signal
        u = replace(u, next_check=min(max(u.checked_at, u.deadline - self.policy.lead_for(up.terms.kind)), u.deadline - 1))
        return replace(up, signal=u) if _upgrade(conn, s, u, stamp) else None

    def _keep(self, conn, scope, holds, lifted, latest, veto, stamp):
        """Persist this batch's holds, record confirmed lifts, drop finished holds, kill fenced previews."""
        from . import watch_health
        table = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='practice_holds'").fetchone()
        valid = [h for h in holds if type(h.revision) is int and 0 < h.revision < 2**63 and type(h.checked_at) is int
                 and type(h.occurrence_items) is tuple and len(h.occurrence_items) == 3]
        if not table and not valid:
            return
        conn.execute(ledger._TABLE)
        conn.execute(watch_health._TABLE)
        conn.execute(_HOLDS)
        for ddl in _HOLD_FENCES:
            conn.execute(ddl)

        def row(item):
            return conn.execute("""SELECT status,revision,evidence FROM responsibilities
                WHERE scope=? AND item=? AND shadow=1""", (scope, item)).fetchone() or (None, None, None)

        def confirmed(items, revision):
            # A lift counts once the exact watch it allowed is on disk at that revision.
            bits = 0
            for i, target in enumerate(items):
                key = ledger.Key(scope, target, True)
                st = row(target)
                if ((target, revision) in lifted and key in latest and st[0] == "watching"
                        and st[1] == revision and st[2] == latest[key].signal.evidence):
                    bits |= 1 << i
            return bits

        for hold in valid:
            items, rev = hold.occurrence_items, hold.revision
            if any(row(t)[0] == "forgotten" for t in items):
                continue    # a forgotten occurrence keeps only its tombstone
            claims, claimed, until = set(), 0, 0
            if hold.state in mail_watch.REVIEWABLE and type(hold.claims) is tuple:
                for c in hold.claims:
                    if type(c) is tuple and len(c) == 2 and c[0] in mail_watch.KINDS and type(c[1]) is date:
                        i = mail_watch.KINDS.index(c[0])
                        claimed |= 1 << i
                        claims.add(_claim(self.secret, scope, items[i], rev, c[1]))
                        until = max(until, int(datetime.combine(c[1] + timedelta(days=1), time(0),
                                                                tzinfo=self.zone).timestamp()))
            expires = max(stamp + _KEEP_S, until)
            old = conn.execute("""SELECT revision,expires,claimed,lifted,claims FROM practice_holds
                WHERE scope=? AND item0=?""", (scope, items[0])).fetchone()
            if old is not None and old[0] > rev:
                continue
            if old is not None and old[0] == rev:
                claims |= set(old[4].split())
                claimed, expires = claimed | old[2], max(expires, old[1])
            conn.execute("INSERT OR REPLACE INTO practice_holds VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (scope, *items, rev, hold.checked_at, expires, claimed,
                          confirmed(items, rev) | (old[3] if old is not None and old[0] == rev else 0),
                          " ".join(sorted(claims))))
        for h in _held(conn, scope):
            states = [row(t) for t in h.items]
            bits = h.lifted | confirmed(h.items, h.revision)
            fencing = any(st[0] == "watching" and st[1] <= h.revision and not bits >> i & 1
                          for i, st in enumerate(states))
            done = all(st[0] is not None and (st[0] != "watching" or st[1] > h.revision) for st in states)
            if done or (h.expires <= stamp and not fencing) or any(st[0] == "forgotten" for st in states):
                conn.execute("DELETE FROM practice_holds WHERE scope=? AND item0=?", (scope, h.items[0]))
            elif bits != h.lifted:
                conn.execute("UPDATE practice_holds SET lifted=? WHERE scope=? AND item0=? AND revision=?",
                             (bits, scope, h.items[0], h.revision))
        # A receipt for a fenced (held-over) generation is dead: its preview row goes, so it is refused.
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='practice_previews'").fetchone():
            for target, rev in sorted(veto.items()):
                st = row(target)
                if st[0] == "watching" and st[1] <= rev:
                    conn.execute("DELETE FROM practice_previews WHERE scope=? AND item=?", (scope, target))

    def _release(self, conn, s, proof, fresh, choice, at, again):
        if fresh != proof:
            return shadow_policy.Choice("changed", choice.kind)
        why = choice.why + (("reconsider",) if again else ())
        notify = self._quiet_until(at)
        if notify is not None:
            return replace(choice, reason="quiet", notify_at=notify, decide_by=None, why=why)
        local_date = at.astimezone(self.zone).date()
        block = self._hold_budget(conn, at, local_date.isoformat())
        if block:
            nxt = datetime.combine(local_date + timedelta(days=1), self.quiet[1], tzinfo=self.zone)
            return replace(choice, reason=block, notify_at=nxt if block == "budget" else None,
                           decide_by=None, why=why)
        conn.execute(_PREVIEWS)
        # A preview row of an older generation is dead: its receipt no longer matches the watch.
        conn.execute("DELETE FROM practice_previews WHERE scope=? AND item=?", (s.key.scope, s.key.item))
        conn.execute("INSERT INTO practice_previews VALUES(?,?,?,?)",
                     (s.key.scope, s.key.item, caps._iso(at), local_date.isoformat()))
        expires = min(choice.decide_by, datetime.fromtimestamp(s.deadline, timezone.utc))
        token = watch_feedback.issue(conn, s, at, expires, caps._iso(at), local_date.isoformat())
        return replace(choice, why=why + ("quiet_ok", "budget_ok"), receipt=token)


def _current(due, key):
    return next((s for s in due if s.key == key), None)


def _day(epoch, zone):
    return datetime.fromtimestamp(epoch, zone).date()


def _claim(secret, scope, item, revision, day):
    """Keyed digest of one claimed (kind item, revision, local day); the date itself is never stored."""
    return mail_watch._ref(secret, f"{scope}|held|{item}|{revision}|{day.isoformat()}")


def _held(conn, scope):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='practice_holds'").fetchone():
        return []
    return [_Held((r[0], r[1], r[2]), *r[3:8], tuple(r[8].split())) for r in conn.execute(
        """SELECT item0,item1,item2,revision,checked_at,expires,claimed,lifted,claims FROM practice_holds
        WHERE scope=? ORDER BY item0""", (scope,))]


def _upgrade(conn, old, new, now):
    """Same-revision, in-place upgrade of a day-only watch to the corroborated exact instant of its day.

    The caller has proven ``old.evidence`` is the day-only digest and ``new`` the record-bound exact
    terms; this only rewrites that exact row, never a different, newer or terminal one.
    """
    if not (new.key == old.key and new.revision == old.revision and old.deadline <= new.deadline
            and old.checked_at <= new.checked_at <= now and new.checked_at <= new.next_check < new.deadline
            and now < new.deadline and new.evidence != old.evidence):
        return False
    return conn.execute("""UPDATE responsibilities SET evidence=?,checked_at=?,next_check=?,deadline=?
        WHERE scope=? AND item=? AND shadow=1 AND status='watching' AND revision=? AND evidence=?
        AND checked_at=? AND deadline=?""", (new.evidence, new.checked_at, new.next_check, new.deadline,
        old.key.scope, old.key.item, old.revision, old.evidence, old.checked_at, old.deadline)).rowcount == 1


def _recovered(s, proof, check):
    """The day-only terms a watch was discovered from, or None.

    Only the opaque evidence digest is stored, so a later check-in without the mail can explain a
    day-only watch only by re-deriving its terms from the record's kind (and price, if any) and the
    stored deadline, and accepting them only when they hash back to the stored evidence.
    """
    kind = getattr(getattr(proof, "terms", None), "kind", None)
    if kind not in mail_watch.KINDS:
        return None
    for value in dict.fromkeys((None, getattr(proof.terms, "value_minor", None))):
        terms = mail_watch.Terms(kind, s.deadline, False, value)
        try:
            if check(terms) == s.evidence:
                return terms
        except (ValueError, TypeError):
            continue
    return None


def _receipts(conn, s):
    if not watch_feedback._exists(conn):
        return []
    return [r[0] for r in conn.execute("""SELECT label FROM practice_replies
        WHERE scope=? AND item=? AND revision=?""", (s.key.scope, s.key.item, s.revision))]


# A `later` answers one generation: it defers that revision, or a re-issued revision whose terms
# (evidence) are identical. A correction that changes the terms is surfaced on its own.
_LATER = """FROM practice_replies WHERE scope=? AND item=? AND label='later' AND evidence=? AND revision<=?"""


def _ready(conn, s, now):
    if not watch_feedback._exists(conn):
        return True
    return not conn.execute("SELECT 1 " + _LATER + " AND until_at>? LIMIT 1",
                            (s.key.scope, s.key.item, s.evidence, s.revision, now)).fetchone()


def _until(conn, s):
    row = conn.execute("SELECT max(until_at) " + _LATER, (s.key.scope, s.key.item, s.evidence, s.revision)).fetchone()
    return datetime.fromtimestamp(row[0], timezone.utc) if row and row[0] else None


def _waiting(conn, scope, stamp, notes, latest, records, policy, now, check, veto, decided):
    """Per-key reasons for watches that are not due yet. Read-only; opaque keys and tokens only."""
    if not ledger._exists(conn):
        return
    rows = conn.execute("""SELECT item,revision,evidence,checked_at,next_check,deadline FROM responsibilities
        WHERE scope=? AND shadow=1 AND status='watching' AND next_check>? AND deadline>?
        ORDER BY deadline,next_check,item""", (scope, stamp, stamp))
    for row in rows.fetchall():
        s = ledger.Signal(ledger.Key(scope, row[0], True), *row[1:])
        if s.key in decided:
            continue    # upgraded in place this check-in and already explained among the decisions
        if s.key in notes:
            yield s.key, notes[s.key]
        elif veto.get(s.key.item, -1) >= s.revision:
            yield s.key, shadow_policy.Choice("review_only")
        elif not _ready(conn, s, stamp):
            yield s.key, shadow_policy.Choice("deferred", notify_at=_until(conn, s))
        elif s.key in latest and latest[s.key].signal == s:
            # Discovered this check-in: explain it against the corroboration snapshot (pure).
            yield s.key, shadow_policy.assess(s, records.get(s.key), policy, now, check=check,
                                              observed=latest[s.key].terms)
        else:
            yield s.key, shadow_policy.Choice("early", notify_at=datetime.fromtimestamp(s.next_check, timezone.utc))


def respond(conn, receipt: str, label: str, *, scope: str, now: int, until: int | None = None) -> bool:
    """Reply to one practice receipt (``watch_feedback.apply``); ``dismiss``/``correction`` close as dismissed."""
    return watch_feedback.apply(conn, receipt, _LABELS.get(label, label), scope=scope, now=now, until=until)
