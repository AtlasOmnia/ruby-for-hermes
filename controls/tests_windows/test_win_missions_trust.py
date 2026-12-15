"""Missions trust on the isolated runner (native Windows and POSIX): the pinned snapshot really runs Ruby's adapter,
and on Windows the owner / DACL check reads the real NTFS descriptor.

The plugin backend is loaded with stand-ins (``scripts/rc_plugin_loader.py``); the checkout is a copy of exactly the
pinned files of the Ruby core beside ``controls/`` (``RC_RUBY_CORE`` overrides). Windows-only cases change ACLs of
directories inside the disposable root only, as their owner (no privilege, no other path).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import CORE, PLUGIN_API, WINDOWS, L

EVERYONE = "*S-1-1-0"


@pytest.fixture
def api():
    return L.load_plugin_api(PLUGIN_API)


def _copy_pinned(api, root: Path) -> Path:
    core = root / "core"
    for rel in api.MISSION_TRUST:
        dst = core / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CORE / rel, dst)
    if not WINDOWS:
        for d in [core, *[p for p in core.rglob("*") if p.is_dir()]]:
            d.chmod(0o755)
    return core


def _profile(root: Path, core: Path) -> Path:
    home = root / "profiles" / "ruby"
    (home / "workspace").mkdir(parents=True)
    if not WINDOWS:
        (home / "workspace").chmod(0o700)
    (home / "workspace" / "manifest.json").write_text(json.dumps({"repo": str(core), "profile": "ruby"}))
    return home


def test_trust_manifest_loads_and_pins_this_core(api):
    assert api.MISSION_TRUST and "scripts/ruby_mission_control.py" in api.MISSION_TRUST
    import hashlib
    drift = [r for r, h in api.MISSION_TRUST.items()
             if not (CORE / r).is_file() or hashlib.sha256((CORE / r).read_bytes()).hexdigest() != h]
    assert drift == []


def test_snapshot_runs_the_real_adapter_and_is_removed(api, tmp_path):
    core = _copy_pinned(api, tmp_path)
    home = _profile(tmp_path, core)
    files, bad = api._mission_files(home)
    assert bad is None and set(files) == set(api.MISSION_TRUST)
    before = set(Path(api._host_temp(home)).iterdir())
    out = api._mission_call(home, "summary", {})
    assert out.get("ok") is True, out
    assert out["revision"] == 0 and out["enabled"] is False and out["gate"] == "not_set_up"
    assert set(Path(api._host_temp(home)).iterdir()) == before   # the snapshot is gone


def test_edited_pinned_module_never_runs(api, tmp_path):
    core = _copy_pinned(api, tmp_path)
    home = _profile(tmp_path, core)
    target = core / "ruby" / "missions" / "service.py"
    target.write_bytes(target.read_bytes() + b"\n# edited\n")
    assert api._mission_call(home, "summary", {}) == {"ok": False, "code": "contract_mismatch"}


def test_crlf_checkout_is_named_and_never_runs(api, tmp_path):
    """A Git for Windows ``autocrlf`` clone: every pinned file has CRLF line endings. Refused, with its own code."""
    core = _copy_pinned(api, tmp_path)
    home = _profile(tmp_path, core)
    for rel in api.MISSION_TRUST:
        f = core / rel
        f.write_bytes(f.read_bytes().replace(b"\n", b"\r\n"))
    assert api._mission_files(home) == (None, "crlf_checkout")
    assert api._mission_call(home, "summary", {}) == {"ok": False, "code": "crlf_checkout"}


@pytest.mark.skipif(not WINDOWS, reason="NTFS owner / DACL: native Windows only")
def test_windows_owner_sids_are_this_user(api):
    sids = api._win_owner_sids()
    assert any(s.startswith("S-1-5-21-") for s in sids), sids


@pytest.mark.skipif(not WINDOWS, reason="NTFS owner / DACL: native Windows only")
def test_windows_dacl_write_for_everyone_is_refused(api, tmp_path):
    core = _copy_pinned(api, tmp_path)
    home = _profile(tmp_path, core)
    d = core / "ruby" / "missions"
    assert api._owned_private(d, d.lstat()) is True
    assert api._mission_files(home)[1] is None
    subprocess.run(["icacls", str(d), "/grant", f"{EVERYONE}:(W)"], check=True, capture_output=True)
    try:
        assert api._owned_private(d, d.lstat()) is False
        assert api._mission_files(home) == (None, "unsafe_path")
    finally:
        subprocess.run(["icacls", str(d), "/remove:g", EVERYONE], check=True, capture_output=True)
    assert api._mission_files(home)[1] is None


@pytest.mark.skipif(not WINDOWS, reason="NTFS owner / DACL: native Windows only")
def test_windows_writable_manifest_is_refused(api, tmp_path):
    core = _copy_pinned(api, tmp_path)
    home = _profile(tmp_path, core)
    m = home / "workspace" / "manifest.json"
    subprocess.run(["icacls", str(m), "/grant", f"{EVERYONE}:(M)"], check=True, capture_output=True)
    try:
        assert api._mission_files(home) == (None, "unsafe_path")
    finally:
        subprocess.run(["icacls", str(m), "/remove:g", EVERYONE], check=True, capture_output=True)


@pytest.mark.skipif(not WINDOWS, reason="NTFS owner / DACL: native Windows only")
def test_windows_snapshot_dir_is_checked(api, tmp_path):
    core = _copy_pinned(api, tmp_path)
    home = _profile(tmp_path, core)
    files, bad = api._mission_files(home)
    assert bad is None
    snap = api._mission_snapshot(home, files)
    try:
        assert snap is not None and api._owned_private(snap, snap.lstat())
    finally:
        shutil.rmtree(snap, ignore_errors=True)
