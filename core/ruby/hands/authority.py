"""S17 authority contract shared by Ruby (issuer) and the agent-free executors (``ruby-hands``; the calendar executor
implements the same contract: docs/design/s17-authority-contract.md, fixtures ``tests/fixtures/grants``).

- **Grants** (``ruby-grants/v1``): ``<queue>/grants/<grant_id>.json``, mode 0600, exactly the keys
  ``grant_id, request_id, action_type, params_sha256, issued_at, expires_at, source{chat_id, message_id, user_id}``.
  ``params_sha256`` = SHA-256 of the UTF-8 JSON of the request ``params`` with ``sort_keys=True``,
  ``separators=(",", ":")``, ``ensure_ascii=False``, ``allow_nan=False``. A grant is valid only for the exact request
  id, action type and params, from the configured authorized chat/user, unexpired (lifetime <= 2 h), issued after the
  last STOP, and only once: consumption is an atomic ``link`` into ``grants/used/`` (a second consumer, or a replayed
  file, finds the name taken). Anything malformed, duplicated, missing, expired or reused fails closed.
- **HOLD** (``<ruby workspace>/HOLD``): any file = held, except a well-formed phone HOLD whose ``expires_at`` has passed.
  A missing / unreadable control directory = held (fail closed).
- **STOP** (``<ruby workspace>/STOP``): ``{v, stop_id, at, by, command}``; persistent epoch. Executors void pending work
  once per ``stop_id`` and refuse any request created, or grant issued, at or before ``at``. Unreadable = held.
- **Taint**: ``taint_of(evidence_sources)`` is ``none`` only when every source is on the closed internal list;
  ``mail`` / ``web`` / ``notes*`` and anything unknown or missing are ``external``.

Stdlib only; no Ruby imports (the executor runs from its own profile without Ruby's sources).
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import secrets
import stat
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from time import sleep as _sleep

CONTRACT = "ruby-grants/v1"
GRANT_KEYS = frozenset({"grant_id", "request_id", "action_type", "params_sha256", "issued_at", "expires_at",
                        "source"})
SOURCE_KEYS = frozenset({"chat_id", "message_id", "user_id"})
GRANT_ID_RE = re.compile(r"g[0-9a-f]{32}", re.ASCII)
REQUEST_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", re.ASCII)
ACTION_RE = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,3}", re.ASCII)
SHA_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)
TG_ID_RE = re.compile(r"-?[0-9]{1,20}", re.ASCII)
# iMessage provenance is pointer-only: ``imsg:`` + a SHA-256 prefix of the bound chat GUID / sender handle, and
# ``imsg:`` + the inbound message GUID. One grant source never mixes channels.
IMSG_ID_RE = re.compile(r"imsg:[A-Za-z0-9-]{8,64}", re.ASCII)
MAX_GRANT_SOURCES = 2      # configured grant sources: at most two (Telegram + iMessage pointers)
STOP_ID_RE = re.compile(r"s[0-9a-f]{16}", re.ASCII)
GRANT_TTL = timedelta(hours=2)
CLOCK_SKEW = timedelta(seconds=300)
MAX_GRANT_BYTES = 4096
MAX_GRANT_FILES = 512
HOLD, STOP = "HOLD", "STOP"
LOCAL_TZ = "America/New_York"   # legacy default of plan_grant_expiry; Ruby's issuer passes the user's validated zone

INTERNAL_SOURCES = frozenset({"todoist", "calendar", "reminders", "weather", "travel", "almanac", "dayplan",
                              "user"})
EXTERNAL_SOURCES = frozenset({"mail", "web", "notes"})
SOURCE_RE = re.compile(r"[a-z][a-z0-9_]{0,23}", re.ASCII)
MAX_EVIDENCE_SOURCES = 16  # evidence provenance tokens per request (a separate cap; never the grant-source cap)


class GrantError(RuntimeError):
    """The grants directory is unavailable or a grant cannot be written."""


# ---------- canonical JSON ----------

def canonical_json(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def params_sha256(params) -> str:
    return hashlib.sha256(canonical_json(params)).hexdigest()


def parse_ts(value) -> datetime | None:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _iso(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware datetime required")
    return value.isoformat(timespec="seconds")


# ---------- taint ----------

def clean_sources(sources) -> list[str] | None:
    """Sorted unique evidence sources, or None when the value is not a valid non-empty list."""
    if not isinstance(sources, (list, tuple)) or not sources or len(sources) > MAX_EVIDENCE_SOURCES:
        return None
    out = set()
    for s in sources:
        if not isinstance(s, str) or SOURCE_RE.fullmatch(s) is None:
            return None
        out.add(s)
    return sorted(out)


def is_external(source: str) -> bool:
    """mail / web / notes* and anything not on the closed internal list."""
    return source not in INTERNAL_SOURCES or source in EXTERNAL_SOURCES


def taint_of(sources) -> str:
    """``none`` only for a valid list of known internal sources; everything else (mail / web / notes, unknown,
    missing, malformed) is ``external`` — provenance can only be lost toward the safe side."""
    cleaned = clean_sources(sources)
    if cleaned is None:
        return "external"
    return "external" if any(is_external(s) for s in cleaned) else "none"


# ---------- issuing (Ruby side; agent-free callers only) ----------

_TZ_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_+\-]{0,30}(/[A-Za-z0-9_+\-]{1,30}){0,2}", re.ASCII)


def local_zone(name=LOCAL_TZ):
    """The validated IANA zone ``name`` (``ValueError`` for anything else; same name rule as Ruby's hours)."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    if not isinstance(name, str) or not (name == "UTC" or _TZ_NAME_RE.fullmatch(name)) or ".." in name:
        raise ValueError("invalid timezone")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError("invalid timezone") from None


def _next_local_day_start(now_utc: datetime, tz) -> datetime:
    """The first UTC instant whose wall date in ``tz`` is after the date of ``now_utc``: exact across a spring gap
    at midnight (the day starts at the jump) and a repeated midnight (its first occurrence)."""
    day = now_utc.astimezone(tz).date() + timedelta(days=1)
    hi = datetime.combine(day, time(0, 0), tzinfo=tz).astimezone(timezone.utc)   # fold=0: never before the gap
    if hi.astimezone(tz).date() < day or hi <= now_utc:
        raise ValueError("no local midnight")
    lo = now_utc
    while hi - lo > timedelta(seconds=1):
        mid = lo + (hi - lo) / 2
        if mid.astimezone(tz).date() >= day:
            hi = mid
        else:
            lo = mid
    return hi.replace(microsecond=0)        # zone transitions fall on whole seconds: this is the exact day start


def plan_grant_expiry(now: datetime, *, timezone_name: str = LOCAL_TZ) -> datetime:
    """A plan grant expires at min(now + 2 h, the next local midnight in ``timezone_name``), as a UTC instant.
    Elapsed time is real (UTC), so a DST change never stretches the 2 h; the zone is the caller's validated setting
    (default: the legacy zone). Raises ``ValueError`` for a naive ``now`` or an invalid zone."""
    tz = local_zone(timezone_name)
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("aware datetime required")
    now_utc = now.astimezone(timezone.utc)
    return min(now_utc + GRANT_TTL, _next_local_day_start(now_utc, tz))


def id_ok(value) -> bool:
    return isinstance(value, str) and (TG_ID_RE.fullmatch(value) is not None or IMSG_ID_RE.fullmatch(value) is not None)


def check_source(source) -> bool:
    if not (isinstance(source, dict) and set(source) == SOURCE_KEYS and all(id_ok(source[k]) for k in SOURCE_KEYS)):
        return False
    kinds = {source[k].startswith("imsg:") for k in SOURCE_KEYS}
    return len(kinds) == 1                      # all Telegram ids or all iMessage pointers, never mixed


def source_configs(source_cfg) -> list:
    """The executor's configured grant sources: one ``{chat_id, user_ids}`` (Telegram, as before) or a list of up to
    two (Telegram + iMessage pointers)."""
    items = source_cfg if isinstance(source_cfg, list) else [source_cfg]
    return [c for c in items[:MAX_GRANT_SOURCES] if isinstance(c, dict)]


def build_grant(*, request_id: str, action_type: str, params, source: dict, now: datetime,
                expires_at: datetime | None = None) -> dict:
    if not isinstance(request_id, str) or REQUEST_ID_RE.fullmatch(request_id) is None:
        raise ValueError("invalid request_id")
    if not isinstance(action_type, str) or ACTION_RE.fullmatch(action_type) is None:
        raise ValueError("invalid action_type")
    src = {k: str(source.get(k)) if isinstance(source, dict) and source.get(k) is not None else None
           for k in SOURCE_KEYS}
    if not check_source(src):
        raise ValueError("invalid grant source")
    expires = expires_at or (now + GRANT_TTL)
    if not timedelta(0) < expires - now <= GRANT_TTL:
        raise ValueError("grant lifetime must be within 2 h")
    return {"grant_id": "g" + secrets.token_hex(16), "request_id": request_id, "action_type": action_type,
            "params_sha256": params_sha256(params), "issued_at": _iso(now), "expires_at": _iso(expires),
            "source": src}


def _real_dir(path: Path) -> bool:
    try:
        entry = path.lstat()
        return stat.S_ISDIR(entry.st_mode) and not (
            getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        )
    except OSError:
        return False


def write_grant(root, grant: dict) -> Path:
    """Atomically publish one grant (0600) into ``<root>/grants``; never creates the directory."""
    directory = Path(root) / "grants"
    if not _real_dir(directory):
        raise GrantError("grants directory unavailable")
    if not isinstance(grant, dict) or set(grant) != GRANT_KEYS or not GRANT_ID_RE.fullmatch(str(grant["grant_id"])):
        raise GrantError("malformed grant")
    final = directory / f"{grant['grant_id']}.json"
    temp = directory / f".{grant['grant_id']}.{secrets.token_hex(6)}.tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(canonical_json(grant))
            fh.flush()
            os.fsync(fh.fileno())
        os.link(temp, final)                 # never replaces an existing grant
    except FileExistsError as exc:
        raise GrantError("grant id collision") from exc
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
    return final


# ---------- HOLD / STOP (read side, shared with every executor) ----------

# No-follow open, shared by every Hands file read. POSIX: ``os.open(path, flags | O_NOFOLLOW, mode)``, as before.
# Native Windows has no ``O_NOFOLLOW`` (``getattr(os, "O_NOFOLLOW", 0)`` is 0 there and followed links), so it opens
# with ``CreateFileW`` + ``FILE_FLAG_OPEN_REPARSE_POINT`` (the symlink, junction or other reparse point itself, never
# its target) and refuses any handle that is not a plain on-disk file. The semantics match ``ruby.win_io.open_file``;
# the code is repeated here because Hands is stdlib only and runs without Ruby's sources.
_WINDOWS = os.name == "nt"

if _WINDOWS:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)   # own instance: never alters ctypes.windll prototypes

    class _FILE_ATTRIBUTE_TAG_INFO(ctypes.Structure):
        _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]

    def _proto(name, restype, *argtypes):
        fn = getattr(_k32, name)
        fn.restype, fn.argtypes = restype, argtypes
        return fn

    _CreateFileW = _proto("CreateFileW", wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                          wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    _CloseHandle = _proto("CloseHandle", wintypes.BOOL, wintypes.HANDLE)
    _GetFileType = _proto("GetFileType", wintypes.DWORD, wintypes.HANDLE)
    _GetFileInformationByHandleEx = _proto("GetFileInformationByHandleEx", wintypes.BOOL, wintypes.HANDLE,
                                           ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    _INVALID_HANDLE = wintypes.HANDLE(-1).value

_W_ACCESS = {os.O_RDONLY: 0x80000000, os.O_WRONLY: 0x40000000, os.O_RDWR: 0x80000000 | 0x40000000}   # GENERIC_*
_W_READ_ATTRIBUTES, _W_SHARE_ALL = 0x80, 0x1 | 0x2 | 0x4    # FILE_READ_ATTRIBUTES; share read, write, delete
_W_CREATE_NEW, _W_OPEN_EXISTING, _W_OPEN_ALWAYS = 1, 3, 4
_W_NORMAL, _W_DIRECTORY, _W_REPARSE_POINT = 0x80, 0x10, 0x400
_W_OPEN_REPARSE_POINT, _W_FILE_TYPE_DISK, _W_ATTRIBUTE_TAG_INFO = 0x00200000, 1, 9
_W_ABSENT_OR_EXISTS = frozenset({2, 3, 80, 183})          # FILE/PATH_NOT_FOUND, FILE_EXISTS, ALREADY_EXISTS
_W_REPLACE_BUSY = frozenset({5, 32, 33})                  # ACCESS_DENIED, SHARING_ / LOCK_VIOLATION
_W_REPLACE_RETRY_DELAYS = (0.01, 0.02, 0.05, 0.1, 0.15, 0.25, 0.25)   # as ruby.win_io: 0.83 s of waiting at most


def _unsafe_path(path) -> OSError:
    return OSError(errno.ELOOP, "unsafe path", os.fspath(path))


def _win_error(code: int, path) -> OSError:
    # winerror maps to errno and the matching subclass (FileNotFoundError, FileExistsError, PermissionError, ...).
    return OSError(None, ctypes.FormatError(code).strip(), os.fspath(path), code)


def _win_open_nofollow(path, flags: int) -> int:
    known = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_BINARY | os.O_NOINHERIT
    access = _W_ACCESS.get(flags & (os.O_WRONLY | os.O_RDWR))
    if access is None or flags & ~known or (flags & os.O_EXCL and not flags & os.O_CREAT):
        raise ValueError("unsupported open flags")
    if flags & os.O_CREAT:
        disposition = _W_CREATE_NEW if flags & os.O_EXCL else _W_OPEN_ALWAYS
    else:
        disposition = _W_OPEN_EXISTING
    handle = _CreateFileW(os.fspath(path), _W_READ_ATTRIBUTES | access, _W_SHARE_ALL, None, disposition,
                          _W_NORMAL | _W_OPEN_REPARSE_POINT, None)
    if handle is None or handle == _INVALID_HANDLE:
        code = ctypes.get_last_error()
        if code not in _W_ABSENT_OR_EXISTS:
            # A directory, or a junction to one, refuses a non-backup-semantics open (ACCESS_DENIED): name it.
            try:
                st = os.lstat(path)
            except OSError:
                st = None
            if st is not None and (stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode)
                                   or st.st_file_attributes & _W_REPARSE_POINT):
                raise _unsafe_path(path) from None
        raise _win_error(code, path)
    try:
        info = _FILE_ATTRIBUTE_TAG_INFO()
        if not _GetFileInformationByHandleEx(handle, _W_ATTRIBUTE_TAG_INFO, ctypes.byref(info),
                                             ctypes.sizeof(info)):
            raise _win_error(ctypes.get_last_error(), path)
        if (_GetFileType(handle) != _W_FILE_TYPE_DISK
                or info.FileAttributes & (_W_REPARSE_POINT | _W_DIRECTORY)):
            raise _unsafe_path(path)
        return msvcrt.open_osfhandle(handle, os.O_BINARY)   # binary CRT descriptor; access comes from the handle
    except BaseException:
        _CloseHandle(handle)
        raise


def open_nofollow(path, flags: int, mode: int = 0o600) -> int:
    """Open a regular file without following a link -> fd. POSIX: ``os.open(path, flags | O_NOFOLLOW, mode)``.
    Windows: any reparse point (symlink, junction, ...), directory or device raises ``OSError(ELOOP)``, never opens
    its target or creates through it; supports ``O_RDONLY | O_WRONLY | O_RDWR``, ``O_CREAT``, ``O_EXCL`` (anything
    else is a ``ValueError``); ``mode`` bits do not apply (ACLs inherit)."""
    if not _WINDOWS:
        return os.open(path, flags | os.O_NOFOLLOW, mode)
    return _win_open_nofollow(path, flags)


def replace(src, dst) -> None:
    """``os.replace``, retried on Windows for a bounded time while another process holds either file open; then the
    last error is raised and both files are as they were. POSIX errors carry no ``winerror`` and are raised at once.
    ``ruby.win_io.replace`` for code that runs without Ruby's sources."""
    for delay in (*_W_REPLACE_RETRY_DELAYS, None):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            if delay is None or getattr(exc, "winerror", None) not in _W_REPLACE_BUSY:
                raise
        _sleep(delay)


def _read_small(path: Path, limit=4096) -> str | None:
    try:
        fd = open_nofollow(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = os.read(fd, limit + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(data) > limit:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def read_json(path: Path):
    text = _read_small(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def outer_hold_expired(doc, now: datetime) -> bool:
    """Only the outer marker's clock, for restoration and pause continuity. NOT permission to run."""
    if (not isinstance(doc, dict) or type(doc.get("v")) is not int or doc["v"] != 1
            or doc.get("by") not in ("phone", "ui") or doc.get("command") == "stop"):
        return False
    expires = parse_ts(doc.get("expires_at"))
    return expires is not None and now >= expires


def retained_hold(doc: dict, now: datetime) -> dict | None:
    """Live inner record, None if absent/expired, ValueError if unrecognizable. Never follow nested wrappers.

    Controls saves just these five fields, without a version. An unreadable expiry on a recognizable record
    never proves expiry: like an indefinite stop, it must still be restored by the tick.
    """
    if "keeps" not in doc:
        return None
    kept = doc["keeps"]
    if (doc.get("by") != "ui" or doc.get("command") not in ("pause", "pause_1h")
            or not isinstance(kept, dict) or set(kept) != {"by", "command", "set_at", "expires_at", "source"}
            or (kept["by"], kept["command"]) not in (("phone", "stop"), ("phone", "stop_today"),
                                                     ("phone", "pause"), ("ui", "stop_today"))
            or (kept["command"] == "stop" and parse_ts(kept["expires_at"]) is not None)
            or parse_ts(kept["set_at"]) is None or not isinstance(kept["source"], dict)):
        raise ValueError("invalid:keeps")
    return None if outer_hold_expired({**kept, "v": 1}, now) else dict(kept)


def phone_hold_expired(doc, now: datetime) -> bool:
    """Only the expiry of both markers allows work."""
    if not outer_hold_expired(doc, now):
        return False
    try:
        return retained_hold(doc, now) is None
    except ValueError:
        return False


def hold_state(control_dir, now: datetime) -> tuple[bool, str]:
    """``(held, reason)``. Held when the control dir is missing (``control_unavailable``), when HOLD exists (unless an
    expired phone HOLD) or when STOP is present but unreadable (``stop_invalid``)."""
    if control_dir is None or not _real_dir(Path(control_dir)):
        return True, "control_unavailable"
    d = Path(control_dir)
    hold = d / HOLD
    if os.path.lexists(hold):
        if not phone_hold_expired(read_json(hold), now):
            return True, "held"
    if os.path.lexists(d / STOP) and read_stop(d) is None:
        return True, "stop_invalid"
    return False, ""


def read_stop(control_dir) -> dict | None:
    """The STOP marker ``{stop_id, at}`` or None (absent *or* malformed: callers check presence separately)."""
    doc = read_json(Path(control_dir) / STOP)
    if not isinstance(doc, dict) or doc.get("v") != 1 or not isinstance(doc.get("stop_id"), str) or \
            STOP_ID_RE.fullmatch(doc["stop_id"]) is None:
        return None
    at = parse_ts(doc.get("at"))
    if at is None:
        return None
    return {"stop_id": doc["stop_id"], "at": at}


# ---------- executor side: find, validate, consume ----------

def _load_grant(path: Path):
    try:
        info = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_GRANT_BYTES:
        return None
    return read_json(path)


def _candidates(directory: Path, request_id: str) -> list:
    """Grant files naming ``request_id`` (by content; bounded scan). Unreadable files match nothing."""
    out, seen = [], 0
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return []
    for name in names:
        if name.startswith(".") or not name.endswith(".json"):
            continue
        seen += 1
        if seen > MAX_GRANT_FILES:
            break
        path = directory / name
        doc = _load_grant(path)
        if isinstance(doc, dict) and doc.get("request_id") == request_id:
            out.append((path, doc))
    return out


def validate_grant(path: Path, grant, doc: dict, now: datetime, *, source_cfg, stop) -> str:
    """The stable refusal code for one grant against one request, or ``ok``."""
    if not isinstance(grant, dict) or set(grant) != GRANT_KEYS:
        return "grant:malformed"
    gid = grant.get("grant_id")
    if not isinstance(gid, str) or GRANT_ID_RE.fullmatch(gid) is None or path.name != f"{gid}.json":
        return "grant:malformed"
    if not isinstance(grant.get("params_sha256"), str) or SHA_RE.fullmatch(grant["params_sha256"]) is None:
        return "grant:malformed"
    if not check_source(grant.get("source")):
        return "grant:malformed"
    issued, expires = parse_ts(grant.get("issued_at")), parse_ts(grant.get("expires_at"))
    if issued is None or expires is None or not timedelta(0) < expires - issued <= GRANT_TTL:
        return "grant:malformed"
    if issued > now + CLOCK_SKEW:
        return "grant:malformed"
    if grant.get("action_type") != doc.get("action_type"):
        return "grant:mismatch"
    try:
        if grant["params_sha256"] != params_sha256(doc.get("params")):
            return "grant:mismatch"
    except (TypeError, ValueError):
        return "grant:mismatch"
    if now >= expires:
        return "grant:expired"
    if stop is not None and issued <= stop["at"]:
        return "grant:stopped"
    for cfg in source_configs(source_cfg):
        users = cfg.get("user_ids")
        if (isinstance(cfg.get("chat_id"), str) and isinstance(users, list) and users and
                grant["source"]["chat_id"] == cfg["chat_id"] and grant["source"]["user_id"] in users):
            return "ok"
    return "grant:source"


def consume(root, path: Path) -> bool:
    """Atomic single use: ``link`` into ``grants/used`` (fails when the name is already used), then unlink."""
    used = Path(root) / "grants" / "used"
    if not _real_dir(used):
        return False
    try:
        os.link(path, used / path.name)
    except (FileExistsError, FileNotFoundError):
        return False
    except OSError:
        return False
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    return True


_MACOS_WRITE = (2, 4, 5, 6, 8, 10, 12, 13)     # as permissions.DARWIN_WRITE_RIGHTS: add, delete, append, change rights


def _acl_lets_others_write(path) -> bool:
    """macOS: an access list on the folder ``path`` allows anyone a write-type right (mode bits do not show it).
    Deny entries only take access away. Raises ``OSError`` when the list cannot be read."""
    if sys.platform != "darwin":
        return False
    import ctypes
    lib, vp = ctypes.CDLL(None, use_errno=True), ctypes.c_void_p
    lib.acl_get_fd_np.restype, lib.acl_get_fd_np.argtypes = vp, (ctypes.c_int, ctypes.c_int)
    lib.acl_get_entry.argtypes = (vp, ctypes.c_int, ctypes.POINTER(vp))
    lib.acl_get_tag_type.argtypes = (vp, ctypes.POINTER(ctypes.c_int))
    lib.acl_get_permset.argtypes = (vp, ctypes.POINTER(vp))
    lib.acl_get_perm_np.argtypes, lib.acl_free.argtypes = (vp, ctypes.c_int), (vp,)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        acl = lib.acl_get_fd_np(fd, 0x100)                      # ACL_TYPE_EXTENDED
        if not acl:
            if ctypes.get_errno() in (errno.ENOENT, errno.ENOTSUP, errno.EOPNOTSUPP):
                return False
            raise OSError(ctypes.get_errno(), "access list unreadable")
        try:
            entry, tag, perms, which = vp(), ctypes.c_int(0), vp(), 0
            while lib.acl_get_entry(acl, which, ctypes.byref(entry)) == 0:
                which = -1                                      # ACL_NEXT_ENTRY
                if lib.acl_get_tag_type(entry, ctypes.byref(tag)) or lib.acl_get_permset(entry, ctypes.byref(perms)):
                    raise OSError(errno.EIO, "access list unreadable")
                if tag.value != 2 and any(lib.acl_get_perm_np(perms, 1 << bit) for bit in _MACOS_WRITE):
                    return True                                 # 2 = a deny entry; anything else may allow
            return False
        finally:
            lib.acl_free(acl)
    finally:
        os.close(fd)


def shared_folder_unsafe(data) -> bool:
    """True when the Hermes folder around this installed profile (``<home>/profiles/<name>/workspace``), its
    ``profiles`` or its ``state`` is not a real folder of this user that nobody else can modify (owner, mode bits,
    macOS access list): the rule ``handsctl reminders on`` applies with ``ruby.missions.permissions``, read here
    because the isolated executor has no other Ruby module. Another layout has no shared folders. Reads only."""
    if os.name != "posix":
        return False
    profiles = Path(data).absolute().parent.parent
    if profiles.name != "profiles":
        return False
    home = profiles.parent
    for path in (home, profiles, home / "state"):
        try:
            info = path.lstat()
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022
                    or _acl_lets_others_write(path)):
                return True
        except FileNotFoundError:
            if path.name != "state":
                return True
        except OSError:
            return True
    return False


def authorize(root, doc: dict, now: datetime, *, source_cfg, stop, seen: dict | None = None) -> tuple[bool, str]:
    """Find, validate and consume the one grant for ``doc``. ``(True, "ok")`` exactly once per grant. ``seen``
    receives the consumed grant's ``expires_at``."""
    return _authorize(root, doc, now, source_cfg=source_cfg, stop=stop, expect=None, seen=seen)


def authorize_bound(root, doc: dict, now: datetime, *, source_cfg, stop, grant_id: str,
                    source: dict) -> tuple[bool, str]:
    """:func:`authorize` for a mission request: the one grant must also be the exact grant its binding names
    (``grant_id``) from the exact authenticated reply (``source``). A mismatch is ``grant:binding`` and the grant is
    left unconsumed."""
    return _authorize(root, doc, now, source_cfg=source_cfg, stop=stop, expect=(grant_id, source))


def _authorize(root, doc, now, *, source_cfg, stop, expect, seen=None) -> tuple[bool, str]:
    directory = Path(root) / "grants"
    if not _real_dir(directory):
        return False, "no_grant"
    rid = doc.get("request_id") if isinstance(doc, dict) else None
    if not isinstance(rid, str):
        return False, "no_grant"
    found = _candidates(directory, rid)
    if not found:
        return False, "no_grant"
    if len(found) > 1:
        return False, "grant:duplicate"
    path, grant = found[0]
    code = validate_grant(path, grant, doc, now, source_cfg=source_cfg, stop=stop)
    if code != "ok":
        return False, code
    if expect is not None and (grant.get("grant_id") != expect[0] or grant.get("source") != expect[1]):
        return False, "grant:binding"
    if os.path.lexists(directory / "used" / path.name):
        return False, "grant:used"
    if not consume(root, path):
        return False, "grant:used"
    if seen is not None:
        seen["expires_at"] = grant["expires_at"]
    return True, "ok"


# ---------- Action verification: production-only Ruby workspace (direct read; no Ruby import) ----------
# The firewall policy (``collectors.json`` ``firewall.environment``) and the store binding (``planning_firewall_binding``
# in Ruby's database) are read directly, so the isolated executor needs no Ruby module. No policy and no binding is
# the unconfigured legacy workspace (allowed); anything not provably production, or unreadable, is refused.
# The block is parsed by the same rules as ``planning_firewall.parse_policy`` (``ruby-firewall/v1``) and the
# binding by ``planning_firewall.read_binding`` / ``verify_binding`` (``(environment, strict)``, a pre-strict row is
# strict), so every policy / binding refusal of ``planning_boundary.require_live`` is refused here too; collector-level
# strict refusals need Ruby's collector config and stay on the brain side.
_POLICY_FILE = "collectors.json"
_STORE_FILE = "ruby" + ".db"          # Ruby's store, opened read-only (the isolation test bans path literals)
POLICY_MAX_BYTES = 256 * 1024
_FW_SCHEMA = "ruby-firewall/v1"
_FW_ENVIRONMENTS = ("production", "demo", "synthetic")
_FW_KEYS = frozenset({"schema", "environment", "strict", "sources"})


def _policy_block(block) -> tuple[str, bool] | None:
    """``(environment, strict)`` of a valid firewall block, else None (``planning_firewall.parse_policy`` rules)."""
    if not isinstance(block, dict) or {k for k in block if not str(k).startswith("_")} - _FW_KEYS:
        return None
    env, strict, sources = block.get("environment"), block.get("strict", True), block.get("sources", {})
    if block.get("schema", _FW_SCHEMA) != _FW_SCHEMA or env not in _FW_ENVIRONMENTS or not isinstance(strict, bool):
        return None
    if not isinstance(sources, dict) or not all(isinstance(k, str) and v in _FW_ENVIRONMENTS
                                                for k, v in sources.items()):
        return None
    return env, strict


def _store_binding(path: Path):
    """``(environment, strict)`` or None (unbound); raises ``OSError`` / ``sqlite3.Error`` when it cannot be read."""
    import sqlite3
    if not os.path.lexists(path):
        return None
    if not stat.S_ISREG(path.lstat().st_mode):
        raise OSError("store is not a regular file")
    conn = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=5.0)
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'planning_firewall_binding'"
                        ).fetchone() is None:
            return None
        cols = {r[1] for r in conn.execute("PRAGMA table_info(planning_firewall_binding)")}
        row = conn.execute(f"SELECT environment, {'strict' if 'strict' in cols else '1'} FROM planning_firewall_binding "
                           "WHERE id = 1").fetchone()          # a pre-strict binding row counts as strict
        return None if row is None else (row[0], bool(row[1]))
    finally:
        conn.close()


def workspace_live(workspace) -> tuple[bool, str]:
    """May live (Todoist) work be queued / executed for this Ruby workspace? -> ``(ok, code)``. ``ok`` codes:
    ``legacy`` (no policy, unbound store), ``production``. Refusals: ``workspace_unavailable``,
    ``workspace_unreadable``, ``policy_invalid`` (not a valid ``ruby-firewall/v1`` block),
    ``nonproduction_workspace``, ``store_policy_missing`` (a bound store lost its policy), ``store_strict_downgrade``
    (a strict binding under a non-strict policy)."""
    if workspace is None or not _real_dir(Path(workspace)):
        return False, "workspace_unavailable"
    d = Path(workspace)
    policy = None
    if os.path.lexists(d / _POLICY_FILE):
        text = _read_small(d / _POLICY_FILE, limit=POLICY_MAX_BYTES)
        try:
            doc = json.loads(text) if text is not None else None
        except json.JSONDecodeError:
            doc = None
        if not isinstance(doc, dict):
            return False, "workspace_unreadable"
        if "firewall" in doc:
            policy = _policy_block(doc["firewall"])
            if policy is None:
                return False, "policy_invalid"
    try:
        bound = _store_binding(d / _STORE_FILE)
    except Exception:     # unreadable / locked / not a database: not provably production
        return False, "workspace_unreadable"
    if (policy is not None and policy[0] != "production") or (bound is not None and bound[0] != "production"):
        return False, "nonproduction_workspace"
    if bound is not None and policy is None:
        return False, "store_policy_missing"
    if bound is not None and bound[1] and not policy[1]:
        return False, "store_strict_downgrade"
    return True, "production" if policy is not None else "legacy"


def void_grants(root) -> int:
    """STOP: move every pending grant to ``grants/voided``."""
    directory = Path(root) / "grants"
    target = directory / "voided"
    if not _real_dir(directory) or not _real_dir(target):
        return 0
    n = 0
    for name in sorted(os.listdir(directory)):
        if name.startswith(".") or not name.endswith(".json"):
            continue
        try:
            replace(directory / name, target / name)
            n += 1
        except OSError:
            continue
    return n
