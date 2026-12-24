"""#43 review (F3): a Turn off that could not remove one of Ruby's own entries (ruby-hands' grant_source, Ruby's
calendar profile's grant_sources) keeps a cleanup-only record of exactly those entries until each is confirmed
removed. Stop approvals (and Turn off) can then be pressed again after the relay is off; the page says what is left.
The record grants nothing and no other entry is ever touched. Invented world, no network."""
from __future__ import annotations

import json
import os

import pytest

from test_dayplan_live import queues  # noqa: F401  (fixture)
from test_relay_calendar import OWN, allow, cal, sources  # noqa: F401  (fixture)
from ruby import relay_assistant as ra, relay_setup
from ruby.calendar import setup as csetup

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Calendar writes explicitly refuse Windows")
FOREIGN = {"chat_id": "777", "user_id": "777"}           # another chat's calendar entry
FOREIGN_HANDS = {"chat_id": "777", "user_ids": ["777"]}  # another chat's ruby-hands entry


def press(w, op, **extra):
    pv = relay_setup.command(w.data, {"op": op, **extra}, now=w.clock())
    return pv, relay_setup.command(w.data, {"op": op, **extra, "confirm": pv["confirm"]}, now=w.clock())


def hands(w):
    return json.loads(ra.hands_file(w.data).read_text())


def test_a_calendar_entry_left_by_turn_off_can_be_removed_again_and_nothing_else_changes(cal, monkeypatch):
    allow(cal)
    entry = ra.calendar_entry(ra.approvals_binding(cal.data))
    path = cal.ws / "calendar.json"
    csetup.save(path, {**csetup.read(path), "grant_sources": [OWN, FOREIGN, entry]})
    real = csetup.save
    monkeypatch.setattr(csetup, "save", lambda p, doc: (_ for _ in ()).throw(PermissionError("invented refusal"))
                        if os.fspath(p) == os.fspath(path) else real(p, doc))
    _pv, off = press(cal, "off")
    assert off["off"] is True and off["calendar_entry_removed"] is False and off["cleanup"] == ["calendar"]
    st = relay_setup.command(cal.data, {"op": "status"}, now=cal.clock())["relay"]
    assert st["state"] == "off" and st["cleanup"] == ["calendar"]                    # the page says what is left
    assert ra.approvals_ready(cal.data) is None and ra.calendar_ready(cal.data) is None   # it grants nothing
    _pv, again = press(cal, "approvals", on=False)                                   # still refused: still left
    assert again["calendar_entry_removed"] is False and again["cleanup"] == ["calendar"]
    monkeypatch.setattr(csetup, "save", real)
    pv, done = press(cal, "approvals", on=False)                                     # Stop approvals, repeated
    assert "your Ruby calendar profile" in pv["says"]
    assert done["calendar_entry_removed"] is True and done["cleanup"] == []
    assert sources(cal) == [OWN, FOREIGN]                                            # only Ruby's own entry went
    assert relay_setup.command(cal.data, {"op": "status"}, now=cal.clock())["relay"]["cleanup"] == []
    with pytest.raises(relay_setup.SetupError, match="relay:not_bound"):
        relay_setup.command(cal.data, {"op": "approvals", "on": False}, now=cal.clock())


def test_turn_off_can_be_repeated_for_a_hands_entry_it_could_not_remove(cal):
    allow(cal)
    entry = ra.grant_entry(ra.approvals_binding(cal.data))
    raw = hands(cal)
    raw["grant_source"] = [*([raw["grant_source"]] if isinstance(raw["grant_source"], dict) else raw["grant_source"]),
                           FOREIGN_HANDS]
    ra.hands_file(cal.data).write_text(json.dumps(raw))
    good = ra.hands_file(cal.data).read_bytes()
    ra.hands_file(cal.data).write_bytes(b"{")                                        # unreadable just now
    _pv, off = press(cal, "off")
    assert off["hands_entry_removed"] is False and off["cleanup"] == ["hands"]
    ra.hands_file(cal.data).write_bytes(good)
    _pv, done = press(cal, "off")                                                    # Turn off, repeated
    assert done["off"] is True and done["hands_entry_removed"] is True and done["cleanup"] == []
    left = hands(cal)["grant_source"]
    left = left if isinstance(left, list) else [left]                               # one entry: the single form
    assert entry not in left and FOREIGN_HANDS in left and len(left) == len(raw["grant_source"]) - 1
    with pytest.raises(relay_setup.SetupError, match="relay:not_set_up"):
        relay_setup.command(cal.data, {"op": "off"}, now=cal.clock())


def test_a_complete_turn_off_keeps_no_record(cal):
    allow(cal)
    _pv, off = press(cal, "off")
    assert off["hands_entry_removed"] is True and off["calendar_entry_removed"] is True and "cleanup" not in off
    assert ra.cleanup_entries(cal.data) == [] and sources(cal) == [OWN]
