"""Ruby Beta 9 everyday-action flows: :func:`preview` and :func:`execute` for the lower-risk actions.

``preview`` shows the exact change before consent and is pure: it dry-runs ``SimWorld.apply`` on a detached
in-memory copy, so it refuses exactly what the commit would refuse and never writes anything. ``consent_lines`` adds
what the short preview rows cannot carry: where the request came from (evidence and taint) and every parameter in
full, escaped and wrapped, never shortened. ``execute`` re-checks everything in ``contract.COMMIT_ORDER``
immediately before the ONE port call (the simulated commit), then verifies the result by a read-only lookup. It acts
only on a decision sealed by ``autonomy.admit`` (:mod:`rubysim.seal`, taken once). A lost or unreadable answer is
settled by :func:`reconcile` (read-only, against the records as they were just before the call); anything it cannot
confirm is ``unknown``/``uncertain``, never a guessed success, and nothing is ever retried. Transactions
(reservations, purchases) belong to the transaction journal and are refused here.

The orchestrator holds ``sim.locked()`` once around admit -> execute -> record; these functions never lock.
Simulation only; imports only ``rubysim.contract``, ``rubysim.world``, the stdlib-only
``rubysim.seal`` and the stdlib.
"""
from __future__ import annotations

import unicodedata
from datetime import datetime
from typing import Mapping, Optional

from rubysim import contract as c
from rubysim import seal as _seal
from rubysim.world import FAULT_KINDS, SimWorld

NO_CONSENT_LEVELS = ("observe", "prepare")
NONE = "(none)"


def _bad(code: str = "malformed"):
    raise c.SimRefusal(code)


def _plain(value):
    if isinstance(value, Mapping):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _clip(text, limit: int = 120) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def _change(name: str, before, after) -> c.Change:
    return c.Change(name, _clip(before), _clip(after))


def _same(a, b) -> bool:
    return a is not None and b is not None and \
        c.dumps(a, limit=c.MAX_STORE_BYTES) == c.dumps(b, limit=c.MAX_STORE_BYTES)


def _packed(name: str, values, limit: int = 120) -> list:
    """Short values joined into as many ``Change`` rows as needed: nothing is clipped."""
    rows, cur = [], ""
    for value in values:
        joined = value if not cur else cur + ", " + value
        if len(joined) > limit and cur:
            rows.append(cur)
            cur = value
        else:
            cur = joined
    rows.append(cur)
    return [c.Change(name if len(rows) == 1 else f"{name} {i}", NONE, row) for i, row in enumerate(rows, 1)]


def _item_rows(terms: c.Terms) -> list:
    """(field, text) rows that say WHAT a transaction books, buys or cancels: stay, room and occupancy, or item
    and quantity."""
    item = terms.item
    if terms.kind == "reservation":
        occ = item["occupancy"]
        adults = f"{occ['adults']} adult" + ("" if occ["adults"] == 1 else "s")
        children = f"{occ['children']} " + ("child" if occ["children"] == 1 else "children")
        rooms = f"{occ['rooms']} room" + ("" if occ["rooms"] == 1 else "s")
        return [("stay", f"{item['property_ref']} {item['check_in']} to {item['check_out']} ({terms.vendor})"),
                ("room", f"{item['room']}, {adults}, {children}, {rooms}")]
    return [("item", f"{item['item_ref']}, quantity {item['quantity']} ({terms.vendor})")]


# ---------------------------------------------------------------- preview

def _terms(snap: dict, action: str, p: Mapping) -> Optional[c.Terms]:
    if action in ("reservation.book", "purchase.place"):
        return c.Terms.from_doc(snap["offers"][p["offer_ref"]])
    if action == "reservation.cancel":
        return c.Terms.from_doc(snap["reservations"][p["booking_ref"]]["cancel_terms"])
    if action == "purchase.cancel":
        return c.Terms.from_doc(snap["orders"][p["order_ref"]]["cancel_terms"])
    return None


def _render(snap: dict, action: str, p: Mapping, ref: str, after: Mapping):
    """(summary, changes) for one dry-run result. Free text stays the owner's own fictional fixture data."""
    if action == "task.create":
        return f"create task {ref}", [_change("title", NONE, p["title"]),
                                      _change("due date", NONE, p["due_date"] or "no date"),
                                      _change("state", c.ABSENT, "open")]
    if action == "task.reschedule":
        old = snap["tasks"][ref]
        return f"reschedule task {ref}: {old['title']}", [
            _change("due date", old["due_date"] or "no date", p["due_date"])]
    if action == "email.draft":
        body = p["body"]
        return f"save email draft {ref} (not sent)", [
            *[_change(f"to {i}", NONE, address) for i, address in enumerate(p["to"], 1)],
            _change("subject", NONE, p["subject"]),
            _change("body", NONE, f"{len(body)} characters, {body.count(chr(10)) + 1} line(s)"),
            _change("state", c.ABSENT, "draft, never sent")]
    if action == "document.organize":
        docs = snap["documents"]
        return f"file {len(p['moves'])} document(s) out of the inbox (batch {ref})", [
            _change(f"document {i}", f"{m['doc_ref']} in {docs[m['doc_ref']]['folder']}",
                    f"{m['doc_ref']} in {m['to_folder']}") for i, m in enumerate(p["moves"], 1)]
    if action == "calendar.hold":
        return f"tentative hold {ref} (no invitations sent)", [
            _change("time", "free", f"{p['start']} to {p['end']}"), _change("title", NONE, p["title"]),
            _change("state", c.ABSENT, "hold (tentative)")]
    if action == "calendar.release":
        old = snap["calendar"][ref]
        return f"release tentative hold {ref}: {old['title']}", [
            _change("time", f"{old['start']} to {old['end']}", "free"), _change("state", "hold", "released")]
    if action == "meeting.materials":
        return f"prepare meeting materials {ref} locally from {len(p['sources'])} source(s)", [
            _change("title", NONE, p["title"]), *_packed("sources", p["sources"]),
            _change("state", c.ABSENT, "prepared (local only)")]
    if action in ("delivery.track", "return.track"):
        old = snap["shipments" if action == "delivery.track" else "returns"].get(ref)
        noun = "shipment" if action == "delivery.track" else "return"
        return f"record {noun} {ref} status (observe only)", [
            _change("status", c.ABSENT if old is None else old["status"], p["status"]),
            _change("observed at", NONE if old is None else old["observed_at"], p["observed_at"])]
    terms = _terms(snap, action, p)
    if action in ("reservation.book", "purchase.place"):
        noun, owner = ("booking", p["itinerary_ref"]) if action == "reservation.book" else ("order", p["order_ref"])
        return f"{noun} for {owner} with offer {p['offer_ref']}", [
            *[_change(name, NONE, text) for name, text in _item_rows(terms)],
            _change(noun, NONE, f"{after['ref']} {after['state']['state']}")]
    if action == "reservation.cancel":
        rep = p["replacement_ref"]
        summary = f"cancel booking {ref} on {p['itinerary_ref']}" + (f", keeping {rep}" if rep else "")
        return summary, [*[_change(name, text, "cancelled") for name, text in _item_rows(terms)],
                         _change("booking", f"{ref} confirmed", f"{ref} cancelled")]
    return f"cancel order {ref}", [*[_change(name, text, "cancelled") for name, text in _item_rows(terms)],
                                   _change("order", f"{ref} placed", f"{ref} cancelled")]


def preview(world, proposal: c.Proposal, *, now: datetime) -> c.Preview:
    """What the user sees before consenting. Pure. Refuses (``SimRefusal``) what the commit would refuse:
    ``expired``, ``stale`` (the world moved since the proposal), and the provider's own refusals
    (``missing``, ``changed``, ``duplicate``, ``past_deadline``, ``terms_changed``, ...)."""
    try:
        c.require_aware(now)
    except ValueError:
        _bad()
    if type(proposal) is not c.Proposal:
        _bad()
    if now >= proposal.expires_at:
        _bad("expired")
    snap = world.snapshot()
    if c.digest(snap) != proposal.world_digest:
        _bad("stale")
    dry = SimWorld({**snap, "faults": {k: [] for k in FAULT_KINDS}})      # detached copy: faults are not news
    after = dry.apply(proposal.action, _plain(proposal.params), now=now)
    if not after["ok"]:
        _bad(after["code"])
    summary, changes = _render(snap, proposal.action, proposal.params, proposal.target, after)
    spec = proposal.spec
    if spec.sensitive:
        needs = "fresh_approval"
    elif spec.min_level in NO_CONSENT_LEVELS:
        needs = "none"
    else:
        needs = "approval"
    return c.Preview(action=proposal.action, proposal_digest=proposal.digest(), summary=_clip(summary),
                     changes=tuple(changes), terms=_terms(snap, proposal.action, proposal.params), needs=needs)


# ---------------------------------------------------------------- execute

def _decision_code(proposal: c.Proposal, decision, approval: Optional[c.Approval], now: datetime) -> Optional[str]:
    """COMMIT_ORDER step 1: the decision must be the admission verdict for exactly this proposal, consistent with the
    action's level and with the approval presented. A refused decision passes its own code through."""
    spec = proposal.spec
    if spec.sensitive or type(decision) is not c.Decision:
        return "malformed"                              # transactions commit only through the transaction journal
    if decision.proposal_digest != proposal.digest():
        return "malformed"
    if not decision.ok:
        return decision.code
    if c.LEVEL_RANK[decision.level] < c.LEVEL_RANK[spec.min_level] or decision.decided_at > now + c.CLOCK_SKEW:
        return "malformed"
    if decision.via == "none" and decision.level not in NO_CONSENT_LEVELS:
        return "malformed"
    if decision.via == "routine" and decision.level != "routine":
        return "malformed"
    if decision.via == "approval" and (approval is None or approval.approval_id != decision.approval_id):
        return "malformed"
    if approval is not None and (approval.proposal_digest != proposal.digest() or
                                 approval.action != proposal.action or approval.target != proposal.target):
        return "malformed"
    return None


def _deadline_code(proposal: c.Proposal, now: datetime) -> Optional[str]:
    p = proposal.params
    if proposal.action in ("task.create", "task.reschedule") and p["due_date"] is not None and \
            p["due_date"] < now.astimezone(c.UTC).date().isoformat():
        return "past_deadline"
    if proposal.action == "calendar.hold" and c.parse_time(p["start"]) <= now:
        return "past_deadline"
    return None


def _as_requested(proposal: c.Proposal, state: Mapping) -> bool:
    """The port's reported record is the change that was asked for (not merely some change)."""
    p, action = proposal.params, proposal.action
    if action == "document.organize":
        want = {m["doc_ref"]: {"folder": m["to_folder"], "state": "filed"} for m in p["moves"]}
        return _plain(state) == want
    if action == "task.create":
        want = {"title": p["title"], "due_date": p["due_date"], "state": "open"}
    elif action == "task.reschedule":
        want = {"due_date": p["due_date"], "state": "open"}
    elif action == "email.draft":
        want = {"to": list(p["to"]), "subject": p["subject"], "body": p["body"], "state": "draft"}
    elif action == "calendar.hold":
        want = {"start": p["start"], "end": p["end"], "title": p["title"], "state": "hold"}
    elif action == "calendar.release":
        want = {"state": "released"}
    elif action == "meeting.materials":
        want = {"title": p["title"], "sources": list(p["sources"]), "state": "prepared"}
    else:
        want = {"status": p["status"], "observed_at": p["observed_at"]}
    return all(_plain(state.get(k)) == v for k, v in want.items())


def _read_back(world, proposal: c.Proposal, state: Mapping) -> bool:
    """Read-only lookup of every changed record; equal to the port's result or not confirmed."""
    try:
        if proposal.action == "document.organize":
            return all(_same(world.lookup("documents", ref), record) for ref, record in state.items())
        return _same(world.lookup(proposal.spec.state, proposal.target), state)
    except c.SimRefusal:
        return False


# ---------------------------------------------------------------- settling a lost answer (read-only)

def _records_of(proposal: c.Proposal) -> list:
    """``(collection, ref)`` of every world record ``proposal`` changes (a batch files several documents)."""
    if proposal.action == "document.organize":
        return [("documents", move["doc_ref"]) for move in proposal.params["moves"]]
    return [(proposal.spec.state, proposal.target)]


def before_state(world, proposal: c.Proposal) -> dict:
    """``ref -> fingerprint`` (``None`` when absent) of every record ``proposal`` would change, as the world holds
    them now. Captured immediately before the commit, so a lost answer can later be settled by :func:`reconcile`.
    Raises ``SimRefusal`` when the world cannot be read (nothing is called then)."""
    if type(proposal) is not c.Proposal or proposal.spec.sensitive:
        _bad()
    snap = world.snapshot()
    out = {}
    for collection, ref in _records_of(proposal):
        record = snap[collection].get(ref)
        out[ref] = None if record is None else c.fingerprint(record)
    return out


def reconcile(world, proposal: c.Proposal, before: Mapping) -> tuple:
    """Settle one everyday attempt whose answer was lost, read-only and never calling again:
    ``("simulated", "ok")`` when every record it changes now differs from ``before`` and is exactly as requested;
    ``("failed", "missing")`` when every one is still as it was (the change never happened);
    ``("unknown", "uncertain")`` when the vendor cannot be read or shows anything else."""
    if type(proposal) is not c.Proposal or proposal.spec.sensitive or not isinstance(before, Mapping):
        _bad()
    try:
        now_records = {ref: world.lookup(collection, ref) for collection, ref in _records_of(proposal)}
    except c.SimRefusal:
        return "unknown", "uncertain"
    if set(now_records) != set(before):
        return "unknown", "uncertain"
    prints = {ref: None if record is None else c.fingerprint(_plain(record)) for ref, record in now_records.items()}
    if prints == dict(before):
        return "failed", "missing"
    if any(record is None or prints[ref] == before[ref] for ref, record in now_records.items()):
        return "unknown", "uncertain"
    if proposal.action == "document.organize":
        state = {ref: _plain(record) for ref, record in now_records.items()}
    else:
        state = _plain(now_records[proposal.target])
    return ("simulated", "ok") if _as_requested(proposal, state) else ("unknown", "uncertain")


# ---------------------------------------------------------------- what consent shows in full

_ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\t": "\\t", "\r": "\\r"}
_RTL = frozenset({"R", "AL", "AN"})                    # right-to-left text could reorder the line it is shown on


def _tokens(text: str) -> list:
    """One display token per character: ``\\`` and ``"`` escaped, every non-printable or right-to-left character
    and every whitespace other than a single space as ``\\uXXXX``, the 2nd+ space of a run as ``\\u0020``.
    Display collapses whitespace runs and a terminal reorders right-to-left text; escaped, neither can hide
    anything."""
    out, prev = [], ""
    for ch in text:
        if ch in _ESCAPES:
            token = _ESCAPES[ch]
        elif ch == " ":
            token = "\\u0020" if prev == " " else " "
        elif not ch.isprintable() or unicodedata.bidirectional(ch) in _RTL:
            code = ord(ch)
            token = f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"
        else:
            token = ch
        out.append(token)
        prev = ch
    return out


def _quoted(label: str, text: str, width: int) -> list:
    """``  label: "<escaped>"`` wrapped at ``width``; continuation lines are ``  label (cont.): "<escaped>"`` and the
    value is their concatenation. Never shortened."""
    first, cont = f'  {label}: "', f'  {label} (cont.): "'
    lines, prefix, buf, size = [], first, [], len(first)
    for token in _tokens(text):
        if buf and size + len(token) + 1 > width:
            lines.append(prefix + "".join(buf) + '"')
            prefix, buf, size = cont, [], len(cont)
        buf.append(token)
        size += len(token)
    lines.append(prefix + "".join(buf) + '"')
    return lines


def _plain_line(label: str, value, width: int) -> list:
    if value is None:
        return [f"  {label}: null"]
    if isinstance(value, bool):
        return [f"  {label}: {'true' if value else 'false'}"]
    if isinstance(value, int):
        return [f"  {label}: {value}"]
    return _quoted(label, str(value), width)


def _wrap_words(head: str, words, tail: str, width: int) -> list:
    """``head`` + comma-separated ``words`` + ``tail`` as lines of at most ``width``; nothing dropped."""
    lines, cur = [], head
    for i, word in enumerate(words):
        piece = word + ("," if i < len(words) - 1 else "")
        if len(cur) + 1 + len(piece) > width:
            lines.append(cur)
            cur = "  " + piece
        else:
            cur = cur + " " + piece
    if len(cur) + len(tail) > width:
        lines += [cur, "  " + tail.strip()]
    else:
        lines.append(cur + tail)
    return lines


def consent_lines(proposal: c.Proposal, preview: Optional[c.Preview] = None, *, width: int = c.MAX_LINE) -> tuple:
    """The part of the consent screen the short preview rows cannot carry:

    * ``Requested by: <evidence> (taint: none|external)`` and, for external provenance, a warning: content from
      mail, web or notes is not the user's own instruction;
    * ``Exact details``: every parameter in full (each recipient, each source, each move, the body line by line),
      and for transactions what the terms book or buy. Every value is escaped and wrapped to ``width``; nothing is
      ever shortened, so the user consents to exactly what the digest binds."""
    if type(proposal) is not c.Proposal:
        _bad()
    if not isinstance(width, int) or isinstance(width, bool) or width < 60:
        _bad()
    taint = proposal.taint
    lines = _wrap_words("Requested by:", list(proposal.evidence), f" (taint: {taint})", width)
    if taint != "none":
        lines.append("Warning: this request comes from outside content, not from you. Check every detail")
        lines.append("  below before you consent; refuse it if anything is not what you want.")
    lines.append("Exact details (escaped; a long value continues on its (cont.) lines; nothing is shortened):")
    for param in proposal.spec.params:
        value = proposal.params[param.name]
        if param.kind == "moves":
            for i, move in enumerate(value, 1):
                for key in ("doc_ref", "seen", "to_folder"):
                    lines += _quoted(f"move {i} {key}", move[key], width)
        elif param.kind in ("emails", "refs"):
            for i, item in enumerate(value, 1):
                lines += _quoted(f"{param.name} {i}", item, width)
        elif param.kind == "text4000":
            for i, part in enumerate(value.split("\n"), 1):
                lines += _quoted(f"{param.name} line {i}", part, width)
        else:
            lines += _plain_line(param.name, value, width)
    terms = preview.terms if preview is not None else None
    if terms is not None:
        lines += _quoted("terms vendor", terms.vendor, width)
        for key, value in terms.item.items():
            if isinstance(value, Mapping):
                for sub, inner in value.items():
                    lines += _plain_line(f"terms {key} {sub}", inner, width)
            else:
                lines += _plain_line(f"terms {key}", value, width)
    return tuple(lines)


def execute(world, proposal: c.Proposal, decision: c.Decision, *, port, gate, entry: c.Gate,
            approval: Optional[c.Approval], now: datetime) -> c.Outcome:
    """Commit one lower-risk action: ``COMMIT_ORDER`` re-checked (decision binding and its admission seal, route,
    a FRESH gate read against ``entry``, world digest, restricted freshness when a policy raised the level,
    deadlines), then ONE ``port.call``, then a read-back. ``refused``: nothing was called. ``failed``: the provider
    refused and the world is unchanged. A lost or unreadable answer is settled read-only (:func:`reconcile`):
    ``simulated`` when the change is there, ``failed``/``missing`` when it is not, ``unknown`` when the vendor
    cannot tell; never called again."""
    try:
        c.require_aware(now)
    except ValueError:
        _bad()
    if type(proposal) is not c.Proposal:
        _bad()
    seen_digest = [proposal.world_digest]

    def outcome(status: str, code: str) -> c.Outcome:
        return c.Outcome(status=status, code=code, action=proposal.action, proposal_digest=proposal.digest(),
                         world_digest=seen_digest[-1], journal_seq=0, ref=proposal.target)

    def refused(code: str) -> c.Outcome:
        return outcome("refused", code)

    try:
        approval = c.require_approval(approval)
    except c.SimRefusal as exc:
        return refused(exc.code)
    code = _decision_code(proposal, decision, approval, now)
    if code is not None:
        return refused(code)
    if not _seal.take(decision):
        return refused("malformed")                     # not issued by admit, or already used once
    if not isinstance(port, c.ActionPort) or port.route not in c.ROUTES or type(entry) is not c.Gate:
        return refused("malformed")
    if port.route != proposal.route:
        return refused("wrong_route")
    try:
        fresh = gate()                                  # re-read now, immediately before the commit
    except c.SimRefusal as exc:
        return refused(exc.code)
    if type(fresh) is not c.Gate:
        return refused("malformed")
    code = c.gate_code(fresh, proposal=proposal, approval=approval, now=now, entry=entry)
    if code is not None:
        return refused(code)
    try:
        before = world.digest()
        prior = before_state(world, proposal)
    except c.SimRefusal as exc:
        return refused(exc.code)
    seen_digest.append(before)
    if before != proposal.world_digest:
        return refused("stale")
    if decision.level == "restricted" and (approval is None or now - approval.issued_at > c.FRESH_WINDOW):
        return refused("needs_fresh_approval")
    code = _deadline_code(proposal, now)
    if code is not None:
        return refused(code)

    def settle() -> c.Outcome:
        status, settled = reconcile(world, proposal, prior)
        try:
            seen_digest.append(world.digest())
        except c.SimRefusal:
            seen_digest.append(seen_digest[-1])         # unreadable now: the outcome keeps the last digest seen
        return outcome(status, settled)

    try:
        raw = port.call(proposal.spec.tool, _plain(proposal.params))      # the one simulated commit
    except RuntimeError:
        raise                                           # a write outside the lock: a caller bug, nothing changed
    except Exception:
        return settle()                                 # the answer was lost: look it up, never call again
    try:
        result = c.check_tool_result(raw)
    except c.SimRefusal:
        return settle()
    try:
        after = world.digest()
    except c.SimRefusal:
        return settle()
    seen_digest.append(after)
    if not result["ok"]:
        if result["code"] == "uncertain":
            return settle()
        if after != before:
            return outcome("unknown", "uncertain")      # a failure that changed something is not a failure
        return outcome("failed", result["code"])
    if result["action"] != proposal.action or result["ref"] != proposal.target or \
            not _as_requested(proposal, result["state"]) or not _read_back(world, proposal, result["state"]):
        return outcome("unknown", "uncertain")
    return outcome("simulated", "ok")
