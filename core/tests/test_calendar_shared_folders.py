"""Finding P (#45): Hermes makes its shared folders ``profiles`` and ``state`` 0755 (and the home 0700 or 0755), so
Ruby calendar setup must accept them as long as nobody else can modify them, and never change their mode. Everything
Ruby makes for the calendar (the ruby-calendar profile, its workspace, scripts, journal, queue, archive) stays
owner-only. A group- or world-writable shared folder is refused with a plain message naming it. Invented world, a
Google stand-in, no network."""
from __future__ import annotations

import importlib.util
import os
import stat
from pathlib import Path

import pytest

import calendarctl
from conftest import REPO

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Calendar setup explicitly refuses Windows")
DOUBLE = REPO.parent / "controls" / "tests" / "calendar_double.py"


def mode(path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def world(tmp_path, *, home=0o700, profiles=0o755, state=0o755, others=0o755):
    """A Hermes root as Hermes leaves it: Ruby's own profile owner-only, the shared folders and other profiles not."""
    root = tmp_path / "hermes"
    for d in ("", "profiles", "state", "profiles/assistant", "profiles/work", "profiles/ruby",
              "profiles/ruby/workspace"):
        (root / d).mkdir(mode=0o700, exist_ok=True)
    for d, m in (("profiles/assistant", others), ("profiles/work", others), ("profiles/ruby", 0o700),
                 ("profiles/ruby/workspace", 0o700), ("state", state), ("profiles", profiles), ("", home)):
        (root / d).chmod(m)
    env = root / "profiles/ruby/.env"
    env.write_text("TELEGRAM_BOT_TOKEN=synthetic-test-only\nTELEGRAM_HOME_CHANNEL=424242\n")
    env.chmod(0o600)
    return root


def shared_modes(root):
    return {d: mode(root / d) for d in ("", "profiles", "state", "profiles/assistant", "profiles/work")}


@pytest.fixture
def umask022():
    """The umask Controls and launchd usually run with, whatever the test runner's."""
    old = os.umask(0o022)
    yield
    os.umask(old)


def loose(tree):
    return sorted(str(x.relative_to(tree)) for x in [tree, *tree.rglob("*")] if mode(x) & 0o077)


@pytest.fixture
def google(monkeypatch):
    spec = importlib.util.spec_from_file_location("calendar_double_for_p", DOUBLE)
    double = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(double)
    from ruby.calendar import host
    monkeypatch.setattr(host, "service", double.service)
    monkeypatch.setenv("RUBY_DATA", "")      # the Ruby workspace comes from the world, never the real one


def act(root, action, **fields):
    op = {"action": action, **fields}
    return calendarctl.perform(root, op, expected=calendarctl.preview(root, op)["revision"])   # as Controls does


@pytest.mark.parametrize("home", [0o700, 0o755])
def test_every_calendar_step_works_with_hermes_own_folder_modes_and_changes_none_of_them(tmp_path, google, umask022,
                                                                                         home):
    root = world(tmp_path, home=home)
    before = shared_modes(root)
    st = calendarctl.state(root)
    assert st["state"] == "not_installed" and st.get("supported", True) is True
    assert act(root, "install")["installed"] is True
    assert act(root, "check_google")["checked"] is True
    assert act(root, "create", zone="UTC") == {"choice": 1, "name": "Ruby"}
    assert act(root, "choices")["choices"] == [{"choice": 1, "name": "Ruby"}]
    assert act(root, "select", choice=1, zone="UTC")["selected"] is True
    assert act(root, "on")["enabled"] is True
    assert calendarctl.verify(root)["installed"] is True
    assert act(root, "upgrade")["installed"] is True
    assert act(root, "remove_all", include_changed=False)["can_delete"] is True
    assert act(root, "off")["enabled"] is False
    p = root / "profiles/ruby-calendar"
    assert loose(p) == [] and loose(root / "state/ruby-requests") == []      # Hermes' cron files included
    for d in ("", "workspace", "scripts", "scripts/ruby", "scripts/ruby/calendar", "workspace/journal"):
        assert mode(p / d) == 0o700, d                                   # Ruby's own: owner-only
    for f in ("config.yaml", "workspace/calendar.json", "workspace/calendar-manifest.json",
              "workspace/owned-calendar.json", "scripts/ruby_calendar.py", "workspace/journal/executor.db"):
        assert mode(p / f) == 0o600, f
    for d in ("", "incoming", "responses"):
        assert mode(root / "state/ruby-requests" / d) == 0o700, d
    assert act(root, "uninstall")["uninstalled"] is True
    assert mode(root / "calendar-archive") == 0o700
    assert shared_modes(root) == before                                  # never chmod-ed


def test_a_missing_state_folder_is_created_owner_only(tmp_path, umask022):
    root = world(tmp_path)
    (root / "state").rmdir()
    calendarctl.install(root)
    assert mode(root / "state") == 0o700 and mode(root / "state/ruby-requests") == 0o700


@pytest.mark.parametrize("folder, name", [("", "home"), ("profiles", "profiles"), ("state", "state")])
@pytest.mark.parametrize("bad", [0o775, 0o777, 0o757])
def test_a_shared_folder_others_can_change_is_refused_with_its_name_and_nothing_changes(tmp_path, folder, name, bad):
    root = world(tmp_path)
    (root / folder).chmod(bad)
    before = shared_modes(root)
    st = calendarctl.state(root)
    assert st["state"] == "unsafe_folder" and st["folder"] == name and st["supported"] is False
    assert str(root / folder).rstrip("/") in st["message"] and "can be changed by other users" in st["message"]
    for action in ("install", "upgrade", "uninstall"):
        with pytest.raises(ValueError, match="^shared_folder_unsafe:" + name + "$"):
            calendarctl.perform(root, {"action": action})
    assert not (root / "profiles/ruby-calendar").exists() and not (root / "state/ruby-requests").exists()
    assert shared_modes(root) == before


def test_a_refusal_after_install_keeps_the_profile_and_says_which_folder(tmp_path):
    root = world(tmp_path)
    calendarctl.install(root)
    (root / "profiles").chmod(0o777)
    try:
        st = calendarctl.state(root)
        assert st["state"] == "unsafe_folder" and st["folder"] == "profiles"
        with pytest.raises(ValueError, match="shared_folder_unsafe:profiles"):
            calendarctl.verify(root)
        assert (root / "profiles/ruby-calendar/workspace").is_dir()
    finally:
        (root / "profiles").chmod(0o755)
    assert calendarctl.verify(root)["installed"] is True


@pytest.mark.parametrize("own", ["profiles/ruby-calendar", "profiles/ruby-calendar/workspace",
                                 "profiles/ruby-calendar/scripts"])
def test_rubys_own_calendar_folders_stay_owner_only(tmp_path, own):
    root = world(tmp_path)
    calendarctl.install(root)
    (root / own).chmod(0o755)
    with pytest.raises(Exception) as caught:
        calendarctl.verify(root)
    assert getattr(caught.value, "code", None) == "unsafe_permissions"
    with pytest.raises(Exception, match="unsafe_permissions"):               # as before: nothing is offered
        calendarctl.state(root)


def test_a_linked_shared_folder_is_still_refused(tmp_path):
    root = world(tmp_path)
    (root / "profiles").rename(root / "elsewhere")
    (root / "profiles").symlink_to(root / "elsewhere")
    with pytest.raises(ValueError, match="redirected_home"):
        calendarctl.profile_path(root)
