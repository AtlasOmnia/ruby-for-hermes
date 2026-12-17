"""Pure, platform-independent checks of the owner-only policy: Windows security descriptor parsing and evaluation
(the exact bytes GetKernelObjectSecurity returns), the protected descriptor used for new private directories,
macOS extended ACL evaluation and the static import boundary of ruby.missions.permissions."""
from __future__ import annotations

import ast
import random
import struct
import sys

import pytest

from ruby.missions import permissions as P
from test_engine_support import CORE

PKG = CORE / "ruby" / "missions"
USER = "S-1-5-21-1111111111-2222222222-3333333333-1001"
OTHER = "S-1-5-21-1111111111-2222222222-3333333333-1002"
EVERYONE, USERS, AUTH_USERS = "S-1-1-0", "S-1-5-32-545", "S-1-5-11"
OWNERS = {USER}
ALLOW, DENY = 0, 1
OICI, INHERIT_ONLY, INHERITED = 0x3, 0x8, 0x10
READ = 0x120089                                   # FILE_GENERIC_READ
MODIFY = 0x1301BF


def sd(entries, owner=USER, **kw):
    return P.build_security_descriptor(owner, entries, **kw)


def verdict(blob, *, private=True, owners=OWNERS):
    owner, entries = P.parse_security_descriptor(blob)
    return P.evaluate_windows(owner, entries, owners=owners, private=private)


# ---------------------------------------------------------------- descriptors

def test_private_descriptor_round_trips_and_is_owner_only():
    blob = P.private_dir_descriptor(USER)
    owner, entries = P.parse_security_descriptor(blob)
    assert owner == USER
    assert entries == [(ALLOW, OICI, P.FILE_ALL_ACCESS, s) for s in (USER, P.SYSTEM, P.ADMINISTRATORS)]
    control = struct.unpack_from("<H", blob, 2)[0]
    assert control & 0x1000 and control & 0x8000 and control & 0x4     # protected, self-relative, DACL present
    assert verdict(blob) is None


def test_cpython_mkdir_0o700_descriptor_is_accepted():
    # os.mkdir(path, 0o700) on Windows: D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;OW), owner = creator
    blob = sd([(ALLOW, OICI, P.FILE_ALL_ACCESS, s) for s in (P.SYSTEM, P.ADMINISTRATORS, P.OWNER_RIGHTS)])
    assert verdict(blob) is None
    inherited = sd([(ALLOW, INHERITED, P.FILE_ALL_ACCESS, s) for s in (USER, P.SYSTEM, P.ADMINISTRATORS)])
    assert verdict(inherited) is None                                     # what a new file in it inherits


@pytest.mark.parametrize("sid", [EVERYONE, USERS, AUTH_USERS, OTHER])
def test_any_other_principal_breaks_private(sid):
    assert verdict(sd([(ALLOW, 0, P.FILE_ALL_ACCESS, USER), (ALLOW, 0, READ, sid)])) == "unsafe_acl"
    assert verdict(sd([(ALLOW, OICI | INHERIT_ONLY, READ, sid)])) == "unsafe_acl"     # would reach new files
    assert verdict(sd([(ALLOW, 0, READ, sid)]), private=False) is None                # workspace: read only
    assert verdict(sd([(ALLOW, 0, MODIFY, sid)]), private=False) == "unsafe_acl"


@pytest.mark.parametrize("mask", [0x2, 0x4, 0x10, 0x40, 0x100, 0x10000, 0x40000, 0x80000, 0x02000000, 0x10000000,
                                  0x40000000])
def test_each_write_right_breaks_workspace(mask):
    assert verdict(sd([(ALLOW, 0, mask, AUTH_USERS)]), private=False) == "unsafe_acl"


def test_deny_entries_and_empty_masks_are_harmless():
    assert verdict(sd([(DENY, 0, P.FILE_ALL_ACCESS, EVERYONE), (ALLOW, 0, P.FILE_ALL_ACCESS, USER)])) is None
    assert verdict(sd([(ALLOW, 0, 0, EVERYONE)])) is None


def test_owner_must_be_this_user():
    assert verdict(sd([(ALLOW, 0, P.FILE_ALL_ACCESS, USER)], owner=OTHER)) == "unsafe_owner"
    assert verdict(sd([(ALLOW, 0, P.FILE_ALL_ACCESS, USER)], owner=P.ADMINISTRATORS)) == "unsafe_owner"
    assert verdict(sd([(ALLOW, 0, P.FILE_ALL_ACCESS, USER)], owner=P.ADMINISTRATORS),
                   owners={USER, P.ADMINISTRATORS}) is None                     # token default owner
    no_owner = bytearray(sd([]))
    struct.pack_into("<I", no_owner, 4, 0)
    assert verdict(bytes(no_owner)) == "unsafe_owner"


def test_null_or_absent_dacl_is_refused():
    blob = bytearray(sd([(ALLOW, 0, P.FILE_ALL_ACCESS, USER)]))
    null = bytearray(blob)
    struct.pack_into("<I", null, 16, 0)                                   # DACL offset 0: NULL DACL
    assert verdict(bytes(null)) == "unsafe_acl"
    absent = bytearray(blob)
    struct.pack_into("<H", absent, 2, struct.unpack_from("<H", blob, 2)[0] & ~0x4)
    assert verdict(bytes(absent)) == "unsafe_acl"


@pytest.mark.parametrize("ace_type", [0x4, 0x5, 0x9, 0xB, 0x11, 0x7F])
def test_uninterpreted_allow_types_fail_closed(ace_type):
    blob = bytearray(sd([(ALLOW, 0, P.FILE_ALL_ACCESS, USER), (ALLOW, 0, P.FILE_ALL_ACCESS, USER)]))
    second = 20 + len(P.sid_to_bytes(USER)) + 8 + 8 + len(P.sid_to_bytes(USER))
    blob[second] = ace_type
    assert verdict(bytes(blob)) == "unsafe_acl"


def test_malformed_descriptors_raise_value_error_only():
    good = sd([(ALLOW, OICI, P.FILE_ALL_ACCESS, s) for s in (USER, P.SYSTEM, EVERYONE)])
    for n in range(len(good)):
        try:
            P.parse_security_descriptor(good[:n])
        except ValueError:
            pass
    rng = random.Random(5)
    for _ in range(3000):
        blob = bytearray(good)
        for _ in range(rng.randint(1, 4)):
            blob[rng.randrange(len(blob))] = rng.randrange(256)
        try:
            P.parse_security_descriptor(bytes(blob))
        except ValueError:
            pass
    with pytest.raises(ValueError):
        P.parse_security_descriptor(b"\x02" + good[1:])                  # revision
    with pytest.raises(ValueError):
        P.parse_security_descriptor(good[:2] + b"\x04\x00" + good[4:])  # not self-relative


def test_sid_text_round_trip():
    for sid in (USER, P.SYSTEM, P.ADMINISTRATORS, EVERYONE, P.OWNER_RIGHTS, "S-1-5-80-956008885-3418522649-1831038044"
                "-1853292631-2271478464"):
        raw = P.sid_to_bytes(sid)
        assert P._sid_at(raw, 0, len(raw)) == (sid, len(raw))
    for bad in ("S-2-5-18", "X-1-5", "S-1-5-" + "-".join(["1"] * 16), "S-1-5-4294967296"):
        with pytest.raises(ValueError):
            P.sid_to_bytes(bad)


# ---------------------------------------------------------------- macOS evaluation

def test_darwin_entry_evaluation():
    allow, deny = 1, 2
    read, write, delete = 1 << 1, 1 << 2, 1 << 4
    assert P.evaluate_darwin([], private=True) is None
    assert P.evaluate_darwin([(deny, delete | write)], private=True) is None
    assert P.evaluate_darwin([(allow, read)], private=True) == "unsafe_acl"
    assert P.evaluate_darwin([(allow, read)], private=False) is None
    assert P.evaluate_darwin([(allow, delete)], private=False) == "unsafe_acl"
    assert P.evaluate_darwin([(0, 0)], private=False) == "unsafe_acl"


# ---------------------------------------------------------------- static boundary

def test_permissions_imports_only_stdlib_and_win_io():
    _check_permissions_source((PKG / "permissions.py").read_text(encoding="utf-8"))


def test_permissions_disallow_other_relative_or_global_package_imports():
    for statement in ("from . import win_io", "from ... import win_io", "from .. import win_io, other",
                      "from .. import other", "from ..os import path", "from ruby import win_io",
                      "import socket", "from subprocess import run"):
        with pytest.raises(AssertionError):
            _check_permissions_source(statement)


def _check_permissions_source(src):
    forbidden = {"socket", "ssl", "http", "urllib", "subprocess", "ftplib", "smtplib", "asyncio", "pickle",
                 "multiprocessing", "importlib", "shutil"}
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom) and node.level:
                # The feedback loader names its package privately. Resolve only
                # the exact sibling win_io, never a globally installed ruby.
                assert node.level == 2 and node.module is None
                assert [(a.name, a.asname) for a in node.names] == [("win_io", None)]
                continue
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for name in names:
                root = name.split(".")[0]
                assert root in sys.stdlib_module_names and root not in forbidden, name
    assert "os.environ" not in src and "getenv" not in src
    names = {n.attr for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Attribute)}
    names |= {n.id for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Name)}
    names |= {n.value for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    for word in ("chmod", "fchmod", "chown", "SetKernelObjectSecurity", "SetSecurityInfo", "SetFileSecurityW",
                 "SetNamedSecurityInfoW", "acl_set_fd_np", "acl_set_link_np", "unlink", "remove", "rmdir"):
        assert word not in names, word                                 # checks only: never repairs or removes


def test_store_and_artifacts_route_checks_through_permissions():
    for name in ("store.py", "artifacts.py"):
        src = (PKG / name).read_text(encoding="utf-8")
        assert "from ruby.missions import" in src and "permissions" in src, name
        assert "ctypes" not in src, name
