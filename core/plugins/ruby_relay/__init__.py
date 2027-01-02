"""ruby_relay — Hermes plugin for the user's MAIN assistant (another Hermes profile on this computer, never ``ruby``).

Installed and enabled only by the user's explicit step in Ruby Controls (``plugins/ruby_relay`` of that profile and
``hermes plugins enable ruby_relay`` there); removed again by the uninstall step. It registers two gateway hooks and a
delivery thread. No tools, no slash commands, no model context: the assistant gets nothing it could approve with.

Delivery (a daemon thread, only inside that profile's running gateway): every 20 s, and within a second when Ruby
leaves a wake hint, it runs Ruby's own entry ``python -B -m ruby.relay_cli poll`` in Ruby's profile (a child process
with ``HERMES_HOME`` = Ruby's profile; Ruby's code never runs in the assistant's process). Ruby hands over each
message once. Before every handoff (the pairing test message too) the plugin proves the destination from the service
itself, with this profile's own account: Telegram ``getChat`` says ``private`` and the confirmed id; Discord a DM
(type 1) with exactly one recipient who is not a bot, the confirmed person; Matrix exactly two joined members, this
account and the confirmed person, in a room without encryption while the adapter's E2EE mode is ``off``. No proof, an
error, a group or another person: ``decline`` with its own reason (known not sent), no other chat, no fallback. A
directory entry that now says group refuses too. Only Telegram, Discord and unencrypted Matrix are supported; other
platforms are refused. Then the plugin sends ``"Ruby: " + text`` with at most one attempt on the service (Telegram:
one ``sendMessage`` through Hermes' own bot builder; Discord and Matrix: Hermes' outbound sender, which repeats only a
refused 429 there), and reports the platform's message id (``confirm``) or a known no-send (``decline``). Anything
else (an error during the send, a crash, no answer) is left unknown: Ruby records it as unconfirmed and never hands it
over again, so a message that may have been sent is never sent twice. The proof runs only in the delivery thread and
only when there is something to deliver.

One Hermes process may serve several profiles (``gateway.multiplex_profiles``): Hermes loads this plugin once per
profile that enabled it, each with its own module state. ``register`` binds that profile's home (it runs inside the
host's plugin home scope), and the delivery thread runs every poll inside that profile's own scope
(``agent.runtime_scope.bind_profile_scope``: its home, config and credentials), so a message leaves by that
profile's account to that profile's chat. Every call to Ruby names the profile; Ruby answers only the profile chosen
in Ruby Controls. Nothing runs while Ruby has nothing for this profile: the thread checks one small marker file in
Ruby's workspace (``host-relay.assistant``, the chosen profile's name) before it starts any child process.

Replies: ``pre_gateway_dispatch`` (before auth) only notes each message's own facts the adapter gave Hermes (reply-to
id, bot flag, forwarded, edited, time); it never skips or rewrites anything. ``post_gateway_admission`` (after
Hermes' auth, routing and bot admission) looks at messages from the confirmed chat whose note matches exactly. A reply
to a Ruby message, or an unquoted message that is exactly an answer of Ruby's one waiting message, goes to Ruby
(``relay_cli reply`` with Hermes' verified sender id); when Ruby takes it, the hook returns ``{"action": "handled"}``
(no model turn) with Ruby's short ``Ruby: ...`` answer. Every other message returns ``None`` and reaches the
assistant unchanged. Ruby decides authority; the plugin only carries the platform's facts. The hook is ``async``: the
child process runs in a worker thread (with the caller's profile scope), never on the gateway's event loop.

Long texts: Hermes may split a message into pieces; the plugin reports every piece's id (a reply to any of them is
Ruby's). A send that fails after a piece landed is reported unknown with the landed ids, never "not sent".

Limit: the plugin carries no secret Ruby could check. Any program running as the same computer user (an assistant
allowed to run terminal commands included) could run ``ruby.relay_cli`` itself; see docs/HOST-RELAY.md.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("ruby_relay")

RUBY = "ruby"
PREFIX = "Ruby: "
POLL_EVERY = 20.0
WAKE_CHECK = 1.0
CHILD_TIMEOUT = 20
NOTE_TTL = 600.0
NOTE_MAX = 256
WAKE_FILE = "host-relay.wake"
MARKER = "host-relay.assistant"
SENDER = None          # tests inject ``(platform, chat_id, text) -> ("sent", id) | ("not_sent", code) | ("unknown", None)``
_lock = threading.Lock()
_notes: OrderedDict = OrderedDict()
_cache: dict = {"poll": None}
_thread: dict = {"t": None, "stop": None}
_bound: dict = {"home": None}       # this profile's home, bound at ``register`` (inside the host's plugin home scope)


def _current_home() -> Path | None:
    try:
        from hermes_constants import get_hermes_home
        return Path(get_hermes_home())
    except Exception:  # noqa: BLE001 — outside Hermes: the env var
        env = os.environ.get("HERMES_HOME")
        return Path(env) if env else None


def _home() -> Path | None:
    return _bound["home"] if _bound["home"] is not None else _current_home()


def profile_name(home: Path) -> str:
    """The profile's name as Ruby Controls lists it: ``profiles/<name>``, or ``default`` for the root home."""
    return home.name if home.parent.name == "profiles" else "default"


def _ruby_home(home: Path) -> Path:
    root = home.parent.parent if home.parent.name == "profiles" else home
    return root / "profiles" / RUBY


def _active():
    """``(assistant home, ruby home)`` when this profile is not Ruby's, Ruby's relay entry is installed and Ruby's
    marker names exactly this profile (a cheap file check: no child process otherwise)."""
    home = _home()
    if home is None or home.name == RUBY:
        return None
    ruby = _ruby_home(home)
    try:
        mark = (ruby / "workspace" / MARKER).read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return None
    if mark != profile_name(home) or not (ruby / "scripts" / "ruby" / "relay_cli.py").is_file():
        return None
    return home, ruby


@contextlib.contextmanager
def _scope(home: Path):
    """This profile's own scope for one poll: home, config and credentials (the host's own bind), else at least its
    home override (an older host)."""
    try:
        from agent.runtime_scope import bind_profile_scope
    except Exception:  # noqa: BLE001
        bind_profile_scope = None
    if bind_profile_scope is not None:
        with bind_profile_scope(home):
            yield
        return
    try:
        from hermes_constants import reset_hermes_home_override, set_hermes_home_override
    except Exception:  # noqa: BLE001 — outside Hermes
        yield
        return
    token = set_hermes_home_override(str(home))
    try:
        yield
    finally:
        reset_hermes_home_override(token)


def chat_digest(platform: str, chat_id) -> str:
    """Same as ``ruby.relay_assistant.chat_digest``: Ruby stores only this."""
    return hashlib.sha256(f"ruby-relay-chat:{platform}:{chat_id}".encode()).hexdigest()


def _norm(text) -> str:
    return " ".join(str(text or "").lower().split()).strip(" .!?…")


def _call(ruby: Path, op: str, payload: dict) -> dict:
    """One call to Ruby's ``relay_cli`` in Ruby's profile, naming this profile. A fixed ``{"error": code}`` on any
    failure. Blocking (up to :data:`CHILD_TIMEOUT`): never on the gateway's event loop."""
    home = _home()
    payload = {**payload, "profile": profile_name(home) if home is not None else ""}
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "TZ", "LANG", "SYSTEMROOT", "RUBY_NOW")}
    env.update(HERMES_HOME=str(ruby), PYTHONDONTWRITEBYTECODE="1")
    try:
        p = subprocess.run([sys.executable, "-B", "-m", "ruby.relay_cli", op], cwd=str(ruby / "scripts"),
                           input=json.dumps(payload), capture_output=True, text=True, timeout=CHILD_TIMEOUT, env=env)
        doc = json.loads(p.stdout or "null")
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    except (OSError, ValueError):
        return {"error": "no_answer"}
    return doc if isinstance(doc, dict) else {"error": "no_answer"}


# ---------------------------------------------------------------- delivery

def _resolve_chat(home: Path, platform: str, digest: str):
    """``(chat id, None)`` behind Ruby's digest, from this profile's own channel directory and home channel, or
    ``(None, reason)``: ``chat_unknown``, or ``not_private`` when the directory now lists that chat as anything but
    a private chat (a group, a channel, a thread)."""
    ids, kinds = [], {}
    try:
        doc = json.loads((home / "channel_directory.json").read_text(encoding="utf-8-sig"))
        for e in (doc.get("platforms") or {}).get(platform) or []:
            if isinstance(e, dict):
                ids.append(str(e.get("id")))
                kinds.setdefault(str(e.get("id")), set()).add("dm" if e.get("type") == "dm" and not e.get("thread_id")
                                                             else "other")
    except (OSError, ValueError, AttributeError):
        pass
    try:
        from gateway.config import Platform, load_gateway_config
        pc = load_gateway_config().platforms.get(Platform(platform))
        if pc is not None and pc.home_channel is not None:
            ids.append(str(pc.home_channel.chat_id))
    except Exception:  # noqa: BLE001 — no gateway config here: the directory only
        pass
    chat = next((i for i in ids if i and chat_digest(platform, i) == digest), None)
    if chat is None:
        return None, "chat_unknown"
    if "other" in kinds.get(chat, ()):
        return None, "not_private"
    return chat, None


# ---- the destination proof: before every handoff, from the service itself, with this profile's own account

PLATFORMS = ("telegram", "discord", "matrix")   # a fresh proof and a known single-attempt send; others refused
FACTS = None          # tests inject ``(platform, chat_id) -> the service's own answers`` (see :func:`_facts`)
MAX_UNITS = 4096      # one Telegram message (UTF-16 units); Discord then needs at most three pieces


def person_digest(platform: str, user_id) -> str:
    """Same as ``ruby.relay_assistant.person_digest``: the confirmed person as Ruby stores it."""
    return hashlib.sha256(f"ruby-relay-person:{platform}:{user_id}".encode()).hexdigest()


def private_verdict(platform: str, chat_id: str, person, facts) -> str | None:
    """Pure: ``None`` when the service's own answers (``facts``) prove that ``chat_id`` is a private chat between
    this assistant's account and exactly one person (the confirmed ``person`` digest, when Ruby gave one), else the
    refusal code: ``no_proof`` (no or unreadable answer), ``not_private``, ``other_person``, ``matrix_encrypted`` or
    ``unsupported_platform``. The same rules as Ruby's own channel check (``ruby.hermes_channels._observe`` for
    Discord and Matrix, ``ruby.work_channels._telegram_current`` for Telegram)."""
    if platform not in PLATFORMS:
        return "unsupported_platform"
    if not isinstance(facts, dict) or not isinstance(chat_id, str) or not chat_id:
        return "no_proof"
    if platform == "telegram":
        chat = facts.get("chat")
        if not isinstance(chat, dict) or isinstance(chat.get("id"), bool) or chat.get("id") in (None, ""):
            return "no_proof"
        if chat.get("type") != "private" or str(chat["id"]) != chat_id:
            return "not_private"
        bot, owner = "bot", str(chat["id"])          # a private chat's id is the person's id
    elif platform == "discord":
        me, room = facts.get("me"), facts.get("channel")
        if not isinstance(me, dict) or not isinstance(room, dict):
            return "no_proof"
        recipients = room.get("recipients")
        if (room.get("id") != chat_id or type(room.get("type")) is not int or room["type"] != 1
                or not isinstance(recipients, list) or len(recipients) != 1
                or not isinstance(recipients[0], dict) or not isinstance(recipients[0].get("id"), str)
                or recipients[0].get("bot") is True):
            return "not_private"
        bot, owner = me.get("id"), recipients[0]["id"]
    else:
        who, members = facts.get("whoami"), facts.get("members")
        if not isinstance(who, dict) or not isinstance(members, dict) or "encryption" not in facts:
            return "no_proof"
        bot = who.get("user_id")
        if not chat_id.startswith("!") or ":" not in chat_id or len(members) != 2 or bot not in members:
            return "not_private"
        owner, = (m for m in members if m != bot)
        if facts["encryption"] is not None or facts.get("e2ee_mode") != "off":
            return "matrix_encrypted"
    if not isinstance(bot, str) or not bot or bot == owner:
        return "no_proof"
    if person is not None and person_digest(platform, owner) != person:
        return "other_person"
    return None


USER_AGENT = "Ruby-Channels/0.1 (private channel identity check)"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("redirect_refused")


def _get(base: str, auth: str, path: str):
    """One GET (no redirect, 10 s, 64 KiB). ``None`` only for Matrix's positive ``M_NOT_FOUND`` on the encryption
    state (no encryption); any other failure raises."""
    req = urllib.request.Request(base + "/" + path.lstrip("/"), headers={"Authorization": auth,
                                                                        "Accept": "application/json",
                                                                        "User-Agent": USER_AGENT})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=10) as response:
            body = response.read(65537)
    except urllib.error.HTTPError as exc:
        if path.endswith("/state/m.room.encryption/") and exc.code == 404:
            if json.loads(exc.read(65537)).get("errcode") == "M_NOT_FOUND":
                return None
        raise
    if len(body) > 65536:
        raise ValueError("too_large")
    doc = json.loads(body)
    if not isinstance(doc, dict):
        raise ValueError("invalid")
    return doc


def _secret(name: str) -> str:
    try:
        from agent.secret_scope import get_secret      # this profile's own credentials (the delivery runs in its scope)
        return get_secret(name, "") or ""
    except Exception:  # noqa: BLE001 — none known
        return ""


def _facts(platform: str, chat_id: str, pconfig):
    """The service's own answers about ``chat_id``, asked with this profile's own account (``pconfig``, inside this
    profile's scope), or None. Telegram ``getChat`` (through Hermes' own bot builder: its proxy and API address);
    Discord ``users/@me`` + ``channels/<id>``; Matrix ``whoami`` + ``joined_members`` + the room's encryption state,
    plus the adapter's E2EE mode. Runs only in the delivery thread, only when there is something to deliver."""
    token = str(getattr(pconfig, "token", None) or "")
    extra = dict(getattr(pconfig, "extra", None) or {})
    try:
        if FACTS is not None:
            return FACTS(platform, chat_id)
        if platform == "telegram":
            from plugins.platforms.telegram.standalone import _telegram_bot
            bot = _telegram_bot(token or _secret("TELEGRAM_BOT_TOKEN"), extra)
            chat = asyncio.run(bot.get_chat(chat_id=int(chat_id)))
            return {"chat": {"id": chat.id, "type": str(getattr(chat.type, "value", chat.type))}}
        if platform == "discord":
            auth = "Bot " + (token or _secret("DISCORD_BOT_TOKEN"))
            base = "https://discord.com/api/v10"
            if not chat_id.isascii() or not chat_id.isdigit():
                return None
            return {"me": _get(base, auth, "users/@me"), "channel": _get(base, auth, "channels/" + chat_id)}
        if platform == "matrix":
            base = str(extra.get("homeserver") or _secret("MATRIX_HOMESERVER")).rstrip("/")
            parts = urllib.parse.urlsplit(base)
            if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query:
                return None
            auth = "Bearer " + (token or _secret("MATRIX_ACCESS_TOKEN"))
            room = "_matrix/client/v3/rooms/" + urllib.parse.quote(chat_id, safe="")
            return {"whoami": _get(base, auth, "_matrix/client/v3/account/whoami"),
                    "members": (_get(base, auth, room + "/joined_members") or {}).get("joined"),
                    "encryption": _get(base, auth, room + "/state/m.room.encryption/"),
                    "e2ee_mode": extra.get("e2ee_mode")}
    except Exception:  # noqa: BLE001 — no answer, a refusal, a redirect: no proof (never its text: it can hold ids)
        return None
    return None


def _pconfig(platform: str):
    try:
        from gateway.config import load_gateway_config
        from gateway.outbound.send import _resolve_platform_config
        plat, pconfig, _entry, err = _resolve_platform_config(platform, load_gateway_config())
        return (plat, pconfig) if not err and plat is not None else (None, None)
    except Exception:  # noqa: BLE001
        return None, None


def prove(platform: str, chat_id: str, person) -> str | None:
    """:func:`private_verdict` on a fresh answer from the service (None = proven)."""
    _plat, pconfig = _pconfig(platform)
    if pconfig is None and FACTS is None:
        return "no_proof"
    return private_verdict(platform, chat_id, person, _facts(platform, chat_id, pconfig))


def _units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _hermes_send(platform: str, chat_id: str, text: str):
    """One send, at most one attempt on the service. ``("sent", [every piece's id])`` only with the ids;
    ``("not_sent", code)`` only when nothing was dispatched; anything else ``("unknown", [ids that landed])`` (a
    failure after the first piece is never "not sent").

    Telegram: one Bot API ``sendMessage`` through Hermes' own bot builder (plain text, one piece). Hermes' Telegram
    sender repeats a request after Telegram's own 5xx answer, which may follow a posted message, so the relay does not
    use it. Discord: Hermes' outbound sender (a 429 is the only repeat, and it posts nothing). Matrix: Hermes' outbound
    sender only with the adapter's encryption off (its encrypted path sends again after any error)."""
    if platform not in PLATFORMS:
        return "not_sent", "unsupported_platform"
    if _units(text) > MAX_UNITS:
        return "not_sent", "too_long"
    plat, pconfig = _pconfig(platform)
    if plat is None:
        return "not_sent", "platform_unavailable"
    if platform == "telegram":
        return _telegram_once(pconfig, chat_id, text)
    try:
        if platform == "matrix":
            from gateway.config import Platform
            from gateway.outbound.senders import _live_adapter
            if (getattr(pconfig, "extra", None) or {}).get("e2ee_mode") != "off":
                return "not_sent", "matrix_encrypted"
            _runner, live = _live_adapter(Platform.MATRIX, chat_id, None)
            if live is not None and getattr(live, "_encryption", True) is not False:
                return "not_sent", "matrix_encrypted"
        from gateway.outbound.send import _send_to_platform
    except Exception:  # noqa: BLE001 — before any send: known not sent
        return "not_sent", "sender_unavailable"
    try:
        result = asyncio.run(_send_to_platform(plat, pconfig, chat_id, text))
    except Exception:  # noqa: BLE001 — during the send: it may have gone out
        return "unknown", []
    return _outcome(result)


def _telegram_once(pconfig, chat_id: str, text: str):
    try:
        from plugins.platforms.telegram import telegram_send_errors as kinds
        from plugins.platforms.telegram.standalone import _telegram_bot
        bot = _telegram_bot(str(getattr(pconfig, "token", None) or "") or _secret("TELEGRAM_BOT_TOKEN"),
                            dict(getattr(pconfig, "extra", None) or {}))
        target = int(chat_id)
    except Exception:  # noqa: BLE001 — before any send: known not sent
        return "not_sent", "sender_unavailable"
    try:
        msg = asyncio.run(bot.send_message(chat_id=target, text=text))
    except Exception as exc:  # noqa: BLE001 — Hermes' own reading: only a refusal or a request that never left
        try:
            never = kinds.send_error_kind(exc) in (kinds.REFUSED, kinds.FLOOD, kinds.UNSENT)
        except Exception:  # noqa: BLE001
            never = False
        return ("not_sent", "refused") if never else ("unknown", [])
    mid = getattr(msg, "message_id", None)
    return ("sent", [str(mid)]) if mid not in (None, "") else ("unknown", [])


def _outcome(result):
    """Hermes' send result -> ``(outcome, ids or code)`` (``gateway.platforms._shared`` delivery contract)."""
    try:
        from gateway.platforms._shared import NONE, delivered_message_ids, delivery_state, DELIVERED
    except Exception:  # noqa: BLE001 — an older host: success with an id, else unknown
        delivered_message_ids, delivery_state, NONE, DELIVERED = (lambda r: [], None, None, None)
    if not isinstance(result, dict):
        return "unknown", []
    ids = [str(i) for i in delivered_message_ids(result) if str(i)][:16]
    if delivery_state is not None:
        state = delivery_state(result)
        if state == NONE:
            return "not_sent", "refused"
        if state != DELIVERED:
            return "unknown", ids
    elif result.get("error"):
        return "unknown", ids
    main = result.get("message_id")
    if not ids and main not in (None, ""):
        ids = [str(main)]
    if result.get("success") is True and ids:
        return "sent", ids
    return "unknown", ids


def _late(deliver_by) -> bool:
    try:
        return datetime.fromisoformat(deliver_by) <= datetime.now(timezone.utc)
    except (TypeError, ValueError):
        return True


SEND_MARGIN = 30.0    # seconds a send may still need before ``deliver_by`` (as ``ruby.relay_assistant.SEND_MARGIN``)


def _less_margin(deliver_by) -> str:
    """``deliver_by`` less :data:`SEND_MARGIN`, for :func:`_late`; unreadable: a time long past (fail closed)."""
    try:
        return (datetime.fromisoformat(deliver_by) - timedelta(seconds=SEND_MARGIN)).isoformat()
    except (TypeError, ValueError):
        return "2000-01-01T00:00:00+00:00"


def _cleared(ruby: Path, ref) -> bool:
    """Ruby's answer for this one taken message, after the proof and directly before the send. Yes only from Ruby
    (``check``: the same selection, no HOLD or STOP, the same mode and approvals, time to send). Ruby declines it
    itself on a no; an error or no answer is declined here (known not sent, never tried again)."""
    ans = _call(ruby, "check", {"ref": ref})
    if ans.get("ok") is True:
        return True
    if "error" in ans:
        _call(ruby, "decline", {"ref": ref, "reason": "check_failed"})
    return False


def deliver_once() -> list:
    """One poll: deliver what Ruby hands over now, inside this profile's own scope. Returns ``[(ref, outcome)]``
    (content-free). Nothing (no child) unless Ruby's marker names this profile."""
    act = _active()
    if act is None:
        return []
    with _scope(act[0]):
        return _deliver(*act)


def _deliver(home: Path, ruby: Path) -> list:
    doc = _call(ruby, "poll", {})
    with _lock:
        _cache["poll"] = doc if "error" not in doc else None
    if doc.get("mode") not in ("active", "pairing"):
        return []
    platform = doc.get("platform") or ""
    chat, why = _resolve_chat(home, platform, doc.get("chat") or "") if doc.get("handoffs") else (None, None)
    # Active: the confirmed person must be the one in the chat (an older Ruby names none: no proof). Pairing: the
    # test message goes only to a private chat with exactly one person, who then confirms by replying.
    person = doc.get("person") if doc.get("mode") == "active" else None
    if doc.get("mode") == "active" and not (isinstance(person, str) and person):
        why = why or "no_proof"
    send = SENDER or _hermes_send
    out = []
    for h in doc.get("handoffs") or []:
        ref = h.get("ref")
        refused = why or ("late" if _late(h.get("deliver_by")) else None) or prove(platform, chat, person)
        if refused:          # known not sent, its own reason; no other chat, no fallback
            _call(ruby, "decline", {"ref": ref, "reason": refused})
            out.append((ref, "not_sent"))
            continue
        # Prove, then ask, then send: Ruby clears this one message after the proof (which can take seconds), then
        # the plugin's own deadline check, then the one send. Nothing slow between the answer and the send.
        if not _cleared(ruby, ref):
            out.append((ref, "not_sent"))
            continue
        if _late(_less_margin(h.get("deliver_by"))):
            _call(ruby, "decline", {"ref": ref, "reason": "late"})
            out.append((ref, "not_sent"))
            continue
        try:
            outcome, detail = send(platform, chat, PREFIX + str(h.get("text") or ""))
        except Exception:  # noqa: BLE001 — a sender that raised may have sent
            outcome, detail = "unknown", []
        ids = [detail] if isinstance(detail, str) and outcome != "not_sent" else \
            [str(i) for i in (detail or []) if str(i)] if isinstance(detail, (list, tuple)) else []
        if outcome == "sent" and ids:
            _call(ruby, "confirm", {"ref": ref, "message_ids": ids[:16]})
            with _lock:
                if _cache["poll"] is not None:
                    _cache["poll"]["anchors"] = sorted(set(_cache["poll"].get("anchors") or []) | set(ids))
        elif outcome == "not_sent":
            _call(ruby, "decline", {"ref": ref, "reason": detail if isinstance(detail, str) else "not_sent"})
        else:
            outcome = "unknown"         # never reported as sent or not sent; Ruby never hands it over again
            if ids:                     # pieces that landed: a reply to one of them is Ruby's (and acts on nothing)
                _call(ruby, "unknown", {"ref": ref, "message_ids": ids[:16]})
                with _lock:
                    if _cache["poll"] is not None:
                        _cache["poll"]["anchors"] = sorted(set(_cache["poll"].get("anchors") or []) | set(ids))
        out.append((ref, outcome))
    return out


def _in_gateway() -> bool:
    try:
        from gateway.run import _gateway_runner_ref
        return _gateway_runner_ref() is not None
    except Exception:  # noqa: BLE001
        return False


def _loop(stop: threading.Event) -> None:
    last, wake = 0.0, None
    while not stop.wait(WAKE_CHECK):
        if not _in_gateway():
            continue
        act = _active()          # a file read: no child process while Ruby has nothing for this profile
        if act is None:
            continue
        try:
            mark = os.stat(act[1] / "workspace" / WAKE_FILE).st_mtime_ns
        except OSError:
            mark = None
        if time.monotonic() - last < POLL_EVERY and mark == wake:
            continue
        last, wake = time.monotonic(), mark
        try:
            deliver_once()
        except Exception as exc:  # noqa: BLE001 — the loop must survive
            log.debug("ruby_relay poll failed: %s", type(exc).__name__)


# ---------------------------------------------------------------- replies

def _forwarded(raw) -> bool:
    if raw is None:
        return False
    if getattr(raw, "forward_origin", None) is not None or getattr(raw, "forward_date", None) is not None:
        return True                                                     # Telegram
    if getattr(raw, "message_snapshots", None):
        return True                                                     # Discord
    ref = getattr(raw, "reference", None)
    return "forward" in str(getattr(getattr(ref, "type", None), "name", "")).lower()


def _iso(ts) -> str | None:
    if not isinstance(ts, datetime):
        return None
    return (ts if ts.tzinfo is not None else ts.astimezone()).astimezone(timezone.utc).isoformat()


def pre_gateway_dispatch(event=None, **_kwargs):
    """Before auth: note this message's own platform facts. Never a decision, never a skip or a rewrite."""
    try:
        source = getattr(event, "source", None)
        if source is None or getattr(event, "internal", False) or _active() is None:
            return None
        platform = getattr(getattr(source, "platform", None), "value", None)
        reply_to = getattr(event, "reply_to_message_id", None)
        key = (platform, str(source.chat_id), str(source.user_id), str(getattr(event, "message_id", None)))
        note = {"reply_to": str(reply_to) if reply_to is not None else None, "is_bot": bool(source.is_bot),
                "forwarded": _forwarded(getattr(event, "raw_message", None)),
                "edited": getattr(event, "edit_revision", None) is not None, "sent_at": _iso(event.timestamp),
                "text": getattr(event, "text", None), "user_name": source.user_name, "at": time.monotonic()}
        with _lock:
            _notes.pop(key, None)
            _notes[key] = note
            while len(_notes) > NOTE_MAX:
                _notes.popitem(last=False)
    except Exception as exc:  # noqa: BLE001 — never break inbound dispatch
        log.debug("ruby_relay note skipped: %s", type(exc).__name__)
    return None


def _take_note(key):
    with _lock:
        note = _notes.pop(key, None)
        for k in [k for k, n in _notes.items() if time.monotonic() - n["at"] > NOTE_TTL]:
            _notes.pop(k, None)
    if note is None or time.monotonic() - note["at"] > NOTE_TTL:
        return None
    return note


async def post_gateway_admission(platform=None, source=None, message_id=None, text=None, **_kwargs):
    """After auth: Ruby's replies are handled by Ruby and never reach the model; everything else returns None. Async:
    the possible child process runs in a worker thread (``asyncio.to_thread`` keeps the routed profile's scope), so
    other chats on this gateway are never held up."""
    if _active() is None or not isinstance(source, dict):
        return None
    return await asyncio.to_thread(_admit, platform, source, message_id, text)


def _admit(platform, source, message_id, text):
    quoted = False
    try:
        act = _active()
        if act is None or not isinstance(source, dict):
            return None
        with _lock:
            poll = dict(_cache["poll"] or {})
        if poll.get("mode") not in ("active", "pairing") or platform != poll.get("platform"):
            return None
        chat = str(source.get("chat_id"))
        if chat_digest(platform, chat) != poll.get("chat"):
            return None
        note = _take_note((platform, chat, str(source.get("user_id")), str(message_id)))
        if note is None or note["text"] != text:
            return None                                   # not noted exactly before auth: never Ruby's
        reply_to = note["reply_to"]
        quoted = reply_to is not None and reply_to in (poll.get("anchors") or [])
        if not quoted and not (reply_to is None and _norm(text) in (poll.get("unquoted") or [])):
            return None
        ans = _call(act[1], "reply", {
            "platform": platform, "chat_id": chat, "user_id": str(source.get("user_id")),
            "message_id": str(message_id), "reply_to": reply_to, "text": text or "", "sent_at": note["sent_at"],
            "chat_type": source.get("chat_type"), "is_bot": note["is_bot"], "forwarded": note["forwarded"],
            "edited": note["edited"], "user_name": note["user_name"]})
        if ans.get("owner") == "ruby":
            reply = ans.get("reply")
            return {"action": "handled", **({"reply": reply} if isinstance(reply, str) and reply else {})}
        if "error" in ans and quoted:
            return {"action": "handled", "reply": PREFIX + "I could not read that reply just now. Nothing changed."}
        return None
    except Exception as exc:  # noqa: BLE001 — a reply to Ruby never falls through to the model
        log.debug("ruby_relay reply not passed: %s", type(exc).__name__)
        return {"action": "handled", "reply": PREFIX + "I could not read that reply just now. Nothing changed."} \
            if quoted else None


def _start() -> None:
    if _thread["t"] is not None and _thread["t"].is_alive():
        return
    stop = threading.Event()
    t = threading.Thread(target=_loop, args=(stop,), name="ruby-relay", daemon=True)
    _thread.update(t=t, stop=stop)
    t.start()


def _stop() -> None:
    if _thread["stop"] is not None:
        _thread["stop"].set()


def register(ctx) -> None:
    """Binds this profile's home (``register`` runs inside the host's plugin home scope), registers the two hooks
    and starts the delivery thread for this profile; a reload or unload stops it (``on_unload``)."""
    _bound["home"] = _current_home()
    ctx.register_hook("pre_gateway_dispatch", pre_gateway_dispatch)
    ctx.register_hook("post_gateway_admission", post_gateway_admission)
    home = _bound["home"]
    if home is not None and home.name != RUBY:
        _start()
        try:
            ctx.on_unload(_stop)
        except Exception:  # noqa: BLE001 — an older host without on_unload: the daemon thread ends with the process
            pass
