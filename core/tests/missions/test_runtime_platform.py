"""Runtime platform join: every storage decision goes through the portable owner-only checks
(``ruby.missions.permissions``: POSIX modes, macOS extended ACLs, Windows owner/DACL/reparse/NTFS), so Windows is
supported instead of refused; a platform with no owner-only check at all still fails closed and creates nothing."""
from __future__ import annotations

import os

from ruby.missions import configuration as C, permissions, service, worker
from test_runtime_support import NOW, enroll, make_ws, tree


def test_a_platform_without_any_owner_only_check_fails_closed(tmp_path, monkeypatch):
    data = make_ws(tmp_path)
    monkeypatch.setattr(os, "name", "java")
    monkeypatch.delattr(os, "getuid", raising=False)
    assert service.command(data, "summary", {}, now=NOW) == {"ok": False, "code": "unsupported_platform"}
    assert worker.run(data, now=NOW) == {"status": "refused", "reason": "unsupported_platform"}
    assert service.command(data, "configure", {"revision": 1, "enabled": True, "capabilities": {}},
                           now=NOW) == {"ok": False, "code": "unsupported_platform"}
    monkeypatch.undo()
    assert not (data / "missions").exists()


def test_storage_checks_use_the_portable_helper_and_refusals_change_nothing(tmp_path, monkeypatch):
    data = make_ws(tmp_path)
    doc = enroll(data)
    before = tree(data)
    seen = []
    real_dir, real_file = permissions.check_dir, permissions.check_file

    def check_dir(path, *, private=True):
        seen.append((os.path.basename(path), private))
        if os.path.basename(path) == C.DIRNAME:
            raise permissions.UnsafeStorage("unsafe_acl")         # e.g. a foreign ACE on missions/runtime
        return real_dir(path, private=private)
    monkeypatch.setattr(permissions, "check_dir", check_dir)
    assert service.command(data, "summary", {}, now=NOW) == {"ok": False, "code": "unsafe_path"}
    assert worker.run(data, now=NOW) == {"status": "refused", "reason": "unsafe_path"}
    assert ("workspace", False) in seen and ("missions", True) in seen
    monkeypatch.setattr(permissions, "check_dir", real_dir)

    def check_file(path, *, private=True):
        if os.path.basename(path) == C.CONFIG:
            raise permissions.UnsafeStorage("unsafe_owner")
        return real_file(path, private=private)
    monkeypatch.setattr(permissions, "check_file", check_file)
    assert service.command(data, "summary", {}, now=NOW) == {"ok": False, "code": "unsafe_path"}
    assert service.command(data, "configure", {"revision": doc["revision"], "enabled": False,
                                               "capabilities": C.suggested_modes(doc)}, now=NOW) == {
        "ok": False, "code": "unsafe_path"}
    monkeypatch.setattr(permissions, "check_file", real_file)
    assert tree(data) == before                                    # refused, never repaired or rewritten

    def check_fd(fd, *, directory=False, private=True):
        raise permissions.UnsafeStorage("unsafe_acl")              # the open handle is checked as well
    monkeypatch.setattr(permissions, "check_fd", check_fd)
    assert service.command(data, "summary", {}, now=NOW) == {"ok": False, "code": "unsafe_path"}
    monkeypatch.undo()
    assert service.command(data, "summary", {}, now=NOW)["ok"] is True
    assert tree(data) == before
