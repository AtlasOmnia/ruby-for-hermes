"""#43 round 2: Max support's real composer over the main assistant. ``followups.step`` writes the check-in for an
agreed follow-up and sends it through the relay's full-text route (Ruby's own Telegram must stay unused); the
confirmed person's reply ``done`` in the assistant's chat closes it on the same path as a Telegram reply.

Invented Max world (``max_world``) and the relay stand-in of ``test_relay_assistant``. No network, model or chat.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

import max_world as mw
from max_world import t
from send_helpers import FakeTelegram
from test_max_followups import REF, TITLE, agree, snap
from test_relay_assistant import Aide, Clock, _profile, enable_plugin_files
from ruby import followups, paths, relay_assistant as ra, relay_setup, store, work_channels

CHAT = "5550001"


@pytest.fixture
def world(tmp_path, monkeypatch):
    e = mw.make_env(tmp_path / "w")
    for k in e["unset"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in e["env"].items():
        monkeypatch.setenv(k, v)
    data = e["data"]
    mw.setup(data, commitments={})
    followups.set_mode(data, "live", by="test", now=t(12, day=20))
    clock = Clock(t(12, 0))
    monkeypatch.setattr(ra, "_clock", clock)
    aide = Aide(data, clock)
    enable_plugin_files(_profile(tmp_path / "w", "aide"))
    relay_setup.command(data, {"op": "pair", "profile": "aide", "platform": "telegram",
                               "chat": ra.chat_digest("telegram", CHAT)}, now=clock())
    mid, = aide.deliver()
    assert aide.say("ok", reply_to=mid)["result"] == "paired"
    pv = relay_setup.command(data, {"op": "on"}, now=clock())
    relay_setup.command(data, {"op": "on", "confirm": pv["confirm"]}, now=clock())

    def step(_seconds):                       # the assistant delivers while Ruby waits for its receipt
        clock.now += timedelta(seconds=0.5)
        aide.deliver(store_too=False)
    monkeypatch.setattr(ra, "_pause", step)
    return data, clock, aide


def test_the_real_checkin_composer_sends_through_the_assistant_and_done_there_closes_it(world):
    data, clock, aide = world
    fid = agree(data, t(17, 0))
    clock.now = t(17, 0)
    aide.poll()                                                      # the assistant is running
    tg = FakeTelegram()
    conn = store.open_store(data)
    try:
        route = ra.text_route(data)
        assert route is not None
        with work_channels.scoped(route):                           # exactly how tick.run scopes the host route
            out = followups.step(conn, data=data, cfg=paths.load_config(data), snap=snap(), now=t(17, 0),
                                 transport=tg, label="WORK")
    finally:
        conn.close()
    assert out["sent"] == 1 and tg.calls == []                       # never Ruby's own Telegram
    text = aide.sent[-1]
    assert TITLE in text and aide.sent.count(text) == 1
    row = mw._q(data, "SELECT state, message_id, chat_id FROM followups WHERE id = ?", fid)[0]
    assert row["state"] == "sent" and row["message_id"] == str(aide.next_id)
    got = aide.say("done", reply_to=row["message_id"])
    assert got["owner"] == "ruby"
    assert mw._q(data, "SELECT state FROM followups WHERE id = ?", fid)[0]["state"] == "done"
    assert mw._q(data, "SELECT kind, counted, surface FROM send_ledger ORDER BY id") == [
        {"kind": "checkin", "counted": 1, "surface": "support"},     # the same shared budget as on Telegram
        {"kind": "confirm", "counted": 0, "surface": "control"}]     # its short confirmation, as phone.confirm
    assert REF
