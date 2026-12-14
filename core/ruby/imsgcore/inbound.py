"""Inbound: classify one ``imsg`` watch payload against the local binding and the ownership ledger. Stdlib only.

Field names are imsg 0.20.0's documented Message JSON (``docs/json.md``; ``RPCPayloads.swift`` adds ``chat_guid``,
``chat_identifier``, ``participants``, ``is_group`` to ``watch.subscribe`` payloads): ``id``, ``chat_id``, ``guid``,
``reply_to_guid`` (the inline-reply target resolved by imsg from ``thread_originator_guid`` / non-reaction
association, never the raw previous-row column), ``sender``, ``is_from_me``, ``text``, ``created_at``,
``is_reaction``, ``type`` (``edited`` / ``unsent`` mutations only).

Decisions (fail closed; anything unexpected is dropped):

- ``outgoing``  ``is_from_me`` in the bound chat -> may only reconcile one of OUR unconfirmed sends; never dispatched.
- ``dispatch``  a fresh, first-seen, text message from exactly the bound sender in exactly the bound 1:1 iMessage
  chat that is either a reply to a GUID this owner registered (``reply_to`` set), or a plain message when this owner
  is configured as the chat's plain owner (``reply_to`` None).
- ``reaction``  (Phase A) a fresh, first-seen tapback (``is_reaction`` with ``reacted_to_guid``, ``reaction_type``,
  ``is_reaction_add``; imsg 0.20.0 emits these only with ``include_reactions: true``) from exactly the bound sender in
  exactly the bound 1:1 chat, on a GUID this owner registered for this chat. It carries no text and is never
  ``dispatch``: the adapter forwards it only as a normalized ``gateway_platform_event``, so a tapback can never be a
  chat turn, a reply, a consent word or a command.
- ``drop``      everything else, with a fixed reason code (never the body). A tapback that is not provably this
  owner's (``reaction_unknown_target``, ``reaction_other_owner``, ``reaction_malformed``, ``own_reaction``) is dropped.

Service proof: an ``iMessage;-;`` chat GUID implies the service; an ``any;-;`` one does not (such a chat can carry
SMS), and the watch payload has no ``service`` field. So under an ``any;-;`` binding a ``dispatch`` decision is only
final after the caller's read-only ``message.send_status {guid}`` for that inbound GUID passes
:func:`service_verdict` (``ok``; ``iMessage`` or ``iMessageLite``); ``service_not_imessage`` / ``service_unknown``
(no row, no service, status unavailable) -> drop (fail closed). The caller classifies with ``record=False`` and calls
:func:`record_seen` only after the proof, so a transient ``service_unknown`` is not burned as first-seen.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from . import ledger

CLOCK_SKEW_S = 5


@dataclass
class Decision:
    action: str                 # dispatch | outgoing | drop
    reason: str | None = None
    guid: str | None = None
    rowid: int | None = None
    reply_to: str | None = None
    text: str | None = None
    recordable: bool = False    # reached the first-seen gate; with record=False the caller records via record_seen
    reaction_to: str | None = None      # reaction only: the owned GUID the tapback targets
    reaction_type: str | None = None    # reaction only: imsg's reaction_type (like, love, dislike, question, ...)
    reaction_add: bool | None = None    # reaction only: True add, False remove

    def __repr__(self) -> str:
        return f"Decision(action={self.action!r}, reason={self.reason!r}, bound={self.reply_to is not None})"


def _when(raw) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None


def classify(msg, cfg, conn, *, started_at: datetime, now: datetime, record: bool = True) -> Decision:
    if not isinstance(msg, dict):
        return Decision("drop", "malformed")
    guid, rowid = msg.get("guid"), msg.get("id")
    if not isinstance(guid, str) or not guid or not isinstance(rowid, int) or isinstance(rowid, bool):
        return Decision("drop", "malformed")
    if msg.get("type") is not None:
        return Decision("drop", "mutation", guid, rowid)          # edits / unsends are never new input
    if msg.get("chat_id") != cfg.chat_rowid or msg.get("chat_guid") != cfg.chat_guid:
        return Decision("drop", "other_chat", guid, rowid)
    if msg.get("is_group") is not False:
        return Decision("drop", "group", guid, rowid)
    reaction = bool(msg.get("is_reaction") or msg.get("reacted_to_guid"))
    if msg.get("is_from_me") is True:
        if reaction:
            return Decision("drop", "own_reaction", guid, rowid)
        return Decision("outgoing", None, guid, rowid, text=msg.get("text") if isinstance(msg.get("text"), str)
                        else None)
    if msg.get("is_from_me") is not False:
        return Decision("drop", "malformed", guid, rowid)
    if msg.get("sender") != cfg.allowed_sender:
        return Decision("drop", "other_sender", guid, rowid)
    created = _when(msg.get("created_at"))
    if created is None:
        return Decision("drop", "malformed", guid, rowid)
    if created < started_at - timedelta(seconds=CLOCK_SKEW_S) or \
            created < now - timedelta(seconds=cfg.max_event_age_s):
        return Decision("drop", "history", guid, rowid)           # never replay history as new consent
    if reaction:                                                  # tapbacks never become consent, text or a turn
        return _reaction(msg, cfg, conn, now, record, guid, rowid)
    text = msg.get("text")
    if not isinstance(text, str) or not text.strip():
        return Decision("drop", "no_text", guid, rowid)
    reply = msg.get("reply_to_guid")
    if reply is not None and (not isinstance(reply, str) or not reply):
        return Decision("drop", "malformed", guid, rowid)
    if reply:
        own = ledger.owner_of(conn, reply)
        if own is None:
            return _seen(conn, cfg, now, record, Decision("drop", "unknown_reply_target", guid, rowid))
        if own["owner"] != cfg.owner or own["chat_guid"] != cfg.chat_guid:
            return _seen(conn, cfg, now, record, Decision("drop", "other_owner", guid, rowid))
        return _seen(conn, cfg, now, record, Decision("dispatch", None, guid, rowid, reply_to=reply, text=text))
    if not cfg.plain_owner:
        return _seen(conn, cfg, now, record, Decision("drop", "plain_not_owned", guid, rowid))
    return _seen(conn, cfg, now, record, Decision("dispatch", None, guid, rowid, reply_to=None, text=text))


def _reaction(msg, cfg, conn, now, record: bool, guid, rowid) -> Decision:
    target, rtype, add = msg.get("reacted_to_guid"), msg.get("reaction_type"), msg.get("is_reaction_add")
    if not isinstance(target, str) or not target or not isinstance(rtype, str) or not rtype or len(rtype) > 32 \
            or not isinstance(add, bool):
        return Decision("drop", "reaction_malformed", guid, rowid)
    own = ledger.owner_of(conn, target)
    if own is None:
        return _seen(conn, cfg, now, record, Decision("drop", "reaction_unknown_target", guid, rowid))
    if own["owner"] != cfg.owner or own["chat_guid"] != cfg.chat_guid:
        return _seen(conn, cfg, now, record, Decision("drop", "reaction_other_owner", guid, rowid))
    return _seen(conn, cfg, now, record, Decision("reaction", None, guid, rowid, reaction_to=target,
                                                  reaction_type=rtype, reaction_add=add))


def needs_service_proof(cfg) -> bool:
    return cfg.chat_guid.startswith("any;-;")


def service_verdict(status) -> str:
    """``ok`` (iMessage row, not downgraded) | ``service_not_imessage`` | ``service_unknown``."""
    if not isinstance(status, dict) or not isinstance(status.get("status_fields"), dict):
        return "service_unknown"
    service = status.get("service")
    if not isinstance(service, str) or not service:
        return "service_unknown"
    if service not in ("iMessage", "iMessageLite") or status["status_fields"].get("was_downgraded") is True:
        return "service_not_imessage"
    return "ok"


def _seen(conn, cfg, now, record: bool, d: Decision) -> Decision:
    """Durable first-seen gate BEFORE dispatch: a duplicate / replayed GUID is dropped (at-most-once)."""
    d.recordable = True
    if record and not ledger.first_seen(conn, guid=d.guid, rowid=d.rowid, owner=cfg.owner, now=now):
        return Decision("drop", "duplicate", d.guid, d.rowid)
    if record:
        ledger.mark_inbound(conn, d.guid, "accepted" if d.action in ("dispatch", "reaction") else "dropped",
                            d.reason or ("reaction" if d.action == "reaction" else None))
        ledger.save_cursor(conn, cfg.owner, d.rowid, now)
    return d


def record_seen(conn, cfg, now: datetime, d: Decision) -> Decision:
    """Record a ``recordable`` decision (after the caller's service proof); may turn it into ``duplicate``."""
    return _seen(conn, cfg, now, True, d)


def adopt_outgoing(cfg, conn, *, guid: str, text: str | None, status: dict | None, now: datetime) -> dict | None:
    """An outgoing row seen on the watch stream resolves exactly one of this owner's ``unconfirmed`` intents when its
    exact content digest matches and read-only ``message.send_status`` proves an iMessage row. Never sends."""
    from .outbound import classify_status
    if not guid or not isinstance(text, str):
        return None
    dig = ledger.digest(cfg.owner, cfg.chat_guid, text)
    rows = [r for r in ledger.pending_unconfirmed(conn, cfg.owner, cfg.chat_guid, now, cfg.reconcile_window_s)
            if r["digest"] == dig and (r["guid"] in (None, guid))]
    if len(rows) != 1 or ledger.owner_of(conn, guid) is not None:
        return None
    verdict = classify_status(status)
    if verdict == "unknown":
        return None
    r = rows[0]
    if verdict == "refused_service":
        from .outbound import trip_service_stop
        trip_service_stop(cfg, now)                     # the stop is on disk before the ledger says so
    if verdict == "confirmed" and not ledger.register_owned(
            conn, guid=guid, owner=cfg.owner, chat_guid=cfg.chat_guid, intent_id=r["id"],
            correlation=r["correlation"], now=now):
        return None
    if not ledger.transition(conn, r["id"], verdict, now, guid=guid, reason="late_" + verdict[:20]):
        return None
    return {"intent_id": r["id"], "ref": r["ref"], "correlation": r["correlation"], "state": verdict, "guid": guid}
