"""Local, opt-in store for inert ``ruby-context/v1`` items (import, list, preview, delete, expiry, revocation).

Layout: ``<workspace>/context/`` (0700) holding ``state.json``, ``.lock`` and, only while tombstones exist,
``.tombstone-key`` (all 0600). The store is **off by default**:
nothing exists until ``enable``, and imports need an explicitly allowed source. Payloads are validated only by
:func:`ruby.context_input.parse_context`; an item is plain data and never carries a permission, an action or a
delivery right. Nothing here sends, schedules, runs a command or calls a model.

Storage fails closed (``unsafe_storage``) unless, on POSIX:

- the workspace already exists (it is never created here) as a real directory owned by this user that group/other
  cannot write;
- ``context`` is a real directory owned by this user with no group/other bits;
- every entry is ``state.json``, ``.lock``, ``.tombstone-key`` or an in-flight temp file, each a regular file owned
  by this user, with one hard link and no group/other bits.

Every path below the workspace is opened relative to a directory descriptor with ``O_NOFOLLOW``, and each directory
descriptor is checked against ``lstat``, so a swapped-in symlink is refused rather than followed. Writes go through
an exclusive ``flock``, a ``O_EXCL`` 0600 temp file, ``fsync`` and an atomic rename. Errors are :class:`ContextError`
with a fixed code and never carry payload text or paths.

Native Windows keeps the same layout and rules with the platform's own checks (:mod:`ruby.win_io` and
:mod:`ruby.missions.permissions`, loaded only there): the workspace and ``context`` are each opened once per session
as a *pinned* directory handle (never following a reparse point, without ``FILE_SHARE_DELETE``, so neither they nor
any ancestor can be renamed or removed while the session holds them) and checked on that handle: owner this user and
a DACL that lets nobody else write the workspace, and nobody else access ``context`` at all; no reparse point; a
volume with persistent ACLs. ``context`` is created with an explicit protected owner-only DACL. Every file is opened
with ``FILE_FLAG_OPEN_REPARSE_POINT`` and refused unless the open handle is a single-link disk file with that same
owner-only DACL. The lock is ``LockFileEx`` (shared / exclusive, blocking) and the replace a write-through
``MoveFileExW``. Any other platform is refused ``unsupported_platform`` before a lock module is imported.

Identity is ``source/id``: re-importing the same payload is ``unchanged``, a newer observation for the same key is
``replaced``, an older one is ``stale``; the same id from another source is a different item. ``delete`` leaves a
keyed tombstone (``HMAC-SHA256(key, SHA-256("source/id"))`` and the deletion time, no payload) that does **not**
expire: it stays until the source is revoked, so a re-run or rolling-expiry export cannot bring the item back.

The tombstone key is 32 random bytes per store in ``.tombstone-key``, never in ``state.json``. ``state.json`` keeps
only ``key_check`` (an HMAC of a fixed label), which pins the key: once a tombstone exists, a missing key file is
``key_missing``, a replaced or altered one ``key_mismatch``/``key_corrupt``, and a state with tombstones but no
``key_check`` is ``store_corrupt``; nothing is re-keyed or guessed. The key file is created with the first tombstone
and removed by the first save after the last one is gone, so the next tombstone gets a fresh key. A
``ruby-context-store/v1`` state (unkeyed ``SHA-256("source/id")`` tombstones) is migrated on load by keying each
stored digest, so every earlier deletion still holds and no id is needed; :attr:`Store.migrate` tells the caller to
save it. Tombstones are bounded
at :data:`MAX_TOMBSTONES` per source; once a source's set is full, deletes still remove items but every id that is not
already stored is refused ``tombstones_full`` until ``revoke`` (an untracked deletion is never silently re-imported).
``revoke`` removes the source from the allowlist together with all of its items, feedback and tombstones.

Expired items (and their feedback) are dropped by :func:`purge_expired`; :func:`has_expired` lets a reader decide to
upgrade to an exclusive session first, so expired text is not left at rest by read-only commands.
"""
from __future__ import annotations

import errno
import hashlib
import hmac
import json
import os
import secrets
import stat
from datetime import datetime, timezone
from pathlib import Path

from . import context_input as ci

DIR_NAME = "context"
STATE_NAME = "state.json"
LOCK_NAME = ".lock"
KEY_NAME = ".tombstone-key"
TMP_PREFIX = ".ctx-tmp-"
SCHEMA = "ruby-context-store/v2"
LEGACY_SCHEMA = "ruby-context-store/v1"   # unkeyed tombstones; read and migrated, never written
KEY_BYTES = 32
KEY_FIELD = "_tombstone_key"              # in-memory only (hex); save() never writes it to state.json
_KEY_CHECK_LABEL = b"ruby-context-store/v2 key-check"
MAX_ITEMS = 500                       # default item limit for new imports (``judge.json`` ``context_max_items``)
ITEMS_CEILING = 2000                  # the most the setting may be; loading accepts a store up to this, whatever it is
MAX_TOMBSTONES = 2000                 # per source; durable until revoke
MAX_SOURCES = 32
MAX_STATE_BYTES = 16 * 1024 * 1024
ITEM_FIELDS = frozenset({"kind", "text", "observed_at", "expires_at", "imported_at", "digest"})
FEEDBACK_LABELS = ("useful", "not_useful", "done")
FEEDBACK_FIELDS = frozenset({*FEEDBACK_LABELS, "last_at"})
LEGACY_FIELDS = frozenset({"schema", "enabled", "sources", "items", "tombstones", "feedback"})
STATE_FIELDS = LEGACY_FIELDS | {"key_check"}
_HEX = frozenset("0123456789abcdef")
_PLATFORM = os.name                       # "posix" and "nt" are supported; anything else is unsupported_platform

# parse_context's fixed, content-free messages -> stable refusal codes
_PARSE_CODES = (
    ("size limit", "too_large"), ("strict UTF-8 JSON", "not_json"), ("unexpected or missing", "fields"),
    ("schema is unsupported", "schema"), ("does not match configured", "source_mismatch"), ("id is invalid", "id"),
    ("kind is unsupported", "kind"), ("text is", "text"), ("timestamps", "timestamp"), ("in the future", "future"),
    ("has expired", "expired"), ("must be bytes", "bytes"),
)


class ContextError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _fail(code: str):
    raise ContextError(code)


def check_source(source) -> str:
    if not isinstance(source, str) or not ci.SOURCE_NAME.fullmatch(source):
        _fail("bad_source")
    return source


def check_id(ident) -> str:
    if not isinstance(ident, str) or not ci.CONTEXT_ID.fullmatch(ident):
        _fail("bad_id")
    return ident


def key(source: str, ident: str) -> str:
    return f"{source}/{ident}"


def _legacy_digest(source: str, ident: str) -> bytes:
    """The v1 tombstone value (unkeyed); the keyed tombstone is an HMAC over it, so v1 entries migrate in place."""
    return hashlib.sha256(key(source, ident).encode("utf-8")).digest()


def _keyed(raw_key: bytes, digest: bytes) -> str:
    return hmac.new(raw_key, digest, hashlib.sha256).hexdigest()


def _key_check(raw_key: bytes) -> str:
    return hmac.new(raw_key, _KEY_CHECK_LABEL, hashlib.sha256).hexdigest()


def _has_tombstones(state: dict) -> bool:
    return any(state["tombstones"].values())


def _state_key(state: dict, *, create: bool) -> bytes | None:
    """The store's tombstone key from the in-memory state. Tombstones without a key fail closed (never re-keyed)."""
    hexkey = state.get(KEY_FIELD)
    if hexkey is not None:
        return bytes.fromhex(hexkey)
    if _has_tombstones(state):
        _fail("key_missing")
    if not create:
        return None
    raw = secrets.token_bytes(KEY_BYTES)
    state[KEY_FIELD] = raw.hex()
    return raw


def _tomb(state: dict, source: str, ident: str, *, create: bool = False) -> str | None:
    raw = _state_key(state, create=create)
    return None if raw is None else _keyed(raw, _legacy_digest(source, ident))


def _utc(now: datetime) -> datetime:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        _fail("bad_clock")
    return now.astimezone(timezone.utc)


def _when(text: str) -> datetime:
    return datetime.fromisoformat(text)


def empty_state() -> dict:
    """A fresh state. Its tombstone key is made by the first :func:`delete` (kept in ``KEY_FIELD``, in memory)."""
    return {"schema": SCHEMA, "enabled": False, "sources": [], "items": {}, "tombstones": {}, "feedback": {}}


# ---------- descriptor-relative, fail-closed filesystem checks ----------

def _owned_private(st: os.stat_result) -> bool:
    return st.st_uid == os.getuid() and not stat.S_IMODE(st.st_mode) & 0o077


def _open_dir(path, *, dir_fd=None) -> int:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags, dir_fd=dir_fd)
    except FileNotFoundError:
        raise
    except OSError:
        _fail("unsafe_storage")
    try:
        lst = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
        st = os.fstat(fd)
        if not stat.S_ISDIR(lst.st_mode) or (lst.st_dev, lst.st_ino) != (st.st_dev, st.st_ino):
            _fail("unsafe_storage")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _workspace_fd(workspace: Path) -> int:
    if _PLATFORM != "posix":
        _fail("unsupported_platform")   # only reached on POSIX; ownership and mode are not guessed elsewhere
    try:
        lst = os.lstat(workspace)
    except FileNotFoundError:
        _fail("no_workspace")
    except OSError:
        _fail("unsafe_storage")
    if not stat.S_ISDIR(lst.st_mode) or lst.st_uid != os.getuid() or stat.S_IMODE(lst.st_mode) & 0o022:
        _fail("unsafe_storage")
    try:
        return _open_dir(str(workspace))
    except FileNotFoundError:
        _fail("no_workspace")


def _check_entries(cfd: int) -> None:
    for name in os.listdir(cfd):
        if name not in (STATE_NAME, LOCK_NAME, KEY_NAME) and not name.startswith(TMP_PREFIX):
            _fail("unsafe_storage")
        try:
            st = os.stat(name, dir_fd=cfd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or not _owned_private(st):
            _fail("unsafe_storage")


# ---------- native Windows: pinned directory handles, owner/DACL checks on every open handle ----------

_NT = None


def _nt():
    """(win_io, permissions, pin) on Windows, loaded on first use so POSIX imports nothing extra."""
    global _NT
    if _NT is None:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        from . import win_io
        from .missions import permissions

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)       # own instance: global prototypes untouched
        create = k32.CreateFileW
        create.restype = wintypes.HANDLE
        create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                           wintypes.DWORD, wintypes.HANDLE)
        close = k32.CloseHandle
        close.restype, close.argtypes = wintypes.BOOL, (wintypes.HANDLE,)
        invalid = wintypes.HANDLE(-1).value

        def pin(path: str, *, private: bool) -> int:
            # FILE_LIST_DIRECTORY (a data right, so the share mode is enforced) | READ_ATTRIBUTES | READ_CONTROL;
            # share read/write only: while held, the directory and its ancestors cannot be renamed or deleted.
            # OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS: a link is opened itself.
            win_io.check_path_length(path)
            handle = create(path, 0x1 | 0x80 | 0x00020000, 0x1 | 0x2, None, 3, 0x00200000 | 0x02000000, None)
            if handle is None or handle == invalid:
                if ctypes.get_last_error() in (2, 3):              # FILE_ / PATH_NOT_FOUND
                    raise FileNotFoundError(errno.ENOENT, "not found")
                _fail("unsafe_storage")
            try:
                fd = msvcrt.open_osfhandle(handle, os.O_RDONLY)
            except BaseException:
                close(handle)
                raise
            try:
                try:
                    permissions.check_fd(fd, directory=True, private=private)
                except permissions.UnsafeStorage:
                    _fail("unsafe_storage")
                if not win_io.same_file(fd, path):
                    _fail("unsafe_storage")
            except BaseException:
                os.close(fd)
                raise
            return fd

        _NT = (win_io, permissions, pin)
    return _NT


def _check_entries_nt(cpath: str) -> None:
    _, permissions, _ = _nt()
    for name in os.listdir(cpath):
        if name not in (STATE_NAME, LOCK_NAME, KEY_NAME) and not name.startswith(TMP_PREFIX):
            _fail("unsafe_storage")
        try:
            permissions.check_file(os.path.join(cpath, name), private=True)   # False (vanished) is fine
        except permissions.UnsafeStorage:
            _fail("unsafe_storage")


class Store:
    """One locked session on ``<workspace>/context``. Use as a context manager; ``state`` is loaded on entry."""

    def __init__(self, workspace: Path, *, create: bool = False, write: bool = False):
        self.workspace = Path(workspace)
        self.create = create
        self.write = write or create
        self.wfd = self.cfd = self.lfd = None
        self.cpath = None             # Windows: the context directory path (pinned by cfd for the session)
        self._locked = False          # Windows: LockFileEx is released explicitly before the handle closes
        self.exists = False
        self.migrate = False          # loaded a v1 state with unkeyed tombstones: the caller should save()
        self._key = None              # hex of the key file as loaded/written in this session
        self.state = empty_state()

    # -- lifecycle --
    def __enter__(self) -> "Store":
        try:
            self._open()
        except BaseException:
            self._close()
            raise
        return self

    def __exit__(self, *exc) -> None:
        self._close()

    def _close(self) -> None:
        if self._locked:
            self._locked = False
            try:
                _nt()[0].unlock(self.lfd)
            except OSError:
                pass
        for fd in (self.lfd, self.cfd, self.wfd):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        self.wfd = self.cfd = self.lfd = None

    def _open(self) -> None:
        if _PLATFORM == "nt":
            self._open_nt()
            return
        if _PLATFORM != "posix":
            _fail("unsupported_platform")             # refused before any lock module is imported
        import fcntl
        self.wfd = _workspace_fd(self.workspace)
        try:
            self.cfd = _open_dir(DIR_NAME, dir_fd=self.wfd)
        except FileNotFoundError:
            if not self.create:
                return                                  # nothing stored yet: an empty, disabled view
            try:
                os.mkdir(DIR_NAME, 0o700, dir_fd=self.wfd)
            except FileExistsError:
                pass
            except OSError:
                _fail("unsafe_storage")
            try:
                self.cfd = _open_dir(DIR_NAME, dir_fd=self.wfd)
            except FileNotFoundError:
                _fail("unsafe_storage")
            st = os.fstat(self.cfd)
            if st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) != 0o700:
                os.fchmod(self.cfd, 0o700)              # umask-independent owner-only mode on the dir we made
        if not _owned_private(os.fstat(self.cfd)):
            _fail("unsafe_storage")
        _check_entries(self.cfd)
        flags = os.O_RDWR | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
        try:
            self.lfd = os.open(LOCK_NAME, flags | (os.O_CREAT if self.write else 0), 0o600, dir_fd=self.cfd)
        except FileNotFoundError:
            self.lfd = None                             # read-only and never written: nothing to lock yet
        except OSError:
            _fail("unsafe_storage")
        if self.lfd is not None:
            st = os.fstat(self.lfd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or not _owned_private(st):
                _fail("unsafe_storage")
            fcntl.flock(self.lfd, fcntl.LOCK_EX if self.write else fcntl.LOCK_SH)
            _check_entries(self.cfd)                    # re-check under the lock
        self.exists = True
        self.state = self._load()

    def _open_nt(self) -> None:
        win_io, permissions, pin = _nt()
        wpath = os.fspath(self.workspace)
        try:
            self.wfd = pin(wpath, private=False)        # never created here; nobody else may modify it
        except FileNotFoundError:
            _fail("no_workspace")
        self.cpath = cpath = os.path.join(wpath, DIR_NAME)
        try:
            self.cfd = pin(cpath, private=True)
        except FileNotFoundError:
            if not self.create:
                return                                  # nothing stored yet: an empty, disabled view
            try:
                permissions.make_private_dir(cpath)     # explicit protected owner-only DACL, then re-checked
            except (permissions.UnsafeStorage, OSError):
                _fail("unsafe_storage")
            try:
                self.cfd = pin(cpath, private=True)
            except FileNotFoundError:
                _fail("unsafe_storage")
        _check_entries_nt(cpath)
        flags = os.O_RDWR | (os.O_CREAT if self.write else 0)
        try:
            self.lfd = win_io.open_file(os.path.join(cpath, LOCK_NAME), flags)   # never follows a reparse point
        except FileNotFoundError:
            self.lfd = None                             # read-only and never written: nothing to lock yet
        except OSError:
            _fail("unsafe_storage")
        if self.lfd is not None:
            self._check_private(self.lfd)
            win_io.lock(self.lfd, exclusive=self.write, blocking=True)
            self._locked = True
            _check_entries_nt(cpath)                    # re-check under the lock
        self.exists = True
        self.state = self._load()

    # -- private files in the context directory (POSIX: relative to cfd, O_NOFOLLOW; Windows: no-follow handle) --
    def _open_private(self, name: str, flags: int) -> int:
        if _PLATFORM == "nt":
            return _nt()[0].open_file(os.path.join(self.cpath, name), flags)
        return os.open(name, flags | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o600, dir_fd=self.cfd)

    def _check_private(self, fd: int) -> os.stat_result:
        """A regular single-link file only this user can access, checked on the open descriptor."""
        if _PLATFORM == "nt":
            permissions = _nt()[1]
            try:
                permissions.check_fd(fd, private=True)
            except permissions.UnsafeStorage:
                _fail("unsafe_storage")
            return os.fstat(fd)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or not _owned_private(st):
            _fail("unsafe_storage")
        return st

    def _write_atomic(self, name: str, data: bytes) -> None:
        """``O_EXCL`` private temp file, ``fsync``, atomic replace of ``name``, then the directory is synced."""
        tmp = TMP_PREFIX + secrets.token_hex(8)
        fd = self._open_private(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        try:
            try:
                if _PLATFORM == "nt":
                    self._check_private(fd)             # inherits the context directory's owner-only DACL
                else:
                    os.fchmod(fd, 0o600)
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view):]
                os.fsync(fd)
            finally:
                os.close(fd)
            if _PLATFORM == "nt":
                _nt()[0].replace(os.path.join(self.cpath, tmp), os.path.join(self.cpath, name))
            else:
                os.replace(tmp, name, src_dir_fd=self.cfd, dst_dir_fd=self.cfd)
        except BaseException:
            try:
                self._unlink(tmp)
            except OSError:
                pass
            raise
        self._fsync_dir()

    def _unlink(self, name: str) -> None:
        if _PLATFORM == "nt":
            os.unlink(os.path.join(self.cpath, name))
        else:
            os.unlink(name, dir_fd=self.cfd)

    # -- tombstone key file --
    def _read_key(self) -> str | None:
        try:
            fd = self._open_private(KEY_NAME, os.O_RDONLY)
        except FileNotFoundError:
            return None
        except OSError:
            _fail("unsafe_storage")
        try:
            st = self._check_private(fd)
            if st.st_size != KEY_BYTES:
                _fail("key_corrupt")
            raw = os.read(fd, KEY_BYTES + 1)
        finally:
            os.close(fd)
        if len(raw) != KEY_BYTES:
            _fail("key_corrupt")
        return raw.hex()

    def _write_key(self, hexkey: str) -> None:
        self._write_atomic(KEY_NAME, bytes.fromhex(hexkey))

    def _fsync_dir(self) -> None:
        if _PLATFORM == "nt":
            _nt()[0].sync_dir(self.cpath, nofollow=True)   # the replace was write-through; re-verify the dir
            return
        try:
            os.fsync(self.cfd)
        except OSError as exc:
            if exc.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EBADF):
                raise

    # -- state file --
    def _load(self) -> dict:
        try:
            fd = self._open_private(STATE_NAME, os.O_RDONLY)
        except FileNotFoundError:
            return empty_state()
        except OSError:
            _fail("unsafe_storage")
        try:
            st = self._check_private(fd)
            if st.st_size > MAX_STATE_BYTES:
                _fail("store_corrupt")
            chunks, total = [], 0
            while True:
                chunk = os.read(fd, 1 << 20)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_STATE_BYTES:
                    _fail("store_corrupt")
                chunks.append(chunk)
        finally:
            os.close(fd)
        doc = _validate_state(b"".join(chunks))
        check = doc.pop("key_check", None)
        hexkey = self._read_key()
        if check is not None:                           # a key was pinned: it must be present and unchanged
            if hexkey is None:
                _fail("key_missing")
            if not hmac.compare_digest(_key_check(bytes.fromhex(hexkey)), check):
                _fail("key_mismatch")
        # no pin (v1, or v2 without tombstones): a key file left by an interrupted first save is adopted;
        # an unneeded one is removed by the next save
        self._key = hexkey
        if hexkey is not None:
            doc[KEY_FIELD] = hexkey
        if doc["schema"] == LEGACY_SCHEMA:
            if _has_tombstones(doc):
                if KEY_FIELD not in doc:
                    doc[KEY_FIELD] = secrets.token_bytes(KEY_BYTES).hex()
                raw = bytes.fromhex(doc[KEY_FIELD])
                doc["tombstones"] = {src: {_keyed(raw, bytes.fromhex(h)): when for h, when in entries.items()}
                                     for src, entries in doc["tombstones"].items()}
                self.migrate = True
            doc["schema"] = SCHEMA
        return doc

    def save(self) -> None:
        """Write ``state.json`` atomically. While tombstones exist the key file is written first (once) and pinned
        by ``key_check``; once none remain the state is written unpinned and then the key file is removed."""
        if not self.write or self.cfd is None:
            _fail("internal_readonly")
        st = self.state
        needed = _has_tombstones(st)
        hexkey = st.get(KEY_FIELD) if needed else None
        if needed and hexkey is None:
            _fail("key_missing")
        if hexkey is not None and self._key is not None and not hmac.compare_digest(hexkey, self._key):
            _fail("key_mismatch")                       # never silently re-key the store's existing tombstones
        doc = {f: st[f] for f in LEGACY_FIELDS}
        doc["schema"] = SCHEMA
        doc["key_check"] = _key_check(bytes.fromhex(hexkey)) if hexkey is not None else None
        body = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(body) > MAX_STATE_BYTES:
            _fail("store_full")
        if hexkey is not None and self._key is None:
            self._write_key(hexkey)                     # key before the state that pins it
            self._key = hexkey
        self._write_atomic(STATE_NAME, body)
        self.migrate = False
        if not needed:
            st.pop(KEY_FIELD, None)
            if self._key is not None:
                try:
                    self._unlink(KEY_NAME)
                except FileNotFoundError:
                    pass
                self._key = None
                self._fsync_dir()


def _strict_json(raw: bytes):
    def pairs(items):
        keys = [k for k, _ in items]
        if len(set(keys)) != len(keys):
            raise ValueError
        return dict(items)

    def const(_name):
        raise ValueError

    try:
        return json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=pairs, parse_constant=const)
    except (ValueError, RecursionError):
        return None


def _is_iso(value) -> bool:
    if not isinstance(value, str) or len(value) > ci.MAX_TIMESTAMP_CHARS:
        return False
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return False
    return dt.tzinfo is not None


def _validate_state(raw: bytes) -> dict:
    doc = _strict_json(raw)
    bad = ContextError("store_corrupt")
    if not isinstance(doc, dict) or doc.get("schema") not in (SCHEMA, LEGACY_SCHEMA) \
            or set(doc) != (STATE_FIELDS if doc["schema"] == SCHEMA else LEGACY_FIELDS):
        raise bad
    check = doc.get("key_check")
    if check is not None and not (isinstance(check, str) and len(check) == 64 and set(check) <= _HEX):
        raise bad
    if not isinstance(doc["enabled"], bool) or not isinstance(doc["sources"], list) \
            or len(doc["sources"]) > MAX_SOURCES or len(set(doc["sources"])) != len(doc["sources"]) \
            or not all(isinstance(s, str) and ci.SOURCE_NAME.fullmatch(s) for s in doc["sources"]):
        raise bad
    items, tombs, fb = doc["items"], doc["tombstones"], doc["feedback"]
    if not isinstance(items, dict) or not isinstance(tombs, dict) or not isinstance(fb, dict) or len(items) > ITEMS_CEILING:
        raise bad
    for k, item in items.items():
        src, _, ident = k.partition("/")
        if not ci.SOURCE_NAME.fullmatch(src) or not ci.CONTEXT_ID.fullmatch(ident) or not isinstance(item, dict) \
                or set(item) != ITEM_FIELDS or item["kind"] not in ci.KINDS or not isinstance(item["text"], str) \
                or len(item["text"]) > ci.MAX_TEXT_CHARS or not isinstance(item["digest"], str) \
                or not all(_is_iso(item[f]) for f in ("observed_at", "expires_at", "imported_at")):
            raise bad
    for src, entries in tombs.items():
        if not ci.SOURCE_NAME.fullmatch(src) or not isinstance(entries, dict) or len(entries) > MAX_TOMBSTONES \
                or not all(isinstance(h, str) and len(h) == 64 and set(h) <= _HEX and _is_iso(e)
                           for h, e in entries.items()):
            raise bad
    if doc["schema"] == SCHEMA and check is None and any(tombs.values()):
        raise bad                                       # tombstones whose key was never pinned
    for k, rec in fb.items():
        if k not in items or not isinstance(rec, dict) or set(rec) != FEEDBACK_FIELDS or not _is_iso(rec["last_at"]) \
                or not all(type(rec[label]) is int and 0 <= rec[label] <= 99 for label in FEEDBACK_LABELS):
            raise bad
    return doc


# ---------- lifecycle operations (pure on Store.state; callers save) ----------

def _expired_keys(state: dict, t: datetime) -> list:
    return [k for k, item in state["items"].items() if _when(item["expires_at"]) <= t]


def has_expired(state: dict, now: datetime) -> bool:
    """Whether :func:`purge_expired` would remove anything (read-only callers upgrade to a write session first)."""
    return bool(_expired_keys(state, _utc(now)))


def purge_expired(state: dict, now: datetime) -> int:
    """Drop expired items and their feedback. Returns the number of items removed.

    Tombstones are kept: they do not expire with the deleted item and are removed only by :func:`revoke`.
    """
    gone = _expired_keys(state, _utc(now))
    for k in gone:
        del state["items"][k]
        state["feedback"].pop(k, None)
    return len(gone)


def live_items(state: dict, now: datetime, source: str | None = None) -> list[tuple[str, dict]]:
    t = _utc(now)
    out = []
    for k in sorted(state["items"]):
        item = state["items"][k]
        if source is not None and k.partition("/")[0] != source:
            continue
        if _when(item["expires_at"]) > t:
            out.append((k, item))
    return out


def allow(state: dict, source: str) -> list:
    check_source(source)
    if source not in state["sources"]:
        if len(state["sources"]) >= MAX_SOURCES:
            _fail("too_many_sources")
        state["sources"] = sorted([*state["sources"], source])
    return state["sources"]


def revoke(state: dict, source: str) -> int:
    check_source(source)
    state["sources"] = [s for s in state["sources"] if s != source]
    gone = [k for k in state["items"] if k.partition("/")[0] == source]
    for k in gone:
        del state["items"][k]
        state["feedback"].pop(k, None)
    state["tombstones"].pop(source, None)
    return len(gone)


def valid_item_limit(value) -> bool:
    return type(value) is int and MAX_ITEMS <= value <= ITEMS_CEILING


def item_limit(workspace: Path) -> int:
    """``context_max_items`` from ``judge.json`` in the workspace: 500 (:data:`MAX_ITEMS`) when the file or the key is
    absent, and ``invalid_settings`` for an unreadable file or a value outside 500-2000. Nothing else in the file is
    read here (``ruby.judge`` checks the whole file); this module stays free of the router and the network.

    Bytes that are not UTF-8 are replaced, not refused: check-ins read the file in the computer's own encoding, so a
    file they accept (an accented name saved as "ANSI" on Windows) must not stop ``status`` and the imports."""
    try:
        doc = json.loads((Path(workspace) / "judge.json").read_text(encoding="utf-8", errors="replace"))
    except FileNotFoundError:
        return MAX_ITEMS
    except (OSError, ValueError, RecursionError):      # RecursionError: JSON nested too deeply to parse
        _fail("invalid_settings")
    if not isinstance(doc, dict):
        _fail("invalid_settings")
    value = doc.get("context_max_items", MAX_ITEMS)
    if not valid_item_limit(value):
        _fail("invalid_settings")
    return value


_KIND_PRIORITY = {"conversation": 1, "development": 1, "preference": 2, "commitment": 3}


def _evict_for_room(state: dict, incoming_kind: str) -> str | None:
    """Issue #46 ("room for what matters"): evict one item when full, without writing a deletion tombstone.

    Tier 1: items marked ``done`` or ``not_useful`` in feedback (``done`` first, then oldest ``observed_at``).
    Tier 2: if still full and ``incoming_kind`` has strictly higher priority than an unprotected (``useful == 0``)
            item, evict the oldest lowest-priority unprotected item from whichever source currently holds the most
            slots (preventing one noisy source from starving another source's ``commitment``).
    Returns the evicted key, or ``None`` if no item is eligible for eviction.
    """
    items = state["items"]
    fb = state["feedback"]

    # Tier 1: resolved ('done') or dismissed ('not_useful') items yield immediately
    done_cands = []
    for k, item in items.items():
        f = fb.get(k) or {}
        if f.get("done", 0) > 0:
            done_cands.append((0, _when(item["observed_at"]), k))
        elif f.get("not_useful", 0) > 0:
            done_cands.append((1, _when(item["observed_at"]), k))
    if done_cands:
        done_cands.sort()
        victim = done_cands[0][2]
        del items[victim]
        fb.pop(victim, None)
        return victim

    # Tier 2: higher-priority incoming item may evict an unprotected lower-priority item from the busiest source
    in_prio = _KIND_PRIORITY.get(incoming_kind, 1)
    source_counts: dict[str, int] = {}
    for k in items:
        src = k.split("/", 1)[0]
        source_counts[src] = source_counts.get(src, 0) + 1

    low_cands = []
    for k, item in items.items():
        f = fb.get(k) or {}
        if f.get("useful", 0) > 0:
            continue  # protect items the user explicitly marked useful
        prio = _KIND_PRIORITY.get(item.get("kind", "conversation"), 1)
        if prio < in_prio:
            src = k.split("/", 1)[0]
            # Prefer lowest priority, then busiest source (-count), then oldest observed_at
            low_cands.append((prio, -source_counts.get(src, 0), _when(item["observed_at"]), k))
    if low_cands:
        low_cands.sort()
        victim = low_cands[0][3]
        del items[victim]
        fb.pop(victim, None)
        return victim
    return None


def import_payload(state: dict, raw: bytes, *, source: str, now: datetime,
                   max_items: int = MAX_ITEMS) -> tuple[str, str]:
    """Validate and store one payload. Returns ``(result, key)``; refusals raise :class:`ContextError`.

    ``max_items`` only decides when a *new* item is refused ``store_full``. A store that already holds more is still
    read in full; it just takes no new item until there is room."""
    check_source(source)
    t = _utc(now)
    if not state["enabled"]:
        _fail("context_off")
    if source not in state["sources"]:
        _fail("source_not_allowed")
    if type(raw) is not bytes:
        _fail("invalid_payload:bytes")
    if not raw:
        _fail("empty_input")
    if len(raw) > ci.MAX_BYTES:
        _fail("too_large")
    try:
        doc = ci.parse_context(raw, source=source, now=t)
    except ValueError as exc:
        msg = str(exc)
        code = next((c for needle, c in _PARSE_CODES if needle in msg), "invalid")
        raise ContextError("invalid_payload:" + code) from None
    purge_expired(state, t)
    k = key(source, doc["id"])
    tombs = state["tombstones"].get(source, {})
    if tombs and _tomb(state, source, doc["id"]) in tombs:
        _fail("deleted")
    old = state["items"].get(k)
    if old is None and len(tombs) >= MAX_TOMBSTONES:
        _fail("tombstones_full")      # a deletion past the bound is untracked: refuse rather than maybe re-import it
    digest = hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    if old is not None and old["digest"] == digest:
        return "unchanged", k
    if old is not None and _when(doc["observed_at"]) < _when(old["observed_at"]):
        _fail("stale")
    if old is None and len(state["items"]) >= max_items:
        if _evict_for_room(state, doc["kind"]) is None:
            _fail("store_full")
    state["items"][k] = {"kind": doc["kind"], "text": doc["text"], "observed_at": doc["observed_at"],
                         "expires_at": doc["expires_at"], "imported_at": t.isoformat(), "digest": digest}
    return ("replaced" if old is not None else "stored"), k


def delete(state: dict, source: str, ident: str, now: datetime) -> str:
    check_source(source)
    check_id(ident)
    t = _utc(now)
    k = key(source, ident)
    if k not in state["items"]:
        state["feedback"].pop(k, None)
        return "absent"
    full = len(state["tombstones"].get(source, {})) >= MAX_TOMBSTONES
    tomb = None if full else _tomb(state, source, ident, create=True)   # a missing key refuses before any change
    del state["items"][k]
    state["feedback"].pop(k, None)
    if tomb is not None:
        state["tombstones"].setdefault(source, {})[tomb] = t.isoformat()   # keyed; deletion time only
    # At the bound the item is still removed; import_payload then refuses every id not already stored.
    return "deleted"
