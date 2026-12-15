"""authfix runtime #4 (audit-runtime): Hands checks Windows owner / DACL on mission and grant storage.

Hands (stdlib only, its own profile, no Ruby preparation code) now refuses a mission request before admission, and
again before every provider access and write, when the mission areas, the grant directories, the request's binding
file or its grant file are not owner-only on Windows. Mission areas are created with a protected owner-only DACL.
Legacy (non-mission) requests are unaffected. The descriptor contract is pinned against Ruby's portable checks;
the native path runs on Windows, the policy is exercised everywhere with a simulated Windows host.
"""
from __future__ import annotations

import os
from datetime import timedelta

import pytest

from test_authority_world import NOW, World

from ruby.hands import authority, mission_guard, protocol, queue, winacl
from ruby.missions import permissions as P

WINDOWS = os.name == "nt"
USER_SID = "S-1-5-21-1000-2000-3000-1001"
OTHER_SID = "S-1-5-21-1000-2000-3000-1002"
EVERYONE, AUTH_USERS = "S-1-1-0", "S-1-5-11"
READ, MODIFY, FULL = 0x120089, 0x1301BF, 0x001F01FF


def _descriptors():
    owner_only = [(0, 3, FULL, USER_SID), (0, 3, FULL, winacl.SYSTEM), (0, 3, FULL, winacl.ADMINISTRATORS)]
    yield "owner_only", winacl.build_security_descriptor(USER_SID, owner_only)
    yield "creator_owner", winacl.build_security_descriptor(USER_SID, owner_only + [(0, 0xB, FULL, "S-1-3-0")])
    yield "foreign_read", winacl.build_security_descriptor(USER_SID, owner_only + [(0, 0, READ, EVERYONE)])
    yield "foreign_modify", winacl.build_security_descriptor(USER_SID, owner_only + [(0, 3, MODIFY, AUTH_USERS)])
    yield "foreign_deny", winacl.build_security_descriptor(USER_SID, owner_only + [(1, 0, FULL, EVERYONE)])
    yield "zero_mask", winacl.build_security_descriptor(USER_SID, owner_only + [(0, 0, 0, EVERYONE)])
    yield "foreign_owner", winacl.build_security_descriptor(OTHER_SID, owner_only)
    null = bytearray(winacl.build_security_descriptor(USER_SID, owner_only))
    null[2:4] = (0x8000).to_bytes(2, "little")                       # self-relative, DACL not present
    yield "null_dacl", bytes(null)
    obj = bytearray(winacl.build_security_descriptor(USER_SID, owner_only + [(0, 0, READ, EVERYONE)]))
    obj[len(obj) - 8 - len(winacl.sid_to_bytes(EVERYONE))] = 0x5     # the last ACE becomes an object allow ACE
    yield "object_ace", bytes(obj)


def test_descriptor_contract_matches_ruby_portable_checks():
    want = {"owner_only": None, "creator_owner": None, "foreign_read": "unsafe_acl", "foreign_modify": "unsafe_acl",
            "foreign_deny": None, "zero_mask": None, "foreign_owner": "unsafe_owner", "null_dacl": "unsafe_acl",
            "object_ace": "unsafe_acl"}
    for name, blob in _descriptors():
        mine = winacl.evaluate(*winacl.parse_security_descriptor(blob), owners={USER_SID})
        ruby = P.evaluate_windows(*P.parse_security_descriptor(blob), owners={USER_SID}, private=True)
        assert mine == ruby == want[name], name
    for junk in (b"", b"\x01" * 19, b"\x02" + b"\x00" * 40, winacl.build_security_descriptor(USER_SID, [])[:-1] + b""):
        try:
            mine = winacl.parse_security_descriptor(junk)
        except ValueError:
            mine = "ValueError"
        try:
            ruby = P.parse_security_descriptor(junk)
        except ValueError:
            ruby = "ValueError"
        assert mine == ruby
    assert winacl.private_dir_descriptor(USER_SID) == P.private_dir_descriptor(USER_SID)


class FakeWin:
    """Simulated Windows host for the Hands policy: records every checked path; ``unsafe`` names refuse."""

    def __init__(self, monkeypatch):
        self.checked, self.unsafe, self.made = [], set(), []
        monkeypatch.setattr(mission_guard, "_WINDOWS", True)
        monkeypatch.setattr(winacl, "check_dir", self.check_dir)
        monkeypatch.setattr(winacl, "check_file", self.check_file)
        monkeypatch.setattr(winacl, "make_private_dir", self.make_private_dir)

    def _key(self, path):
        return path.name if path.parent.name not in ("grants",) or path.name != "used" else "grants/used"

    def check_dir(self, path):
        self.checked.append(("dir", os.fspath(path)))
        if self._key(path) in self.unsafe:
            raise winacl.UnsafeStorage("unsafe_acl")
        if not os.path.isdir(path):
            raise winacl.UnsafeStorage("missing")

    def check_file(self, path):
        self.checked.append(("file", os.fspath(path)))
        if path.suffix == ".json" and ("binding_file" in self.unsafe and path.parent.name == "bindings" or
                                       "grant_file" in self.unsafe and path.parent.name == "grants"):
            raise winacl.UnsafeStorage("unsafe_owner")
        return os.path.isfile(path)

    def make_private_dir(self, path):
        self.made.append(os.path.basename(path))
        try:
            os.mkdir(path, 0o700)
            return True
        except FileExistsError:
            return False


def _legacy(w, task_id):
    w.provider.add(task_id)
    doc = protocol.build_request("todoist.reschedule", [{"id": task_id, "seen": protocol.fingerprint(
        w.provider.tasks[task_id]), "due_date": "2026-02-05"}], request_id=f"r00000{task_id}-abcdef",
        why_ref="proposal:1", origin_lane="personal", level="ask", now=NOW, evidence_sources=["todoist"])
    authority.write_grant(w.root, authority.build_grant(
        request_id=doc["request_id"], action_type=doc["action_type"], params=doc["params"],
        source={"chat_id": "424242", "message_id": "9001", "user_id": "424242"}, now=NOW,
        expires_at=NOW + timedelta(hours=1)))
    queue.enqueue(w.root, doc)
    return doc["request_id"]


@pytest.mark.parametrize("unsafe", ["missions", "bindings", "revocations", "receipts", "grants", "grants/used",
                                    "binding_file", "grant_file"])
def test_simulated_windows_unsafe_mission_or_grant_storage_refuses_with_zero_provider_calls(tmp_path, monkeypatch,
                                                                                         unsafe):
    w = World(tmp_path, monkeypatch)
    fake = FakeWin(monkeypatch)
    w.provider.add("t1")
    acc = w.approve(w.act_offer(["t1"]))
    legacy = _legacy(w, "t9")
    fake.unsafe.add(unsafe)
    w.run()
    resp = w.response(acc["request_id"])
    assert resp["status"] == "refused" and resp["code"] == "mission:storage_unsafe", resp
    assert [c for c in w.provider.calls if c[1] == "t1"] == []
    assert len(w.files("grants")) == 1                               # the mission grant is not consumed
    assert w.response(legacy)["status"] == "executed"                 # the legacy path is not affected


def test_simulated_windows_safe_storage_runs_once_and_checks_every_authority_entry(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    fake = FakeWin(monkeypatch)
    w.provider.add("t1")
    acc = w.approve(w.act_offer(["t1"]))
    w.run()
    assert w.response(acc["request_id"])["status"] == "executed" and len(w.provider.posts()) == 1
    rel = {(kind, os.path.relpath(p, w.root)) for kind, p in fake.checked}
    for d in ("missions", os.path.join("missions", "bindings"), os.path.join("missions", "revocations"),
              os.path.join("missions", "receipts"), "grants", os.path.join("grants", "used")):
        assert ("dir", d) in rel, d
    assert ("file", os.path.join("missions", "bindings", f"{acc['request_id']}.json")) in rel
    assert any(kind == "file" and p.startswith("grants" + os.sep + "g") for kind, p in rel)


def test_simulated_windows_storage_turning_unsafe_mid_run_stops_before_the_write(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    fake = FakeWin(monkeypatch)
    w.provider.add("t1")
    acc = w.approve(w.act_offer(["t1"]))
    w.provider.before_get.append(lambda task_id: fake.unsafe.add("revocations"))
    w.run()
    resp = w.response(acc["request_id"])
    assert resp["code"] == "mission:storage_unsafe" and w.provider.posts() == []


def test_simulated_windows_mission_areas_are_created_owner_only(tmp_path, monkeypatch):
    fake = FakeWin(monkeypatch)
    root = tmp_path / "queue"
    queue.ensure(root)
    mission_guard.ensure(root)
    assert fake.made == ["missions", "bindings", "revocations", "receipts"]
    assert mission_guard.available(root)


@pytest.mark.skipif(not WINDOWS, reason="native NTFS DACL")
@pytest.mark.parametrize("area", [("missions", "bindings"), ("missions", "revocations"), ("grants",)])
def test_windows_foreign_ace_on_mission_or_grant_storage_refuses(tmp_path, monkeypatch, area):
    from test_winjoin_support import AUTH_USERS as AU, MODIFY as MOD, add_foreign_ace, assert_owner_only, \
        restore_owner_only
    w = World(tmp_path, monkeypatch)
    for sub in ("missions", "missions/bindings", "missions/revocations", "missions/receipts"):
        assert_owner_only(w.root / sub, directory=True)
    w.provider.add("t1")
    acc = w.approve(w.act_offer(["t1"]))
    target = w.root.joinpath(*area)
    add_foreign_ace(target, AU, MOD)
    try:
        w.run()
    finally:
        restore_owner_only(target)
    resp = w.response(acc["request_id"])
    assert resp["code"] == "mission:storage_unsafe" and w.provider.calls == []
