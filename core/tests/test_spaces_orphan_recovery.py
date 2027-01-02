"""Offline operator recovery with real Spaces commands on synthetic, quiescent profiles."""
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from ruby.missions import permissions
from ruby.spaces import links
from test_spaces_pause_cycle import CORE, World, stale


RECOVERY = {"ok": False, "code": "recovery_required"}


def spaces(w, *args, rc=0):
    done = subprocess.run([sys.executable, "-B", str(CORE / "ruby_spaces.py"), *args],
                          env={**os.environ, "HERMES_HOME": str(w.profile)},
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == rc, (done.stdout, done.stderr)
    return json.loads(done.stdout)


@pytest.mark.parametrize("args", [("status",), ("disable",), ("owner", "--clear")])
def test_orphan_is_not_a_revocation_receipt(tmp_path, args):
    w = World(tmp_path).enroll()
    w.review()
    w.hold("cli")
    (w.data / "spaces" / "state.sqlite3").rename(tmp_path / "missing")
    before = w.files(), w.hold_file.read_bytes()
    assert spaces(w, *args, rc=1) == RECOVERY
    assert (w.files(), w.hold_file.read_bytes()) == before


@pytest.mark.parametrize("placeholder", [False, True])
def test_revoke_again_only_after_matched_restore(tmp_path, placeholder):
    w = World(tmp_path).enroll()
    old = w.outstanding()
    w.hold("cli")
    folder = w.data / "spaces"
    db = folder / "state.sqlite3"
    saved = db.rename(tmp_path / "saved")
    if placeholder:
        db.touch(mode=0o600)
    before = w.files(), w.hold_file.read_bytes()
    assert w.ask("status", "desktop") == RECOVERY
    assert w.ask("disable", "operator") == RECOVERY
    assert w.ask("owner", "operator", identity=None) == RECOVERY
    assert (w.files(), w.hold_file.read_bytes()) == before
    if placeholder:
        db.rename(tmp_path / "placeholder")
    saved.rename(db)
    assert spaces(w, "status")["enabled"] is True
    assert w.rows("store")[0][-1] and w.rows("pending")
    assert spaces(w, "disable")["enabled"] is False
    assert spaces(w, "owner", "--clear")["enrolled"] is False
    assert spaces(w, "status")["enabled"] is False
    assert w.rows("store")[0][-1] is None and not w.rows("pending")
    (folder / "handoff").rename(tmp_path / "retired")
    w.lift("cli")
    w.enroll()
    assert w.use(old) == stale(old)


def retire(w, destination, answer="RETIRE"):
    doc = (CORE.parent / "docs" / "RECOVERY.md").read_text(encoding="utf-8")
    script = doc.split("<!-- offline-orphan -->", 1)[1].split("```bash", 1)[1].split("```", 1)[0]
    argv = shlex.split(script)
    assert argv[0] == "$HERMES_PY" and argv[-1] == "$ARCHIVE"
    return subprocess.run([sys.executable, *argv[1:-1], str(destination)], cwd=CORE.parent,
                          env={**os.environ, "HERMES_HOME": str(w.profile)}, input=answer + "\n",
                          capture_output=True, text=True, timeout=30)


def test_no_backup_requires_operator_and_preserves_whole_tree(tmp_path):
    w = World(tmp_path / "hermes").enroll()
    old = w.outstanding()
    assert links._set(w.data, "https://ruby.example.net", False) == "dashboard"
    w.hold("cli")
    held = w.hold_file.read_bytes()
    revocations = w.profile / "dashboard_auth" / "basic-revoked-sessions.json"
    assert permissions.make_private_dir(revocations.parent)
    revocations.write_bytes(b'["retired-session"]')
    folder = w.data / "spaces"
    archive = tmp_path / "retired"
    assert retire(w, archive).returncode != 0  # an intact store is never a candidate
    (folder / "state.sqlite3").rename(tmp_path / "lost")  # not available to the recovery
    before = w.files()
    assert w.cli("unhold", check=False).returncode != 0
    assert spaces(w, "status", rc=1) == RECOVERY
    assert retire(w, archive, "no").returncode != 0 and not archive.exists()
    occupied = tmp_path / "occupied"
    assert permissions.make_private_dir(occupied)
    assert retire(w, occupied).returncode != 0 and not list(occupied.iterdir())
    assert retire(w, w.data / "archive").returncode != 0
    assert w.files() == before and w.hold_file.read_bytes() == held
    assert spaces(w, "links", "remove")["mode"] == "off"
    done = retire(w, archive)
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert not folder.exists() and w.hold_file.read_bytes() == held
    assert spaces(w, "links", "status")["mode"] == "off"
    assert spaces(w, "disable")["enabled"] is False
    assert spaces(w, "owner", "--clear")["enrolled"] is False
    assert spaces(w, "status")["enabled"] is False and not folder.exists()
    w.lift("cli")
    assert not folder.exists()
    w.ok("enable", "operator")
    assert w.rows("store")[0][-1] is None and not w.rows("grants") and not w.rows("pending")
    w.enroll()
    assert w.use(old) == stale(old)
    w.fresh_work_succeeds_once()
    assert revocations.read_bytes() == b'["retired-session"]'
    permissions.check_tree(archive)
    kept = archive / "spaces"
    assert {p.relative_to(kept).as_posix(): p.read_bytes() if p.is_file() else None
            for p in kept.rglob("*")} == before
