"""Optional private, fictional shadow judgment. Only trusted harnesses supply inputs.

No paths, classification, grant generations or event labels come from a model.
The caller owns the idle tuple-row private connection, never the tick store.
"""
from collections import Counter, defaultdict
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Callable
import sqlite3
import hashlib
import json

from . import controls, judge_tick, paths, personal, prompt, schedule, store, watch_controls, watch_feedback
from .preview_evidence import Selection


def _require(ok):
    if not ok:
        raise ValueError("practice unavailable")


def _version(db):
    # Same connection writes (even rolled back) + other connections' commits.
    # Deliberately invalidate outstanding work on ANY private change, including deletion.
    _require(db.row_factory is None)
    return db.total_changes, db.execute("PRAGMA data_version").fetchone()[0]


def _gate(data, at):
    # Exact document, including no configured sources, not just a firewall label.
    path, exists = watch_controls._checked(data)
    _require(exists)
    # An independent host grant works without a watch enrollment, but never
    # overrides an explicit stop. Do not use a possibly stale tick transaction.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as reader:
        consent = watch_controls._state(reader)
    _require(consent[0] in ("off", "on"))
    eff = controls.effective(data, at)
    _require(eff.source_state in ("absent", "ok") and eff.hours_open and controls.floor_open(eff, at)
             and not eff.dnd_active and not controls._held(data, at) and controls._last_stop(data) is None
             and paths.load_config(data)["mode"] == "shadow")
    return (eff.source_state, eff.digest, eff.revision), consent


@dataclass(frozen=True, repr=False)
class PreviewJudgment:
    """lookup(record) -> authorized current personal item or None; grant() -> generation or None."""
    db: sqlite3.Connection
    profile: str
    fixture: object
    lookup: Callable[[dict], dict | None]
    grant: Callable[[], str | None]
    # Opt-in only (R9): after a prepared shadow contact, give the visible, unheld, unpicked ordinary rows it
    # displaced one wake at the next eligible cadence check instead of the max_silence timer. Default off.
    reconsider_displaced: bool = False
    # Opt-in only (PLAN-R3 T2, replaces the cycle 11 appended section): judge with the complete rules of the trusted
    # Controls effective level (``prompt.rules_text(level=...)``). Prompt and schema variant only: no gate, cadence,
    # cap, hold or validator changes. Default off.
    level_rules: bool = field(default=False, kw_only=True)

    def start(self, conn, data, settings, slot, clock):
        _require(type(self.reconsider_displaced) is bool and type(self.level_rules) is bool)
        return _Round(self, conn, data, settings, slot, clock)


MAX_DISPLACED = 3  # rows one displacement may name; a reconsidered frame may only re-arm a strict subset
# ...except once per chain: a coincident frame whose contact is a newly competing genuine deadline may carry the
# still waiting rows to the next eligible check (tagged "carried"; a carried chain can never carry again).


class _Round:
    def __init__(self, host, conn, data, settings, slot, clock):
        self.host, self.conn, self.data = host, conn, data
        self.settings, self.slot, self.clock = settings, slot, clock
        # Plain host callbacks retain their existing contract. A Selection
        # carries extra authority only when both callbacks belong to it.
        owner = getattr(host.lookup, "__self__", None)
        grant_owner = getattr(host.grant, "__self__", None)
        self.selection = None
        if isinstance(owner, Selection) or isinstance(grant_owner, Selection):
            _require(isinstance(owner, Selection) and owner is grant_owner
                     and host.lookup == owner.lookup and host.grant == owner.grant)
            self.selection = owner
        self.generation = host.grant()
        _require(type(self.generation) is str and self.generation and host.db is not conn)
        _, self.consent = _gate(data, clock())
        self.retry_ref = None
        self.snapshot = None
        self.retained = None
        self.displaced = None  # refs whose displacement hint woke (or coincided with) this frame, else None
        self.carried = False   # True when that hint was already the chain's one coincident-deadline carry
        self.silenced = set()  # refs the previous judgment deliberately left silent
        self.version = _version(host.db)
        self.check()

    def check(self):
        _require(self.host.grant() == self.generation)
        at = self.clock()
        s = self.settings
        _require(_gate(self.data, at) == ((s.source_state, s.digest, s.revision), self.consent))
        band = schedule.band_at(at)
        slot = schedule.slot_at(at, s.interval(band.name)) if band else None
        if slot is None:
            raise ValueError("practice unavailable")
        _require(slot.key == self.slot and not self.host.db.in_transaction
                 and _version(self.host.db) == self.version)
        self.current = slot
        return at

    def _marker(self, row, start):
        # A wake hint only: no text, advice, personal context or reusable grant.
        identity = [self.host.profile, self.consent, row["candidate_id"], row["ref"], start.timestamp()]
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def _resume(self, ref):
        # The first cadence start at or after the verified end of the single
        # explicit calendar block whose context alone defers this item, else
        # None. One hint per deferral; the retry tick re-verifies everything.
        from datetime import datetime, timezone
        from . import preview_evidence
        from .preview_labels import Labeler
        owner = self.selection
        labels = getattr(self.host.lookup, "__self__", None)
        if owner is None and type(labels) is Labeler and self.host.lookup == labels.lookup:
            owner = labels
        item = self.snapshot[0].get(ref)
        if owner is None or item is None:
            return None
        s = owner._snapshot
        seen = owner._now if owner is self.selection else int(owner.now.timestamp())
        active = [b for b in getattr(s, "blocks", ()) if b.start <= seen < b.until]
        now = int(self.check().timestamp())
        db, profile = self.host.db, self.host.profile
        if (preview_evidence._context(s, seen) != item["contexts"] or len(active) != 1
                or personal.hold_kind(db, profile, now, item) != "explicit"
                or personal.decide(db, profile, now, dict(item, contexts=[]))["timing"] != "normal"):
            return None
        return self._first_start(datetime.fromtimestamp(active[0].until, timezone.utc))

    def _cooled(self, ref):
        # The first cadence start at or after the end of the 24h cooling pause
        # that alone defers this item, else None. Same single hint; the retry
        # tick re-verifies everything. Never earlier than the next cadence.
        from datetime import datetime, timezone
        item = self.snapshot[0].get(ref)
        if item is None:
            return None
        db, profile = self.host.db, self.host.profile
        now = int(self.check().timestamp())
        if personal.hold_kind(db, profile, now, item) != "cooling":
            return None
        ends = [r["votes"][-1][0] + personal._DAY for r in personal._load(db, profile)["rows"]
                if personal._matches(r, item) and personal._cooling(r, now)]
        if not ends or personal.decide(db, profile, max(ends), item)["timing"] != "normal":
            return None
        return self._first_start(datetime.fromtimestamp(max(ends), timezone.utc))

    def _first_start(self, end):
        at = end
        for _ in range(112):  # bounded scan: a block or cooling lasts at most one day
            band = schedule.band_at(at)
            if band is None:
                at += timedelta(minutes=30)
                continue
            step = self.settings.interval(band.name)
            slot = schedule.slot_at(at, step)
            if slot.start >= end:
                return slot.start
            at = slot.start + timedelta(minutes=step)
        return None

    def consume_retry(self):
        self.retry_ref = None

    def rules_level(self):
        """-> the trusted effective Controls template level for the prompt, or None (base rules: off, or any doubt).
        Read twice: the tick's settings and a fresh read now must agree (digest, revision, level), so an expired or
        switched level never carries over; absent, invalid, quiet, current, custom and off levels get base rules."""
        if self.host.level_rules is not True:
            return None
        try:
            at = self.check()
            s, eff = self.settings, controls.effective(self.data, at)
            if (eff.source_state != "ok" or eff.fail_closed or eff.off_now or not eff.hours_open
                    or (eff.source_state, eff.digest, eff.revision, eff.level, eff.max_on)
                    != (s.source_state, s.digest, s.revision, s.level, s.max_on)
                    or eff.max_on != (eff.level == "max")):
                return None
            return prompt.rules_level(eff.level)
        except Exception:  # any doubt: the original prompt
            return None

    def reconsider(self, previous, records):
        self.retry_ref = None
        self.retained = None
        marker = (previous or {}).get("preview_retry")
        if not marker:
            return None
        self.check()
        rows = [row for row in records if row.get("source") == "session_scan" and row.get("candidate_id")]
        for row in rows:
            if self._marker(row, self.current.start) == marker:
                self.retry_ref = row["ref"]
                return self.current.start
        # Not due yet: retain the same opaque hint only while it still names a later
        # cadence start of a current row (bounded like _resume). A passed or missed
        # target, a resolved row or a changed consent expires it here.
        at = self.current.start
        for _ in range(112):
            band = schedule.band_at(at)
            if band is None:
                at += timedelta(minutes=30)
                continue
            step = self.settings.interval(band.name)
            slot = schedule.slot_at(at, step)
            if slot.start > self.current.start and any(self._marker(row, slot.start) == marker for row in rows):
                self.retained = marker
                return None
            at = slot.start + timedelta(minutes=step)
        return None

    # -- R9 opt-in: bounded reconsideration of displaced ordinary work -------------------------------------
    # Opaque wake-state hints only (hashes): no text, advice or reusable grant. Bound to the profile, consent,
    # generation, candidate row, stored due and (for displacement) one exact cadence start, so a changed
    # generation or consent, a resolved or moved row, a missed check or a restart into another grant expires it.

    def _tag(self, kind, row, start=None):
        identity = [kind, self.host.profile, self.consent, self.generation, row["candidate_id"], row["ref"],
                    row.get("due"), None if start is None else start.timestamp()]
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def _eligible(self, row):
        # The same trusted join and personal timing as assess(): unresolved or held rows never wake.
        if self.selection is not None:
            item = self.selection.resolve(dict(row)).item
        else:
            item = deepcopy(self.host.lookup(dict(row)))
        if item is None:
            return False
        return personal.decide(self.host.db, self.host.profile, int(self.check().timestamp()), item)["timing"] == "normal"

    def displaced_due(self, previous, records):
        """-> refs of current rows whose displacement hint names this exact cadence start and that still
        resolve to normal timing. The caller drops cooldown/handling holds and decides the wake."""
        self.displaced, self.silenced, self.carried = None, set(), False
        if not self.host.reconsider_displaced:
            return []
        previous = previous or {}
        counts = Counter(r.get("ref") for r in records)
        rows = [r for r in records if r.get("source") == "session_scan" and r.get("candidate_id")
                and counts[r["ref"]] == 1]
        quiet = previous.get("preview_silenced") or []
        marks = previous.get("preview_displaced") or []
        _require(type(quiet) is list and type(marks) is list and len(marks) <= MAX_DISPLACED)
        self.silenced = {r["ref"] for r in rows if self._tag("silent", r) in quiet}
        if not marks:
            return []
        self.check()
        hit = [r for r in rows if self._tag("displaced", r, self.current.start) in marks]
        carried = [r for r in rows if self._tag("carried", r, self.current.start) in marks]
        if not hit and not carried:
            return []  # passed, missed or orphaned target: inert, never carried forward
        self.carried = bool(carried)
        hit += [r for r in carried if r not in hit]
        self.displaced = {r["ref"] for r in hit}
        return [r["ref"] for r in hit if r["ref"] not in self.silenced and self._eligible(r)]

    def displaced_state(self, judgment, view, state):
        """After a prepared shadow contact: ``state`` plus one hint for the displaced rows at the next eligible
        cadence start, else None. Never after silence; a reconsidered frame re-arms only a strict subset."""
        if not self.host.reconsider_displaced:
            return None
        try:
            if self.assess() != self.snapshot:
                return None
            items, advice, _, _ = self.snapshot
            cited = {judgment.item_ref, *(getattr(judgment, "related_refs", None) or ())}
            pool = [ref for ref in view.refs if ref in self.rows and ref in items and ref not in cited
                    and advice[ref]["timing"] == "normal" and ref not in self.focus_holds
                    and ref not in self.silenced and ref != self.retry_ref]
            kind = "carried" if self.carried else "displaced"
            if self.displaced is not None:
                pool = [ref for ref in pool if ref in self.displaced]
                if len(pool) >= len(self.displaced):
                    if self.carried or not self._competing(judgment.item_ref, items):
                        return None
                    kind = "carried"  # the chain's single extra carry; never again for these rows
            pool = pool[:MAX_DISPLACED]
            if not pool:
                return None
            start = self._first_start(self.current.start + timedelta(minutes=self.settings.interval(self.band)))
            if start is None:
                return None
            return dict(state, preview_displaced=[self._tag(kind, self.rows[ref], start) for ref in pool])
        except Exception:  # any doubt: no hint, the ordinary gate stands
            return None

    def _competing(self, ref, items):
        # A newly competing genuine deadline: new or changed since the last judgment, independently joined
        # (self.deadlines & items: a lookup deadline with normal timing), visible, unheld, with a stored date, and
        # not itself a waiting, silenced or retried row.
        row = self.rows.get(ref)
        return (row is not None and ref in self.changed and ref in self.deadlines and ref in items
                and row.get("due") is not None and ref not in self.focus_holds
                and ref not in self.displaced and ref not in self.silenced and ref != self.retry_ref)

    def silenced_state(self, view, state):
        """After a deliberate model silence: ``state`` plus opaque tags of the rows it left silent, so the next
        judgment never treats them as displaced. Else None."""
        if not self.host.reconsider_displaced:
            return None
        try:
            self.check()
            refs = [ref for ref in view.refs if ref in self.rows]
            return dict(state, preview_silenced=[self._tag("silent", self.rows[r]) for r in refs]) if refs else None
        except Exception:
            return None

    def _owned(self):
        if self.selection is None:
            return True
        profile = self.host.profile
        return (type(profile) is str and profile == self.selection.profile and all(
            self.conn.execute("""SELECT 1 FROM candidates WHERE id=? AND item_ref=?
                AND source='session_scan' AND source_profile=?""",
                (row["candidate_id"], row["ref"], profile)).fetchone() is not None
            for row in self.scans))

    def assess(self):
        # Resolve only already-visible, unheld native candidates. A lookup is a
        # trusted local join, not a classifier inferred from untrusted prose.
        host = self.host
        _require(self._owned())
        items = {}
        neutral = {}
        for ref, row in self.rows.items():
            self.check()
            if self.selection is not None:
                result = self.selection.resolve(dict(row))
                item = result.item
                if item is None:
                    neutral[ref] = result.deadline
            else:
                item = deepcopy(host.lookup(dict(row)))
                if item is None and ref == self.retry_ref:
                    from .preview_labels import Labeler, cue
                    labels = getattr(host.lookup, "__self__", None)
                    if type(labels) is Labeler and host.lookup == labels.lookup:
                        _require(labels.db is host.db and labels.profile == host.profile)
                        _require(all(self.conn.execute("""SELECT 1 FROM candidates WHERE id=? AND item_ref=?
                            AND source='session_scan' AND source_profile=?""",
                            (scan["candidate_id"], scan["ref"], host.profile)).fetchone()
                                     for scan in self.scans))
                        previous = self.current.start - timedelta(minutes=self.settings.interval(self.band))
                        if labels.expired(row, self.check(), int(previous.timestamp())):
                            neutral[ref] = row["due"] is not None or cue(row["text"], labels.now)
            if item is not None:
                items[ref] = item
        at = self.check()
        current, _ = judge_tick.candidate_records(self.conn, at, band=self.band)
        by_id = {r["candidate_id"]: r for r in current}
        metadata = {}
        for ref, row in self.rows.items():
            fresh = by_id.get(row["candidate_id"])
            _require(fresh and all(row.get(k) == v for k, v in fresh.items()))
            meta = self.conn.execute("""SELECT confidence,expires_at,not_before,trigger FROM candidates c
                WHERE id=? AND NOT EXISTS (SELECT 1 FROM dream_queue WHERE candidate_id=c.id)""",
                                     (row["candidate_id"],)).fetchone()
            if meta is not None:
                metadata[ref] = tuple(meta)
        advice = {}
        for ref, item in items.items():
            at = self.check()
            now = int(at.timestamp())
            advice[ref] = personal.decide(host.db, host.profile, now, item)
            if advice[ref]["timing"] == "normal":
                continue
            # Scan fetched_at is the stable creation instant. Age at slot
            # start, in elapsed seconds, not wall time during generation.
            MAX_HOLD_S = 72 * 3600
            created = store.parse_iso(self.rows[ref]["fetched_at"])
            age = (schedule.to_utc(self.current.start) - schedule.to_utc(created)).total_seconds()
            if age >= MAX_HOLD_S and personal.hold_kind(host.db, host.profile, now, item) == "inferred":
                advice[ref] = dict(advice[ref], timing="normal")
        self.check()
        _require(self._owned())
        return items, advice, metadata, neutral

    def order(self, view, records, changed, held, band, rebuild):
        self.band = band
        self.changed = frozenset(changed or ())
        self.scans = [row for row in records if row.get("source") == "session_scan"]
        if not self._owned():
            self.retry_block = "practice_changed"
            return view
        counts = Counter(r["ref"] for r in records)
        self.rows = {ref: r for ref, r in view.refs.items()
                     if r.get("source") == "session_scan" and r.get("candidate_id") and counts[ref] == 1
                     and ref not in held and (r["lane"] not in schedule.WEEKDAY_LANES or schedule.weekday_lane_ok(band))}
        snapshot = self.assess()
        if self.snapshot is not None and self.focus_holds:
            # A second request must not launder an earlier hold through a
            # missing/changed lookup. Recollection can remove expired rows.
            for before, after in zip(self.snapshot, snapshot):
                _require(all(before.get(ref) == after.get(ref) for ref in self.rows if ref in before))
        self.snapshot = snapshot
        items, advice, metadata, neutral = self.snapshot
        if self.retry_ref is not None and self.retry_ref not in items and self.retry_ref not in neutral:
            # Lost history is not neutral authority: stay silent with a reason.
            # The hint is consumed, never rolled; the ordinary gate resumes.
            self.focus_holds = {}  # No deadline refocus when retry evidence is absent.
            self.deadlines = set()
            self.retry_block = "retry_unverified"
            return view
        # A retry hint is not an exclusive claim on a current deadline. Only
        # independently joined, visible, unheld items can take precedence.
        self.deadlines = {ref for ref, item in items.items()
                          if item["deadline"] and advice[ref]["timing"] == "normal"}
        self.deadlines.update(ref for ref, deadline in neutral.items() if deadline is True)
        blocked = {ref: "held" for ref, a in advice.items() if a["timing"] != "normal"}
        self.retry_block = (advice[self.retry_ref]["timing"]
                            if self.retry_ref in blocked and not self.deadlines else None)
        self.focus_holds = blocked if self.deadlines else {}
        if self.focus_holds:
            # Render only the generic code hold. Keep the original assessment
            # (including blocked rows) for both last-moment checks.
            focused = rebuild({**held, **self.focus_holds})
            _require(focused.refs == view.refs)
            view = focused
        hinted = {ref for refs in view.pattern_refs.values() for ref in refs}
        groups = defaultdict(list)
        refs = list(view.refs)
        for i, ref in enumerate(refs):
            if ref not in items or ref in hinted:
                continue
            row = self.rows[ref]
            if ref in metadata:
                key = (metadata[ref], ref in changed, items[ref]["deadline"], items[ref]["routine"],
                       *(row.get(k) for k in ("lane", "kind", "due", "fetched_at", "local_only", "deferrals")))
                groups[key].append(i)
        ordered = refs.copy()
        for indices in groups.values():
            ranked = sorted((refs[i] for i in indices), key=lambda ref: -advice[ref]["rank"])
            for i, ref in zip(indices, ranked):
                ordered[i] = ref
        # Bounded deadline priority: permute only the slots of visible, unheld,
        # unhinted deadlines with a stored date, never another row's position.
        skip = hinted | set(held) | set(self.focus_holds)
        slots = [i for i, ref in enumerate(ordered) if ref in self.deadlines and ref not in skip
                 and self.rows[ref].get("due") is not None]
        addressed = {ordered[i]: self._addressed(ordered[i], records) for i in slots}
        if len(set(addressed.values())) == 2:
            first = [ordered[i] for i in slots if not addressed[ordered[i]]]
            for i, ref in zip(slots, first + [ordered[i] for i in slots if addressed[ordered[i]]]):
                ordered[i] = ref
        _require(self.assess() == self.snapshot)
        if ordered == refs:
            return view
        # prompt.build allocates its budget first, then sorts rendered rows by
        # ref. Permute only that exact suffix, never metadata, hint or policy text.
        rendered = {r: prompt.render_record(view.refs[r], view.annotations[r], r in changed) for r in refs}
        head, sep, tail = view.messages[-1]["content"].rpartition("\n".join(rendered.values()))
        _require(sep and tail == "\nReply with the JSON object only.")
        content = head + "\n".join(rendered[r] for r in ordered) + tail
        messages = [*view.messages[:-1], dict(view.messages[-1], content=content)]
        return replace(view, messages=messages, refs={r: view.refs[r] for r in ordered},
                       request_hash=prompt._sha(json.dumps(messages, sort_keys=True)))

    def _addressed(self, ref, records):
        # Read-only shadow evidence for this exact candidate and date: a prior
        # prepared shadow offer naming it as the primary ref, recorded with the
        # same due. A moved date, a related-only citation, another scope or a
        # live row is not evidence. Newly escalated urgency is never demoted.
        from . import cooldown
        row = self.rows[ref]
        states = self.conn.execute("""SELECT t.state FROM offers o JOIN offer_topics t
            ON t.offer_id=o.id AND t.topic=o.item_ref AND t.shadow=1
            WHERE o.shadow=1 AND o.item_ref=? AND o.candidate_id=?""", (ref, row["candidate_id"])).fetchall()
        if not any((cooldown._json(s[0]).get("f") or {}).get("due") == row["due"] for s in states):
            return False
        current = cooldown.current_state([ref], records, self.check())
        return not cooldown._escalated(self.conn, [ref], "?", True, current, False)

    def block(self, judgment, wake_state):
        try:
            if self.assess() != self.snapshot:
                return "practice_changed"
            cited = [judgment.item_ref, *(judgment.related_refs or [])]
            if (self.retry_ref is not None and self.retry_ref not in cited
                    and judgment.item_ref not in self.deadlines):
                # Outside the joined deadlines only a visible, unheld scan with
                # no lookup verdict and exact confirmed_due proof of its stored
                # due may take the retry slot. An unproven date never does.
                from . import preview_time
                ref = judgment.item_ref
                row = self.rows.get(ref)
                if row is None or ref in self.snapshot[0] or ref in self.snapshot[3]:
                    return "practice_changed"
                proof = self.conn.execute("""SELECT source,status,due,payload FROM candidates
                    WHERE id=? AND item_ref=?""", (row["candidate_id"], ref)).fetchone()
                if proof is None or proof["due"] != row["due"] or preview_time.verified_due(proof) is None:
                    return "practice_changed"
            for ref in cited:
                timing = self.snapshot[1].get(ref, {}).get("timing", "normal")
                if timing == "defer" and self.retry_ref is None:
                    # Exactly one boundary, never a rolling retry: the next
                    # cadence, or the first one after a verified block or
                    # cooling end (a cadence still cooling is never eligible).
                    step = self.settings.interval(self.band)
                    start = self.current.start + timedelta(minutes=step)
                    start = max(start, self._resume(ref) or start, self._cooled(ref) or start)
                    state = dict(wake_state, preview_retry=self._marker(self.rows[ref], start))
                    store.set_wake_state(self.conn, state, self.check())
                if timing != "normal":
                    return timing
        except Exception:  # A failed refresh must not authorize a stale offer.
            return "practice_changed"
        return None


_VOTES = {"useful": "accepted", "irrelevant": "rejected", "correct": "corrected"}


def _feedback_version(db, profile):
    row = db.execute("SELECT generation FROM preview_feedback WHERE profile=?", (profile,)).fetchone()
    _require(row is not None)
    return row[0]


def _arm_feedback(db, profile):
    # Track committed profile writes, even an edit followed by undo or a write
    # from another connection. Never keep a copy of deleted preference data.
    db.execute("BEGIN IMMEDIATE")
    try:
        personal._init(db)
        db.execute("CREATE TABLE IF NOT EXISTS preview_feedback(profile TEXT PRIMARY KEY, generation BLOB NOT NULL)")
        db.execute("INSERT OR IGNORE INTO preview_feedback VALUES(?,randomblob(16))", (profile,))
        for op, row in (("INSERT", "NEW"), ("UPDATE", "OLD"), ("DELETE", "OLD")):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS preview_feedback_{op} AFTER {op} ON personal_memory
                BEGIN UPDATE preview_feedback SET generation=randomblob(16) WHERE profile={row}.profile; END""")
        version = _feedback_version(db, profile)
        db.execute("COMMIT")
        return version
    finally:
        if db.in_transaction:
            db.execute("ROLLBACK")


class Presentation:
    """Arm before issuing one watch preview. Only an authenticated host may finalize.

    Lost bindings are not recoverable. A failed private commit after watch.apply
    loses a vote; no polling or replay of old labels and no distributed transaction.
    """
    def __init__(self, db, profile, data, key, revision, item, issued, grant):
        self.db, self.profile, self.data, self.grant = db, profile, data, grant
        self.key, self.revision, self.item = key, revision, deepcopy(item)
        self.issued = int(issued.timestamp())
        self.token = grant()
        _require(key.shadow is True and type(revision) is int and not db.in_transaction
                 and type(self.token) is str and watch_controls.enabled(data, self.token))
        self.settings = _gate(data, issued)
        _require(db.row_factory is None and self.settings[1] == ("on", self.token))
        with closing(store.open_store(data)) as conn:
            _require(not watch_feedback._exists(conn) or not conn.execute(
                "SELECT 1 FROM practice_replies WHERE scope=? AND item=? AND issued>=?",
                (key.scope, key.item, self.issued)).fetchone())

        _require(self.allowed(issued))
        personal._host(profile, self.issued)
        personal._item(self.item)
        self.version = _arm_feedback(db, profile)
        _require(self.allowed(issued))
        personal.decide(db, profile, self.issued, self.item)  # validate before issuance

    def allowed(self, at):
        return (self.grant() == self.token and watch_controls.enabled(self.data, self.token)
                and _gate(self.data, at) == self.settings)

    def finalize(self, receipt, label, now):
        db = self.db
        if (type(receipt) is not str or len(receipt) != 48 or type(label) is not str
                or label not in _VOTES or db.in_transaction):
            return False
        stamp = int(now.timestamp())
        if not self.allowed(now):
            return False
        db.execute("BEGIN IMMEDIATE")
        try:
            if not self.allowed(now) or _feedback_version(db, self.profile) != self.version:
                return False
            with closing(store.open_store(self.data)) as conn:
                bound = watch_feedback._bound(conn, receipt)
                if not watch_feedback._exists(conn) or not conn.execute("""
                        SELECT 1 FROM practice_replies WHERE receipt=? AND scope=? AND item=?
                        AND revision=? AND issued=? AND label='unknown'""",
                        (bound, self.key.scope, self.key.item, self.revision, self.issued)).fetchone():
                    return False
                if not watch_feedback.apply(conn, receipt, label, scope=self.key.scope, now=stamp):
                    return False
            if not self.allowed(now) or _feedback_version(db, self.profile) != self.version:
                return False
            event = hashlib.sha256(bound.encode()).hexdigest()
            result = personal.observe(db, self.profile, stamp, self.item, event, _VOTES[label])
            if not result["recorded"] or not self.allowed(now):
                return False
            db.execute("COMMIT")
            return True
        except ValueError:
            return False
        finally:
            if db.in_transaction:
                db.execute("ROLLBACK")
