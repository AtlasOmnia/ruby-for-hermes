"""#43: a day plan through the main assistant, end to end on the real tick and Day Driver (invented world of
``test_dayplan_live``). The assistant is the in-process stand-in of ``test_relay_assistant``; Ruby's own Telegram is a
fake that must stay unused. No network, chat or real profile."""
from __future__ import annotations

from datetime import timedelta

import pytest

from dayplan_helpers import FakeClock, ROUTER_CFG, Routed, events, t
from send_helpers import FakeTelegram
from test_dayplan_live import live, plan_doc, queues, world  # noqa: F401  (fixture)
from test_relay_assistant import OK, Aide, Clock, OTHER, _profile, enable_plugin_files
from acting_helpers import incoming, queue_dirs
from send_helpers import Boom
from ruby.dayplan import driver
from ruby import acting, host_relay as hr, relay_assistant as ra, provider_runtime, relay_setup, router, sender, store, tick


@pytest.fixture
def relay(data_dir, tmp_path, monkeypatch, queues):  # noqa: F811
    live(data_dir)
    store.open_store(data_dir).close()                 # an installed Ruby has its store
    clock = Clock(t(7, 40))
    monkeypatch.setattr(ra, "_clock", clock)
    aide = Aide(data_dir, clock)
    enable_plugin_files(_profile(tmp_path, "aide"))
    relay_setup.command(data_dir, {"op": "pair", "profile": "aide", "platform": "telegram",
                                   "chat": ra.chat_digest("telegram", "5550001")}, now=clock())
    mid, = aide.deliver()
    assert aide.say("ok", reply_to=mid)["result"] == "paired"
    pv = relay_setup.command(data_dir, {"op": "on"}, now=clock())
    relay_setup.command(data_dir, {"op": "on", "confirm": pv["confirm"]}, now=clock())

    def step(_seconds):       # the assistant answers while Ruby waits for its receipt
        clock.now += timedelta(seconds=0.5)
        aide.deliver(store_too=False)
    monkeypatch.setattr(ra, "_pause", step)
    return data_dir, clock, aide


def run_tick(data_dir, clock, aide, tg):
    clock.now = t(8, 0)
    aide.poll()                                        # the assistant is running
    host = provider_runtime.RuntimeHost(inventory=lambda: {}, full_text=lambda: ra.text_route(data_dir))
    fc = FakeClock()
    r = router.Router(dict(ROUTER_CFG), transport=Routed(plans=[plan_doc()]), clock=fc.monotonic, sleep=fc.sleep)
    return tick.run(now=t(8, 0), collectors=world().collectors(), judge_router=r, clock=fc.monotonic, transport=tg,
                    host=host)


def plan_event(data_dir):
    rows = events(data_dir, "ping", ping_kind="plan_offer")
    assert len(rows) == 1
    return rows[0]


def accepted(data_dir):
    conn = store.open_existing(data_dir)
    try:
        row = conn.execute("SELECT accepted_at FROM day_plans").fetchone()
        return row is not None and row[0] is not None
    finally:
        conn.close()


def test_the_day_plan_goes_through_the_assistant_and_a_quoted_go_accepts_it(relay):
    data_dir, clock, aide = relay
    tg = FakeTelegram()
    run_tick(data_dir, clock, aide, tg)
    assert tg.calls == []                              # never Ruby's own Telegram while the relay is on
    ev = plan_event(data_dir)
    assert ev["outcome"] == "sent" and ev["message_id"] == str(aide.next_id)
    assert ev["chat_id"] == hr.route(data_dir).chat_ref and aide.sent[-1].startswith(f"[D")
    assert "Quarterly incident binder" not in "".join(aide.sent)      # the work item never goes this way
    assert aide.say("go", reply_to=ev["message_id"], user=OTHER, name="Pat")["result"] == "not_owner"
    assert not accepted(data_dir)
    got = aide.say("go", reply_to=ev["message_id"])
    assert got["owner"] == "ruby" and got["result"] == "handled" and accepted(data_dir)
    assert got["reply"] is None or got["reply"].startswith("Ruby: ")


def test_an_unquoted_go_is_rubys_only_while_the_plan_is_the_one_waiting_message(relay):
    data_dir, clock, aide = relay
    run_tick(data_dir, clock, aide, FakeTelegram())
    assert aide.poll()["unquoted"] == ["go"]
    assert aide.say("go", forwarded=True)["owner"] == "assistant"     # a forward is never the user's answer
    got = aide.say("go")
    assert got["owner"] == "ruby" and accepted(data_dir)
    assert aide.poll()["unquoted"] == [] and aide.say("go")["owner"] == "assistant"    # nothing waits any more


def test_day_plans_stay_off_while_the_assistant_is_off(relay):
    data_dir, clock, aide = relay
    tg = FakeTelegram()
    clock.now = t(8, 0)
    host = provider_runtime.RuntimeHost(inventory=lambda: {}, full_text=lambda: ra.text_route(data_dir))
    assert provider_runtime.resolve(data_dir, host).fence("dayplan") == "channel:relay_only"   # last poll 7:40
    fc = FakeClock()
    r = router.Router(dict(ROUTER_CFG), transport=Routed(plans=[plan_doc()]), clock=fc.monotonic, sleep=fc.sleep)
    tick.run(now=t(8, 0), collectors=world().collectors(), judge_router=r, clock=fc.monotonic, transport=tg,
             host=host)
    assert events(data_dir, "ping", ping_kind="plan_offer") == [] and tg.calls == []


def test_quiet_hours_still_apply_on_rubys_side(relay):
    data_dir, clock, aide = relay
    tg = FakeTelegram()
    clock.now = t(23, 30)                              # inside the default quiet hours
    aide.poll()
    n = len(aide.sent)
    host = provider_runtime.RuntimeHost(inventory=lambda: {}, full_text=lambda: ra.text_route(data_dir))
    fc = FakeClock()
    r = router.Router(dict(ROUTER_CFG), transport=Routed(plans=[plan_doc()]), clock=fc.monotonic, sleep=fc.sleep)
    tick.run(now=t(23, 30), collectors=world().collectors(), judge_router=r, clock=fc.monotonic, transport=tg,
             host=host)
    assert len(aide.sent) == n and tg.calls == []
    assert [e for e in events(data_dir, "ping") if e["outcome"] == "sent"] == []


# ---------------------------------------------------------------- #43 round 2: a waiting go on a change, a plan, both

@pytest.fixture
def approving(relay, tmp_path, queues):  # noqa: F811
    data_dir, clock, aide = relay
    calq, handq = queues
    queue_dirs(handq)
    (handq.parent / "hands-manifest.json").write_text("{}")            # ruby-hands is installed
    pv = relay_setup.command(data_dir, {"op": "approvals", "on": True}, now=clock())
    relay_setup.command(data_dir, {"op": "approvals", "on": True, "confirm": pv["confirm"]}, now=clock())
    assert ra.approvals_ready(data_dir) is True
    return data_dir, clock, aide, handq


def change_offer(data_dir, clock, aide):
    conn = store.open_existing(data_dir)
    try:
        oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="todoist:1",
                                 text="Move the library return to tomorrow? Reply go and I'll do it (undo within 24 h).",
                                 now=clock(), band="weekday", kind="offer", shadow=False,
                                 expires_at=clock() + timedelta(hours=3))
        acting.create_proposal(conn, kind="judge", action_type="todoist.reschedule", level="ask",
                               plan=[{"id": "1", "seen": "0123456789abcdef", "due_date": "2026-11-24"}],
                               origin_lane="personal", offer_id=oid, now=clock(), reason_ref="todoist:1",
                               evidence_sources=["todoist"])
        assert sender.deliver_offer(conn, oid, data=data_dir, now=clock(), transport=Boom(), revalidate=OK,
                                    work_taint=False, channel_binding=hr.route(data_dir)) == "unconfirmed"
    finally:
        conn.close()
    mid, = aide.deliver()
    return mid


def proposal_status(data_dir):
    conn = store.open_existing(data_dir)
    try:
        return conn.execute("SELECT status FROM proposals").fetchone()[0]
    finally:
        conn.close()


def waiting_world(approving, waiting):
    data_dir, clock, aide, handq = approving
    mids = []
    if waiting in ("plan", "both"):
        run_tick(data_dir, clock, aide, FakeTelegram())
        mids.append(plan_event(data_dir)["message_id"])
    if waiting in ("change", "both"):
        clock.now = t(9, 30)
        aide.poll()
        mids.append(change_offer(data_dir, clock, aide))
    return mids


@pytest.mark.parametrize("waiting", ["change", "plan", "both"])
@pytest.mark.parametrize("kw", [dict(user=OTHER, name="Pat"), dict(chat="-1007", chat_type="group"), dict(is_bot=True),
                                dict(forwarded=True), dict(edited=True), dict(late=True)],
                         ids=["other_person", "group", "assistant", "forward", "edit", "late"])
def test_go_from_anyone_else_a_group_the_assistant_a_forward_an_edit_or_a_late_update_approves_nothing(
        approving, waiting, kw):
    data_dir, clock, aide, handq = approving
    mids = waiting_world(approving, waiting)
    kw = dict(kw)
    if kw.pop("late", False):
        kw = dict(sent_at=clock() - timedelta(minutes=40))
    for mid in [*mids, None]:
        aide.say("go", reply_to=mid, **kw)
    assert not accepted(data_dir) and incoming(handq) == []
    if waiting != "plan":
        assert proposal_status(data_dir) == "offered"


def test_with_both_waiting_an_unquoted_go_is_the_assistants_and_quoted_ones_approve_each(approving):
    data_dir, clock, aide, handq = approving
    plan_mid, change_mid = waiting_world(approving, "both")
    assert aide.poll()["unquoted"] == []
    assert aide.say("go")["owner"] == "assistant" and not accepted(data_dir)
    assert aide.say("go", reply_to=plan_mid)["owner"] == "ruby" and accepted(data_dir)
    got = aide.say("go", reply_to=change_mid)
    assert got["owner"] == "ruby" and proposal_status(data_dir) == "requested" and len(incoming(handq)) == 1
    repeat = aide.say("go", reply_to=change_mid, mid=str(aide.next_id))   # the same update again
    assert repeat["result"] == "replay" and len(incoming(handq)) == 1


@pytest.mark.parametrize("approvals", [False, True])
def test_through_the_assistant_a_plan_offers_no_calendar_change_and_go_says_so(relay, queues, approvals):  # noqa: F811
    data_dir, clock, aide = relay
    calq, handq = queues
    if approvals:
        queue_dirs(handq)
        (handq.parent / "hands-manifest.json").write_text("{}")
        pv = relay_setup.command(data_dir, {"op": "approvals", "on": True}, now=clock())
        relay_setup.command(data_dir, {"op": "approvals", "on": True, "confirm": pv["confirm"]}, now=clock())
    run_tick(data_dir, clock, aide, FakeTelegram())
    ev = plan_event(data_dir)
    assert "calendar" not in aide.sent[-1].lower()                  # no calendar change is offered
    got = aide.say("go", reply_to=ev["message_id"])
    assert got["owner"] == "ruby" and accepted(data_dir)
    assert got["reply"] == "Ruby: " + driver.GO_CONFIRM["accepted_relay"]
    assert incoming(calq) == [] and incoming(handq) == []


def test_a_reply_to_any_part_of_a_split_day_plan_is_rubys(relay, monkeypatch):
    data_dir, clock, aide = relay

    def step(_seconds):       # Hermes split the plan into three parts: one id each, the first is Ruby's record
        clock.now += timedelta(seconds=0.5)
        aide.deliver(store_too=False, pieces=3)
    monkeypatch.setattr(ra, "_pause", step)
    run_tick(data_dir, clock, aide, FakeTelegram())
    first = plan_event(data_dir)["message_id"]
    last = str(int(first) + 2)
    assert last in aide.poll()["anchors"]
    got = aide.say("go", reply_to=last)
    assert got["owner"] == "ruby" and accepted(data_dir)
