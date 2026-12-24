"""Local, per-profile iMessage binding (``<profile>/imsg.json``). Stdlib only.

Nothing personal lives in source: the recipient handle, chat GUID and chat rowid exist only in the profile's local
config file, written by the operator. The binding is deliberately narrow and fails closed:

- ``chat_guid`` must be a 1:1 chat GUID in one of the two forms Messages writes for a conversation with the handle:
  ``iMessage;-;<handle>`` or the service-neutral ``any;-;<handle>`` (macOS 26+ chat.db / imsg 0.20.0). The prefix is
  case-exact; ``SMS;`` and groups (``;+;``) are rejected. ``any;-;`` does NOT pin a service (such a chat can carry
  SMS), so the service is enforced per message instead: every send goes by handle with ``service: "imessage"`` (never
  by chat GUID, never SMS or auto) and must read back as an iMessage row; under ``any;-;`` every inbound message must
  also read back as an iMessage row before dispatch, and ``plain_owner`` is refused. The configured string is used
  verbatim: inbound, history and ownership comparisons are exact string equality (no normalisation between the two
  forms).
- The handle is an ordinary e-mail address or an E.164 phone number (ASCII only; no wildcards, control or zero-width
  characters).
- ``allowed_sender`` must be exactly (case-sensitively) the handle inside ``chat_guid`` (the one human allowed to talk
  to the owner).
- ``owner`` is the Hermes profile that owns every message sent through this binding (ownership ledger key).
- ``fallback`` is ``"telegram"`` or absent; nothing else.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

CONFIG_NAME = "imsg.json"
_HANDLE = r"(?:\+[0-9]{6,15}|[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})+)"
_GUID = re.compile(r"^(?:iMessage|any);-;(" + _HANDLE + r")\Z")   # \Z: no trailing-newline variant
_OWNER = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_PREFIX = re.compile(r"^[A-Z]{2,12}$")
KEYS = {"enabled", "owner", "chat_guid", "chat_rowid", "allowed_sender", "imsg_bin", "db", "prefix", "fallback",
        "plain_owner", "ledger", "send_timeout_s", "reconcile_window_s", "max_event_age_s"}


class ConfigError(ValueError):
    """Invalid binding; the message never contains the configured handle."""


@dataclass(frozen=True)
class ImsgConfig:
    owner: str
    chat_guid: str
    chat_rowid: int
    allowed_sender: str
    ledger: Path
    imsg_bin: str = "imsg"
    db: str | None = None
    prefix: str = "RUBY"
    fallback: str | None = None
    plain_owner: bool = False
    enabled: bool = True
    send_timeout_s: float = 30.0
    reconcile_window_s: int = 1800
    max_event_age_s: int = 120

    def __repr__(self) -> str:  # never print the handle
        return f"ImsgConfig(owner={self.owner!r}, chat=<bound>, fallback={self.fallback!r}, enabled={self.enabled})"

    __str__ = __repr__


def handle_of(chat_guid: str) -> str | None:
    m = _GUID.match(chat_guid or "")
    return m.group(1) if m else None


def parse(doc: dict, *, profile_home: Path) -> ImsgConfig:
    if not isinstance(doc, dict):
        raise ConfigError("imsg config must be a JSON object")
    unknown = set(doc) - KEYS
    if unknown:
        raise ConfigError(f"unknown imsg config keys: {sorted(unknown)}")
    owner = doc.get("owner")
    if not isinstance(owner, str) or not _OWNER.match(owner):
        raise ConfigError("owner must be a profile name")
    guid = doc.get("chat_guid")
    handle = handle_of(guid) if isinstance(guid, str) else None
    if handle is None:
        raise ConfigError("chat_guid must be a 1:1 iMessage chat GUID (iMessage;-;<handle> or any;-;<handle>)")
    sender = doc.get("allowed_sender")
    if not isinstance(sender, str) or sender != handle:
        raise ConfigError("allowed_sender must equal the handle bound in chat_guid")
    rowid = doc.get("chat_rowid")
    if not isinstance(rowid, int) or isinstance(rowid, bool) or rowid <= 0:
        raise ConfigError("chat_rowid must be a positive integer")
    prefix = doc.get("prefix", "RUBY")
    if not isinstance(prefix, str) or not _PREFIX.match(prefix):
        raise ConfigError("prefix must be 2-12 uppercase letters")
    fallback = doc.get("fallback")
    if fallback not in (None, "telegram"):
        raise ConfigError("fallback must be \"telegram\" or absent")
    plain = doc.get("plain_owner", False)
    enabled = doc.get("enabled", True)
    if not isinstance(plain, bool) or not isinstance(enabled, bool):
        raise ConfigError("plain_owner / enabled must be booleans")
    if plain and guid.startswith("any;"):
        raise ConfigError("plain_owner is not allowed with a service-neutral any;-; chat_guid")
    ledger = doc.get("ledger")
    if ledger is None:
        ledger_path = Path(profile_home) / "workspace" / "imsg" / "ledger.sqlite"
    elif isinstance(ledger, str) and Path(ledger).is_absolute():
        ledger_path = Path(ledger)
    else:
        raise ConfigError("ledger must be an absolute path")
    imsg_bin = doc.get("imsg_bin", "imsg")
    db = doc.get("db")
    if not isinstance(imsg_bin, str) or not imsg_bin or (db is not None and not isinstance(db, str)):
        raise ConfigError("imsg_bin / db must be strings")
    nums = {}
    for key, default, lo, hi in (("send_timeout_s", 30.0, 10.0, 120.0), ("reconcile_window_s", 1800, 60, 86400),
                                 ("max_event_age_s", 120, 10, 3600)):
        val = doc.get(key, default)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not lo <= val <= hi:
            raise ConfigError(f"{key} must be a number in [{lo}, {hi}]")
        nums[key] = val
    return ImsgConfig(owner=owner, chat_guid=guid, chat_rowid=rowid, allowed_sender=sender, ledger=ledger_path,
                      imsg_bin=imsg_bin, db=db, prefix=prefix, fallback=fallback, plain_owner=plain, enabled=enabled,
                      send_timeout_s=float(nums["send_timeout_s"]), reconcile_window_s=int(nums["reconcile_window_s"]),
                      max_event_age_s=int(nums["max_event_age_s"]))


def load(profile_home: Path) -> ImsgConfig | None:
    """``None`` when the profile has no ``imsg.json`` (iMessage off). Raises :class:`ConfigError` when it is invalid."""
    path = Path(profile_home) / CONFIG_NAME
    if not path.exists():
        return None
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ConfigError(f"imsg config unreadable: {type(exc).__name__}") from None
    return parse(doc, profile_home=Path(profile_home))
