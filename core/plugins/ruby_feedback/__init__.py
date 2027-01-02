"""ruby_feedback — Hermes plugin for the ``ruby`` profile only (installed there by ``rubyctl install``).

The ``ruby_spaces_draft`` tool needs only a description, never a link or a store. The pre-LLM hook can suggest
that the model offer a draft once in a relevant conversation. It cannot control the model's wording. Separately,
``ruby_spaces`` is offered, and /spaces hands over instead of drafting, only while the owner's link is configured:

- ``gateway_platform_event`` (observer; the gateway has already authorized the actor): a Telegram ``reaction``
  on one of Ruby's messages becomes a feedback label (spec §7a). The callback always returns ``None``: a reaction
  never starts a model turn and never produces a reply.
- ``pre_gateway_dispatch`` (S6): explicit ratings of a confirmed output skip the model turn. Otherwise, a Telegram reply
  to the message that carried one of Ruby's open questions is stored as the user's answer (spec §11) before any model
  turn, so recording it needs no turn and no cloud. This hook runs before gateway auth, so the code accepts only a
  reply in Ruby's own home chat (``TELEGRAM_HOME_CHANNEL`` in the profile ``.env``, else the ``config.yaml`` telegram
  ``home_channel``) from a non-bot, to a message id Ruby itself sent there; in a group home chat the sender's user id
  must also be on ``TELEGRAM_ALLOWED_USERS`` (``ruby.questions.record_reply``). The message then continues to Ruby's
  chat. v0.11: under the same rules, a reply of exactly "too much" to one of Ruby's live texts labels that offer
  ``not_useful`` (``ruby.feedback.record_text_feedback``), the fatigue signal the onboarding line describes. S10: a reply
  "undo" (or a ↩️ reaction) on a message that carries an executed action queues a hands undo (a reply "undo" to the
  confirmation of a ``go`` too; before Hands has answered it gets one fixed notice instead), and a 👍 on an ask-level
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
- ``pre_llm_call``: outside Spaces drafts, Ruby's own chat turns get the currently open offers (≤ 5) as a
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

- W7 private channel (``ruby.channel_feedback``; Discord, Matrix, Signal only): ``pre_gateway_dispatch`` runs BEFORE
  gateway auth, so for these platforms it only takes a bounded in-memory note of a private DM (never a label, never
  the store, never a skip). ``post_gateway_admission`` runs after auth, bot admission and routing; the admitted payload
  must match its note exactly (``InboundNotes.admit``), and only then is the reply checked against the user's selected
  channel route (``channel_feedback.gateway_route``: the saved ``messages`` choice resolved by
  ``provider_runtime.resolve`` on the trusted host that ``<package>/hermes_host.py`` ``build_host(workspace)`` builds;
  no host module or no usable choice = no label) and recorded with ``feedback.record_channel_reply``. A label or a
  control word from the bound owner returns ``{"action": "handled"}`` (no model turn; a control word never authorizes
  anything there); everything else proceeds to the normal turn.
- W7 legacy fence: while a ``messages`` choice is saved (or ``providers.json`` cannot be read), the Telegram and
  iMessage paths record no label, answer, grant, undo, handling marker or mission reply. Only the restrictive phone
  commands ``stop`` / ``stop today`` / ``pause Nh`` still work there (same identity rules); ``resume`` and every
  consent or control word from the authorized user are skipped (``ruby_legacy_fenced``) so they never reach a model
  turn. Without a saved choice, a Telegram or iMessage event still never matches a delivery made on another transport
  (``feedback.foreign_delivery``).

Feedback requires Ruby's existing store at the current schema (never creates or migrates it). The Spaces draft
and its fixed model hints are independent of that store.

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
from types import SimpleNamespace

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
_FENCED = {"action": "skip", "reason": "ruby_legacy_fenced"}
CHANNEL_PLATFORMS = frozenset({"discord", "matrix", "signal"})   # == ruby.channel_adapter.REVIEWED_PLATFORMS
_notes: dict[str, object] = {}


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
        # A second plugin instance has its own cache but shares sys.modules.
        from uuid import uuid4
        name = f"{_PKG_NAME}_{uuid4().hex}"
        spec = importlib.util.spec_from_file_location(name, pkg / "__init__.py", submodule_search_locations=[str(pkg)])
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        mods = tuple(importlib.import_module(f"{name}.{m}")
                     for m in ("store", "feedback", "questions", "sender", "phone"))
        _loaded[key] = mods
        return mods


def _pkg_module(home: Path, name: str):
    """A submodule of the installed Ruby package loaded by :func:`_modules` (same private name)."""
    store = _modules(home)[0]
    return importlib.import_module(f"{store.__name__.rsplit('.', 1)[0]}.{name}")


def _legacy_fenced(home: Path) -> bool:
    """W7: a saved ``messages`` choice (or unreadable settings) fences the Telegram / iMessage inbound paths."""
    try:
        return bool(_pkg_module(home, "provider_runtime").messages_fenced(home / "workspace"))
    except Exception:  # noqa: BLE001 — unknown selection state: fenced
        return True


def _inbound_notes(home: Path):
    """The pre-auth notes for this Ruby package (one bounded in-memory set per loaded package)."""
    cf = _pkg_module(home, "channel_feedback")
    with _lock:
        notes = _notes.get(cf.__name__)
        if notes is None:
            notes = _notes[cf.__name__] = cf.InboundNotes()
        return notes


def _channel_host(home: Path):
    """The trusted in-process ``RuntimeHost`` from the installed package's ``hermes_host.build_host(workspace)``;
    ``None`` when the package has no host module or it cannot build one (the channel then records nothing)."""
    try:
        hh = _pkg_module(home, "hermes_host")
    except Exception as exc:  # noqa: BLE001 — no host module (or one that cannot load): no channel
        log.debug("ruby_feedback channel host module unavailable: %s", type(exc).__name__)
        return None
    build = getattr(hh, "build_host", None)
    if not callable(build):
        return None
    try:
        return build(home / "workspace")
    except Exception as exc:  # noqa: BLE001 — no host, no channel
        log.debug("ruby_feedback channel host unavailable: %s", type(exc).__name__)
        return None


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
        if _legacy_fenced(home):            # W7: a saved private channel; Telegram reactions record nothing
            return None
        conn, feedback = _open(home)
        if conn is None:
            return None
        try:
            feedback.record_reaction(conn, chat_id=payload.get("chat_id"), message_id=payload.get("message_id"),
                                     emojis=payload.get("emojis") or [], now=_now(), transport="telegram")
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
    if _legacy_fenced(home):                # W7: a saved private channel; tapbacks record nothing
        return "legacy_fenced"
    conn = store.open_existing(home / "workspace")
    if conn is None:
        return "no_store"
    try:
        got = feedback.record_tapback(conn, chat_id=cfg.chat_guid, message_id=target,
                                      reaction_type=payload.get("reaction_type"), is_add=add, now=_now(),
                                      transport="imessage")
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
    authorized user, or an exact output rating, is handled by code and skipped (no model turn)."""
    try:
        source = getattr(event, "source", None)
        if source is None or getattr(event, "internal", False):
            return None
        platform = getattr(getattr(source, "platform", None), "value", getattr(source, "platform", None))
        if platform == IMSG_PLATFORM:
            home = _reply_home(source)
            return None if home is None else _imsg_dispatch(home, event, source)
        if platform in CHANNEL_PLATFORMS:   # W7: before auth -> a bounded in-memory note only, never a decision
            home = _reply_home(source)
            if home is not None and _legacy_fenced(home):          # only while a messages choice is saved
                _inbound_notes(home).note(event, now=_now())
            return None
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
        fenced = _legacy_fenced(home)
        cmd = phone.parse(text)
        if cmd is not None and fenced and cmd[0] == "resume":   # W7: only restrictive commands on a fenced channel
            return _FENCED if phone.authorized(ident, chat_id=getattr(source, "chat_id", None), user_id=uid,
                                               from_bot=bool(getattr(source, "is_bot", False))) else None
        if cmd is not None:                               # S17: stop / stop today / pause Nh / resume
            conn = store.open_existing(home / "workspace")
            try:
                out = phone.handle(home, conn, ident=ident, chat_id=getattr(source, "chat_id", None), user_id=uid,
                                   from_bot=bool(getattr(source, "is_bot", False)), message_id=mid, text=text,
                                   now=now, transport=TRANSPORT)
            finally:
                if conn is not None:
                    conn.close()
            return {"action": "skip", "reason": "ruby_control"} if out is not None else None
        if fenced:                                        # W7: no label, answer, grant or action on Telegram now
            return _fenced_word(home, text) if str(getattr(source, "chat_id", None)) == str(ident["home_chat_id"]) \
                else None
        reply_to = getattr(event, "reply_to_message_id", None)
        if reply_to is None:
            # Verified owner standalone preview -> confirm chat commands on home chat
            if phone.authorized(ident, chat_id=getattr(source, "chat_id", None), user_id=uid,
                                from_bot=bool(getattr(source, "is_bot", False))):
                cc_mod = _pkg_module(home, "chat_controls")
                conn = store.open_existing(home / "workspace")
                if cc_mod is not None and conn is not None:
                    try:
                        cc_out = cc_mod.handle_message(home / "workspace", text, verified_owner=True,
                                                       channel="telegram", sender_id=str(uid) if uid is not None else "",
                                                       now=now)
                        if isinstance(cc_out, dict) and cc_out.get("reply"):
                            phone.confirm(conn, home, cc_out["reply"], now, TRANSPORT)
                            return {"action": "skip", "reason": "ruby_chat_control"}
                    finally:
                        conn.close()
            return None
        conn = store.open_existing(home / "workspace")
        if conn is None:
            return None
        if feedback.foreign_delivery(conn, getattr(source, "chat_id", None), reply_to, "telegram"):
            conn.close()                                  # W7: another transport's message is never Telegram's
            return None
        try:
            kw = dict(home_chat_id=ident["home_chat_id"], chat_id=getattr(source, "chat_id", None),
                      chat_type=getattr(source, "chat_type", None), from_bot=bool(getattr(source, "is_bot", False)),
                      reply_to_message_id=reply_to, text=text, now=now,
                      sender_id=str(uid) if uid is not None else None, allowed_users=ident["allowed_users"])
            out = None
            rating = feedback.reply_rating(text)
            if rating is not None or (questions.record_reply(conn, **kw) is None and not
                                      questions.is_question_reply(conn, chat_id=kw["chat_id"],
                                                                  reply_to_message_id=reply_to)):
                # v0.11 "too much"; S10 "undo"; S16c Day Driver words; S17 "go" / "do it" (grants)
                out = feedback.record_text_feedback(conn, message_id=str(mid) if mid is not None else None,
                                                    transport="telegram", **kw)
            if rating is not None and isinstance(out, dict) and out.get("label"):
                return {"action": "skip", "reason": "ruby_feedback"}
            if isinstance(out, dict) and out.get("confirm"):
                phone.confirm(conn, home, out["confirm"], now, TRANSPORT, undo_of=out.get("undo_of"))
                return {"action": "skip", "reason": "ruby_consent"}
            if isinstance(out, dict) and out.get("reply"):
                phone.confirm(conn, home, out["reply"], now, TRANSPORT)
                return {"action": "skip", "reason": "ruby_chat_control"}
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 — an observer must never break inbound dispatch
        log.debug("ruby_feedback reply not recorded: %s", type(exc).__name__)
    return None


def _consent_word(text) -> bool:
    norm = " ".join(str(text or "").lower().replace("!", " ").replace(".", " ").replace(",", " ").split())
    return norm in CONSENT_WORDS


def _fenced_word(home: Path, text):
    """W7 fenced legacy chat: a consent / control word is skipped (it never reaches a model turn as an "approval");
    other text continues to the normal turn."""
    if _consent_word(text) or _pkg_module(home, "channel_feedback").classify(text)[0] == "control":
        return _FENCED
    return None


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
        fenced = _legacy_fenced(home)
        cmd = phone.parse(text)
        if cmd is not None and fenced and cmd[0] == "resume":   # W7: only restrictive commands on a fenced channel
            return _FENCED
        if fenced and cmd is None:                         # W7: no label, answer, grant or action on iMessage now
            return _fenced_word(home, text)
        if cmd is not None:
            out = phone.handle(home, conn, ident=ident, chat_id=chat, user_id=uid, from_bot=False, message_id=mid,
                               text=text, now=now, transport=TRANSPORT)
            return {"action": "skip", "reason": "ruby_control"} if out is not None else None
        if reply_to is not None and feedback.foreign_delivery(conn, cfg.chat_guid, str(reply_to), "imessage"):
            return _UNBOUND                                # W7: another transport's message is never iMessage's
        if reply_to is not None:
            # Keep the pointer on this event, never in a shared last-message slot.
            # A chat response has no persisted offer ancestry: do not guess a parent.
            reference = feedback.reply_reference(conn, cfg.chat_guid, str(reply_to))
            event.reply_to_text = reference or (
                "Original topic unverified. Ask which message the user means if unclear; "
                "do not infer it from recent offers.")
            event.reply_to_is_own_message = True
            if reference == "":
                return None  # ambiguous delivery: discussion only
            kw = dict(home_chat_id=cfg.chat_guid, chat_id=str(chat), chat_type="dm", from_bot=False,
                      reply_to_message_id=str(reply_to), text=text, now=now, sender_id=str(uid),
                      allowed_users={cfg.allowed_sender})
            rating = feedback.reply_rating(text)
            if rating is None and (questions.record_reply(conn, **kw) is not None or
                                   questions.is_question_reply(conn, chat_id=chat, reply_to_message_id=reply_to)):
                return None
            out = feedback.record_text_feedback(conn, message_id=str(mid) if mid is not None else None,
                                                transport="imessage", **kw)
            if rating is not None and isinstance(out, dict) and out.get("label"):
                return {"action": "skip", "reason": "ruby_feedback"}
            if isinstance(out, dict) and out.get("confirm"):
                phone.confirm(conn, home, out["confirm"], now, TRANSPORT, undo_of=out.get("undo_of"))
                return {"action": "skip", "reason": "ruby_consent"}
            if isinstance(out, dict) and out.get("reply"):
                phone.confirm(conn, home, out["reply"], now, TRANSPORT)
                return {"action": "skip", "reason": "ruby_chat_control"}
            if isinstance(out, dict):
                return None
        # Verified owner standalone preview -> confirm chat commands on iMessage
        cc_mod = _pkg_module(home, "chat_controls")
        if cc_mod is not None:
            cc_out = cc_mod.handle_message(home / "workspace", text, verified_owner=True,
                                           channel="imessage", sender_id=str(uid) if uid is not None else "",
                                           now=now)
            if isinstance(cc_out, dict) and cc_out.get("reply"):
                phone.confirm(conn, home, cc_out["reply"], now, TRANSPORT)
                return {"action": "skip", "reason": "ruby_chat_control"}
        if _consent_word(text):          # generic consent with no open, bound Ruby request: never an approval
            if ledger.clarify_allowed(lconn, cfg.owner, now):
                phone.confirm(conn, home, CLARIFY, now, TRANSPORT)
            return {"action": "skip", "reason": "ruby_clarify"}
        return None
    finally:
        if conn is not None:
            conn.close()
        lconn.close()


def pre_llm_call(session_id=None, user_message=None, platform="", parent_session_id="",
                 conversation_history=(), **_kwargs):
    """Use only fixed guidance on draft turns; otherwise preserve Ruby's existing open-offer context."""
    try:
        home = _ruby_home()
        if home is None:
            return None
        if _draft_session is not None and _draft_session[0] == home:
            session = _draft_session[1]
            hint = session.guidance(session_id, user_message, platform=platform, parent_session_id=parent_session_id,
                                    history=conversation_history)
            if hint is not None:
                return {"context": hint} if hint else None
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


def post_gateway_admission(platform=None, source=None, message_id=None, text=None, **_kwargs):
    """W7: an admitted private-channel reply -> at most one label on the user's selected channel. Runs after gateway
    auth; acts only when the admitted payload matches its pre-auth note exactly and the selected route verifies it.
    ``{"action": "handled"}`` for a label or a bound owner's control word (no model turn), else ``None``."""
    global LAST_CHANNEL_OUTCOME
    code = "ignored"
    try:
        if platform not in CHANNEL_PLATFORMS or not isinstance(source, dict):
            return None
        home = _reply_home(SimpleNamespace(profile=source.get("profile")))
        if home is None:
            return None
        now = _now()
        admitted = _inbound_notes(home).admit(platform=platform, source=source, message_id=message_id, text=text,
                                              now=now)
        if isinstance(admitted, str):
            code = admitted                                   # not_noted / ambiguous: not Ruby's
            return None
        route, why = _pkg_module(home, "channel_feedback").gateway_route(home / "workspace", _channel_host(home))
        if route is None:
            code = why
            return None
        store, feedback, _q, _s, _p = _modules(home)
        conn = store.open_existing(home / "workspace")
        if conn is None:
            code = "no_store"
            return None
        try:
            out = feedback.record_channel_reply(conn, channel_binding=route, admitted=admitted, now=now)
        finally:
            conn.close()
        code = "labelled" if out.get("accepted") else str(out.get("reason"))
        if out.get("accepted") or out.get("reason") == "no_authority":
            return {"action": "handled"}
        return None
    except Exception as exc:  # noqa: BLE001 — fail open to the normal turn, never a label
        code = "hook_error:" + type(exc).__name__
        log.debug("ruby_feedback channel reply not recorded: %s", code)
        return None
    finally:
        LAST_CHANNEL_OUTCOME = code


LAST_CHANNEL_OUTCOME: str | None = None   # content-free code of the last admitted private-channel event (diagnostics)


def _spaces_draft(text: str) -> str:
    # A session creator is not necessarily the sender. No access to saved Spaces here.
    home = _ruby_home()
    if home is not None:
        try:
            bot = _pkg_module(home, "spaces.bot")
            if bot.ready(home / "workspace"):
                return bot.reply(home / "workspace", text)
        except (ImportError, OSError, AttributeError):
            pass
        try:
            return _pkg_module(home, "spaces.session").draft(text)
        except (ImportError, OSError, AttributeError):
            pass
    return "Spaces drafting is unavailable. Check the Ruby profile and installed version."


_draft_session = None


def register(ctx) -> None:
    global _draft_session
    # Observer-only contexts may deliberately reject dynamic attribute lookup.
    from inspect import getattr_static
    if getattr_static(ctx, "register_command", None) is not None and _ruby_home() is not None:
        ctx.register_command("spaces", _spaces_draft, description="Draft a new Ruby Space without reading saved data",
                             args_hint="<description>")
    if getattr_static(ctx, "register_tool", None) is not None and (home := _ruby_home()) is not None:
        try:
            _pkg_module(home, "spaces.bot").register(ctx, home / "workspace")
        except Exception as exc:  # noqa: BLE001 -- the hooks below must register without the Spaces tool
            log.debug("ruby_feedback spaces tool not registered: %s", type(exc).__name__)
        try:
            session = _pkg_module(home, "spaces.session")

            def active():
                return _ruby_home() == home

            def draft(args, **_host):
                return session.draft_tool(args) if active() else '{"error":"Drafting unavailable."}'

            ctx.register_tool(name=session.DRAFT_NAME, toolset="ruby_spaces", schema=session.SCHEMA, handler=draft,
                              check_fn=active, description=session.DESCRIPTION, emoji="\U0001f5c2")
            _draft_session = (home, session)
        except Exception as exc:  # noqa: BLE001 -- independent of private links and feedback
            log.debug("ruby_feedback draft tool not registered: %s", type(exc).__name__)
    ctx.register_hook("gateway_platform_event", on_platform_event)
    ctx.register_hook("pre_gateway_dispatch", pre_gateway_dispatch)
    ctx.register_hook("post_gateway_admission", post_gateway_admission)
    ctx.register_hook("pre_llm_call", pre_llm_call)
