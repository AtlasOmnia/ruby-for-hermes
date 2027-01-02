"""Reserved workspace names are not evidence of Ruby ownership."""
import os
from contextlib import closing

import pytest

from ruby import store
from ruby.missions import permissions
from ruby.spaces import links
from test_rubyctl import ctl, pytestmark as needs_host
from test_spaces_pause_cycle import World


def foreign(w):
    folder = w.data / "spaces"
    assert permissions.make_private_dir(folder)
    sentinel = folder / "someone-elses.txt"
    sentinel.write_bytes(b"not Ruby")
    return sentinel


@pytest.mark.parametrize("kind", ["sentinel", "empty", "empty database", "mixed"])
def test_enable_does_not_claim_existing_paths(tmp_path, kind):
    w = World(tmp_path)
    folder = w.data / "spaces"
    if kind == "mixed":
        w.enroll()
        (folder / "personal").write_bytes(b"untouched")
    elif kind == "sentinel":
        foreign(w)
    else:
        assert permissions.make_private_dir(folder)
        if kind == "empty database":
            (folder / "state.sqlite3").touch(mode=0o600)
    before = {f.name: f.read_bytes() for f in folder.iterdir()}
    assert w.ask("enable", "operator") == {"ok": False, "code": "unsafe_storage"}
    assert before == {f.name: f.read_bytes() for f in folder.iterdir()}


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")
def test_foreign_folder_neither_blocks_resume_nor_authorizes_workspace_chmod(tmp_path):
    w = World(tmp_path)
    sentinel = foreign(w)
    w.data.chmod(0o755)
    sentinel.parent.chmod(0o755)
    w.hold("cli")
    w.lift("cli")
    with closing(store.open_store(w.data)):
        assert w.data.stat().st_mode & 0o777 == 0o755
    assert sentinel.parent.stat().st_mode & 0o777 == 0o755
    assert sentinel.read_bytes() == b"not Ruby"


@needs_host
@pytest.mark.parametrize("command", ["install", "upgrade", "uninstall", "mixed"])
def test_preflight_rejects_collision_before_changes(tmp_path, command):
    w = World(tmp_path)
    if command != "install":
        install = ctl(tmp_path, "install")
        assert install.returncode == 0, install.stdout + install.stderr
    if command == "mixed":
        w.enroll()
        folder = w.data / "spaces" / "briefs"
        permissions.make_private_dir(folder)
        sentinel = folder / "personal.json"
        sentinel.write_bytes(b"not Ruby")
        command = "uninstall"
    else:
        sentinel = foreign(w)
    before = {p: p.read_bytes() for p in w.profile.rglob("*") if p.is_file()}
    for flags in (("--dry-run",), ()):
        done = ctl(tmp_path, command, *flags)
        assert done.returncode == 2 and "workspace/spaces" in done.stdout, done.stdout + done.stderr
        assert sentinel.read_bytes() == b"not Ruby"
        assert before == {p: p.read_bytes() for p in w.profile.rglob("*") if p.is_file()}


@needs_host
def test_archive_owned_store_and_clear_restored_address_before_chat(tmp_path):
    w = World(tmp_path)
    done = ctl(tmp_path, "install")
    assert done.returncode == 0, done.stdout + done.stderr
    w.enroll()
    w.review()
    assert links._set(w.data, "https://ruby.example.net", False) == "dashboard"
    address = w.data / "controls" / "spaces_chat.json"
    backup = address.read_bytes()
    assert links._remove(w.data) == "off"
    w.hold("cli")
    for command in ("upgrade", "uninstall"):
        done = ctl(tmp_path, command)
        assert done.returncode == 0, done.stdout + done.stderr
    assert not (w.data / "spaces").exists()
    archived, = (w.profile / "ruby-archive").glob("removed-*/spaces")
    assert (archived / ".review-epoch").exists() and (archived.parent / "HOLD").exists()
    with address.open("xb") as f:
        f.write(backup)
    address.chmod(0o600)
    assert links.destination(w.data)[0] == "https://ruby.example.net"
    done = ctl(tmp_path, "install")
    assert done.returncode == 0, done.stdout + done.stderr
    assert links._remove(w.data) == "off"
    assert links._status(w.data) == "off" and links.destination(w.data) == ("", "")
