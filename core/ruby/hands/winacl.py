"""Hands-side Windows owner / DACL checks for mission and grant storage (stdlib only, no Ruby imports).

POSIX mode bits say nothing about a Windows DACL, so on Windows Hands checks the entries that carry mission
authority (``<queue>/missions/{,bindings,revocations,receipts}``, ``<queue>/grants{,/used}``, the one binding file
and the one grant file of a request) before it admits a mission request and again before every provider access and
write. Refused: a reparse point (symlink / junction), the wrong kind, a non-disk handle, a volume without persistent
ACLs (FAT / exFAT), a file with more than one hard link, an owner that is not this user, a NULL DACL, and any allow
entry for a principal other than this user, ``SYSTEM``, ``BUILTIN\\Administrators``, ``OWNER RIGHTS`` or
``CREATOR OWNER`` (object / callback / compound allow entries are not evaluated and are refused). Deny entries only
take access away and are ignored. Nothing is ever repaired.

The descriptor parser and the evaluation are pure Python (testable everywhere) and implement the same contract as
Ruby's ``ruby.missions.permissions``; the code is repeated because Hands runs from its own profile without Ruby's
sources and must not import Ruby preparation code. ``ctypes`` is loaded only on Windows (own ``WinDLL`` instances,
private prototypes).
"""
from __future__ import annotations

import os
import struct

WINDOWS = os.name == "nt"

SYSTEM, ADMINISTRATORS, OWNER_RIGHTS, CREATOR_OWNER = "S-1-5-18", "S-1-5-32-544", "S-1-3-4", "S-1-3-0"
TRUSTED_SIDS = frozenset({SYSTEM, ADMINISTRATORS, OWNER_RIGHTS, CREATOR_OWNER})
FILE_ALL_ACCESS = 0x001F01FF
_SE_DACL_PRESENT, _SE_DACL_PROTECTED, _SE_SELF_RELATIVE = 0x0004, 0x1000, 0x8000
_ALLOWED, _DENIED = 0x0, 0x1
_DENY_TYPES = frozenset({0x1, 0x6, 0xA, 0xC})
_OICI = 0x1 | 0x2


class UnsafeStorage(Exception):
    """A mission / grant storage entry was refused; ``code`` is stable and content-free."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------- pure descriptor handling ----------

def _sid_at(blob: bytes, offset: int, end: int) -> tuple[str, int]:
    if offset < 0 or offset + 8 > end:
        raise ValueError("sid bounds")
    revision, count = blob[offset], blob[offset + 1]
    size = 8 + 4 * count
    if revision != 1 or count > 15 or offset + size > end:
        raise ValueError("sid shape")
    ident = int.from_bytes(blob[offset + 2:offset + 8], "big")
    subs = struct.unpack_from("<%dI" % count, blob, offset + 8)
    text = "S-1-" + (str(ident) if ident < 2 ** 32 else "0x%012X" % ident)
    return text + "".join("-%d" % s for s in subs), size


def sid_to_bytes(sid: str) -> bytes:
    parts = sid.split("-")
    if len(parts) < 3 or parts[0] != "S" or parts[1] != "1":
        raise ValueError("sid text")
    ident, subs = int(parts[2]), [int(p) for p in parts[3:]]
    if not 0 <= ident < 2 ** 48 or len(subs) > 15 or any(not 0 <= s < 2 ** 32 for s in subs):
        raise ValueError("sid range")
    return bytes([1, len(subs)]) + ident.to_bytes(6, "big") + struct.pack("<%dI" % len(subs), *subs)


def parse_security_descriptor(blob: bytes) -> tuple[str | None, list | None]:
    """Self-relative descriptor -> (owner SID or None, DACL entries ``(type, flags, mask, sid)`` or None for a NULL /
    absent DACL). Malformed structure raises ``ValueError``."""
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
        if ace_type in (_ALLOWED, _DENIED):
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
    owner_b = sid_to_bytes(owner)
    aces = b""
    for ace_type, flags, mask, sid in entries:
        if ace_type not in (_ALLOWED, _DENIED):
            raise ValueError("ace type")
        sid_b = sid_to_bytes(sid)
        aces += struct.pack("<BBHI", ace_type, flags, 8 + len(sid_b), mask) + sid_b
    acl = struct.pack("<BBHHH", 2, 0, 8 + len(aces), len(entries), 0) + aces
    control = _SE_SELF_RELATIVE | _SE_DACL_PRESENT | (_SE_DACL_PROTECTED if protected else 0)
    o_dacl = 20 + len(owner_b)
    return struct.pack("<BBHIIII", 1, 0, control, 20, 0, 0, o_dacl) + owner_b + acl


def private_dir_descriptor(user_sid: str) -> bytes:
    """Owner ``user_sid``; protected DACL: full control for this user, SYSTEM and Administrators (inherited)."""
    return build_security_descriptor(user_sid, [(_ALLOWED, _OICI, FILE_ALL_ACCESS, sid)
                                                for sid in (user_sid, SYSTEM, ADMINISTRATORS)])


def evaluate(owner: str | None, entries: list | None, *, owners) -> str | None:
    """Refusal code for a parsed descriptor, or ``None`` when only this user (and the trusted system principals)
    have any access. ``owners`` are this process's acceptable owner SIDs."""
    owners = frozenset(owners)
    if owner is None or owner not in owners:
        return "unsafe_owner"
    if entries is None:
        return "unsafe_acl"
    trusted = TRUSTED_SIDS | owners
    for ace_type, _flags, mask, sid in entries:
        if ace_type in _DENY_TYPES:
            continue
        if ace_type != _ALLOWED or mask is None or sid is None:
            return "unsafe_acl"
        if sid in trusted or not mask:
            continue
        return "unsafe_acl"
    return None


# ---------- native (Windows only) ----------

if WINDOWS:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _adv = ctypes.WinDLL("advapi32", use_last_error=True)

    class _FILE_INFO(ctypes.Structure):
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
                                         ctypes.POINTER(_FILE_INFO))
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
    _INVALID = wintypes.HANDLE(-1).value

_TOKEN: tuple | None = None


def _token() -> tuple:
    """(token user SID, acceptable owner SIDs: token user and default owner), cached."""
    global _TOKEN
    if _TOKEN is None:
        token = wintypes.HANDLE()
        if not _OpenProcessToken(_GetCurrentProcess(), 0x8, ctypes.byref(token)):        # TOKEN_QUERY
            raise UnsafeStorage("unverifiable")
        try:
            sids = []
            for klass in (1, 4):                                                          # TokenUser, TokenOwner
                need = wintypes.DWORD(0)
                _GetTokenInformation(token, klass, None, 0, ctypes.byref(need))
                buf = ctypes.create_string_buffer(max(need.value, 1))
                if not _GetTokenInformation(token, klass, buf, need, ctypes.byref(need)):
                    raise UnsafeStorage("unverifiable")
                psid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
                raw = ctypes.string_at(psid, _GetLengthSid(psid))
                sids.append(_sid_at(raw, 0, len(raw))[0])
        finally:
            _CloseHandle(token)
        _TOKEN = (sids[0], frozenset(sids))
    return _TOKEN


def _check_handle(handle, *, directory: bool) -> None:
    info = _FILE_INFO()
    if not _GetFileInformationByHandle(handle, ctypes.byref(info)):
        raise UnsafeStorage("unverifiable")
    if info.dwFileAttributes & 0x400:                                                     # reparse point
        raise UnsafeStorage("unsafe_link")
    if bool(info.dwFileAttributes & 0x10) != directory or _GetFileType(handle) != 1:     # directory / disk
        raise UnsafeStorage("unsafe_type")
    flags = wintypes.DWORD(0)
    if not _GetVolumeInformationByHandleW(handle, None, 0, None, None, ctypes.byref(flags), None, 0):
        raise UnsafeStorage("unverifiable")
    if not flags.value & 0x8:                                                             # FILE_PERSISTENT_ACLS
        raise UnsafeStorage("unsupported_filesystem")
    if not directory and info.nNumberOfLinks != 1:
        raise UnsafeStorage("unsafe_links")
    need = wintypes.DWORD(0)
    _GetKernelObjectSecurity(handle, 0x1 | 0x4, None, 0, ctypes.byref(need))              # OWNER | DACL
    if ctypes.get_last_error() != 122 or not need.value:                                  # INSUFFICIENT_BUFFER
        raise UnsafeStorage("unverifiable")
    buf = ctypes.create_string_buffer(need.value)
    if not _GetKernelObjectSecurity(handle, 0x1 | 0x4, buf, need, ctypes.byref(need)):
        raise UnsafeStorage("unverifiable")
    try:
        owner, entries = parse_security_descriptor(buf.raw[:need.value])
    except ValueError:
        raise UnsafeStorage("unverifiable") from None
    code = evaluate(owner, entries, owners=_token()[1])
    if code:
        raise UnsafeStorage(code)


def _check_path(path, *, directory: bool) -> bool:
    """False when absent; raises :class:`UnsafeStorage` when unsafe (Windows only)."""
    handle = _CreateFileW(os.fspath(path), 0x00020000 | 0x80, 0x7, None, 3,              # READ_CONTROL|ATTRS
                          0x00200000 | 0x02000000, None)                                  # OPEN_REPARSE|BACKUP
    if handle is None or handle == _INVALID:
        if ctypes.get_last_error() in (2, 3):
            return False
        raise UnsafeStorage("unverifiable")
    try:
        _check_handle(handle, directory=directory)
    finally:
        _CloseHandle(handle)
    return True


def check_dir(path) -> None:
    """Refuse unless ``path`` is a real, owner-only directory of this user (a missing directory is ``missing``)."""
    if not _check_path(path, directory=True):
        raise UnsafeStorage("missing")


def check_file(path) -> bool:
    """``True`` for a safe owner-only single-link file, ``False`` when absent; raises when unsafe."""
    return _check_path(path, directory=False)


def make_private_dir(path) -> bool:
    """Create ``path`` with a protected owner-only DACL (never the parent's inheritable ACL); ``True`` if created.
    An existing entry is left for :func:`check_dir`."""
    sd = ctypes.create_string_buffer(private_dir_descriptor(_token()[0]))
    attrs = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), ctypes.cast(sd, wintypes.LPVOID), False)
    if _CreateDirectoryW(os.fspath(path), ctypes.byref(attrs)):
        return True
    code = ctypes.get_last_error()
    if code == 183:                                                                       # ALREADY_EXISTS
        return False
    raise OSError(None, ctypes.FormatError(code).strip(), os.fspath(path), code)
