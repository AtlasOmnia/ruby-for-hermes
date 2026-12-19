"""Native notification targets: the Hermes home channels this profile could pin one Ruby notice job to.

:func:`discover` answers ``{platform key: exact Hermes deliver token}`` for the current Hermes profile. It is the
server-side input to the owner's explicit choice of ONE platform (the parent persists the choice and pins the token on
a standalone ``no_agent`` cron job). A token is for the scheduler only; it is never shown or sent to a browser.

Every answer comes from the installed Hermes the interpreter already imports, under the same secret scope a cron fire
of this profile uses (``cron.scheduler._fire_secret_scope``: the profile ``.env``, its external secret sources and the
launch env, so a ``*_HOME_CHANNEL`` in ``.env`` wins over ``config.yaml`` exactly as it does at fire time). Like the
fire, that scope hydrates the profile's configured external secret sources (none in a plain profile):

* **Profile.** ``ruby.hermes_host.verify_profile`` must verify the process's Hermes home as a named profile, and
  the cron scheduler must resolve the same home.
* **Candidates.** Only rows of stock ``cron.scheduler_delivery.cron_delivery_targets()`` (gateway-connected platforms
  with a home-target entry) whose id is a plain platform key and whose home channel is set. Bot Chat, ``local``,
  ``origin``, ``all`` and relay-fronted platforms (``GATEWAY_RELAY_PLATFORMS`` in the process env or the profile
  ``.env``) are never offered; a key listed twice is offered by neither row.
* **Home.** The stock resolver ``resolve_cron_destination`` for the bare platform name, on a job with no origin, must
  answer the platform's own home (``_resolved_from == "home"``), never an origin or fallback.
* **Token.** ``<platform>:<chat_id>`` or ``<platform>:<chat_id>:<thread_id>``. The pinned token is explicit, so a later
  home change never moves the job (the parent compares the token it pinned with a fresh :func:`discover`). It is
  offered only when it round-trips: the platform's own parser (or Hermes' generic explicit-id rule) claims it with
  the same ids, the platform's validator accepts it, and the stock resolver maps it back to exactly that home as an
  ``explicit`` target. Ids reached through the channel directory or handed through unresolved, ids with whitespace,
  commas or control characters, and non-numeric thread ids (e.g. a named Telegram topic, created on send) are refused.

Anything unexpected (no Hermes, mixed installs, an unverified profile, a resolver error) offers nothing: ``{}``.
Nothing here writes Ruby state, credentials or jobs, or prints.
"""
from __future__ import annotations

import re
from pathlib import Path

_PLATFORM = re.compile(r"[a-z][a-z0-9_]{0,31}")
_THREAD = re.compile(r"[0-9]{1,32}(?:\.[0-9]{1,32})?")
_UNSAFE = re.compile(r"[\s,\x00-\x1f\x7f]")
# Conservative Matrix subset: opaque ID with a DNS server, or a v12 unpadded base64url room hash.
_DNS_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_MATRIX_ROOM = re.compile(
    rf"![A-Za-z0-9_-]+:{_DNS_LABEL}(?:\.{_DNS_LABEL})*|![A-Za-z0-9_-]{{42}}[AEIMQUYcgkosw048]"
)
# The bridge also parses newsletters and status broadcasts as explicit IDs.
# Restrict notices to a phone, linked identity or group; Cloud uses phone numbers only.
_WA_PHONE = re.compile(r"\+?[1-9][0-9]{6,14}")
_WA_CHAT = re.compile(r"[1-9][0-9]{6,14}@s\.whatsapp\.net|[1-9][0-9]{5,19}@lid|"
                      r"[1-9][0-9]{5,19}(?:-[0-9]{1,20})?@g\.us")
_MAX_ID = 256
_PROBE_JOB = "ruby-native-discovery"   # a synthetic job dict for the resolver: no origin, no deliver, never saved


def discover() -> dict[str, str]:
    """``{platform: deliver token}`` for this Hermes profile's verified home channels; ``{}`` when unsure."""
    try:
        return _discover()
    except Exception:  # noqa: BLE001 -- any host failure offers nothing
        return {}


def _hermes():
    from . import hermes_host
    import hermes_constants
    from cron import scheduler, scheduler_delivery
    from gateway.outbound import targets
    from gateway.platform_registry import platform_registry
    from gateway.relay import relay_fronted_platforms
    root = Path(hermes_constants.__file__).resolve().parent
    for mod in (scheduler, scheduler_delivery, targets):
        if root not in Path(mod.__file__).resolve().parents:   # one Hermes install, not a shadowing copy
            raise RuntimeError("hermes_mixed")
    return hermes_host, hermes_constants, scheduler, scheduler_delivery, targets, platform_registry, \
        relay_fronted_platforms


def eligible() -> dict[str, str]:
    """Offer only unthreaded, stable channel IDs; never follow a renamed topic or handle."""
    try:
        return _discover(notices=True)
    except Exception:  # Host or parser unavailable: never substitute a different channel.
        return {}


def _discover(*, notices=False) -> dict[str, str]:
    host, hc, sch, sd, targets, registry, relay_fronted = _hermes()
    from hermes_cli.profile_env import load_env_file
    home = Path(hc.get_hermes_home())
    host.verify_profile(home)
    if Path(sch._get_hermes_home()).resolve(strict=True) != home.resolve(strict=True):
        return {}
    with sch._fire_secret_scope():
        rows = sd.cron_delivery_targets()
        # Relay-fronted names: Hermes reads the process-global GATEWAY_RELAY_PLATFORMS from os.environ (a Hermes
        # process loads the profile .env there at boot and before each fire); a .env value this process has not
        # loaded counts too.
        dotenv = load_env_file(home / ".env").get("GATEWAY_RELAY_PLATFORMS", "")
        fronted = set(relay_fronted()) | {p.strip() for p in str(dotenv or "").split(",") if p.strip()}
        names = [r.get("id") for r in rows if isinstance(r, dict)]
        found = {}
        for row in rows:
            name = row.get("id") if isinstance(row, dict) else None
            if (not isinstance(name, str) or not _PLATFORM.fullmatch(name) or names.count(name) != 1
                    or row.get("home_target_set") is not True or name in fronted):
                continue
            token = _token(sd, targets, registry, name, notices=notices)
            if token is not None:
                found[name] = token
        return found


def _token(sd, targets, registry, name: str, *, notices=False):
    """The explicit token for ``name``'s home channel when it round-trips exactly, else None."""
    job = {"id": _PROBE_JOB, "name": _PROBE_JOB}
    home, error = sd.resolve_cron_destination(job, name)
    if (error is not None or not isinstance(home, dict) or home.get("platform") != name
            or home.get("_resolved_from") != "home"):
        return None
    chat, thread = home.get("chat_id"), home.get("thread_id")
    if not isinstance(chat, str) or not 0 < len(chat) <= _MAX_ID or _UNSAFE.search(chat):
        return None
    if thread is not None and not (isinstance(thread, str) and _THREAD.fullmatch(thread)):
        return None
    if notices and (thread is not None or chat.startswith(("@", "#")) or chat in {"origin", "local", "all"}):
        return None
    if notices and name in ("whatsapp", "whatsapp_cloud") and not _WA_PHONE.fullmatch(chat):
        if name != "whatsapp" or not _WA_CHAT.fullmatch(chat):
            return None
    # Official Mobile push ignores the chat ID and fans out to every paired device.
    if notices and name == "push":
        return None
    # Hermes also considers bare numbers and arbitrary !-prefixed strings explicit.
    if notices and name == "matrix" and (len(chat) > 255 or not _MATRIX_ROOM.fullmatch(chat)):
        return None
    ref = chat if thread is None else f"{chat}:{thread}"
    if _explicit(targets, registry.get(name), name, ref) != (chat, thread):
        return None
    token = f"{name}:{ref}"
    back, error = sd.resolve_cron_destination(job, token)
    if error is not None or back != {"platform": name, "chat_id": chat, "thread_id": thread,
                                     "_resolved_from": "explicit"}:
        return None
    return token


def _explicit(targets, entry, name: str, ref: str):
    """``(chat_id, thread_id)`` when Hermes parses ``ref`` as explicit native syntax (never the channel directory
    or an unresolved hand-through) and the platform's validator accepts it, else None."""
    claimed = targets.entry_parsed_target(entry, name, ref)
    if claimed is None:
        chat, thread, explicit = targets._parse_target_ref(name, ref)
        if not explicit or chat is None:
            return None
        claimed = targets.validated_target(entry, name, ref, chat, thread)
    chat, thread, error = claimed
    return None if error is not None else (chat, thread)
