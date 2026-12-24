"""The install note names only zones Ruby Controls would fill in itself (review2-rest N2/P2, N3/P3).

Ruby Controls fills in the computer's zone as the browser reports it: ICU names a tz backward link by its main zone
(US/Eastern -> America/New_York, Asia/Istanbul -> Europe/Istanbul), Ruby's rename list then gives the current name, and
only names on its zone list (the tz ``zone.tab`` names plus UTC) are filled in. The install note named any link and any
``Etc/GMT+5`` as it was, so it promised a pre-fill Controls never shows. It now maps the same way: a ``zone.tab`` name
stays, a link is named by the zone it points to, and anything else gets the "not one Ruby can use" text.

The note also followed ``/etc/localtime`` one link level only, so a two-level chain read as "could not be read". It now
follows links until the first path inside a zoneinfo tree and stops there (a zone file that is itself a link, such as
Europe/Oslo -> Berlin, keeps its own name). Synthetic homes and the fake ``hermes`` CLI only.
"""
from __future__ import annotations

import os

import pytest

from test_install_zone_question import NY, note  # noqa: F401
from test_rubyctl import pytestmark  # noqa: F401

# What Chrome/ICU (node 24, ICU 79.1) reports for a computer on each link, after Ruby's rename list.
LINKS = {"US/Eastern": NY, "US/Pacific": "America/Los_Angeles", "Asia/Istanbul": "Europe/Istanbul",
         "Europe/Belfast": "Europe/London", "Canada/Eastern": "America/Toronto",
         "America/Fort_Wayne": "America/Indiana/Indianapolis", "Europe/Nicosia": "Asia/Nicosia",
         "Navajo": "America/Denver", "Iceland": "Atlantic/Reykjavik", "Pacific/Yap": "Pacific/Chuuk"}


@pytest.mark.parametrize("raw", sorted(LINKS))
def test_a_tz_link_is_never_named_as_it_is(tmp_path, raw):
    line = note(tmp_path, raw)
    assert f"filled in with {raw}" not in line and f"This computer is on {raw}" not in line


@pytest.mark.parametrize("raw", sorted(LINKS))
def test_a_tz_link_is_named_by_the_zone_ruby_controls_fills_in(tmp_path, raw):
    if not os.path.exists("/usr/share/zoneinfo/tzdata.zi"):
        pytest.skip("this host's tz database lists no links (no /usr/share/zoneinfo/tzdata.zi)")
    line = note(tmp_path, raw)
    want = LINKS[raw]
    if want == NY:
        assert f"This computer is on {NY} too." in line and "reschedule" not in line
    else:
        assert f"This computer is on {want}." in line and f"filled in with {want}," in line
    assert raw not in line


@pytest.mark.parametrize("raw", ["Etc/GMT+5", "Etc/GMT-14", "EST5EDT/x", "right/Europe/Oslo"])
def test_a_zone_not_on_ruby_controls_list_fills_in_nothing(tmp_path, raw):
    line = note(tmp_path, raw)
    assert f"This computer's time zone ({raw}) is not one Ruby can use, so nothing is filled in." in line
    assert "filled in with" not in line and "This computer is on" not in line


@pytest.mark.parametrize("raw", ["Europe/Oslo", "Asia/Kolkata", "America/Argentina/Buenos_Aires", "UTC"])
def test_a_zone_tab_name_keeps_its_own_name_even_when_it_is_also_a_link(tmp_path, raw):
    """Europe/Oslo is a link to Europe/Berlin in the tz database, but a zone of its own in zone.tab (and in ICU)."""
    assert f"This computer is on {raw}." in note(tmp_path, raw)


def test_without_a_zone_list_nothing_is_filled_in(monkeypatch, tmp_path):
    """No zone.tab anywhere this Python looks: the note cannot tell what Controls offers, so it names nothing."""
    import sys
    import zoneinfo

    import rubyctl
    monkeypatch.setattr(zoneinfo, "TZPATH", (str(tmp_path),))
    monkeypatch.setitem(sys.modules, "tzdata", None)
    assert rubyctl._zone_names() is None
    assert rubyctl._computer_zone("Europe/Oslo") == (None, "unread")


def _zoneinfo(tmp_path):
    zi = tmp_path / "usr" / "share" / "zoneinfo" / "Europe"
    zi.mkdir(parents=True)
    (zi / "Berlin").write_bytes(b"TZif")          # never read by the note
    os.symlink("Berlin", zi / "Oslo")
    return zi


@pytest.mark.skipif(os.name == "nt", reason="POSIX zone files: Windows has no /etc/localtime")
def test_probe_P3_a_two_level_localtime_chain_names_the_zone(tmp_path):
    """review2-rest probes/test_r2_rest_probe.py::test_probe_P3 'two-level chain', with the promised answer."""
    zi = _zoneinfo(tmp_path)
    alt, etc = tmp_path / "alt", tmp_path / "etc"
    alt.mkdir()
    etc.mkdir()
    os.symlink(zi / "Oslo", alt / "localtime")
    os.symlink(alt / "localtime", etc / "localtime")
    line = note(tmp_path / "h", str(etc / "localtime"))
    assert "This computer is on Europe/Oslo." in line and "Berlin" not in line


@pytest.mark.skipif(os.name == "nt", reason="POSIX zone files: Windows has no /etc/localtime")
def test_a_relative_three_level_chain_stops_at_the_first_zoneinfo_path(tmp_path):
    zi = _zoneinfo(tmp_path)
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    os.symlink(os.path.relpath(zi / "Oslo", b), b / "two")
    os.symlink("../b/two", a / "one")
    etc = tmp_path / "etc"
    etc.mkdir()
    os.symlink("../a/one", etc / "localtime")
    line = note(tmp_path / "h", str(etc / "localtime"))
    assert "This computer is on Europe/Oslo." in line and "Berlin" not in line


def test_a_link_loop_reads_as_could_not_be_read(tmp_path):
    etc = tmp_path / "etc"
    etc.mkdir()
    os.symlink("two", etc / "one")
    os.symlink("one", etc / "two")
    line = note(tmp_path / "h", str(etc / "one"))
    assert "This computer's time zone could not be read, so nothing is filled in." in line
