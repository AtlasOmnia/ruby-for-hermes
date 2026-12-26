"""Telegram delivery (spec §3, §7): Bot API ``sendMessage`` through an injected HTTP transport, and the offer state
machine ``prepared -> send_claimed -> confirmed | unconfirmed -> resolved | expired``.

Rules enforced here, in code:
- Only a non-shadow offer, in ``pilot`` mode (config stamped by ``rubyctl mode``), outside HOLD, unexpired and still
  ``prepared`` can be sent. The text is re-validated by the caller's ``revalidate`` callable (the S4 lane validator)
  immediately before the claim; a rejection expires the offer unsent.
- The send intent (``send_claimed`` + a ``claimed`` delivery row) is committed **before** the HTTP call; if that
  write fails nothing is sent.
- One HTTP attempt. 200 + ``ok`` -> ``confirmed`` with the Telegram message id. Anything else (timeout, transport
  error, 4xx, 5xx, malformed body) -> ``unconfirmed`` with a short reason; never retried blindly. A claim with no
  outcome (process died between claim and HTTP) is marked ``unconfirmed`` / ``claim_orphaned`` by :func:`sweep`.
- Plain text only (no ``parse_mode``), prefixed with the offer tag: ``[H12] <text>``.
- v0.11 (live onboarding): the very first live text ever also carries the fixed, generic :data:`ONBOARDING`
  line (how to react: 👍 / 👎 / reply "too much") after a blank line — inside the same message, so it never costs an
  extra text and always counts toward the caps. It is lane-validated on its own (personal lane) and must fit
  ``MAX_TEXT``; otherwise the offer goes out without it and onboarding stays pending. ``deliveries.onboarding``
  records it (1 carried / 0 not / 2 pre-v0.11 history, which never gets onboarded).
- v0.11 automatic safety (``ruby.safety``): a lane-validator rejection at this final gate, a confirmed send into a
  chat other than the home chat, the same text delivered twice today, or a HOLD that appears after the claim each
  trip a stop (HOLD + shadow). The same text already delivered today is refused before sending (``duplicate``).
- Failure alerts carry the tag and reason only, never the body: default reporter = log line + ``send_alerts`` row
  (rollup ``errors.send_alerts``); S8 forwards them to the reporting channel.
- The bot token and chat id are read at runtime from the profile ``.env`` (``TELEGRAM_BOT_TOKEN`` /
  ``TELEGRAM_HOME_CHANNEL``). The token is never logged, stored, put in a reason or shown in a repr; reasons are
  fixed codes (``timeout``, ``http_502``, ``error:URLError``), never exception text (which can contain the URL).
- iMessage (imsg channel): when the profile has an enabled ``imsg.json`` binding (owner ``ruby``, prefix ``RUBY``),
  every surface that calls :func:`send_text` goes out over iMessage through the vendored ``ruby.imsgcore`` (durable
  journal before the send, one attempt, bound chat only, exact ``RUBY`` prefix by code, owned reply GUIDs). Telegram
  is used only as the binding's explicit ``fallback`` and only on definitive no-send evidence; an ambiguous send is
  ``unconfirmed`` and is reconciled read-only (:func:`reconcile_imsg`), never re-sent. An invalid binding refuses
  every send (``CredentialsError``): it never silently falls back to Telegram. Without ``imsg.json`` (or with
  ``enabled: false``) nothing changes. All gates (validator, HOLD, quiet hours, global budget, claim) stay with the
  callers and run once per message whatever the channel.
- R6 r2, owner decision 3 (owner, 2026-12-05): a text whose content derives from a WORK-lane record goes by
  iMessage ONLY. Callers pass ``imessage_only=True`` from the record lane they hold (the offer row's ``lane``, the
  brief's items, the day-plan block, the follow-up item, the digest line's source), never from the text. Then the
  Telegram fallback is never offered to ``imsgcore.outbound``; a definitive iMessage no-send (``not_sent``: imsg
  unavailable / not started) comes back as :data:`HELD_WORK` (``state`` ``held``), and a profile without an iMessage
  binding never sends it at all. Callers record it as held, not delivered (no duplicate, nothing claimed sent); an
  ambiguous iMessage send stays ``unconfirmed`` as before, and the SMS-row stop (``refused_service``) is unchanged.
  One message, one channel: a message that mixes WORK and personal lines (the morning brief) is iMessage-only whole.
- #1.5 service stop: while the imsg ``SERVICE_STOP`` marker exists (``<data>/imsg/SERVICE_STOP``, or the binding's
  own ledger directory, also when the binding is disabled) :func:`send_text` refuses every channel before any send
  (``state`` ``refused``, reason ``service_stop``), Telegram-only profiles included, and the refusal is listed in
  ``SERVICE_STOP.refused.jsonl`` (no body, no token). A stop that appears during an iMessage attempt also blocks its
  Telegram fallback. N3: when a send has no binding of its own and the profile's ``imsg.json`` exists but is
  unreadable / invalid, the binding's ledger directory (and so its marker) cannot be determined: every channel is
  refused (``state`` ``refused``, reason ``service_stop_unknown``, not listed: no known stop dir). An absent
  ``imsg.json`` is a Telegram-only profile and consults only ``<data>/imsg``.
- #1.3 the default transport (:func:`urllib_transport`, name kept) goes through :mod:`ruby.outbound_http`: a direct
  connection to ``api.telegram.org`` only (no environment / system proxy) and no redirect is ever followed.
- Native notifications (``ruby.native_offers.NativeRoute`` as ``channel_binding``): every gate of
  :func:`deliver_offer` runs unchanged, nothing is sent and no credentials are read; the claim ends ``unconfirmed``
  (``native:pending``) for the standalone notification job (:func:`ruby.native_offers.take_notice`).
"""
from __future__ import annotations

import json
import logging
import socket
import urllib.error
from dataclasses import dataclass, field
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import outbound_http, paths, questions, safety, store, validate
from .schedule import to_utc

log = logging.getLogger("ruby.sender")

API_BASE = "https://api.telegram.org"
TRANSPORT = "telegram"
TOKEN_KEY = "TELEGRAM_BOT_TOKEN"
CHAT_KEY = "TELEGRAM_HOME_CHANNEL"
DEFAULT_TIMEOUT_S = 15.0
ORPHAN_AFTER_S = 600  # a claim older than this with no outcome is reconciled as unconfirmed
MAX_TEXT = 4096       # Telegram's message limit
ONBOARDING = ("New here: I'm Ruby, and I text only when something needs you. React 👍 if a text helps, 👎 if it "
              "doesn't, or reply \"too much\" to it if I'm texting too often. I adjust from that.")
# W5: private gateway channels forward replies, not reactions (ruby.channel_feedback), so their copy says "reply"
CHANNEL_ONBOARDING = ("New here: I'm Ruby, and I text only when something needs you. Reply 👍 to a text if it helps, "
                      "👎 if it doesn't, or \"too much\" if I'm texting too often. I adjust from that.")
DELIVERED = ("claimed", "confirmed", "unconfirmed")  # a delivery that may have reached the user
IMSG_OWNER = "ruby"
IMSG_PREFIX = "RUBY"   # every Ruby iMessage starts with this exact word (enforced by code, never configurable away)
_TAG = re.compile(r"^\[([A-Za-z]{1,3}\d{1,9})\]")
HELD_WORK = "held:work_imessage_only"   # R6 r2: a WORK-derived text iMessage could not take (no Telegram fallback)


class CredentialsError(RuntimeError):
    pass


@dataclass(frozen=True)
class Credentials:
    token: str = field(repr=False)
    chat_id: str
    channel: str = "telegram"                       # telegram | imessage | a channel_binding's gateway platform
    imsg: object = field(default=None, repr=False)  # ruby.imsgcore.config.ImsgConfig when channel == imessage
    tg_chat_id: str | None = None                   # Telegram fallback chat (imessage channel only)

    def __repr__(self) -> str:
        chat = "<bound>" if self.channel != "telegram" else repr(self.chat_id)
        return f"Credentials(channel={self.channel!r}, chat_id={chat}, token=<redacted>)"

    __str__ = __repr__


def read_env(path: Path) -> dict:
    """Minimal ``.env`` parser: ``KEY=VALUE`` / ``export KEY=VALUE``, ``#`` comments, optional quotes."""
    out = {}
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def imsg_binding(profile_home: Path):
    """The profile's enabled iMessage binding, ``None`` when absent / disabled. Raises :class:`CredentialsError` when
    it is invalid or not Ruby's (owner ``ruby``, prefix ``RUBY``): an invalid binding never means Telegram."""
    from .imsgcore import config as icfg
    try:
        cfg = icfg.load(Path(profile_home))
    except icfg.ConfigError:
        raise CredentialsError("imsg binding invalid") from None
    if cfg is None or not cfg.enabled:
        return None
    if cfg.owner != IMSG_OWNER or cfg.prefix != IMSG_PREFIX:
        raise CredentialsError("imsg binding is not Ruby's (owner ruby, prefix RUBY)")
    return cfg


def work_deliverable(data, channel_binding=None, router=None) -> bool:
    """Can a check that shows WORK content produce a message at all? Only with a model that may see it (never a cloud
    route: the router refuses the whole request) and over Ruby's own iMessage binding (owner decision 3). A binding with
    a Telegram fallback doesn't count: a text that saw WORK content loses that fallback while iMessage is down."""
    if channel_binding is not None or getattr(getattr(router, "hermes", None), "location", None) == "cloud":
        return False
    try:
        cfg = imsg_binding(paths.profile_home(Path(data) if data is not None else None))
        return cfg is not None and cfg.fallback != "telegram"
    except (CredentialsError, OSError):
        return False


def load_credentials(profile_home: Path) -> Credentials:
    cfg = imsg_binding(profile_home)
    if cfg is not None:
        path = Path(profile_home) / ".env"
        try:
            env = read_env(path) if path.exists() else {}
        except OSError:
            env = {}
        token, tg_chat = env.get(TOKEN_KEY), env.get(CHAT_KEY)
        if cfg.fallback == "telegram" and not (token and tg_chat):
            raise CredentialsError("imsg fallback telegram needs TELEGRAM_BOT_TOKEN and TELEGRAM_HOME_CHANNEL")
        return Credentials(token=token or "", chat_id=cfg.chat_guid, channel="imessage", imsg=cfg,
                           tg_chat_id=str(tg_chat) if tg_chat else None)
    path = Path(profile_home) / ".env"
    if not path.exists():
        raise CredentialsError("profile .env not found")
    try:
        env = read_env(path)
    except OSError as exc:
        raise CredentialsError(f"profile .env unreadable: {type(exc).__name__}") from None
    missing = [k for k in (TOKEN_KEY, CHAT_KEY) if not env.get(k)]
    if missing:
        raise CredentialsError(f"profile .env lacks {', '.join(missing)}")
    return Credentials(token=env[TOKEN_KEY], chat_id=str(env[CHAT_KEY]))


def urllib_transport(url: str, payload: dict, timeout: float) -> tuple[int, bytes]:
    """Default transport: one JSON POST over :mod:`ruby.outbound_http` (direct to the URL's host, never through a
    proxy, never redirected). Returns (status, body); raises on timeout / connection failure."""
    return outbound_http.request("POST", url, body=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, timeout=timeout, max_bytes=65536)


SERVICE_STOP_UNKNOWN = "service_stop_unknown"   # N3: imsg.json present but unreadable/invalid -> stop dir unknown


def _service_stop_dir(creds: Credentials, data: Path | None) -> Path | str | None:
    """The directory whose imsg ``SERVICE_STOP`` marker holds this send (#1.5), ``None`` when no stop is set. Checks
    ``<data>/imsg`` and the binding's own ledger directory (the creds' binding, or the profile's binding even when
    disabled), whatever the channel. N3: when the creds carry no binding and the profile's ``imsg.json`` exists but
    cannot be read or is invalid, the binding's ledger directory cannot be determined, so the absence of its marker
    cannot be shown: :data:`SERVICE_STOP_UNKNOWN` (fail closed). An absent ``imsg.json`` (Telegram-only) is not that."""
    from .imsgcore import config as icfg
    from .imsgcore import outbound
    d = Path(data) if data is not None else paths.data_dir()
    if (d / "imsg" / outbound.SERVICE_STOP).exists():
        return d / "imsg"
    cfg = creds.imsg
    if cfg is None:
        try:
            cfg = icfg.load(paths.profile_home(d))
        except (icfg.ConfigError, OSError) as exc:
            log.warning("ruby send refused: imsg config unreadable, service stop unknown (%s)", type(exc).__name__)
            return SERVICE_STOP_UNKNOWN
    if cfg is not None and (Path(cfg.ledger).parent / outbound.SERVICE_STOP).exists():
        return Path(cfg.ledger).parent
    return None


def _note_stop_refusal(stop_dir: Path, creds: Credentials, text: str, now: datetime, ref) -> None:
    """Same listing as ``imsgcore.outbound`` (``{at, reason, ref, digest[:12]}``; never a body, handle or token)."""
    from .imsgcore import ledger, outbound
    cfg = creds.imsg
    owner, chat = (cfg.owner, cfg.chat_guid) if cfg is not None else (IMSG_OWNER, str(creds.chat_id))
    body = outbound.with_prefix(text, cfg.prefix) if cfg is not None else text
    try:
        line = json.dumps({"at": ledger.iso(now), "reason": "service_stop", "ref": ref,
                           "digest": ledger.digest(owner, chat, body)[:12]})
        with open(stop_dir / outbound.REFUSED_LOG, "a") as fh:
            fh.write(line + "\n")
    except OSError:  # the listing is best effort; the refusal itself already happened
        log.warning("ruby service-stop refusal not listed")


@dataclass
class SendResult:
    confirmed: bool
    message_id: str | None = None
    reason: str | None = None
    chat_id: str | None = None   # the chat Telegram says it delivered to (wrong-recipient check)
    transport: str | None = None          # imessage | telegram (channel actually used; None = legacy Telegram)
    expected_chat_id: str | None = None   # the chat that channel must have delivered to
    state: str | None = None              # imsg outcome state (confirmed / unconfirmed / refused_service / ...)


def _reason(exc: BaseException) -> str:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "timeout"
    if isinstance(exc, urllib.error.URLError) and isinstance(getattr(exc, "reason", None),
                                                            (TimeoutError, socket.timeout)):
        return "timeout"
    return f"error:{type(exc).__name__}"[:40]


ADMIN_STATUSES = frozenset({"administrator", "creator"})


def group_admin_check(profile_home: Path, transport=None, timeout: float = DEFAULT_TIMEOUT_S) -> tuple[str, str]:
    """Read-only check (spec §7a) that the bot is an administrator of Ruby's home chat when that chat is a group:
    Telegram delivers ``message_reaction`` updates in groups only to admin bots, so without it reaction feedback is
    silently lost. One ``getChatMember`` call. Returns ``(level, message)`` with level ``ok`` / ``warning`` /
    ``skipped``; never raises, and never puts the token or exception text in the message."""
    path = Path(profile_home) / ".env"
    try:
        token = read_env(path).get(TOKEN_KEY) if path.exists() else None
    except OSError:
        token = None
    chat = questions.home_identity(profile_home)["home_chat_id"]
    if not token or not chat:
        return "skipped", "telegram admin check skipped: no Telegram credentials / home chat"
    if not str(chat).startswith("-"):
        return "ok", "telegram home chat is private: no admin rights needed for reactions"
    unknown = ("WARNING: telegram admin status unknown ({}); Ruby's home chat is a group and Telegram delivers "
               "reaction feedback there only when the bot is an administrator")
    bot_id = token.split(":", 1)[0]
    if not bot_id.isdigit():
        return "warning", unknown.format("bad bot id")
    transport = transport or urllib_transport
    try:
        status, body = transport(f"{API_BASE}/bot{token}/getChatMember",
                                 {"chat_id": str(chat), "user_id": int(bot_id)}, timeout)
        status = int(status)
    except Exception as exc:  # noqa: BLE001 — network failure is a warning, never an error
        return "warning", unknown.format(_reason(exc))
    if status != 200:
        return "warning", unknown.format(f"http_{status}")
    try:
        doc = json.loads(body)
    except (TypeError, ValueError):
        return "warning", unknown.format("bad_response")
    result = doc.get("result") if isinstance(doc, dict) and doc.get("ok") is True else None
    member = result.get("status") if isinstance(result, dict) else None
    if not isinstance(member, str) or not member:
        return "warning", unknown.format("api_not_ok" if result is None else "bad_response")
    if member in ADMIN_STATUSES:
        return "ok", "telegram home group: bot is an administrator (reaction feedback delivered)"
    label = "".join(ch for ch in member if ch.isalnum() or ch == "_")[:20] or "unknown"
    return "warning", (f"WARNING: the bot is not an administrator of Ruby's home group (status {label}); "
                       "Telegram will not deliver reaction feedback there. Make the bot a group admin.")


def _firewall_refusal(data) -> str | None:
    """Planning firewall live-output gate (``ruby.planning_boundary.live_refusal``): None = allowed, else ``firewall:<code>``."""
    from . import planning_boundary
    return planning_boundary.live_refusal(Path(data) if data is not None else paths.data_dir())


def send_text(creds: Credentials, text: str, transport, timeout: float = DEFAULT_TIMEOUT_S, *,
              now: datetime | None = None, data: Path | None = None, ref: str | None = None,
              conn=None, imessage_only: bool = False, channel_binding=None, hold_gate: bool = True,
              text_policy=None) -> SendResult:
    # #45's optional writer reports results on this already-planned message, never a separate send.
    # The complete existing send path below still applies, including every channel and privacy gate.
    from .dayplan import calq
    ids = []
    try:
        text, ids = calq.with_result_notice(conn, data, text, max_chars=MAX_TEXT)
    except Exception:
        log.warning("ruby calendar result notice unavailable")
    result = _send_text(creds, text, transport, timeout, now=now, data=data, ref=ref, conn=conn,
                        imessage_only=imessage_only, channel_binding=channel_binding, hold_gate=hold_gate,
                        text_policy=text_policy)
    if ids:
        calq.release_result_notice(conn, ids, result)
    return result


def _send_text(creds: Credentials, text: str, transport, timeout: float = DEFAULT_TIMEOUT_S, *,
               now: datetime | None = None, data: Path | None = None, ref: str | None = None,
               conn=None, imessage_only: bool = False, channel_binding=None, hold_gate: bool = True,
               text_policy=None) -> SendResult:
    """One send attempt on the profile's channel. Telegram: one ``sendMessage``. iMessage: one journaled imsg send
    (``ref`` correlates it with the caller's claim row; with ``data`` a HOLD that appears after the caller's claim
    still stops it, and stops the fallback). A non-iMessage row (``refused_service``) trips the ``wrong_recipient``
    stop here, for every surface (``conn`` only records the event; ``data`` defaults to Ruby's data dir). Never raises
    for network/API failures; never puts exception text in a reason. ``imessage_only`` (R6 r2, owner decision 3): a
    WORK-derived text -- no Telegram, neither as the channel nor as the fallback (:data:`HELD_WORK` instead).
    Planning firewall: every channel first needs :func:`ruby.planning_boundary.require_live` for ``data`` (default Ruby's
    data dir); a refusal is a known no-send (``state`` ``held``, reason ``firewall:<code>``), nothing is dispatched.
    W5 ``channel_binding`` (a ``ruby.channel_adapter.ChannelRoute``): after the same service-stop and firewall checks,
    the one attempt goes to that private chat through the reviewed host capability (:func:`_send_channel`) -- never
    Telegram or iMessage, no fallback; any known no-send is ``held``. ``hold_gate=False`` (a phone-control
    confirmation, which answers the HOLD it may just have written): ``data`` names the profile's workspace for the
    service stop, firewall and stop records only; a HOLD does not hold the iMessage attempt.

    ``text_policy`` is the opt-in full-text adapter API. A ``work_channels.MinimumRoute``
    must pass the frozen channel contract and the current exact-destination work grant.
    Legacy ``imessage_only=True`` still forbids that path, even with a grant. No scheduled
    caller or Controls setup selects MinimumRoute in this implementation yet."""
    stop_dir = _service_stop_dir(creds, data)
    if stop_dir == SERVICE_STOP_UNKNOWN:  # N3: stop location unknowable -> refuse (no listing: no known stop dir)
        return SendResult(False, reason=SERVICE_STOP_UNKNOWN, transport=None, state="refused")
    if stop_dir is not None:  # #1.5: every channel, before any send (Telegram-only profiles included)
        _note_stop_refusal(stop_dir, creds, text, now or datetime.now(timezone.utc), ref)
        return SendResult(False, reason="service_stop", transport=None, state="refused")
    why = _firewall_refusal(data)
    if why is not None:
        return SendResult(False, reason=why, transport=None, state="held")
    if text_policy is not None:
        from .channel_contract import TextPolicy
        from . import work_channels
        if not isinstance(text_policy, TextPolicy):
            return SendResult(False, reason="channel:policy_required", state="held")
        if isinstance(channel_binding, work_channels.MinimumRoute):
            if imessage_only:    # an old caller's stricter flag is never a work grant
                return SendResult(False, reason=HELD_WORK, state="held")
            b = channel_binding.channel.identity
            if (creds.channel != b.platform or str(creds.chat_id) != b.destination
                    or data is None or channel_binding.ledger_path != Path(data).absolute() / "channels" / "ledger.sqlite3"):
                return SendResult(False, reason="channel:binding_mismatch", state="held")
            def minimum_gate():
                if paths.hold_path(Path(data)).exists():
                    return "channel:held"
                if _service_stop_dir(creds, data) is not None:
                    return "service_stop"
                return _firewall_refusal(data)
            r = work_channels.deliver(channel_binding, text, conn=conn, ref=ref,
                                      now=now or datetime.now(timezone.utc), policy=text_policy, gate=minimum_gate)
            return SendResult(r.confirmed, message_id=r.message_id, reason=r.reason, chat_id=r.chat_id,
                              transport=r.transport, expected_chat_id=r.expected_chat_id, state=r.state)
        # Existing dedicated routes retain their strict safety meaning, including iMessage's
        # no-fallback behavior. A platform name is never an implicit work permission.
        imessage_only = imessage_only or text_policy.work or text_policy.local_only
    if channel_binding is not None:
        from . import native_offers
        if isinstance(channel_binding, native_offers.NativeRoute):
            return _send_native(creds, channel_binding, data=data, ref=ref, imessage_only=imessage_only)
        return _send_channel(creds, channel_binding, text, now=now, data=data, ref=ref, imessage_only=imessage_only)
    from . import provider_runtime, work_channels
    if provider_runtime.messages_fenced(data if data is not None else paths.data_dir()) \
            or work_channels.scoped_route() is not None:   # a host full-text route runs: never the legacy channel
        return SendResult(False, reason="channel:binding_required", transport=None, state="held")
    if creds.channel not in (TRANSPORT, "imessage"):   # platform creds without their binding: never Telegram
        return SendResult(False, reason="channel:unbound", transport=None, state="held")
    if creds.channel == "imessage":
        return _send_imsg(creds, text, transport, timeout, now=now, data=data, ref=ref, conn=conn,
                          imessage_only=imessage_only, hold_gate=hold_gate)
    if imessage_only:      # Telegram is the only channel: a WORK-derived text is never sent there
        return SendResult(False, reason=HELD_WORK, transport=None, state="held")
    return _send_telegram(creds, text, transport, timeout)


def send_on_route(route, text: str, transport=None, timeout: float = DEFAULT_TIMEOUT_S, *, work: bool,
                  local_only: bool = False, now: datetime | None, data, ref: str, conn) -> SendResult:
    """#38: one message of a scheduled surface through a ``work_channels.MinimumRoute`` (``Carry.via``): every gate of
    :func:`send_text` plus the frozen channel decision; the WORK grant and the route are read again after the claim."""
    from . import work_channels
    from .channel_contract import TextPolicy
    return send_text(work_channels.route_credentials(route), text, transport, timeout, now=now, data=data, ref=ref,
                     conn=conn, channel_binding=route,
                     text_policy=TextPolicy(work=bool(work), local_only=bool(local_only)))


def _send_channel(creds: Credentials, route, text: str, *, now, data, ref, imessage_only: bool) -> SendResult:
    """W5: the final-mile private-channel attempt (``ruby.channel_adapter.deliver``) for an offer delivery whose claim
    row already exists. Every known no-send comes back ``held`` (``deliver_offer`` then expires it unsent and gives
    its budget slot back); only a dispatched attempt is ``confirmed`` / ``unconfirmed``."""
    from . import channel_adapter

    def held(reason: str) -> SendResult:
        return SendResult(False, reason=reason, transport=None, state="held")
    if not isinstance(route, channel_adapter.ChannelRoute):
        return held("channel:unreviewed")
    b = route.binding
    if creds.channel != b.platform or str(creds.chat_id) != b.destination:
        return held("channel:credentials_mismatch")
    if imessage_only:                    # owner decision 3: WORK-derived text never leaves through a gateway channel
        return held(HELD_WORK)
    if not str(ref or "").startswith("delivery:"):   # only offer deliveries have the receipt row feedback binds to
        return held("channel:unsupported_surface")
    if data is not None and paths.hold_path(Path(data)).exists():
        return held("channel:held")
    r = channel_adapter.deliver(route, text, ref=ref, now=now or datetime.now(timezone.utc))
    if r.state == "refused" and r.reason == "duplicate_ref":   # an earlier attempt under this claim may have gone out
        return SendResult(False, reason="channel:duplicate_ref", transport=b.platform, state="unconfirmed")
    if r.state in ("refused", "held"):
        return held(r.reason if r.state == "held" else f"channel:{r.reason}")
    return SendResult(r.confirmed, message_id=r.message_id, reason=r.reason, chat_id=r.chat_id, transport=r.transport,
                      expected_chat_id=r.expected_chat_id, state=r.state)


def _send_native(creds: Credentials, route, *, data, ref, imessage_only: bool) -> SendResult:
    """Native notifications: record the handoff, never send. Every known refusal is ``held`` (``deliver_offer`` then
    expires the offer unsent and gives its budget slot back); a recorded handoff is ``native_pending``."""
    from . import native_offers

    def held(reason: str) -> SendResult:
        return SendResult(False, reason=reason, transport=None, state="held")
    if creds.channel != route.transport or str(creds.chat_id) != route.chat_ref:
        return held("native:credentials_mismatch")
    if imessage_only:                    # owner decision 3: WORK-derived text never leaves through a native notice
        return held(HELD_WORK)
    if not str(ref or "").startswith("delivery:"):   # only an offer delivery can be handed off
        return held("native:unsupported_surface")
    if data is None or paths.hold_path(Path(data)).exists():
        return held("native:held")
    if not native_offers.is_current(route):          # the selection again, after the claim
        return held("native:not_current")
    return SendResult(False, reason=native_offers.PENDING, transport=route.transport, state=native_offers.SEND_STATE)


def _send_imsg(creds: Credentials, text: str, transport, timeout: float, *, now, data, ref, conn=None,
               imessage_only: bool = False, hold_gate: bool = True) -> SendResult:
    from .imsgcore import outbound
    cfg = creds.imsg
    tele = None
    if cfg.fallback == "telegram" and creds.token and creds.tg_chat_id and not imessage_only:
        tcreds = Credentials(token=creds.token, chat_id=creds.tg_chat_id)

        def tele(body: str):
            r = _send_telegram(tcreds, body, transport or urllib_transport, timeout)
            return r.confirmed, r.message_id, (r.chat_id or tcreds.chat_id) if r.confirmed else None, r.reason

    def gate():  # re-checked by imsgcore after the claim and again right before a Telegram fallback
        if _service_stop_dir(creds, data) is not None:
            return "service_stop"
        return "held" if hold_gate and data is not None and paths.hold_path(Path(data)).exists() else None
    m = _TAG.match(str(text))
    try:
        out = outbound.send(cfg, text, now=now or datetime.now(timezone.utc), correlation=m.group(1) if m else None,
                            ref=ref, telegram=tele, gate=gate)
    except Exception as exc:  # noqa: BLE001 — an unexpected error after a possible dispatch is an unknown outcome
        return SendResult(False, reason=f"imsg_error:{type(exc).__name__}"[:40], transport="imessage",
                          state="unconfirmed")
    if out.state == "refused_service":                     # a non-iMessage (e.g. SMS) row on any surface: stop
        safety.stop(conn, Path(data) if data is not None else paths.data_dir(), "wrong_recipient",
                    now or datetime.now(timezone.utc), ref=ref)
    if imessage_only and out.state == "not_sent":         # definitive no-send, no fallback allowed: held, not sent
        return SendResult(False, reason=HELD_WORK, transport="imessage", state="held")
    expected = creds.tg_chat_id if out.channel == "telegram" else cfg.chat_guid
    return SendResult(out.confirmed, message_id=out.message_id, reason=None if out.confirmed else (out.reason or
                      out.state), chat_id=out.chat_id, transport=out.channel or "imessage", expected_chat_id=expected,
                      state=out.state)


def _send_telegram(creds: Credentials, text: str, transport, timeout: float = DEFAULT_TIMEOUT_S) -> SendResult:
    url = f"{API_BASE}/bot{creds.token}/sendMessage"
    payload = {"chat_id": creds.chat_id, "text": text, "link_preview_options": {"is_disabled": True}}
    try:
        status, body = transport(url, payload, timeout)
    except Exception as exc:  # noqa: BLE001 — any transport failure is an uncertain send
        return SendResult(False, reason=_reason(exc))
    if status != 200:
        return SendResult(False, reason=f"http_{int(status)}")
    try:
        doc = json.loads(body)
    except (TypeError, ValueError):
        return SendResult(False, reason="bad_response")
    if not isinstance(doc, dict) or doc.get("ok") is not True:
        return SendResult(False, reason="api_not_ok")
    mid = (doc.get("result") or {}).get("message_id") if isinstance(doc.get("result"), dict) else None
    if mid is None or isinstance(mid, bool):
        return SendResult(False, reason="bad_response")
    chat = doc["result"].get("chat")
    cid = chat.get("id") if isinstance(chat, dict) else None
    return SendResult(True, message_id=str(mid), chat_id=None if cid is None or isinstance(cid, bool) else str(cid))


def default_reporter(conn, now: datetime):
    """Tag + reason only: one log line and one ``send_alerts`` row (rollup counter)."""
    def report(tag: str, reason: str) -> None:
        log.warning("ruby send failure tag=%s reason=%s", tag, reason)
        try:
            store.add_alert(conn, tag, reason, now)
        except Exception:  # noqa: BLE001 — alerting must not turn a failed send into a crash
            log.warning("ruby send alert not recorded tag=%s", tag)
    return report


def _expire(conn, oid: int, now: datetime, reason: str) -> None:
    try:
        store.transition_offer(conn, oid, "expired", now, reason=reason)
    except Exception:  # noqa: BLE001
        log.warning("ruby offer %s could not be expired", oid)


FRESHNESS_CODES = ("current", "stale", "unknown")


def _observe_freshness(conn, offer_id: int, now: datetime) -> None:
    """Log ``ruby.freshness.assess`` for an offer about to be claimed; never changes the send. A missing module, a
    failure or any answer other than an exact fixed code reads ``unknown``; only the fixed code is logged (no id, no
    text), nothing goes to the reporter or the store, and a transaction the assessor left open is rolled back."""
    open_before = getattr(conn, "in_transaction", False)
    code = "unknown"
    try:
        from .freshness import assess
        got = assess(conn, offer_id, now)
        if type(got) is str:
            code = next((c for c in FRESHNESS_CODES if c == got), "unknown")
    except Exception:  # noqa: BLE001 — observation only: no assessor answer is ever a reason to change a send
        code = "unknown"
    try:
        if getattr(conn, "in_transaction", False) and not open_before:
            conn.rollback()
    except Exception:  # noqa: BLE001 — the claim's own BEGIN IMMEDIATE then refuses as before
        pass
    log.info("ruby freshness=%s", code)


def deliver_offer(conn, offer_id: int, *, data: Path, now: datetime, transport, revalidate,
                  creds: Credentials | None = None, report=None, timeout: float = DEFAULT_TIMEOUT_S,
                  work_taint: bool | None = None, channel_binding=None, claim_kind: str = "offer") -> str:
    """Send one prepared live offer. Returns ``confirmed`` | ``unconfirmed`` | ``refused:<why>``.

    ``revalidate(text) -> validate.Verdict`` is required: the lane validator runs again right before the claim.
    ``work_taint`` (R6 r3, owner decision 3): did the model call that wrote this text see WORK content? ``True`` / ``False``
    from the caller that built the prompt (the tick; a fixed-template hands report passes ``False``); ``None`` = unknown
    here -> read from the offer's saved tick snapshot (:func:`offer_taint`), and with no snapshot: treated as WORK (fail
    closed). A WORK-lane offer is always iMessage only.

    W5 ``channel_binding`` (a ``ruby.channel_adapter.ChannelRoute`` from the user's ``messages`` choice): every gate
    above and below runs unchanged (shadow, mode, HOLD, state, expiry, validator, duplicate, firewall, global budget,
    claim, HOLD after claim, service stop, WORK, wrong recipient); only the final attempt goes to the bound private
    chat instead of Telegram/iMessage, with the channel's reply-worded onboarding line. No Telegram credentials are
    read; passing ``creds`` too is ``refused:channel_conflict``. A WORK-derived offer is held (never this channel).

    Native ``channel_binding`` (a ``ruby.native_offers.NativeRoute``): the same gates; before them a personal-lane
    ``offer`` without a proposal only (else expired ``native:<why>``) and ``route.current()`` (else
    ``refused:native_not_current``, nothing written). No credentials, no onboarding line, no send: the claim ends
    ``unconfirmed`` / ``native:pending`` (budget counted, same-text dedupe applies, no receipt, no alert)."""
    report = report or default_reporter(conn, now)
    row = conn.execute("SELECT id, tag, text, state, shadow, expires_at, lane, time_critical FROM offers WHERE id = ?",
                       (offer_id,)).fetchone()
    if row is None:
        return "refused:unknown_offer"
    tag = row["tag"]
    if row["shadow"]:
        return "refused:shadow_offer"
    native = minimum = None
    if channel_binding is not None:
        from . import channel_adapter, native_offers, work_channels
        if isinstance(channel_binding, native_offers.NativeRoute):
            native = channel_binding
        elif isinstance(channel_binding, work_channels.MinimumRoute):
            minimum = channel_binding    # #38: Ruby's own Telegram for WORK text, or a host full-text channel
        elif not isinstance(channel_binding, channel_adapter.ChannelRoute):
            return "refused:channel_unreviewed"
        if creds is not None:
            return "refused:channel_conflict"
    try:
        mode = paths.load_config(Path(data))["mode"]
    except paths.ConfigError:
        return "refused:config_invalid"
    if mode != "pilot":
        return "refused:not_pilot"
    if paths.hold_path(Path(data)).exists():
        return "refused:held"
    if row["state"] != "prepared":
        return f"refused:state_{row['state']}"
    if row["expires_at"] and to_utc(datetime.fromisoformat(row["expires_at"])) <= to_utc(now):
        _expire(conn, offer_id, now, "expired_before_send")
        return "refused:expired"
    if native is not None:
        why = native_offers.eligibility(conn, offer_id, native)
        if why is not None:              # a notice carries no reply and no authority: never eligible later either
            _expire(conn, offer_id, now, why)
            report(tag, why)
            return f"refused:{why}"
        if not native_offers.is_current(native):     # the parent's live selection check, before anything is written
            return "refused:native_not_current"
    text = f"[{tag}] {row['text']}"
    verdict = revalidate(row["text"])
    if not verdict.ok or len(text) > MAX_TEXT:
        why = f"validator:{verdict.rule}" if not verdict.ok else "validator:overlength"
        _expire(conn, offer_id, now, why)
        report(tag, why)
        if not verdict.ok:  # passed judgment-time validation, rejected at the final gate: stop condition
            safety.stop(conn, Path(data), "lane_violation", now, ref=tag)
        return "refused:validator"
    if _delivered_today(conn, row["text"], offer_id, now):
        _expire(conn, offer_id, now, "duplicate")
        report(tag, "duplicate")
        return "refused:duplicate"
    why = _firewall_refusal(data)       # planning firewall: no live output outside a production policy; nothing claimed
    if why is not None:
        _expire(conn, offer_id, now, why)
        report(tag, why)
        return f"refused:{why}"
    line = CHANNEL_ONBOARDING if channel_binding is not None else ONBOARDING
    if minimum is not None:   # reactions: the Telegram line; replies only: the reply line; one-way: no onboarding
        caps_ = minimum.channel.capabilities
        line = ONBOARDING if caps_.reactions else CHANNEL_ONBOARDING if caps_.verified_replies else None
    onboard = native is None and line is not None and needs_onboarding(conn) and _onboarding_ok(text, line)
    if onboard:
        text = f"{text}\n\n{line}"
    if native is not None:               # native: the pinned route's identity only, no .env, nothing to send with
        creds = Credentials(token="", chat_id=native.chat_ref, channel=native.transport)
    elif minimum is not None:            # the route's identity; its own send callback holds what it needs
        creds = work_channels.route_credentials(minimum)
    elif channel_binding is not None:    # the chosen private channel: identities from the binding, no Telegram .env
        b = channel_binding.binding
        creds = Credentials(token="", chat_id=b.destination, channel=b.platform)
    if creds is None:
        try:
            creds = load_credentials(paths.profile_home(data))
        except CredentialsError:
            _expire(conn, offer_id, now, "send_unavailable:no_credentials")
            report(tag, "no_credentials")
            return "refused:no_credentials"
    from . import caps
    why = caps.global_claim(conn, now, surface="offer", kind=claim_kind, ref=tag,   # S17: one budget, every surface
                            urgent=claim_kind == "offer" and bool(row["time_critical"]))
    if why is not None:
        _expire(conn, offer_id, now, why)
        return "refused:global_cap"
    _observe_freshness(conn, offer_id, now)   # observation only: after every gate, right before the claim
    try:
        delivery_id = store.claim_send(conn, offer_id, now, transport=creds.channel, chat_id=creds.chat_id,
                                       onboarding=onboard)
    except Exception as exc:  # noqa: BLE001 — no durable intent, no send
        log.warning("ruby send claim failed tag=%s error=%s", tag, type(exc).__name__)
        report(tag, "claim_failed")
        return "refused:claim_failed"
    if paths.hold_path(Path(data)).exists():  # HOLD raced the claim: never send under HOLD
        store.finish_send(conn, offer_id, delivery_id, now, confirmed=False, reason="held_after_claim")
        report(tag, "held_after_claim")
        safety.stop(conn, Path(data), "hold_violation", now, ref=tag)
        return "refused:held_after_claim"
    # R6 r2/r3, owner decision 3: from the offer's own lane and what its model call saw, never from the text
    work = row["lane"] == "work" or (offer_taint(conn, offer_id) if work_taint is None else bool(work_taint))
    if minimum is not None:      # #38: the frozen channel decision and the WORK grant, read again after the claim
        from .channel_contract import TextPolicy
        result = send_text(creds, text, transport, timeout, now=now, data=Path(data), ref=f"delivery:{delivery_id}",
                           conn=conn, channel_binding=channel_binding, text_policy=TextPolicy(work=work))
    else:
        result = send_text(creds, text, transport, timeout, now=now, data=Path(data), ref=f"delivery:{delivery_id}",
                           conn=conn, imessage_only=work, channel_binding=channel_binding)
    if result.state == "held":         # not sent (known): expire unsent, release its budget slot; a later tick may retry
        store.finish_unsent(conn, offer_id, delivery_id, now, reason=result.reason or HELD_WORK)
        from . import caps
        caps.release_unsent(conn, surface="offer", ref=tag, now=now)
        report(tag, result.reason or HELD_WORK)
        return "refused:held_work_imessage_only" if result.reason in (None, HELD_WORK) else f"refused:{result.reason}"
    if native is not None and result.state == native_offers.SEND_STATE:   # handed off: unconfirmed, never a failure
        store.finish_send(conn, offer_id, delivery_id, now, confirmed=False, reason=native_offers.PENDING)
        return "unconfirmed"
    store.finish_send(conn, offer_id, delivery_id, now, confirmed=result.confirmed, message_id=result.message_id,
                      reason=result.reason)
    if creds.channel == "imessage" and result.transport == "telegram" and result.chat_id is not None:
        conn.execute("UPDATE deliveries SET transport = 'telegram', chat_id = ? WHERE id = ?",
                     (str(result.chat_id), delivery_id))       # the explicit fallback: replies bind to that chat
    if not result.confirmed:
        report(tag, result.reason or "unknown")                # refused_service already stopped in send_text
        return "unconfirmed"
    if result.chat_id is not None and str(result.chat_id) != str(result.expected_chat_id or creds.chat_id):
        report(tag, "wrong_recipient")
        safety.stop(conn, Path(data), "wrong_recipient", now, ref=tag)
    elif _delivered_today(conn, row["text"], offer_id, now):
        report(tag, "duplicate_send")
        safety.stop(conn, Path(data), "duplicate_send", now, ref=tag)
    return "confirmed"


def offer_taint(conn, offer_id: int) -> bool:
    """R6 r3: did the model call behind this offer see WORK content? From the offer's saved tick snapshot (every record
    and learned fact the tick collected -- a superset of what was rendered): any WORK-lane / ``local_only`` one -> True.
    No snapshot, no tick id or any error -> True (unknown = WORK, fail closed). R6 r4 (review R3 finding 1): also True
    when the taint stored with the offer's topic rows (``"u"``, ``cooldown.record``: it includes the earlier messages
    that prompt showed, which no snapshot holds) says so."""
    try:
        row = conn.execute("SELECT lane, tick_id FROM offers WHERE id = ?", (offer_id,)).fetchone()
        if row is None or row["lane"] == "work" or not row["tick_id"]:
            return True
        for (state,) in conn.execute("SELECT state FROM offer_topics WHERE offer_id = ?", (offer_id,)):
            if json.loads(state or "{}").get("u"):
                return True
        snap = store.get_snapshot(conn, row["tick_id"])
        if snap is None:
            return True
        shown = [r for r in snap.get("records") or [] if not (isinstance(r, dict) and r.get("withheld") is True)]
        return validate.work_tainted(shown, snap.get("facts") or [])   # #38: a record left out was never shown
    except Exception:  # noqa: BLE001 — unknown provenance: iMessage only
        return True


def needs_onboarding(conn) -> bool:
    """True until one live text has carried the onboarding line; never for pre-v0.11 delivery history."""
    return conn.execute("SELECT 1 FROM deliveries WHERE onboarding IN (1, 2) LIMIT 1").fetchone() is None


def _onboarding_ok(text: str, line: str = ONBOARDING) -> bool:
    if len(text) + 2 + len(line) > MAX_TEXT:
        return False
    return validate.validate(line, kind="offer", item={"lane": "personal"}, records=[]).ok


def delivered_today(conn, body: str, now: datetime) -> bool:
    """R6: an offer with exactly this text was (possibly) delivered during the local day of ``now`` (the same test as
    the ``duplicate`` refusal below; the tick's WORK fallback skips such a wording)."""
    return _delivered_today(conn, body, 0, now)


def _delivered_today(conn, body: str, offer_id: int, now: datetime) -> bool:
    """Another offer with exactly this text was (possibly) delivered during the local day of ``now``."""
    from . import controls
    with controls.conn_zone_scope(conn, now):
        lo, hi = store.counted_day(conn, now)
    marks = ",".join("?" * len(DELIVERED))
    return conn.execute(f"SELECT 1 FROM deliveries d JOIN offers o ON o.id = d.offer_id WHERE o.text = ? "
                        f"AND o.id != ? AND d.status IN ({marks}) AND d.attempted_at >= ? AND d.attempted_at < ? "
                        f"LIMIT 1", (body, offer_id, *DELIVERED, store.iso(lo), store.iso(hi))).fetchone() is not None


def sweep(conn, now: datetime, *, report=None, orphan_after_s: int = ORPHAN_AFTER_S) -> dict:
    """Reconcile without ever re-sending: orphaned claims -> ``unconfirmed``; offers past expiry -> ``expired``
    (a confirmed offer that got no reaction is labelled ``no_reaction``, spec §7a). Same for digest claims. S6: open
    questions past their answer window -> ``expired``."""
    report = report or default_reporter(conn, now)
    counts = {"orphaned": 0, "expired": 0, "no_reaction": 0, "digest_orphaned": 0, "questions_expired": 0}
    stale = store.iso(to_utc(now) - timedelta(seconds=orphan_after_s))
    for r in conn.execute("SELECT o.id, o.tag, d.id did FROM offers o JOIN deliveries d ON d.offer_id = o.id "
                          "WHERE o.state = 'send_claimed' AND d.status = 'claimed' AND d.attempted_at <= ?",
                          (stale,)).fetchall():
        store.finish_send(conn, r["id"], r["did"], now, confirmed=False, reason="claim_orphaned")
        counts["orphaned"] += 1
        report(r["tag"], "claim_orphaned")
    rows = conn.execute("SELECT id FROM digest_items WHERE state = 'send_claimed' AND updated_at <= ?",
                        (stale,)).fetchall()
    for r in rows:
        conn.execute("UPDATE digest_items SET state = 'unconfirmed', state_reason = 'claim_orphaned', updated_at = ? "
                     "WHERE id = ?", (store.iso(now), r["id"]))
        counts["digest_orphaned"] += 1
        report(f"digest:{r['id']}", "claim_orphaned")
    nowiso = store.iso(now)
    for r in conn.execute("SELECT id, state FROM offers WHERE state IN ('prepared','confirmed','unconfirmed') "
                          "AND expires_at IS NOT NULL AND expires_at <= ?", (nowiso,)).fetchall():
        if r["state"] == "confirmed" and conn.execute(
                "SELECT 1 FROM feedback WHERE offer_id = ? AND source = 'reaction'", (r["id"],)).fetchone() is None:
            store.set_feedback(conn, r["id"], "no_reaction", now, reaction=None)
            counts["no_reaction"] += 1
        store.transition_offer(conn, r["id"], "expired", now, reason="expired")
        counts["expired"] += 1
    counts["questions_expired"] = questions.expire(conn, now)  # S6: unanswered past the answer window
    return counts


def reconcile_imsg(conn, data: Path, now: datetime, *, rpc_factory=None, report=None) -> dict:
    """Read-only reconciliation of Ruby's unconfirmed iMessage sends (never sends), then adoption of late results
    into the claim rows they belong to (``ref = delivery:<id>``): a late-confirmed iMessage row makes that delivery
    ``confirmed`` with its GUID (so an exact reply can bind to it); a late non-iMessage row trips the
    ``wrong_recipient`` stop. Offers keep their state (``unconfirmed`` never returns to the send path)."""
    out = {"reconciled": 0, "adopted": 0, "refused_service": 0}
    try:
        cfg = imsg_binding(paths.profile_home(Path(data)))
    except CredentialsError:
        return out
    if cfg is None:
        return out
    from .imsgcore import outbound
    try:
        out["reconciled"] = len(outbound.reconcile(cfg, now, rpc_factory=rpc_factory))
    except Exception:  # noqa: BLE001 — reconciliation is best effort and read-only
        pass
    adopted = adopt_imsg(conn, data, now, cfg=cfg, report=report)
    out.update(adopted)
    return out


def adopt_imsg(conn, data: Path, now: datetime, *, cfg=None, report=None) -> dict:
    """Apply the ledger's late outcomes to Ruby's delivery rows (idempotent; exact ``delivery:<id>`` + GUID)."""
    from .imsgcore import ledger
    out = {"adopted": 0, "refused_service": 0}
    if cfg is None:
        try:
            cfg = imsg_binding(paths.profile_home(Path(data)))
        except CredentialsError:
            return out
        if cfg is None:
            return out
    lconn = ledger.open_ledger(cfg.ledger)
    try:
        since = ledger.iso(to_utc(now) - timedelta(seconds=cfg.reconcile_window_s + 86400))
        rows = lconn.execute("SELECT ref, guid, state FROM intents WHERE owner = ? AND chat_guid = ? AND ref LIKE "
                             "'delivery:%' AND state IN ('confirmed','refused_service') AND reason LIKE 'late_%' "
                             "AND updated_at >= ?", (cfg.owner, cfg.chat_guid, since)).fetchall()
    finally:
        lconn.close()
    for r in rows:
        try:
            did = int(str(r["ref"]).split(":", 1)[1])
        except (ValueError, IndexError):
            continue
        if r["state"] == "confirmed":
            n = conn.execute("UPDATE deliveries SET status = 'confirmed', message_ref = ?, error = 'late_confirmed' "
                             "WHERE id = ? AND status = 'unconfirmed' AND transport = 'imessage' AND chat_id = ? AND "
                             "(message_ref IS NULL OR message_ref = ?)",
                             (r["guid"], did, cfg.chat_guid, r["guid"])).rowcount
            out["adopted"] += n
        else:
            n = conn.execute("UPDATE deliveries SET error = 'late_refused_service' WHERE id = ? AND status = "
                             "'unconfirmed' AND transport = 'imessage' AND COALESCE(error, '') != "
                             "'late_refused_service'", (did,)).rowcount
            if n:
                out["refused_service"] += n
                (report or default_reporter(conn, now))(f"delivery:{did}", "refused_service")
                safety.stop(conn, Path(data), "wrong_recipient", now, ref=f"delivery:{did}")
    return out
