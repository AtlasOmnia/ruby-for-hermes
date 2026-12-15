"""winjoin: the joined mission package on native Windows (and the same journeys on POSIX where they apply).

Setup through the local CLI, a verified conference packet from the real worker/engine/research, owner-only storage
(Windows: owner + DACL read from the handle), untrusted ACEs and reparse points refused and left as found, an NTFS
volume without persistent ACLs refused, cross-process locks through the real lock primitive, and the authenticated
issuer joined to runtime invalidation (a published mission request revoked at the executor by a configuration
change). Synthetic disposable roots only; nothing outside the test's temporary directory is touched.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from ruby import mission_bridge as mb, mission_issuer as mi
from ruby.missions import budget, cli, configuration as C, engine, permissions as P, service, worker
from test_runtime_support import (NOW, TITLE_CANARY, Tty, enroll, local_catalog, make_ws, record)
from test_winjoin_support import (AUTH_USERS, EVERYONE, MODIFY, READ, WINDOWS, add_foreign_ace, assert_owner_only,
                                  child_env, descriptor, owner_entries, restore_owner_only, set_dacl)

CORE = Path(__file__).resolve().parents[2]
SETUP = CORE / "scripts" / "ruby_mission_setup.py"
windows_only = pytest.mark.skipif(not WINDOWS, reason="NTFS owner/DACL/reparse semantics (POSIX: test_runtime_*)")


@pytest.fixture(autouse=True)
def fresh_bridge(monkeypatch):
    monkeypatch.delitem(sys.modules, C.BRIDGE_MODULE, raising=False)


def cmd(data, op, payload=None, now=NOW):
    return service.command(data, op, {} if payload is None else payload, now=now)


def _cli(data, *args, tty=True):
    t = Tty(tty=tty)
    rc = cli.main(["--data-dir", str(data), *args], stdin=t, stdout=t, now=NOW)
    out = t.getvalue()
    for i in (i for i, ch in enumerate(out) if ch == "{"):           # the JSON reply follows any challenge text
        try:
            return rc, json.loads(out[i:])
        except ValueError:
            continue
    raise AssertionError(out)


def _write(tmp_path, name, obj) -> Path:
    p = tmp_path / name
    p.write_text(json.dumps(obj), encoding="utf-8")
    return p


def test_winjoin_cli_setup_to_verified_packet_is_owner_only(tmp_path):
    data = make_ws(tmp_path)
    assert _cli(data, "setup", "--revision", "0", "--input",
                str(_write(tmp_path, "s.json", {"lanes": ["business"], "cleanup_consent": True})))[0] == 0
    assert _cli(data, "catalog", "add", "--revision", "1", "--input",
                str(_write(tmp_path, "c.json", local_catalog())))[0] == 0
    assert _cli(data, "event", "add", "--revision", "2", "--input", str(_write(tmp_path, "e.json", record())))[0] == 0
    rc, out = _cli(data, "enable", "--revision", "3")
    assert (rc, out) == (0, {"ok": True, "revision": 4})
    run = worker.run(data, now=NOW)
    assert run["status"] == "ran" and len(run["completed"]) == 1, run
    mid = run["completed"][0]
    doc = C.load(data)
    arts = {a["name"]: a for a in engine.inspect(data, mid)["artifacts"] if a["state"] == "listed"}
    assert set(arts) == {"brief", "comparison", "intro1", "intro2"}
    texts = {n: engine.read_artifact(data, C.engine_settings(doc), a["artifact_id"], now=NOW)["text"]
             for n, a in arts.items()}
    assert texts["brief"].startswith("# Conference brief: " + TITLE_CANARY)
    assert "## Choice (inference)" in texts["comparison"] and texts["intro1"] != texts["intro2"]
    assert all(texts[n].startswith("DRAFT - not sent.") for n in ("intro1", "intro2"))
    m = data / "missions"
    for d in (m, m / "runtime", m / "artifacts"):
        assert_owner_only(d, directory=True)
    for f in (m / "ledger.db", m / "runtime" / "config.json", m / "runtime" / "config.lock",
              *[p for p in (m / "artifacts").iterdir()]):
        assert_owner_only(f, directory=False)
    assert P.check_tree(m) >= 8                                        # every entry private, no links
    s = cmd(data, "summary")
    assert s["ok"] and s["enabled"] and [x["state"] for x in s["missions"]] == ["complete"]
    assert TITLE_CANARY not in json.dumps(s)


def test_winjoin_real_setup_script_runs_and_refuses_without_a_terminal(tmp_path):
    data = make_ws(tmp_path)
    f = _write(tmp_path, "s.json", {"lanes": ["business"], "cleanup_consent": False})
    env = child_env({"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "LANG": "C.UTF-8"})
    p = subprocess.run([sys.executable, "-B", str(SETUP), "--data-dir", str(data), "setup", "--revision", "0",
                        "--input", str(f)], input="000000\n", capture_output=True, text=True, timeout=60, env=env)
    assert p.returncode == 1 and json.loads(p.stdout) == {"ok": False, "code": "not_interactive"}, p.stderr
    assert not (data / "missions").exists()
    p = subprocess.run([sys.executable, "-B", str(SETUP), "--data-dir", str(data), "status"], capture_output=True,
                       text=True, timeout=60, env=env)
    assert p.returncode == 0 and json.loads(p.stdout)["set_up"] is False, p.stderr
    assert not (data / "missions").exists()


LOCKER = r"""
import os, sys
sys.path.insert(0, sys.argv[1])
from ruby import win_io
fd = win_io.open_file(sys.argv[2], os.O_RDWR | os.O_CREAT, 0o600)
win_io.lock(fd, exclusive=True, blocking=True)
print("locked", flush=True)
sys.stdin.read()
"""


@pytest.mark.parametrize("which", ["config", "reads"])
def test_winjoin_locks_held_by_another_process_refuse_busy(tmp_path, monkeypatch, which):
    data = make_ws(tmp_path)
    doc = enroll(data)
    lock = data / "missions" / "runtime" / (C.LOCK if which == "config" else budget.LOCK)
    p = subprocess.Popen([sys.executable, "-B", "-c", LOCKER, str(CORE), str(lock)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         env=child_env({"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}))
    try:
        assert p.stdout.readline().strip() == "locked", p.stderr.read()
        monkeypatch.setattr(C, "LOCK_TIMEOUT_S", 0.3)
        before = (data / "missions" / "runtime" / C.CONFIG).read_bytes()
        if which == "config":
            with pytest.raises(C.ConfigError) as exc:
                C.set_enabled(data, enabled=False, modes=None, revision=doc["revision"], now=NOW)
            assert exc.value.code == "busy"
        else:
            with pytest.raises(budget.BudgetError) as exc:
                budget.take(data, "hsf:2027-main@1", cap=6, expires=NOW + timedelta(days=1), now=NOW)
            assert exc.value.code == "busy" and budget.used(data, "hsf:2027-main@1") == 0
        assert (data / "missions" / "runtime" / C.CONFIG).read_bytes() == before
    finally:
        p.stdin.close()
        p.wait(timeout=30)
    if which == "config":
        assert C.set_enabled(data, enabled=False, modes=None, revision=doc["revision"], now=NOW)["enabled"] is False
    else:
        assert budget.take(data, "hsf:2027-main@1", cap=6, expires=NOW + timedelta(days=1), now=NOW) is True


def _foreign(path: Path) -> set:
    return {sid for _t, _f, _m, sid in descriptor(path)[1]} - {s for *_x, s in owner_entries()}


@windows_only
@pytest.mark.parametrize("where", ["missions", "runtime", "config.json", "config.lock", "reads.json"])
def test_winjoin_untrusted_ace_is_refused_and_left_as_found(tmp_path, where):
    data = make_ws(tmp_path)
    enroll(data)
    budget.take(data, "hsf:2027-main@1", cap=6, expires=NOW + timedelta(days=1), now=NOW)
    rt = data / "missions" / "runtime"
    path = {"missions": data / "missions", "runtime": rt}.get(where, rt / where)
    add_foreign_ace(path)
    before = (rt / C.CONFIG).read_bytes() if where != "config.json" else None
    if where in ("config.lock", "reads.json"):
        if where == "config.lock":
            with pytest.raises(C.ConfigError) as exc:
                C.set_enabled(data, enabled=False, modes=None, revision=C.load(data)["revision"], now=NOW)
            assert exc.value.code == "unsafe_path"
        else:
            with pytest.raises(budget.BudgetError) as exc:
                budget.used(data, "hsf:2027-main@1")
            assert exc.value.code == "unsafe_path"
    else:
        assert cmd(data, "summary") == {"ok": False, "code": "unsafe_path"}
        assert worker.run(data, now=NOW) == {"status": "refused", "reason": "unsafe_path"}
        assert _cli(data, "status")[1] == {"ok": False, "code": "unsafe_path"}
    assert _foreign(path) == {EVERYONE}                                # never repaired
    if before is not None:
        assert (rt / C.CONFIG).read_bytes() == before
    restore_owner_only(path)
    assert cmd(data, "summary")["ok"] is True


@windows_only
def test_winjoin_workspace_may_be_readable_but_not_writable_by_others(tmp_path):
    data = make_ws(tmp_path)
    enroll(data)
    set_dacl(data, owner_entries((0, 0x3, READ, AUTH_USERS)))
    assert cmd(data, "summary")["ok"] is True
    set_dacl(data, owner_entries((0, 0x3, MODIFY, AUTH_USERS)))
    assert cmd(data, "summary") == {"ok": False, "code": "unsafe_path"}
    assert worker.run(data, now=NOW) == {"status": "refused", "reason": "unsafe_path"}


@windows_only
def test_winjoin_junctions_are_never_followed(tmp_path):
    import _winapi
    data = make_ws(tmp_path)
    enroll(data)
    outside = tmp_path / "outside"
    P.make_private_dir(outside)
    rt = data / "missions" / "runtime"
    aside = rt.with_name("runtime-aside")
    rt.rename(aside)
    _winapi.CreateJunction(str(outside), str(rt))
    assert cmd(data, "summary") == {"ok": False, "code": "unsafe_path"}
    assert worker.run(data, now=NOW) == {"status": "refused", "reason": "unsafe_path"}
    with pytest.raises(C.ConfigError):
        C.put_event(data, record("other"), revision=4, now=NOW, replace=False)
    assert list(outside.iterdir()) == []                               # nothing written through the junction
    os.rmdir(rt)                                                       # removes the junction, not its target
    aside.rename(rt)
    assert cmd(data, "summary")["ok"] is True
    alias = tmp_path / "ws-junction"
    _winapi.CreateJunction(str(data), str(alias))
    assert cmd(alias, "summary") == {"ok": False, "code": "unsafe_path"}
    state = data / mb.STATE
    _winapi.CreateJunction(str(outside), str(state))                  # reply-lane state through a junction
    doc = C.load(data)
    # Local Off must succeed even when a junction makes remote revocation unprovable.
    disabled = C.set_enabled(data, enabled=False, modes=None, revision=doc["revision"], now=NOW)
    assert not disabled["enabled"] and C.fence_present(data)
    assert cmd(data, "summary")["revocations_pending"] is True
    with pytest.raises(C.ConfigError) as exc:
        C.set_enabled(data, enabled=True, modes=None, revision=disabled["revision"], now=NOW)
    assert exc.value.code == "invalidate_failed" and not C.load(data)["enabled"]
    assert list(outside.iterdir()) == []


@windows_only
def test_winjoin_volume_without_persistent_acls_and_short_alias_are_refused(tmp_path, monkeypatch):
    import ctypes
    from ctypes import wintypes
    data = make_ws(tmp_path)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetShortPathNameW.restype = wintypes.DWORD
    k32.GetShortPathNameW.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    monkeypatch.setattr(P, "_win_fs_flags", lambda handle: 0)         # FAT / exFAT: no FILE_PERSISTENT_ACLS
    with pytest.raises(C.ConfigError) as exc:
        C.setup(data, {"lanes": ["business"], "cleanup_consent": False}, revision=0, now=NOW)
    assert exc.value.code == "unsafe_path" and not (data / "missions").exists()
    monkeypatch.undo()
    enroll(data)
    buf = ctypes.create_unicode_buffer(32768)
    if k32.GetShortPathNameW(str(data), buf, 32768) and buf.value != str(data):
        assert cmd(Path(buf.value), "summary") == {"ok": False, "code": "unsafe_path"}   # one root, one name
    assert cmd(data, "summary")["ok"] is True


def test_winjoin_runtime_change_revokes_a_published_request_at_the_executor(tmp_path, monkeypatch):
    from test_reply_support import T0, ReplyWorld
    w = ReplyWorld(tmp_path, monkeypatch)
    _, view = w.ready_offer()
    assert w.approve(view)["state"] == "published" and len(w.incoming()) == 1
    when = T0 + timedelta(minutes=3)
    doc = C.set_enabled(w.data, enabled=False, modes=None, revision=C.load(w.data)["revision"], now=when)
    assert mb.status(w.data, now=when)["offers"][0]["state"] == "revoked"
    w.run_hands(T0 + timedelta(minutes=4))
    rid = w.request_of(view["offer_id"])
    assert w.response(rid)["code"].startswith("mission:") and w.provider.posts() == [] and w.provider.gets() == []
    area = w.root / "missions" / "revocations"
    aside = area.with_name("revocations-aside")
    area.rename(aside)                                                 # Hands unreachable after a publication
    with pytest.raises(C.ConfigError) as exc:
        C.put_catalog(w.data, local_catalog(), revision=doc["revision"], now=when, replace=False)
    assert exc.value.code == "invalidate_failed" and C.load(w.data) == doc
    aside.rename(area)
    assert C.put_catalog(w.data, local_catalog(), revision=doc["revision"], now=when, replace=False)["revision"] == doc["revision"] + 1
    for name in (mi._LEDGER, mb.CONFIG):
        assert_owner_only(w.data / mb.STATE / name, directory=False)
