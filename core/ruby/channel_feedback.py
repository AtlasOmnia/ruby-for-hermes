"""Verified feedback from a private personal channel (``ruby.channel_adapter``): a reply to Ruby's own message ->
one feedback label, nothing else.

Input is the gateway's normalized inbound event (Hermes ``MessageEvent``: ``source`` = ``SessionSource`` with
``platform``, ``chat_id``, ``chat_type``, ``user_id``, ``is_bot``, ``scope_id``, ``profile``; plus ``message_id``,
``reply_to_message_id``, ``text``, ``internal``). Nothing in the text authenticates anything. A reply is accepted
only when every one of these holds against the :class:`~ruby.channel_adapter.Binding` and the injected
:class:`~ruby.channel_adapter.HostGateway`:

- same platform, same profile (event route or the active host profile), same bot account alias;
- ``chat_type == "dm"``, no bot author, the bound scope (no guild / workspace for Discord), the bound chat and the
  bound owner user id; not an internal synthetic event; a message id of its own;
- the current setup choice still resolves with the ``feedback`` feature (``notify`` alone grants no feedback) and the
  platform is still connected; the binding is not revoked;
- it replies to a confirmed receipt anchor under this binding's fingerprint, within
  :data:`~ruby.channel_adapter.FEEDBACK_WINDOW`; the inbound message id has not been consumed (replay) and is not one
  of Ruby's own anchors (echo).

Vocabulary: a keyboard emoji or explicit assessment (``ruby.feedback.reply_rating``), or "too much" / "too many" / "too often"
(``ruby.feedback.TOO_MUCH`` -> ``not_useful``). Consent, apply, undo, handling, day-plan and phone-control words
are refused as ``no_authority``: this channel never approves, applies, undoes, mutes, pauses or marks anything.
Other text is ``not_feedback`` (not consumed). The label is written with ``store.set_feedback(source="reply")`` only
when the receipt's ``delivery:<id>`` row in Ruby's store is a confirmed, non-shadow delivery on the same platform,
chat and message id.

W5 wiring: production replies enter only through :func:`record_admitted` (``feedback.record_channel_reply``), which
takes an :class:`AdmittedReply` built by :class:`InboundNotes` from the pre-auth note and the post-admission payload,
and additionally re-checks private membership. :func:`verify_reply` / :func:`record_reply` stay the inner checks.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from types import SimpleNamespace

from . import feedback, phone, store
from .channel_adapter import FEEDBACK_WINDOW, Binding, HostGateway, Ledger, resolve_channel
from .schedule import to_utc

MAX_REPLY = 200
CONTROL_WORDS = (frozenset(feedback.APPLY_WORDS) | frozenset(feedback.UNDO_WORDS) | frozenset(feedback.HANDLING_WORDS)
                 | frozenset({"yes", "y", "yes please", "ok", "okay", "sure", "approve", "confirm", "do that",
                              "go ahead", "no", "deny", "decline", "cancel", "skip", "later", "tomorrow", "+30",
                              "stop", "resume", "mute", "unmute"}))
CONTROL_HEADS = frozenset({"approve", "confirm", "go", "undo", "pause", "stop", "resume", "mute", "deny", "decline",
                           "cancel", "skip"})


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str | None = None
    label: str | None = None
    reaction: str | None = None
    receipt_id: int | None = None
    ref: str | None = None
    inbound_id: str | None = None


def classify(text) -> tuple[str, str | None, str | None]:
    """-> (``label`` | ``control`` | ``not_feedback``, label, reaction)."""
    raw = str(text or "").strip()
    if not raw or len(raw) > MAX_REPLY:
        return "not_feedback", None, None
    norm = feedback._norm_reply(raw)
    if phone.parse(raw) is not None or norm in CONTROL_WORDS or norm.split(" ", 1)[0] in CONTROL_HEADS:
        return "control", None, None
    if norm in feedback.TOO_MUCH:
        return "label", "not_useful", "too much"
    rating = feedback.reply_rating(text)
    if rating is not None:
        return "label", rating[0], rating[1]
    return "not_feedback", None, None


def _no(reason: str) -> Verdict:
    return Verdict(False, reason)


def _s(value) -> str | None:
    return None if value is None else str(value)


def verify_reply(ledger: Ledger, capability, inventory, binding: Binding, event, *, now: datetime) -> Verdict:
    """Pure check (reads the ledger, writes nothing)."""
    if not isinstance(capability, HostGateway):
        return _no("capability_unreviewed")
    if not isinstance(binding, Binding):
        return _no("invalid_binding")
    src = getattr(event, "source", None)
    if src is None or getattr(event, "internal", False):
        return _no("internal")
    platform = getattr(getattr(src, "platform", None), "value", getattr(src, "platform", None))
    if platform != binding.platform:
        return _no("wrong_platform")
    routed = getattr(src, "profile", None)
    if capability.profile != binding.profile or (routed is not None and routed != binding.profile):
        return _no("wrong_profile")
    if capability.accounts.get(binding.platform) != binding.account:
        return _no("wrong_account")
    if getattr(src, "is_bot", True) is not False:
        return _no("bot")
    if getattr(src, "chat_type", None) != "dm":
        return _no("not_private")
    scope = getattr(src, "scope_id", None) or getattr(src, "guild_id", None)
    if _s(scope) != binding.scope:
        return _no("scope")
    if _s(getattr(src, "chat_id", None)) != binding.destination:
        return _no("wrong_chat")
    if _s(getattr(src, "user_id", None)) != binding.owner_id:
        return _no("wrong_sender")
    inbound = _s(getattr(event, "message_id", None))
    if not inbound:
        return _no("no_message_id")
    if resolve_channel(inventory, binding, "feedback") is None:
        return _no("feedback_not_selected" if resolve_channel(inventory, binding, "notify") else "channel_unavailable")
    if not capability.is_connected(binding.platform):
        return _no("channel_unavailable")
    try:
        if ledger.is_revoked(binding):
            return _no("revoked")
        if ledger.is_anchor(binding, inbound):
            return _no("echo")
        target = _s(getattr(event, "reply_to_message_id", None))
        row = ledger.receipt(binding, target) if target else None
        if row is None:
            return _no("no_receipt")
        if to_utc(datetime.fromisoformat(row["sent_at"])) + FEEDBACK_WINDOW < to_utc(now):
            return _no("expired")
        if ledger.is_consumed(binding, inbound):
            return _no("replay")
    except Exception:  # noqa: BLE001 — ledger unreadable: fail closed
        return _no("ledger_unavailable")
    kind, label, reaction = classify(getattr(event, "text", None))
    if kind == "control":
        return _no("no_authority")
    if kind != "label":
        return _no("not_feedback")
    return Verdict(True, None, label, reaction, row["id"], row["ref"], inbound)


def record_reply(ledger: Ledger, conn, capability, inventory, binding: Binding, event, *, now: datetime) -> dict | None:
    """Verify, bind to Ruby's own delivery row, consume the inbound id once, write one label. ``None`` otherwise."""
    v = verify_reply(ledger, capability, inventory, binding, event, now=now)
    if not v.ok:
        return None
    kind, _, did = str(v.ref).partition(":")
    if kind != "delivery" or not did.isdigit():
        return None
    row = conn.execute("SELECT d.offer_id, d.message_ref FROM deliveries d JOIN offers o ON o.id = d.offer_id "
                       "WHERE d.id = ? AND d.status = 'confirmed' AND d.transport = ? AND d.chat_id = ? "
                       "AND o.shadow = 0", (int(did), binding.platform, binding.destination)).fetchone()
    if row is None or row["message_ref"] not in ledger.anchors(v.receipt_id):
        return None
    if not ledger.consume(binding, v.inbound_id, v.receipt_id, v.label, now):
        return None
    store.set_feedback(conn, row["offer_id"], v.label, now, reaction=v.reaction, source="reply")
    return {"target": "offer", "offer_id": row["offer_id"], "label": v.label, "platform": binding.platform}


# ---------- W5: admitted replies only (``feedback.record_channel_reply``) ----------
#
# Hermes' ``pre_gateway_dispatch`` runs BEFORE auth on the messaging path and is the only hook that carries
# ``reply_to_message_id`` (and ``is_bot``); ``post_gateway_admission`` runs after auth, bot admission and routing but
# passes only ``platform``, ``source.to_dict()``, ``message_id`` and ``text``. So the pre-auth hook may only take a
# bounded in-memory note (never a label, never durable), and a label needs the admitted payload to match that note
# exactly. A missing, expired, duplicated-with-different-content or non-matching note refuses.

NOTE_TTL = timedelta(minutes=10)
NOTE_LIMIT = 256
_AMBIGUOUS = "ambiguous"
_SEAL = object()


def _platform_of(src) -> str | None:
    p = getattr(src, "platform", None)
    return _s(getattr(p, "value", p))


def _snapshot(event):
    """-> ``None`` (not a private-DM candidate: nothing noted), :data:`_AMBIGUOUS`, or the noted tuple."""
    src = getattr(event, "source", None)
    if src is None or getattr(event, "internal", False) is not False:
        return None
    if getattr(src, "chat_type", None) != "dm":
        return None
    flags = (getattr(src, "thread_id", None), getattr(src, "parent_chat_id", None), getattr(src, "chat_id_alt", None),
             getattr(src, "detached_route", None))
    if (any(flags) or getattr(src, "role_authorized", False) is not False
            or getattr(src, "shared_session", False) is not False
            or getattr(src, "delivered_via_upstream_relay", False) is not False
            or getattr(src, "profile_route_rejected", False) is not False
            or getattr(src, "is_bot", None) is not False or not getattr(src, "user_id", None)):
        return _AMBIGUOUS
    scope, guild = _s(getattr(src, "scope_id", None)), _s(getattr(src, "guild_id", None))
    if scope is not None and guild is not None and scope != guild:
        return _AMBIGUOUS
    text = getattr(event, "text", None)
    if not isinstance(text, str):
        return _AMBIGUOUS
    return (_platform_of(src), _s(src.chat_id), "dm", _s(src.user_id), scope or guild, _s(getattr(src, "profile", None)),
            _s(getattr(event, "reply_to_message_id", None)), text)


@dataclass(frozen=True)
class AdmittedReply:
    """A private reply the gateway admitted after auth, matched to its pre-auth note. Only
    :meth:`InboundNotes.admit` makes one."""
    platform: str
    chat_id: str
    chat_type: str
    user_id: str
    scope: str | None
    profile: str | None
    message_id: str
    reply_to: str | None
    text: str
    _seal: object = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        if self._seal is not _SEAL:
            raise ValueError("admitted replies come only from InboundNotes.admit")

    def __repr__(self) -> str:
        return f"AdmittedReply(platform={self.platform!r})"

    @property
    def event(self):
        src = SimpleNamespace(platform=self.platform, chat_id=self.chat_id, chat_type=self.chat_type,
                              user_id=self.user_id, is_bot=False, scope_id=self.scope, profile=self.profile)
        return SimpleNamespace(source=src, message_id=self.message_id, reply_to_message_id=self.reply_to,
                               text=self.text, internal=False)


class InboundNotes:
    """Bounded in-memory notes taken in ``pre_gateway_dispatch``. Holds no store handle and writes nothing."""

    def __init__(self, *, limit: int = NOTE_LIMIT, ttl: timedelta = NOTE_TTL):
        self._notes: OrderedDict = OrderedDict()
        self._limit, self._ttl = int(limit), ttl

    def __len__(self) -> int:
        return len(self._notes)

    def note(self, event, *, now: datetime) -> None:
        """Pre-auth: remember a private DM's reply anchor. Returns ``None`` (the hook never dispatches anything)."""
        snap = _snapshot(event)
        mid = _s(getattr(event, "message_id", None))
        if snap is None or not mid:
            return None
        platform = snap[0] if snap is not _AMBIGUOUS else _platform_of(getattr(event, "source", None))
        key = (platform, mid)
        prev = self._notes.pop(key, None)
        if prev is not None and prev[1] != snap:
            snap = _AMBIGUOUS                      # two different events claim one message id
        self._notes[key] = (to_utc(now), snap)
        while len(self._notes) > self._limit:
            self._notes.popitem(last=False)
        return None

    def admit(self, *, platform, source, message_id, text, now: datetime):
        """Post-admission payload -> :class:`AdmittedReply`, or ``not_noted`` / ``ambiguous``. One admission per
        note."""
        key = (_s(platform), _s(message_id))
        entry = self._notes.pop(key, None)
        if entry is None or not isinstance(source, dict) or entry[0] + self._ttl < to_utc(now):
            return "not_noted"
        snap = entry[1]
        if snap is _AMBIGUOUS:
            return _AMBIGUOUS
        plat, chat, chat_type, user, scope, profile, reply_to, noted_text = snap
        routed = _s(source.get("profile"))
        if (_s(source.get("platform", plat)) != plat or _s(source.get("chat_id")) != chat
                or source.get("chat_type") != chat_type or _s(source.get("user_id")) != user
                or _s(source.get("scope_id") or source.get("guild_id")) != scope
                or any(source.get(k) for k in ("thread_id", "parent_chat_id", "chat_id_alt", "shared_session"))
                or (profile is not None and routed != profile)
                or (source.get("message_id") is not None and _s(source.get("message_id")) != key[1])
                or text != noted_text):
            return _AMBIGUOUS
        return AdmittedReply(platform=plat, chat_id=chat, chat_type=chat_type, user_id=user, scope=scope,
                             profile=routed if profile is None else profile, message_id=key[1], reply_to=reply_to,
                             text=noted_text, _seal=_SEAL)


def gateway_route(data, host) -> tuple[object | None, str | None]:
    """W7: the user's selected private channel for the gateway hooks -> ``(ChannelRoute, None)`` or ``(None, code)``.

    ``host`` is the trusted in-process ``provider_runtime.RuntimeHost`` the Ruby package's host module builds; only its
    ``inventory`` and ``channels`` are used (model and task capabilities are dropped, so nothing else is resolved or
    built here). The route comes from the same ``provider_runtime.resolve`` the tick uses: a saved ``messages`` choice
    that is not usable right now is refused with its content-free code, never replaced. Codes: ``no_host``,
    ``host_unreviewed``, ``providers_invalid``, ``not_selected`` (no saved messages choice), or the runtime's refusal
    (``unavailable``, ``host_capability_missing``, ``binding_missing`` ...)."""
    import dataclasses
    from pathlib import Path

    from . import provider_runtime
    if host is None:
        return None, "no_host"
    if not isinstance(host, provider_runtime.RuntimeHost):
        return None, "host_unreviewed"
    try:
        rt = provider_runtime.resolve(Path(data), dataclasses.replace(host, model=None, tasks=None))
    except Exception:  # noqa: BLE001 — unreadable or unsafe settings select nothing
        return None, "providers_invalid"
    if "messages" not in rt.saved:
        return None, "not_selected"
    if rt.channel_route is None:
        return None, rt.refused.get("messages", "unavailable")
    return rt.channel_route, None


def record_admitted(route, conn, admitted, *, now: datetime) -> tuple[dict | None, str | None]:
    """An admitted reply on the wired route -> ``(label result, None)`` or ``(None, reason)``. Re-checks identity,
    choice, connection, revocation, receipt, replay, private membership and Ruby's own delivery row."""
    from .channel_adapter import ChannelRoute, private_membership
    if not isinstance(route, ChannelRoute):
        return None, "channel_unreviewed"
    if not isinstance(admitted, AdmittedReply):
        return None, "pre_auth"
    try:
        ledger = Ledger(route.ledger_path)
    except Exception:  # noqa: BLE001
        return None, "ledger_unavailable"
    try:
        ev = admitted.event
        v = verify_reply(ledger, route.gateway, route.inventory, route.binding, ev, now=now)
        if not v.ok:
            return None, v.reason
        why = private_membership(route.gateway, route.binding)
        if why is not None:
            return None, why
        out = record_reply(ledger, conn, route.gateway, route.inventory, route.binding, ev, now=now)
        return (out, None) if out is not None else (None, "receipt_mismatch")
    finally:
        ledger.close()
