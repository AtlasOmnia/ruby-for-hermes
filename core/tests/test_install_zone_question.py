"""Issue #3 (time zone): a new install asks for the time zone and names the computer's own zone, but saves nothing.

`rubyctl install` cannot ask interactively, so it says in plain words that no zone was chosen yet, which zone Ruby uses
until one is (America/New_York), which zone this computer is on (old names such as Asia/Calcutta given as their current
name), and where to choose it (Ruby Controls -> Setup). A zone that cannot be read or that Ruby cannot use is named as
such and nothing is offered. Nothing is written for the zone: the jobs keep the default and no settings file appears.
An install that already has saved settings is not asked. Synthetic homes and the fake ``hermes`` CLI only.
"""
from __future__ import annotations

import json

from test_rubyctl import cron_jobs, ctl, pytestmark  # noqa: F401
from test_w2_surfaces import save_settings

NY = "America/New_York"


def home_of(tmp_path):
    ws = tmp_path / "profiles" / "ruby" / "workspace"
    ws.mkdir(parents=True)
    return ws


def install(home, tz, *args):
    r = ctl(home, "install", *args, extra_env={"TZ": tz})
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def test_a_new_install_asks_for_the_zone_with_the_computers_current_name_and_saves_nothing(tmp_path):
    ws = home_of(tmp_path)
    dry = install(tmp_path, "Asia/Calcutta", "--dry-run")
    assert "time zone: not chosen yet; Ruby uses America/New_York until you choose one" in dry
    assert "This computer is on Asia/Kolkata." in dry and "Asia/Calcutta" not in dry
    out = install(tmp_path, "Asia/Calcutta")
    assert "time zone: not chosen yet; Ruby uses America/New_York until you choose one" in out
    assert "This computer is on Asia/Kolkata." in out
    assert "Ruby Controls asks for it under Setup, in First goal and topics, filled in with Asia/Kolkata" in out
    assert "Nothing is saved until you confirm it there." in out
    assert "After you save a zone other than America/New_York, run `rubyctl.py reschedule` so the evening summary and overnight jobs follow it." in out
    assert not (ws / "controls" / "settings.json").exists()
    assert {j.get("timezone") for j in cron_jobs(ws.parent)} == {NY}


def test_a_computer_already_on_new_york_is_still_told_where_to_choose(tmp_path):
    home_of(tmp_path)
    out = install(tmp_path, NY)
    assert "This computer is on America/New_York too." in out
    assert "To use another zone, choose it in Ruby Controls under Setup" in out


def test_a_zone_ruby_cannot_use_or_cannot_read_fills_in_nothing_and_says_so(tmp_path):
    home_of(tmp_path)
    out = install(tmp_path, "Mars/Olympus")
    assert "This computer's time zone (Mars/Olympus) is not one Ruby can use, so nothing is filled in." in out
    assert "filled in with" not in out
    other = tmp_path / "other"
    home_of(other)
    out = install(other, "EST+5")
    assert "This computer's time zone could not be read, so nothing is filled in." in out
    assert "filled in with" not in out


def test_an_install_with_a_saved_zone_is_not_asked(tmp_path):
    ws = home_of(tmp_path)
    save_settings(ws.parent, "Asia/Kathmandu")
    before = (ws / "controls" / "settings.json").read_bytes()
    out = install(tmp_path, "Asia/Calcutta")
    assert "not chosen yet" not in out and "This computer is on" not in out
    assert "jobs: timezone Asia/Kathmandu" in out
    assert (ws / "controls" / "settings.json").read_bytes() == before
    assert json.loads(before)["hours"]["timezone"] == "Asia/Kathmandu"


# ---------- review 'rest' F4/F5: the note's zone naming matches Ruby Controls, and it names Schedule too ----------

import os  # noqa: E402
import re  # noqa: E402

import pytest  # noqa: E402

from conftest import REPO  # noqa: E402

PLUGIN_JS = REPO.parent / "controls" / "desktop" / "plugin.js"
GUIDE = REPO.parent / "docs" / "USER-GUIDE.md"
# ICU (node 24 / ICU 79) still reports these by their old names; Ruby names them by their current IANA names.
ICU_LEGACY = {"America/Buenos_Aires": "America/Argentina/Buenos_Aires", "America/Indianapolis": "America/Indiana/Indianapolis",
              "America/Louisville": "America/Kentucky/Louisville", "America/Cordoba": "America/Argentina/Cordoba",
              "America/Catamarca": "America/Argentina/Catamarca", "America/Jujuy": "America/Argentina/Jujuy",
              "America/Mendoza": "America/Argentina/Mendoza", "America/Coral_Harbour": "America/Atikokan",
              "Africa/Asmera": "Africa/Asmara"}
UTC_NAMES = ["Etc/UTC", "Etc/GMT", "GMT", "Etc/UCT", "UCT", "Etc/Universal", "Universal", "Etc/Zulu", "Zulu",
             "Etc/GMT0", "Etc/GMT+0", "Etc/GMT-0", "GMT0", "GMT+0", "GMT-0", "Etc/Greenwich", "Greenwich"]


def plugin_renames() -> dict:
    """The one rename list Ruby Controls uses for its zone picker and the setup pre-fill."""
    src = PLUGIN_JS.read_text(encoding="utf-8")
    body = re.search(r"^const ZONE_RENAMED = \{(.*?)\}\n", src, re.S | re.M)
    assert body, "ZONE_RENAMED not found in plugin.js"
    return dict(re.findall(r"'([^']+)': '([^']+)'", body.group(1)))


def note(home, tz):
    home_of(home)
    out = install(home, tz, "--dry-run")
    return next(line.strip() for line in out.splitlines() if "time zone:" in line)


def test_the_install_note_and_ruby_controls_use_one_rename_list():
    import rubyctl
    js = plugin_renames()
    assert getattr(rubyctl, "ZONE_RENAMED", None) == js
    assert {k: js.get(k) for k in ICU_LEGACY} == ICU_LEGACY
    assert {k: js.get(k) for k in UTC_NAMES} == {k: "UTC" for k in UTC_NAMES}


@pytest.mark.parametrize("old", sorted(ICU_LEGACY))
def test_zones_icu_still_reports_by_old_names_are_named_by_their_current_names(tmp_path, old):
    line = note(tmp_path, old)
    assert f"This computer is on {ICU_LEGACY[old]}." in line and old not in line


@pytest.mark.parametrize("tz", ["Etc/GMT", "GMT", "Etc/GMT0", "Etc/Greenwich", "Etc/UTC"])
def test_the_gmt_family_is_named_utc_as_ruby_controls_fills_it_in(tmp_path, tz):
    line = note(tmp_path, tz)
    assert "This computer is on UTC." in line and "filled in with UTC" in line
    assert tz not in line


@pytest.mark.skipif(os.name == "nt", reason="POSIX zone files: Windows has no /etc/localtime")
def test_a_zone_file_that_is_a_link_to_another_zone_keeps_its_own_name(tmp_path):
    """tz links installed as symlinks (Europe/Oslo -> Berlin): the path names the zone; it is not followed."""
    zi = tmp_path / "share" / "zoneinfo" / "Europe"
    zi.mkdir(parents=True)
    (zi / "Berlin").write_bytes(b"TZif")          # never read by the note
    os.symlink("Berlin", zi / "Oslo")
    line = note(tmp_path / "h", str(zi / "Oslo"))
    assert "This computer is on Europe/Oslo." in line and "Berlin" not in line


@pytest.mark.skipif(os.name == "nt", reason="POSIX zone files: Windows has no /etc/localtime")
def test_a_localtime_link_is_read_one_level_only(tmp_path):
    """/etc/localtime -> .../zoneinfo/Europe/Oslo, itself a link to Berlin: one readlink names Oslo."""
    zi = tmp_path / "usr" / "share" / "zoneinfo" / "Europe"
    zi.mkdir(parents=True)
    (zi / "Berlin").write_bytes(b"TZif")
    os.symlink("Berlin", zi / "Oslo")
    etc = tmp_path / "etc"
    etc.mkdir()
    os.symlink("../usr/share/zoneinfo/Europe/Oslo", etc / "localtime")
    line = note(tmp_path / "h", str(etc / "localtime"))
    assert "This computer is on Europe/Oslo." in line and "Berlin" not in line


def test_the_note_also_names_schedule_and_the_setup_steps_own_condition(tmp_path):
    line = note(tmp_path, "Asia/Calcutta")
    assert ("Ruby Controls asks for it under Setup, in First goal and topics, filled in with Asia/Kolkata, "
            "if you have no goals or notes yet; otherwise choose it under Schedule.") in line
    other = tmp_path / "ny"
    assert "To use another zone, choose it in Ruby Controls under Setup, in First goal and topics, or under " \
           "Schedule." in note(other, NY)
    blank = tmp_path / "blank"
    assert "Please choose yours in Ruby Controls under Setup, in First goal and topics, or under Schedule." \
        in note(blank, "EST+5")


def test_the_guide_says_who_the_setup_step_asks():
    text = GUIDE.read_text(encoding="utf-8")
    sect = " ".join(text.split("### Give Ruby a starting point", 1)[1].split("### ", 1)[0].split())
    assert ("The time zone is asked only when Ruby has never saved settings and you have no goals or notes yet") in sect
    assert "If you upgraded" not in sect
