"""Read-only session-store scanner (spec §4 session-scan rule, §7b self-ingestion rule).

Reads the Hermes session stores of the four source profiles (``default``, ``business``, ``work``, ``work-email``)
strictly read-only (``immutable`` is never set, so live WAL writers are respected). A WAL store (WAL header, or a
``-wal``/``-shm`` beside it) is never opened in-process: in-process ``mode=ro`` still maps and writes its ``-shm``
(and creates one when missing), so it is read only through the approved observer (:mod:`ruby.sqlite_observer`,
``SQLITE-OBSERVER.md``) with one confined worker per statement (:class:`ObservedConnection`). A WAL without its SHM,
an unsupported platform or a denied sandbox is a refusal (``sqlite3.OperationalError``), never stale or DB-only
rows. A rollback-journal store is opened in-process with ``mode=ro``, ``query_only`` and a short busy timeout.
Nothing here calls a model or writes anywhere; :mod:`ruby.extract` owns the model call and the watermark commit.

Selection (derived from the proactive-lab scanner, configurable in ``scan.json``):
- user-facing sources only (default ``local, tui, gui, desktop, telegram, api_server``); Telegram DMs only;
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
"""
from __future__ import annotations

import copy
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
EXTRA_LANES = ("personal", "business")  # never work for an added store
PROFILE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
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
            "sources": DEFAULT_SOURCES, "telegram_dm_only": True, "excluded_created_sources": EXCLUDED_CREATED_SOURCES,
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


def _stores(root: Path, given) -> list[dict]:
    if not isinstance(given, list):
        raise ConfigError("stores must be a list")
    by_profile: dict[str, dict] = {}
    for e in given:
        if not isinstance(e, dict) or not isinstance(e.get("profile"), str):
            raise ConfigError("each store needs a profile")
        p = e["profile"]
        if p == RUBY_PROFILE:
            raise ConfigError("Ruby never scans its own profile")
        if p not in PROFILES:
            raise ConfigError(f"profile {p!r} is outside the approved scan scope {PROFILES}")
        unknown = set(e) - {"profile", "path", "lane", "local_only", "memories_dir", "enabled"}
        if unknown:
            raise ConfigError(f"unknown store keys: {sorted(unknown)}")
        by_profile[p] = e
    out = []
    ruby_home = _ruby_home(root)
    for p in PROFILES:
        e = by_profile.get(p, {})
        if e.get("enabled", True) is False:
            continue
        db, mem = _default_paths(root, p)
        path = Path(e["path"]).expanduser() if e.get("path") else db
        mdir = Path(e["memories_dir"]).expanduser() if e.get("memories_dir") else mem
        for x in (path, mdir):
            if _inside(x, ruby_home):
                raise ConfigError("a scan path points into Ruby's own profile")
        lane = e.get("lane", DEFAULT_LANES[p])
        if lane not in LANES:
            raise ConfigError(f"unknown lane {lane!r}")
        if p in FIXED_LANES and lane != FIXED_LANES[p]:
            raise ConfigError(f"profile {p!r} lane is fixed to {FIXED_LANES[p]!r}")
        local_only = lane == "work" or bool(e.get("local_only", False))
        out.append({"profile": p, "path": path, "memories_dir": mdir, "lane": lane, "local_only": local_only,
                    "sources": None, "extra": False})
    return out


def _extra_stores(root: Path, given) -> list[dict]:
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
        if p in PROFILES:
            raise ConfigError(f"profile {p!r} is a built-in store; configure it under stores")
        if p in seen:
            raise ConfigError(f"extra store {p!r} declared twice")
        seen.add(p)
        if not (root / "profiles" / p).is_dir():
            raise ConfigError(f"extra store profile {p!r} does not exist")
        lane = e.get("lane")
        if lane not in EXTRA_LANES:
            raise ConfigError(f"extra store lane must be one of {EXTRA_LANES}: {lane!r}")
        sources = e.get("sources")
        if not isinstance(sources, list) or not sources or not all(isinstance(x, str) for x in sources):
            raise ConfigError("extra store sources must be a non-empty list")
        bad = [x for x in sources if x not in KNOWN_SOURCES]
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


def parse_config(doc) -> dict:
    if not isinstance(doc, dict):
        raise ConfigError("scan config must be an object")
    if doc.get("schema", SCHEMA) != SCHEMA:
        raise ConfigError(f"schema must be {SCHEMA}")
    unknown = set(doc) - set(DEFAULTS) - {"schema", "_comment"}
    if unknown:
        raise ConfigError(f"unknown scan config keys: {sorted(unknown)}")
    cfg = copy.deepcopy(DEFAULTS)
    for k, v in doc.items():
        if k in ("caps", "memory"):
            if not isinstance(v, dict):
                raise ConfigError(f"{k} must be an object")
            extra = set(v) - set(DEFAULTS[k])
            if extra:
                raise ConfigError(f"unknown {k} keys: {sorted(extra)}")
            cfg[k].update(v)
        elif k not in ("schema", "_comment"):
            cfg[k] = v
    cfg["schema"] = SCHEMA
    if not isinstance(cfg["enabled"], bool) or not isinstance(cfg["telegram_dm_only"], bool):
        raise ConfigError("enabled / telegram_dm_only must be booleans")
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
    extra = _extra_stores(root, cfg["extra_stores"])
    scope = set(PROFILES) | {s["profile"] for s in extra}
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
    cfg["stores"] = _stores(root, cfg["stores"]) + extra
    cfg["extra_stores"] = [s["profile"] for s in extra]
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
        doc = json.loads(path.read_text())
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
    """

    def __init__(self, path):
        self._path = Path(path)
        self._closed = False
        self.row_factory = None
        self.execute("SELECT 1 FROM sqlite_master LIMIT 1")

    def execute(self, sql: str, parameters=()) -> _Rows:
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        conn = ReadOnlyConnection(self._path)
        try:
            conn.row_factory = self.row_factory
            cur = conn.execute(sql, parameters)
            return _Rows(cur.fetchall(), cur.description)
        finally:
            conn.close()

    def close(self) -> None:
        self._closed = True


def connect_ro(path: Path, busy_timeout_ms: int = 2000):
    """Read-only connection to a source store: :class:`ObservedConnection` for a WAL store, else in-process ``mode=ro``."""
    if is_wal_store(path):
        conn = ObservedConnection(path)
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
                       "cron_prompt_skipped": 0}}


# ---------- read ----------

def _rows(conn, store: dict, watermark: int | None, now: datetime, cfg: dict) -> list[sqlite3.Row]:
    since = (now - timedelta(days=cfg["lookback_days"])).timestamp()
    young = (now - timedelta(minutes=cfg["min_age_minutes"])).timestamp()
    cutoff = conn.execute("SELECT min(id) FROM messages WHERE timestamp > ?", (young,)).fetchone()[0]
    where = ["m.id > ?", "m.timestamp >= ?", unrestricted_sessions(conn)]
    params: list = [watermark if watermark is not None else 0, since]
    if cutoff is not None:
        where.append("m.id < ?")
        params.append(cutoff)
    sources = store_sources(store, cfg)
    where.append(f"s.source IN ({','.join('?' * len(sources))})")
    params += sources
    if cfg["telegram_dm_only"]:
        where.append("(s.source != 'telegram' OR lower(COALESCE(s.chat_type, '')) = 'dm')")
    # cron sessions carry created_source=cron: lifted only where the store's own allowlist admits cron
    excluded = [x for x in cfg["excluded_created_sources"] if not (x == "cron" and "cron" in sources)]
    if excluded:
        where.append(f"(s.created_source IS NULL OR s.created_source NOT IN ({','.join('?' * len(excluded))}))")
        params += excluded
    where.append("(s.profile_name IS NULL OR s.profile_name = ?)")
    params.append(store["profile"])
    where.append("COALESCE(s.profile_name, '') != ?")
    params.append(RUBY_PROFILE)
    where.append("COALESCE(CASE WHEN json_valid(s.model_config) THEN "
                 "json_extract(s.model_config, '$._delegate_from') END, '') = ''")
    where += ["(m.display_kind IS NULL OR m.display_kind = 'steer')",
              "(COALESCE(m.active, 0) = 1 OR COALESCE(m.compacted, 0) = 1)",
              "COALESCE(m._compressed_summary, 0) = 0",
              "m.role IN ('user', 'assistant')",
              "m.content IS NOT NULL AND length(trim(CAST(m.content AS TEXT))) > 0"]
    sql = ("SELECT m.id, m.session_id, m.role, CAST(m.content AS TEXT) AS content, m.timestamp, s.source, s.title, "
           "s.model_config FROM messages m JOIN sessions s ON s.id = m.session_id WHERE " + " AND ".join(where) +
           " ORDER BY m.id ASC LIMIT ?")
    params.append(cfg["caps"]["max_messages_per_store"] + 1)
    return conn.execute(sql, params).fetchall()


def store_sources(store: dict, cfg: dict) -> list[str]:
    """An extra store's own allowlist; built-in stores use the global ``sources`` (which never contains cron)."""
    if store.get("sources"):
        return list(store["sources"])
    return [x for x in cfg["sources"] if x != "cron"]


def unrestricted_sessions(conn) -> str:
    """SQL predicate on messages AS m. Exclude whole sessions, even if a tool row
    is compacted, outside the time window, or only its paraphrase remains active."""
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
    return 'm.session_id NOT IN (SELECT session_id FROM messages WHERE ' + ' OR '.join(tests) + ')'


def _columns(conn, table: str) -> set[str]:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}


def read_store(store: dict, watermark: int | None, now: datetime, cfg: dict, budget: Budget | None = None) -> dict:
    """Eligible excerpt of one store above ``watermark``. Never raises; errors are codes in ``error``."""
    path = Path(store["path"])
    if not path.is_file():
        return _empty(store, "missing")
    try:
        conn = connect_ro(path, cfg["busy_timeout_ms"])
    except sqlite3.Error:
        return _empty(store, "db_error")
    try:
        if not (REQUIRED_SESSION_COLS <= _columns(conn, "sessions")
                and REQUIRED_MESSAGE_COLS <= _columns(conn, "messages")):
            return _empty(store, "schema_mismatch")
        rows = _rows(conn, store, watermark, now, cfg)
    except sqlite3.Error:
        return _empty(store, "db_error")
    finally:
        conn.close()
    return _select(store, rows, cfg, budget)


def _select(store: dict, rows: list, cfg: dict, budget: Budget | None) -> dict:
    out = _empty(store)
    counts = out["counts"]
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
    for i, row in enumerate(rows):
        sid = str(row["session_id"])
        text = row["content"] or ""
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
