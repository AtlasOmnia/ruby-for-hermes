"""Who may ask Ruby Spaces for what, and when nothing may happen at all.

Identity comes only from the trusted :class:`ruby.spaces.contract.Context`. Nothing here reads a request, guesses an
owner from a first caller or raises a caller's rights. Refusals are fixed codes without private text.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone
from pathlib import Path

from ..hands import authority
from .contract import Context

ACTORS = frozenset({"operator", "desktop", "web", "session", "tick"})
OPERATOR_OPS = frozenset({"enable", "disable", "grant", "revoke", "owner"})
USER_OPS = frozenset({"status", "list", "show", "export", "preview", "confirm", "cancel"})
FIRST_OPS = frozenset({"first_preview", "first_confirm", "first_cancel"})
ALLOWED = {"operator": OPERATOR_OPS | USER_OPS, "desktop": USER_OPS | FIRST_OPS,
           "web": USER_OPS, "tick": frozenset({"tick"})}
MAX_NOW = 253_402_300_799      # 9999-12-31, the last second ``datetime`` can hold


class Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def check_context(ctx) -> None:
    ok = (isinstance(ctx, Context) and isinstance(ctx.data, Path) and ctx.data.is_absolute()
          and isinstance(ctx.actor, str) and ctx.actor in ACTORS and callable(ctx.clock)
          and all(isinstance(v, str) and v.strip() and len(v) <= 1024 for v in (ctx.caller, ctx.session, ctx.event)))
    if not ok:
        raise Refused("invalid_context")


def check_actor(ctx: Context, op: str) -> None:
    if ctx.actor == "session":     # the host cannot yet prove who sent a chat command
        raise Refused("session_unverified")
    if op not in ALLOWED[ctx.actor]:
        raise Refused("forbidden")


def now(ctx: Context) -> int:
    value = ctx.clock()
    if type(value) is not int or not 0 < value <= MAX_NOW:
        raise Refused("invalid_context")
    return value


def checked_review_file(path: Path) -> bool:
    """Recognize an owned epoch for archival, refusing malformed or missing state."""
    from .. import review_epoch
    if path.name != review_epoch.FILE_NAME:
        return False
    try:
        if review_epoch._load(path.parent) is None:
            raise Refused("unsafe_storage")
    except review_epoch.UnsafeEpoch:
        raise Refused("unsafe_storage") from None
    return True


def gate(data: Path, at: int) -> str:
    """The id of the last STOP ("" when there was none). Raises ``held`` under a HOLD or an unreadable STOP."""
    if authority.hold_state(data, datetime.fromtimestamp(at, timezone.utc))[0]:
        raise Refused("held")
    # An expired UI pause can still cover a longer phone HOLD until the next tick.
    from .. import review_epoch
    try:
        review_epoch.require_unheld(data, at)
    except review_epoch.ActiveHold:
        raise Refused("held") from None
    stop = authority.read_stop(data)
    return stop["stop_id"] if stop else ""


def review_binding(data: Path, at: int, *, issue: bool = False) -> str | None:
    """What a review or a proposal ticket is tied to: the last STOP and the pauses Ruby has been through
    (:mod:`ruby.review_epoch`). None when none was ever issued here, which matches nothing. Only ``issue``, inside a
    fenced change, may create what it needs. Queued news work is tied to :func:`gate` alone."""
    stop = gate(data, at)
    from .. import review_epoch                    # only reviews and tickets depend on it
    try:
        return review_epoch.binding(data, at, stop, issue=issue)
    except review_epoch.ActiveHold:
        raise Refused("held") from None
    except review_epoch.UnsafeEpoch:
        raise Refused("unsafe_storage") from None


def first_binding(ctx: Context, at: int, token: str, event: str, expires: int, change: dict) -> str:
    """Before a store exists, there can be no .review-epoch. Every supported HOLD publication/lift changes
    the workspace directory's write generation, including a whole pause between requests. Conservatively
    expire on unrelated directory writes too. Never rely on wall-clock timestamps or inode reuse alone.
    The digest checks continuity; authority comes from the parent's one-use, holder-bound review.
    """
    from . import storage
    check_actor(ctx, "first_preview")
    site = storage.first_site(ctx.data)
    stop = gate(ctx.data, at)
    return digest(["first/v1", site, stop, holder(ctx), token, event, expires, change])


def held(data: Path, at: int, check=gate) -> bool:
    """Whether ``check`` (:func:`gate` or :func:`review_binding`) refuses with ``held``. For a late cleanup to ask again
    inside its own fenced change; any other refusal passes through."""
    try:
        check(data, at)
    except Refused as exc:
        if exc.code != "held":
            raise
        return True
    return False


def owner_digest(identity) -> str:
    """The stored form of a login: the same digest Ruby Controls computes for a signed-in dashboard session."""
    if (type(identity) is not list or len(identity) != 4
            or not all(type(part) is str and len(part) <= 1024 for part in identity)
            or not identity[0].strip() or not identity[3].strip()):
        raise Refused("invalid_identity")
    return hashlib.sha256(json.dumps(["session", *identity]).encode("utf-8")).hexdigest()


def authorize(ctx: Context, store, *, need_enabled: bool = True) -> None:
    """``store`` is the current settings row, or None when Spaces was never enabled."""
    refusal = access_error(ctx, store, need_enabled=need_enabled)
    if refusal:
        raise Refused(refusal)


def access_error(ctx: Context, store, *, need_enabled: bool = True) -> str | None:
    """Also used to determine who may fence a page check before surfacing any denial."""
    if ctx.actor == "web":
        owner = store["owner"] if store is not None else None
        if owner is None or not hmac.compare_digest(owner.encode(), ctx.caller.encode("utf-8", "replace")):
            return "not_enrolled"
    if need_enabled and (store is None or not store["enabled"]):
        return "disabled"
    return None


def holder(ctx: Context) -> str:
    """Binds a review to the person, surface and session that asked for it, without storing them."""
    return digest([ctx.actor, ctx.caller, ctx.session])


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value).encode("utf-8")).hexdigest()
