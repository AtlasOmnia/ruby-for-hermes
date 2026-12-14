"""Platform file primitives for Ruby's Controls and Ideas stores (:mod:`ruby.controls`, :mod:`ruby.ideas`).

POSIX keeps the exact calls those modules made before: ``os.open`` with ``O_NOFOLLOW``, ``fcntl.flock``,
``os.replace`` plus a directory ``fsync``, ``os.path.samestat`` of ``fstat``/``lstat``. Windows gets native
equivalents, never a weaker substitute:

* **No-follow open**: ``CreateFileW`` with ``FILE_FLAG_OPEN_REPARSE_POINT`` opens a symlink, junction or any other
  reparse point *itself*; the handle is then refused unless it is a plain on-disk file (no reparse attribute, not a
  directory, ``GetFileType == FILE_TYPE_DISK``). Refusals raise :data:`UnsafePathError` (an ``OSError`` with
  ``errno.ELOOP``, the code POSIX ``O_NOFOLLOW`` gives). Handles share read/write/delete like POSIX descriptors.
* **Locks**: ``LockFileEx`` on byte 0, length 1 (the range Hermes' ``msvcrt.locking`` takes on ``cron/.jobs.lock``), so
  shared/exclusive contention is real against Ruby and against Hermes. Contention on a non-blocking request raises
  ``BlockingIOError`` like ``flock(LOCK_NB)``. Unlock is explicit (``UnlockFileEx``) before the handle closes.
* **Binary descriptors**: the CRT descriptor wrapping the handle is opened ``O_BINARY``, so ``os.read``/``os.write``
  never translate CR/LF or stop at Ctrl-Z.
* **Atomic replace**: ``MoveFileExW(MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)``: the same-volume atomic
  rename ``os.replace`` does, and it returns only after the rename is on disk (Windows cannot open a directory to
  ``fsync`` it). :func:`sync_dir` then only re-verifies that the directory is a real one. A target held open without
  ``FILE_SHARE_DELETE`` (a reader, an indexer, an antivirus scan) fails the rename with a sharing/access/lock error;
  the rename is retried for a bounded time (:data:`_REPLACE_RETRY_DELAYS`, under 1 s in total) and then raised, with
  both files left as they were.
* **Long paths**: a path at or beyond ``MAX_PATH`` is refused with ``ENAMETOOLONG`` *before* anything is created when
  this process cannot use long paths (:func:`check_path_length`); with long paths enabled (``LongPathsEnabled`` and a
  long-path-aware ``python.exe``) it is used as is.
* **Identity**: :func:`same_file` compares ``FILE_ID_INFO`` (volume serial + 128-bit file id) of the open handle with
  the path opened without following; a reparse point at the path is never the same file.
* **Links**: :func:`is_link_stat` treats any reparse attribute (symlink, junction, mount point, cloud placeholder) as
  a link. ``os.lstat`` reports a junction as a directory, so ``S_ISDIR`` alone is not enough on Windows.
* **Process liveness**: :func:`windows_pid_exists` is ``OpenProcess`` + ``WaitForSingleObject`` (Hermes'
  ``win32_pid_exists``); ``os.kill(pid, 0)`` is never used on Windows (it signals the console group).

Only ``posix`` and ``nt`` are supported; any other platform fails at import (``fcntl`` missing), as before.
"""
from __future__ import annotations

import errno
import os
import stat
import time

IS_WINDOWS = os.name == "nt"

if IS_WINDOWS:
    import ctypes
    import msvcrt
    from ctypes import wintypes
    fcntl = None
else:
    import fcntl
    msvcrt = None

__all__ = ["IS_WINDOWS", "UnsafePathError", "fcntl", "msvcrt", "open_file", "lock", "unlock", "replace", "sync_dir",
           "same_file", "is_link_stat", "is_dir_stat", "is_reg_stat", "is_link", "windows_pid_exists",
           "check_path_length"]


class UnsafePathError(OSError):
    """A path that must not be opened or trusted: a link, junction or other reparse point, a directory where a
    file is expected, or a device. ``errno`` is ``ELOOP`` so ``O_NOFOLLOW`` callers map it the same way."""


def _unsafe(path) -> UnsafePathError:
    return UnsafePathError(errno.ELOOP, "unsafe path", os.fspath(path))


# ---------------------------------------------------------------- stat predicates (no I/O)

def is_link_stat(st) -> bool:
    """``lstat`` result names a link. POSIX: ``S_ISLNK``. Windows: also any reparse point (junctions included)."""
    if stat.S_ISLNK(st.st_mode):
        return True
    return IS_WINDOWS and bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def is_dir_stat(st) -> bool:
    return stat.S_ISDIR(st.st_mode) and not is_link_stat(st)


def is_reg_stat(st) -> bool:
    return stat.S_ISREG(st.st_mode) and not is_link_stat(st)


def is_link(path) -> bool:
    """POSIX: ``os.path.islink`` (unchanged). Windows: a reparse point at ``path``; an unreadable entry counts as a
    link (fail closed); a missing one does not."""
    if not IS_WINDOWS:
        return os.path.islink(path)
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return is_link_stat(st)


# ---------------------------------------------------------------- Windows API (kernel32, private prototypes)

if IS_WINDOWS:
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)   # own instance: never alters ctypes.windll prototypes

    class _OVERLAPPED(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                    ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]

    class _FILE_ATTRIBUTE_TAG_INFO(ctypes.Structure):
        _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]

    class _FILE_ID_INFO(ctypes.Structure):
        _fields_ = [("VolumeSerialNumber", ctypes.c_ulonglong), ("FileId", ctypes.c_ubyte * 16)]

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
    _LockFileEx = _proto("LockFileEx", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                         wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_OVERLAPPED))
    _UnlockFileEx = _proto("UnlockFileEx", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                           wintypes.DWORD, ctypes.POINTER(_OVERLAPPED))
    _MoveFileExW = _proto("MoveFileExW", wintypes.BOOL, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD)
    _OpenProcess = _proto("OpenProcess", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _WaitForSingleObject = _proto("WaitForSingleObject", wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)

    _INVALID_HANDLE = wintypes.HANDLE(-1).value

    def _long_paths_enabled() -> bool:
        # Per process, fixed at start: LongPathsEnabled plus a long-path-aware executable manifest.
        try:
            fn = ctypes.WinDLL("ntdll").RtlAreLongPathsEnabled   # own instance: never alters ctypes.windll
        except (OSError, AttributeError):
            return False
        fn.restype, fn.argtypes = ctypes.c_ubyte, ()
        return bool(fn())

    _LONG_PATHS = _long_paths_enabled()
else:
    _LONG_PATHS = True                                 # POSIX has no MAX_PATH limit to work around

_GENERIC_READ, _GENERIC_WRITE, _FILE_READ_ATTRIBUTES = 0x80000000, 0x40000000, 0x80
_SHARE_ALL = 0x1 | 0x2 | 0x4                       # FILE_SHARE_READ | WRITE | DELETE (POSIX-like descriptors)
_CREATE_NEW, _OPEN_EXISTING, _OPEN_ALWAYS = 1, 3, 4
_FILE_ATTRIBUTE_NORMAL, _FILE_ATTRIBUTE_DIRECTORY, _FILE_ATTRIBUTE_REPARSE_POINT = 0x80, 0x10, 0x400
_FILE_FLAG_OPEN_REPARSE_POINT, _FILE_FLAG_BACKUP_SEMANTICS = 0x00200000, 0x02000000
_FILE_TYPE_DISK = 1
_FileAttributeTagInfo, _FileIdInfo = 9, 18
_LOCKFILE_FAIL_IMMEDIATELY, _LOCKFILE_EXCLUSIVE_LOCK = 0x1, 0x2
_MOVEFILE_REPLACE_EXISTING, _MOVEFILE_WRITE_THROUGH = 0x1, 0x8
_ERROR_ACCESS_DENIED, _ERROR_LOCK_VIOLATION = 5, 33
_REPLACE_BUSY = frozenset({5, 32, 33})            # ACCESS_DENIED (open without share-delete), SHARING_ / LOCK_VIOLATION
_REPLACE_RETRY_DELAYS = (0.01, 0.02, 0.05, 0.1, 0.15, 0.25, 0.25)   # 8 attempts, 0.83 s of waiting at most
_MAX_PATH, _MAX_DIR = 260, 248                     # including the NUL; CreateDirectoryW leaves 12 for an 8.3 name
_ABSENT_OR_EXISTS = frozenset({2, 3, 80, 183})     # FILE/PATH_NOT_FOUND, FILE_EXISTS, ALREADY_EXISTS: errno as-is
_PROCESS_QUERY_LIMITED_INFORMATION, _SYNCHRONIZE, _WAIT_TIMEOUT = 0x1000, 0x00100000, 0x00000102


def _winerr(code: int, path=None) -> OSError:
    # OSError(None, msg, filename, winerror) maps winerror to errno and the matching subclass (FileNotFoundError, ...).
    return OSError(None, ctypes.FormatError(code).strip(), None if path is None else os.fspath(path), code)


def _attributes(handle) -> int:
    info = _FILE_ATTRIBUTE_TAG_INFO()
    if not _GetFileInformationByHandleEx(handle, _FileAttributeTagInfo, ctypes.byref(info), ctypes.sizeof(info)):
        raise _winerr(ctypes.get_last_error())
    return info.FileAttributes


def _file_id(handle) -> tuple[int, bytes]:
    info = _FILE_ID_INFO()
    if not _GetFileInformationByHandleEx(handle, _FileIdInfo, ctypes.byref(info), ctypes.sizeof(info)):
        raise _winerr(ctypes.get_last_error())
    return info.VolumeSerialNumber, bytes(info.FileId)


def _open_entry(path, access: int, disposition: int, flags: int):
    handle = _CreateFileW(os.fspath(path), access, _SHARE_ALL, None, disposition, flags, None)
    if handle is None or handle == _INVALID_HANDLE:
        code = ctypes.get_last_error()
        if code not in _ABSENT_OR_EXISTS:
            # A directory, or a junction to one, refuses a non-backup-semantics open (ACCESS_DENIED): name it.
            try:
                st = os.lstat(path)
            except OSError:
                st = None
            if st is not None and (is_link_stat(st) or stat.S_ISDIR(st.st_mode)):
                raise _unsafe(path) from None
        raise _winerr(code, path)
    return handle


def _win_open(path, flags: int) -> int:
    check_path_length(path)
    known = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_BINARY | os.O_NOINHERIT
    if flags & ~known or (flags & os.O_EXCL and not flags & os.O_CREAT):
        raise ValueError("unsupported open flags")
    acc = flags & (os.O_WRONLY | os.O_RDWR)
    # FILE_READ_ATTRIBUTES: the post-open type check needs it, and GENERIC_WRITE alone does not grant it.
    access = _FILE_READ_ATTRIBUTES | {0: _GENERIC_READ, os.O_WRONLY: _GENERIC_WRITE,
                                      os.O_RDWR: _GENERIC_READ | _GENERIC_WRITE}[acc]
    if flags & os.O_CREAT:
        disposition = _CREATE_NEW if flags & os.O_EXCL else _OPEN_ALWAYS
    else:
        disposition = _OPEN_EXISTING
    handle = _open_entry(path, access, disposition, _FILE_ATTRIBUTE_NORMAL | _FILE_FLAG_OPEN_REPARSE_POINT)
    try:
        if (_GetFileType(handle) != _FILE_TYPE_DISK
                or _attributes(handle) & (_FILE_ATTRIBUTE_REPARSE_POINT | _FILE_ATTRIBUTE_DIRECTORY)):
            raise _unsafe(path)
        return msvcrt.open_osfhandle(handle, os.O_BINARY)   # binary CRT descriptor; access comes from the handle
    except BaseException:
        _CloseHandle(handle)
        raise


# ---------------------------------------------------------------- public primitives

def open_file(path, flags: int, mode: int = 0o600, *, nofollow: bool = True) -> int:
    """Open a regular file -> fd. POSIX: ``os.open(path, flags | O_NOFOLLOW, mode)`` (``nofollow=False`` omits
    ``O_NOFOLLOW``, for callers that relied on ``O_CREAT | O_EXCL`` alone). Windows: always no-follow, refuses any
    reparse point, directory or device with :class:`UnsafePathError`; supports ``O_RDONLY | O_WRONLY | O_RDWR``,
    ``O_CREAT``, ``O_EXCL`` only (anything else is a ``ValueError``); ``mode`` bits do not apply (ACLs inherit)."""
    if not IS_WINDOWS:
        return os.open(path, flags | (os.O_NOFOLLOW if nofollow else 0), mode)
    return _win_open(path, flags)


def _fd(f) -> int:
    return f if isinstance(f, int) else f.fileno()


def lock(f, *, exclusive: bool, blocking: bool) -> None:
    """Advisory whole-file lock. POSIX: ``flock``. Windows: ``LockFileEx`` byte 0..1. A non-blocking request that
    conflicts raises ``BlockingIOError`` on both."""
    if not IS_WINDOWS:
        fcntl.flock(f, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | (0 if blocking else fcntl.LOCK_NB))
        return
    flags = (_LOCKFILE_EXCLUSIVE_LOCK if exclusive else 0) | (0 if blocking else _LOCKFILE_FAIL_IMMEDIATELY)
    overlapped = _OVERLAPPED()
    if not _LockFileEx(msvcrt.get_osfhandle(_fd(f)), flags, 0, 1, 0, ctypes.byref(overlapped)):
        code = ctypes.get_last_error()
        if code == _ERROR_LOCK_VIOLATION and not blocking:
            raise BlockingIOError(errno.EAGAIN, "lock held by another handle")
        raise _winerr(code)


def unlock(f) -> None:
    """POSIX: ``flock(LOCK_UN)``. Windows: ``UnlockFileEx`` of the range :func:`lock` (or ``msvcrt.locking`` at
    offset 0, length 1) took; raises if it was not held."""
    if not IS_WINDOWS:
        fcntl.flock(f, fcntl.LOCK_UN)
        return
    overlapped = _OVERLAPPED()
    if not _UnlockFileEx(msvcrt.get_osfhandle(_fd(f)), 0, 1, 0, ctypes.byref(overlapped)):
        raise _winerr(ctypes.get_last_error())


def check_path_length(path, reserve: int = 0) -> None:
    """Windows without long-path support: raise ``OSError(ENAMETOOLONG)`` for a path whose full form, plus
    ``reserve`` characters (a temp name a writer will create beside it), reaches ``MAX_PATH``, or whose directory
    could not be created. Call it before creating anything, so the refusal never leaves a partial write. POSIX,
    long-path-enabled Windows and explicit ``\\\\?\\`` paths: no-op."""
    if not IS_WINDOWS or _LONG_PATHS:
        return
    full = os.path.abspath(os.fspath(path))
    if full.startswith("\\\\?\\"):
        return
    if len(full) + reserve >= _MAX_PATH or len(os.path.dirname(full)) >= _MAX_DIR:
        raise OSError(errno.ENAMETOOLONG, "path too long for Windows MAX_PATH and long paths are not enabled for "
                      "this process (enable LongPathsEnabled or use a shorter data directory)", full)


def replace(src, dst) -> None:
    """Atomic same-directory replace. POSIX: ``os.replace``. Windows: write-through ``MoveFileExW``, retried for a
    bounded time while the target or source is held open by someone else; then the last error is raised (a
    ``PermissionError``) and both files are untouched."""
    if not IS_WINDOWS:
        os.replace(src, dst)
        return
    check_path_length(src)
    check_path_length(dst)
    for delay in (*_REPLACE_RETRY_DELAYS, None):
        if _MoveFileExW(os.fspath(src), os.fspath(dst), _MOVEFILE_REPLACE_EXISTING | _MOVEFILE_WRITE_THROUGH):
            return
        code = ctypes.get_last_error()
        if delay is None or code not in _REPLACE_BUSY:
            raise _winerr(code, dst)
        time.sleep(delay)


def sync_dir(path, *, nofollow: bool) -> None:
    """Make a completed :func:`replace` durable. POSIX: ``fsync`` of the directory opened ``O_RDONLY`` (plus
    ``O_DIRECTORY | O_NOFOLLOW`` when ``nofollow``). Windows: the write-through rename already is; refuse a
    directory that is no longer a real one (reparse point, file, missing)."""
    if not IS_WINDOWS:
        dfd = os.open(path, os.O_RDONLY | ((os.O_DIRECTORY | os.O_NOFOLLOW) if nofollow else 0))
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
        return
    if not is_dir_stat(os.lstat(path)):
        raise _unsafe(path)


def same_file(f, path) -> bool:
    """The open file ``f`` is still the entry at ``path`` (not followed). POSIX: ``samestat(fstat, lstat)``."""
    if not IS_WINDOWS:
        return os.path.samestat(os.fstat(_fd(f)), os.lstat(path))
    handle = _open_entry(path, _FILE_READ_ATTRIBUTES, _OPEN_EXISTING,
                         _FILE_FLAG_OPEN_REPARSE_POINT | _FILE_FLAG_BACKUP_SEMANTICS)
    try:
        if _attributes(handle) & _FILE_ATTRIBUTE_REPARSE_POINT:
            return False
        return _file_id(handle) == _file_id(msvcrt.get_osfhandle(_fd(f)))
    finally:
        _CloseHandle(handle)


def windows_pid_exists(pid: int) -> bool:
    """Hermes ``win32_pid_exists``: ``OpenProcess`` + ``WaitForSingleObject(0)``. ACCESS_DENIED means it exists;
    any other failure is *not* proof of life (False)."""
    if not IS_WINDOWS:
        raise OSError(errno.ENOSYS, "windows_pid_exists is Windows-only")
    try:
        handle = _OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE, False, int(pid))
        if not handle:
            return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
        try:
            return _WaitForSingleObject(handle, 0) == _WAIT_TIMEOUT
        finally:
            _CloseHandle(handle)
    except (OSError, AttributeError, ValueError, OverflowError, ctypes.ArgumentError):
        return False
