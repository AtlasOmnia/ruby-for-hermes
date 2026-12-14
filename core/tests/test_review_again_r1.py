"""Independent re-review: NEW adversarial probes against the S18 Max support build.

Synthetic data only (max_world fixtures, fake Telegram). Not part of the candidate. Tests named ``test_gap_*`` encode
behaviour the contract asks for; a failure there is a review finding, not a harness error.
Covers: quiet-hour boundaries (support window, owner window, union, missing/invalid config, every channel), forecast
caps + boost expiry agreeing with the real scheduler, HOLD/DND, and negation / future-intent / progress replies.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

import max_world as mw
from judge_helpers import FETCHED, cal
from max_world import CHAT, USER, t
from ruby import caps, controls, followups, paths, store, support_budget as sb
from ruby.collectors import base
from send_helpers import FakeTelegram

REF = "todoist:1007"
TITLE = "Book the boiler service"
SRC = {"chat_id": CHAT, "message_id": "999", "user_id": USER}


@pytest.fixture
def data(tmp_path, monkeypatch):
    e = mw.make_env(tmp_path / "w")
    for k in e["unset"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in e["env"].items():
        monkeypatch.setenv(k, v)
    mw.setup(e["data"], commitments={})
    return e["data"]


def boost(data, set_at, expires_at):
    s = {"schema": "ruby-controls/v2", "profile": "ruby",
         "support": {"preset": "close", "checks": "close", "nudges": "close"},
         "support_boost": {"level": "max", "set_at": set_at.isoformat(), "expires_at": expires_at.isoformat()}}
    dg = controls.preview(data, s)["digest"]
    return controls.save(data, s, base_revision=controls.read_revision(data), now=set_at, digest=dg)


def snap(*, busy=(), todoist_ok=True):
    recs = []
    if todoist_ok:
        recs.append(base.record("personal", "todoist", REF, FETCHED, title=TITLE, due="2026-11-23",
                                due_has_time=False, overdue=False, fp="ab" * 8))
    recs += [cal(f"b{n}", s.isoformat(), end=e.isoformat(), title="Synthetic call") for n, (s, e) in enumerate(busy)]
    return {"records": recs, "coverage": [{"source": "todoist", "ok": todoist_ok}, {"source": "calendar", "ok": True}]}


def agree(data, due, now, ref=REF):
    c = store.open_store(data)
    try:
        return followups.agree(c, kind="reset", ref=ref, lane="personal", title=TITLE, due_at=due, now=now)
    finally:
        c.close()


def step(data, now, tg, **kw):
    """Mirrors ``tick._support_step``: follow-ups are stepped only while Max support is active, else parked."""
    c = store.open_store(data)
    try:
        if not followups.active(data, now):
            return followups.park(c, now)
        return followups.step(c, data=data, cfg=paths.load_config(data), snap=snap(**kw), now=now, transport=tg,
                              label="WORK")
    finally:
        c.close()


def view(data, now):
    c = store.open_store(data)
    try:
        return followups.status_view(c, data, now)
    finally:
        c.close()


def claim(data, now, kind="checkin", channel="telegram", **kw):
    c = store.open_store(data)
    try:
        return caps.global_claim(c, now, surface="support", kind=kind, channel=channel, **kw)
    finally:
        c.close()


def ledger(data, at, kind, surface=None, counted=1):
    c = store.open_store(data)
    try:
        c.execute("INSERT INTO send_ledger(at, local_date, surface, kind, counted, ref) VALUES (?,?,?,?,?,?)",
                  (store.iso(at), at.date().isoformat(),
                   surface or ("support" if kind in sb.SUPPORT_KINDS else "interrupt"), kind, counted, "synthetic"))
    finally:
        c.close()


def set_quiet(data, start, end):
    raw = paths._read_config(data)
    raw.setdefault("dayplan", {}).setdefault("caps", {}).update(quiet_start=start, quiet_end=end)
    paths._write_config(data, raw)


def row(data, fid):
    return mw._q(data, "SELECT * FROM followups WHERE id = ?", fid)[0]


# ================================================================ quiet-hour boundaries (FR08)

@pytest.mark.parametrize("hh,mm,sec,quiet", [(22, 29, 59, False), (22, 30, 0, True), (7, 59, 59, True),
                                             (8, 0, 0, False), (0, 0, 0, True), (12, 0, 0, False)])
def test_support_window_edges_without_owner(hh, mm, sec, quiet):
    assert sb.in_support_quiet(t(hh, mm).replace(second=sec)) is quiet


@pytest.mark.parametrize("hh,mm,sec,quiet", [(17, 59, 59, False), (18, 0, 0, True), (21, 0, 0, True),
                                             (11, 59, 59, True), (12, 0, 0, False), (3, 0, 0, True)])
def test_union_edges_with_maximally_widened_owner_window(hh, mm, sec, quiet):
    assert sb.in_support_quiet(t(hh, mm).replace(second=sec), ("18:00", "12:00")) is quiet


def test_owner_window_can_never_narrow_support_quiet():
    # even a (config-impossible) owner window inside the day leaves 22:30-08:00 quiet
    assert sb.in_support_quiet(t(23, 0), ("13:00", "14:00")) is True
    assert sb.in_support_quiet(t(7, 0), ("13:00", "14:00")) is True


@pytest.mark.parametrize("bad", [("23:00", "08:00"), ("20:00", "07:30"), ("17:59", "08:00"), ("20:00", "12:01")])
def test_owner_window_outside_allowed_range_fails_closed(data, bad):
    set_quiet(data, *bad)
    assert followups.owner_quiet(data) == sb.OWNER_UNREADABLE
    boost(data, t(9, 0), t(17, 0))
    assert claim(data, t(12, 0)) == "quiet"


def test_missing_dayplan_config_does_not_silence_support_forever(data):
    """FR04: a profile with no ``dayplan`` block must still honour a due check-in (defaults, not fail-closed)."""
    raw = paths._read_config(data)
    raw.pop("dayplan", None)
    paths._write_config(data, raw)
    q = followups.owner_quiet(data)
    assert q != sb.OWNER_UNREADABLE, q
    boost(data, t(9, 0), t(17, 0))
    fid = agree(data, t(12, 0), now=t(9, 5))
    tg = FakeTelegram()
    step(data, t(12, 0), tg)
    assert len(tg.calls) == 1 and row(data, fid)["state"] == "sent"


@pytest.mark.parametrize("kind,at,want", [("checkin", t(19, 59), None), ("checkin", t(20, 0), "quiet"),
                                          ("reset", t(8, 0, day=24), "quiet"), ("reset", t(11, 59, day=24), "quiet"),
                                          ("reset", t(12, 0, day=24), None)])
@pytest.mark.parametrize("channel", ["telegram", "imessage"])
def test_owner_window_boundaries_for_every_channel(data, kind, at, want, channel):
    set_quiet(data, "20:00", "12:00")
    day = at.day
    boost(data, t(12, 0, day=day) if at.hour >= 12 else t(8, 0, day=day),
          t(20, 0, day=day) if at.hour >= 12 else t(12, 30, day=day))
    assert claim(data, at, kind=kind, channel=channel) == want


def test_conversation_reply_inside_owner_quiet_is_still_quiet(data):
    set_quiet(data, "20:00", "08:00")
    boost(data, t(14, 0), t(22, 0))
    assert claim(data, t(20, 5), kind="conversation", channel="imessage", reply_at=t(20, 4)) == "quiet"


def test_widened_evening_window_status_and_step_agree(data):
    set_quiet(data, "18:00", "08:00")
    boost(data, t(14, 0), t(22, 0))
    agree(data, t(17, 50), now=t(14, 5))
    v = view(data, t(17, 0))
    assert v["next_checkin"]["at"] is None and v["next_checkin"]["state"] == "unknown", v
    tg = FakeTelegram()
    for hh, mm in ((18, 0), (18, 30), (21, 30)):
        step(data, t(hh, mm), tg)
    assert tg.calls == []


# ================================================================ forecast caps + expiry (FR09)

def test_status_tick_respects_hour_cap_spent_by_other_surfaces(data):
    boost(data, t(9, 0), t(17, 0))
    for m in (5, 15, 25, 35):                      # 4 counted Day Driver pings in the hour (boost hour cap = 4)
        ledger(data, t(12, m), "ping", surface="dayplan")
    agree(data, t(13, 0), now=t(12, 40))
    v = view(data, t(12, 40))
    shown = v["next_checkin"]["at"]
    assert shown == t(13, 30).isoformat(timespec="seconds"), v
    tg = FakeTelegram()
    step(data, t(13, 0), tg)
    assert tg.calls == []
    step(data, t(13, 30), tg)
    assert len(tg.calls) == 1


def test_status_day_cap_leaves_only_one_promise_placeable(data):
    boost(data, t(9, 0), t(17, 0))
    for h in range(15):                            # 15 of 16 counted today
        ledger(data, t(9, 0) + timedelta(minutes=h), "ping", surface="dayplan")
    a = agree(data, t(14, 0), now=t(13, 0))
    b = agree(data, t(15, 0), now=t(13, 0), ref="todoist:1008")
    v = view(data, t(13, 0))
    items = {i["due_at"]: i for i in v["promises"]["items"]}
    assert items[t(14, 0).isoformat(timespec="seconds")]["will_send_at"] == t(14, 0).isoformat(timespec="seconds")
    assert items[t(15, 0).isoformat(timespec="seconds")]["will_send_at"] is None
    assert items[t(15, 0).isoformat(timespec="seconds")]["state"] == "deferred"
    assert a != b


@pytest.mark.parametrize("due,shown", [((18, 30), (18, 30)), ((18, 45), None), ((19, 0), None)])
def test_boost_expiry_edge_status_equals_real_send(data, due, shown):
    boost(data, t(14, 0), t(19, 0))
    agree(data, t(*due), now=t(14, 5))
    v = view(data, t(18, 0))
    want = t(*shown).isoformat(timespec="seconds") if shown else None
    assert v["next_checkin"]["at"] == want, v
    tg = FakeTelegram()
    for hh, mm in ((18, 30), (19, 0), (19, 30)):
        step(data, t(hh, mm), tg)
    assert (len(tg.calls) == 1) is (shown is not None), tg.texts()


def test_after_expiry_status_is_parked_and_nothing_sends(data):
    boost(data, t(14, 0), t(16, 0))
    agree(data, t(15, 30), now=t(14, 5))
    v = view(data, t(16, 5))
    assert v["next_checkin"]["at"] is None and v["next_checkin"]["state"] != "scheduled", v
    tg = FakeTelegram()
    step(data, t(16, 30), tg)
    assert tg.calls == []


def test_hold_status_never_shows_a_send_time(data):
    boost(data, t(9, 0), t(17, 0))
    agree(data, t(12, 0), now=t(9, 5))
    paths.hold_path(data).write_text("hold")
    v = view(data, t(11, 0))
    assert v["next_checkin"]["state"] != "scheduled", v
    tg = FakeTelegram()
    step(data, t(12, 0), tg)
    assert tg.calls == []


def test_promise_after_checkin_cap_spent_promises_nothing(data):
    boost(data, t(12, 0), t(19, 30))
    for m in (0, 10, 20, 30):
        ledger(data, t(12, m), "checkin")
    c = store.open_store(data)
    try:
        assert followups.promise_tick(c, data, t(13, 0), t(15, 0)) is None
        code, text = followups.no_promise(c, data, t(13, 0), t(15, 0))
    finally:
        c.close()
    assert code == "no_slot" and "won't follow up" in text


def test_forecast_tick_times_are_on_grid_and_inside_boost(data):
    boost(data, t(9, 0), t(13, 0))
    for m in (10, 20, 50):
        agree(data, t(10, m), now=t(9, 5), ref=f"todoist:20{m}")
    v = view(data, t(9, 30))
    for i in v["promises"]["items"]:
        if i["will_send_at"]:
            from datetime import datetime
            w = datetime.fromisoformat(i["will_send_at"])
            assert w.minute in (0, 30) and w < t(13, 0)
    sends = [i["will_send_at"] for i in v["promises"]["items"] if i["will_send_at"]]
    assert len(sends) == len(set(sends)) == 3      # one per tick


# ================================================================ negation / future intent / progress (FR05/FR07)

NEGATION = ("not done", "I'm not done", "haven't done it", "didn't finish", "not finished", "nope not done",
            "no, not done yet", "Not completed", "done? no", "it isn't finished", "I did not do it")
FUTURE = ("will do it at 7", "I'll finish it tonight", "gonna finish it later", "I will be done by 7pm",
          "will have it done tomorrow", "plan to finish after lunch", "done in 10", "done tonight")
PROGRESS = ("on track", "all good", "almost there", "working on it", "halfway done", "in progress")


@pytest.mark.parametrize("text", NEGATION + FUTURE)
def test_negation_and_future_intent_never_done(text):
    assert followups.classify(text, t(11, 10))[0] != "done", text


@pytest.mark.parametrize("text", PROGRESS)
def test_gap_progress_reply_is_not_recorded_as_completion(text):
    """FR05/FR07: no invented completion. A progress statement is not a completed task."""
    assert followups.classify(text, t(11, 10))[0] != "done", text


def _sent(data):
    c = store.open_store(data)
    try:
        mw._seed_commitment(c, REF, "by 11am", msg_id="7001")
        at = store.iso(t(8, 0))
        c.execute("INSERT INTO day_plans(plan_id, local_date, day_type, mode, outcome, created_at) "
                  "VALUES ('p1','2026-11-23','weekday','live','planned',?)", (at,))
        c.execute("INSERT INTO day_blocks(block_id, plan_id, local_date, ref, lane, planned_start, planned_end, "
                  "start, end, state, created_at, updated_at) VALUES ('blk1','p1','2026-11-23',?,'personal',?,?,?,"
                  "?, 'planned', ?, ?)", (REF, store.iso(t(10)), store.iso(t(11)), store.iso(t(10)),
                                          store.iso(t(11)), at, at))
    finally:
        c.close()
    boost(data, t(9, 0), t(17, 0))
    tg = FakeTelegram()
    step(data, t(11, 0), tg)
    return mw._q(data, "SELECT * FROM followups WHERE commitment_id IS NOT NULL")[0], tg


def _reply(data, r, text, at=t(11, 10)):
    c = store.open_store(data)
    try:
        return followups.on_reply(c, chat_id=CHAT, message_id=r["message_id"], text=text, now=at, source=SRC)
    finally:
        c.close()


@pytest.mark.parametrize("text", ("I'm not done", "will have it done tomorrow", "didn't finish"))
def test_negation_future_reply_changes_nothing_end_to_end(data, text):
    r, tg = _sent(data)
    out = _reply(data, r, text)
    assert out["reason"] == "unclear", out
    assert row(data, r["id"])["state"] == "sent"
    assert mw._q(data, "SELECT state FROM day_blocks WHERE block_id = 'blk1'")[0]["state"] == "planned"


@pytest.mark.parametrize("text", ("on track", "all good"))
def test_gap_progress_reply_does_not_mark_block_or_commitment_done(data, text):
    r, tg = _sent(data)
    _reply(data, r, text)
    assert mw._q(data, "SELECT state FROM day_blocks WHERE block_id = 'blk1'")[0]["state"] == "planned"
    assert mw._q(data, "SELECT state FROM commitments WHERE id = ?", r["commitment_id"])[0]["state"] != "done"


def test_stop_still_wins_over_an_unclear_reply(data):
    r, tg = _sent(data)
    from ruby import phone
    phone.write_stop(data, command="stop", now=t(11, 15), source=SRC)
    out = _reply(data, r, "not done yet", at=t(11, 20))
    assert out["state"] == "stopped", out


def test_unclear_then_explicit_done_then_replay(data):
    r, tg = _sent(data)
    assert _reply(data, r, "done by 7pm")["reason"] == "unclear"
    assert _reply(data, r, "done", at=t(11, 12))["state"] == "done"
    assert _reply(data, r, "done", at=t(11, 13))["reason"] == "already"
    assert mw._q(data, "SELECT state FROM day_blocks WHERE block_id = 'blk1'")[0]["state"] == "done"
