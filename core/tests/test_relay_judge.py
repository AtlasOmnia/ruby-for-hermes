"""#43 round 2: the real tick's judged suggestion through the main assistant. Without approvals through the assistant
nothing that would change something is offered there (no reply line, no proposal: the plain suggestion still goes);
with them the day suggestion rides on its proposal as on Telegram and the confirmed person's ``go`` requests it.

World of ``test_day_suggestion`` (fake model, invented records) plus the relay of ``test_relay_assistant``. No network,
model, chat or real profile; Ruby's own Telegram is a fake that must stay unused.
"""
from __future__ import annotations

import json

import pytest

from acting_helpers import T0, incoming, queue_dirs
from judge_helpers import collectors, make_router, ready_script
from send_helpers import FakeTelegram
from test_day_suggestion import ITEM, LINE, OTHER, TEXT, offer, setup
from test_relay_assistant import Aide, Clock, _profile, enable_plugin_files
from ruby import provider_runtime, relay_assistant as ra, relay_setup, store, tick

CHAT = "5550001"


@pytest.fixture
def relayed(data_dir, tmp_path, monkeypatch):
    root = queue_dirs(tmp_path / "hands" / "workspace" / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    data = setup(data_dir, level="max", action_level="ask")
    clock = Clock(T0)
    monkeypatch.setattr(ra, "_clock", clock)
    aide = Aide(data, clock)
    enable_plugin_files(_profile(tmp_path, "aide"))
    relay_setup.command(data, {"op": "pair", "profile": "aide", "platform": "telegram",
                               "chat": ra.chat_digest("telegram", CHAT)}, now=clock())
    mid, = aide.deliver()
    assert aide.say("ok", reply_to=mid)["result"] == "paired"
    pv = relay_setup.command(data, {"op": "on"}, now=clock())
    relay_setup.command(data, {"op": "on", "confirm": pv["confirm"]}, now=clock())
    aide.poll()
    return data, root, aide, clock


def tick_once(data):
    r, _transport, c = make_router(ready_script(offer()))
    tg = FakeTelegram()
    host = provider_runtime.RuntimeHost(inventory=lambda: {}, full_text=lambda: ra.text_route(data))
    row = tick.run(now=T0, collectors=collectors({"todoist": [ITEM, OTHER]}), judge_router=r, clock=c.monotonic,
                   transport=tg, host=host)
    return row, tg


def proposals(data):
    conn = store.open_existing(data)
    try:
        return [dict(r) for r in conn.execute("SELECT status, offer_id FROM proposals")]
    finally:
        conn.close()


def test_without_approvals_the_plain_suggestion_goes_through_the_assistant(relayed):
    data, root, aide, clock = relayed
    row, tg = tick_once(data)
    assert tg.calls == []                                            # never Ruby's own Telegram
    assert row["suggestion"] == "rejected:relay_no_approval" and proposals(data) == []
    aide.deliver()
    assert TEXT in aide.sent[-1] and LINE not in aide.sent[-1] and "Reply go" not in aide.sent[-1]


def test_with_approvals_the_suggestion_and_its_go_work_as_on_telegram(relayed):
    data, root, aide, clock = relayed
    ws = root.parent
    (ws / "hands-manifest.json").write_text("{}")
    pv = relay_setup.command(data, {"op": "approvals", "on": True}, now=clock())
    relay_setup.command(data, {"op": "approvals", "on": True, "confirm": pv["confirm"]}, now=clock())
    (entry,) = json.loads((ws / "hands.json").read_text())["grant_source"]    # no hands.json before: only this one
    assert entry["chat_id"].startswith("imsg:") and CHAT not in json.dumps(entry)
    row, tg = tick_once(data)
    assert tg.calls == [] and row["suggestion"] == "offered"
    mid, = aide.deliver()
    assert f"{TEXT} {LINE}" in aide.sent[-1]
    got = aide.say("go", reply_to=mid)
    assert got["owner"] == "ruby" and proposals(data)[0]["status"] == "requested"
    (req,) = incoming(root)
    assert req["action_type"] == "todoist.reschedule"
