"""Ruby Beta 9 simulated world: the provider side of every simulated action.

:class:`SimWorld` holds fictional tasks, email drafts, documents, calendar holds, meeting materials, shipment and
return tracking, vendor offers, reservations and orders. :meth:`SimWorld.apply` is the ONLY place any of it changes
and is what both ports call, so the port call is the simulated commit. Every change walks the frozen
``contract.TRANSITIONS``: nothing is ever sent, invited, deleted or paid.

Durability: a world bound to a :class:`~rubysim.contract.SimDir` treats ``world.json`` as the vendor's truth. Every
read re-syncs from it, so a process holding a stale copy never overwrites another process's change, and ``apply``
persists the change (atomic replace; the caller holds ``sim.locked()``) BEFORE it returns. A crash therefore leaves
either the old or the new world, never a torn one, and a change that was persisted is visible after restart.

Simulation only; imports only ``rubysim.contract`` and the stdlib. Clocks are injected (``now=``).
"""
from __future__ import annotations

import json
from dataclasses import replace as _replace
from datetime import datetime
from types import MappingProxyType
from typing import Mapping, Optional

from rubysim import contract as c

WORLD_FILE = "world.json"
SNAPSHOT_KEYS = ("schema", "tasks", "drafts", "documents", "folders", "calendar", "materials", "shipments",
                 "returns", "offers", "reservations", "orders", "faults")
RECORD_COLLECTIONS = ("tasks", "drafts", "documents", "calendar", "materials", "shipments", "returns",
                      "reservations", "orders")
LOOKUP_COLLECTIONS = RECORD_COLLECTIONS + ("offers",)
FAULT_KINDS = ("apply_fail", "response_lost", "lookup_unavailable")
INBOX = "inbox"                       # folder of a document that has not been filed yet
# vendor collection -> (owner key, terms kind, placing action, placed state)
_VENDOR = {"reservations": ("itinerary_ref", "reservation", "reservation.book", "confirmed"),
           "orders": ("order_ref", "purchase", "purchase.place", "placed")}


def _checkpoint(name: str) -> None:
    """Crash seam (no-op): ``before_persist`` and ``persisted``. Tests replace it in a child with ``os._exit``."""


def _bad(code: str = "malformed"):
    raise c.SimRefusal(code)


def _canon(value) -> bytes:
    return c.dumps(value, limit=c.MAX_STORE_BYTES)


def _copy(value):
    """Deep plain copy (dicts and lists) through the canonical form."""
    return json.loads(_canon(value))


def _frozen(value):
    if isinstance(value, Mapping):
        return MappingProxyType({k: _frozen(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_frozen(v) for v in value)
    return value


def _result(ok: bool, code: str, action=None, ref=None, state=None) -> dict:
    return {"ok": ok, "code": code, "action": action, "ref": ref, "state": state}


# ---------------------------------------------------------------- strict seed / world.json validation

def _ref(value) -> str:
    if not isinstance(value, str) or c.REF_RE.fullmatch(value) is None or ".." in value:
        _bad()
    return value


def _exact(record, keys) -> Mapping:
    if not isinstance(record, Mapping) or set(record) != set(keys):
        _bad()
    return record


def _canonical(raw, record: dict) -> dict:
    """The stored form must already be canonical (exact types, UTC ``Z`` times) and within one record's bound."""
    if c.dumps(raw, limit=c.MAX_RECORD_BYTES) != c.dumps(record, limit=c.MAX_RECORD_BYTES):
        _bad()
    return record


def _sha(value) -> str:
    if not isinstance(value, str) or c.SHA_RE.fullmatch(value) is None:
        _bad()
    return value


def _task(rec, _folders):
    rec = _exact(rec, ("title", "due_date", "state"))
    p = c.validate_params("task.create", {"task_ref": "x", "title": rec["title"], "due_date": rec["due_date"]})
    if rec["state"] != "open":
        _bad()
    return _canonical(rec, {"title": p["title"], "due_date": p["due_date"], "state": "open"})


def _draft(rec, _folders):
    rec = _exact(rec, ("to", "subject", "body", "state"))
    p = c.validate_params("email.draft", {"draft_ref": "x", "to": rec["to"], "subject": rec["subject"],
                                          "body": rec["body"]})
    if rec["state"] != "draft":
        _bad()
    return _canonical(rec, {"to": list(p["to"]), "subject": p["subject"], "body": p["body"], "state": "draft"})


def _document(rec, folders):
    rec = _exact(rec, ("folder", "state"))
    if rec["state"] == INBOX:
        ok = rec["folder"] == INBOX
    else:
        ok = rec["state"] == "filed" and rec["folder"] in folders
    if not ok:
        _bad()
    return _canonical(rec, {"folder": rec["folder"], "state": rec["state"]})


def _hold(rec, _folders):
    rec = _exact(rec, ("start", "end", "title", "state"))
    p = c.validate_params("calendar.hold", {"hold_ref": "x", "start": rec["start"], "end": rec["end"],
                                            "title": rec["title"]})
    if rec["state"] not in ("hold", "released"):
        _bad()
    return _canonical(rec, {"start": p["start"], "end": p["end"], "title": p["title"], "state": rec["state"]})


def _material(rec, _folders):
    rec = _exact(rec, ("title", "sources", "digest", "state"))
    p = c.validate_params("meeting.materials", {"meeting_ref": "x", "sources": rec["sources"],
                                                "title": rec["title"]})
    if rec["state"] != "prepared":
        _bad()
    return _canonical(rec, {"title": p["title"], "sources": list(p["sources"]), "digest": _sha(rec["digest"]),
                            "state": "prepared"})


def _tracking(action, ref_key):
    def check(rec, _folders):
        rec = _exact(rec, ("status", "observed_at"))
        p = c.validate_params(action, {ref_key: "x", "status": rec["status"], "observed_at": rec["observed_at"]})
        return _canonical(rec, {"status": p["status"], "observed_at": p["observed_at"]})
    return check


def _offer(doc, _folders):
    return _canonical(doc, c.Terms.from_doc(doc).to_doc())


def _vendor_record(collection):
    owner_key, kind, _action, placed = _VENDOR[collection]

    def check(rec, _folders):
        rec = _exact(rec, (owner_key, "offer_ref", "terms_digest", "state", "cancel_terms"))
        terms = c.Terms.from_doc(rec["cancel_terms"])
        if terms.kind != kind or rec["state"] not in (placed, "cancelled"):
            _bad()
        return _canonical(rec, {owner_key: _ref(rec[owner_key]), "offer_ref": _ref(rec["offer_ref"]),
                                "terms_digest": _sha(rec["terms_digest"]), "state": rec["state"],
                                "cancel_terms": terms.to_doc()})
    return check


_RECORDS = {
    "tasks": _task, "drafts": _draft, "documents": _document, "calendar": _hold, "materials": _material,
    "shipments": _tracking("delivery.track", "shipment_ref"), "returns": _tracking("return.track", "return_ref"),
    "offers": _offer, "reservations": _vendor_record("reservations"), "orders": _vendor_record("orders"),
}


def _unique(items, check) -> list:
    if not isinstance(items, (list, tuple)) or len(items) > c.MAX_LIST:
        _bad()
    out = [check(v) for v in items]
    if len(set(out)) != len(out):
        _bad()
    return out


def _tool(value) -> str:
    if not isinstance(value, str) or value not in c.TOOLS:
        _bad()
    return value


def _folder(value) -> str:
    if not isinstance(value, str) or c.FOLDER_RE.fullmatch(value) is None or value.lower() == INBOX:
        _bad()
    return value


def _validate_inner(seed) -> dict:
    seed = _exact(seed, SNAPSHOT_KEYS)
    if seed["schema"] != c.SCHEMA:
        _bad()
    folders = _unique(seed["folders"], _folder)
    out = {"schema": c.SCHEMA, "folders": folders}
    for name, check in _RECORDS.items():
        collection = seed[name]
        if not isinstance(collection, Mapping) or len(collection) > c.MAX_KEYS:
            _bad()
        out[name] = {_ref(ref): check(rec, folders) for ref, rec in collection.items()}
    faults = _exact(seed["faults"], FAULT_KINDS)
    out["faults"] = {"apply_fail": _unique(faults["apply_fail"], _tool),
                     "response_lost": _unique(faults["response_lost"], _tool),
                     "lookup_unavailable": _unique(faults["lookup_unavailable"], _ref)}
    _canon(out)                                       # whole-store bounds (depth, size)
    return out


def _validate(seed) -> dict:
    """A canonical world state from a seed or ``world.json`` document. Any problem is ``sim:malformed``."""
    try:
        return _validate_inner(seed)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):     # SimRefusal is a ValueError
        raise c.SimRefusal("malformed") from None


# ---------------------------------------------------------------- provider-side changes (one per action)

def _move(collection: str, before: str, after: str) -> None:
    code = c.transition_code(collection, before, after)
    if code is not None:
        _bad(code)


def _seen(record, seen: str) -> None:
    if c.fingerprint(record) != seen:
        _bad("changed")


def _today(now: datetime) -> str:
    return now.date().isoformat()


def _task_create(w, p, now):
    ref = p["task_ref"]
    if ref in w["tasks"]:
        _bad("duplicate")
    if p["due_date"] is not None and p["due_date"] < _today(now):
        _bad("past_deadline")
    _move("tasks", c.ABSENT, "open")
    w["tasks"][ref] = rec = {"title": p["title"], "due_date": p["due_date"], "state": "open"}
    return ref, rec


def _task_reschedule(w, p, now):
    ref = p["task_ref"]
    old = w["tasks"].get(ref)
    if old is None:
        _bad("missing")
    _seen(old, p["seen"])
    if p["due_date"] < _today(now):
        _bad("past_deadline")
    _move("tasks", old["state"], "open")
    w["tasks"][ref] = rec = {**old, "due_date": p["due_date"], "state": "open"}
    return ref, rec


def _email_draft(w, p, _now):
    ref = p["draft_ref"]
    if ref in w["drafts"]:
        _bad("duplicate")                             # a draft is saved once; there is no send and no overwrite
    _move("drafts", c.ABSENT, "draft")
    w["drafts"][ref] = rec = {"to": list(p["to"]), "subject": p["subject"], "body": p["body"], "state": "draft"}
    return ref, rec


def _document_organize(w, p, _now):
    docs, moved = w["documents"], {}
    for move in p["moves"]:                           # all or nothing: any refusal discards the working copy
        old = docs.get(move["doc_ref"])
        if old is None:
            _bad("changed")                           # an unlisted / vanished source document
        _seen(old, move["seen"])
        if move["to_folder"] not in w["folders"]:
            _bad("missing")
        _move("documents", old["state"], "filed")
        moved[move["doc_ref"]] = {"folder": move["to_folder"], "state": "filed"}
    docs.update(moved)
    return p["batch_ref"], moved


def _calendar_hold(w, p, now):
    ref = p["hold_ref"]
    if ref in w["calendar"]:
        _bad("duplicate")
    if c.parse_time(p["start"]) <= now:
        _bad("past_deadline")
    _move("calendar", c.ABSENT, "hold")
    w["calendar"][ref] = rec = {"start": p["start"], "end": p["end"], "title": p["title"], "state": "hold"}
    return ref, rec


def _calendar_release(w, p, _now):
    ref = p["hold_ref"]
    old = w["calendar"].get(ref)
    if old is None:
        _bad("missing")
    _seen(old, p["seen"])
    _move("calendar", old["state"], "released")
    w["calendar"][ref] = rec = {**old, "state": "released"}
    return ref, rec


def _meeting_materials(w, p, _now):
    ref = p["meeting_ref"]
    if ref in w["materials"]:
        _bad("duplicate")
    sources = {}
    for source in p["sources"]:
        doc = w["documents"].get(source)
        if doc is None:
            _bad("changed")
        sources[source] = doc
    _move("materials", c.ABSENT, "prepared")
    w["materials"][ref] = rec = {"title": p["title"], "sources": list(p["sources"]), "digest": c.digest(sources),
                                 "state": "prepared"}
    return ref, rec


def _track(collection, ref_key):
    def apply(w, p, now):
        ref = p[ref_key]
        observed = c.parse_time(p["observed_at"])
        if observed > now + c.CLOCK_SKEW:
            _bad()                                    # an observation from the future is not evidence
        old = w[collection].get(ref)
        _move(collection, c.ABSENT if old is None else old["status"], p["status"])
        if old is not None and observed < c.parse_time(old["observed_at"]):
            _bad("stale")
        w[collection][ref] = rec = {"status": p["status"], "observed_at": p["observed_at"]}
        return ref, rec
    return apply


def _cancel_terms(offer: c.Terms, vref: str, now: datetime) -> dict:
    """The vendor's cancellation terms for a new booking/order, quoted at booking time: amount = what was paid,
    penalty = what cancelling now would lose (0 while free cancellation is open; all of it if non-refundable)."""
    free = offer.free_cancel_open(now)
    penalty = 0 if free else (offer.penalty_cents if offer.refundable else offer.amount_cents)
    valid_until = now + c.MAX_TERMS_VALIDITY
    if free:
        valid_until = min(valid_until, offer.cancel_deadline)
    return c.Terms(terms_id="c-" + vref, kind=offer.kind, vendor=offer.vendor, item=offer.item,
                   amount_cents=offer.amount_cents, currency=offer.currency, taxes_included=offer.taxes_included,
                   refundable=offer.refundable, cancel_deadline=offer.cancel_deadline, penalty_cents=penalty,
                   recovery=offer.recovery, quoted_at=now, valid_until=valid_until).to_doc()


def _place(collection):
    owner_key, kind, action, placed = _VENDOR[collection]

    def apply(w, p, now):
        doc = w["offers"].get(p["offer_ref"])
        if doc is None:
            _bad("missing")
        offer = c.Terms.from_doc(doc)
        if offer.kind != kind:
            _bad()
        if offer.digest() != p["terms_digest"]:
            _bad("terms_changed")
        if now >= offer.valid_until:
            _bad("expired")
        vref = c.vendor_ref(action, c.txn_key(action, p[owner_key], p["terms_digest"]))
        if vref in w[collection]:
            _bad("duplicate")                         # the same transaction is stored once, whoever repeats it
        _move(collection, c.ABSENT, placed)
        w[collection][vref] = rec = {owner_key: p[owner_key], "offer_ref": p["offer_ref"],
                                     "terms_digest": p["terms_digest"], "state": placed,
                                     "cancel_terms": _cancel_terms(offer, vref, now)}
        return vref, rec
    return apply


def _cancel(collection, ref_key):
    owner_key, _kind, _action, placed = _VENDOR[collection]

    def apply(w, p, _now):
        ref = p[ref_key]
        old = w[collection].get(ref)
        if old is None:
            _bad("missing")
        if ref_key != owner_key and old[owner_key] != p[owner_key]:
            _bad("wrong_target")                      # booking_ref on another itinerary
        if c.Terms.from_doc(old["cancel_terms"]).digest() != p["terms_digest"]:
            _bad("terms_changed")
        replacement = p.get("replacement_ref")
        if replacement is not None:
            kept = w[collection].get(replacement)
            if kept is None or kept["state"] != placed or kept[owner_key] != old[owner_key]:
                _bad("replacement_unconfirmed")
        _move(collection, old["state"], "cancelled")
        w[collection][ref] = rec = {**old, "state": "cancelled"}
        return ref, rec
    return apply


_APPLY = MappingProxyType({
    "task.create": _task_create, "task.reschedule": _task_reschedule, "email.draft": _email_draft,
    "document.organize": _document_organize, "calendar.hold": _calendar_hold,
    "calendar.release": _calendar_release, "meeting.materials": _meeting_materials,
    "delivery.track": _track("shipments", "shipment_ref"), "return.track": _track("returns", "return_ref"),
    "reservation.book": _place("reservations"), "reservation.cancel": _cancel("reservations", "booking_ref"),
    "purchase.place": _place("orders"), "purchase.cancel": _cancel("orders", "order_ref"),
})


# ---------------------------------------------------------------- the world

class SimWorld:
    """The simulated provider. In memory (``sim=None``) or bound to a SimDir's ``world.json``.

    Binding a new world writes ``world.json`` (lock required) unless it already holds exactly this seed; a
    different existing world is never overwritten (``changed``): use :meth:`load` for it."""

    def __init__(self, seed: Mapping, *, sim: Optional[c.SimDir] = None):
        state = _validate(seed)
        raw = _canon(state)
        if sim is not None:
            if type(sim) is not c.SimDir:
                _bad()
            existing = sim.read_json(WORLD_FILE)
            if existing is None:
                sim.replace_json(WORLD_FILE, state)
            elif _canon(existing) != raw:
                _bad("changed")
        self._sim, self._state, self._raw = sim, state, raw

    @classmethod
    def load(cls, sim: c.SimDir) -> "SimWorld":
        """The durable world of ``sim`` (``missing`` when it has none, ``malformed`` when damaged)."""
        if type(sim) is not c.SimDir:
            _bad()
        doc = sim.read_json(WORLD_FILE)
        if doc is None:
            _bad("missing")
        state = _validate(doc)
        world = cls.__new__(cls)
        world._sim, world._state, world._raw = sim, state, _canon(state)
        return world

    def _current(self) -> dict:
        """The current state; a bound world re-reads ``world.json`` (the vendor's truth) every time."""
        if self._sim is None:
            return self._state
        doc = self._sim.read_json(WORLD_FILE)
        if doc is None:
            _bad("missing")
        raw = _canon(doc)
        if raw != self._raw:
            state = _validate(doc)
            self._state, self._raw = state, _canon(state)
        return self._state

    def snapshot(self) -> dict:
        """A deep plain copy with exactly :data:`SNAPSHOT_KEYS`; changing it never changes the world."""
        return _copy(self._current())

    def digest(self) -> str:
        return c.digest(self._current())

    def lookup(self, collection: str, ref: str) -> Optional[Mapping]:
        """Read-only view of one record (``None`` when absent). Raises ``uncertain`` when the vendor cannot answer
        (``faults.lookup_unavailable`` or an unreadable/damaged ``world.json``); never changes anything."""
        if collection not in LOOKUP_COLLECTIONS:
            _bad()
        _ref(ref)
        try:
            state = self._current()
        except c.SimRefusal:
            raise c.SimRefusal("uncertain") from None
        if ref in state["faults"]["lookup_unavailable"]:
            _bad("uncertain")
        record = state[collection].get(ref)
        return None if record is None else _frozen(_copy(record))

    def check_writable(self) -> None:
        """``RuntimeError`` when this world is bound to a SimDir whose lock the caller does not hold (every write
        would be refused, nothing changes). Ports call it before entering, so that caller bug is raised instead of
        being read as an answer that may have happened."""
        if self._sim is not None:
            self._sim._require_lock()

    def apply(self, action: str, args: Mapping, *, now: datetime) -> dict:
        """Perform one simulated provider-side action and return a ``check_tool_result`` document; never raises
        for a refusal (a refused change leaves the world and ``world.json`` byte-identical). A bound world needs
        the caller's ``sim.locked()`` (``RuntimeError`` otherwise, nothing changed)."""
        now = c.require_aware(now).astimezone(c.UTC).replace(microsecond=0)
        if not isinstance(action, str) or action not in c.ACTIONS:
            return _result(False, "not_simulable")
        spec = c.ACTIONS[action]
        try:
            params = c.validate_params(action, args)
        except c.SimRefusal as exc:
            return _result(False, exc.code, action)
        target = params[spec.target_param]
        try:
            state = self._current()
        except c.SimRefusal:
            return _result(False, "port_failed", action, target)
        if spec.tool in state["faults"]["apply_fail"]:
            return _result(False, "port_failed", action, target)
        work = _copy(state)
        try:
            ref, record = _APPLY[action](work, params, now)
        except c.SimRefusal as exc:
            return _result(False, exc.code, action, target)
        result = _result(True, "ok", action, ref, record)
        if any(len(work[name]) > c.MAX_KEYS for name in RECORD_COLLECTIONS):
            return _result(False, "store_full", action, target)
        try:
            raw = _canon(work)
        except c.SimRefusal:
            return _result(False, "store_full", action, target)
        try:
            c.check_tool_result(result)
        except c.SimRefusal:
            return _result(False, "malformed", action, target)
        _checkpoint("before_persist")
        if self._sim is not None:
            try:
                self._sim.replace_json(WORLD_FILE, work)
            except c.SimRefusal:
                return _result(False, "port_failed", action, target)
            except OSError:
                self._raw = b""                       # may or may not have landed: the next read re-syncs
                return _result(False, "uncertain", action, target)
        self._state, self._raw = work, raw
        _checkpoint("persisted")
        if spec.tool in state["faults"]["response_lost"]:
            return _result(False, "uncertain", action, target)
        return result

    def requote(self, now: datetime) -> list:
        """The simulated vendor quotes again at ``now``. Offers still valid (``now < valid_until``): ``quoted_at =
        now``; everything else, ``valid_until`` included, is the vendor's and stays (a re-quote never extends an
        offer; an expired offer stays expired). Cancellation terms of every live booking / order: re-quoted by the
        same vendor rule as at booking time (penalty 0 while free cancellation is open, else the offer's penalty,
        or everything when non-refundable; valid up to the free-cancel deadline while it is open). A quote never
        moves back, and a ref the vendor cannot answer for (``faults.lookup_unavailable``) is skipped. Returns the
        refreshed refs (sorted). The world changes, so every earlier preview and consent stops counting (``stale``).
        A bound world needs the caller's ``sim.locked()`` (``RuntimeError`` otherwise, nothing changed)."""
        now = c.require_aware(now).astimezone(c.UTC).replace(microsecond=0)
        state = self._current()
        work = _copy(state)
        unavailable = set(state["faults"]["lookup_unavailable"])
        refreshed = []
        for ref in sorted(work["offers"]):
            offer = c.Terms.from_doc(work["offers"][ref])
            if ref in unavailable or offer.quoted_at >= now or now >= offer.valid_until:
                continue
            work["offers"][ref] = _replace(offer, quoted_at=now).to_doc()
            refreshed.append(ref)
        for collection, live in (("reservations", "confirmed"), ("orders", "placed")):
            for ref in sorted(work[collection]):
                record = work[collection][ref]
                if ref in unavailable or record.get("state") != live:
                    continue
                doc = _requote_cancel(c.Terms.from_doc(record["cancel_terms"]), state["offers"],
                                      record.get("offer_ref"), now)
                if doc is not None:
                    record["cancel_terms"] = doc
                    refreshed.append(ref)
        if not refreshed:
            return []
        raw = _canon(work)
        if self._sim is not None:
            self._sim.replace_json(WORLD_FILE, work)
        self._state, self._raw = work, raw
        return sorted(refreshed)


def _requote_cancel(terms: c.Terms, offers: Mapping, offer_ref, now: datetime) -> Optional[dict]:
    """Cancellation terms quoted again at ``now`` by the booking-time rule (:func:`_cancel_terms`), or ``None``
    when the quote is not older than ``now`` or the post-deadline penalty is unknown (no such offer)."""
    if terms.quoted_at >= now:
        return None
    free = terms.free_cancel_open(now)
    if free:
        penalty = 0
    elif not terms.refundable:
        penalty = terms.amount_cents
    elif terms.penalty_cents:
        penalty = terms.penalty_cents
    elif isinstance(offer_ref, str) and offer_ref in offers:
        penalty = c.Terms.from_doc(offers[offer_ref]).penalty_cents
    else:
        return None
    valid_until = now + c.MAX_TERMS_VALIDITY
    if free:
        valid_until = min(valid_until, terms.cancel_deadline)
    return _replace(terms, penalty_cents=penalty, quoted_at=now, valid_until=valid_until).to_doc()
