"""Native notifications: a Ruby offer handed to the user's ONE selected Hermes home channel as a fixed, content-free
notice, with the offer itself kept in Ruby's private store for local review.

Flow (the parent wires the selection, the persistence and the jobs):

1. The tick judges an offer as usual and calls ``sender.deliver_offer(..., channel_binding=NativeRoute(...))``. Every
   existing sender gate runs unchanged (shadow, mode, HOLD, state, expiry, the lane validator again, same-text
   duplicate, planning firewall, global budget / Controls quiet hours / DND / busy, the claim, HOLD after the claim,
   service stop, WORK taint). Native adds: only a personal-lane ``offer`` with no attached proposal, the route must
   report ``current()`` before the claim and again after it, no Telegram / iMessage credentials are read, and no
   onboarding line is attached. Nothing is sent from the tick: the claim ends ``unconfirmed`` with the reason
   :data:`PENDING` (the offer may reach the user later, so it counts toward the budget and the same-text dedupe; it
   has no receipt, so no reply, reaction or authority can ever bind to it).
2. A standalone Hermes ``no_agent`` cron job (separate from the local main tick, pinned to exactly the selected
   target) calls :func:`take_notice`. It re-checks the selection and every send gate, then consumes the pending
   handoffs once, in one write transaction, and returns :data:`NOTICE` (the only text that ever leaves this way) or
   ``""``. Hermes delivers that stdout to the pinned target; Ruby never sends, and never learns whether it arrived.
3. The owner reads the private offer text locally with :func:`review` (owner CLI). It writes nothing: reading is not
   feedback.

Storage: no new schema. A handoff is the offer's existing ``deliveries`` row: ``transport = native:<platform>``,
``chat_id = native:<route fingerprint>``, ``status = unconfirmed`` and ``error`` = :data:`PENDING` -> :data:`TAKEN`. A handoff
that can no longer be handed off (past :data:`NOTICE_TTL` or the offer's expiry, the selection changed, or any gate
refused at take time) lapses: the delivery becomes ``not_sent``, the offer ``expired`` and the budget slot is given
back (same vocabulary as ``store.finish_unsent``). Lapsing is fail closed: a refused handoff is never retried.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from . import paths, store
from .schedule import to_utc

log = logging.getLogger("ruby.native_offers")

NOTICE = "Ruby has a suggestion. Open Ruby to review it."
TRANSPORT_PREFIX = "native:"
PENDING = "native:pending"     # deliveries.error while the handoff waits for the notification job
TAKEN = "native:taken"         # the notification job printed NOTICE for it (no receipt: stays unconfirmed)
NOTICE_TTL = timedelta(hours=1)
SEND_STATE = "native_pending"  # sender.SendResult.state of a recorded handoff
_PLATFORM = re.compile(r"[a-z][a-z0-9_]{0,31}")
_FINGERPRINT = re.compile(r"[A-Za-z0-9._:\-]{8,128}")


@dataclass(frozen=True)
class NativeRoute:
    """What the parent passes as ``channel_binding``: the ONE platform the user selected, a fingerprint of its exact
    pinned Hermes deliver target (never the target itself), and ``current()`` -- the parent's live check that this
    exact choice is still selected and its target unchanged. Holding a route grants nothing: every use re-asks
    ``current()``, and anything but ``True`` refuses."""
    platform: str
    fingerprint: str
    current: Callable[[], bool] = field(repr=False, compare=False)

    def __post_init__(self):
        if not isinstance(self.platform, str) or not _PLATFORM.fullmatch(self.platform):
            raise ValueError("native route needs one explicit platform key")
        if not isinstance(self.fingerprint, str) or not _FINGERPRINT.fullmatch(self.fingerprint):
            raise ValueError("native route needs a target fingerprint")
        if not callable(self.current):
            raise ValueError("native route needs a selection check")

    @property
    def transport(self) -> str:
        return TRANSPORT_PREFIX + self.platform

    @property
    def chat_ref(self) -> str:
        """The ``deliveries.chat_id`` of its handoffs: prefixed, so no fingerprint ever reads as a Telegram / iMessage
        chat (reply binding, ``ruby.outcomes`` channel inference)."""
        return TRANSPORT_PREFIX + self.fingerprint


def is_current(route) -> bool:
    """``route.current()`` is exactly ``True``; any error, awaitable or other value is not current (fail closed)."""
    if not isinstance(route, NativeRoute):
        return False
    try:
        out = route.current()
    except Exception:  # noqa: BLE001 — an unreadable selection selects nothing
        return False
    if out is not True:
        getattr(out, "close", lambda: None)()   # an un-awaited coroutine: close it, never trust it
        return False
    return True


def relay_route(route) -> bool:
    """A host-relay route (``relay_<platform>``): the host carries the offer's own text and feeds the owner's reply
    back, so a question can be asked and answered there. A plain notice route carries neither."""
    return isinstance(route, NativeRoute) and route.platform.startswith("relay_")


def approvals(conn, route) -> str:
    """#43 round 2: what a native ``route`` may carry that changes something. ``legacy``: not the assistant relay
    with a confirmed person (native notices, the terminal-only host relay): proposals are refused as before.
    ``plain``: the assistant relay, approvals through it off: nothing that would change something is offered (the
    plain suggestion still goes). ``approve``: the user turned approvals through the assistant on and ``ruby-hands``
    lists exactly this binding's entry (``ruby.relay_assistant.approvals_ready``). Any doubt is ``plain``."""
    if not relay_route(route):
        return "legacy"
    from . import controls, relay_assistant
    try:
        data = controls._data_of(conn)
        ready = relay_assistant.approvals_ready(data, route.fingerprint) if data is not None else False
    except Exception:  # noqa: BLE001 — unreadable: nothing can be approved
        ready = False
    return "legacy" if ready is None else ("approve" if ready is True else "plain")


def _has_proposal(conn, offer_id) -> bool:
    return conn.execute("SELECT 1 FROM proposals WHERE offer_id = ? LIMIT 1", (offer_id,)).fetchone() is not None


def eligibility(conn, offer_id: int, route=None) -> str | None:
    """Native-only gate before any claim: ``None`` or a fixed refusal code. Only a personal-lane ``offer`` without an
    attached proposal qualifies: a proposal needs authority and a notice carries no reply. On a host-relay ``route``
    a ``question`` also qualifies (the host feeds the reply back). #43 round 2: on the assistant relay a proposal
    qualifies only while :func:`approvals` is ``approve`` (re-checked in :func:`take_rows` right before handoff)."""
    row = conn.execute("SELECT lane, kind FROM offers WHERE id = ?", (offer_id,)).fetchone()
    if row is None:
        return "native:unknown_offer"
    if row["lane"] != "personal":
        return "native:lane"
    if row["kind"] != "offer" and not (row["kind"] == "question" and relay_route(route)):
        return "native:kind"
    if _has_proposal(conn, offer_id) and approvals(conn, route) != "approve":
        return "native:proposal"
    return None


def _owns(conn, data) -> bool:
    """``conn`` is the store of exactly this data dir (never another profile's)."""
    from . import controls
    owner = controls._data_of(conn)
    try:
        return owner is not None and Path(owner).resolve() == Path(data).resolve()
    except OSError:
        return False


def _gate(conn, data: Path, now: datetime, route: NativeRoute) -> str | None:
    """Every send gate again at take time (read-only): mode, HOLD, service stop, planning firewall, Controls hours /
    DND / busy. ``None`` = open, else a fixed code."""
    from . import controls, sender
    try:
        if paths.load_config(data)["mode"] != "pilot":
            return "not_pilot"
    except paths.ConfigError:
        return "config_invalid"
    if paths.hold_path(data).exists() or controls.held_for_conn(conn, now):
        return "held"
    creds = sender.Credentials(token="", chat_id=route.chat_ref, channel=route.transport)
    if sender._service_stop_dir(creds, data) is not None:
        return "service_stop"
    why = sender._firewall_refusal(data)
    if why is not None:
        return why
    return controls.send_block(conn, now, surface="offer", kind="offer")


def _stopped_since(data: Path, at: str) -> bool:
    from . import phone
    try:
        return phone.before_stop(data, at)
    except Exception:  # noqa: BLE001 — unreadable STOP: treat the handoff as voided
        return True


def _idea_stopped(conn, data: Path, row, now: datetime) -> bool:
    """Issue #27: an overnight idea the user stopped while it waited (``prep_offers.stopped``)."""
    from . import prep_offers
    if row["trigger"] != prep_offers.TRIGGER:
        return False
    try:
        return prep_offers.stopped(conn, data, ref=row["item_ref"], source=row["item_source"], text=row["text"], now=now)
    except Exception:  # noqa: BLE001 — unreadable: treat the handoff as voided
        return True


def _lapse(conn, row, now: datetime, reason: str) -> None:
    """Known not handed off: delivery ``not_sent``, offer ``expired``, budget slot back. Runs inside the caller's
    write transaction; only a still-pending handoff changes."""
    from . import caps
    n = conn.execute("UPDATE deliveries SET status = 'not_sent', error = ?, onboarding = 0 WHERE id = ? AND "
                     "status = 'unconfirmed' AND error = ?", (reason[:80], row["did"], PENDING)).rowcount
    if not n:
        return
    conn.execute("UPDATE offers SET state = 'expired', state_reason = ?, updated_at = ? WHERE id = ? AND "
                 "state = 'unconfirmed'", (reason[:80], store.iso(now), row["oid"]))
    caps.release_unsent(conn, surface="offer", ref=row["tag"], now=now)


def _deadline(row) -> datetime:
    at = to_utc(datetime.fromisoformat(row["attempted_at"])) + NOTICE_TTL
    if row["expires_at"]:
        at = min(at, to_utc(datetime.fromisoformat(row["expires_at"])))
    return at


def take_notice(conn, *, data, now: datetime, route) -> str:
    """For the standalone notification job: :data:`NOTICE` when at least one pending handoff pinned to exactly this
    route was consumed now, else ``""``. One ``BEGIN IMMEDIATE`` transaction: concurrent jobs consume a handoff at
    most once. The handoffs are consumed before the caller prints, so a crash after the commit loses the notice
    (at most once, never twice). Never raises; any error is ``""`` with nothing consumed."""
    if not isinstance(route, NativeRoute) or now.tzinfo is None:
        return ""
    data = Path(data)
    if not _owns(conn, data):
        return ""
    try:
        conn.execute("BEGIN IMMEDIATE")
    except Exception:  # noqa: BLE001
        return ""
    try:
        out = _take(conn, data, now, route)
        conn.execute("COMMIT")
        return out
    except Exception as exc:  # noqa: BLE001 — fail closed: nothing consumed, nothing printed
        log.warning("ruby native notice refused: %s", type(exc).__name__)
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        return ""


def _take(conn, data: Path, now: datetime, route: NativeRoute) -> str:
    return NOTICE if take_rows(conn, data, now, route) else ""


def take_rows(conn, data: Path, now: datetime, route: NativeRoute, *, limit: int | None = None) -> list:
    """The consume step shared by :func:`take_notice` and host-mediated relays (``ruby.host_relay``): inside the
    caller's ``BEGIN IMMEDIATE`` transaction, lapse every pending handoff that can no longer go out and mark the live
    ones pinned to exactly ``route`` :data:`TAKEN` (at most ``limit``, oldest first; the rest stay pending). Returns the
    taken rows (``did``, ``oid``, ``tag`` ...)."""
    rows = conn.execute(
        "SELECT d.id did, d.transport, d.chat_id, d.attempted_at, o.id oid, o.tag, o.lane, o.kind, o.shadow, "
        "o.trigger, o.item_ref, o.item_source, o.state, o.expires_at, o.text FROM deliveries d JOIN offers o ON o.id = d.offer_id WHERE d.status = 'unconfirmed' "
        "AND d.error = ? AND d.transport LIKE 'native:%' ORDER BY d.id", (PENDING,)).fetchall()
    if not rows:
        return []
    current = is_current(route)
    live = []
    for r in rows:
        pinned = r["transport"] == route.transport and r["chat_id"] == route.chat_ref
        if to_utc(now) >= _deadline(r):
            _lapse(conn, r, now, "native:lapsed")
        elif (r["state"] != "unconfirmed" or r["lane"] != "personal" or r["shadow"]
              or r["kind"] != "offer" and not (r["kind"] == "question" and relay_route(route))):
            _lapse(conn, r, now, "native:ineligible")
        elif _stopped_since(data, r["attempted_at"]):
            _lapse(conn, r, now, "native:stopped")
        elif _idea_stopped(conn, data, r, now):
            _lapse(conn, r, now, "native:idea_stopped")
        elif current and not pinned:
            _lapse(conn, r, now, "native:target_changed")     # the selected target is another one now
        elif pinned and not current:
            _lapse(conn, r, now, "native:not_current")
        elif pinned:
            live.append(r)
    if not live:
        return []
    why = _gate(conn, data, now, route)
    if why is not None:
        for r in live:
            _lapse(conn, r, now, f"native:{why}")
        return []
    if not is_current(route):        # the selection again, right before the consume
        for r in live:
            _lapse(conn, r, now, "native:not_current")
        return []
    if any(_has_proposal(conn, r["oid"]) for r in live) and approvals(conn, route) != "approve":
        keep = []
        for r in live:            # #43: approvals turned off (or the Hands entry gone) since the claim: never handed
            if _has_proposal(conn, r["oid"]):
                _lapse(conn, r, now, "native:no_approval")
            else:
                keep.append(r)
        live = keep
    taken = []
    for r in live[:limit] if limit is not None else live:
        if conn.execute("UPDATE deliveries SET error = ? WHERE id = ? AND status = 'unconfirmed' AND error = ?",
                        (TAKEN, r["did"], PENDING)).rowcount:
            taken.append(r)
    return taken


def review(conn, *, data, now: datetime) -> list[str]:
    """For the local owner CLI: the private texts of the offers handed to a native notice that are still open
    (pending or taken, offer unconfirmed and unexpired), oldest first, as ``[<tag>] <text>``. Read-only."""
    if now.tzinfo is None or not _owns(conn, Path(data)):
        return []
    rows = conn.execute(
        "SELECT o.tag, o.text FROM deliveries d JOIN offers o ON o.id = d.offer_id WHERE d.transport LIKE 'native:%' "
        "AND d.status = 'unconfirmed' AND d.error IN (?, ?) AND o.state = 'unconfirmed' AND o.lane = 'personal' AND "
        "o.shadow = 0 AND (o.expires_at IS NULL OR o.expires_at > ?) ORDER BY d.id", (PENDING, TAKEN, store.iso(now)))
    return [f"[{r['tag']}] {r['text']}" for r in rows]
