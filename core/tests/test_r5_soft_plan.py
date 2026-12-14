"""R5 fix 1 -- the soft plan. A live day plan that is not accepted (no reply ``go``) still gets its start nudges and
end checks under exactly the same caps / quiet hours / busy rule / global budget / HOLD / validator, in wording that
claims no calendar block; nothing goes on the calendar, no calendar / Todoist request is made from its replies, and no
conflict question is asked. A later reply ``go`` still accepts it (from then the calendar behaviour applies); a
tapback can never accept it. Invented world (the S16c live world); fakes and temp queues only."""
from __future__ import annotations

from datetime import timedelta

from dayplan_helpers import World, blocks, cal, events, item, pin_check_in_style, q, run, t, task
from send_helpers import CHAT
from test_dayplan_live import (TICKS, check_msg, hands_incoming, incoming, plan_doc, plan_msg, planned, reply,  # noqa: F401
                               sent, world, _conn)
from test_dayplan_live import queues  # noqa: F401  (fixture)


def _block_pings(data_dir, outcome="sent"):
    return [e for e in events(data_dir, "ping") if e["ping_kind"] != "plan_offer" and e["outcome"] == outcome]


def test_unaccepted_plan_sends_soft_nudges_and_end_checks_without_calendar_requests(data_dir, queues):
    pin_check_in_style(data_dir)                          # legacy wording pinned (quick_replies)
    calq, handq = queues
    w, r, tg = planned(data_dir)
    for hh, mm in TICKS:
        run(t(hh, mm), w, r, tg)
    got = _block_pings(data_dir)
    kinds = {e["ping_kind"] for e in got}
    assert {"start_nudge", "end_check"} <= kinds
    assert not [e for e in events(data_dir, "ping") if e["reason"] == "not_accepted"]
    assert incoming(calq) == [] and hands_incoming(handq) == []
    assert {b["cal"] for b in blocks(data_dir)} == {None}
    assert q(data_dir, "SELECT accepted_at FROM day_plans")[0]["accepted_at"] is None
    texts = tg.texts()[1:]
    assert len(texts) == len(got)
    for x in texts:                                       # never claims a calendar block, never offers tomorrow
        assert "block now" not in x and "calendar" not in x.lower() and "tomorrow" not in x
    assert any("planned for now" in x for x in texts)
    assert any(x.endswith("done? Reply done · +30 · later · skip") for x in texts)
    ticks = q(data_dir, "SELECT sum(dayplan_pings) n FROM ticks")[0]["n"]
    assert ticks == len(got)                              # counted as pings (the caps / digest counters)


def test_soft_plan_pings_obey_the_daily_cap_and_spacing(data_dir, queues):
    calq, _ = queues
    w = World()
    for i in range(1, 9):
        w.add(task(i, "2026-11-23", title=f"Invented task {i}"))
    doc = {"items": [item(f"todoist:{i}", 10) for i in range(1, 9)]}
    w, r, tg = planned(data_dir, w=w, doc=doc, caps={"weekday": 3})
    now = t(8, 0)
    for _ in range(60):
        now += timedelta(minutes=10)
        run(now, w, r, tg)
    real = _block_pings(data_dir)
    assert len(real) == 3 and len(tg.calls) == 4         # + the plan message (never counted)
    from datetime import datetime
    for a, b in zip(real, real[1:]):
        assert datetime.fromisoformat(b["at"]) - datetime.fromisoformat(a["at"]) >= timedelta(minutes=20)
    reasons = {e["reason"] for e in events(data_dir, "ping") if e["outcome"] == "suppressed"}
    assert "daily_cap" in reasons and "not_accepted" not in reasons
    assert incoming(calq) == []
    n = q(data_dir, "SELECT count(*) n FROM send_ledger WHERE kind = 'ping' AND counted = 1")[0]["n"]
    assert n == 3                                         # the one global budget counts every soft ping


def test_soft_plan_hold_sends_nothing(data_dir, queues):
    from ruby import paths
    w, r, tg = planned(data_dir)
    paths.hold_path(data_dir).write_text("hold")
    for hh, mm in TICKS[:3]:
        run(t(hh, mm), w, r, tg)
    assert len(tg.calls) == 1 and _block_pings(data_dir) == []


def test_soft_plan_busy_meeting_suppresses_the_ping(data_dir, queues):
    w = world()
    w.add(cal("call", "2026-11-23T09:15:00-05:00", end="2026-11-23T10:00:00-05:00", title="Vendor call"),
          appears=t(9, 12))
    w, r, tg = planned(data_dir, w=w)
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    check = events(data_dir, "ping", ping_kind="end_check")
    assert len(check) == 1 and check[0]["outcome"] == "suppressed" and check[0]["reason"] == "busy"


def test_soft_plan_replies_request_nothing_outside_ruby(data_dir, queues):
    calq, handq = queues
    w, r, tg = planned(data_dir)
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    out = reply(data_dir, check_msg(data_dir), "tomorrow", t(9, 45))
    assert out and out["kind"] == "push_tomorrow"
    assert incoming(calq) == [] and hands_incoming(handq) == []
    assert q(data_dir, "SELECT count(*) n FROM proposals")[0]["n"] == 0
    reqs = events(data_dir, "request")
    assert reqs and {e["outcome"] for e in reqs} == {"skipped"}
    by = {e["action"]: e["code"] for e in reqs}
    assert by["todoist.reschedule"] == "not_accepted" and by["calendar.block.remove"] == "not_on_calendar"
    assert [b["state"] for b in blocks(data_dir) if b["ref"] == "todoist:1"] == ["pushed"]


def test_soft_plan_reply_done_closes_locally_only(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir)
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    out = reply(data_dir, check_msg(data_dir), "done", t(9, 45))
    assert out and out["kind"] == "close"
    assert incoming(calq) == []
    assert [b["state"] for b in blocks(data_dir) if b["ref"] == "todoist:1"] == ["done"]


def test_soft_plan_asks_no_conflict_question(data_dir, queues):
    calq, _ = queues
    w = world()
    w.add(cal("offsite", "2026-11-23T09:45:00-05:00", end="2026-11-23T18:00:00-05:00", title="Offsite"),
          appears=t(9, 20))
    w, r, tg = planned(data_dir, w=w)
    for hh, mm in TICKS:
        run(t(hh, mm), w, r, tg)
    asks = events(data_dir, "ping", ping_kind="conflict_ask")
    assert [e for e in asks if e["outcome"] in ("sent", "unconfirmed", "send_claimed")] == []
    assert not any("conflict" in x.lower() for x in tg.texts())
    assert incoming(calq) == []


def test_conflict_ask_stays_suppressed_for_an_unaccepted_plan_with_blocks_on_the_calendar(data_dir, queues):
    """Acceptance voided by a phone STOP: the blocks were put on the calendar, but the plan is no longer accepted ->
    the conflict question is still suppressed ``not_accepted`` (and a reply moves nothing)."""
    from ruby import phone
    from test_dayplan_live import accept
    calq, _ = queues
    w = world()
    w.add(cal("offsite", "2026-11-23T09:45:00-05:00", end="2026-11-23T18:00:00-05:00", title="Offsite"),
          appears=t(9, 20))
    w, r, tg = planned(data_dir, w=w)
    accept(data_dir, t(8, 5))
    creates = len(incoming(calq))
    phone.write_stop(data_dir, command="stop", now=t(8, 30), source={"chat_id": CHAT, "message_id": "77"})
    for hh, mm in TICKS:
        run(t(hh, mm), w, r, tg)
    asks = events(data_dir, "ping", ping_kind="conflict_ask")
    assert asks and {e["reason"] for e in asks} == {"not_accepted"} and {e["outcome"] for e in asks} == {"suppressed"}
    assert len(incoming(calq)) == creates


def test_stop_voided_plan_gets_no_pings_and_its_replies_move_nothing(data_dir, queues):
    """S17 kept: a phone STOP voids the acceptance -> no block pings (``stopped``); R5: a reply to a ping sent before
    the STOP requests nothing either (``skipped`` ``not_accepted``), even for blocks already on the calendar."""
    from ruby import phone
    from test_dayplan_live import accept
    calq, handq = queues
    w, r, tg = planned(data_dir)
    accept(data_dir, t(8, 5))
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    mid = check_msg(data_dir)
    creates, calls = len(incoming(calq)), len(tg.calls)
    phone.write_stop(data_dir, command="stop", now=t(9, 42), source={"chat_id": CHAT, "message_id": "77"})
    reply(data_dir, mid, "later", t(9, 45))
    assert len(incoming(calq)) == creates and hands_incoming(handq) == []
    mv = events(data_dir, "request", action="calendar.block.move")
    assert mv and {(e["outcome"], e["code"]) for e in mv} == {("skipped", "not_accepted")}
    for hh, mm in TICKS[3:]:
        run(t(hh, mm), w, r, tg)
    assert len(tg.calls) == calls
    late = [e for e in events(data_dir, "ping") if e["ping_kind"] != "plan_offer" and e["at"] > "2026-11-23T14:42"]
    assert late and {e["reason"] for e in late} == {"stopped"}


def test_a_stop_after_an_unaccepted_plan_ends_its_soft_pings_and_go(data_dir, queues):
    from ruby import phone
    calq, _ = queues
    w, r, tg = planned(data_dir)
    phone.write_stop(data_dir, command="stop", now=t(8, 30), source={"chat_id": CHAT, "message_id": "78"})
    for hh, mm in TICKS[:3]:
        run(t(hh, mm), w, r, tg)
    assert len(tg.calls) == 1 and {e["reason"] for e in _block_pings(data_dir, "suppressed")} == {"stopped"}
    out = reply(data_dir, plan_msg(data_dir), "go", t(10, 5), msg="905")
    assert out["accepted"] is False and out["reason"] == "stopped" and incoming(calq) == []


def test_go_after_an_unrecorded_change_is_refused_as_before(data_dir, queues):
    """S17 binding kept: a shown block re-timed without a recorded Day Driver move refuses go (``plan_changed``)."""
    calq, _ = queues
    w, r, tg = planned(data_dir)
    conn = _conn(data_dir)
    try:
        conn.execute("UPDATE day_blocks SET start = ?, end = ? WHERE ref = 'todoist:3'",
                     ("2026-11-23T20:00:00+00:00", "2026-11-23T20:45:00+00:00"))
        conn.commit()
    finally:
        conn.close()
    out = reply(data_dir, plan_msg(data_dir), "go", t(8, 10), msg="906")
    assert out["accepted"] is False and out["reason"] == "plan_changed" and incoming(calq) == []


def test_go_later_in_the_day_still_accepts_and_then_calendar_behaviour_applies(data_dir, queues):
    pin_check_in_style(data_dir)                          # legacy wording pinned (quick_replies)
    calq, _ = queues
    w, r, tg = planned(data_dir)
    run(t(9, 10), w, r, tg)                                # soft start nudge (does not change the shown set)
    assert _block_pings(data_dir)
    out = reply(data_dir, plan_msg(data_dir), "go", t(9, 20), msg="901")
    assert out["accepted"] is True and out["partial"] is False and out["blocks"] == 3
    assert out["confirm"] == "Putting 3 blocks on your Ruby calendar."
    assert len(incoming(calq)) == 3 and {b["cal"] for b in blocks(data_dir)} == {"requested"}
    run(t(9, 40), w, r, tg)
    assert tg.texts()[-1].endswith("done? Reply done · +30 · later · tomorrow · skip")    # accepted wording
    reply(data_dir, check_msg(data_dir), "later", t(9, 45))
    assert [d for d in incoming(calq) if d["action_type"] == "calendar.block.move"]


def test_go_after_soft_changes_puts_only_the_unchanged_blocks_on_the_calendar(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir)
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    reply(data_dir, check_msg(data_dir), "later", t(9, 45))        # soft move of todoist:1 (local only)
    assert incoming(calq) == []
    out = reply(data_dir, plan_msg(data_dir), "go", t(9, 50), msg="902")
    assert out["accepted"] is True and out["partial"] is True and out["blocks"] == 2
    assert "changed since the plan message stay off it" in out["confirm"]
    refs = sorted(b["title_ref"] for d in incoming(calq) for b in d["params"]["blocks"])
    assert refs == ["todoist:3", "todoist:9"]
    cal_state = {b["ref"]: b["cal"] for b in blocks(data_dir)}
    assert cal_state["todoist:1"] is None and cal_state["todoist:3"] == cal_state["todoist:9"] == "requested"


def test_go_when_no_shown_block_is_left_unchanged_is_refused_as_before(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir, doc=plan_doc(item("todoist:1", 30)))
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    reply(data_dir, check_msg(data_dir), "later", t(9, 45))
    out = reply(data_dir, plan_msg(data_dir), "go", t(9, 50), msg="903")
    assert out["accepted"] is False and out["reason"] == "plan_changed"
    assert incoming(calq) == [] and q(data_dir, "SELECT accepted_at FROM day_plans")[0]["accepted_at"] is None


def test_go_with_a_forged_offer_set_is_refused(data_dir, queues):
    """The stored set must hash to the message's plan_sha; an edited set never widens what go applies."""
    import json
    calq, _ = queues
    w, r, tg = planned(data_dir)
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    reply(data_dir, check_msg(data_dir), "later", t(9, 45))
    conn = _conn(data_dir)
    try:
        ev = conn.execute("SELECT id, blocks FROM day_events WHERE ping_kind = 'plan_offer' AND outcome = 'sent'").fetchone()
        offer = json.loads(ev["blocks"])
        offer[0]["end"] = "2026-11-23T23:00:00-05:00"
        conn.execute("UPDATE day_events SET blocks = ? WHERE id = ?", (json.dumps(offer), ev["id"]))
        conn.commit()
    finally:
        conn.close()
    out = reply(data_dir, plan_msg(data_dir), "go", t(9, 50), msg="904")
    assert out["accepted"] is False and out["reason"] == "plan_changed" and incoming(calq) == []


def test_tapback_or_thumbs_up_never_accepts_the_plan(data_dir, queues):
    from ruby import feedback
    calq, _ = queues
    w, r, tg = planned(data_dir)
    mid = plan_msg(data_dir)
    conn = _conn(data_dir)
    try:
        for kind in ("like", "love"):
            assert feedback.record_tapback(conn, chat_id=CHAT, message_id=mid, reaction_type=kind, is_add=True,
                                           now=t(8, 5)) is None
        out = feedback.record_reaction(conn, chat_id=CHAT, message_id=mid, emojis=["👍"], now=t(8, 6))
        conn.commit()
    finally:
        conn.close()
    assert out.get("label") == "useful" and not out.get("accepted")
    assert q(data_dir, "SELECT accepted_at FROM day_plans")[0]["accepted_at"] is None and incoming(calq) == []
    run(t(9, 10), w, r, tg)
    assert any("planned for now" in x for x in tg.texts()) and incoming(calq) == []


def test_declined_plan_gets_no_block_pings(data_dir, queues):
    from test_dayplan_live import react
    w, r, tg = planned(data_dir)
    react(data_dir, plan_msg(data_dir), t(8, 5), emojis=("👎",))
    for hh, mm in TICKS[:3]:
        run(t(hh, mm), w, r, tg)
    assert len(tg.calls) == 1 and _block_pings(data_dir) == []
    assert {e["reason"] for e in _block_pings(data_dir, "suppressed")} == {"declined"}


def test_accepted_plan_wording_and_requests_unchanged(data_dir, queues):
    pin_check_in_style(data_dir)                          # legacy wording pinned (quick_replies)
    from test_dayplan_live import accept
    calq, _ = queues
    w, r, tg = planned(data_dir)
    accept(data_dir, t(8, 5))
    run(t(9, 10), w, r, tg)
    assert tg.texts()[-1].endswith("block now, 30 min")
    run(t(9, 40), w, r, tg)
    assert tg.texts()[-1].endswith("done? Reply done · +30 · later · tomorrow · skip")
    assert len(incoming(calq)) == 3


def test_plan_offer_tells_how_to_accept_by_reply_and_stores_its_block_set(data_dir, queues):
    import json
    w, r, tg = planned(data_dir)
    text = tg.texts()[0]
    assert "Reply go" in text and "👍" not in text
    ev = events(data_dir, "ping", ping_kind="plan_offer", outcome="sent")[0]
    offer = json.loads(ev["blocks"])
    assert [o["ref"] for o in offer] == [b["ref"] for b in blocks(data_dir)]
    assert set(offer[0]) == {"block_id", "start", "end", "ref", "lane"}


def test_digest_and_status_name_the_soft_plan(data_dir, queues):
    from ruby import digest
    from ruby.dayplan import driver
    w, r, tg = planned(data_dir)
    run(t(9, 10), w, r, tg)
    conn = _conn(data_dir)
    try:
        plan = digest.compose(conn, t(21, 0), digest.load_config(data_dir))
        st = driver.status(conn, driver.load_config(data_dir), t(9, 15), data=data_dir)
    finally:
        conn.close()
    line = [x[4] for x in plan["items"] if x[0] == "dayplan"][0]
    assert "not accepted (soft plan)" in line and "(soft 1)" in line and "not_accepted" not in line
    assert any("soft plan" in x for x in st)
