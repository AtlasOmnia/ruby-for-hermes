"""Provider-neutral final-mile delivery to one private personal chat through a reviewed Hermes gateway capability.

This is NOT a send path of its own. It runs only after Ruby's existing gates (lane validator, HOLD, mode, quiet
hours, global budget, ``store.claim_send``, service stop, planning firewall), exactly where ``sender.send_text``
would make its one transport attempt today. It adds no rights: one attempt, no retry, no fallback to any other
channel, no approvals, no commands.

Binding. A :class:`Binding` names one destination for one audience: the setup choice alias (``provider_choices``
role ``messages``), the gateway platform, the Hermes profile, the bot account alias the gateway serves that platform
with, the owner's user id, the private chat id, the platform scope (``None`` for a Discord DM; the homeserver for
Matrix, whose ``SessionSource.scope_id`` is always the server) and a generation. Its fingerprint covers every field,
so re-pointing an alias, swapping the account or re-choosing after a revocation never revives an old receipt.
Only ``audience="personal"`` and only the platforms in :data:`REVIEWED_PLATFORMS` are accepted; Telegram and iMessage
keep their dedicated paths in ``ruby.sender``; work suites (Slack, Teams, Mattermost, Google Chat, Graph), SMS, email,
webhooks, API server, relay and anything unknown are refused.

Host capability. :class:`HostGateway` is built in memory by reviewed host code: the active profile, the account alias
per connected platform, a ``connected()`` callable (the gateway's current ``get_connected_platforms``) and a
synchronous ``send(platform, chat_id, content, metadata)`` returning a Hermes ``SendResult``-shaped object
(``success``, ``message_id``, ``error_kind``, ``continuation_message_ids``). Strings from configuration are never
callables here; an object that is not a ``HostGateway`` is refused.

Receipts. A private SQLite ledger (0600 in a 0700 directory) holds the send intent *before* the call and, after a
``success`` with a real message id, the receipt anchors (message id and continuation ids) under the binding
fingerprint. A ``success`` without a message id (Hermes' Signal adapter today) is ``unconfirmed`` with no receipt:
nothing can ever bind feedback to it. ``raw_response`` is never read.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Mapping

from . import provider_choices
from .schedule import to_utc

REVIEWED_PLATFORMS = frozenset({"discord", "matrix", "signal"})   # DM semantics inspected in the installed gateway
FEEDBACK_WINDOW = timedelta(days=7)
MAX_TEXT = 4096
HELD_WORK = "held:work_imessage_only"   # same code as ruby.sender: WORK-derived text never leaves through here
SEND_ERROR_KINDS = frozenset({"too_long", "bad_format", "forbidden", "not_found", "rate_limited", "transient",
                              "unknown"})
_LABEL = re.compile(r"[a-z0-9][a-z0-9_.-]{0,79}")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def _ident(value, what: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 256 or _CTRL.search(value):
        raise ValueError(f"invalid {what}")
    return value


@dataclass(frozen=True)
class Binding:
    key: str
    platform: str
    profile: str
    account: str
    owner_id: str
    destination: str
    scope: str | None = None
    audience: str = "personal"
    generation: int = 1

    def __post_init__(self):
        if not isinstance(self.key, str) or not _LABEL.fullmatch(self.key):
            raise ValueError("invalid channel alias")
        if self.platform not in REVIEWED_PLATFORMS:
            raise ValueError("platform not reviewed for private personal delivery")
        if self.audience != "personal":
            raise ValueError("only a private personal audience is allowed")
        for name in ("profile", "account", "owner_id", "destination"):
            _ident(getattr(self, name), name)
        if self.scope is not None:
            _ident(self.scope, "scope")
        if not isinstance(self.generation, int) or isinstance(self.generation, bool) or self.generation < 1:
            raise ValueError("invalid generation")

    @property
    def fingerprint(self) -> str:
        doc = [self.key, self.platform, self.profile, self.account, self.owner_id, self.destination, self.scope,
               self.audience, self.generation]
        return hashlib.sha256(json.dumps(doc, ensure_ascii=False).encode()).hexdigest()

    def __repr__(self) -> str:   # identities stay out of logs and reprs
        return f"Binding(key={self.key!r}, platform={self.platform!r}, generation={self.generation})"

    __str__ = __repr__


@dataclass(frozen=True)
class HostGateway:
    profile: str
    accounts: Mapping[str, str]
    connected: Callable[[], Any] = field(repr=False)
    send: Callable[..., Any] = field(repr=False)
    # W5: synchronous ``members(platform, chat_id)`` -> the user ids in that chat other than the bot itself. Required
    # by the wired path (:func:`deliver`, ``channel_feedback.record_admitted``); ``None`` = membership unavailable.
    members: Callable[[str, str], Any] | None = field(default=None, repr=False)

    def __post_init__(self):
        _ident(self.profile, "profile")
        if not callable(self.connected) or not callable(self.send) or not isinstance(self.accounts, Mapping):
            raise ValueError("host capability must be injected in memory")
        if self.members is not None and not callable(self.members):
            raise ValueError("host capability must be injected in memory")
        accounts = {}
        for k, v in self.accounts.items():
            accounts[_ident(k, "platform")] = _ident(v, "account")
        object.__setattr__(self, "accounts", MappingProxyType(accounts))

    def is_connected(self, platform: str) -> bool:
        try:
            return platform in {getattr(p, "value", p) for p in self.connected()}
        except Exception:  # noqa: BLE001 — an inventory that cannot be read is unavailable
            return False


@dataclass(frozen=True)
class ChannelResult:
    """Mirrors ``ruby.sender.SendResult`` so the parent can map it 1:1 (``state``: confirmed / unconfirmed /
    refused / held)."""
    confirmed: bool
    state: str
    reason: str | None = None
    message_id: str | None = None
    chat_id: str | None = field(default=None, repr=False)
    expected_chat_id: str | None = field(default=None, repr=False)
    transport: str | None = None
    ref: str | None = None


def _iso(dt: datetime) -> str:
    if not isinstance(dt, datetime) or dt.tzinfo is None:
        raise ValueError("aware time required")
    return to_utc(dt).isoformat()


class Ledger:
    """Receipts, consumed replies and revocations for private channels. One file, owner-only."""

    def __init__(self, path: Path):
        path = Path(path)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        if not path.exists():
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        os.chmod(path, 0o600)
        self.conn = sqlite3.connect(str(path), isolation_level=None, timeout=5)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS receipts (
                id INTEGER PRIMARY KEY, fingerprint TEXT NOT NULL, ref TEXT NOT NULL UNIQUE,
                state TEXT NOT NULL CHECK (state IN ('claimed','confirmed','unconfirmed')),
                reason TEXT, claimed_at TEXT NOT NULL, sent_at TEXT);
            CREATE TABLE IF NOT EXISTS anchors (
                fingerprint TEXT NOT NULL, message_id TEXT NOT NULL, receipt_id INTEGER NOT NULL,
                PRIMARY KEY (fingerprint, message_id));
            CREATE TABLE IF NOT EXISTS consumed (
                fingerprint TEXT NOT NULL, inbound_id TEXT NOT NULL, receipt_id INTEGER NOT NULL,
                label TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (fingerprint, inbound_id));
            CREATE TABLE IF NOT EXISTS revoked (fingerprint TEXT PRIMARY KEY, at TEXT NOT NULL);
        """)

    def close(self) -> None:
        self.conn.close()

    def revoke(self, binding: Binding, *, now: datetime) -> None:
        self.conn.execute("INSERT OR IGNORE INTO revoked(fingerprint, at) VALUES (?, ?)",
                          (binding.fingerprint, _iso(now)))

    def is_revoked(self, binding: Binding) -> bool:
        return self.conn.execute("SELECT 1 FROM revoked WHERE fingerprint = ?",
                                 (binding.fingerprint,)).fetchone() is not None

    def claim(self, binding: Binding, ref: str, now: datetime) -> int:
        self.prune(now)
        return self.conn.execute("INSERT INTO receipts(fingerprint, ref, state, claimed_at) VALUES (?,?,'claimed',?)",
                                 (binding.fingerprint, ref, _iso(now))).lastrowid

    def finish(self, rid: int, now: datetime, *, anchors=(), reason: str | None = None,
               keep_uncertain: bool = False) -> None:
        fp = self.conn.execute("SELECT fingerprint FROM receipts WHERE id = ?", (rid,)).fetchone()["fingerprint"]
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            # Minimum full-text routes retain an uncertain intent indefinitely: pruning a
            # maybe-sent ref would turn a later attempt into a duplicate message.
            state = "confirmed" if anchors else "claimed" if keep_uncertain else "unconfirmed"
            self.conn.execute("UPDATE receipts SET state = ?, reason = ?, sent_at = ? WHERE id = ? AND state = "
                              "'claimed'", (state, reason, _iso(now), rid))
            for mid in anchors:
                self.conn.execute("INSERT INTO anchors(fingerprint, message_id, receipt_id) VALUES (?,?,?)",
                                  (fp, mid, rid))
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def receipt(self, binding: Binding, message_id: str):
        return self.conn.execute(
            "SELECT r.id, r.ref, r.sent_at FROM anchors a JOIN receipts r ON r.id = a.receipt_id "
            "WHERE a.fingerprint = ? AND a.message_id = ? AND r.state = 'confirmed' AND r.fingerprint = ?",
            (binding.fingerprint, message_id, binding.fingerprint)).fetchone()

    def anchors(self, rid: int) -> set[str]:
        return {r[0] for r in self.conn.execute("SELECT message_id FROM anchors WHERE receipt_id = ?", (rid,))}

    def is_anchor(self, binding: Binding, message_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM anchors WHERE fingerprint = ? AND message_id = ?",
                                 (binding.fingerprint, message_id)).fetchone() is not None

    def is_consumed(self, binding: Binding, inbound_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM consumed WHERE fingerprint = ? AND inbound_id = ?",
                                 (binding.fingerprint, inbound_id)).fetchone() is not None

    def consume(self, binding: Binding, inbound_id: str, rid: int, label: str, now: datetime) -> bool:
        try:
            self.conn.execute("INSERT INTO consumed(fingerprint, inbound_id, receipt_id, label, at) VALUES (?,?,?,?,?)",
                              (binding.fingerprint, inbound_id, rid, label, _iso(now)))
        except sqlite3.IntegrityError:
            return False
        return True

    def prune(self, now: datetime) -> None:
        """Bounded: receipts (and their anchors / consumed replies) past twice the feedback window go. A reply to a
        pruned receipt is ``no_receipt``, never accepted. Revocations are kept."""
        cut = _iso(now - 2 * FEEDBACK_WINDOW)
        old = "SELECT id FROM receipts WHERE COALESCE(sent_at, claimed_at) < ? AND state != 'claimed'"
        self.conn.execute(f"DELETE FROM anchors WHERE receipt_id IN ({old})", (cut,))
        self.conn.execute(f"DELETE FROM consumed WHERE receipt_id IN ({old})", (cut,))
        self.conn.execute(f"DELETE FROM receipts WHERE id IN ({old})", (cut,))


def resolve_channel(inventory, binding: Binding, feature: str):
    """The current setup choice for this alias, or ``None``. A choice that now names another platform is no choice."""
    try:
        adapter = provider_choices.resolve(inventory, role="messages", key=binding.key, feature=feature)
    except ValueError:
        return None
    return adapter if adapter.binding == binding.platform else None


def _refused(reason: str, binding=None, ref=None, state: str = "refused") -> ChannelResult:
    return ChannelResult(False, state, reason=reason, transport=getattr(binding, "platform", None), ref=ref)


def send_private(ledger: Ledger, capability, inventory, binding: Binding, text: str, *, ref: str, now: datetime,
                 work: bool = False, membership: bool = False) -> ChannelResult:
    """One attempt to the bound private chat. Call only after Ruby's existing gates and claim; ``ref`` is the claim
    (``delivery:<id>``). Never raises for transport failures; reasons are fixed codes, never exception text.
    ``membership`` (W5, set by :func:`deliver`): the host must also attest, right before the claim, that the bound
    chat holds exactly the owner (:func:`private_membership`)."""
    if not isinstance(capability, HostGateway):
        return _refused("capability_unreviewed", binding, ref)
    if not isinstance(binding, Binding) or not isinstance(ref, str) or not ref or len(ref) > 80:
        return _refused("invalid_binding", binding, ref)
    if work:
        return _refused(HELD_WORK, binding, ref, state="held")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        return _refused("bad_text", binding, ref)
    try:
        if ledger.is_revoked(binding):
            return _refused("revoked", binding, ref)
    except Exception:  # noqa: BLE001 — revocation state unknown: no send
        return _refused("claim_failed", binding, ref)
    if resolve_channel(inventory, binding, "notify") is None:
        return _refused("channel_unavailable", binding, ref)
    if capability.profile != binding.profile:
        return _refused("wrong_profile", binding, ref)
    if capability.accounts.get(binding.platform) != binding.account:
        return _refused("wrong_account", binding, ref)
    if not capability.is_connected(binding.platform):
        return _refused("channel_unavailable", binding, ref)
    if membership:
        why = private_membership(capability, binding)
        if why is not None:
            return _refused(why, binding, ref)
    try:
        rid = ledger.claim(binding, ref, now)
    except sqlite3.IntegrityError:
        return _refused("duplicate_ref", binding, ref)
    except Exception:  # noqa: BLE001 — no durable intent, no send
        return _refused("claim_failed", binding, ref)
    dest = binding.destination
    reason, anchors = None, []
    try:
        out = capability.send(binding.platform, dest, text, {"ruby_ref": ref})
    except Exception as exc:  # noqa: BLE001 — an uncertain send, never retried
        out, reason = None, f"error:{type(exc).__name__}"[:40]
    if out is not None and inspect.isawaitable(out):
        getattr(out, "close", lambda: None)()
        out, reason = None, "async_capability"
    if out is not None:
        if getattr(out, "success", None) is not True:
            kind = getattr(out, "error_kind", None)
            reason = f"send_failed:{kind if kind in SEND_ERROR_KINDS else 'unknown'}"
        else:
            mid = getattr(out, "message_id", None)
            if not isinstance(mid, str) or not mid or len(mid) > 256:
                reason = "no_receipt_id"
            else:
                anchors = [mid] + [str(c) for c in (getattr(out, "continuation_message_ids", ()) or ())
                                   if isinstance(c, (str, int)) and not isinstance(c, bool) and str(c)
                                   and str(c) != mid][:16]
    try:
        ledger.finish(rid, now, anchors=anchors, reason=reason)
    except Exception:  # noqa: BLE001 — sent but no durable receipt: unconfirmed, nothing can bind to it
        anchors, reason = [], "receipt_write_failed"
    if not anchors:
        return ChannelResult(False, "unconfirmed", reason=reason, transport=binding.platform, ref=ref,
                             expected_chat_id=dest)
    return ChannelResult(True, "confirmed", message_id=anchors[0], chat_id=dest, expected_chat_id=dest,
                         transport=binding.platform, ref=ref)


# ---------- W5: the wired route (``sender.deliver_offer(channel_binding=...)`` / ``feedback.record_channel_reply``) ----------

MAX_MEMBERS = 16


@dataclass(frozen=True)
class ChannelRoute:
    """What the parent passes as ``channel_binding``: the user's binding, the reviewed host capability, the inventory
    discovered for this run (``provider_choices.discover``) and the private ledger path. Every send and every reply
    re-checks all of them; holding a route grants nothing."""
    binding: Binding
    gateway: HostGateway = field(repr=False)
    inventory: Mapping = field(repr=False)
    ledger_path: Path = field(repr=False)

    def __post_init__(self):
        if not isinstance(self.binding, Binding) or not isinstance(self.gateway, HostGateway):
            raise ValueError("channel route needs a reviewed binding and host capability")
        if not isinstance(self.inventory, Mapping):
            raise ValueError("channel route needs a discovered inventory")
        if not isinstance(self.ledger_path, Path) or not self.ledger_path.is_absolute():
            raise ValueError("channel ledger path must be absolute")


def private_membership(capability: HostGateway, binding: Binding) -> str | None:
    """``None`` when the host attests that the bound chat holds exactly the owner besides the bot; otherwise a fixed
    code. No host read (``membership_unavailable``), an unreadable / async / malformed answer
    (``membership_unverified``) and anyone else present (``not_private_membership``) all refuse."""
    fn = getattr(capability, "members", None)
    if fn is None:
        return "membership_unavailable"
    try:
        out = fn(binding.platform, binding.destination)
    except Exception:  # noqa: BLE001 — unknown membership is no membership
        return "membership_unverified"
    if inspect.isawaitable(out):
        getattr(out, "close", lambda: None)()
        return "membership_unverified"
    if out is None or isinstance(out, (str, bytes)) or not hasattr(out, "__iter__"):
        return "membership_unverified"
    ids = set()
    try:
        for i, uid in enumerate(out):
            if i >= MAX_MEMBERS or not isinstance(uid, (str, int)) or isinstance(uid, bool):
                return "membership_unverified"
            ids.add(str(uid))
    except Exception:  # noqa: BLE001
        return "membership_unverified"
    return None if ids == {binding.owner_id} else "not_private_membership"


def deliver(route: ChannelRoute, text: str, *, ref: str, now: datetime, work: bool = False) -> ChannelResult:
    """The final-mile step ``ruby.sender.send_text`` runs for a ``channel_binding``: :func:`send_private` with the
    private-membership attestation, on the route's own ledger (opened and closed here)."""
    if not isinstance(route, ChannelRoute):
        return _refused("channel_unreviewed", None, ref)
    if work:
        return _refused(HELD_WORK, route.binding, ref, state="held")
    try:
        ledger = Ledger(route.ledger_path)
    except Exception:  # noqa: BLE001 — no durable intent, no send
        return _refused("claim_failed", route.binding, ref)
    try:
        return send_private(ledger, route.gateway, route.inventory, route.binding, text, ref=ref, now=now,
                            membership=True)
    finally:
        ledger.close()
