"""Owner-only checks for private Ruby state (mission ledger and artifacts, issuer state, any private tree).

Nothing here ever repairs a path: an unsafe entry raises :class:`UnsafeStorage` with a stable, content-free
``code`` and is left exactly as found. Every check refuses links of any kind (symlinks, junctions, mount points
and other reparse points) at the checked entry; ancestors above the checked entry are the caller's choice.

Codes: ``missing`` (a directory that must exist does not), ``unsafe_link``, ``unsafe_type``, ``unsafe_owner``,
``unsafe_permissions``, ``unsafe_links`` (a file with more than one hard link), ``unsafe_acl``,
``unsupported_filesystem``, ``unverifiable`` (the security information could not be read) and ``too_large``.

``private=True`` means only this user may have any access; ``private=False`` (a workspace that contains private
state) means nobody else may write, rename, delete or change ownership or permissions.

* **POSIX**: the entry is ``lstat``-ed (link, type, owner, mode, link count), then opened no-follow and the open
  descriptor must be the same entry (a swap is ``unsafe_link``). Private means no group/other bits; otherwise no
  group/other write bit. Linux POSIX ACLs need no extra read: with named entries the group bits are the ACL mask,
  so a private mode leaves them ineffective.
* **macOS**: extended ACLs (``chmod +a``) grant access independently of the mode bits, so the descriptor's
  ``ACL_TYPE_EXTENDED`` ACL is read with libc ``acl_get_fd_np``. Private: any *allow* entry is ``unsafe_acl``
  (deny entries only take access away). Otherwise: an allow entry with any write-type right is ``unsafe_acl``.
* **Windows**: the entry is opened with ``FILE_FLAG_OPEN_REPARSE_POINT`` (never followed) and checked on that
  handle: no reparse attribute, the expected kind, a disk file, a volume with persistent ACLs (FAT/exFAT are
  ``unsupported_filesystem``), one hard link for files, and the owner and DACL from ``GetKernelObjectSecurity``,
  parsed here from the self-relative security descriptor. The owner must be this user (the token user or the
  token's default owner). The DACL must be present (a NULL DACL grants everyone everything). Allow entries may name
  only this user, ``SYSTEM``, ``BUILTIN\\Administrators``, ``OWNER RIGHTS`` and ``CREATOR OWNER`` (the principals
  CPython's own ``os.mkdir(path, 0o700)`` grants); private refuses any other allow entry, otherwise only one with a
  write-type right. Object, callback and compound allow entries are not evaluated and are refused. Deny entries are
  ignored (they only take access away).
* :func:`make_private_dir` creates a directory owner-only: POSIX ``mkdir(0o700)``; Windows ``CreateDirectoryW``
  with an explicit protected DACL (this user, ``SYSTEM``, ``Administrators``; inherited by new files) and this user
  as owner, so the result never depends on the parent's inheritable ACL or the Python version.

Only the standard library and :mod:`ruby.win_io` are used. ``ctypes`` is loaded only on Windows and macOS, for the
calls above (own ``WinDLL``/``CDLL`` instances with private prototypes; global ``ctypes`` prototypes are untouched).
"""
from __future__ import annotations

import errno
import os
import stat
import struct
import sys

from .. import win_io

IS_WINDOWS = win_io.IS_WINDOWS
IS_DARWIN = sys.platform == "darwin"

__all__ = ["UnsafeStorage", "check_dir", "check_file", "check_fd", "check_tree", "make_private_dir",
           "read_private_file", "parse_security_descriptor", "build_security_descriptor", "private_dir_descriptor",
           "evaluate_windows", "evaluate_darwin", "sid_to_bytes", "TRUSTED_SIDS"]


class UnsafeStorage(Exception):
    """A private path was refused. ``code`` is stable and content-free; nothing was changed."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------- Windows security descriptors (pure, testable)

SYSTEM, ADMINISTRATORS, OWNER_RIGHTS, CREATOR_OWNER = "S-1-5-18", "S-1-5-32-544", "S-1-3-4", "S-1-3-0"
TRUSTED_SIDS = frozenset({SYSTEM, ADMINISTRATORS, OWNER_RIGHTS, CREATOR_OWNER})

_SE_DACL_PRESENT, _SE_DACL_PROTECTED, _SE_SELF_RELATIVE = 0x0004, 0x1000, 0x8000
_ACCESS_ALLOWED, _ACCESS_DENIED = 0x0, 0x1
_DENY_TYPES = frozenset({0x1, 0x6, 0xA, 0xC})      # ACCESS_DENIED, _DENIED_OBJECT, _CALLBACK, _CALLBACK_OBJECT
_OICI = 0x1 | 0x2                                   # OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE
FILE_ALL_ACCESS = 0x001F01FF
# FILE_WRITE_DATA/ADD_FILE, FILE_APPEND_DATA/ADD_SUBDIRECTORY, FILE_WRITE_EA, FILE_DELETE_CHILD,
# FILE_WRITE_ATTRIBUTES, DELETE, WRITE_DAC, WRITE_OWNER, MAXIMUM_ALLOWED, GENERIC_ALL, GENERIC_WRITE
WINDOWS_WRITE_RIGHTS = (0x2 | 0x4 | 0x10 | 0x40 | 0x100 | 0x10000 | 0x40000 | 0x80000 | 0x02000000 | 0x10000000
                        | 0x40000000)


def _sid_at(blob: bytes, offset: int, end: int) -> tuple[str, int]:
    if offset < 0 or offset + 8 > end:
        raise ValueError("sid bounds")
    revision, count = blob[offset], blob[offset + 1]
    size = 8 + 4 * count
    if revision != 1 or count > 15 or offset + size > end:
        raise ValueError("sid shape")
    authority = int.from_bytes(blob[offset + 2:offset + 8], "big")
    subs = struct.unpack_from("<%dI" % count, blob, offset + 8)
    text = "S-1-" + (str(authority) if authority < 2 ** 32 else "0x%012X" % authority)
    return text + "".join("-%d" % s for s in subs), size


def sid_to_bytes(sid: str) -> bytes:
    """``S-1-...`` string -> binary SID (inverse of the parser; decimal authority only)."""
    parts = sid.split("-")
    if len(parts) < 3 or parts[0] != "S" or parts[1] != "1":
        raise ValueError("sid text")
    authority, subs = int(parts[2]), [int(p) for p in parts[3:]]
    if not 0 <= authority < 2 ** 48 or len(subs) > 15 or any(not 0 <= s < 2 ** 32 for s in subs):
        raise ValueError("sid range")
    return bytes([1, len(subs)]) + authority.to_bytes(6, "big") + struct.pack("<%dI" % len(subs), *subs)


def parse_security_descriptor(blob: bytes) -> tuple[str | None, list | None]:
    """Self-relative security descriptor -> (owner SID or None, DACL entries or None for a NULL/absent DACL).

    Each entry is ``(ace_type, ace_flags, mask, sid)``; ``mask``/``sid`` are ``None`` for entry types this module
    does not interpret. Any malformed structure raises ``ValueError``."""
    blob = bytes(blob)
    if len(blob) < 20:
        raise ValueError("descriptor size")
    revision, _sbz, control, o_owner, _o_group, _o_sacl, o_dacl = struct.unpack_from("<BBHIIII", blob, 0)
    if revision != 1 or not control & _SE_SELF_RELATIVE:
        raise ValueError("descriptor revision")
    owner = _sid_at(blob, o_owner, len(blob))[0] if o_owner else None
    if not control & _SE_DACL_PRESENT or not o_dacl:
        return owner, None
    if o_dacl + 8 > len(blob):
        raise ValueError("acl bounds")
    acl_revision, _s1, acl_size, count, _s2 = struct.unpack_from("<BBHHH", blob, o_dacl)
    end = o_dacl + acl_size
    if acl_revision not in (2, 4) or acl_size < 8 or end > len(blob):
        raise ValueError("acl shape")
    pos, entries = o_dacl + 8, []
    for _ in range(count):
        if pos + 4 > end:
            raise ValueError("ace bounds")
        ace_type, flags, size = struct.unpack_from("<BBH", blob, pos)
        if size < 4 or pos + size > end:
            raise ValueError("ace size")
        mask = sid = None
        if ace_type in (_ACCESS_ALLOWED, _ACCESS_DENIED):
            if size < 16:
                raise ValueError("ace size")
            mask = struct.unpack_from("<I", blob, pos + 4)[0]
            sid, sid_size = _sid_at(blob, pos + 8, pos + size)
            if 8 + sid_size > size:
                raise ValueError("ace sid")
        entries.append((ace_type, flags, mask, sid))
        pos += size
    return owner, entries


def build_security_descriptor(owner: str, entries, *, protected: bool = True) -> bytes:
    """Self-relative descriptor with ``owner`` and a DACL of ``(ace_type, flags, mask, sid)`` allow/deny entries."""
    owner_b = sid_to_bytes(owner)
    aces = b""
    for ace_type, flags, mask, sid in entries:
        if ace_type not in (_ACCESS_ALLOWED, _ACCESS_DENIED):
            raise ValueError("ace type")
        sid_b = sid_to_bytes(sid)
        aces += struct.pack("<BBHI", ace_type, flags, 8 + len(sid_b), mask) + sid_b
    acl = struct.pack("<BBHHH", 2, 0, 8 + len(aces), len(entries), 0) + aces
    control = _SE_SELF_RELATIVE | _SE_DACL_PRESENT | (_SE_DACL_PROTECTED if protected else 0)
    o_owner = 20
    o_dacl = o_owner + len(owner_b)
    return struct.pack("<BBHIIII", 1, 0, control, o_owner, 0, 0, o_dacl) + owner_b + acl


def private_dir_descriptor(user_sid: str) -> bytes:
    """Owner ``user_sid``; protected DACL: full control for this user, SYSTEM and Administrators, inherited by
    new files and directories."""
    return build_security_descriptor(user_sid, [(_ACCESS_ALLOWED, _OICI, FILE_ALL_ACCESS, sid)
                                                for sid in (user_sid, SYSTEM, ADMINISTRATORS)])


def evaluate_windows(owner: str | None, entries: list | None, *, owners, private: bool) -> str | None:
    """Refusal code for a parsed descriptor, or ``None`` when it is owner-only (``private``) / not writable by
    anyone else. ``owners`` are this process's acceptable owner SIDs."""
    owners = frozenset(owners)
    if owner is None or owner not in owners:
        return "unsafe_owner"
    if entries is None:
        return "unsafe_acl"                      # NULL DACL: full access for everyone
    trusted = TRUSTED_SIDS | owners
    for ace_type, _flags, mask, sid in entries:
        if ace_type in _DENY_TYPES:
            continue
        if ace_type != _ACCESS_ALLOWED or mask is None or sid is None:
            return "unsafe_acl"                  # object / callback / compound allow: not evaluated, fail closed
        if sid in trusted or not mask:
            continue
        if private or mask & WINDOWS_WRITE_RIGHTS:
            return "unsafe_acl"
    return None


# ---------------------------------------------------------------- macOS extended ACL evaluation (pure, testable)

_ACL_EXTENDED_ALLOW, _ACL_EXTENDED_DENY = 1, 2
# WRITE_DATA/ADD_FILE, DELETE, APPEND_DATA/ADD_SUBDIRECTORY, DELETE_CHILD, WRITE_ATTRIBUTES, WRITE_EXTATTRIBUTES,
# WRITE_SECURITY, CHANGE_OWNER
DARWIN_WRITE_RIGHTS = (1 << 2) | (1 << 4) | (1 << 5) | (1 << 6) | (1 << 8) | (1 << 10) | (1 << 12) | (1 << 13)
_DARWIN_PERMS = (1 << 1, 1 << 2, 1 << 3, 1 << 4, 1 << 5, 1 << 6, 1 << 7, 1 << 8, 1 << 9, 1 << 10, 1 << 11, 1 << 12,
                 1 << 13, 1 << 20)


def evaluate_darwin(entries, *, private: bool) -> str | None:
    """``entries`` = [(tag, permission bits)] of an extended ACL -> refusal code or ``None``."""
    for tag, perms in entries:
        if tag == _ACL_EXTENDED_DENY:
            continue
        if tag != _ACL_EXTENDED_ALLOW:
            return "unsafe_acl"
        if private or perms & DARWIN_WRITE_RIGHTS:
            return "unsafe_acl"
    return None


# ---------------------------------------------------------------- native bindings

if IS_WINDOWS:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)       # own instances: ctypes.windll is never altered
    _adv = ctypes.WinDLL("advapi32", use_last_error=True)

    class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
        _fields_ = [("dwFileAttributes", wintypes.DWORD), ("ftCreationTime", wintypes.FILETIME),
                    ("ftLastAccessTime", wintypes.FILETIME), ("ftLastWriteTime", wintypes.FILETIME),
                    ("dwVolumeSerialNumber", wintypes.DWORD), ("nFileSizeHigh", wintypes.DWORD),
                    ("nFileSizeLow", wintypes.DWORD), ("nNumberOfLinks", wintypes.DWORD),
                    ("nFileIndexHigh", wintypes.DWORD), ("nFileIndexLow", wintypes.DWORD)]

    class _SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", wintypes.LPVOID),
                    ("bInheritHandle", wintypes.BOOL)]

    def _proto(dll, name, restype, *argtypes):
        fn = getattr(dll, name)
        fn.restype, fn.argtypes = restype, argtypes
        return fn

    _CreateFileW = _proto(_k32, "CreateFileW", wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                          wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    _CloseHandle = _proto(_k32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
    _GetFileType = _proto(_k32, "GetFileType", wintypes.DWORD, wintypes.HANDLE)
    _GetFileInformationByHandle = _proto(_k32, "GetFileInformationByHandle", wintypes.BOOL, wintypes.HANDLE,
                                         ctypes.POINTER(_BY_HANDLE_FILE_INFORMATION))
    _GetVolumeInformationByHandleW = _proto(_k32, "GetVolumeInformationByHandleW", wintypes.BOOL, wintypes.HANDLE,
                                            wintypes.LPWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
                                            wintypes.LPWSTR, wintypes.DWORD)
    _CreateDirectoryW = _proto(_k32, "CreateDirectoryW", wintypes.BOOL, wintypes.LPCWSTR,
                               ctypes.POINTER(_SECURITY_ATTRIBUTES))
    _GetCurrentProcess = _proto(_k32, "GetCurrentProcess", wintypes.HANDLE)
    _OpenProcessToken = _proto(_adv, "OpenProcessToken", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD,
                               ctypes.POINTER(wintypes.HANDLE))
    _GetTokenInformation = _proto(_adv, "GetTokenInformation", wintypes.BOOL, wintypes.HANDLE, ctypes.c_int,
                                  wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    _GetLengthSid = _proto(_adv, "GetLengthSid", wintypes.DWORD, wintypes.LPVOID)
    _GetKernelObjectSecurity = _proto(_adv, "GetKernelObjectSecurity", wintypes.BOOL, wintypes.HANDLE,
                                      wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                      ctypes.POINTER(wintypes.DWORD))
    _INVALID_HANDLE = wintypes.HANDLE(-1).value

_READ_CONTROL, _FILE_READ_ATTRIBUTES = 0x00020000, 0x80
_SHARE_ALL = 0x1 | 0x2 | 0x4
_OPEN_EXISTING = 3
_FILE_FLAG_OPEN_REPARSE_POINT, _FILE_FLAG_BACKUP_SEMANTICS = 0x00200000, 0x02000000
_ATTR_DIRECTORY, _ATTR_REPARSE = 0x10, 0x400
_FILE_TYPE_DISK = 1
_FILE_PERSISTENT_ACLS = 0x8
_OWNER_DACL = 0x1 | 0x4                       # OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
_TOKEN_QUERY, _TOKEN_USER, _TOKEN_OWNER = 0x8, 1, 4
_ERROR_INSUFFICIENT_BUFFER, _ERROR_ALREADY_EXISTS = 122, 183
_WIN_TOKEN: tuple | None = None


def _win_token() -> tuple:
    """(token user SID, acceptable owner SIDs = token user and default owner), cached: the token does not change."""
    global _WIN_TOKEN
    if _WIN_TOKEN is None:
        token = wintypes.HANDLE()
        if not _OpenProcessToken(_GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
            raise UnsafeStorage("unverifiable")
        try:
            sids = []
            for klass in (_TOKEN_USER, _TOKEN_OWNER):
                need = wintypes.DWORD(0)
                _GetTokenInformation(token, klass, None, 0, ctypes.byref(need))
                buf = ctypes.create_string_buffer(max(need.value, 1))
                if not _GetTokenInformation(token, klass, buf, need, ctypes.byref(need)):
                    raise UnsafeStorage("unverifiable")
                psid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]   # TOKEN_USER/TOKEN_OWNER: SID first
                raw = ctypes.string_at(psid, _GetLengthSid(psid))
                sids.append(_sid_at(raw, 0, len(raw))[0])
        finally:
            _CloseHandle(token)
        _WIN_TOKEN = (sids[0], frozenset(sids))
    return _WIN_TOKEN


def _win_descriptor(handle) -> bytes:
    need = wintypes.DWORD(0)
    _GetKernelObjectSecurity(handle, _OWNER_DACL, None, 0, ctypes.byref(need))
    if ctypes.get_last_error() != _ERROR_INSUFFICIENT_BUFFER or not need.value:
        raise UnsafeStorage("unverifiable")
    buf = ctypes.create_string_buffer(need.value)
    if not _GetKernelObjectSecurity(handle, _OWNER_DACL, buf, need, ctypes.byref(need)):
        raise UnsafeStorage("unverifiable")
    return buf.raw[:need.value]


def _win_fs_flags(handle) -> int:
    flags = wintypes.DWORD(0)
    if not _GetVolumeInformationByHandleW(handle, None, 0, None, None, ctypes.byref(flags), None, 0):
        raise UnsafeStorage("unverifiable")
    return flags.value


def _win_check_handle(handle, *, directory: bool, private: bool) -> None:
    info = _BY_HANDLE_FILE_INFORMATION()
    if not _GetFileInformationByHandle(handle, ctypes.byref(info)):
        raise UnsafeStorage("unverifiable")
    if info.dwFileAttributes & _ATTR_REPARSE:
        raise UnsafeStorage("unsafe_link")
    if bool(info.dwFileAttributes & _ATTR_DIRECTORY) != directory or _GetFileType(handle) != _FILE_TYPE_DISK:
        raise UnsafeStorage("unsafe_type")
    if not _win_fs_flags(handle) & _FILE_PERSISTENT_ACLS:
        raise UnsafeStorage("unsupported_filesystem")
    if not directory and info.nNumberOfLinks != 1:
        raise UnsafeStorage("unsafe_links")
    try:
        owner, entries = parse_security_descriptor(_win_descriptor(handle))
    except ValueError:
        raise UnsafeStorage("unverifiable") from None
    code = evaluate_windows(owner, entries, owners=_win_token()[1], private=private)
    if code:
        raise UnsafeStorage(code)


def _win_check_path(path, *, directory: bool, private: bool) -> None:
    win_io.check_path_length(path)
    handle = _CreateFileW(os.fspath(path), _READ_CONTROL | _FILE_READ_ATTRIBUTES, _SHARE_ALL, None, _OPEN_EXISTING,
                          _FILE_FLAG_OPEN_REPARSE_POINT | _FILE_FLAG_BACKUP_SEMANTICS, None)
    if handle is None or handle == _INVALID_HANDLE:
        code = ctypes.get_last_error()
        if code in (2, 3):
            raise FileNotFoundError(errno.ENOENT, "not found", os.fspath(path))
        raise UnsafeStorage("unverifiable")
    try:
        _win_check_handle(handle, directory=directory, private=private)
    finally:
        _CloseHandle(handle)


def _win_mkdir(path) -> bool:
    sd = ctypes.create_string_buffer(private_dir_descriptor(_win_token()[0]))
    attrs = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), ctypes.cast(sd, wintypes.LPVOID), False)
    if _CreateDirectoryW(os.fspath(path), ctypes.byref(attrs)):
        return True
    code = ctypes.get_last_error()
    if code == _ERROR_ALREADY_EXISTS:
        return False
    raise OSError(None, ctypes.FormatError(code).strip(), os.fspath(path), code)


_DARWIN = None


def _darwin_lib():
    """libc ACL calls (own CDLL instance with private prototypes)."""
    global _DARWIN
    if _DARWIN is None:
        import ctypes
        lib = ctypes.CDLL(None, use_errno=True)
        vp = ctypes.c_void_p
        lib.acl_get_fd_np.restype, lib.acl_get_fd_np.argtypes = vp, (ctypes.c_int, ctypes.c_int)
        lib.acl_get_entry.restype, lib.acl_get_entry.argtypes = ctypes.c_int, (vp, ctypes.c_int, ctypes.POINTER(vp))
        lib.acl_get_tag_type.restype = ctypes.c_int
        lib.acl_get_tag_type.argtypes = (vp, ctypes.POINTER(ctypes.c_int))
        lib.acl_get_permset.restype, lib.acl_get_permset.argtypes = ctypes.c_int, (vp, ctypes.POINTER(vp))
        lib.acl_get_perm_np.restype, lib.acl_get_perm_np.argtypes = ctypes.c_int, (vp, ctypes.c_int)
        lib.acl_free.restype, lib.acl_free.argtypes = ctypes.c_int, (vp,)
        _DARWIN = (ctypes, lib)
    return _DARWIN


def _darwin_entries(fd: int) -> list:
    """[(tag, permission bits)] of the extended ACL on ``fd``; [] when there is none."""
    ctypes, lib = _darwin_lib()
    acl = lib.acl_get_fd_np(fd, 0x100)                      # ACL_TYPE_EXTENDED
    if not acl:
        err = ctypes.get_errno()
        if err in (errno.ENOENT, errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)):
            return []
        raise UnsafeStorage("unverifiable")
    try:
        entries, entry, which = [], ctypes.c_void_p(), 0     # ACL_FIRST_ENTRY, then ACL_NEXT_ENTRY (-1)
        for _ in range(256):
            if lib.acl_get_entry(acl, which, ctypes.byref(entry)) != 0:
                break
            which = -1
            tag, permset = ctypes.c_int(0), ctypes.c_void_p()
            if lib.acl_get_tag_type(entry, ctypes.byref(tag)) != 0 or \
                    lib.acl_get_permset(entry, ctypes.byref(permset)) != 0:
                raise UnsafeStorage("unverifiable")
            perms = 0
            for bit in _DARWIN_PERMS:
                got = lib.acl_get_perm_np(permset, bit)
                if got < 0:
                    raise UnsafeStorage("unverifiable")
                if got:
                    perms |= bit
            entries.append((tag.value, perms))
        else:
            raise UnsafeStorage("unverifiable")
        return entries
    finally:
        lib.acl_free(acl)


# ---------------------------------------------------------------- POSIX checks

def _posix_stat_check(st, *, directory: bool, private: bool) -> None:
    if stat.S_ISLNK(st.st_mode):
        raise UnsafeStorage("unsafe_link")
    if not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)):
        raise UnsafeStorage("unsafe_type")
    if st.st_uid != os.getuid():
        raise UnsafeStorage("unsafe_owner")
    if st.st_mode & (0o077 if private else 0o022):
        raise UnsafeStorage("unsafe_permissions")
    if not directory and st.st_nlink != 1:
        raise UnsafeStorage("unsafe_links")


def _posix_fd_extra(fd: int, *, private: bool) -> None:
    if IS_DARWIN:
        code = evaluate_darwin(_darwin_entries(fd), private=private)
        if code:
            raise UnsafeStorage(code)


def _check_path(path, *, directory: bool, private: bool) -> None:
    """Raises FileNotFoundError when absent, UnsafeStorage when unsafe."""
    st = os.lstat(path)
    if win_io.is_link_stat(st):
        raise UnsafeStorage("unsafe_link")
    if not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)):
        raise UnsafeStorage("unsafe_type")
    if IS_WINDOWS:
        _win_check_path(path, directory=directory, private=private)
        return
    _posix_stat_check(st, directory=directory, private=private)
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOCTTY", 0)
    flags |= os.O_DIRECTORY if directory else os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise UnsafeStorage("unsafe_link") from None          # vanished between lstat and open: raced
    except OSError as exc:
        raise UnsafeStorage("unsafe_link" if exc.errno in (errno.ELOOP, errno.ENOTDIR) else
                            "unsafe_permissions") from None
    try:
        if not os.path.samestat(st, os.fstat(fd)):
            raise UnsafeStorage("unsafe_link")
        _posix_stat_check(os.fstat(fd), directory=directory, private=private)
        _posix_fd_extra(fd, private=private)
    finally:
        os.close(fd)


# ---------------------------------------------------------------- public API

def check_dir(path, *, private: bool = True) -> None:
    """Refuse (``UnsafeStorage``) unless ``path`` is a real directory owned by this user that only this user can
    access (``private``) or that nobody else can modify. A missing directory is ``missing``."""
    try:
        _check_path(path, directory=True, private=private)
    except (FileNotFoundError, NotADirectoryError):
        raise UnsafeStorage("missing") from None


def check_file(path, *, private: bool = True) -> bool:
    """``True`` for a safe regular single-link file owned by this user, ``False`` when absent; raises
    ``UnsafeStorage`` when unsafe."""
    try:
        _check_path(path, directory=False, private=private)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def check_fd(fd: int, *, directory: bool = False, private: bool = True) -> os.stat_result:
    """Check an already open descriptor (for example from :func:`ruby.win_io.open_file`); returns its ``fstat``."""
    st = os.fstat(fd)
    if IS_WINDOWS:
        _win_check_handle(msvcrt.get_osfhandle(fd), directory=directory, private=private)
        return st
    _posix_stat_check(st, directory=directory, private=private)
    _posix_fd_extra(fd, private=private)
    return st


def make_private_dir(path) -> bool:
    """Create ``path`` owner-only; ``True`` if this call created it. An existing directory is only checked (never
    tightened). Raises ``UnsafeStorage`` when the result is not private, ``OSError`` when creation fails."""
    if IS_WINDOWS:
        win_io.check_path_length(path)
        created = _win_mkdir(path)
    else:
        try:
            os.mkdir(path, 0o700)
            created = True
        except FileExistsError:
            created = False
    check_dir(path, private=True)
    return created


def read_private_file(path, *, limit: int) -> bytes | None:
    """Bytes of a private file (no-follow open, checked on the open descriptor and still the entry at ``path``),
    ``None`` when absent. More than ``limit`` bytes is ``too_large``."""
    try:
        fd = win_io.open_file(path, os.O_RDONLY)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise UnsafeStorage("unsafe_link" if exc.errno == errno.ELOOP else "unverifiable") from None
    try:
        check_fd(fd, private=True)
        if not win_io.same_file(fd, path):
            raise UnsafeStorage("unsafe_link")
        chunks, left = [], limit + 1
        while left > 0:
            chunk = os.read(fd, min(65536, left))
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if len(data) > limit:
        raise UnsafeStorage("too_large")
    return data


def check_tree(path, *, max_entries: int = 10000) -> int:
    """Check a private directory and everything under it (directories private, files private single-link, no
    links or other types). Returns the number of entries checked; more than ``max_entries`` is ``too_large``."""
    check_dir(path, private=True)
    count, stack = 0, [os.fspath(path)]
    while stack:
        with os.scandir(stack.pop()) as it:
            for entry in it:
                count += 1
                if count > max_entries:
                    raise UnsafeStorage("too_large")
                st = os.lstat(entry.path)
                if win_io.is_link_stat(st):
                    raise UnsafeStorage("unsafe_link")
                if stat.S_ISDIR(st.st_mode):
                    check_dir(entry.path, private=True)
                    stack.append(entry.path)
                elif not check_file(entry.path, private=True):
                    raise UnsafeStorage("unsafe_link")            # vanished while walking: raced
    return count


# ---------------------------------------------------------------- Hermes' shared folders

SHARED_FOLDERS = ("home", "profiles", "state")


class SharedFolderUnsafe(ValueError):
    """A shared Hermes folder Ruby does not own (``home``, ``profiles``, ``state``) can be changed by someone else."""

    def __init__(self, name: str, path):
        super().__init__("shared_folder_unsafe:" + name)
        self.name, self.path = name, path


def check_shared_dir(path, name: str) -> None:
    """One Hermes folder shared with Hermes and other profiles (the Hermes home, ``profiles``, ``state``): a real
    directory of this user that nobody else can modify. Hermes makes ``profiles`` and ``state`` 0755, so others may
    read it; its mode is never changed here. A link is ``ValueError("redirected_home")``; a missing or raced folder
    stays :class:`UnsafeStorage`; one others can modify is :class:`SharedFolderUnsafe` naming it."""
    if os.path.islink(path):
        raise ValueError("redirected_home")
    try:
        check_dir(path, private=False)
    except UnsafeStorage as exc:
        if exc.code in ("unsafe_link", "missing"):
            raise
        raise SharedFolderUnsafe(name, path) from None


def check_hermes_folders(home) -> None:
    """The one check for Hermes' shared folders before Ruby writes or uses a permission in another profile (calendar
    setup, the relay's approvals entries, Apple Reminders day changes): the home, and ``profiles`` and ``state`` when
    present, each by :func:`check_shared_dir`. Reads only."""
    home = os.path.abspath(os.fspath(home))
    check_shared_dir(home, "home")
    for name in ("profiles", "state"):
        path = os.path.join(home, name)
        if os.path.lexists(path):
            check_shared_dir(path, name)
