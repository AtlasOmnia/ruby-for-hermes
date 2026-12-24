"""Read-only session-store scanner (spec §4 session-scan rule, §7b self-ingestion rule).

Reads the Hermes session stores of the four source profiles (``default``, ``business``, ``work``, ``work-email``)
strictly read-only (``immutable`` is never set, so live WAL writers are respected). A WAL store (WAL header, or a
``-wal``/``-shm`` beside it) is never opened in-process: in-process ``mode=ro`` still maps and writes its ``-shm``
(and creates one when missing), so it is read only through the approved observer (:mod:`ruby.sqlite_observer`,
``SQLITE-OBSERVER.md``) with one confined worker per statement (:class:`ObservedConnection`). A WAL without its SHM,
an unsupported platform or a denied sandbox is a refusal (``sqlite3.OperationalError``), never stale or DB-only
rows. A rollback-journal store is opened in-process with ``mode=ro``, ``query_only`` and a short busy timeout.
Nothing here calls a model or writes anywhere; :mod:`ruby.extract` owns the model call and the watermark commit.

All-app mode (``conversations.mode = direct``; fresh installs, explicit choice on upgrades): any source with
``chat_type=dm`` qualifies unless automated or switched off. Native local surfaces may omit the type. Unknown
types are skipped. Per-app and per-profile switches narrow the reading scope; existing caps remain unchanged.
A group, channel or thread row is read only when exactly one Hermes admission record (``session_admissions``,
principal ``messaging:``) matches it -- same message id, the row's session its target or in its lineage, same app
and chat, not a bot -- and names the user as its sender: the one id the same app's direct chats in this profile
show (:func:`_group_senders`). Its text is the record's own ``text`` (what the sender sent, without the ``[Name]``
label, channel history or reply quote Hermes adds to the row). An assistant row counts only when the user row it
follows (the last one before it in its session) is confirmed. Every other group row is skipped and counted.

Legacy selection (without that choice, kept exactly for existing settings):
- user-facing sources only (default ``local, tui, gui, desktop, telegram, api_server``); Telegram and Discord
  direct messages only (``telegram_dm_only`` / ``discord_dm_only``, default true; groups are opt-in);
- never cron / subagent / kanban / oneshot / tool sessions, synthetic ``created_source`` sessions, delegated
  sessions (``model_config._delegate_from``), rows owned by another profile or by ``ruby``;
- **extra stores** (S8, ``extra_stores``): additional existing profiles (never ``ruby``, never a built-in, lane
  ``personal``/``business`` only — never ``work``) with their own ``sources`` allowlist from :data:`KNOWN_SOURCES`. Only
  such a declaration can admit ``cron``; the built-in stores never read cron (global ``sources`` may not contain
  it). In a cron session the user turn is the job prompt and is skipped (``cron_prompt_skipped``); the
  assistant-authored briefing is the content, capped at ``caps.cron_assistant_chars`` (never above ``batch_chars``);
  every other rule (Ruby-ask contract, other excluded created sources, session/store/scan caps) still applies;
- only visible user/assistant turns (``display_kind`` null or ``steer``; active or compacted; not compression
  summaries; non-empty text);
- **only the person's own words** (issue #32): in a user turn the reply quote Hermes puts in front of a reply
  (:data:`REPLY_QUOTE`) and a preserved task-list block are removed before the character cap; a user turn that is an
  automatic notice Hermes stored as ``user`` (:data:`NOTICE`, or ending with :data:`NOTICE_FOOTER`) is skipped
  (``notice_skipped``), one that is only a quote too (``quote_only``); a skill turn, also one behind Hermes' attachment
  notes, keeps only the person's request (:func:`skill_turn_request`) and is skipped as a notice when it has none; a
  repeated copy compression left behind (same session, role, timestamp and text, a newer id) is read once
  (``repeated``); in a group chat (``chat_type`` set and
  not ``dm``) a user turn with channel history, or with a bracketed speaker label (``[Name] ...``) opening any
  paragraph behind Hermes' attachment notes, is not clearly the owner's and is skipped (``speaker_unclear``; the
  store cannot tell a per-person group session from a shared one, so the owner's own leading ``[tag]`` there is
  skipped too). Skipped turns still move the high-water mark;
- **Ruby-ask contract** (used by S6): a session whose title starts with ``[ruby-ask]`` (case-insensitive) or
  whose ``model_config`` JSON carries a non-empty ``ruby_origin``, or whose id starts with ``spec-ro-ruby-`` (S6 ask
  sessions), is skipped entirely; inside any other session
  a user turn whose text starts with ``[ruby-ask]`` and the assistant turns answering it are skipped;
- first run starts at ``now - lookback_days`` (default 7); later runs resume above the per-store message-id
  watermark, still bounded by the lookback (never a full-history dump); messages younger than
  ``min_age_minutes`` are left for the next scan and bound the high-water mark.

Caps: per message (user/assistant, never above ``batch_chars``), per session (overflow of one session in one
scan is dropped and counted), per store and per scan (remainder deferred to the next scan: the high-water
mark stops at the last processed row). Text is sanitized (injected memory/context blocks removed, directive
patterns and invisible characters redacted, code fences neutralised) and marked untrusted by the prompt.
Excerpt text lives in memory only; it is never persisted.

**Profile names** (``scan.json`` ``profile_names``, optional): ``business``, ``work`` and ``work-email`` are ROLES. A
user whose Hermes profiles have other names maps each role to the real profile name, for example
``{"business": "acme", "work": "dayjob", "work-email": "dayjob-mail"}``. The named profile then IS that built-in
store: same lane (fixed by the role, never by the name), same sources, caps and rules. Everything else in the settings
and in the store (``stores`` entries, ``memory.mnemosyne`` keys, watermarks, ``<profile>:<id>`` refs) names the real
profile, because Hermes stamps sessions with it. Absent = the role names are the profile names (:func:`parse_profile_names`).
"""
from __future__ import annotations

import copy
import hashlib
import itertools
import json
import os
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from .schedule import to_local
from . import hours as _h
from .sqlite_observer import ReadOnlyConnection

SCHEMA = "ruby-scan/v1"
FILE_NAME = "scan.json"
PROFILES = ("default", "business", "work", "work-email")
ROLES = PROFILES[1:]  # the built-in roles a differently named Hermes profile may fill (``profile_names``); never default
PROFILE_NAMES_KEY = "profile_names"
RUBY_PROFILE = "ruby"
RUBY_ASK_TAG = "[ruby-ask]"
RUBY_ORIGIN_KEY = "ruby_origin"
# S6: every Ruby ask runs in a target session whose id starts with this (specialist-routing's "spec-ro-" read-only
# mark + "ruby-"); such sessions are skipped whole, in addition to the title / model_config / turn-tag contract.
RUBY_SESSION_PREFIX = "spec-ro-ruby-"
LANES = ("personal", "business", "work")
DEFAULT_LANES = {"default": "personal", "business": "business", "work": "work", "work-email": "work"}
FIXED_LANES = {"business": "business", "work": "work", "work-email": "work"}
DEFAULT_SOURCES = ["local", "tui", "gui", "desktop", "telegram", "api_server"]
# Sources an extra store (``extra_stores``) may allow. ``cron`` is only ever admitted per extra store, never for the
# built-in stores (their global ``sources`` may not contain it); subagent/kanban/oneshot/tool are never sources.
KNOWN_SOURCES = ("local", "tui", "gui", "desktop", "telegram", "api_server", "cron", "bot_room")
# All-app mode is opt-in for existing files. Its default lives in the fresh-install example.
CONVERSATIONS = "conversations"
APP_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}\Z")
AUTOMATED_SOURCES = frozenset((
    "cron", "subagent", "kanban", "oneshot", "tool", "background", "a2a", "bot_room", "webhook", "msgraph_webhook",
    "process_complete", "async_delegation_complete", "internal_notification", "model_switch"))
LOCAL_SURFACES = frozenset({"local", "tui", "gui", "desktop", "cli", "api_server"})
# ``group_identity_unavailable`` is no longer produced; it stays so an older scan record's counts still show.
CONVERSATION_REASONS = ("automated", "app_off", "group_identity_unavailable", "chat_type_unknown", "ruby_ask",
                        "group_not_confirmed", "group_no_direct_chat", "group_several_people",
                        "group_records_unknown")
GROUP_KINDS = ("group", "channel", "thread")
MESSAGING_PRINCIPAL = "messaging:"
ADMISSION_COLS = {"request_id", "principal_id", "target_session_id", "lineage_json", "payload_json"}
EXTRA_LANES = ("personal", "business")  # never work for an added store
PROFILE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}\Z")   # F11 (G3-9): \Z, never $ (a final newline)
EXTRA_STORE_KEYS = {"profile", "lane", "sources", "path", "memories_dir", "local_only", "enabled"}
EXCLUDED_CREATED_SOURCES = ["cron", "subagent", "kanban", "oneshot", "tool", "process_complete",
                            "async_delegation_complete", "internal_notification", "model_switch"]
REQUIRED_SESSION_COLS = {"id", "source", "title", "started_at", "profile_name", "chat_type", "created_source",
                         "model_config"}
REQUIRED_MESSAGE_COLS = {"id", "session_id", "role", "content", "timestamp", "display_kind", "active", "compacted",
                         "_compressed_summary"}
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

DEFAULT_CAPS = {"user_chars": 1500, "assistant_chars": 600, "session_chars": 6000, "batch_chars": 8000,
                "store_chars": 24000, "scan_chars": 60000, "max_messages_per_store": 500,
                "cron_assistant_chars": 1500}
DEFAULT_MEMORY = {"enabled": True, "files": ["USER.md", "MEMORY.md"], "review_days": 30, "batch_chars": 8000,
                  "entry_chars": 1500, "mnemosyne": {}, "mnemosyne_min_importance": 0.7, "mnemosyne_limit": 200,
                  "notes": False}
DEFAULTS = {"enabled": True, "times": list(_h.SCAN_TIMES), "hermes_root": "~/.hermes", "lookback_days": 7,
            "min_age_minutes": 30, "busy_timeout_ms": 2000, "wait_deadline_s": 1200, "max_attempts_per_slot": 3,
            "sources": DEFAULT_SOURCES, "telegram_dm_only": True, "discord_dm_only": True,
            "excluded_created_sources": EXCLUDED_CREATED_SOURCES,
            "caps": DEFAULT_CAPS, "memory": DEFAULT_MEMORY, "stores": [], "extra_stores": []}

MEMORY_CONTEXT = re.compile(r"<memory-context\b[^>]*>.*?</memory-context\s*>", re.I | re.S)
ATTACHED_CONTEXT = re.compile(r"(?m)^--- Attached Context ---\s*$.*\Z", re.S)
INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(?:\w+\s+)*(?:previous|all|above|prior)\s+(?:\w+\s+)*instructions", re.I),
    re.compile(r"do\s+not\s+tell\s+the\s+user", re.I),
    re.compile(r"system\s+prompt\s+override", re.I),
    re.compile(r"disregard\s+(?:\w+\s+){0,8}(your|all|any)\s+(?:\w+\s+){0,8}(instructions|rules|guidelines)", re.I),
)
INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")

# Issue #32: text Hermes stores in a ``user`` row that the person did not write (shapes from the Hermes source).
# The reply quote in front of a reply: the gateway pointer (gateway/inbound_reply_context.reply_pointer:
# ``[Replying to: "..."]``, ``[Replying to your previous message: "..."]``, ``[Replying to an earlier scheduled cron
# delivery (...): "..."]``), optionally behind the Discord ``[Triggering message id: ...]`` note older stores keep,
# or Desktop's ``[Reply context] ... [End reply context]`` (agent/reply_quote). The gateway quote runs to the LAST
# closing ``"]`` + blank line, so a quote that holds one is never left half in (at worst some own text goes too). A
# pointer alone stored without its blank line, whose quote holds ``"]`` + blank line, is still a quote alone
# (:func:`own_words`).
_TRIGGER_NOTE = r"(?:\[Triggering message id: [^\n]*\]\n\n)?"
_POINTER = r'\[Replying to(?: your previous message| an earlier scheduled cron delivery \([^)\n]*\))?: ".*"\]'
REPLY_QUOTE = re.compile(r"\A\s*" + _TRIGGER_NOTE + r"(?:" + _POINTER + r"\n\n|\[Reply context\] .*?\[End reply "
                         r"context\](?:\n\n|\s*\Z))", re.S)
QUOTE_ONLY = re.compile(r"\A\s*" + _TRIGGER_NOTE + _POINTER + r"\s*\Z", re.S)
TRIGGER_NOTE = re.compile(r"\A\s*\[Triggering message id: [^\n]*\](?:\n\n|\s*\Z)")
# The task list compression folds into a user row (tools/todo_tool.py header and footer lines).
TASK_LIST_BLOCK = re.compile(r"^\[Your active task list was preserved across context compression\]\r?$.*?"
                             r"(?:^\[End of preserved task list\]\r?$|\Z)", re.S | re.M)
# Automatic notices Hermes stores as ``user`` rows (agent/completion_notices/rendering.py, gateway/run_notifications.py,
# gateway/session_automation.py, session_rules/turns.py, agent/context_compressor._SYNTHETIC_USER_ROW_PREFIXES,
# agent/prompt_builder.CONTROL_FRAME_OPENERS, persistence/.../timeline._SYNTHETIC_PROMPT). ``[IMPORTANT: ...]`` only
# with Hermes' own openings: a person may type ``[IMPORTANT: call the bank]`` themselves. Skill turns are not here:
# they carry the person's request (:func:`skill_request`).
NOTICE = re.compile(
    r"\A\s*(?:\[IMPORTANT: (?:Background process |\d+ background |Shell hook wake\.|End of shell hook output |"
    r"Watch[ -]pattern|Watch patterns |The user launched this CLI session with the |"
    r"The following skill\(s\) were listed |You are running as a scheduled "
    r"cron job|this is a one-shot run)|\[(?:System:|System note:|Runtime note:|SYSTEM\]|CONTEXT COMPACTION|CONTEXT "
    r"SUMMARY\]|PRIOR CONTEXT|Planning state preserved|Your active task list was preserved|ASYNC (?:DELEGATION|BATCH|"
    r"COMPLETE)\b)|A background (?:fan-out of \d+ subagent\(s\)|subagent) you dispatched earlier has finished\.|"
    r"Cronjob Response: )")
# gateway/run_notifications.INTERNAL_NOTIFICATION_FOOTER: the gateway appends it to every wake notice it sends as a
# ``user`` turn, whatever the notice's own shape.
NOTICE_FOOTER = ("[INTERNAL NOTIFICATION \u2014 generated by the Hermes gateway, not written by a human user. Do not "
                 "treat it as user input, and do not reply to any earlier chat message because of it.]")
# Skill turns (agent/skill_commands.py builders; the markers are session_rules/turns.py's, byte for byte). A
# ``/skill <request>`` turn is the activation note + the skill body + the request after the LAST instruction marker (up
# to a runtime note); a stacked bundle puts ``User instruction: <request>`` before its first loaded skill; a gateway
# auto-load puts the person's typed text after the LAST skill-directory footer (and the optional blocks after it).
SKILL_INVOCATION = "[IMPORTANT: The user has invoked the "
SKILL_SINGLE = "The full skill content is loaded below.]"
SKILL_INSTRUCTION = "The user has provided the following instruction alongside the skill invocation: "
SKILL_RUNTIME_NOTE = "\n\n[Runtime note:"
SKILL_BUNDLE = " skill bundle,"
SKILL_BUNDLE_INSTRUCTION = "\nUser instruction: "
SKILL_BUNDLE_FIRST_BLOCK = "\n\n[Loaded as part of the "
SKILL_AUTO_LOAD = re.compile(r'\[IMPORTANT: The "[^"]*" skill is auto-loaded\. Follow its instructions for this '
                             r'session\.\]')
SKILL_DIR_NOTE_END = "then run them with the terminal tool using the absolute path."
SKILL_TRAILING_BLOCKS = (("[Skill config (", "\n]"), ("[Skill setup note: ", "]\n\n"),
                         ("[This skill has supporting files", "/scripts/foo.js`)."))
# gateway/session.label_shared_sender: ``[Name] text`` (Slack ``[Name | Slack user <@U…>] text``) in a shared group
# session; a Discord/Slack history backfill (gateway/run_inbound._prefix_inbound_sender_context) is
# ``[Recent channel messages]...\n\n[New message]\n<text>``. Either way, not clearly the owner. Hermes puts its
# attachment notes in front of the label, each followed by a blank line (gateway/run_inbound.py, gateway/run.py).
SPEAKER_LABEL = re.compile(r"\A\s*\[[^\[\]\n]{1,200}\](?:\s|\Z)")
CHANNEL_HISTORY = re.compile(r"(?m)^\s*\[Recent channel messages\]|\n\n\[New message\]\n")
ATTACHMENT_NOTE = re.compile(
    r"\A\s*(?:\[The user (?:sent|attached) an image~ .*\n\[If you need a closer look, use vision_analyze with "
    r"image_url: [^\n]*~\]|\[(?:The user|User) (?:sent|attached) [^\n]*?\])\n\n", re.S)
DM_CHAT_TYPES = ("", "dm")
SKIP_COUNTS = ("notice_skipped", "quote_only", "repeated", "speaker_unclear")


class ConfigError(ValueError):
    pass


# ---------- config ----------

def _posint(v, name: str, lo: int = 1, hi: int = 10_000_000) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ConfigError(f"{name} must be an integer in [{lo}, {hi}]: {v!r}")
    return v


def _str_list(v, name: str) -> list[str]:
    if not isinstance(v, list) or not all(isinstance(x, str) and x for x in v):
        raise ConfigError(f"{name} must be a list of strings")
    return list(v)


def _ruby_home(root: Path) -> Path:
    return (root / "profiles" / RUBY_PROFILE).resolve()


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent)
        return True
    except ValueError:
        return False


def _default_paths(root: Path, profile: str) -> tuple[Path, Path]:
    home = root if profile == "default" else root / "profiles" / profile
    return home / "state.db", home / "memories"


def parse_profile_names(given) -> dict[str, str]:
    """``profile_names``: role -> the real Hermes profile name filling it. ``{}`` when absent (or every entry names
    the role itself). Fail closed: only the roles in :data:`ROLES`; a valid profile name; never ``default``, Ruby's
    own profile or the built-in name of another role (a swap would move a work profile into another lane); two roles
    never share one profile. Raises ConfigError."""
    if given is None:
        return {}
    if not isinstance(given, dict):
        raise ConfigError(f"{PROFILE_NAMES_KEY} must map a role {ROLES} to a profile name")
    out: dict[str, str] = {}
    for role, name in given.items():
        if role not in ROLES:
            raise ConfigError(f"{PROFILE_NAMES_KEY}: unknown role {role!r}; roles are {ROLES}")
        if not isinstance(name, str) or not PROFILE_NAME_RE.match(name):
            raise ConfigError(f"{PROFILE_NAMES_KEY}: {role} needs a profile name")
        if name == RUBY_PROFILE:
            raise ConfigError("Ruby never scans its own profile")
        if name != role and name in PROFILES:
            raise ConfigError(f"{PROFILE_NAMES_KEY}: {name!r} is a built-in profile and cannot fill the {role} role")
        if name != role:
            out[role] = name
    if len(set(out.values())) != len(out):
        raise ConfigError(f"{PROFILE_NAMES_KEY}: one profile cannot fill two roles")
    return out


def effective_profiles(names=None) -> tuple:
    """The four built-in profiles under their real names, in :data:`PROFILES` order."""
    names = names or {}
    return tuple(names.get(p, p) for p in PROFILES)


def profile_role(profile, names=None) -> str | None:
    """The built-in role (``default`` included) the real profile ``profile`` fills, else None. A role name that
    ``profile_names`` gave to another profile is no longer a profile in scope."""
    for role, real in zip(PROFILES, effective_profiles(names)):
        if real == profile:
            return role
    return None


def _read_doc(path: Path):
    """``scan.json`` as JSON. A repeated ``profile_names`` key, or a role given twice inside it, is refused (plain
    ``json.loads`` would silently keep the last one)."""
    return decode_doc(path.read_text())


def decode_doc(raw: str):
    """Shared decoding for the runtime and Controls: repeated keys are not a saved choice."""
    def pairs(items):
        d = dict(items)
        if len(d) != len(items):
            raise ConfigError("scan config: a key is given twice")
        return d
    return json.loads(raw, object_pairs_hook=pairs)


def load_profile_names(data_dir) -> dict[str, str]:
    """The ``profile_names`` of ``scan.json`` for the other readers (asks, status): ``{}`` when the file or the key is
    absent. An unreadable file is a ConfigError (whether a mapping exists is then unknown)."""
    path = Path(data_dir) / FILE_NAME
    if not path.exists():
        return {}
    try:
        doc = _read_doc(path)
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"scan.json unreadable: {type(exc).__name__}") from exc
    if not isinstance(doc, dict):
        raise ConfigError("scan config must be an object")
    return parse_profile_names(doc.get(PROFILE_NAMES_KEY))


def _stores(root: Path, given, names=None) -> list[dict]:
    profiles = effective_profiles(names)
    if not isinstance(given, list):
        raise ConfigError("stores must be a list")
    by_profile: dict[str, dict] = {}
    for e in given:
        if not isinstance(e, dict) or not isinstance(e.get("profile"), str):
            raise ConfigError("each store needs a profile")
        p = e["profile"]
        if p == RUBY_PROFILE:
            raise ConfigError("Ruby never scans its own profile")
        if p not in profiles:
            raise ConfigError(f"profile {p!r} is outside the approved scan scope {profiles}")
        unknown = set(e) - {"profile", "path", "lane", "local_only", "memories_dir", "enabled"}
        if unknown:
            raise ConfigError(f"unknown store keys: {sorted(unknown)}")
        by_profile[p] = e
    out = []
    ruby_home = _ruby_home(root)
    for role, p in zip(PROFILES, profiles):  # ``p`` is the real profile; the lane rules belong to its role
        e = by_profile.get(p, {})
        if e.get("enabled", True) is False:
            continue
        db, mem = _default_paths(root, p)
        path = Path(e["path"]).expanduser() if e.get("path") else db
        mdir = Path(e["memories_dir"]).expanduser() if e.get("memories_dir") else mem
        for x in (path, mdir):
            if _inside(x, ruby_home):
                raise ConfigError("a scan path points into Ruby's own profile")
        lane = e.get("lane", DEFAULT_LANES[role])
        if lane not in LANES:
            raise ConfigError(f"unknown lane {lane!r}")
        if role in FIXED_LANES and lane != FIXED_LANES[role]:
            raise ConfigError(f"profile {p!r} lane is fixed to {FIXED_LANES[role]!r}")
        local_only = lane == "work" or bool(e.get("local_only", False))
        out.append({"profile": p, "path": path, "memories_dir": mdir, "lane": lane, "local_only": local_only,
                    "sources": None, "extra": False})
    return out


def _extra_stores(root: Path, given, names=None, *, direct=False) -> list[dict]:
    """Additional read-only stores declared in ``extra_stores`` (S8). Each needs an existing, non-Ruby, non-built-in
    profile, a lane in :data:`EXTRA_LANES` (never work) and a non-empty ``sources`` allowlist from
    :data:`KNOWN_SOURCES` (the only place ``cron`` can be admitted). Raises ConfigError."""
    if not isinstance(given, list):
        raise ConfigError("extra_stores must be a list")
    out, seen = [], set()
    ruby_home = _ruby_home(root)
    for e in given:
        if not isinstance(e, dict) or not isinstance(e.get("profile"), str):
            raise ConfigError("each extra store needs a profile")
        unknown = set(e) - EXTRA_STORE_KEYS
        if unknown:
            raise ConfigError(f"unknown extra store keys: {sorted(unknown)}")
        p = e["profile"]
        if p == RUBY_PROFILE:
            raise ConfigError("Ruby never scans its own profile")
        if not PROFILE_NAME_RE.match(p):
            raise ConfigError(f"extra store profile {p!r} is not a profile name")
        if p in PROFILES or p in effective_profiles(names):  # a role name stays reserved when another profile fills it
            raise ConfigError(f"profile {p!r} is a built-in store; configure it under stores")
        if p in seen:
            raise ConfigError(f"extra store {p!r} declared twice")
        seen.add(p)
        if not (root / "profiles" / p).is_dir():
            raise ConfigError(f"extra store profile {p!r} does not exist")
        lane = e.get("lane")
        if lane not in EXTRA_LANES:
            raise ConfigError(f"extra store lane must be one of {EXTRA_LANES}: {lane!r}")
        sources = e.get("sources", [] if direct else None)
        if not isinstance(sources, list) or (not sources and not direct) or not all(isinstance(x, str) for x in sources):
            raise ConfigError("extra store sources must be a non-empty list")
        bad = [x for x in sources if not APP_RE.fullmatch(x)] if direct else [x for x in sources if x not in KNOWN_SOURCES]
        if bad:
            raise ConfigError(f"unknown extra store sources {bad}; known: {KNOWN_SOURCES}")
        if not isinstance(e.get("enabled", True), bool) or not isinstance(e.get("local_only", False), bool):
            raise ConfigError("extra store enabled / local_only must be booleans")
        db, mem = _default_paths(root, p)
        path = Path(e["path"]).expanduser() if e.get("path") else db
        mdir = Path(e["memories_dir"]).expanduser() if e.get("memories_dir") else mem
        for x in (path, mdir):
            if _inside(x, ruby_home):
                raise ConfigError("a scan path points into Ruby's own profile")
        if e.get("enabled", True) is False:
            continue
        out.append({"profile": p, "path": path, "memories_dir": mdir, "lane": lane,
                    "local_only": bool(e.get("local_only", False)), "sources": list(dict.fromkeys(sources)),
                    "extra": True})
    return out


def _check_store_paths(root: Path, stores: list[dict], mnemosyne: dict) -> None:
    """F11 (G3-3): what a store reads is its own profile's data, so its lane is the lane of the data. Fail closed:
    - a store's profile directory (``profiles/<name>``: a mapped role, a built-in role or an extra store) is never a
      symlink, and its real path never equals or lies inside another store's;
    - a ``path``, ``memories_dir`` or ``memory.mnemosyne`` path never resolves inside another profile's directory
      (``profiles/<other>``, or the Hermes root outside ``profiles/`` for anyone but ``default``), and never equals or
      lies inside (or contains) a path or profile directory of another store, wherever it is.
    The Hermes root itself (``hermes_root``, the ``default`` profile's home) is the user's own setting and may be a
    symlink. Raises ConfigError."""
    real_root, real_profiles = root.resolve(), (root / "profiles").resolve()

    def within(x: Path, y: Path) -> bool:
        return x == y or y in x.parents

    def owner(x: Path) -> str | None:
        if within(x, real_profiles):
            return x.relative_to(real_profiles).parts[0] if x != real_profiles else ""
        return "default" if within(x, real_root) else None

    own: dict[str, list[Path]] = {}
    for s in stores:
        p = s["profile"]
        homes = []
        if p != "default":
            home = root / "profiles" / p
            if home.is_symlink():
                raise ConfigError(f"profile {p!r}: its directory is a symlink; Ruby reads a profile's own directory "
                                  "only")
            homes.append(home.resolve())
        paths = [Path(x).resolve() for x in (s["path"], s["memories_dir"], mnemosyne.get(p)) if x is not None]
        for x in paths:
            if owner(x) not in (None, p):
                raise ConfigError(f"profile {p!r}: a scan path points into another profile's directory")
        own[p] = homes + paths
    for p, mine in own.items():
        for q, theirs in own.items():
            if q != p and any(within(x, y) or within(y, x) for x in mine for y in theirs):
                raise ConfigError(f"profile {p!r}: a scan path or its directory is also another store's ({q!r})")


def conversation_choice(value) -> dict:
    """Validate the optional all-app choice; absence, unlike an empty object, preserves old settings."""
    if not isinstance(value, dict) or set(value) - {"mode", "apps", "profiles"}:
        raise ConfigError("invalid conversations choice")
    mode = value.get("mode", "legacy")
    if mode not in ("legacy", "direct"):
        raise ConfigError("conversations.mode must be legacy or direct")
    out = {"mode": mode}
    for key, pattern in (("apps", APP_RE), ("profiles", PROFILE_NAME_RE)):
        given = value.get(key, {})
        if not isinstance(given, dict) or len(given) > 128 or any(
                not isinstance(k, str) or not pattern.fullmatch(k) or type(v) is not bool
                or (key == "profiles" and k == RUBY_PROFILE) for k, v in given.items()):
            raise ConfigError("invalid conversations " + key)
        out[key] = dict(given)
    return out


def watermark_key(store: dict, cfg: dict) -> str:
    """Each opted-in reading scope resumes independently. A new scope reuses the first-scan bounds.

    Old settings keep their exact watermark key. No schema change; older Ruby ignores the additional keys.
    """
    choice = cfg.get(CONVERSATIONS)
    if choice is None:
        return store["profile"]
    scope = {"mode": choice.get("mode", "legacy"), "apps": choice.get("apps", {}),
             "sources": store_sources(store, cfg), "path": str(store["path"])}
    digest = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
    return store["profile"] + ":conversations:" + digest


def all_apps(cfg: dict) -> bool:
    return cfg.get(CONVERSATIONS, {}).get("mode") == "direct"


def conversation_skip(row, store: dict, cfg: dict) -> str | None:
    """Session-level reasons. Unknown apps need an explicit dm chat type. A group passes here and is judged row by
    row from its admission records (:func:`_group_senders`), never from names, a session owner or silence.
    """
    source = row["source"]
    kind = str(row["chat_type"] or "").strip().lower()
    try:
        model = json.loads(row["model_config"] or "{}")
    except (TypeError, ValueError):
        model = {}
    cron = source == "cron" and store.get("extra") and "cron" in (store.get("sources") or [])
    if ((source in AUTOMATED_SOURCES and not cron) or kind == "webhook"
            or (row["created_source"] in AUTOMATED_SOURCES | set(EXCLUDED_CREATED_SOURCES) | set(cfg["excluded_created_sources"])
                and not (cron and row["created_source"] == "cron"))
            or (isinstance(model, dict) and model.get("_delegate_from"))):
        return "automated"
    if cfg.get(CONVERSATIONS, {}).get("apps", {}).get(source) is False:
        return "app_off"
    if is_ruby_ask_title(row["title"]) or _ruby_origin(row["model_config"]) or str(row["session_id"]).startswith(RUBY_SESSION_PREFIX):
        return "ruby_ask"
    if cron or kind in GROUP_KINDS:
        return None
    if kind != "dm" and not (not kind and source in LOCAL_SURFACES):
        return "chat_type_unknown"
    return None


def parse_config(doc) -> dict:
    if not isinstance(doc, dict):
        raise ConfigError("scan config must be an object")
    if doc.get("schema", SCHEMA) != SCHEMA:
        raise ConfigError(f"schema must be {SCHEMA}")
    unknown = set(doc) - set(DEFAULTS) - {"schema", "_comment", PROFILE_NAMES_KEY, CONVERSATIONS}
    if unknown:
        raise ConfigError(f"unknown scan config keys: {sorted(unknown)}")
    names = parse_profile_names(doc.get(PROFILE_NAMES_KEY))
    if CONVERSATIONS in doc:
        conversation_choice(doc[CONVERSATIONS])
    cfg = copy.deepcopy(DEFAULTS)
    for k, v in doc.items():
        if k in ("caps", "memory"):
            if not isinstance(v, dict):
                raise ConfigError(f"{k} must be an object")
            extra = set(v) - set(DEFAULTS[k])
            if extra:
                raise ConfigError(f"unknown {k} keys: {sorted(extra)}")
            cfg[k].update(v)
        elif k not in ("schema", "_comment", PROFILE_NAMES_KEY):
            cfg[k] = v
    cfg["schema"] = SCHEMA
    if not all(isinstance(cfg[k], bool) for k in ("enabled", "telegram_dm_only", "discord_dm_only")):
        raise ConfigError("enabled / telegram_dm_only / discord_dm_only must be booleans")
    times = _str_list(cfg["times"], "times")
    if not times or not all(TIME_RE.match(t) for t in times):
        raise ConfigError("times must be HH:MM local times")
    cfg["times"] = sorted(set(times))
    root = Path(str(cfg["hermes_root"])).expanduser()
    cfg["hermes_root"] = root
    _posint(cfg["lookback_days"], "lookback_days", 1, 30)
    _posint(cfg["min_age_minutes"], "min_age_minutes", 0, 24 * 60)
    _posint(cfg["busy_timeout_ms"], "busy_timeout_ms", 1, 5000)
    _posint(cfg["wait_deadline_s"], "wait_deadline_s", 0, 2700)  # + one in-flight request < cron script timeout
    _posint(cfg["max_attempts_per_slot"], "max_attempts_per_slot", 1, 20)
    cfg["sources"] = _str_list(cfg["sources"], "sources")
    if "cron" in cfg["sources"]:
        raise ConfigError("cron is never a source of the built-in stores; allow it per extra store")
    cfg["excluded_created_sources"] = _str_list(cfg["excluded_created_sources"], "excluded_created_sources")
    for k in DEFAULT_CAPS:
        _posint(cfg["caps"][k], f"caps.{k}")
    m = cfg["memory"]
    if not isinstance(m["enabled"], bool) or not isinstance(m["notes"], bool):
        raise ConfigError("memory.enabled / memory.notes must be booleans")
    m["files"] = _str_list(m["files"], "memory.files")
    if any("/" in f or f.startswith(".") for f in m["files"]):
        raise ConfigError("memory.files are plain file names")
    for k in ("review_days", "batch_chars", "entry_chars", "mnemosyne_limit"):
        _posint(m[k], f"memory.{k}")
    if not isinstance(m["mnemosyne"], dict):
        raise ConfigError("memory.mnemosyne must map profile -> db path")
    if CONVERSATIONS in doc:
        cfg[CONVERSATIONS] = conversation_choice(doc[CONVERSATIONS])
    extra = _extra_stores(root, cfg["extra_stores"], names, direct=all_apps(cfg))
    scope = set(effective_profiles(names)) | {s["profile"] for s in extra}
    mn = {}
    for p, path in m["mnemosyne"].items():
        if p not in scope:
            raise ConfigError(f"mnemosyne profile {p!r} outside scan scope")
        path = Path(str(path)).expanduser()
        if _inside(path, _ruby_home(root)):
            raise ConfigError("mnemosyne path points into Ruby's own profile")
        mn[p] = path
    m["mnemosyne"] = mn
    v = m["mnemosyne_min_importance"]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
        raise ConfigError("memory.mnemosyne_min_importance must be in [0, 1]")
    cfg["stores"] = _stores(root, cfg["stores"], names) + extra
    _check_store_paths(root, cfg["stores"], mn)
    cfg["stores"] = [s for s in cfg["stores"] if cfg.get(CONVERSATIONS, {}).get("profiles", {}).get(s["profile"]) is not False]
    cfg["extra_stores"] = [s["profile"] for s in extra]
    if names:  # only present when set: without the setting the parsed config is exactly what it always was
        cfg[PROFILE_NAMES_KEY] = names
    return cfg


def load(data_dir: Path) -> dict | None:
    """``scan.json`` in the data dir; ``None`` when absent (scan not configured). Raises ConfigError.

    Planning firewall (``ruby.planning_boundary.gate_scan``): with a ``collectors.json`` policy every session store is a
    learning input. The real ``~/.hermes`` stores are ``production``; any other path takes its ``scan:<profile>``
    declaration (else unknown). Strict refuses the whole scan config; otherwise a refused store is dropped unread. A
    bound store without its policy is a ConfigError too."""
    path = data_dir / FILE_NAME
    if not path.exists():
        return None
    try:
        doc = _read_doc(path)
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"scan.json unreadable: {type(exc).__name__}") from exc
    from . import planning_boundary, planning_firewall
    try:
        return planning_boundary.gate_scan(Path(data_dir), parse_config(doc))
    except planning_firewall.FirewallError as exc:
        raise ConfigError(str(exc)) from exc


# ---------- helpers ----------

def is_ruby_ask_title(title) -> bool:
    return isinstance(title, str) and title.lstrip().lower().startswith(RUBY_ASK_TAG)


def _ruby_origin(model_config) -> bool:
    if not model_config:
        return False
    try:
        doc = json.loads(model_config)
    except (TypeError, ValueError):
        return False
    return isinstance(doc, dict) and bool(doc.get(RUBY_ORIGIN_KEY))


def is_notice(text: str) -> bool:
    """An automatic notice Hermes stored as a ``user`` row (:data:`NOTICE`, or ending with Hermes' own
    :data:`NOTICE_FOOTER`), not something the person wrote."""
    return NOTICE.match(text) is not None or text.rstrip().endswith(NOTICE_FOOTER)


def own_words(text: str) -> str:
    """A user row without what Hermes added in front of the person's words (the reply quote and the Discord routing
    note) and without a preserved task-list block. ``""`` when nothing of the person's own is left. The reply quote
    comes off first: only a pointer with nothing after it is a quote alone (own text may end in ``"]`` too). When the
    whole row is one pointer, the ``"]`` the cut fell on closes a ``[`` opened inside the quote, and what is left after
    the cut ends in ``"]`` with an odd number of ``"``, that last ``"]`` is the pointer's own close: the cut fell on a
    ``"]`` + blank line inside the quote, and the row is a quote alone. When the brackets in front of the cut balance,
    the ``"]`` it fell on is the pointer's own close (Hermes writes ``{pointer}\\n\\n{text}``) and the rest is the
    person's reply, whatever its ``"`` count -- unless that rest has more ``]`` than ``[`` (and an odd ``"`` count): its
    final ``]`` closes nothing in it, so it is the pointer's own close and the quote began inside a list (a partial
    quote of a tag list) or held a stray ``]`` (``:]``)."""
    unquoted = REPLY_QUOTE.sub("", text, count=1)
    cut = text[:len(text) - len(unquoted)]
    if QUOTE_ONLY.match(text) and (unquoted == text or ((cut.count("[") > cut.count("]")
                                                         or unquoted.count("]") > unquoted.count("["))
                                                        and unquoted.count('"') % 2 == 1)):
        return ""
    text = TRIGGER_NOTE.sub("", unquoted, count=1)
    return TASK_LIST_BLOCK.sub("", text).strip()


def _cut_after(text: str, marker: str, stop: str, at: int) -> str:
    return text[at + len(marker):].split(stop, 1)[0].strip() if at >= 0 else ""


def skill_request(text: str) -> str | None:
    """The person's own request in a skill turn Hermes built, the way Hermes itself recovers it
    (``session_rules/turns.extract_user_instruction_from_skill_message``): ``None`` when ``text`` is not a skill turn,
    ``""`` when it carries no request of the person's (a bare ``/skill``, an auto-load with nothing typed)."""
    if SKILL_AUTO_LOAD.match(text):
        end = text.rfind(SKILL_DIR_NOTE_END)
        if end < 0:
            return ""
        tail = text[end + len(SKILL_DIR_NOTE_END):].lstrip()
        while (block := next((e for s, e in SKILL_TRAILING_BLOCKS if tail.startswith(s)), None)) is not None:
            cut = tail.find(block)
            tail = tail[cut + len(block):].lstrip() if cut >= 0 else ""
        return tail.strip()
    if not text.startswith(SKILL_INVOCATION):
        return None
    if SKILL_BUNDLE in text.split("\n", 1)[0]:   # header line only (skills_loaded_by_scaffold); the request comes
        # before the loaded skills: the FIRST marker is the person's
        return _cut_after(text, SKILL_BUNDLE_INSTRUCTION, SKILL_BUNDLE_FIRST_BLOCK, text.find(SKILL_BUNDLE_INSTRUCTION))
    if SKILL_SINGLE in text:   # the request follows the skill body (which may quote the marker): the LAST one
        return _cut_after(text, SKILL_INSTRUCTION, SKILL_RUNTIME_NOTE, text.rfind(SKILL_INSTRUCTION))
    return ""


def skill_turn_request(text: str) -> str | None:
    """:func:`skill_request` for a user row that may carry Hermes' attachment notes in front of the skill turn (a file
    sent with ``/skill``: the notes are prepended after the skill rewrite, :data:`ATTACHMENT_NOTE`). ``None`` when the
    row is no skill turn; ``""`` when it carries no request of the person's; otherwise the notes (kept, as on any row
    with a file) followed by the request, never the skill body."""
    rest = text
    while (m := ATTACHMENT_NOTE.match(rest)) is not None:
        rest = rest[m.end():]
    request = skill_request(rest)
    if not request:
        return request
    return text[:len(text) - len(rest)] + request


def speaker_unclear(text: str) -> bool:
    """A user row of a group chat that is not clearly the owner's: channel history in it, or a ``[Name]`` label at
    the start of any paragraph once Hermes' attachment notes in front are set aside (Hermes puts the label right
    before the sender's text and every note before it with a blank line, :data:`ATTACHMENT_NOTE`). Hermes' default
    per-person group sessions carry no label, but the store does not say which kind a session is, so a bracket tag
    of the owner's own at the start of a paragraph is left out too."""
    if CHANNEL_HISTORY.search(text):
        return True
    while (m := ATTACHMENT_NOTE.match(text)) is not None:
        text = text[m.end():]
    return any(SPEAKER_LABEL.match(part) for part in text.split("\n\n"))


def sanitize(text: str) -> str:
    text = ATTACHED_CONTEXT.sub("", MEMORY_CONTEXT.sub("", text))
    for pattern in INJECTION_PATTERNS:
        text = pattern.sub("[redacted directive]", text)
    text = INVISIBLE.sub("", text)
    return text.replace("```", "'''").strip()


def is_wal_store(path) -> bool:
    """WAL header (write/read version 2) or a ``-wal``/``-shm`` beside the file: SQLite would map or create its SHM.
    Classification only (reads the 100-byte header); the observer is the read boundary."""
    if os.path.lexists(f"{path}-wal") or os.path.lexists(f"{path}-shm"):
        return True
    try:
        with open(path, "rb") as f:
            header = f.read(100)
    except OSError:
        return False
    return header[:16] == b"SQLite format 3\0" and header[18:20] == b"\x02\x02"


class _Rows:
    """A fully fetched result (cursor surface the store readers use)."""

    def __init__(self, rows: list, description):
        self._rows = iter(rows)
        self.description = description
        self.rowcount = -1

    def fetchone(self):
        return next(self._rows, None)

    def fetchmany(self, size: int = 1) -> list:
        return list(itertools.islice(self._rows, size))

    def fetchall(self) -> list:
        return list(self._rows)

    def __iter__(self):
        return self._rows


class ObservedConnection:
    """A source store read only through :class:`ruby.sqlite_observer.ReadOnlyConnection`, never opened in-process.

    One write-denied worker per statement: each statement sees the latest committed state (as the in-process
    autocommit reader did, so before/after comparisons still see concurrent changes) and the observer's lifetime and
    limits bound one statement, not the caller's whole run. Opening probes the store, so a refusal surfaces at open.
    Every refusal, limit or read error is a ``sqlite3.Error``; callers report unavailable, never empty data.
    ``long_read``: each statement gets the observer's larger first-read bounds.
    """

    def __init__(self, path, long_read: bool = False):
        self._path = Path(path)
        self._long = long_read
        self._closed = False
        self.row_factory = None
        self.execute("SELECT 1 FROM sqlite_master LIMIT 1")

    def execute(self, sql: str, parameters=()) -> _Rows:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        conn = ReadOnlyConnection(self._path, long_read=self._long)
        try:
            conn.row_factory = self.row_factory
            cur = conn.execute(sql, parameters)
            return _Rows(cur.fetchall(), cur.description)
        finally:
            conn.close()

    def close(self) -> None:
        self._closed = True


def connect_ro(path: Path, busy_timeout_ms: int = 2000, long_read: bool = False):
    """Read-only connection to a source store: :class:`ObservedConnection` for a WAL store, else in-process ``mode=ro``.
    ``long_read`` (a first read of the store) applies to the observer only."""
    if is_wal_store(path):
        conn = ObservedConnection(path, long_read)
        conn.row_factory = sqlite3.Row
        return conn
    uri = f"file:{quote(str(path), safe='/')}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=busy_timeout_ms / 1000)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
    conn.execute("PRAGMA query_only = ON")
    return conn


class Budget:
    """Shared per-scan character budget across stores."""

    def __init__(self, total: int):
        self.remaining = total

    def fits(self, n: int) -> bool:
        return n <= self.remaining

    def take(self, n: int) -> None:
        self.remaining -= n


def _empty(store: dict, error: str | None = None) -> dict:
    return {"profile": store["profile"], "lane": store["lane"], "local_only": store["local_only"], "messages": [],
            "high_water": None, "error": error,
            "counts": {"eligible": 0, "included": 0, "chars": 0, "session_capped": 0, "deferred": 0,
                       "ruby_ask_excluded": 0, "ruby_ask_sessions": 0, "empty_after_sanitize": 0,
                       "cron_prompt_skipped": 0, **dict.fromkeys(SKIP_COUNTS, 0)}}


# ---------- read ----------

def _rows(conn, store: dict, watermark: int | None, now: datetime, cfg: dict) -> list[sqlite3.Row]:
    since = (now - timedelta(days=cfg["lookback_days"])).timestamp()
    young = (now - timedelta(minutes=cfg["min_age_minutes"])).timestamp()
    after = int(watermark) if watermark is not None else 0
    # Only rows above the watermark matter to either check. Hermes has no index on the time alone, and a pass over a large
    # store does not fit in the observer's five seconds.
    cutoff = conn.execute("SELECT min(id) FROM messages WHERE id > ? AND timestamp > ?", (after, young)).fetchone()[0]
    where = ["m.id > ?", "m.timestamp >= ?", unrestricted_sessions(conn, after)]
    params: list = [after, since]
    if cutoff is not None:
        where.append("m.id < ?")
        params.append(cutoff)
    sources = store_sources(store, cfg)
    if not all_apps(cfg):
        where.append(f"s.source IN ({','.join('?' * len(sources))})")
        params += sources
    if not all_apps(cfg) and cfg["telegram_dm_only"]:
        where.append("(s.source != 'telegram' OR lower(COALESCE(s.chat_type, '')) = 'dm')")
    if not all_apps(cfg) and cfg["discord_dm_only"]:
        where.append("(s.source != 'discord' OR lower(COALESCE(s.chat_type, '')) = 'dm')")
    # cron sessions carry created_source=cron: lifted only where the store's own allowlist admits cron
    excluded = [x for x in cfg["excluded_created_sources"] if not (x == "cron" and "cron" in sources)]
    if excluded and not all_apps(cfg):
        where.append(f"(s.created_source IS NULL OR s.created_source NOT IN ({','.join('?' * len(excluded))}))")
        params += excluded
    where.append("(s.profile_name IS NULL OR s.profile_name = ?)")
    params.append(store["profile"])
    where.append("COALESCE(s.profile_name, '') != ?")
    params.append(RUBY_PROFILE)
    if not all_apps(cfg):
        where.append("COALESCE(CASE WHEN json_valid(s.model_config) THEN "
                     "json_extract(s.model_config, '$._delegate_from') END, '') = ''")
    where += ["(m.display_kind IS NULL OR m.display_kind = 'steer')",
              "(COALESCE(m.active, 0) = 1 OR COALESCE(m.compacted, 0) = 1)",
              "COALESCE(m._compressed_summary, 0) = 0",
              "m.role IN ('user', 'assistant')",
              "m.content IS NOT NULL AND length(trim(CAST(m.content AS TEXT))) > 0"]
    # A repeated copy compression left behind: an older visible row of the same session with the same role, timestamp
    # and text (outer whitespace aside: older Hermes stripped the copy). Flagged, not filtered, so it is counted and
    # still moves the high-water mark; the older row is below it or earlier in this read, so it is read once.
    space = "char(32, 9, 10, 13)"
    repeated = ("EXISTS (SELECT 1 FROM messages d WHERE d.session_id = m.session_id AND d.timestamp = m.timestamp "
                "AND d.role = m.role AND d.id < m.id AND (d.display_kind IS NULL OR d.display_kind = 'steer') "
                "AND (COALESCE(d.active, 0) = 1 OR COALESCE(d.compacted, 0) = 1) "
                "AND COALESCE(d._compressed_summary, 0) = 0 "
                f"AND trim(CAST(d.content AS TEXT), {space}) = trim(CAST(m.content AS TEXT), {space}))")
    # Direct mode: the user row a group row answers to (itself for a user row; for an assistant row the last user row
    # before it in its session, of any kind, so a reply to a notice or to someone else is never the user's).
    anchor = ""
    if all_apps(cfg):
        kinds = ",".join(f"'{k}'" for k in GROUP_KINDS)
        anchor = (f", CASE WHEN lower(trim(COALESCE(s.chat_type, ''))) IN ({kinds}) THEN (SELECT max(p.id) FROM "
                  "messages p WHERE p.session_id = m.session_id AND p.id <= m.id AND p.role = 'user') END AS anchor")
    sql = ("SELECT m.id, m.session_id, m.role, CAST(m.content AS TEXT) AS content, m.timestamp, s.source, s.title, "
           f"s.model_config, s.chat_type, s.created_source, {repeated} AS repeated{anchor} FROM messages m JOIN sessions s ON s.id = m.session_id "
           "WHERE " + " AND ".join(where) + " ORDER BY m.id ASC LIMIT ?")
    params.append(cfg["caps"]["max_messages_per_store"] + 1)
    return conn.execute(sql, params).fetchall()


def store_sources(store: dict, cfg: dict) -> list[str]:
    """An extra store's own allowlist; built-in stores use the global ``sources`` (which never contains cron)."""
    if store.get("sources"):
        return list(store["sources"])
    return [x for x in cfg["sources"] if x != "cron"]


def unrestricted_sessions(conn, after: int = 0) -> str:
    """SQL predicate on messages AS m. Exclude whole sessions, even if a tool row
    is compacted, outside the time window, or only its paraphrase remains active. ``after``: judge only the sessions
    with a message above this id (each still by all its rows)."""
    columns = _columns(conn, 'messages')
    tests = []
    if 'display_metadata' in columns:
        tests.append("CASE WHEN display_metadata IS NULL THEN 0 WHEN NOT json_valid(display_metadata) THEN 1 "
                     "WHEN json_type(display_metadata) != 'object' THEN 1 ELSE EXISTS "
                     "(SELECT 1 FROM json_each(display_metadata) WHERE key = 'data_use') END")
    if 'data_use' in columns:
        tests.append('data_use IS NOT NULL')
    if not tests:
        return '1'
    fresh = f'session_id IN (SELECT session_id FROM messages WHERE id > {int(after)}) AND ' if after else ''
    return 'm.session_id NOT IN (SELECT session_id FROM messages WHERE ' + fresh + '(' + ' OR '.join(tests) + '))'


def _columns(conn, table: str) -> set[str]:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}


# Read errors besides missing, schema_mismatch and db_error (explained in docs/LINUX.md and SQLITE-OBSERVER.md).
WAL_IDLE = "wal_idle"          # WAL store that nothing has open: no -shm and no WAL content beside it
READ_TIMEOUT = "read_timeout"  # the observer's read ran past its time or work bounds


def _idle_wal(path: Path) -> bool:
    """WAL header with no ``-shm`` and an absent or empty ``-wal``: its writer is not running, and SQLite would have to
    create the SHM to read it, which the observer refuses. Classification only (lstat and the 100-byte header)."""
    if os.path.lexists(f"{path}-shm"):
        return False
    try:
        if os.lstat(f"{path}-wal").st_size:
            return False
    except FileNotFoundError:
        pass
    except OSError:
        return False
    try:
        with open(path, "rb") as f:
            header = f.read(100)
    except OSError:
        return False
    return header[:16] == b"SQLite format 3\0" and header[18:20] == b"\x02\x02"


def _read_error(exc: sqlite3.Error) -> str:
    return READ_TIMEOUT if exc.args == ("observer_timeout",) else "db_error"


def _chunks(values: list, size: int = 500):
    for i in range(0, len(values), size):
        yield values[i:i + size]


def _group_owner(conn, store: dict, cfg: dict, app: str) -> str:
    """The user's id in ``app`` for this profile: the one ``user_id`` its readable direct chats show, else a reason.
    Automated and delegated sessions never name the user. Several ids: no group of that app can be matched."""
    automated = sorted(AUTOMATED_SOURCES | set(EXCLUDED_CREATED_SOURCES) | set(cfg["excluded_created_sources"]))
    ids = conn.execute(
        "SELECT DISTINCT user_id FROM sessions WHERE source = ? AND lower(trim(COALESCE(chat_type, ''))) = 'dm' "
        "AND user_id IS NOT NULL AND trim(user_id) != '' AND (profile_name IS NULL OR profile_name = ?) "
        f"AND (created_source IS NULL OR created_source NOT IN ({','.join('?' * len(automated))})) "
        "AND COALESCE(CASE WHEN json_valid(model_config) THEN json_extract(model_config, '$._delegate_from') END, '') = '' "
        "LIMIT 2", [app, store["profile"], *automated]).fetchall()
    if not ids:
        return "group_no_direct_chat"
    return ("ok", str(ids[0][0])) if len(ids) == 1 else "group_several_people"


def _group_senders(conn, store: dict, rows: list, cfg: dict) -> dict:
    """Verdict per anchor row id (``anchor``, see :func:`_rows`): ``("ok", text)`` when exactly one ``messaging:``
    admission record matches the row (its ``request_id`` is the row's ``platform_message_id``, the row's session is
    its target or in its ``lineage_json``) and that record's sender is the same app and chat, not a bot, and the user
    (:func:`_group_owner`); otherwise a reason. ``text`` is the record's own text (``gateway/session_envelope.py``
    ``_snapshot_native``), which has none of what Hermes adds to the row. A store without the records, or records of
    a shape Ruby does not know, give ``group_records_unknown``. Read only; nothing of a record is kept."""
    anchors = sorted({int(r["anchor"]) for r in rows if r["anchor"] is not None
                      and str(r["chat_type"] or "").strip().lower() in GROUP_KINDS})
    if not anchors:
        return {}
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    if ("session_admissions" not in tables or not ADMISSION_COLS <= _columns(conn, "session_admissions")
            or "platform_message_id" not in _columns(conn, "messages")
            or not {"chat_id", "user_id"} <= _columns(conn, "sessions")):
        return dict.fromkeys(anchors, "group_records_unknown")
    try:
        found = []
        for part in _chunks(anchors):
            found += conn.execute(
                "SELECT m.id, m.session_id, CAST(m.platform_message_id AS TEXT) AS pmid, s.source, s.chat_id "
                f"FROM messages m JOIN sessions s ON s.id = m.session_id WHERE m.id IN ({','.join('?' * len(part))})",
                part).fetchall()
        pmids = sorted({r["pmid"] for r in found if r["pmid"]})
        records: dict[str, list] = {}
        for part in _chunks(pmids):
            for r in conn.execute(
                    "SELECT request_id, principal_id, target_session_id, CASE WHEN json_valid(lineage_json) THEN "
                    "lineage_json END AS lineage, CASE WHEN json_valid(payload_json) THEN json_type(payload_json, "
                    "'$.text') END AS text_type, CASE WHEN json_valid(payload_json) THEN json_extract(payload_json, "
                    "'$.text') END AS text, CASE WHEN json_valid(payload_json) AND json_type(payload_json, "
                    "'$.native_text_v1.source') = 'object' THEN json_extract(payload_json, '$.native_text_v1.source') "
                    "END AS sender FROM session_admissions WHERE principal_id >= ? AND principal_id < ? "
                    f"AND request_id IN ({','.join('?' * len(part))})",
                    [MESSAGING_PRINCIPAL, MESSAGING_PRINCIPAL[:-1] + ";", *part]).fetchall():
                records.setdefault(str(r["request_id"]), []).append(r)
        owners = {app: _group_owner(conn, store, cfg, app) for app in sorted({str(r["source"]) for r in found})}
    except (sqlite3.Error, ValueError):
        return dict.fromkeys(anchors, "group_records_unknown")
    out = dict.fromkeys(anchors, "group_not_confirmed")
    for row in found:
        owner = owners[str(row["source"])]
        if not isinstance(owner, tuple):
            out[row["id"]] = owner
            continue
        sid = str(row["session_id"])
        matches = []
        for r in records.get(row["pmid"], []) if row["pmid"] else []:
            try:
                lineage = json.loads(r["lineage"]) if r["lineage"] is not None else None
            except ValueError:
                lineage = None
            if not isinstance(lineage, list):
                out[row["id"]] = "group_records_unknown"
                break
            if sid == str(r["target_session_id"]) or sid in lineage:
                matches.append(r)
        else:
            out[row["id"]] = _sender_verdict(matches, row, owner[1])
    return out


def _sender_verdict(matches: list, row, owner: str):
    if len(matches) != 1:
        return "group_not_confirmed"
    r = matches[0]
    try:
        sender = json.loads(r["sender"]) if r["sender"] is not None else None
        principal = json.loads(str(r["principal_id"])[len(MESSAGING_PRINCIPAL):])
    except ValueError:
        return "group_records_unknown"
    if (r["text_type"] != "text" or not isinstance(sender, dict) or type(sender.get("is_bot")) is not bool
            or not all(isinstance(sender.get(k), str) for k in ("platform", "chat_id", "user_id"))
            or not isinstance(principal, list) or len(principal) != 5):
        return "group_records_unknown"
    if (row["chat_id"] is not None and sender["platform"] == principal[1] == str(row["source"])
            and sender["chat_id"] == principal[2] == str(row["chat_id"]) and sender["is_bot"] is False
            and sender["user_id"] == principal[4] == owner):
        return ("ok", r["text"])
    return "group_not_confirmed"


def read_store(store: dict, watermark: int | None, now: datetime, cfg: dict, budget: Budget | None = None) -> dict:
    """Eligible excerpt of one store above ``watermark``. Never raises; errors are codes in ``error``. Without a
    watermark the read looks at every row once, so it gets the observer's first-read bounds."""
    if cfg.get(CONVERSATIONS, {}).get("profiles", {}).get(store["profile"]) is False:
        return _empty(store, "profile_off")
    path = Path(store["path"])
    if not path.is_file():
        return _empty(store, "missing")
    if _idle_wal(path):
        return _empty(store, WAL_IDLE)
    try:
        conn = connect_ro(path, cfg["busy_timeout_ms"], long_read=watermark is None)
    except sqlite3.Error as exc:
        return _empty(store, _read_error(exc))
    try:
        if not (REQUIRED_SESSION_COLS <= _columns(conn, "sessions")
                and REQUIRED_MESSAGE_COLS <= _columns(conn, "messages")):
            return _empty(store, "schema_mismatch")
        rows = _rows(conn, store, watermark, now, cfg)
        senders = _group_senders(conn, store, rows, cfg) if all_apps(cfg) else {}
    except sqlite3.Error as exc:
        return _empty(store, _read_error(exc))
    finally:
        conn.close()
    return _select(store, rows, cfg, budget, senders)


def _select(store: dict, rows: list, cfg: dict, budget: Budget | None, senders: dict | None = None) -> dict:
    out = _empty(store)
    counts = out["counts"]
    counts.update(dict.fromkeys(SKIP_COUNTS, 0))
    caps = cfg["caps"]
    limit = caps["max_messages_per_store"]
    counts["eligible"] = min(len(rows), limit)
    if len(rows) > limit:
        counts["deferred"] += len(rows) - limit
        rows = rows[:limit]
    role_cap = {"user": min(caps["user_chars"], caps["batch_chars"]),
                "assistant": min(caps["assistant_chars"], caps["batch_chars"])}
    cron_cap = min(caps["cron_assistant_chars"], caps["batch_chars"])
    asking: dict[str, bool] = {}
    ask_sessions: set[str] = set()
    session_chars: dict[str, int] = {}
    store_chars = 0
    high_water = None
    skipped_sessions: dict[str, set] = {}
    apps: set[str] = set()
    for i, row in enumerate(rows):
        sid = str(row["session_id"])
        if isinstance(row["source"], str) and APP_RE.fullmatch(row["source"]):
            apps.add(row["source"])
        reason = conversation_skip(row, store, cfg) if all_apps(cfg) else (
            "app_off" if cfg.get(CONVERSATIONS, {}).get("apps", {}).get(row["source"]) is False else None)
        own = None  # a group row's confirmed sender verdict (direct mode only)
        if not reason and all_apps(cfg) and str(row["chat_type"] or "").strip().lower() in GROUP_KINDS \
                and not (row["source"] == "cron" and store.get("extra")):
            own = (senders or {}).get(row["anchor"], "group_not_confirmed") if row["anchor"] is not None \
                else "group_not_confirmed"
            reason = None if isinstance(own, tuple) else own
        if reason:
            skipped_sessions.setdefault(reason, set()).add(sid)
            high_water = row["id"]
            continue
        # A confirmed group user row: the sender's own text from the admission record, never the row's additions.
        text = own[1] if own is not None and row["role"] == "user" else (row["content"] or "")
        if is_ruby_ask_title(row["title"]) or _ruby_origin(row["model_config"]) or sid.startswith(RUBY_SESSION_PREFIX):
            ask_sessions.add(sid)
            high_water = row["id"]
            continue
        if row["role"] == "user":
            asking[sid] = text.lstrip().lower().startswith(RUBY_ASK_TAG)
        if asking.get(sid):
            counts["ruby_ask_excluded"] += 1
            high_water = row["id"]
            continue
        cron = row["source"] == "cron"
        if cron and row["role"] == "user":  # the scheduled job prompt, not the person: never model input
            counts["cron_prompt_skipped"] += 1
            high_water = row["id"]
            continue
        if row["repeated"]:  # a copy compression left behind: its older row stands for it
            counts["repeated"] += 1
            high_water = row["id"]
            continue
        if own is not None and row["role"] == "user" and not text.strip():  # a voice note or file: no typed text
            counts["empty_after_sanitize"] += 1
            high_water = row["id"]
            continue
        if row["role"] == "user":  # only the person's own words (issue #32)
            if is_notice(text):
                counts["notice_skipped"] += 1
                high_water = row["id"]
                continue
            text = own_words(text)
            if not text:
                counts["quote_only"] += 1
                high_water = row["id"]
                continue
            group = str(row["chat_type"] or "").strip().lower() not in DM_CHAT_TYPES
            # A skill turn: only the person's request, never the skill body. A speaker label in front of it makes it
            # no skill turn here, and the label rule below leaves it out.
            request = skill_turn_request(text)
            if request is not None:
                if not request:
                    counts["notice_skipped"] += 1
                    high_water = row["id"]
                    continue
                text = request
            if group and own is None and speaker_unclear(text):
                counts["speaker_unclear"] += 1
                high_water = row["id"]
                continue
        clean = sanitize(text)[:cron_cap if cron else role_cap[row["role"]]]
        if not clean:
            counts["empty_after_sanitize"] += 1
            high_water = row["id"]
            continue
        n = len(clean)
        if session_chars.get(sid, 0) + n > caps["session_chars"]:
            counts["session_capped"] += 1
            high_water = row["id"]
            continue
        if store_chars + n > caps["store_chars"] or (budget is not None and not budget.fits(n)):
            counts["deferred"] += len(rows) - i
            break
        session_chars[sid] = session_chars.get(sid, 0) + n
        store_chars += n
        if budget is not None:
            budget.take(n)
        out["messages"].append({
            "msg_id": int(row["id"]), "message_ref": f"{store['profile']}:{row['id']}",
            "session_ref": f"{store['profile']}:{sid}", "role": row["role"], "text": clean,
            "time": _local_time(row["timestamp"]), "source": row["source"], "profile": store["profile"],
            "lane": store["lane"], "local_only": store["local_only"]})
        high_water = row["id"]
    counts["included"] = len(out["messages"])
    counts["chars"] = store_chars
    counts["ruby_ask_sessions"] = len(ask_sessions)
    out["high_water"] = int(high_water) if high_water is not None else None
    if CONVERSATIONS in cfg:
        out["conversation_skips"] = {k: len(v) for k, v in skipped_sessions.items()}
        counts["conversation_skips"] = out["conversation_skips"]
        counts["conversation_apps"] = sorted(apps)
    return out


def _local_time(ts) -> str:
    try:
        return to_local(datetime.fromtimestamp(float(ts)).astimezone()).isoformat(timespec="minutes")
    except (TypeError, ValueError, OSError):
        return "unknown"


def batches(excerpt: dict, batch_chars: int) -> list[dict]:
    """Split an excerpt into contiguous message-id ranges of at most ``batch_chars``. The last batch's
    ``high_water`` is the excerpt's (it also covers trailing skipped rows)."""
    out: list[dict] = []
    cur: list[dict] = []
    size = 0
    for m in excerpt["messages"]:
        n = len(m["text"])
        if cur and size + n > batch_chars:
            out.append({"messages": cur, "high_water": cur[-1]["msg_id"]})
            cur, size = [], 0
        cur.append(m)
        size += n
    if cur:
        out.append({"messages": cur, "high_water": cur[-1]["msg_id"]})
    if out and excerpt["high_water"] is not None:
        out[-1]["high_water"] = max(out[-1]["high_water"], excerpt["high_water"])
    return out
