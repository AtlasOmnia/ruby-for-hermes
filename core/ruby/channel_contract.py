"""Channel seam v1. Pure declarations/policy only: no settings, I/O, routing or authority.

Trusted adapters attest membership and outcomes. These objects are not accepted from a
model or a settings document. Callers classify text from its provenance, filter ineligible
items BEFORE composition, then re-check the exact current destination/permission at send.
Existing validators, model privacy, holds, quiet hours, budgets and receipt ledgers remain
mandatory. An allowed decision is not a send receipt and never grants reply authority.
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields

CONTRACT = "ruby-channel-contract/v1"


def _flags(value) -> None:
    if any(type(getattr(value, f.name)) is not bool for f in fields(value)):
        raise ValueError("policy flags require booleans")


@dataclass(frozen=True)
class ChannelCapabilities:
    """Minimum first; verified replies/reactions are extras. Off means unproved.

    private_chat is host-verified membership: only the confirmed user besides the bot.
    delivery_outcome distinguishes sent/not-sent/unknown; unknown never permits resending.
    local_only is reserved for the existing iMessage path, NOT granted by work permission.
    """
    private_chat: bool = False
    fixed_destination: bool = False
    confirmed_destination: bool = False
    full_text: bool = False
    delivery_outcome: bool = False
    verified_replies: bool = False
    reactions: bool = False
    local_only: bool = False

    def __post_init__(self):
        _flags(self)


@dataclass(frozen=True)
class ChannelIdentity:
    """Exact destination identity, not just a service name. Re-choosing increments generation.

    Adapters preserve the existing binding's profile/account/user/chat/scope identity.
    Never log this value; repr suppresses private fields. No credentials belong here.
    """
    platform: str
    profile: str = field(repr=False)
    account: str = field(repr=False)
    owner: str = field(repr=False)
    destination: str = field(repr=False)
    scope: str | None = field(default=None, repr=False)
    generation: int = 1

    def __post_init__(self):
        for name in ("platform", "profile", "account", "owner", "destination"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
                raise ValueError("invalid channel identity")
        if self.scope is not None and (not isinstance(self.scope, str) or not self.scope.strip()
                                      or any(ord(c) < 32 or ord(c) == 127 for c in self.scope)):
            raise ValueError("invalid channel scope")
        if type(self.generation) is not int or self.generation < 1:
            raise ValueError("invalid channel generation")


@dataclass(frozen=True)
class Channel:
    identity: ChannelIdentity
    capabilities: ChannelCapabilities
    current: bool = False

    def __post_init__(self):
        if not isinstance(self.identity, ChannelIdentity) or not isinstance(self.capabilities, ChannelCapabilities) or type(self.current) is not bool:
            raise ValueError("invalid channel")


@dataclass(frozen=True)
class WorkPermission:
    """Explicit per-destination permission, off by default. Disabled/changed means no send.

    i38 owns persistence and reviewed disclosure (service sees work text; employer rules
    may apply). Its adapter carries forward existing iMessage permission explicitly;
    this module never infers permission from a platform name or from connectivity.
    """
    identity: ChannelIdentity
    enabled: bool = False

    def __post_init__(self):
        if not isinstance(self.identity, ChannelIdentity) or type(self.enabled) is not bool:
            raise ValueError("invalid work permission")


@dataclass(frozen=True)
class TextPolicy:
    """Independent provenance flags; local-only must never be collapsed into work."""
    work: bool = False
    local_only: bool = False

    def __post_init__(self):
        _flags(self)


@dataclass(frozen=True)
class SendDecision:
    allowed: bool
    reason: str | None = None


def may_send(channel: Channel, text: TextPolicy, *, permission: WorkPermission | None = None,
             require_reply: bool = False) -> SendDecision:
    """May this provenance class use THIS current channel? No fallback or text inspection.

    require_reply is for interactive surfaces (day plans/approvals); a minimum one-way
    channel can still carry informational text. Verified replies are a prerequisite,
    not a substitute for receipt-bound sender/message checks at the approval consumer.
    A fixed notice is not full text and cannot stand in for this contract.
    """
    if not channel.current:
        return SendDecision(False, "channel:not_current")
    c = channel.capabilities
    for name, reason in (("private_chat", "not_private"), ("fixed_destination", "destination_unfixed"),
                         ("confirmed_destination", "destination_unconfirmed"), ("full_text", "full_text_required"),
                         ("delivery_outcome", "delivery_outcome_required")):
        if not getattr(c, name):
            return SendDecision(False, "channel:" + reason)
    if text.local_only and not c.local_only:
        return SendDecision(False, "channel:local_only")
    if text.work:
        if permission is None:
            return SendDecision(False, "channel:work_permission_required")
        if not permission.enabled:
            return SendDecision(False, "channel:work_not_permitted")
        if permission.identity != channel.identity:
            return SendDecision(False, "channel:work_destination_changed")
    if require_reply and not c.verified_replies:
        return SendDecision(False, "channel:verified_replies_required")
    return SendDecision(True)
