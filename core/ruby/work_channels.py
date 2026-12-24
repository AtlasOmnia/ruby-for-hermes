"""Explicit, exact-destination work permission and minimum full-text adapters.

This is an opt-in integration API, not discovery or a user-selectable transport. A trusted
host constructs MinimumRoute from observed membership and delivery capabilities. Models
and settings never construct its callbacks. Legacy sender callers keep their old rules.
The only persistent addition is a lazy side table; the store schema version never changes.
"""
from __future__ import annotations

import contextlib
import hashlib
import inspect
import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from contextvars import ContextVar
from typing import Callable

from .channel_contract import Channel, ChannelCapabilities, ChannelIdentity, TextPolicy, WorkPermission, may_send

DISCLOSURE_VERSION = "ruby-work-channel/v1"
TABLE = "ruby_work_channel_permissions"


def identity_key(identity: ChannelIdentity) -> str:
    if not isinstance(identity, ChannelIdentity):
        raise ValueError("channel:identity_required")
    return json.dumps(asdict(identity), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _row(conn, identity):
    if conn is None:
        return None
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)).fetchone() is None:
        return None
    return conn.execute("SELECT enabled, revision, disclosure FROM ruby_work_channel_permissions WHERE identity=?",
                        (identity_key(identity),)).fetchone()


def permission(conn, identity: ChannelIdentity) -> WorkPermission | None:
    """Fresh read; absence, disable or an older disclosure never grants permission."""
    row = _row(conn, identity)
    if row is None or row[0] != 1 or row[2] != DISCLOSURE_VERSION:
        return None
    return WorkPermission(identity, enabled=True)


def disclosure(channel: Channel) -> str:
    return (f"Work text passes through {channel.identity.platform} to the private destination shown here. "
            "Your employer may have rules about using this service. This permits messages, not changes to work "
            "tasks or sending work to a Hermes model. Local-only items still require iMessage. Changing the "
            "service, account, user or destination requires a new confirmation.")


def preview(conn, channel: Channel) -> dict:
    """Owner-facing confirmation data. The identity comes from the host, not request JSON."""
    if not isinstance(channel, Channel):
        raise ValueError("channel:unreviewed")
    decision = may_send(channel, TextPolicy())
    if not decision.allowed:
        raise ValueError(decision.reason)
    row = _row(conn, channel.identity)
    revision = row[1] if row is not None else 0
    text = disclosure(channel)
    token = hashlib.sha256(json.dumps([identity_key(channel.identity), revision, DISCLOSURE_VERSION, text],
                                     ensure_ascii=True).encode()).hexdigest()
    return {"platform": channel.identity.platform, "destination": channel.identity.destination,
            "enabled": permission(conn, channel.identity) is not None,
            "disclosure": text, "confirmation": token}


def change(conn, channel: Channel, *, enabled: bool, now: datetime, confirmation: str | None = None) -> dict:
    """Save only a confirmed current binding; disabling needs no confirmation or live channel.

    Re-evaluate the preview under a write transaction. A stale preview cannot undo a later
    disable. Callers supply their already-authorized workspace connection; this opens none.
    """
    if conn is None or not isinstance(channel, Channel) or type(enabled) is not bool:
        raise ValueError("channel:invalid_change")
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("channel:aware_time_required")
    outer = conn.in_transaction
    conn.execute("SAVEPOINT work_channel_change" if outer else "BEGIN IMMEDIATE")
    try:
        if enabled and confirmation != preview(conn, channel)["confirmation"]:
            raise ValueError("channel:confirmation_changed")
        conn.execute("CREATE TABLE IF NOT EXISTS ruby_work_channel_permissions (identity TEXT PRIMARY KEY, "
                     "enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), revision INTEGER NOT NULL, "
                     "disclosure TEXT NOT NULL, changed_at TEXT NOT NULL)")
        conn.execute("INSERT INTO ruby_work_channel_permissions VALUES (?,?,1,?,?) ON CONFLICT(identity) DO UPDATE "
                     "SET enabled=excluded.enabled, revision=revision+1, disclosure=excluded.disclosure, "
                     "changed_at=excluded.changed_at", (identity_key(channel.identity), int(enabled),
                                                        DISCLOSURE_VERSION, now.isoformat()))
        conn.execute("RELEASE work_channel_change" if outer else "COMMIT")
    except Exception:
        if outer:
            conn.execute("ROLLBACK TO work_channel_change")
            conn.execute("RELEASE work_channel_change")
        else:
            conn.execute("ROLLBACK")
        raise
    return {"enabled": permission(conn, channel.identity) is not None}


def classify(records=(), facts=()) -> TextPolicy:
    """Independent provenance flags; unknown lanes are work, never guessed from words."""
    work = local = False
    for item in (*records, *facts):
        if not isinstance(item, dict):
            work = local = True
            continue
        work |= item.get("lane") not in ("personal", "business")
        local |= bool(item.get("local_only"))
    return TextPolicy(work=work, local_only=local)


@dataclass(frozen=True)
class MinimumRoute:
    """Trusted host adapter. current() returns fresh Channel evidence for the pinned identity.

    send(identity, text, ref) attempts once and returns a host SendResult-shaped object.
    Only success=True plus a message ID is a receipt. No retries, routing or fallback.
    This API deliberately supplies no reply/approval authority.
    """
    channel: Channel
    current: Callable[[], Channel] = field(repr=False)
    send: Callable = field(repr=False)
    ledger_path: Path = field(repr=False)

    def __post_init__(self):
        if not isinstance(self.channel, Channel) or not callable(self.current) or not callable(self.send):
            raise ValueError("channel:unreviewed")
        if not isinstance(self.ledger_path, Path) or not self.ledger_path.is_absolute():
            raise ValueError("channel:ledger_required")
        if self.channel.capabilities.local_only:
            raise ValueError("channel:local_only_reserved")

    def read(self) -> Channel | None:
        try:
            value = self.current()
        except Exception:
            return None
        if inspect.isawaitable(value):
            getattr(value, "close", lambda: None)()
            return None
        if (not isinstance(value, Channel) or value.identity != self.channel.identity
                or value.capabilities.local_only):
            return None
        return value


def route_credentials(route: MinimumRoute):
    """The claim-row identity of a route (no token): what deliveries record and replies bind to."""
    from .sender import Credentials
    b = route.channel.identity
    return Credentials(token="", chat_id=b.destination, channel=b.platform)


# ---------- #38 part 1: what the scheduled route may carry, decided BEFORE composition ----------

POINTER_LANES = ("work",)    # as validate.POINTER_LANES (kept literal: no validate import cycle)


@dataclass(frozen=True)
class Carry:
    """What one surface's current route may carry. Composers drop the records and facts it may not carry before
    anything is composed, so one WORK item never holds a personal message, and decide the send with :meth:`via`.

    ``legacy``: Ruby's own iMessage binding, or no usable credentials. Nothing is filtered and the old
    ``imessage_only`` rules decide, so iMessage output is byte-for-byte unchanged. ``work``: the route may carry WORK
    text now (exact destination permission and private-chat proof, read again at send). ``local_only`` is never
    carried by anything but iMessage. ``only_route``: every message of the surface goes through ``route`` (a host
    full-text channel); otherwise ``route`` (Telegram) is used only for text that needs the WORK permission."""
    work: bool = False
    local_only: bool = False
    legacy: bool = False
    route: MinimumRoute | None = None
    only_route: bool = False

    def keeps(self, rec) -> bool:
        """A record may be shown to the composer (the same classes as ``validate.work_tainted``)."""
        if self.legacy:
            return True
        d = rec if isinstance(rec, dict) else {}
        return ((d.get("lane") not in POINTER_LANES or self.work) and (not d.get("local_only") or self.local_only)
                and isinstance(rec, dict))

    def keeps_fact(self, fact) -> bool:
        """A learned fact may be shown; one without a lane counts as WORK, as ``validate.work_tainted`` does."""
        if self.legacy:
            return True
        d = fact if isinstance(fact, dict) else dict(fact) if fact is not None else {}
        work = d.get("lane") in POINTER_LANES or d.get("lane") is None
        return (not work or self.work) and (not d.get("local_only") or self.local_only)

    def via(self, work: bool, local_only: bool = False) -> MinimumRoute | None:
        """The route this message must take, or None for the profile's ordinary path."""
        if self.route is None or (local_only and not self.only_route):
            return None
        return self.route if self.only_route or work else None


_SCOPE: ContextVar = ContextVar("ruby_full_text_route", default=None)


@contextlib.contextmanager
def scoped(route):
    """The run's host full-text route for surfaces reached through other lanes' functions (day plans, support).
    Set only by ``tick._run_loaded`` from the resolved runtime; None leaves every surface on its own path."""
    token = _SCOPE.set(route if isinstance(route, MinimumRoute) else None)
    try:
        yield
    finally:
        _SCOPE.reset(token)


def scoped_route() -> MinimumRoute | None:
    return _SCOPE.get()


def carry(data, *, conn, route=None, transport=None) -> Carry:
    """The :class:`Carry` of the surface's current route. ``route``: the surface's explicit route (a host
    :class:`MinimumRoute`, a native alert, a host relay or a W5 gateway channel); None = the run's scoped host route,
    else the profile's own Telegram / iMessage credentials. Reads only: a Telegram proof is asked only when an
    exact-destination WORK permission is saved, so a profile that never opted in makes no extra request."""
    if route is None:
        route = scoped_route()
    if route is None and data is not None:
        from . import work_channel_setup
        if work_channel_setup.present(data):
            try:
                route = work_channel_setup.route(data)
            except Exception:
                route = None
            if route is None:
                return Carry()  # saved choice cannot silently resume legacy credentials
    if isinstance(route, MinimumRoute):
        ch = route.read()
        ok = False
        if ch is not None:
            try:
                ok = may_send(ch, TextPolicy(work=True), permission=permission(conn, ch.identity)).allowed
            except Exception:  # noqa: BLE001 — unreadable permission: no WORK
                ok = False
        return Carry(work=ok, route=route, only_route=True)
    if route is not None:          # fixed alert, relay or W5 gateway channel: personal text only (part 2 widens)
        return Carry()
    if data is None:
        return Carry(legacy=True)
    from . import paths, sender
    try:
        creds = sender.load_credentials(paths.profile_home(Path(data)))
    except (sender.CredentialsError, OSError):
        return Carry(legacy=True)
    if creds.channel != sender.TRANSPORT:
        return Carry(legacy=True)
    tg = telegram_route(data, creds, transport, conn=conn)
    if tg is None:
        return Carry()
    ch = tg.read()
    try:
        ok = ch is not None and may_send(ch, TextPolicy(work=True), permission=permission(conn, ch.identity)).allowed
    except Exception:  # noqa: BLE001
        ok = False
    return Carry(work=True, route=tg) if ok else Carry()


# ---------- the existing Telegram path as a minimum route ----------

TELEGRAM_CAPS = dict(fixed_destination=True, confirmed_destination=True, full_text=True, delivery_outcome=True,
                     verified_replies=True, reactions=True)


def telegram_identity(data, creds) -> ChannelIdentity | None:
    """Ruby's own bot (the token's numeric bot id) and private chat (its id is the user's id). A changed bot, chat
    or profile is another identity, so it has no permission."""
    from . import paths
    bot = str(getattr(creds, "token", "") or "").split(":", 1)[0]
    chat = str(getattr(creds, "chat_id", "") or "")
    if getattr(creds, "channel", None) != "telegram" or not bot.isdigit() or not chat.isdigit():
        return None   # a group / channel id is negative: never a private chat
    try:
        profile = paths.profile_home(Path(data)).name or "profile"
    except Exception:  # noqa: BLE001
        return None
    return ChannelIdentity("telegram", profile=profile, account=bot, owner=chat, destination=chat)


def _telegram_current(identity: ChannelIdentity, creds, transport, timeout: float, allowed) -> Channel | None:
    """Telegram's own answer (``getChat``): private chat, its id the configured chat and, when the profile names
    allowed users, one of them. Any failure: None (not current)."""
    from . import sender
    try:
        status, body = (transport or sender.urllib_transport)(
            f"{sender.API_BASE}/bot{creds.token}/getChat", {"chat_id": identity.destination}, timeout)
        doc = json.loads(body) if int(status) == 200 else None
    except Exception:  # noqa: BLE001 — never its text (it can hold the URL)
        return None
    result = doc.get("result") if isinstance(doc, dict) and doc.get("ok") is True else None
    if not isinstance(result, dict) or isinstance(result.get("id"), bool):
        return None
    private = (result.get("type") == "private" and str(result.get("id")) == identity.destination
               == identity.owner and (not allowed or identity.owner in allowed))
    return Channel(identity, ChannelCapabilities(private_chat=private, **TELEGRAM_CAPS), current=True)


@dataclass(frozen=True)
class _Sent:
    success: bool
    message_id: str | None = None
    chat_id: str | None = None


def telegram_route(data, creds, transport=None, *, conn, timeout: float | None = None,
                   require_permission: bool = True) -> MinimumRoute | None:
    """Ruby's own Telegram bot and private chat as a :class:`MinimumRoute`, or None. ``require_permission``: only
    when an exact WORK permission is saved for it (no request otherwise); False only for the owner's confirmation
    screen (:func:`telegram_channel`)."""
    from . import questions, sender
    identity = telegram_identity(data, creds)
    if identity is None or (require_permission and permission(conn, identity) is None):
        return None
    tmo = sender.DEFAULT_TIMEOUT_S if timeout is None else timeout
    try:
        from . import paths
        allowed = {u for u in questions.home_identity(paths.profile_home(Path(data)))["allowed_users"] if u != "*"}
    except Exception:  # noqa: BLE001
        return None
    tcreds = sender.Credentials(token=creds.token, chat_id=identity.destination)

    def current():
        return _telegram_current(identity, tcreds, transport, tmo, allowed)

    def send(ident, text, _ref):
        r = sender._send_telegram(sender.Credentials(token=tcreds.token, chat_id=ident.destination), text,
                                  transport or sender.urllib_transport, tmo)
        return _Sent(r.confirmed, r.message_id, r.chat_id)
    return MinimumRoute(channel=Channel(identity, ChannelCapabilities(private_chat=True, **TELEGRAM_CAPS),
                                        current=True),
                        current=current, send=send, ledger_path=Path(data).absolute() / "channels" / "ledger.sqlite3")


def telegram_channel(data, transport=None, *, conn=None) -> Channel | None:
    """The current Telegram channel for :func:`preview` / :func:`change` (the owner's confirmation), or None."""
    from . import paths, sender
    try:
        creds = sender.load_credentials(paths.profile_home(Path(data)))
    except (sender.CredentialsError, OSError):
        return None
    route = telegram_route(data, creds, transport, conn=conn, require_permission=False)
    return route.read() if route is not None else None


@dataclass(frozen=True)
class _LedgerIdentity:
    fingerprint: str


def deliver(route: MinimumRoute, text: str, *, conn, ref: str, now: datetime, policy: TextPolicy, gate):
    """Final mile after sender's gates. Recheck the binding and permission after the claim."""
    from . import channel_adapter as ca

    def held(reason):
        return ca.ChannelResult(False, "held", reason=reason, ref=ref)

    def check():
        ch = route.read()
        if ch is None:
            return "channel:not_current"
        try:
            p = permission(conn, ch.identity) if policy.work else None
            decision = may_send(ch, policy, permission=p)
            if not decision.allowed:
                return decision.reason
        except Exception:
            return "channel:permission_unreadable"
        try:
            refusal = gate()
            if refusal is not None:
                return refusal if isinstance(refusal, str) and refusal else "channel:gate_unavailable"
        except Exception:
            return "channel:gate_unavailable"
        return None

    if not isinstance(route, MinimumRoute) or not isinstance(policy, TextPolicy):
        return held("channel:unreviewed")
    if not isinstance(ref, str) or not ref or len(ref) > 80:
        return held("channel:claim_required")
    if not isinstance(text, str) or not text.strip() or len(text) > ca.MAX_TEXT:
        return held("channel:bad_text")
    why = check()
    if why:
        return held(why)
    identity = route.channel.identity
    binding = _LedgerIdentity(hashlib.sha256(identity_key(identity).encode()).hexdigest())
    try:
        ledger = ca.Ledger(route.ledger_path)
    except Exception:
        return held("channel:claim_failed")
    try:
        try:
            rid = ledger.claim(binding, ref, now)
        except sqlite3.IntegrityError:
            return ca.ChannelResult(False, "unconfirmed", reason="channel:duplicate_ref", ref=ref)
        except Exception:
            return held("channel:claim_failed")
        why = check()
        if why:
            # A known refusal is not sent. Keep the intent so this ref cannot later be reused.
            ledger.finish(rid, now, reason=why)
            return held(why)
        reason, anchors, got = "channel:unknown", [], None
        try:
            result = route.send(identity, text, ref)
            if inspect.isawaitable(result):
                getattr(result, "close", lambda: None)()
                reason = "channel:async_sender"
            elif getattr(result, "nothing_sent", None) is True and getattr(result, "success", None) is not True:
                ledger.finish(rid, now, reason="channel:not_sent")
                return held("channel:not_sent")
            elif getattr(result, "success", None) is True:
                mid = getattr(result, "message_id", None)
                if isinstance(mid, str) and mid and len(mid) <= 256:
                    anchors = [mid]
                    got = getattr(result, "chat_id", None)
                    for value in (getattr(result, "continuation_message_ids", ()) or ()):
                        if isinstance(value, str) and value and len(value) <= 256 and value not in anchors:
                            anchors.append(value)
                        if len(anchors) >= 17:
                            break
                    reason = None
                else:
                    reason = "channel:no_receipt_id"
        except Exception:
            reason = "channel:unknown"
        try:
            ledger.finish(rid, now, anchors=anchors, reason=reason, keep_uncertain=True)
        except Exception:
            anchors, reason = [], "channel:receipt_write_failed"
        return ca.ChannelResult(bool(anchors), "confirmed" if anchors else "unconfirmed", reason=reason,
                                message_id=anchors[0] if anchors else None,
                                chat_id=(str(got) if isinstance(got, (str, int)) and not isinstance(got, bool)
                                         else identity.destination) if anchors else None,
                                expected_chat_id=identity.destination, transport=identity.platform, ref=ref)
    finally:
        ledger.close()
