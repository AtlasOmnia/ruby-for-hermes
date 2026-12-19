"""Ruby Beta 9 simulated transactions: reservations, purchases and cancellations.

Simulation only. Every money-moving action here is restricted: it needs a fresh, transaction-specific approval for
the exact terms, it is re-checked immediately before the one simulated port call (the commit), and it is journalled
so a crash, a lost response or a timeout can be reconciled later by READ-ONLY vendor lookup. Nothing is ever
re-submitted: one transaction key (action, target, exact terms digest) is one attempt, forever.

Public API:

* :func:`quote` - the simulated vendor's current exact terms for a proposal (offer for book/place, the existing
  booking/order's cancellation terms for cancel).
* :class:`TxnJournal` - append-only ``journal.jsonl`` (or in memory): ``intent -> submitted -> confirmed | failed |
  unknown``, ``unknown -> confirmed | failed``. Records are validated on every read; a torn tail reads as
  ``uncertain`` until :func:`recover` seals it.
* :func:`book` / :func:`cancel` - the commit sequence (``COMMIT_ORDER``), then intent, fsynced submitted, ONE port
  call, read-back, journalled result. The caller holds ``SimDir.locked()`` around the whole call.
* :func:`recover` - seal a torn journal tail, mark never-submitted intents failed, and resolve submitted/unknown
  rows by vendor lookup only (found -> confirmed, absent -> failed, unreadable -> stays unknown).
* :class:`GuardedJournal` - the durable journal the CLI uses: every row is mirrored in ``pending.jsonl``, so a
  deleted, cut-short or rewritten ``journal.jsonl`` reads ``uncertain`` (fail closed) instead of "nothing booked".

``book``/``cancel`` act only on a decision sealed by ``admit`` (:mod:`rubysim.seal`, taken once). A
``RuntimeError`` from the port (a write outside ``SimDir.locked()``: a caller bug) is never read as ``uncertain``:
the attempt is journalled from a read-only lookup (``failed`` when nothing changed) and the error is raised.

Imports: the shared contract, seal module and standard library. The caller supplies ``admit``,
``port``, ``world`` and ``gate`` (bound to ``read_gate``).
"""
from __future__ import annotations

from typing import Mapping, Optional

from . import contract as c
from . import seal as _seal

JOURNAL = "journal.jsonl"
MIRROR = "pending.jsonl"
MIRROR_KIND = "txn"
_MIRROR_KEYS = frozenset({"kind", "journal_seq", "row_digest", "at", "seq"})
RECORD_KEYS = ("kind", "key", "action", "target", "proposal_digest", "terms_digest", "vendor_ref", "at")
PLACING = frozenset({"reservation.book", "purchase.place"})
CANCELLING = frozenset({"reservation.cancel", "purchase.cancel"})
TERMS_KIND = {"reservation.book": "reservation", "reservation.cancel": "reservation",
              "purchase.place": "purchase", "purchase.cancel": "purchase"}
# vendor collection -> (field naming the itinerary / order a record belongs to, state of a live booking / order)
COLLECTIONS = {"reservations": ("itinerary_ref", "confirmed"), "orders": ("order_ref", "placed")}
IN_DOUBT = ("submitted", "unknown")
TERMINAL = ("confirmed", "failed")
RECOVERED_FAILED_CODE = "missing"      # recovery found no vendor record (or the call was never made): nothing changed


def _checkpoint(name: str) -> None:
    """Crash seam (no-op). Tests replace it in a child process with ``os._exit`` at ``intent``, ``submitted``,
    ``called`` or ``recorded`` to prove restart behaviour."""


def _plain(value):
    if isinstance(value, Mapping):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _aware(now) -> None:
    try:
        c.require_aware(now)
    except ValueError:
        raise c.SimRefusal("malformed") from None


# ---------------------------------------------------------------- quote

def quote(world, proposal, *, now) -> c.Terms:
    """The simulated vendor's current terms for ``proposal``: ``offers[offer_ref]`` for book/place, the existing
    booking's/order's ``cancel_terms`` for a cancel. Read-only. ``missing`` (no offer/record), ``wrong_target``
    (booking on another itinerary), ``handled`` (already cancelled), ``uncertain`` (vendor unreadable),
    ``malformed`` (anything else)."""
    _aware(now)
    if type(proposal) is not c.Proposal or proposal.action not in c.SENSITIVE:
        raise c.SimRefusal("malformed")
    action, params, spec = proposal.action, proposal.params, proposal.spec
    if action in PLACING:
        doc = world.lookup("offers", params["offer_ref"])
        if doc is None:
            raise c.SimRefusal("missing")
    else:
        record = world.lookup(spec.state, proposal.target)
        if record is None:
            raise c.SimRefusal("missing")
        if not isinstance(record, Mapping):
            raise c.SimRefusal("malformed")
        if action == "reservation.cancel" and record.get("itinerary_ref") != params["itinerary_ref"]:
            raise c.SimRefusal("wrong_target")
        state = record.get("state")
        if state == "cancelled":
            raise c.SimRefusal("handled")
        if state != COLLECTIONS[spec.state][1]:
            raise c.SimRefusal("malformed")
        doc = record.get("cancel_terms")
    try:
        terms = c.Terms.from_doc(doc)
    except c.SimRefusal:
        raise
    except (TypeError, ValueError, AttributeError, KeyError):
        raise c.SimRefusal("malformed") from None
    if terms.kind != TERMS_KIND[action]:
        raise c.SimRefusal("malformed")
    return terms


# ---------------------------------------------------------------- journal

def _check_record(record, *, with_seq: bool) -> dict:
    keys = set(RECORD_KEYS) | ({"seq"} if with_seq else set())
    if not isinstance(record, Mapping) or set(record) != keys:
        raise c.SimRefusal("malformed")
    r = dict(record)
    if r["kind"] not in c.JOURNAL_STATES or r["action"] not in c.SENSITIVE:
        raise c.SimRefusal("malformed")
    for name in ("key", "proposal_digest", "terms_digest"):
        if not isinstance(r[name], str) or c.SHA_RE.fullmatch(r[name]) is None:
            raise c.SimRefusal("malformed")
    for name in ("target", "vendor_ref"):
        if not isinstance(r[name], str) or c.REF_RE.fullmatch(r[name]) is None or ".." in r[name]:
            raise c.SimRefusal("malformed")
    c.parse_time(r["at"])
    if r["key"] != c.txn_key(r["action"], r["target"], r["terms_digest"]):
        raise c.SimRefusal("malformed")
    expected = c.vendor_ref(r["action"], r["key"]) if r["action"] in PLACING else r["target"]
    if r["vendor_ref"] != expected:
        raise c.SimRefusal("malformed")
    return r


def _fold(records) -> dict:
    """key -> latest record, checking each key walks ``JOURNAL_TRANSITIONS`` from ``intent`` with constant
    identity fields. Any violation is ``malformed`` (fail closed: nothing proceeds on a journal it cannot trust)."""
    latest: dict = {}
    for record in records:
        r = _check_record(record, with_seq=True)
        prev = latest.get(r["key"])
        if prev is None:
            if r["kind"] != "intent":
                raise c.SimRefusal("malformed")
        else:
            if r["kind"] not in c.JOURNAL_TRANSITIONS[prev["kind"]]:
                raise c.SimRefusal("malformed")
            if any(r[k] != prev[k] for k in ("action", "target", "proposal_digest", "terms_digest", "vendor_ref")):
                raise c.SimRefusal("malformed")
        latest[r["key"]] = r
    return latest


class TxnJournal:
    """Append-only transaction journal: ``journal.jsonl`` in a :class:`~rubysim.contract.SimDir` (fsynced per
    record, sequence-checked, lock required for writes) or in memory (``sim=None``)."""

    def __init__(self, sim: Optional[c.SimDir] = None):
        if sim is not None and type(sim) is not c.SimDir:
            raise TypeError("TxnJournal needs a SimDir or None")
        self._sim = sim
        self._memory: list = []

    @property
    def durable(self) -> bool:
        return self._sim is not None

    def records(self) -> tuple:
        """Every record in order (validated). Torn tail -> ``uncertain``; tampering -> ``malformed``."""
        raw = self._raw()
        _fold(raw)
        return tuple(dict(r) for r in raw)

    def latest(self) -> dict:
        """txn key -> latest state record (validated)."""
        return _fold(self._raw())

    def _raw(self) -> tuple:
        return self._sim.read_records(JOURNAL) if self._sim is not None else tuple(self._memory)

    def get(self, key: str) -> Optional[dict]:
        """Latest state record for one transaction key, or ``None``."""
        record = self.latest().get(key)
        return None if record is None else dict(record)

    def open_for(self, action: str, target: str) -> list:
        """Latest records of ``action`` on ``target`` that are non-terminal or confirmed, oldest first."""
        rows = [r for r in self.latest().values()
                if r["action"] == action and r["target"] == target and r["kind"] != "failed"]
        return [dict(r) for r in sorted(rows, key=lambda r: r["seq"])]

    def _append(self, kind: str, row: Mapping, *, now) -> int:
        latest = self.latest()
        prev = latest.get(row["key"])
        if (prev is None and kind != "intent") or (prev is not None and kind not in
                                                   c.JOURNAL_TRANSITIONS[prev["kind"]]):
            raise c.SimRefusal("malformed")
        record = _check_record({**{k: row[k] for k in RECORD_KEYS if k not in ("kind", "at")}, "kind": kind,
                                "at": c.stamp(now)}, with_seq=False)
        if self._sim is not None:
            seq = self._sim.append_record(JOURNAL, record)
            self._appended(record, seq)
            return seq
        seq = len(self._memory) + 1
        self._memory.append({**record, "seq": seq})
        return seq

    def _appended(self, record: Mapping, seq: int) -> None:
        """Hook after a durable row landed (no-op; :class:`GuardedJournal` mirrors it)."""


class GuardedJournal(TxnJournal):
    """The durable journal with a loss guard. After each row it appends one mirror to ``pending.jsonl``::

        {"kind": "txn", "journal_seq", "row_digest", "at"}

    Every read checks that each mirror names a journal row with exactly its digest. A deleted, cut-short or
    rewritten ``journal.jsonl`` therefore reads ``uncertain`` (every book/cancel refuses; status says so) instead of
    "no transactions", which would let a duplicate booking through. A crash between a row and its mirror leaves a
    row without a mirror, which is safe (the journal knows more). The same-owner limit is documented: deleting
    BOTH files' records by hand is not detectable locally."""

    def __init__(self, sim: c.SimDir):
        if type(sim) is not c.SimDir:
            raise TypeError("GuardedJournal needs a SimDir")
        super().__init__(sim)

    def _raw(self) -> tuple:
        rows = self._sim.read_records(JOURNAL)
        last = 0
        for mirror in self._sim.read_records(MIRROR):
            if mirror.get("kind") != MIRROR_KIND:
                continue
            seq = mirror.get("journal_seq")
            if set(mirror) != _MIRROR_KEYS or type(seq) is not int or seq <= last or \
                    not isinstance(mirror["row_digest"], str) or c.SHA_RE.fullmatch(mirror["row_digest"]) is None:
                raise c.SimRefusal("malformed")
            last = seq
            if seq > len(rows) or c.digest(dict(rows[seq - 1])) != mirror["row_digest"]:
                raise c.SimRefusal("uncertain")
        return rows

    def _appended(self, record: Mapping, seq: int) -> None:
        self._sim.append_record(MIRROR, {"kind": MIRROR_KIND, "journal_seq": seq,
                                         "row_digest": c.digest({**record, "seq": seq}), "at": record["at"]})


# ---------------------------------------------------------------- shared checks (also used by the recommendation bridge)

def _scope_field(action: str) -> str:
    return COLLECTIONS[c.ACTIONS[action].state][0]


def _request_scope(world, action: str, params: Mapping, target: str) -> set:
    """The itinerary / order (and booking) a request touches."""
    if action in PLACING:
        return {target}
    scope = {target}
    if action == "reservation.cancel":
        scope.add(params["itinerary_ref"])
    record = (world.snapshot().get(c.ACTIONS[action].state) or {}).get(target)
    if isinstance(record, Mapping) and isinstance(record.get(_scope_field(action)), str):
        scope.add(record[_scope_field(action)])
    return scope


def in_doubt(world, latest: Mapping, action: str, params: Mapping, target: str) -> bool:
    """True when any ``submitted``/``unknown`` transaction touches the same itinerary/order (or booking): every
    further book or cancel there waits for :func:`recover`."""
    collection = c.ACTIONS[action].state
    snap = world.snapshot().get(collection) or {}
    field = COLLECTIONS[collection][0]
    booked_on = {r["vendor_ref"]: r["target"] for r in latest.values() if r["action"] in PLACING}
    mine = _request_scope(world, action, params, target)
    for r in latest.values():
        if r["kind"] not in IN_DOUBT or c.ACTIONS[r["action"]].state != collection:
            continue
        if r["action"] in PLACING:
            theirs = {r["target"], r["vendor_ref"]}
        else:
            record = snap.get(r["target"])
            theirs = {r["target"], booked_on.get(r["target"])}
            if isinstance(record, Mapping):
                theirs.add(record.get(field))
        if mine & {x for x in theirs if x}:
            return True
    return False


def readback(world, action: str, ref: str, terms_digest: str, offer_ref: Optional[str] = None):
    """Read-only vendor check of one transaction: ``("done", record)`` when its effect is there, ``("absent",
    record)`` when it is not, ``("other", record)`` when the vendor shows something else. Raises ``uncertain``
    when the vendor cannot be read."""
    collection = c.ACTIONS[action].state
    live = COLLECTIONS[collection][1]
    record = world.lookup(collection, ref)
    if record is not None and not isinstance(record, Mapping):
        return "other", record
    if action in PLACING:
        if record is None:
            return "absent", None
        if record.get("state") == live and record.get("terms_digest") == terms_digest and \
                (offer_ref is None or record.get("offer_ref") == offer_ref):
            return "done", record
        return "other", record
    if record is None or record.get("state") == live:
        return "absent", record
    if record.get("state") == "cancelled":
        return "done", record
    return "other", record


def replacement_confirmed(world, latest: Mapping, itinerary_ref: str, replacement_ref: str) -> bool:
    """A replacement counts only when the journal holds its booking ``confirmed`` (and not since cancelled) AND the
    vendor lookup shows it ``confirmed`` on the same itinerary."""
    rows = [r for r in latest.values() if r["action"] == "reservation.book" and r["vendor_ref"] == replacement_ref
            and r["target"] == itinerary_ref and r["kind"] == "confirmed"]
    if len(rows) != 1:
        return False
    if any(r["action"] == "reservation.cancel" and r["target"] == replacement_ref and r["kind"] != "failed"
           for r in latest.values()):
        return False
    try:
        status, record = readback(world, "reservation.book", replacement_ref, rows[0]["terms_digest"])
    except c.SimRefusal:
        return False
    return status == "done" and record.get("itinerary_ref") == itinerary_ref


def duplicate_row(latest: Mapping, action: str, target: str, key: str) -> Optional[dict]:
    """The stored row that makes this request a duplicate: the same key journalled in any state (a key is one
    attempt, forever), or an open booking/cancel of the same action and target (a booking later cancelled through
    the journal no longer counts)."""
    if key in latest:
        return latest[key]
    cancelled = {r["target"] for r in latest.values() if r["action"] in CANCELLING and r["kind"] == "confirmed"}
    rows = [r for r in latest.values() if r["action"] == action and r["target"] == target and r["kind"] != "failed"
            and not (r["action"] in PLACING and r["vendor_ref"] in cancelled)]
    return max(rows, key=lambda r: r["seq"]) if rows else None


# ---------------------------------------------------------------- commit

_LOST = object()


def _journal_raised(world, journal, action: str, row: Mapping, offer_ref, now) -> None:
    """Record a port call that raised ``RuntimeError`` (a write outside the lock) before the error propagates: a
    read-only lookup decides ``failed`` (nothing changed) or ``unknown`` (anything else); never re-submitted."""
    try:
        status, _record = readback(world, action, row["vendor_ref"], row["terms_digest"], offer_ref)
    except c.SimRefusal:
        status = "unavailable"
    try:
        journal._append("failed" if status == "absent" else "unknown", row, now=now)
    except (c.SimRefusal, RuntimeError, OSError):
        pass                                             # the submitted row stays: recover reconciles it


def book(world, proposal, terms, approval, *, admit, port, gate, entry, journal, now) -> c.Outcome:
    """Simulated ``reservation.book`` / ``purchase.place``: see :func:`_commit`."""
    return _commit(PLACING, world, proposal, terms, approval, admit=admit, port=port, gate=gate, entry=entry,
                   journal=journal, now=now)


def cancel(world, proposal, terms, approval, *, admit, port, gate, entry, journal, now) -> c.Outcome:
    """Simulated ``reservation.cancel`` / ``purchase.cancel``: see :func:`_commit`. A reservation cancel that names
    a ``replacement_ref`` runs only once that replacement is confirmed in the journal AND at the vendor."""
    return _commit(CANCELLING, world, proposal, terms, approval, admit=admit, port=port, gate=gate, entry=entry,
                   journal=journal, now=now)


def _commit(allowed, world, proposal, terms, approval, *, admit, port, gate, entry, journal, now) -> c.Outcome:
    """require_approval -> terms bound to the params -> ``admit`` (consumes the approval) -> COMMIT_ORDER:
    decision/approval binding (``malformed`` and the binding codes), ``wrong_route``, fresh gate (``held``,
    ``stopped``, ``revoked``, ``expired``, ``changed``), ``stale``, ``needs_fresh_approval``, ``uncertain``,
    ``duplicate``, ``replacement_unconfirmed``, ``stale_evidence``, ``terms_changed``, ``past_deadline`` -> journal
    ``intent`` -> journal ``submitted`` (fsynced) -> ONE port call -> vendor read-back -> journal ``confirmed`` |
    ``failed`` | ``unknown``. Every refusal makes no port call."""
    if type(proposal) is not c.Proposal:
        raise c.SimRefusal("malformed")
    action = proposal.action
    pdigest = proposal.digest()

    def outcome(status, code, seq=0, ref=None):
        return c.Outcome(status, code, action, pdigest, world.digest(), seq, ref)

    def refuse(code, seq=0, ref=None):
        return outcome("refused", code, seq, ref)

    if action not in allowed or not isinstance(journal, TxnJournal):
        return refuse("malformed")
    try:
        c.require_aware(now)
    except ValueError:
        return refuse("malformed")
    try:
        c.require_approval(approval)
    except c.SimRefusal as exc:
        return refuse(exc.code)
    if type(terms) is not c.Terms:
        return refuse("malformed")
    if terms.kind != TERMS_KIND[action] or terms.digest() != proposal.params["terms_digest"]:
        return refuse("terms_changed")

    # Admission consumes consent before acting. Return any refusal code unchanged.
    try:
        decision = admit(proposal, approval)
    except c.SimRefusal as exc:
        return refuse(exc.code)
    if type(decision) is not c.Decision:
        return refuse("malformed")
    if not decision.ok:
        return refuse(decision.code)
    if not _seal.take(decision):                         # not issued by admit, or already used once
        return refuse("malformed")

    # COMMIT_ORDER, re-checked here whatever admit said.
    if decision.proposal_digest != pdigest:
        return refuse("malformed")
    if approval is None:
        return refuse("missing")
    if decision.via != "approval" or decision.approval_id != approval.approval_id:
        return refuse("malformed")
    if approval.action != action:
        return refuse("approval_scope")
    if approval.target != proposal.target:
        return refuse("wrong_target")
    if approval.proposal_digest != pdigest:
        return refuse("changed")
    if approval.terms_digest != proposal.params["terms_digest"]:
        return refuse("terms_changed")
    if getattr(port, "route", None) != proposal.route:
        return refuse("wrong_route")
    try:
        fresh = gate()
    except Exception:                                    # an unreadable gate is a hold, never an open gate
        fresh = None
    if type(fresh) is not c.Gate or type(entry) is not c.Gate:
        return refuse("held")
    code = c.gate_code(fresh, proposal=proposal, approval=approval, now=now, entry=entry)
    if code:
        return refuse(code)
    if world.digest() != proposal.world_digest:
        return refuse("stale")
    if now - approval.issued_at > c.FRESH_WINDOW:
        return refuse("needs_fresh_approval")

    key = c.proposal_txn_key(proposal)
    vref = c.vendor_ref(action, key) if action in PLACING else proposal.target
    try:
        latest = journal.latest()
        if in_doubt(world, latest, action, proposal.params, proposal.target):
            return refuse("uncertain")
        dup = duplicate_row(latest, action, proposal.target, key)
        if dup is not None:
            return refuse("duplicate", dup["seq"], dup["vendor_ref"])
        replacement = proposal.params.get("replacement_ref")
        if action == "reservation.cancel" and replacement is not None and \
                not replacement_confirmed(world, latest, proposal.params["itinerary_ref"], replacement):
            return refuse("replacement_unconfirmed")
        if not terms.fresh(now):
            return refuse("stale_evidence")
        if quote(world, proposal, now=now).digest() != terms.digest():
            return refuse("terms_changed")
        if action in CANCELLING and terms.penalty_cents == 0 and not terms.free_cancel_open(now):
            return refuse("past_deadline")
    except c.SimRefusal as exc:
        return refuse(exc.code)

    row = {"key": key, "action": action, "target": proposal.target, "proposal_digest": pdigest,
           "terms_digest": terms.digest(), "vendor_ref": vref}
    try:
        journal._append("intent", row, now=now)
    except c.SimRefusal as exc:
        return refuse(exc.code)
    _checkpoint("intent")
    try:
        submitted = journal._append("submitted", row, now=now)
    except c.SimRefusal as exc:
        try:
            seq = journal._append("failed", row, now=now)
        except c.SimRefusal:
            seq = 0                                      # recovery turns the bare intent into failed
        return refuse(exc.code, seq, vref)
    _checkpoint("submitted")

    # The simulated commit: exactly one port call.
    offer_ref = proposal.params.get("offer_ref") if action in PLACING else None
    try:
        raw = port.call(proposal.spec.tool, _plain(proposal.params))
    except RuntimeError:                                 # a write outside the lock: a caller bug, never "uncertain"
        _journal_raised(world, journal, action, row, offer_ref, now)
        raise
    except Exception:                                    # timeout, host error: may have happened
        raw = _LOST
    try:
        result = None if raw is _LOST else c.check_tool_result(raw)
    except Exception:                                    # garbled reply: may have happened
        result = None
    _checkpoint("called")
    lost = result is None or (not result["ok"] and result["code"] == "uncertain")
    try:
        status, record = readback(world, action, vref, row["terms_digest"], offer_ref)
    except c.SimRefusal:
        status, record = "unavailable", None

    if result is not None and result["ok"]:
        same = status == "done" and result["action"] == action and result["ref"] == vref and \
            isinstance(result["state"], Mapping) and c.dumps(result["state"]) == c.dumps(record)
        final, code = ("confirmed", "ok") if same else ("unknown", "uncertain")
    elif not lost:
        final, code = ("failed", result["code"]) if status == "absent" else ("unknown", "uncertain")
    else:
        final, code = ("confirmed", "ok") if status == "done" else ("unknown", "uncertain")
    try:
        seq = journal._append(final, row, now=now)
    except c.SimRefusal:
        return outcome("unknown", "uncertain", submitted, vref)   # recovery reconciles the submitted row
    _checkpoint("recorded")
    if final == "confirmed":
        return outcome("simulated", "ok", seq, vref)
    if final == "failed":
        return outcome("failed", code, seq, vref)
    return outcome("unknown", "uncertain", seq, vref)


# ---------------------------------------------------------------- recovery

def recover(world, journal, *, now) -> list:
    """Restart reconciliation, read-only towards the vendor and never re-submitting: seal a torn journal tail
    (durable journal; lock required), then ``intent`` without ``submitted`` -> ``failed`` (never called);
    ``submitted``/``unknown`` -> vendor lookup: effect present -> ``confirmed``, absent -> ``failed``, unreadable or
    contradictory -> ``unknown`` (stays until a later recover). Returns one :class:`Outcome` per row it looked at."""
    _aware(now)
    if not isinstance(journal, TxnJournal):
        raise c.SimRefusal("malformed")
    if journal._sim is not None:
        journal._sim.seal_torn(JOURNAL)
    out = []
    world_digest = world.digest()
    for r in sorted(journal.latest().values(), key=lambda r: r["seq"]):
        if r["kind"] in TERMINAL:
            continue

        def done(status, code, seq):
            out.append(c.Outcome(status, code, r["action"], r["proposal_digest"], world_digest, seq,
                                 r["vendor_ref"]))

        if r["kind"] == "intent":
            done("failed", RECOVERED_FAILED_CODE, journal._append("failed", r, now=now))
            continue
        try:
            status, _record = readback(world, r["action"], r["vendor_ref"], r["terms_digest"])
        except c.SimRefusal:
            status = "unavailable"
        if status == "done":
            done("simulated", "ok", journal._append("confirmed", r, now=now))
        elif status == "absent":
            done("failed", RECOVERED_FAILED_CODE, journal._append("failed", r, now=now))
        else:
            seq = journal._append("unknown", r, now=now) if r["kind"] == "submitted" else r["seq"]
            done("unknown", "uncertain", seq)
    return out
