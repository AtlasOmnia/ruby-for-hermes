"""#43 with #45: day-plan calendar blocks through the main assistant, end to end. The relay's Allow approvals step adds
one entry for exactly this relay's chat and person to Ruby's own calendar profile (ruby-calendar); a relay reply ``go``
-> a calendar request -> the #45 executor with a fake Google calendar -> its result -> the calendar sentence once in
the next day-plan message through the assistant. Invented world, in-process assistant stand-in, no network."""
from __future__ import annotations

import json
import os
from datetime import timedelta

import pytest

from dayplan_helpers import FakeClock, ROUTER_CFG, Routed, events, t
from send_helpers import FakeTelegram
from test_dayplan_live import CAL, live, plan_doc, queues, world  # noqa: F401  (fixture)
from test_relay_assistant import Aide, Clock, OTHER, _profile, enable_plugin_files
from acting_helpers import incoming, queue_dirs
from ruby import host_relay as hr, paths, phone, provider_runtime, relay_assistant as ra, relay_setup, router, store
from ruby import tick
from ruby.calendar import setup as csetup, worker
from ruby.dayplan import driver
from ruby_calendar_executor.calendar_fakes import FakeService

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Calendar writes explicitly refuse Windows")
OWN = {"chat_id": "424242", "user_id": "424242"}      # an existing entry (Ruby's own Telegram): never changed


@pytest.fixture
def cal(tmp_path, monkeypatch, queues):  # noqa: F811
    root = tmp_path / "hermes"
    data = root / "profiles" / "ruby" / "workspace"
    data.mkdir(parents=True, mode=0o700)
    monkeypatch.setenv("RUBY_DATA", str(data))
    for k in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "HERMES_HOME", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    calq, handq = queues
    live(data)
    store.open_store(data).close()
    clock = Clock(t(7, 40))
    monkeypatch.setattr(ra, "_clock", clock)
    aide = Aide(data, clock)
    enable_plugin_files(_profile(root, "aide"))
    relay_setup.command(data, {"op": "pair", "profile": "aide", "platform": "telegram",
                               "chat": ra.chat_digest("telegram", "5550001")}, now=clock())
    mid, = aide.deliver()
    assert aide.say("ok", reply_to=mid)["result"] == "paired"
    pv = relay_setup.command(data, {"op": "on"}, now=clock())
    relay_setup.command(data, {"op": "on", "confirm": pv["confirm"]}, now=clock())
    outcome = {"v": "sent"}

    def step(_seconds):
        clock.now += timedelta(seconds=0.5)
        aide.deliver(outcome["v"], store_too=False)
    monkeypatch.setattr(ra, "_pause", step)
    queue_dirs(handq)
    (handq.parent / "hands-manifest.json").write_text("{}")             # ruby-hands is installed
    ws = data.parent.parent / "ruby-calendar" / "workspace"              # Ruby's own calendar setup (#45)
    ws.mkdir(parents=True, mode=0o700)
    csetup.save(ws / "calendar-manifest.json", {"files": {}, "job_id": "invented"})
    csetup.save(ws / "owned-calendar.json", {"calendar_id": CAL, "state": "verified"})
    csetup.save(ws / "calendar.json", {
        "calendar_id": CAL, "queue_root": str(calq), "data_dir": str(ws / "journal"), "hold_file": str(data / "HOLD"),
        "stop_file": str(data / "STOP"), "grant_sources": [OWN], "time_zone": "America/New_York",
        "standing_policies": []})
    return type("W", (), dict(data=data, clock=clock, aide=aide, calq=calq, handq=handq, ws=ws, outcome=outcome,
                              root=root))


def sources(w):
    return csetup.read(w.ws / "calendar.json")["grant_sources"]


def allow(w):
    pv = relay_setup.command(w.data, {"op": "approvals", "on": True}, now=w.clock())
    out = relay_setup.command(w.data, {"op": "approvals", "on": True, "confirm": pv["confirm"]}, now=w.clock())
    return pv, out


def stop_approvals(w):
    pv = relay_setup.command(w.data, {"op": "approvals", "on": False}, now=w.clock())
    return relay_setup.command(w.data, {"op": "approvals", "on": False, "confirm": pv["confirm"]}, now=w.clock())


def run_tick(w, at, plans=None):
    w.clock.now = at
    w.aide.poll()
    host = provider_runtime.RuntimeHost(inventory=lambda: {}, full_text=lambda: ra.text_route(w.data))
    fc = FakeClock()
    r = router.Router(dict(ROUTER_CFG), transport=Routed(plans=plans or [plan_doc()]), clock=fc.monotonic,
                      sleep=fc.sleep)
    return tick.run(now=at, collectors=world().collectors(), judge_router=r, clock=fc.monotonic,
                    transport=FakeTelegram(), host=host)


def plan_mid(w):
    rows = [r for r in events(w.data, "ping", ping_kind="plan_offer") if r["outcome"] == "sent"]
    return rows[-1]["message_id"]


def drain(w, at, service):
    return worker.drain(worker.load_config(w.ws / "calendar.json"), now=at, service_factory=lambda _: service)


def test_allow_approvals_names_the_calendar_and_adds_exactly_one_entry_beside_the_others(cal):
    pv, out = allow(cal)
    assert pv["calendar"] is True and "Ruby calendar profile (ruby-calendar)" in pv["says"]
    entry = ra.calendar_entry(ra.approvals_binding(cal.data))
    assert sources(cal) == [OWN, entry] and out["calendar"] == "on" and out["calendar_entry"] == "added"
    assert entry["chat_id"].startswith("imsg:") and "5550001" not in json.dumps(entry)    # pointers only
    assert ra.calendar_ready(cal.data) is True
    allow(cal)                                                        # again: nothing duplicated or reused
    assert sources(cal) == [OWN, entry]
    off = stop_approvals(cal)
    assert off["calendar_entry_removed"] is True and sources(cal) == [OWN]
    assert ra.calendar_view(cal.data) == "off"


def test_go_through_the_assistant_reaches_the_ruby_calendar_and_the_result_rides_the_next_message_once(cal):
    allow(cal)
    run_tick(cal, t(8, 0))
    assert "calendar" in cal.aide.sent[-1].lower()                  # the plan offers its calendar blocks
    got = cal.aide.say("go", reply_to=plan_mid(cal))
    assert got["owner"] == "ruby" and got["result"] == "handled"
    docs = incoming(cal.calq)
    assert len(docs) >= 1 and incoming(cal.handq) == []
    service = FakeService()
    assert drain(cal, t(8, 1), service) == {"executed": len(docs)}
    assert len(service.live(CAL)) >= 1
    sent = len(cal.aide.sent)
    for hh in (9, 10, 11, 12, 13):                                    # the day's check-ins through the assistant
        run_tick(cal, t(hh, 1))
    later = cal.aide.sent[sent:]
    assert len(later) >= 2 and all(m.startswith("[D1] ") for m in later)
    carried = [m for m in later if "Calendar update:" in m]
    assert carried == [later[0]] and carried[0].count("Calendar update:") == 1      # the next message, once
    assert f"Calendar update: {len(docs)} changes confirmed; 0 changes could not be confirmed." in carried[0]


def test_a_known_no_send_through_the_assistant_gives_the_sentence_back(cal, monkeypatch):
    allow(cal)
    run_tick(cal, t(8, 0))
    cal.aide.say("go", reply_to=plan_mid(cal))
    drain(cal, t(8, 1), FakeService())
    from ruby.dayplan import calq
    conn = store.open_existing(cal.data)
    try:
        conn.execute("BEGIN")
        text, ids = calq.with_result_notice(conn, cal.data, "An invented check-in.", max_chars=4096)
        assert ids and text.count("Calendar update:") == 1
        conn.rollback()
    finally:
        conn.close()
    cal.outcome["v"] = "not_sent"                                     # the assistant declines every handoff
    route = ra.text_route(cal.data)
    from ruby import sender
    conn = store.open_existing(cal.data)
    try:
        r = sender.send_on_route(route, "[D1] An invented check-in.", None, work=False, now=cal.clock(),
                                 data=cal.data, ref="dayplan:9001", conn=conn)
        conn.commit()
        assert r.confirmed is False and r.state in ("held", "refused", "not_sent")
        cal.outcome["v"] = "sent"
        r = sender.send_on_route(route, "[D1] Another invented check-in.", None, work=False, now=cal.clock(),
                                 data=cal.data, ref="dayplan:9002", conn=conn)
        conn.commit()
        assert r.confirmed
    finally:
        conn.close()
    assert cal.aide.sent[-1].count("Calendar update:") == 1


@pytest.mark.parametrize("how", ["other_person", "other_profile", "entry_removed", "approvals_off", "hold", "stop"])
def test_refusals(cal, how):
    allow(cal)
    entry = ra.calendar_entry(ra.approvals_binding(cal.data))
    run_tick(cal, t(8, 0))
    mid = plan_mid(cal)
    if how == "entry_removed":                                        # taken out of calendar.json by hand
        cfg = csetup.read(cal.ws / "calendar.json")
        csetup.save(cal.ws / "calendar.json", {**cfg, "grant_sources": [OWN]})
        assert ra.calendar_ready(cal.data) is False and ra.calendar_view(cal.data) == "missing"
    if how == "approvals_off":
        stop_approvals(cal)
    if how == "hold":
        paths.hold_path(cal.data).write_text("phone stop")
    if how == "stop":
        cal.clock.now += timedelta(minutes=1)
        phone.write_stop(cal.data, command="stop", now=cal.clock(), source={"chat_id": "424242", "message_id": "5",
                                                                            "user_id": "424242"})
        cal.clock.now += timedelta(minutes=1)
    if how == "other_person":
        got = cal.aide.say("go", reply_to=mid, user=OTHER, name="Pat")
        assert got["result"] == "not_owner"
    elif how == "other_profile":
        other = Aide(cal.data, cal.clock, profile="someone-else")
        got = other.say("go", reply_to=mid)
        assert got["owner"] == "assistant" and got["result"] == "other_chat"
    else:
        got = cal.aide.say("go", reply_to=mid)
        assert got["owner"] == "ruby"
        if how in ("entry_removed", "approvals_off"):                 # accepted as a plan, nothing to the calendar
            assert got["reply"] == "Ruby: " + driver.GO_CONFIRM["accepted_relay"]
    assert incoming(cal.calq) == []
    assert list((cal.calq / "grants").glob("*.json")) == []
    if how in ("other_person", "other_profile", "hold", "stop"):
        assert entry in sources(cal)                                  # a refusal changes no settings


def test_a_plan_sent_before_approvals_never_gains_calendar_blocks_at_go(cal):
    run_tick(cal, t(8, 0))                                            # no calendar entry yet: the no-calendar plan
    assert "calendar" not in cal.aide.sent[-1].lower()
    cal.clock.now += timedelta(minutes=2)
    allow(cal)
    assert ra.calendar_ready(cal.data) is True
    got = cal.aide.say("go", reply_to=plan_mid(cal))
    assert got["reply"] == "Ruby: " + driver.GO_CONFIRM["accepted_relay"] and incoming(cal.calq) == []


def test_someone_with_their_own_calendar_tool_keeps_the_no_calendar_plan(cal):
    (cal.ws / "calendar-manifest.json").unlink()                      # not Ruby's own setup: never written
    before = (cal.ws / "calendar.json").read_bytes()
    pv, out = allow(cal)
    assert pv["calendar"] is False and "calendar" not in pv["says"].lower() and "calendar" not in out
    assert (cal.ws / "calendar.json").read_bytes() == before
    assert ra.calendar_view(cal.data) == "not_set_up"
    run_tick(cal, t(8, 0))
    got = cal.aide.say("go", reply_to=plan_mid(cal))
    assert got["reply"] == "Ruby: " + driver.GO_CONFIRM["accepted_relay"] and incoming(cal.calq) == []
    off = stop_approvals(cal)
    assert off["calendar_entry_removed"] is False or (cal.ws / "calendar.json").read_bytes() == before
    assert (cal.ws / "calendar.json").read_bytes() == before


def test_partial_write_controls_says_which_part_is_on_and_removal_can_be_repeated(cal, monkeypatch):
    real = csetup.save
    monkeypatch.setattr(csetup, "save", lambda *a, **k: (_ for _ in ()).throw(OSError("invented disk error")))
    pv, out = allow(cal)
    assert pv["calendar"] is True and out["approvals"] == "on" and out["calendar_entry"] == "failed"
    assert out["calendar"] == "missing" and ra.approvals_ready(cal.data) is True
    assert ra.calendar_ready(cal.data) is False                       # approvals cover suggested changes only
    run_tick(cal, t(8, 0))
    assert "calendar" not in cal.aide.sent[-1].lower()
    monkeypatch.setattr(csetup, "save", real)
    allow(cal)                                                        # allowing again completes it
    assert ra.calendar_view(cal.data) == "on"
    monkeypatch.setattr(csetup, "save", lambda *a, **k: (_ for _ in ()).throw(OSError("invented disk error")))
    off = stop_approvals(cal)
    assert off["approvals"] == "off" and off["hands_entry_removed"] is True and off["calendar_entry_removed"] is False
    assert ra.calendar_ready(cal.data) is False                       # the choice is off: nothing goes there
    assert ra.calendar_view(cal.data) == "left"
    monkeypatch.setattr(csetup, "save", real)
    again = stop_approvals(cal)
    assert again["calendar_entry_removed"] is True and sources(cal) == [OWN]
    assert ra.calendar_view(cal.data) == "off"


def test_turning_the_relay_off_removes_exactly_its_calendar_entry(cal):
    allow(cal)
    out = relay_setup.command(cal.data, {"op": "off"}, now=cal.clock())
    if "confirm" in out and "off" not in out:
        out = relay_setup.command(cal.data, {"op": "off", "confirm": out["confirm"]}, now=cal.clock())
    assert out["calendar_entry_removed"] is True and sources(cal) == [OWN]
