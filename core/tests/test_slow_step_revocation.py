"""fixC item 2: a permission removed while a slow step runs (an osascript read of a reminder, a Google call) wins over
the next write. Apple Reminders day changes: Hands' own ``reminders`` switch is read again from ``hands.json`` before
each write (``reminders off`` while the reminder is read: refused ``not_permitted``, nothing written). Ruby's own
calendar worker: the grant's source is read again from its ``calendar.json`` before the grant is consumed and before
every later write (Stop approvals or Turn off removing the relay's entry during a Google call: refused
``grant:source``, Ruby's own earlier writes of that request rolled back). A HOLD was already checked there. An undo is
still allowed as before. Invented reminders, a fake EventKit and a fake Google; no network."""
from __future__ import annotations

import json
import os

import pytest

import test_hands_reminders as R

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Reminders and calendar writes are macOS / POSIX here")


def test_reminders_off_while_the_reminder_is_read_writes_nothing(tmp_path):
    executor, p, log, r, authority = R.mods()
    rem = R.reminder()
    kit = R.FakeEventKit(**{R.RID: rem})
    data = R.configure(tmp_path / "hands")
    fired = []

    def read_then_off(req):
        if req["op"] == "get" and not fired:
            fired.append(1)
            raw = json.loads((data / "hands.json").read_text())
            raw.pop("reminders")
            (data / "hands.json").write_text(json.dumps(raw))
        return kit(req)
    resp, conn = R.run(data, R.build(p, r, rem), read_then_off)
    conn.close()
    assert (resp["status"], resp["code"]) == ("refused", "not_permitted") and kit.sets() == []
    assert kit.rems[R.RID]["due"] == rem["due"]


def test_an_unreadable_hands_config_during_the_read_writes_nothing(tmp_path):
    executor, p, log, r, authority = R.mods()
    rem = R.reminder()
    kit = R.FakeEventKit(**{R.RID: rem})
    data = R.configure(tmp_path / "hands")

    def read_then_break(req):
        if req["op"] == "get":
            (data / "hands.json").write_text("{not json")
        return kit(req)
    resp, conn = R.run(data, R.build(p, r, rem), read_then_break)
    conn.close()
    assert resp["code"] == "not_permitted" and kit.sets() == []


@pytest.fixture
def cal(tmp_path):
    pytest.importorskip("ruby_calendar_executor.calendar_fakes")
    from ruby_calendar_executor.calendar_fakes import HOME_CHAT, HOME_USER, RUBY_CAL, TZ_NAME, FakeResolver, \
        FakeService
    from ruby.calendar import queue as cq, setup as csetup, worker
    from ruby.missions import permissions
    ws = tmp_path / "ruby-calendar" / "workspace"
    permissions.make_private_dir(ws.parent)
    permissions.make_private_dir(ws)
    rws = tmp_path / "ruby-workspace"
    rws.mkdir(mode=0o700)
    qroot = cq.ensure(ws / "queue")
    cfgp = ws / "calendar.json"
    csetup.save(cfgp, {"calendar_id": RUBY_CAL, "queue_root": str(qroot), "data_dir": str(ws / "journal"),
                       "hold_file": str(rws / "HOLD"), "stop_file": str(rws / "STOP"),
                       "grant_sources": [{"chat_id": HOME_CHAT, "user_id": HOME_USER}], "time_zone": TZ_NAME,
                       "standing_policies": []})
    svc = FakeService()
    resolver = FakeResolver({"T100": "Payroll review", "T200": "Quote follow-up"})

    def drain(doc, now):
        from ruby_calendar_executor.calendar_fakes import grant_for
        grant_for(qroot, doc, issued=now)
        cq.enqueue(qroot, doc)
        return worker.drain(worker.load_config(cfgp), now=now, service_factory=lambda _c: svc,
                            resolver_factory=lambda _c: resolver)

    def stop_approvals():                  # what relay_setup._calendar_remove leaves: the entry gone
        csetup.save(cfgp, {**csetup.read(cfgp), "grant_sources": []})
    return type("C", (), dict(svc=svc, drain=drain, stop_approvals=staticmethod(stop_approvals), rws=rws))


def test_stop_approvals_during_the_first_google_write_stops_the_next_and_rolls_back(cal):
    from ruby_calendar_executor.calendar_fakes import NOW, create_block, request
    from ruby.calendar import protocol as P
    fired = []
    cal.svc.hooks.append(lambda op, kw: fired or (fired.append(op), cal.stop_approvals()))
    counts = cal.drain(request(P.CREATE, [create_block(1), create_block(2, start_h=3, task="T200")], now=NOW), NOW)
    assert counts == {"refused": 1}
    assert len([w for w in cal.svc.writes() if w[0] == "insert"]) == 1 and cal.svc.live() == {}


def test_stop_approvals_during_the_preflight_read_consumes_nothing_and_writes_nothing(cal):
    from ruby_calendar_executor.calendar_fakes import NOW, bid, create_block, request, t
    from ruby.calendar import protocol as P
    assert cal.drain(request(P.CREATE, [create_block(1)], now=NOW), NOW) == {"executed": 1}
    before = list(cal.svc.writes())
    cal.svc.read_hooks.append(lambda op, kw: (cal.stop_approvals(), cal.svc.read_hooks.clear()))
    counts = cal.drain(request(P.MOVE, [{"block_id": bid(1), "start": t(3), "end": t(3, 45)}], now=NOW), NOW)
    assert counts == {"refused": 1} and cal.svc.writes() == before


def test_with_the_entry_still_listed_both_requests_run(cal):
    from ruby_calendar_executor.calendar_fakes import NOW, bid, create_block, request, t
    from ruby.calendar import protocol as P
    assert cal.drain(request(P.CREATE, [create_block(1), create_block(2, start_h=3, task="T200")], now=NOW),
                     NOW) == {"executed": 1}
    assert cal.drain(request(P.MOVE, [{"block_id": bid(1), "start": t(5), "end": t(5, 45)}], now=NOW),
                     NOW) == {"executed": 1}
