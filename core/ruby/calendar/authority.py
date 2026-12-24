"""Optional Ruby calendar executor: authority. Adapted from the MIT calendar executor."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import stat
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

from . import journal, protocol

SAME_DAY_MOVE = "same_day_ruby_move"
POLICIES = frozenset({SAME_DAY_MOVE})

GRANT_KEYS = frozenset({"grant_id", "request_id", "action_type", "params_sha256", "issued_at", "expires_at",
                        "source"})
SOURCE_KEYS = frozenset({"chat_id", "message_id", "user_id"})
GRANT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", re.ASCII)
SHA256_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)
TELEGRAM_ID_RE = re.compile(r"-?[0-9]{1,20}", re.ASCII)
MAX_GRANT_TTL_S = 2 * 3600
GRANT_CLOCK_SKEW_S = 300
MAX_GRANT_FILES = 256
MAX_GRANT_BYTES = 4096
MAX_MARKER_BYTES = 4096


class AuthorityConfigError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# --- canonical hash ------------------------------------------------------------------------------------------------

def canonical_params(params) -> bytes:
    return json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def params_sha256(params) -> str:
    return hashlib.sha256(canonical_params(params)).hexdigest()


# --- config parsing ------------------------------------------------------------------------------------------------

def _telegram_id(value) -> str | None:
    """Canonical decimal string for an int (not bool) or a strict decimal string; None otherwise."""
    if isinstance(value, str) and re.fullmatch(r"imsg:[A-Za-z0-9-]{8,64}", value, re.ASCII):
        return value
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value
    else:
        return None
    if TELEGRAM_ID_RE.fullmatch(text) is None:
        return None
    canonical = str(int(text))
    return canonical if canonical == text or isinstance(value, int) else None


def parse_sources(raw) -> frozenset:
    """Authenticated grant issuers from executor config: [{chat_id, user_id}, ...] -> {(chat, user)}."""
    if not isinstance(raw, list) or len(raw) > 8:
        raise AuthorityConfigError("config_grant_sources")
    out = set()
    for item in raw:
        if not isinstance(item, dict) or set(item) != {"chat_id", "user_id"}:
            raise AuthorityConfigError("config_grant_sources")
        chat, user = _telegram_id(item["chat_id"]), _telegram_id(item["user_id"])
        if chat is None or user is None or chat.startswith("imsg:") != user.startswith("imsg:"):
            raise AuthorityConfigError("config_grant_sources")
        out.add((chat, user))
    return frozenset(out)


def load_time_zone(name) -> tzinfo:
    if not isinstance(name, str) or not name or len(name) > 64:
        raise AuthorityConfigError("config_time_zone")
    try:
        return ZoneInfo(name)
    except (ValueError, KeyError, OSError) as exc:  # ZoneInfoNotFoundError is a KeyError
        raise AuthorityConfigError("config_time_zone") from exc


def parse_policies(raw) -> frozenset:
    if not isinstance(raw, list) or any(not isinstance(item, str) or item not in POLICIES for item in raw):
        raise AuthorityConfigError("config_standing_policies")
    return frozenset(raw)


# --- the authority object ------------------------------------------------------------------------------------------

# A calendar write is not started with less than this left before its approval ends: one write takes a few seconds.
WRITE_MARGIN = timedelta(seconds=5)


def _lstat(path: Path):
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


@dataclass(eq=False)
class Authority:
    queue_root: Path
    hold_file: Path
    stop_file: Path
    sources: frozenset
    policies: frozenset = field(default_factory=frozenset)
    time_zone: tzinfo | None = None
    refresh: object = None       # () -> the grant sources as the config lists them now (the worker's own file)
    folders: object = None       # () -> True while nobody else can change Hermes' shared folders
    started: float = field(default_factory=time.monotonic)      # when this run's ``now`` was read

    def __post_init__(self):
        self.queue_root = Path(self.queue_root)
        self.hold_file = Path(self.hold_file)
        self.stop_file = Path(self.stop_file)
        if self.policies - POLICIES:
            raise AuthorityConfigError("config_standing_policies")
        if self.policies and self.time_zone is None:
            raise AuthorityConfigError("config_time_zone")

    @property
    def grants_dir(self) -> Path:
        return self.queue_root / "grants"

    # -- HOLD --------------------------------------------------------------------------------------------------
    def hold_active(self) -> bool:
        """True if a HOLD exists, or if its state cannot be established (fail closed)."""
        try:
            os.lstat(self.hold_file)
            return True  # any entry (file, dir, symlink, dangling link) is a HOLD
        except FileNotFoundError:
            pass
        except OSError:
            return True
        try:
            return not stat.S_ISDIR(os.lstat(self.hold_file.parent).st_mode)
        except OSError:
            return True

    def source_listed(self, grant) -> bool:
        """The grant's source is still listed: read again (:attr:`refresh`) just before a write, so removing an entry
        (Stop approvals, Turn off) while a Google call runs wins over the next write. Unreadable: not listed."""
        try:
            src = grant["source"]
            pair = (_telegram_id(src["chat_id"]), _telegram_id(src["user_id"]))
            return pair in (self.refresh() if self.refresh is not None else self.sources)
        except Exception:  # noqa: BLE001 — fail closed
            return False

    def blocked(self, doc, now, grant: GrantCheck | None) -> str | None:
        """Why the next calendar write must not start, or None. Asked after the slow reads, before the grant is used
        up, and again right before every write: HOLD, the grant's source still listed, Hermes' shared folders, and the
        request's and the grant's end against ``now`` plus the time this run has taken."""
        if self.hold_active():
            return "held"
        if grant is not None and not self.source_listed(grant.grant):
            return "grant:source"
        try:
            if self.folders is not None and self.folders() is not True:
                return "unsafe_folder"
        except Exception:  # noqa: BLE001 — fail closed
            return "unsafe_folder"
        at = now + timedelta(seconds=time.monotonic() - self.started) + WRITE_MARGIN
        if at >= protocol.parse_aware(doc["expires_at"]):
            return "expired"
        if grant is not None and at >= grant.expires_at:
            return "grant:expired"
        return None

    # -- STOP --------------------------------------------------------------------------------------------------
    def stop_present(self) -> bool:
        try:
            os.lstat(self.stop_file)
            return True
        except FileNotFoundError:
            return False
        except OSError:
            return True

    def _stop_marker_id(self) -> str | None:
        try:
            info = os.lstat(self.stop_file)
        except FileNotFoundError:
            return None
        except OSError as exc:
            return f"unreadable:{type(exc).__name__}"
        digest = ""
        if stat.S_ISREG(info.st_mode):
            try:
                flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                fd = os.open(self.stop_file, flags)
                try:
                    digest = hashlib.sha256(os.read(fd, MAX_MARKER_BYTES)).hexdigest()[:16]
                finally:
                    os.close(fd)
            except OSError:
                digest = "unreadable"
        return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{stat.S_IFMT(info.st_mode)}:{digest}"

    def observe_stop(self, conn, now: datetime):
        """Record a STOP marker not seen before (epoch = now). Returns (latest epoch or None, newly_observed)."""
        protocol.require_aware(now)
        marker = self._stop_marker_id()
        new = bool(marker) and journal.record_stop(conn, marker, now, now)
        return journal.stop_epoch(conn), new


# --- grants --------------------------------------------------------------------------------------------------------

@dataclass
class GrantCheck:
    code: str
    path: Path | None = None
    grant: dict | None = None
    ino: tuple | None = None
    expires_at: datetime | None = None


def _dir_unsafe(path: Path) -> bool:
    info = _lstat(path)
    if info is None:
        return False
    return (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or bool(info.st_mode & 0o022))


def _read_grant(path: Path):
    """(bytes, fstat) for a regular, non-symlink, bounded file; None if it cannot be read that way."""
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_GRANT_BYTES:
            return None
        data = os.read(fd, MAX_GRANT_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    return (data, info) if len(data) <= MAX_GRANT_BYTES else None


def _end_of_local_day(moment: datetime, tz: tzinfo) -> datetime:
    local = moment.astimezone(tz)
    next_day = (local + timedelta(days=1)).date()
    return datetime(next_day.year, next_day.month, next_day.day, tzinfo=tz)


def _validate(auth: Authority, grant, path: Path, info, doc, now, epoch) -> GrantCheck:
    if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != os.getuid()
            or info.st_nlink != 1):
        return GrantCheck("grant:unsafe_file")
    if not isinstance(grant, dict) or set(grant) != GRANT_KEYS:
        return GrantCheck("grant:malformed")
    grant_id = grant["grant_id"]
    if not isinstance(grant_id, str) or GRANT_ID_RE.fullmatch(grant_id) is None or path.name != f"{grant_id}.json":
        return GrantCheck("grant:malformed")
    action = grant["action_type"]
    digest = grant["params_sha256"]
    if not isinstance(action, str) or not isinstance(digest, str) or SHA256_RE.fullmatch(digest) is None:
        return GrantCheck("grant:malformed")
    source = grant["source"]
    if not isinstance(source, dict) or set(source) != SOURCE_KEYS:
        return GrantCheck("grant:malformed")
    chat, user, message = (_telegram_id(source["chat_id"]), _telegram_id(source["user_id"]),
                           _telegram_id(source["message_id"]))
    if chat is None or user is None or message is None:
        return GrantCheck("grant:malformed")
    if len({s.startswith("imsg:") for s in (chat, user, message)}) != 1:
        return GrantCheck("grant:malformed")
    if not message.startswith("imsg:") and int(message) <= 0:
        return GrantCheck("grant:malformed")
    issued = protocol.parse_aware(grant["issued_at"])
    expires = protocol.parse_aware(grant["expires_at"])
    if issued is None or expires is None:
        return GrantCheck("grant:malformed")
    if (chat, user) not in auth.sources:
        return GrantCheck("grant:source")
    if action != doc["action_type"]:
        return GrantCheck("grant:action_mismatch")
    try:
        expected = params_sha256(doc["params"])
    except (TypeError, ValueError):
        return GrantCheck("grant:params_mismatch")
    if not hmac.compare_digest(digest, expected):
        return GrantCheck("grant:params_mismatch")
    if issued > now + timedelta(seconds=GRANT_CLOCK_SKEW_S):
        return GrantCheck("grant:not_yet")
    limit = issued + timedelta(seconds=MAX_GRANT_TTL_S)
    if auth.time_zone is not None:
        limit = max(limit, _end_of_local_day(issued, auth.time_zone))
    if expires <= issued or expires > limit:
        return GrantCheck("grant:ttl")
    if now >= expires:
        return GrantCheck("grant:expired")
    if epoch is not None and issued <= epoch:
        return GrantCheck("grant:stopped")
    return GrantCheck("ok", path=path, grant=grant, ino=(info.st_dev, info.st_ino), expires_at=expires)


def find_grant(auth: Authority, conn, doc, now: datetime) -> GrantCheck:
    """Find and validate (without consuming) the grant for this request. ``code`` is ``ok`` or a refusal code."""
    protocol.require_aware(now)
    directory = auth.grants_dir
    if _dir_unsafe(directory):
        return GrantCheck("grant:unsafe_dir")
    if _lstat(directory) is None:
        return GrantCheck("no_grant")
    try:
        entries = sorted(p for p in directory.iterdir() if p.suffix == ".json" and not p.name.startswith("."))
    except OSError:
        return GrantCheck("grant:unsafe_dir")
    if len(entries) > MAX_GRANT_FILES:
        return GrantCheck("grant:too_many")
    matches = []
    for path in entries:
        read = _read_grant(path)
        if read is None:
            continue
        data, info = read
        try:
            grant = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(grant, dict) and grant.get("request_id") == doc["request_id"]:
            matches.append((path, grant, info))
    if not matches:
        return GrantCheck("no_grant")
    if len(matches) > 1:
        return GrantCheck("grant:duplicate")
    path, grant, info = matches[0]
    epoch = journal.stop_epoch(conn)
    check = _validate(auth, grant, path, info, doc, now, epoch)
    if check.code != "ok":
        return check
    if journal.grant_used(conn, grant["grant_id"]) or _lstat(directory / "used" / path.name) is not None:
        return GrantCheck("grant:reused")
    return check


def _ensure_private_dir(path: Path) -> None:
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass
    if _dir_unsafe(path) or _lstat(path) is None:
        raise OSError("unsafe grants subdirectory")


def consume_grant(auth: Authority, conn, check: GrantCheck, now: datetime) -> str:
    """Atomically consume a validated grant. Exactly one concurrent caller gets ``ok``."""
    if check.code != "ok" or check.path is None or check.grant is None:
        return "no_grant"
    used_dir = auth.grants_dir / "used"
    try:
        _ensure_private_dir(used_dir)
    except OSError:
        return "grant:unsafe_dir"
    target = used_dir / check.path.name
    try:
        os.link(check.path, target, follow_symlinks=False)
    except (FileExistsError, FileNotFoundError):
        return "grant:reused"
    except OSError:
        return "grant:unsafe_file"
    info = _lstat(target)
    if info is None or (info.st_dev, info.st_ino) != check.ino:
        return "grant:swapped"
    try:
        os.unlink(check.path)
    except FileNotFoundError:
        pass
    if not journal.record_grant(conn, grant_id=check.grant["grant_id"], request_id=check.grant["request_id"],
                                consumed_at=now, expires_at=check.expires_at):
        return "grant:reused"
    return "ok"


def void_grants(auth: Authority) -> int:
    """STOP: move every pending grant to grants/voided/ (consent given before a STOP never revives)."""
    from .. import win_io
    directory = auth.grants_dir
    if _lstat(directory) is None or _dir_unsafe(directory):
        return 0
    voided = directory / "voided"
    try:
        _ensure_private_dir(voided)
        entries = [p for p in directory.iterdir() if p.suffix == ".json" and not p.name.startswith(".")]
    except OSError:
        return 0
    moved = 0
    for path in entries:
        try:
            if not stat.S_ISREG(os.lstat(path).st_mode):
                continue
            win_io.replace(path, voided / path.name)
            moved += 1
        except OSError:
            continue
    return moved


# --- standing policy -----------------------------------------------------------------------------------------------

def local_day(value: datetime, tz: tzinfo) -> str:
    return value.astimezone(tz).date().isoformat()


def policy_precheck(auth: Authority | None, conn, doc, now: datetime) -> bool:
    """Code-owned standing policy, checked without any external call. A live re-check follows in preflight."""
    if auth is None or SAME_DAY_MOVE not in auth.policies or auth.time_zone is None:
        return False
    if doc.get("action_type") != protocol.MOVE or not protocol.is_untainted(doc):
        return False
    today = local_day(now, auth.time_zone)
    for block in doc["params"]["blocks"]:
        row = journal.get_block(conn, block["block_id"])
        if row is None or row["state"] != "active" or row["origin_day"] != today:
            return False
        start, end = protocol.parse_rfc3339(block["start"]), protocol.parse_rfc3339(block["end"])
        if start is None or end is None:
            return False
        if local_day(start, auth.time_zone) != today or local_day(end - timedelta(seconds=1), auth.time_zone) != today:
            return False
    return True


def policy_live_ok(auth: Authority | None, live: dict, now: datetime) -> bool:
    """Live re-check for the standing policy: the block is currently on today's local day."""
    if auth is None or auth.time_zone is None:
        return False
    start = live.get("start")
    start = protocol.parse_aware(start.get("dateTime")) if isinstance(start, dict) else None
    return start is not None and local_day(start, auth.time_zone) == local_day(now, auth.time_zone)
