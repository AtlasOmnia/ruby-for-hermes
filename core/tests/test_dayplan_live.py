"""S16c Day Driver LIVE at level ``ask`` (docs/design/s16-dayplan-contract.md §9; design §3, §5a, §6, §7, §11a).
Invented world (same as the S16b shadow tests): Monday 2026-11-23, a 08:00–09:00 meeting, three tasks (personal,
business, work). Telegram, the calendar-executor queue and the hands queue are fakes / temp dirs; nothing reaches the
network or a real profile."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import timedelta

import pytest

from child_env import child_env, privacy_gaps
from conftest import REPO
from dayplan_helpers import Routed, World, blocks, cal, events, hm, item, pin_check_in_style, q, run, setup, t, task
from executor_contract import executor_protocol
from send_helpers import CHAT, FakeTelegram

WORK_TITLE = "Quarterly incident binder for the east wing"   # invented WORK-lane text that must never leak
CAL = "c_" + "0123456789abcdef" * 4 + "@group.calendar.google.com"   # synthetic, real-shaped (92 chars)
FP = {1: "0123456789abcdef", 3: "fedcba9876543210"}
TITLES = ("Renew library card", "Quote follow-up for the office job")


def world(meeting=True):
    w = World()
    w.add(dict(task(1, "2026-11-23", title=TITLES[0]), fp=FP[1]))
    w.add(dict(task(3, "2026-11-23", lane="business", title=TITLES[1]), fp=FP[3]))
    w.add(task(9, "2026-11-23", lane="work", title=WORK_TITLE))
    if meeting:
        w.add(cal("standup", "2026-11-23T08:00:00-05:00", end="2026-11-23T09:00:00-05:00", title="Team standup"))
    return w


def plan_doc(*items):
    return {"items": list(items) or [item("todoist:1", 30), item("todoist:3", 45), item("todoist:9", 30)]}


@pytest.fixture
def queues(tmp_path, monkeypatch):
    from ruby.hands import queue as hqueue
    calq, handq = tmp_path / "ruby-requests", tmp_path / "hands-queue"
    hqueue.ensure(calq)
    hqueue.ensure(handq)
    monkeypatch.setenv("RUBY_CALENDAR_QUEUE", str(calq))
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(handq))
    return calq, handq


def live(data_dir, *, ruby_mode="pilot", **block):
    from ruby import dayplan
    setup(data_dir, ruby_mode=ruby_mode, dayplan_mode=None, **block)
    dayplan.set_calendar(data_dir, CAL, by="test", now=t(12, day=20))
    dayplan.set_mode(data_dir, "live", by="test", now=t(12, day=20))


def planned(data_dir, w=None, doc=None, tg=None, **cfg):
    live(data_dir, **cfg)
    w = w or world()
    r = Routed(plans=[doc or plan_doc()])
    tg = tg if tg is not None else FakeTelegram()
    run(t(8, 0), w, r, tg)
    return w, r, tg


def _conn(data_dir):
    from ruby import store
    return store.open_store(data_dir)


def react(data_dir, message_id, now, emojis=("👍",)):
    from ruby import feedback
    conn = _conn(data_dir)
    try:
        return feedback.record_reaction(conn, chat_id=CHAT, message_id=message_id, emojis=list(emojis), now=now)
    finally:
        conn.close()


def reply(data_dir, message_id, text, now, *, msg="950"):
    """S17: a reply from the authorized user (TELEGRAM_ALLOWED_USERS) carries its own message id (the grant source)."""
    from ruby import feedback
    conn = _conn(data_dir)
    try:
        return feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private",
                                             from_bot=False, reply_to_message_id=message_id, text=text, now=now,
                                             sender_id=CHAT, allowed_users={CHAT}, message_id=msg)
    finally:
        conn.close()


def plan_msg(data_dir):
    rows = events(data_dir, "ping", ping_kind="plan_offer", outcome="sent")
    assert len(rows) == 1
    return rows[0]["message_id"]


def accept(data_dir, now=None):
    """S17 (v0.18.0): the plan is applied by a reply ``go`` to the plan message (👍 is feedback only)."""
    return reply(data_dir, plan_msg(data_dir), "go", now or t(8, 5), msg="901")


def incoming(calq) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((calq / "incoming").glob("*.json"))]


def hands_incoming(handq) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((handq / "incoming").glob("*.json"))]


def sent(data_dir, kind=None):
    rows = [e for e in events(data_dir, "ping") if e["outcome"] == "sent"]
    return [e for e in rows if kind is None or e["ping_kind"] == kind]


def check_msg(data_dir, ref="todoist:1"):
    rows = [e for e in sent(data_dir, "end_check") if e["ref"] == ref]
    assert rows, "end check was not sent"
    return rows[-1]["message_id"]


def valid(doc, now):
    proto = executor_protocol()
    ok, code = proto.validate_request(doc, now, CAL)
    assert ok, code


# ---- config / modes ---------------------------------------------------------------------------------------------

def test_live_works_without_calendar_id_and_bad_ids_are_refused(data_dir):
    # #37: a calendar is optional for the plan and its check-ins; an invalid calendar id is still refused
    from ruby import dayplan
    from ruby.dayplan import driver
    setup(data_dir, dayplan_mode=None)
    assert driver.parse_config({"mode": "live"})["calendar_id"] is None
    dayplan.set_mode(data_dir, "live", by="test", now=t(12))
    assert json.loads((data_dir / "config.json").read_text())["dayplan"]["mode"] == "live"
    for bad in ("primary", "someone@example.com", "C_ABC@group.calendar.google.com", "x" * 129 +
                "@group.calendar.google.com", "c_ab@group.calendar.google.com.evil.example", "c_ab\u0430@group.calendar"
                ".google.com"):
        with pytest.raises(driver.ConfigError):
            dayplan.set_calendar(data_dir, bad, by="test", now=t(12))
    dayplan.set_calendar(data_dir, CAL, by="test", now=t(12))
    dayplan.set_mode(data_dir, "live", by="test", now=t(12))
    raw = json.loads((data_dir / "config.json").read_text())["dayplan"]
    assert raw["mode"] == "live" and raw["calendar_id"] == CAL and len(CAL) == 92
    assert driver.parse_config({"mode": "live", "calendar_id": CAL})["calendar_id"] == CAL


def test_hand_edited_live_without_calendar_runs_the_tick(data_dir):
    # #37: live without a calendar is a valid setting now (the plan works without one); the tick is not held
    setup(data_dir)
    raw = json.loads((data_dir / "config.json").read_text())
    raw["dayplan"]["mode"] = "live"
    (data_dir / "config.json").write_text(json.dumps(raw))
    assert run(t(8, 0), world(), Routed(plans=[plan_doc()]))["reason"] != "config_invalid"
    assert q(data_dir, "SELECT mode, outcome FROM day_plans") == [{"mode": "live", "outcome": "planned"}]


@pytest.mark.parametrize("mode", ["ask", "act"])
def test_ask_and_act_modes_still_refused(data_dir, mode):
    from ruby import dayplan
    from ruby.dayplan import driver
    setup(data_dir, dayplan_mode=None)
    dayplan.set_calendar(data_dir, CAL, by="test", now=t(12))
    with pytest.raises(driver.ConfigError, match="not available"):
        dayplan.set_mode(data_dir, mode, by="test", now=t(12))
    with pytest.raises(driver.ConfigError):
        driver.parse_config({"mode": mode, "calendar_id": CAL})


def test_live_runs_as_shadow_while_ruby_is_in_shadow(data_dir, queues):
    calq, handq = queues
    w, r, tg = planned(data_dir, ruby_mode="shadow")
    for hh, mm in ((9, 10), (9, 40), (10, 0)):
        run(t(hh, mm), w, r, tg)
    assert tg.calls == []
    assert q(data_dir, "SELECT mode FROM day_plans")[0]["mode"] == "shadow"
    assert {e["shadow"] for e in events(data_dir)} == {1}
    assert incoming(calq) == [] and hands_incoming(handq) == []


def test_shadow_with_calendar_id_still_sends_and_writes_nothing(data_dir, queues):
    from ruby import dayplan
    calq, handq = queues
    setup(data_dir)                                              # dayplan shadow
    dayplan.set_calendar(data_dir, CAL, by="test", now=t(12, day=20))
    w, r, tg = world(), Routed(plans=[plan_doc()]), FakeTelegram()
    now = t(8, 0)
    for _ in range(40):
        run(now, w, r, tg)
        now += timedelta(minutes=10)
    assert events(data_dir, "ping") and tg.calls == []
    assert incoming(calq) == [] and hands_incoming(handq) == []
    assert q(data_dir, "SELECT count(*) n FROM proposals")[0]["n"] == 0


# ---- sends ------------------------------------------------------------------------------------------------------

TICKS = ((9, 10), (9, 40), (10, 0), (10, 30), (10, 50), (11, 20), (11, 50), (12, 30), (13, 0))


def _pings(rows, outcomes):
    return [(e["ping_kind"], e["ref"], hm(e["at"]), e["text"]) for e in rows
            if e["kind"] == "ping" and e["outcome"] in outcomes and e["ping_kind"] != "plan_offer"]


def test_live_sends_exactly_where_shadow_had_would_pings(data_dir, tmp_path, monkeypatch, queues):
    shadow_dir = tmp_path / "shadow-ws"
    shadow_dir.mkdir()
    monkeypatch.setenv("RUBY_DATA", str(shadow_dir))
    setup(shadow_dir)
    w, r = world(), Routed(plans=[plan_doc()])
    run(t(8, 0), w, r)
    for hh, mm in TICKS:
        run(t(hh, mm), w, r)
    want = _pings(events(shadow_dir), ("would",))
    assert want
    monkeypatch.setenv("RUBY_DATA", str(data_dir))
    w2, r2, tg = planned(data_dir)
    accept(data_dir)
    for hh, mm in TICKS:
        run(t(hh, mm), w2, r2, tg)
    got = _pings(events(data_dir), ("sent",))
    assert got == want
    texts = [x for x in tg.texts()]
    assert len(texts) == len(want) + 1                                   # + the plan message
    for (_, _, _, text), sent_text in zip(want, texts[1:]):
        assert sent_text.endswith(text) and sent_text.startswith("[D")
    assert {e["shadow"] for e in events(data_dir)} == {0}


def test_plan_offer_sent_after_brief_with_times_titles_and_work_pointer(data_dir, queues):
    _, _, tg = planned(data_dir)
    assert len(tg.calls) == 1
    text = tg.texts()[0]
    assert text.startswith("[D") and "Reply go" in text and "👍" not in text
    assert "09:10" in text and TITLES[0] in text and TITLES[1] in text and "WORK — focus block" in text
    assert WORK_TITLE not in text and "incident" not in text.lower()
    row = events(data_dir, "ping", ping_kind="plan_offer")[0]
    assert row["outcome"] == "sent" and row["message_id"] and row["chat_id"] == CHAT and row["shadow"] == 0
    assert q(data_dir, "SELECT mode FROM day_plans")[0]["mode"] == "live"


def test_plan_offer_is_not_counted_against_ping_caps_and_ignores_busy(data_dir, queues):
    from ruby.dayplan import cadence  # noqa: F401
    _, _, tg = planned(data_dir)          # 08:00 is inside the 08:00-09:00 meeting: the plan still goes out
    assert len(tg.calls) == 1
    assert q(data_dir, "SELECT dayplan_pings FROM ticks WHERE dayplan_plan IS NOT NULL")[0]["dayplan_pings"] == 0


def test_without_go_soft_plan_pings_but_no_calendar_requests(data_dir, queues):
    """R5 (was test_without_go_no_block_pings_and_no_calendar_requests): a plan without go is a soft plan -- its
    block pings are sent (no ``not_accepted`` suppression), but nothing reaches the calendar or hands queues."""
    calq, handq = queues
    w, r, tg = planned(data_dir)
    for hh, mm in TICKS:
        run(t(hh, mm), w, r, tg)
    pings = [e for e in events(data_dir, "ping") if e["ping_kind"] != "plan_offer"]
    assert pings and "not_accepted" not in {e["reason"] for e in pings}
    assert [e for e in pings if e["outcome"] == "sent"] and len(tg.calls) > 1
    assert incoming(calq) == [] and hands_incoming(handq) == []


def test_caps_enforced_on_real_sends(data_dir, queues):
    w = World()
    for i in (1, 2, 4, 5):
        w.add(task(i, "2026-11-23", title=f"Invented task {i}"))
    doc = {"items": [item(f"todoist:{i}", 10) for i in (1, 2, 4, 5)]}
    w, r, tg = planned(data_dir, w=w, doc=doc)
    accept(data_dir, t(8, 1))
    now = t(8, 0)
    for _ in range(12):
        now += timedelta(minutes=5)
        run(now, w, r, tg)
    real = sent(data_dir)
    real = [e for e in real if e["ping_kind"] != "plan_offer"]
    assert real
    from datetime import datetime
    for a, b in zip(real, real[1:]):
        assert datetime.fromisoformat(b["at"]) - datetime.fromisoformat(a["at"]) >= timedelta(minutes=20)
    assert len(tg.calls) == len(real) + 1
    reasons = {e["reason"] for e in events(data_dir, "ping") if e["outcome"] == "suppressed"}
    assert reasons & {"spacing", "hourly_cap"}


def test_daily_cap_on_real_sends(data_dir, queues):
    w = World()
    for i in range(1, 9):
        w.add(task(i, "2026-11-23", title=f"Invented task {i}"))
    doc = {"items": [item(f"todoist:{i}", 10) for i in range(1, 9)]}
    w, r, tg = planned(data_dir, w=w, doc=doc, caps={"weekday": 3})
    accept(data_dir, t(8, 1))
    now = t(8, 0)
    for _ in range(60):
        now += timedelta(minutes=10)
        run(now, w, r, tg)
    assert len([e for e in sent(data_dir) if e["ping_kind"] != "plan_offer"]) == 3
    assert len(tg.calls) == 4
    assert "daily_cap" in {e["reason"] for e in events(data_dir, "ping") if e["outcome"] == "suppressed"}


def test_busy_event_suppresses_real_send(data_dir, queues):
    w = world()
    w.add(cal("call", "2026-11-23T09:15:00-05:00", end="2026-11-23T10:00:00-05:00", title="Vendor call"),
          appears=t(9, 12))
    w, r, tg = planned(data_dir, w=w)
    accept(data_dir)
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    check = events(data_dir, "ping", ping_kind="end_check")
    assert len(check) == 1 and check[0]["outcome"] == "suppressed" and check[0]["reason"] == "busy"
    assert not any("done?" in x for x in tg.texts())


def test_quiet_hours_suppress_real_sends(data_dir, queues):
    """Quiet hours bind every Day Driver send, the plan message included (caps may widen quiet to 12:00)."""
    w, r, tg = planned(data_dir, caps={"quiet_end": "12:00"})
    offer = events(data_dir, "ping", ping_kind="plan_offer")
    assert offer and offer[0]["outcome"] == "suppressed" and offer[0]["reason"] == "quiet"
    for hh, mm in ((9, 10), (9, 40)):
        run(t(hh, mm), w, r, tg)
    rows = events(data_dir, "ping")
    # R6 (review R5 finding 7): since R5 a soft plan pings, so the retired reason not_accepted is no longer admitted
    assert rows and {e["reason"] for e in rows} == {"quiet"}
    assert {e["ping_kind"] for e in rows} >= {"plan_offer", "start_nudge"}
    assert tg.calls == []


def test_send_failure_is_unconfirmed_and_never_retried(data_dir, queues):
    tg = FakeTelegram()
    w, r, tg = planned(data_dir, tg=tg)
    accept(data_dir)
    tg.responses = [(502, b"bad gateway")]
    run(t(9, 10), w, r, tg)
    run(t(9, 20), w, r, tg)
    nudge = events(data_dir, "ping", ping_kind="start_nudge")
    assert len(nudge) == 1 and nudge[0]["outcome"] == "unconfirmed" and nudge[0]["reason"] == "http_502"
    assert len(tg.calls) == 2


def test_hold_stops_live_sends(data_dir, queues):
    from ruby import paths
    w, r, tg = planned(data_dir)
    accept(data_dir)
    paths.hold_path(data_dir).write_text("hold")
    run(t(9, 10), w, r, tg)
    assert len(tg.calls) == 1


# ---- reply go applies the plan (S17; 👍 is feedback only) --------------------------------------------------------------------------------------

def test_go_on_plan_writes_create_requests_per_lane(data_dir, queues):
    calq, _ = queues
    planned(data_dir)
    out = accept(data_dir, t(8, 5))
    assert out and out.get("target") == "dayplan"
    docs = incoming(calq)
    assert sorted(d["origin_lane"] for d in docs) == ["business", "personal", "work"]
    for d in docs:
        # S17 R6: + the executor v0.2.0 optional provenance fields (taint ceiling), always present
        assert set(d) == {"v", "request_id", "action_type", "params", "origin_lane", "level", "created_at",
                          "expires_at", "evidence_sources", "taint"}
        assert d["action_type"] == "calendar.block.create" and d["level"] == "ask" and d["v"] == 1
        assert d["params"]["calendar_id"] == CAL
        valid(d, t(8, 5))
    by_lane = {d["origin_lane"]: d["params"]["blocks"] for d in docs}
    assert [b["title_ref"] for b in by_lane["personal"]] == ["todoist:1"]
    assert [b["title_policy"] for b in by_lane["work"]] == ["pointer_only"]
    assert [b["title_policy"] for b in by_lane["business"]] == ["task"]
    assert by_lane["personal"][0]["start"] == "2026-11-23T09:10:00-05:00"
    for p in (calq / "incoming").glob("*.json"):
        assert privacy_gaps(p, 0o600) == []
        raw = p.read_text()
        assert WORK_TITLE not in raw and TITLES[0] not in raw and TITLES[1] not in raw
    assert not list((calq / "incoming").glob(".*"))                     # no temp file left behind
    assert {b["cal"] for b in blocks(data_dir)} == {"requested"}
    creates = events(data_dir, "request", action="calendar.block.create")
    assert len(creates) == 3 and {c["outcome"] for c in creates} == {"requested"}
    accept(data_dir, t(8, 6))                                           # a second go changes nothing
    assert len(incoming(calq)) == 3


def test_go_late_skips_blocks_that_already_ended(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir)
    run(t(9, 40), w, r, tg)
    accept(data_dir, t(9, 45))
    refs = sorted(b["title_ref"] for d in incoming(calq) for b in d["params"]["blocks"])
    assert refs == ["todoist:3", "todoist:9"]


def test_thumbs_down_declines_the_plan(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir)
    react(data_dir, plan_msg(data_dir), t(8, 5), emojis=("👎",))
    assert q(data_dir, "SELECT declined_at FROM day_plans")[0]["declined_at"] is not None
    accept(data_dir, t(8, 6))
    assert incoming(calq) == []


# ---- replies --------------------------------------------------------------------------------------------------------

def _to_end_check(data_dir, w, r, tg):
    accept(data_dir)
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    return check_msg(data_dir)


def test_reply_done_requests_mark_done(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir)
    mid = _to_end_check(data_dir, w, r, tg)
    out = reply(data_dir, mid, "Done!", t(9, 45))
    assert out and out["target"] == "dayplan" and out["kind"] == "close"
    done = [d for d in incoming(calq) if d["action_type"] == "calendar.block.mark_done"]
    assert len(done) == 1 and set(done[0]["params"]["blocks"][0]) == {"block_id"}
    valid(done[0], t(9, 45))
    assert [b["state"] for b in blocks(data_dir) if b["ref"] == "todoist:1"] == ["done"]
    assert events(data_dir, "ping", ping_kind="end_check")[0]["reply"] == "done"


def test_reply_later_requests_move(data_dir, queues):
    calq, handq = queues
    w, r, tg = planned(data_dir)
    mid = _to_end_check(data_dir, w, r, tg)
    reply(data_dir, mid, "later", t(9, 45))
    mv = [d for d in incoming(calq) if d["action_type"] == "calendar.block.move"]
    assert len(mv) == 1
    valid(mv[0], t(9, 45))
    b1 = [b for b in blocks(data_dir) if b["ref"] == "todoist:1"][0]
    blk = mv[0]["params"]["blocks"][0]
    assert set(blk) == {"block_id", "start", "end"} and blk["block_id"] == b1["block_id"]
    from datetime import datetime
    assert datetime.fromisoformat(blk["start"]) == datetime.fromisoformat(b1["start"])
    assert datetime.fromisoformat(blk["end"]) == datetime.fromisoformat(b1["end"]) and hm(b1["start"]) > "09:45"
    assert hands_incoming(handq) == []


def test_reply_plus30_extends_the_block(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir, doc=plan_doc(item("todoist:1", 30)))
    mid = _to_end_check(data_dir, w, r, tg)
    reply(data_dir, mid, "+30", t(9, 45))
    mv = [d for d in incoming(calq) if d["action_type"] == "calendar.block.move"]
    assert len(mv) == 1
    blk = mv[0]["params"]["blocks"][0]
    assert blk["start"] == "2026-11-23T09:10:00-05:00" and blk["end"] > "2026-11-23T10:00:00-05:00"
    assert events(data_dir, "request", action="calendar.block.move")[0]["reason"] == "extend"
    valid(mv[0], t(9, 45))


def test_reply_skip_requests_remove(data_dir, queues):
    calq, handq = queues
    w, r, tg = planned(data_dir)
    mid = _to_end_check(data_dir, w, r, tg)
    reply(data_dir, mid, "skip", t(9, 45))
    rm = [d for d in incoming(calq) if d["action_type"] == "calendar.block.remove"]
    assert len(rm) == 1
    valid(rm[0], t(9, 45))
    assert hands_incoming(handq) == []


def test_reply_tomorrow_removes_block_and_reschedules_through_hands(data_dir, queues):
    from ruby.hands import protocol
    calq, handq = queues
    w, r, tg = planned(data_dir)
    mid = _to_end_check(data_dir, w, r, tg)
    reply(data_dir, mid, "tomorrow", t(9, 45))
    rm = [d for d in incoming(calq) if d["action_type"] == "calendar.block.remove"]
    assert len(rm) == 1
    hd = hands_incoming(handq)
    assert len(hd) == 1 and hd[0]["action_type"] == "todoist.reschedule" and hd[0]["level"] == "ask"
    assert hd[0]["params"]["tasks"] == [{"id": "1", "seen": FP[1], "due_date": "2026-11-24"}]
    assert protocol.validate_request(hd[0], t(9, 45)) == (True, "ok")
    prop = q(data_dir, "SELECT * FROM proposals")
    assert len(prop) == 1 and prop[0]["kind"] == "dayplan" and prop[0]["status"] == "requested"
    req = events(data_dir, "request", action="todoist.reschedule")
    assert len(req) == 1 and req[0]["outcome"] == "requested" and req[0]["proposal_id"] == prop[0]["id"]


def test_reply_to_start_nudge_maps_through_replan(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir)
    accept(data_dir)
    run(t(9, 10), w, r, tg)
    nudge = sent(data_dir, "start_nudge")[0]
    out = reply(data_dir, nudge["message_id"], "skip", t(9, 15))
    assert out and out["kind"] == "drop"
    assert [d["action_type"] for d in incoming(calq) if d["action_type"] != "calendar.block.create"] == \
        ["calendar.block.remove"]


def test_unknown_reply_words_change_nothing(data_dir, queues):
    calq, handq = queues
    w, r, tg = planned(data_dir)
    mid = _to_end_check(data_dir, w, r, tg)
    before = len(incoming(calq))
    for text in ("maybe", "please move it to friday", "drop table blocks", ""):
        assert reply(data_dir, mid, text, t(9, 45)) is None
    assert len(incoming(calq)) == before and hands_incoming(handq) == []
    assert events(data_dir, "ping", ping_kind="end_check")[0]["reply"] is None


def test_reply_from_another_chat_or_a_bot_is_ignored(data_dir, queues):
    from ruby import feedback
    calq, _ = queues
    w, r, tg = planned(data_dir)
    mid = _to_end_check(data_dir, w, r, tg)
    before = len(incoming(calq))
    conn = _conn(data_dir)
    try:
        for kw in ({"chat_id": "999"}, {"from_bot": True}):
            args = dict(home_chat_id=CHAT, chat_id=CHAT, chat_type="private", from_bot=False,
                        reply_to_message_id=mid, text="skip", now=t(9, 45))
            args.update(kw)
            assert feedback.record_text_feedback(conn, **args) is None
    finally:
        conn.close()
    assert len(incoming(calq)) == before


def test_shape_question_sent_at_three_slips_and_drop_reply_removes(data_dir, queues):
    calq, _ = queues
    w = World()
    w.add(dict(task(1, "2026-11-23", title=TITLES[0]), fp=FP[1]))
    w, r, tg = planned(data_dir, w=w, doc=plan_doc(item("todoist:1", 20)), start_nudges=False)
    accept(data_dir, t(8, 1))
    now = t(8, 0)
    shape = []
    for _ in range(40):
        now += timedelta(minutes=10)
        run(now, w, r, tg)
        shape = sent(data_dir, "ask_shape")
        if shape:
            break
    assert shape and "moved 3 times" in shape[0]["text"]
    assert any("Drop it, shrink it, or pick a fixed time?" in x for x in tg.texts())
    out = reply(data_dir, shape[0]["message_id"], "drop", now + timedelta(minutes=2))
    assert out and out["kind"] == "shape:drop"
    assert incoming(calq)[-1]["action_type"] == "calendar.block.remove"


# ---- no reply: calendar only ------------------------------------------------------------------------------------------

def test_no_reply_moves_calendar_block_only_never_todoist(data_dir, queues):
    calq, handq = queues
    w, r, tg = planned(data_dir)
    accept(data_dir)
    for hh, mm in ((9, 10), (9, 40), (10, 0)):
        run(t(hh, mm), w, r, tg)
    mv = [d for d in incoming(calq) if d["action_type"] == "calendar.block.move"]
    assert len(mv) == 1
    valid(mv[0], t(10, 0))
    assert hands_incoming(handq) == [] and q(data_dir, "SELECT count(*) n FROM proposals")[0]["n"] == 0
    assert events(data_dir, "request", action="calendar.block.move")[0]["reason"] == "no_reply"


def test_completion_in_todoist_requests_mark_done(data_dir, queues):
    calq, _ = queues
    w = world()
    w.rows = [(rec, a, t(9, 30) if rec["ref"] == "todoist:1" else g) for rec, a, g in w.rows]
    w, r, tg = planned(data_dir, w=w)
    accept(data_dir)
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    done = [d for d in incoming(calq) if d["action_type"] == "calendar.block.mark_done"]
    assert len(done) == 1
    valid(done[0], t(9, 40))


# ---- WORK ----------------------------------------------------------------------------------------------------------------

def test_work_pointer_only_in_sends_and_requests(data_dir, queues):
    calq, handq = queues
    pin_check_in_style(data_dir)                          # legacy wording pinned (quick_replies)
    w, r, tg = planned(data_dir)
    accept(data_dir)
    now = t(8, 0)
    work_checks = []
    for _ in range(30):
        now += timedelta(minutes=10)
        run(now, w, r, tg)
        work_checks = [e for e in sent(data_dir, "end_check") if e["ref"] == "todoist:9"]
        if work_checks:
            break
    assert work_checks
    assert work_checks[0]["text"].startswith("WORK — focus block")
    reply(data_dir, work_checks[0]["message_id"], "tomorrow", now)
    for text in tg.texts():
        assert WORK_TITLE not in text and "incident" not in text.lower()
    for e in sent(data_dir):
        if e["ref"] == "todoist:9":
            assert e["text"].startswith("WORK — focus block")
    for root in (calq, handq):
        for p in root.rglob("*.json"):
            assert WORK_TITLE not in p.read_text()
    work = [d for d in incoming(calq) if d["origin_lane"] == "work"]
    assert work and all(b.get("title_policy", "pointer_only") == "pointer_only"
                       for d in work for b in d["params"]["blocks"])
    assert hands_incoming(handq) == []                       # hands never sees the WORK lane
    blocked = events(data_dir, "request", action="todoist.reschedule")
    assert len(blocked) == 1 and blocked[0]["outcome"] == "blocked" and blocked[0]["reason"] == "work_lane"


# ---- responses, digest, rubyctl ---------------------------------------------------------------------------------------

def _respond(calq, doc, status, code="ok", undo=None):
    from ruby.hands import queue as hqueue
    rid = doc["request_id"]
    body = {"v": 1, "request_id": rid, "ok": status == "executed", "status": status, "code": code,
            "result_ref": None, "undo_token": undo, "undo_expires_at": "2026-11-24T09:00:00-05:00" if undo else None,
            "counts": {"blocks": len(doc["params"]["blocks"])}, "at": "2026-11-23T13:06:00+00:00"}
    p = calq / "responses" / f"{rid}.json"
    p.write_text(json.dumps(body))
    assert hqueue.read_response(calq, rid) == body


def test_responses_update_block_state_and_digest_shows_live_section(data_dir, queues):
    from ruby import digest
    calq, _ = queues
    w, r, tg = planned(data_dir)
    accept(data_dir)
    docs = {d["origin_lane"]: d for d in incoming(calq)}
    _respond(calq, docs["personal"], "executed", undo="undoTOKEN_personal_0001")
    _respond(calq, docs["business"], "refused", code="drift")
    run(t(9, 10), w, r, tg)
    cal = {b["ref"]: b["cal"] for b in blocks(data_dir)}
    assert cal == {"todoist:1": "on", "todoist:3": "failed", "todoist:9": "requested"}
    ev = {e["ref"]: e for e in events(data_dir, "request", action="calendar.block.create")}
    assert ev["todoist:1"]["status"] == "executed" and ev["todoist:1"]["undo_token"] == "undoTOKEN_personal_0001"
    assert ev["todoist:3"]["status"] == "refused" and ev["todoist:3"]["code"] == "drift"
    conn = _conn(data_dir)
    try:
        plan = digest.compose(conn, t(21, 0), digest.load_config(data_dir))
    finally:
        conn.close()
    lines = [x[4] for x in plan["items"] if x[0] == "dayplan"]
    assert len(lines) == 1
    line = lines[0]
    assert line.startswith("[live]") and "accepted" in line and "sent 2" in line
    assert "executed 1" in line and "refused 1" in line and "drift" in line and "undoTOKEN_personal_0001" in line
    assert WORK_TITLE not in line


def test_moves_for_a_block_not_on_the_calendar_are_not_queued(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir)
    accept(data_dir)
    docs = {d["origin_lane"]: d for d in incoming(calq)}
    _respond(calq, docs["personal"], "refused", code="never:other_calendar")
    for hh, mm in ((9, 10), (9, 40), (10, 0)):
        run(t(hh, mm), w, r, tg)
    assert [d for d in incoming(calq) if d["action_type"] == "calendar.block.move"] == []
    mv = events(data_dir, "request", action="calendar.block.move")
    assert len(mv) == 1 and mv[0]["outcome"] == "skipped" and mv[0]["reason"] == "no_reply"


def test_missing_calendar_queue_blocks_requests_and_shows_in_status(data_dir, tmp_path, monkeypatch, queues):
    from ruby import dayplan
    from ruby.dayplan import driver
    monkeypatch.setenv("RUBY_CALENDAR_QUEUE", str(tmp_path / "nope"))
    planned(data_dir)
    accept(data_dir)
    creates = events(data_dir, "request", action="calendar.block.create")
    assert creates and {c["outcome"] for c in creates} == {"blocked"} and {c["reason"] for c in creates} == \
        {"queue_unavailable"}
    assert not (tmp_path / "nope").exists()                               # Ruby never creates the queue
    conn = _conn(data_dir)
    try:
        lines = driver.status(conn, driver.load_config(data_dir), t(8, 10))
    finally:
        conn.close()
    assert any("queue" in x and "unavailable" in x for x in lines)
    assert dayplan.CONTRACT == "ruby-dayplan/v1"


def _ctl(data_dir, *args, env=None):
    e = child_env({"PATH": "/usr/bin:/bin", "HOME": str(data_dir.parent / "child-home"), "RUBY_DATA": str(data_dir),
                   **(env or {})},
                  home=data_dir.parent / "child-home")
    return subprocess.run([sys.executable, "-B", str(REPO / "rubyctl.py"), "dayplan", *args, "--data-dir", str(data_dir)],
                          capture_output=True, text=True, env=e)


def test_rubyctl_set_calendar_set_mode_live_and_status(data_dir, queues):
    calq, _ = queues
    setup(data_dir, dayplan_mode=None)
    # #37: live without a calendar is allowed (plan and check-ins only); status says no calendar is set up
    first = _ctl(data_dir, "set-mode", "live", "--by", "test")
    assert first.returncode == 0, first.stdout + first.stderr
    nocal = _ctl(data_dir, "status", env={"RUBY_CALENDAR_QUEUE": str(calq)})
    assert nocal.returncode == 0 and "dayplan mode live" in nocal.stdout and "dayplan calendar not set" in nocal.stdout
    assert _ctl(data_dir, "set-calendar", "primary", "--by", "test").returncode == 2
    ok = _ctl(data_dir, "set-calendar", CAL, "--by", "test")
    assert ok.returncode == 0
    assert _ctl(data_dir, "set-mode", "live", "--by", "test").returncode == 0
    out = _ctl(data_dir, "status", env={"RUBY_CALENDAR_QUEUE": str(calq)})
    assert out.returncode == 0
    assert "dayplan mode live" in out.stdout and CAL in out.stdout and "queue ok" in out.stdout
    for mode in ("ask", "act"):
        assert _ctl(data_dir, "set-mode", mode, "--by", "test").returncode == 2
    assert json.loads((data_dir / "config.json").read_text())["dayplan"]["mode"] == "live"


# ---- request contract ---------------------------------------------------------------------------------------------------

def test_request_builder_matches_executor_contract_and_never_truncates(data_dir):
    from ruby.dayplan import calq
    proto = executor_protocol()
    now = t(8, 5)
    doc = calq.build("calendar.block.create",
                     [{"block_id": "abcdef012345", "start": t(9, 10), "end": t(9, 40), "title_ref": "todoist:1",
                       "title_policy": "task"}], calendar_id=CAL, origin_lane="personal", now=now, seq=7)
    assert doc["params"]["calendar_id"] == CAL                              # 92 chars, untouched
    assert proto.validate_request(doc, now, CAL) == (True, "ok")
    # S17 R6: exactly the v1 keys plus the executor's optional provenance fields; no provenance = unknown = external
    assert set(doc) == set(proto.REQUEST_KEYS) | {"evidence_sources", "taint"} <= set(proto.REQUEST_KEYS) | set(
        proto.OPTIONAL_KEYS)
    assert doc["evidence_sources"] == ["unknown"] and doc["taint"] == "external"
    exp = calq.parse_ts(doc["expires_at"]) - calq.parse_ts(doc["created_at"])
    assert timedelta(0) < exp <= timedelta(hours=24)
    assert calq.MAP["calendar.block.complete"] == "calendar.block.mark_done"
    for bad in ([], [{"block_id": "x", "start": t(9), "end": t(9, 30), "title_ref": "todoist:1",
                      "title_policy": "task"}],
                [{"block_id": "abcdef012345", "start": t(9), "end": t(9, 2), "title_ref": "todoist:1",
                  "title_policy": "task"}]):
        with pytest.raises(calq.RequestError):
            calq.build("calendar.block.create", bad, calendar_id=CAL, origin_lane="personal", now=now, seq=1)
    with pytest.raises(calq.RequestError):
        calq.build("calendar.block.create", [{"block_id": "abcdef012345", "start": t(9), "end": t(9, 30),
                                              "title_ref": "todoist:9", "title_policy": "task"}],
                   calendar_id=CAL, origin_lane="work", now=now, seq=1)


def test_request_ids_sort_in_emit_order(data_dir):
    from ruby.dayplan import calq
    ids = [calq.request_id(t(9, 0), seq) for seq in (9, 10, 11)] + [calq.request_id(t(9, 0, day=24), 1)]
    assert ids == sorted(ids)
    proto = executor_protocol()
    assert all(proto.REQUEST_ID_RE.fullmatch(x) for x in ids)


# ---- store ----------------------------------------------------------------------------------------------------------------

def test_store_v20_live_columns_forward_only(tmp_path):
    from ruby import store
    assert store.SCHEMA_VERSION >= 20      # S17 adds v21 on top; v19 -> v20 row preservation still asserted below
    conn = store.connect(tmp_path / "ruby.db")
    for version, sql in enumerate(store.MIGRATIONS[:19], start=1):
        for statement in sql.split(";"):
            if statement.strip():
                conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {version}")
    conn.execute("INSERT INTO day_plans(plan_id, local_date, day_type, mode, outcome, created_at) "
                 "VALUES ('p1', '2026-11-22', 'weekend', 'shadow', 'planned', 'x')")
    conn.execute("INSERT INTO day_events(local_date, plan_id, kind, outcome, mode, at) "
                 "VALUES ('2026-11-22', 'p1', 'plan', 'logged', 'shadow', 'x')")
    assert store.migrate(conn) == store.SCHEMA_VERSION
    assert tuple(conn.execute("SELECT plan_id, mode FROM day_plans").fetchone()) == ("p1", "shadow")
    assert tuple(conn.execute("SELECT kind, shadow FROM day_events").fetchone()) == ("plan", 1)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(day_events)")}
    assert {"chat_id", "message_id", "request_id", "status", "code", "undo_token", "proposal_id"} <= cols
    cols = {r[1] for r in conn.execute("PRAGMA table_info(day_blocks)")}
    assert {"cal", "fp"} <= cols
    cols = {r[1] for r in conn.execute("PRAGMA table_info(day_plans)")}
    assert {"accepted_at", "declined_at"} <= cols
    conn.execute("INSERT INTO day_plans(plan_id, local_date, day_type, mode, outcome, created_at) "
                 "VALUES ('p2', '2026-11-23', 'weekday', 'live', 'planned', 'x')")
    with pytest.raises(Exception):
        conn.execute("INSERT INTO day_plans(plan_id, local_date, day_type, mode, outcome, created_at) "
                     "VALUES ('p3', '2026-11-23', 'weekday', 'act', 'planned', 'x')")
    conn.close()
    assert os.path.exists(tmp_path / "ruby.db")


# ---- cadence-suppressed block pings: never mark the block as asked (audit H2) ------------------------------------

def _two_blocks_ending_inside_spacing(data_dir, **cfg):
    """todoist:1 08:30-09:00, todoist:3 09:10-09:15: the second end check lands inside the 20-min spacing."""
    w = world(meeting=False)
    doc = {"items": [item("todoist:1", 30), item("todoist:3", 5, earliest="09:10")]}
    return planned(data_dir, w=w, doc=doc, **cfg)


def test_cadence_suppressed_end_check_stays_pending_and_is_asked_later(data_dir, queues):
    calq, handq = queues
    w, r, tg = _two_blocks_ending_inside_spacing(data_dir, start_nudges=False)
    accept(data_dir)
    run(t(9, 0), w, r, tg)     # todoist:1 end check: sent
    run(t(9, 15), w, r, tg)    # todoist:3 end check: suppressed by spacing
    sup = [e for e in events(data_dir, "ping", ping_kind="end_check") if e["ref"] == "todoist:3"]
    assert [(e["outcome"], e["reason"]) for e in sup] == [("suppressed", "spacing")]
    b3 = [b for b in blocks(data_dir) if b["ref"] == "todoist:3"][0]
    assert b3["checked_at"] is None, "a suppressed question must not mark the block as asked"
    run(t(9, 40), w, r, tg)    # the no-reply window would have expired on the fake 09:15 ask
    mv = [d for d in incoming(calq) if d["action_type"] == "calendar.block.move"
          and d["params"]["blocks"][0]["block_id"] == b3["block_id"]]
    assert mv == [], "a question that was never sent must never slip as no_reply"
    assert [b for b in blocks(data_dir) if b["ref"] == "todoist:3"][0]["state"] == "planned"
    checks = [e for e in events(data_dir, "ping", ping_kind="end_check") if e["ref"] == "todoist:3"]
    assert [e["outcome"] for e in checks] == ["suppressed", "sent"], "the question must be asked on a later tick"


def test_cadence_suppressed_start_nudge_is_retried(data_dir, queues):
    w = world(meeting=False)
    doc = {"items": [item("todoist:1", 30), item("todoist:3", 30, earliest="09:10")]}   # nudge window 09:10-09:40
    w, r, tg = planned(data_dir, w=w, doc=doc)
    accept(data_dir)
    run(t(9, 0), w, r, tg)     # todoist:1 end check: sent
    run(t(9, 10), w, r, tg)    # todoist:3 start nudge: suppressed by spacing
    nudges = [e for e in events(data_dir, "ping", ping_kind="start_nudge") if e["ref"] == "todoist:3"]
    assert [e["outcome"] for e in nudges] == ["suppressed"]
    assert [b for b in blocks(data_dir) if b["ref"] == "todoist:3"][0]["nudged_at"] is None, \
        "a suppressed nudge must not mark the block as nudged"
    run(t(9, 30), w, r, tg)    # spacing from the 09:00 ping has passed
    nudges = [e for e in events(data_dir, "ping", ping_kind="start_nudge") if e["ref"] == "todoist:3"]
    assert [e["outcome"] for e in nudges] == ["suppressed", "sent"], "the nudge must be retried on a later tick"


def test_leave_alone_promise_records_the_nudge_attempt_as_suppressed(data_dir, queues):
    # journal honesty: when Ruby promised to leave the task alone today (followups.leave_alone), the start-nudge
    # attempt is recorded suppressed with the promise's reason — and honored once, not retried every tick
    w = world(meeting=False)
    doc = {"items": [item("todoist:1", 30), item("todoist:3", 30, earliest="09:10")]}   # nudge window 09:10-09:40
    w, r, tg = planned(data_dir, w=w, doc=doc)
    accept(data_dir)
    from ruby import store
    conn = _conn(data_dir)
    conn.execute("INSERT INTO followups (kind, ref, state, due_at, expires_at, agreed_at, reminded_at, updated_at) "
                 "VALUES ('commitment', 'todoist:3', 'reminded', ?, ?, ?, ?, ?)",
                 (store.iso(t(9, 0)), store.iso(t(23, 0)), store.iso(t(9, 0)), store.iso(t(9, 5)), store.iso(t(9, 5))))
    conn.commit()
    conn.close()
    run(t(9, 10), w, r, tg)
    nudges = [e for e in events(data_dir, "ping", ping_kind="start_nudge") if e["ref"] == "todoist:3"]
    assert [(e["outcome"], e["reason"]) for e in nudges] == [("suppressed", "followup_left")]
    assert [b for b in blocks(data_dir) if b["ref"] == "todoist:3"][0]["nudged_at"] is not None, \
        "the promise is honored once — the attempt is marked, not retried"
    run(t(9, 30), w, r, tg)
    assert [e for e in events(data_dir, "ping", ping_kind="start_nudge") if e["ref"] == "todoist:3"] == nudges, \
        "a promised-leave-alone block must not accumulate nudge attempts"


# ---- executor v0.1.1: real Google calendar ids ------------------------------------------------------------------------------

def test_92_char_calendar_id_round_trips_through_the_executor_validator(data_dir):
    from ruby.dayplan import calq
    proto = executor_protocol()
    now = t(8, 5)
    doc = calq.build("calendar.block.move", [{"block_id": "abcdef012345", "start": t(9, 10), "end": t(9, 40)}],
                     calendar_id=CAL, origin_lane="business", now=now, seq=3)
    assert json.loads(json.dumps(doc)) == doc
    assert proto.validate_request(doc, now, CAL) == (True, "ok")
    assert proto.validate_request(doc, now, CAL.upper())[0] is False
