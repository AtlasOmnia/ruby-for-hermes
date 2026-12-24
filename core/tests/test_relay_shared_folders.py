"""#45 with #43 (revB4 R1): one check for Hermes' shared folders (the home, ``profiles``, ``state``: real folders
nobody else can modify, ``permissions.check_hermes_folders``) for calendar setup and for everything in 11.15 that
writes or uses a permission in another profile: the relay's Allow approvals (the ruby-hands and the calendar entry,
refused as a whole and naming the folder, at the preview and again at the confirmed write), ``approvals_ready`` /
``calendar_ready`` when the entry is used, and ``hands reminders on``. Removing a permission still works. Hermes' own
modes (home 0700 or 0755, the others 0755) are accepted and never changed. Invented world, no network."""
from __future__ import annotations

import json
import os
import stat

import pytest

from test_dayplan_live import queues  # noqa: F401  (fixture)
from test_relay_calendar import OWN, allow, cal, sources, stop_approvals  # noqa: F401
import handsctl
from ruby import relay_assistant as ra, relay_setup
from ruby.missions import permissions

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Calendar writes explicitly refuse Windows")
FOLDERS = [("", "home"), ("profiles", "profiles"), ("state", "state")]


def mode(path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def hermes_modes(w, home=0o700):
    (w.root / "state").mkdir(exist_ok=True)
    for d, m in (("state", 0o755), ("profiles", 0o755), ("", home)):
        (w.root / d).chmod(m)


def hands(w):
    return json.loads((w.handq.parent / "hands.json").read_text()) if (w.handq.parent / "hands.json").exists() else {}


@pytest.mark.parametrize("home", [0o700, 0o755])
def test_hermes_own_folder_modes_are_accepted_and_never_changed(cal, home):
    hermes_modes(cal, home)
    before = {d: mode(cal.root / d) for d, _ in FOLDERS}
    pv, out = allow(cal)
    assert out["approvals"] == "on" and out["calendar"] == "on" and ra.approvals_ready(cal.data) is True
    assert {d: mode(cal.root / d) for d, _ in FOLDERS} == before


@pytest.mark.parametrize("folder, name", FOLDERS)
@pytest.mark.parametrize("bad", [0o775, 0o777])
def test_allow_approvals_is_refused_as_a_whole_naming_the_folder(cal, folder, name, bad):
    hermes_modes(cal)
    (cal.root / folder).chmod(bad)
    try:
        before = (cal.ws / "calendar.json").read_bytes(), hands(cal)
        st = relay_setup.command(cal.data, {"op": "status"}, now=cal.clock())
        assert st["relay"]["approvals_blocked"] == "relay:unsafe_folder:" + name
        with pytest.raises(relay_setup.SetupError, match="^relay:unsafe_folder:" + name + "$"):
            relay_setup.command(cal.data, {"op": "approvals", "on": True}, now=cal.clock())
        assert ((cal.ws / "calendar.json").read_bytes(), hands(cal)) == before and sources(cal) == [OWN]
        assert mode(cal.root / folder) == bad                         # never chmodded
    finally:
        (cal.root / folder).chmod(0o755)


def test_a_folder_that_becomes_writable_after_the_preview_is_refused_at_the_confirmed_write(cal):
    hermes_modes(cal)
    pv = relay_setup.command(cal.data, {"op": "approvals", "on": True}, now=cal.clock())
    (cal.root / "profiles").chmod(0o777)
    try:
        with pytest.raises(relay_setup.SetupError, match="^relay:unsafe_folder:profiles$"):
            relay_setup.command(cal.data, {"op": "approvals", "on": True, "confirm": pv["confirm"]}, now=cal.clock())
        assert sources(cal) == [OWN] and "grant_source" not in hands(cal)
    finally:
        (cal.root / "profiles").chmod(0o755)


@pytest.mark.parametrize("folder, name", FOLDERS)
def test_an_entry_is_not_used_while_a_shared_folder_is_writable_and_stop_approvals_still_removes_it(cal, folder,
                                                                                                    name):
    hermes_modes(cal)
    allow(cal)
    assert ra.approvals_ready(cal.data) is True and ra.calendar_ready(cal.data) is True
    (cal.root / folder).chmod(0o777)
    try:
        assert ra.unsafe_folder(cal.data) == name
        assert ra.approvals_ready(cal.data) is False and ra.calendar_ready(cal.data) is False
        out = stop_approvals(cal)
        assert out["hands_entry_removed"] is True and out["calendar_entry_removed"] is True
        assert sources(cal) == [OWN] and "grant_source" not in hands(cal)
    finally:
        (cal.root / folder).chmod(0o755)


def _hands_home(tmp_path, home=0o700):
    root = tmp_path / "hermes"
    p = root / "profiles" / "ruby-hands"
    p.mkdir(parents=True, mode=0o700)
    (root / "state").mkdir(mode=0o755)
    for d, m in (("state", 0o755), ("profiles", 0o755), ("", home)):
        (root / d).chmod(m)
    paths = handsctl.paths(root)
    paths["manifest"].parent.mkdir(parents=True, exist_ok=True)
    paths["manifest"].write_text("{}")
    return root, paths


@pytest.mark.parametrize("folder, name", FOLDERS)
def test_hands_reminders_on_is_refused_naming_the_folder_and_off_still_works(tmp_path, capsys, folder, name):
    root, P = _hands_home(tmp_path)
    assert handsctl.reminders(root, "on", dry=False) == 0
    assert json.loads((P["workspace"] / "hands.json").read_text())["reminders"] is True
    (root / folder).chmod(0o777)
    try:
        capsys.readouterr()
        for dry in (True, False):          # the preview and the write
            assert handsctl.reminders(root, "on", dry=dry) == 2
            assert f"the Hermes {name} folder" in capsys.readouterr().out
        assert handsctl.reminders(root, "off", dry=False) == 0
        assert "reminders" not in json.loads((P["workspace"] / "hands.json").read_text())
        assert handsctl.reminders(root, "on", dry=False) == 2
        assert "reminders" not in json.loads((P["workspace"] / "hands.json").read_text())
    finally:
        (root / folder).chmod(0o755)


@pytest.mark.parametrize("home", [0o700, 0o755])
def test_hands_reminders_on_accepts_hermes_own_modes(tmp_path, home):
    root, P = _hands_home(tmp_path, home)
    assert handsctl.reminders(root, "on", dry=True) == 0
    assert handsctl.reminders(root, "on", dry=False) == 0 and mode(root) == home
