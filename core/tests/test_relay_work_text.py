"""Combine of #43 with #38: ``provider_runtime.resolve`` lets judged suggestions keep the relay handoff beside a host
full-text route (i43's one changed condition). Checked against #38's channel rules on the joined tree: no WORK text
takes the relay, by either path (the relay's judged-offer handoff or its full-text route), and Ruby's own Telegram stays
unused. World of ``test_relay_judge`` (fake model, invented records); no network, chat or real profile."""
from __future__ import annotations

from acting_helpers import T0, rec
from judge_helpers import collectors, decision, make_router, ready_script
from send_helpers import FakeTelegram
from test_relay_judge import relayed  # noqa: F401  (fixture)
from ruby import provider_runtime, relay_assistant as ra, sender, store, tick
from ruby.channel_contract import TextPolicy
from ruby import work_channels as wc

WORK = rec(300, "Invented quarterly staffing binder", lane="work")
WORK_TEXT = "Invented quarterly staffing binder is overdue."


def test_a_judged_work_suggestion_never_takes_the_relay(relayed):  # noqa: F811
    data, _root, aide, _clock = relayed
    r, _t, c = make_router(ready_script(decision("offer", item_ref="todoist:300", text=WORK_TEXT, trigger="overdue",
                                                 lane="work")))
    tg = FakeTelegram()
    host = provider_runtime.RuntimeHost(inventory=lambda: {}, full_text=lambda: ra.text_route(data))
    rt = provider_runtime.resolve(data, host)
    assert rt.text_route is not None                                  # the relay's full-text route is resolved
    row = tick.run(now=T0, collectors=collectors({"todoist": [WORK]}), judge_router=r, clock=c.monotonic,
                   transport=tg, host=host)
    aide.deliver()
    assert tg.calls == []
    assert all("staffing" not in m for m in aide.sent)                  # never handed to the assistant
    conn = store.open_existing(data)
    try:
        sent = conn.execute("SELECT COUNT(*) FROM deliveries WHERE status = 'sent'").fetchone()[0]
    finally:
        conn.close()
    assert sent == 0, row
    assert (row["decision"], row["reason"]) == ("gated_silent", "all_work_excluded")   # no route may carry WORK


def test_the_relay_route_refuses_work_text_on_every_send(relayed):  # noqa: F811
    data, _root, aide, clock = relayed
    route = ra.text_route(data)
    assert route is not None and wc.permission is not None
    conn = store.open_existing(data)
    try:
        r = sender.send_on_route(route, WORK_TEXT, None, work=True, now=clock(), data=data, ref="dayplan:9100",
                                 conn=conn)
        conn.commit()
        assert r.confirmed is False and r.state == "held"
        got = wc.deliver(route, WORK_TEXT, conn=conn, ref="dayplan:9101", now=clock(), policy=TextPolicy(work=True),
                         gate=lambda: None)
        assert got.confirmed is False and got.state in ("held", "refused")
    finally:
        conn.close()
    aide.deliver()
    assert all("staffing" not in m for m in aide.sent)
