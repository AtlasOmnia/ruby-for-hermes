"""ruby_feedback — Hermes plugin for the ``ruby`` profile only (installed there by ``rubyctl install``).

Three supported extension points, nothing else (no tools, no commands, no platform actions, no Hermes core edits):

- ``gateway_platform_event`` (observer; the gateway has already authorized the actor): a Telegram ``reaction``
  on one of Ruby's messages becomes a feedback label (spec §7a). The callback always returns ``None``: a reaction
  never starts a model turn and never produces a reply.
- ``pre_gateway_dispatch`` (S6, observer only — always returns ``None``, never skips or rewrites): a Telegram reply
  to the message that carried one of Ruby's open questions is stored as the user's answer (spec §11) before any model
  turn, so recording it needs no turn and no cloud. This hook runs before gateway auth, so the code accepts only a
  reply in Ruby's own home chat (``TELEGRAM_HOME_CHANNEL`` in the profile ``.env``, else the ``config.yaml`` telegram
  ``home_channel``) from a non-bot, to a message id Ruby itself sent there; in a group home chat the sender's user id
  must also be on ``TELEGRAM_ALLOWED_USERS`` (``ruby.questions.record_reply``). The message then continues to Ruby's
  chat. v0.11: under the same rules, a reply of exactly "too much" to one of Ruby's live texts labels that offer
  ``not_useful`` (``ruby.feedback.record_text_feedback``), the fatigue signal the onboarding line describes. S10: a reply
  "undo" (or a ↩️ reaction) on a message that carries an executed action queues a hands undo, and a 👍 on an ask-level
  action offer queues the request (``ruby.acting``; still no model turn, no reply). Reaction
  feedback in a group needs the bot to be a group administrator (Telegram only delivers
  ``message_reaction`` updates to admin bots in groups); ``rubyctl verify`` / ``status`` warn when it is not.
- S17 (v0.18.0) ``pre_gateway_dispatch`` also handles, by code and before any model turn: the phone commands
  ``stop`` / ``stop today`` / ``pause Nh`` / ``resume`` (``ruby.phone``; exact forms, home chat, a sender on
  ``TELEGRAM_ALLOWED_USERS``) and the apply word ``go`` (``do it`` on an action offer) as a reply bound to one exact
  Ruby message (``ruby.feedback`` → grants). For those — and only those — it returns ``{"action": "skip"}`` (the
  installed gateway drops the event before auth / dispatch; verified read-only in Hermes
  ``gateway/run_inbound_hooks.py`` ``_hm_pre_gateway_dispatch_hook``) and sends one fixed confirmation through
  Ruby's sender. 👍 stays feedback only. Every other message is untouched (``None``).
- ``pre_llm_call``: Ruby's own chat turns get the currently open offers (≤ 5: tag, state, validated text) as a
  delimited, attributed data block (spec §7). Returns ``None`` outside the ``ruby`` profile.

- iMessage (platform ``imsg``, the ``ruby_imsg`` platform plugin): the same ``pre_gateway_dispatch`` rules run for
  events the imsg adapter admitted, with Ruby's local ``imsg.json`` binding as the home chat / allowed sender. A reply
  must target a GUID registered to owner ``ruby`` in the imsg ownership ledger, else the event is skipped
  (``ruby_imsg_unbound``: assistant-owned / unknown-origin replies never fall into Ruby, not even as a chat turn). A
  plain (non-reply) message reaches Ruby only when the binding names Ruby the chat's ``plain_owner``. A generic
  consent word (go / yes / undo ...) that is not bound to an open Ruby request never authorizes anything: Ruby sends
  one fixed clarification at most once per 6 h and skips the turn (``ruby_clarify``). Text such as "RUBY" or
  another owner's prefix (for example "ASSISTANT") in a message is never authentication. Confirmations go out through Ruby's sender (iMessage, ``RUBY``
  prefix).

- Phase A (owner decision D1): an iMessage tapback reaches ``gateway_platform_event`` as ``platform="imsg"``,
  ``event_type="reaction"`` (the ``ruby_imsg`` adapter forwards it only after its own bound-chat / sender /
  first-seen / owned-GUID checks, through the gateway's auth boundary). Here it is checked again against Ruby's binding
  and the ownership ledger (owner ``ruby``, the bound chat) and becomes one feedback label
  (``ruby.feedback.record_tapback``). It never reaches the reply path, ``acting``, a grant, ``phone.confirm`` or a
  model turn.

All callbacks are inert unless the active Hermes home is the ``ruby`` profile and Ruby's store already exists at the
current schema (never creates or migrates it), and all swallow their own errors.

The logic lives in the installed Ruby package (``<profile>/scripts/ruby``, or ``RUBY_PACKAGE_DIR``), loaded under a
private module name so nothing is added to ``sys.path``.

Provider offline (spec §7, finding from code reading, Hermes 8fc03744473): a failed Ruby chat turn is **not**
silent. The gateway maps provider/connection failures to a fixed, sanitized reply (``gateway.errors.unreachable`` —
"The AI model service isn't reachable right now …", or ``connection_unknown`` / ``provider_kept_failing`` /
``generic_failed`` / a ``LocalRuntimeUnavailableError`` sentence), so no extra reply hook is registered here.
"""
from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("ruby_feedback")

PROFILE = "ruby"
_PKG_NAME = "_ruby_feedback_runtime"
_lock = threading.Lock()
_loaded: dict[str, object] = {}
TRANSPORT = None   # Telegram transport for confirmations (None = Ruby's urllib transport; tests inject a fake)
IMSG_PLATFORM = "imsg"
CONSENT_WORDS = frozenset({"go", "do it", "yes", "y", "yes please", "ok", "okay", "sure", "undo", "approve",
                           "confirm", "do that", "go ahead"})
CLARIFY = "To act on something, reply go directly to the exact Ruby message it belongs to."
_UNBOUND = {"action": "skip", "reason": "ruby_imsg_unbound"}


def _home() -> Path | None:
    try:
        from hermes_constants import get_hermes_home  # the profile-scoped home in gateway/agent processes
        return Path(get_hermes_home())
    except Exception:  # noqa: BLE001 — outside Hermes (tests): the env var
        env = os.environ.get("HERMES_HOME")
        return Path(env) if env else None


def _ruby_home() -> Path | None:
    home = _home()
    return home if home is not None and home.name == PROFILE else None


def _package_dir(home: Path) -> Path:
    env = os.environ.get("RUBY_PACKAGE_DIR")
    return Path(env) if env else home / "scripts" / "ruby"


def _modules(home: Path):
    """(store, feedback, questions, sender, phone) from the installed Ruby package, loaded once per package dir under a
    private name."""
    pkg = _package_dir(home)
    key = str(pkg.resolve())
    with _lock:
        if key in _loaded:
            return _loaded[key]
        if not (pkg / "__init__.py").exists():
            raise ImportError("ruby package not installed")
        name = f"{_PKG_NAME}_{len(_loaded)}"
        spec = importlib.util.spec_from_file_location(name, pkg / "__init__.py", submodule_search_locations=[str(pkg)])
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        mods = tuple(importlib.import_module(f"{name}.{m}")
                     for m in ("store", "feedback", "questions", "sender", "phone"))
        _loaded[key] = mods
        return mods


def _now() -> datetime:
    raw = os.environ.get("RUBY_NOW")
    if raw:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is not None:
            return dt
    return datetime.now(timezone.utc)


def _open(home: Path):
    store, feedback, _q, _s, _p = _modules(home)
    conn = store.open_existing(home / "workspace")
    return conn, feedback


def on_platform_event(platform=None, event_type=None, payload=None, **_kwargs):
    """Observer: label a reaction; never replies, never starts a turn (always returns None)."""
    if platform == IMSG_PLATFORM and event_type == "reaction" and isinstance(payload, dict):
        _imsg_reaction(payload)
        return None
    try:
        if platform != "telegram" or event_type != "reaction" or not isinstance(payload, dict):
            return None
        home = _ruby_home()
        if home is None:
            return None
        conn, feedback = _open(home)
        if conn is None:
            return None
        try:
            feedback.record_reaction(conn, chat_id=payload.get("chat_id"), message_id=payload.get("message_id"),
                                     emojis=payload.get("emojis") or [], now=_now())
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 — an observer must never break the adapter loop
        log.debug("ruby_feedback reaction not recorded: %s", type(exc).__name__)
    return None


def _imsg_reaction(payload: dict) -> None:
    """F9: report the outcome to the adapter through the envelope's ``ack`` dict (``labelled`` or a drop code), so
    the adapter counts ``reaction_forwarded`` only for a written label. Errors are logged with a code, never silent."""
    try:
        home = _ruby_home()
        code = "not_ruby_home" if home is None else _imsg_tapback(home, payload)
    except Exception as exc:  # noqa: BLE001 — an observer must never break the adapter loop
        code = "hook_error:" + type(exc).__name__
        log.warning("ruby_feedback: tapback not recorded (code=%s)", code)
    ack = payload.get("ack")
    if isinstance(ack, dict):
        ack["result"] = code


def _imsg_tapback(home: Path, payload: dict) -> str:
    """A tapback forwarded by the imsg adapter -> a label, only on a GUID Ruby owns in Ruby's bound chat.
    -> ``labelled`` or the drop code (text-free)."""
    store, feedback, _questions, sender, _phone = _modules(home)
    ledger = importlib.import_module(f"{store.__name__.rsplit('.', 1)[0]}.imsgcore.ledger")
    try:
        cfg = sender.imsg_binding(home)
    except sender.CredentialsError:
        return "no_binding"
    target, add = payload.get("message_id"), payload.get("is_add")
    if cfg is None or cfg.owner != PROFILE:
        return "not_ruby_binding"
    if str(payload.get("chat_id")) != cfg.chat_guid:
        return "other_chat"
    if not isinstance(target, str) or not target or not isinstance(add, bool):
        return "malformed"
    lconn = ledger.open_ledger(cfg.ledger)
    try:
        own = ledger.owner_of(lconn, target)
    finally:
        lconn.close()
    if own is None or own["owner"] != cfg.owner or own["chat_guid"] != cfg.chat_guid:
        return "not_owned"
    conn = store.open_existing(home / "workspace")
    if conn is None:
        return "no_store"
    try:
        got = feedback.record_tapback(conn, chat_id=cfg.chat_guid, message_id=target,
                                      reaction_type=payload.get("reaction_type"), is_add=add, now=_now())
    finally:
        conn.close()
    return "labelled" if got else "no_label"


def _reply_home(source) -> Path | None:
    """Ruby's profile home for this message: the active home when it is Ruby's, else (shared multiplexed gateway)
    ``<root>/profiles/ruby`` when the message is routed to the ``ruby`` profile. Anything else: None (inert)."""
    home = _ruby_home()
    if home is not None:
        return home
    if getattr(source, "profile", None) != PROFILE:
        return None
    base = _home()
    if base is None:
        return None
    root = base.parent.parent if base.parent.name == "profiles" else base
    cand = root / "profiles" / PROFILE
    return cand if cand.is_dir() else None


def pre_gateway_dispatch(event=None, **_kwargs):
    """Record replies to Ruby's questions (observer). S17: a phone control command or a bound ``go`` reply from the
    authorized user is handled here by code and then skipped (no model turn); everything else returns None."""
    try:
        source = getattr(event, "source", None)
        if source is None or getattr(event, "internal", False):
            return None
        platform = getattr(getattr(source, "platform", None), "value", getattr(source, "platform", None))
        if platform == IMSG_PLATFORM:
            home = _reply_home(source)
            return None if home is None else _imsg_dispatch(home, event, source)
        if platform != "telegram":
            return None
        home = _reply_home(source)
        if home is None:
            return None
        store, feedback, questions, sender, phone = _modules(home)
        ident = questions.home_identity(home)
        if not ident["home_chat_id"]:
            return None
        uid = getattr(source, "user_id", None)
        text = getattr(event, "text", None)
        mid = getattr(event, "message_id", None)
        now = _now()
        if phone.parse(text) is not None:                 # S17: stop / stop today / pause Nh / resume
            conn = store.open_existing(home / "workspace")
            try:
                out = phone.handle(home, conn, ident=ident, chat_id=getattr(source, "chat_id", None), user_id=uid,
                                   from_bot=bool(getattr(source, "is_bot", False)), message_id=mid, text=text,
                                   now=now, transport=TRANSPORT)
            finally:
                if conn is not None:
                    conn.close()
            return {"action": "skip", "reason": "ruby_control"} if out is not None else None
        reply_to = getattr(event, "reply_to_message_id", None)
        if reply_to is None:
            return None
        conn = store.open_existing(home / "workspace")
        if conn is None:
            return None
        try:
            kw = dict(home_chat_id=ident["home_chat_id"], chat_id=getattr(source, "chat_id", None),
                      chat_type=getattr(source, "chat_type", None), from_bot=bool(getattr(source, "is_bot", False)),
                      reply_to_message_id=reply_to, text=text, now=now,
                      sender_id=str(uid) if uid is not None else None, allowed_users=ident["allowed_users"])
            out = None
            if questions.record_reply(conn, **kw) is None:
                # v0.11 "too much"; S10 "undo"; S16c Day Driver words; S17 "go" / "do it" (grants)
                out = feedback.record_text_feedback(conn, message_id=str(mid) if mid is not None else None, **kw)
            if isinstance(out, dict) and out.get("confirm"):
                phone.confirm(conn, home, out["confirm"], now, TRANSPORT)
                return {"action": "skip", "reason": "ruby_consent"}
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 — an observer must never break inbound dispatch
        log.debug("ruby_feedback reply not recorded: %s", type(exc).__name__)
    return None


def _consent_word(text) -> bool:
    norm = " ".join(str(text or "").lower().replace("!", " ").replace(".", " ").replace(",", " ").split())
    return norm in CONSENT_WORDS


def _imsg_dispatch(home: Path, event, source):
    """An imsg-admitted event for Ruby's profile. Fail closed: anything not provably Ruby's is skipped."""
    store, feedback, questions, sender, phone = _modules(home)
    ledger = importlib.import_module(f"{store.__name__.rsplit('.', 1)[0]}.imsgcore.ledger")
    try:
        cfg = sender.imsg_binding(home)
    except sender.CredentialsError:
        cfg = None
    if cfg is None:
        return _UNBOUND
    chat, uid = getattr(source, "chat_id", None), getattr(source, "user_id", None)
    if str(chat) != cfg.chat_guid or str(uid) != cfg.allowed_sender or bool(getattr(source, "is_bot", False)):
        return _UNBOUND
    text, mid = getattr(event, "text", None), getattr(event, "message_id", None)
    reply_to = getattr(event, "reply_to_message_id", None)
    now = _now()
    lconn = ledger.open_ledger(cfg.ledger)
    conn = store.open_existing(home / "workspace")
    try:
        if conn is None:
            return _UNBOUND
        if reply_to is not None:
            own = ledger.owner_of(lconn, str(reply_to))
            if own is None or own["owner"] != cfg.owner or own["chat_guid"] != cfg.chat_guid:
                return _UNBOUND
            sender.adopt_imsg(conn, home / "workspace", now, cfg=cfg)     # a late-confirmed GUID binds at once
        elif not cfg.plain_owner:
            return _UNBOUND
        ident = {"home_chat_id": cfg.chat_guid, "allowed_users": {cfg.allowed_sender}}
        if phone.parse(text) is not None:
            out = phone.handle(home, conn, ident=ident, chat_id=chat, user_id=uid, from_bot=False, message_id=mid,
                               text=text, now=now, transport=TRANSPORT)
            return {"action": "skip", "reason": "ruby_control"} if out is not None else None
        if reply_to is not None:
            kw = dict(home_chat_id=cfg.chat_guid, chat_id=str(chat), chat_type="dm", from_bot=False,
                      reply_to_message_id=str(reply_to), text=text, now=now, sender_id=str(uid),
                      allowed_users={cfg.allowed_sender})
            if questions.record_reply(conn, **kw) is not None:
                return None
            out = feedback.record_text_feedback(conn, message_id=str(mid) if mid is not None else None, **kw)
            if isinstance(out, dict) and out.get("confirm"):
                phone.confirm(conn, home, out["confirm"], now, TRANSPORT)
                return {"action": "skip", "reason": "ruby_consent"}
            if isinstance(out, dict):
                return None
        if _consent_word(text):          # generic consent with no open, bound Ruby request: never an approval
            if ledger.clarify_allowed(lconn, cfg.owner, now):
                phone.confirm(conn, home, CLARIFY, now, TRANSPORT)
            return {"action": "skip", "reason": "ruby_clarify"}
        return None
    finally:
        if conn is not None:
            conn.close()
        lconn.close()


def pre_llm_call(**_kwargs):
    """Inject Ruby's open offers (≤ 5) into Ruby's own turns as attributed data; None elsewhere."""
    try:
        home = _ruby_home()
        if home is None:
            return None
        conn, feedback = _open(home)
        if conn is None:
            return None
        try:
            text = feedback.render_context(feedback.open_offers(conn, _now()))
        finally:
            conn.close()
        return {"context": text} if text else None
    except Exception as exc:  # noqa: BLE001
        log.debug("ruby_feedback context skipped: %s", type(exc).__name__)
        return None


def register(ctx) -> None:
    ctx.register_hook("gateway_platform_event", on_platform_event)
    ctx.register_hook("pre_gateway_dispatch", pre_gateway_dispatch)
    ctx.register_hook("pre_llm_call", pre_llm_call)
