"""S18 repair r1: edge tests for the four independent review findings.

1. FR08 quiet: support texts honour the UNION of the support quiet window and the user's configured Day Driver
   quiet hours (reset / check-in / reminder / conversation); an unreadable owner window fails closed.
2. FR09 forecast: ``followups.status_view`` is read-only and agrees with the real scheduler (one per tick, kind
   sub-cap, global day / hour caps, boost expiry, quiet); an impossible send is ``deferred`` with no time and the next
   check-in is ``unknown``; a promise is never made for a tick the scheduler would not use.
3. FR05/07: an expired reset reply does not promise a fresh offer; the one-reset-per-day limit stays.
4. FR05/07: only an explicit completed reply closes as ``done``; future intent, negation, quotation and done-by /
   later ambiguity ask to clarify and change nothing. Valid done, wrong owner and replay are unchanged.

Synthetic data only (max_world fixtures, fake Telegram).
"""
from __future__ import annotations

import hashlib
from datetime import timedelta

import pytest

import max_world as mw
from judge_helpers import FETCHED, cal
from max_world import CHAT, USER, t
from ruby import backlog, caps, controls, followups, paths, store, support_budget as sb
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


def snap(*, busy=(), todoist_ok=True, calendar_ok=True):
    recs = []
    if todoist_ok:
        recs.append(base.record("personal", "todoist", REF, FETCHED, title=TITLE, due="2026-11-23",
                                due_has_time=False, overdue=False, fp="ab" * 8))
    if calendar_ok:
        recs += [cal(f"b{n}", s.isoformat(), end=e.isoformat(), title="Synthetic call") for n, (s, e) in
                 enumerate(busy)]
    return {"records": recs, "coverage": [{"source": "todoist", "ok": todoist_ok},
                                          {"source": "calendar", "ok": calendar_ok}]}


def conn_of(data):
    return store.open_store(data)


def agree(data, due, now, ref=REF, **kw):
    conn = conn_of(data)
    try:
        return followups.agree(conn, kind="reset", ref=ref, lane="personal", title=TITLE, due_at=due, now=now, **kw)
    finally:
        conn.close()


def step(data, now, tg, **kw):
    conn = conn_of(data)
    try:
        return followups.step(conn, data=data, cfg=paths.load_config(data), snap=snap(**kw), now=now, transport=tg,
                              label="WORK")
    finally:
        conn.close()


def view(data, now):
    conn = conn_of(data)
    try:
        return followups.status_view(conn, data, now)
    finally:
        conn.close()


def row(data, fid):
    return mw._q(data, "SELECT * FROM followups WHERE id = ?", fid)[0]


def set_dayplan_quiet(data, start, end):
    raw = paths._read_config(data)
    raw.setdefault("dayplan", {}).setdefault("caps", {}).update(quiet_start=start, quiet_end=end)
    paths._write_config(data, raw)


def ledger(data, at, kind, counted=1):
    conn = conn_of(data)
    try:
        conn.execute("INSERT INTO send_ledger(at, local_date, surface, kind, counted, ref) VALUES (?,?,?,?,?,?)",
                     (store.iso(at), at.date().isoformat(), "support" if kind in sb.SUPPORT_KINDS else "interrupt",
                      kind, counted, "synthetic"))
    finally:
        conn.close()


def mark_sent(data, fid, at, mid="555"):
    conn = conn_of(data)
    try:
        conn.execute("UPDATE followups SET state = 'sent', sent_at = ?, chat_id = ?, message_id = ? WHERE id = ?",
                     (store.iso(at), CHAT, mid, fid))
    finally:
        conn.close()


# ================================================================ 1. FR08 quiet union

def test_reminder_respects_owner_quiet(data):
    set_dayplan_quiet(data, "20:00", "08:00")
    boost(data, t(14, 0), t(22, 0))
    fid = agree(data, t(19, 0), now=t(14, 5))
    tg = FakeTelegram()
    step(data, t(19, 0), tg)
    assert row(data, fid)["state"] == "sent" and len(tg.calls) == 1
    for m in (20 * 60, 20 * 60 + 30, 21 * 60, 21 * 60 + 30, 22 * 60):
        step(data, t(m // 60, m % 60), tg)
    assert len(tg.calls) == 1, tg.texts()               # the 20:00 reminder never goes inside owner quiet
    ev = mw._q(data, "SELECT kind, reason FROM support_events WHERE kind = 'reminder'")
    assert ev and {e["reason"] for e in ev} == {"quiet"}, ev


@pytest.mark.parametrize("kind,at", [("checkin", t(20, 30)), ("reset", t(9, 0)), ("reset", t(11, 59)),
                                     ("conversation", t(21, 0))])
def test_every_support_kind_claim_refuses_inside_owner_quiet(data, kind, at):
    set_dayplan_quiet(data, "20:00", "12:00")
    boost(data, t(8, 0), t(16, 0)) if at.hour < 16 else boost(data, t(14, 0), t(22, 0))
    conn = conn_of(data)
    try:
        assert caps.global_claim(conn, at, surface="support", kind=kind, channel="telegram",
                                 reply_at=at - timedelta(minutes=2)) == "quiet"
        assert conn.execute("SELECT count(*) FROM send_ledger").fetchone()[0] == 0
    finally:
        conn.close()


def test_outside_both_windows_support_claim_still_allowed(data):
    set_dayplan_quiet(data, "20:00", "12:00")
    boost(data, t(12, 0), t(19, 0))
    conn = conn_of(data)
    try:
        assert caps.global_claim(conn, t(12, 30), surface="support", kind="checkin", channel="telegram") is None
    finally:
        conn.close()


def test_unreadable_owner_quiet_fails_closed(data):
    boost(data, t(12, 0), t(19, 0))
    raw = paths._read_config(data)
    raw["dayplan"]["caps"] = {"quiet_start": "07:00"}          # invalid (outside the allowed range)
    paths._write_config(data, raw)
    conn = conn_of(data)
    try:
        assert caps.global_claim(conn, t(12, 30), surface="support", kind="checkin", channel="telegram") == "quiet"
    finally:
        conn.close()
    assert view(data, t(12, 10))["next_checkin"]["state"] != "scheduled"


def test_reset_is_deferred_inside_owner_quiet_morning(data, monkeypatch):
    set_dayplan_quiet(data, "22:30", "12:00")
    boost(data, t(8, 0), t(16, 0))
    monkeypatch.setattr(backlog, "assess", lambda *a, **k: {"state": "ok", "trigger": True, "calendar_ok": True})

    def past_the_gate(*a, **k):
        raise AssertionError("reset passed the quiet gate inside the owner's quiet hours")
    monkeypatch.setattr(backlog, "build_options", past_the_gate)
    conn = conn_of(data)
    try:
        out = backlog.maybe_reset(conn, data=data, cfg=paths.load_config(data), dcfg={}, snap={"records": []},
                                  now=t(10, 0), transport=FakeTelegram(), label="WORK")
    finally:
        conn.close()
    assert out == {"outcome": "deferred", "reason": "quiet"}


def test_promise_and_status_never_land_in_owner_quiet(data):
    set_dayplan_quiet(data, "18:00", "08:00")
    boost(data, t(12, 0), t(20, 0))
    fid = agree(data, t(15, 0), now=t(12, 5))
    tg = FakeTelegram()
    step(data, t(15, 0), tg)
    r = row(data, fid)
    conn = conn_of(data)
    try:                                  # "later" = +2 h = 17:30 -> fine; "7pm" is inside owner quiet
        out = followups.on_reply(conn, chat_id=CHAT, message_id=r["message_id"], text="7pm", now=t(15, 10),
                                 source=SRC)
    finally:
        conn.close()
    assert out["state"] != "agreed" and "check back around" not in out["confirm"], out
    fid2 = agree(data, t(18, 30), now=t(15, 20), ref="todoist:1006")
    v = view(data, t(15, 25))
    assert all(i["will_send_at"] is None or i["will_send_at"] < t(18, 0).isoformat()
               for i in v["promises"]["items"]), v
    assert v["next_checkin"]["at"] is None or v["next_checkin"]["at"] < t(18, 0).isoformat(), v


# ================================================================ 2. FR09 forecast == scheduler

def test_status_unknown_when_checkin_subcap_is_spent(data):
    boost(data, t(11, 30), t(19, 30))
    for m in (12 * 60, 13 * 60, 14 * 60, 15 * 60):
        ledger(data, t(m // 60, m % 60), "checkin")
    agree(data, t(18, 30), now=t(16, 0))
    v = view(data, t(18, 10))
    assert v["next_checkin"] == {"state": "unknown", "at": None, "due_at": None, "kind": None}, v
    assert v["promises"]["open"] == 1 and v["promises"]["items"][0]["will_send_at"] is None
    assert v["promises"]["items"][0]["state"] == "deferred"
    st = controls.status(data, t(18, 10))
    assert st["next_checkin"] is None and st["next_checkin_state"] == "unknown"


def test_status_unknown_when_global_day_cap_is_spent(data):
    boost(data, t(11, 0), t(19, 0))
    for n in range(16):
        ledger(data, t(9, 0) + timedelta(minutes=21 * n), "offer")
    agree(data, t(16, 0), now=t(15, 0))
    v = view(data, t(15, 40))
    assert v["next_checkin"]["state"] == "unknown" and v["promises"]["items"][0]["will_send_at"] is None, v


def test_status_skips_the_hour_cap_tick_and_the_real_step_agrees(data):
    boost(data, t(11, 0), t(19, 0))
    for m in (0, 5, 10, 15):
        ledger(data, t(12, m), "offer")
    fid = agree(data, t(12, 30), now=t(11, 0))
    v = view(data, t(12, 20))
    assert v["next_checkin"]["state"] == "scheduled" and v["next_checkin"]["at"] == t(13, 0).isoformat(), v
    tg = FakeTelegram()
    step(data, t(12, 30), tg)
    assert tg.calls == [] and row(data, fid)["last_reason"] == "global_hour_cap"
    step(data, t(13, 0), tg)
    assert len(tg.calls) == 1 and row(data, fid)["state"] == "sent"


def test_one_per_tick_and_boost_expiry_in_the_forecast(data):
    boost(data, t(11, 30), t(15, 0))
    a = agree(data, t(14, 30), now=t(12, 0))
    b = agree(data, t(14, 30), now=t(12, 0), ref="todoist:1006")
    c = agree(data, t(17, 0), now=t(12, 0), ref="todoist:1001")     # due after Max ends
    items = view(data, t(14, 10))["promises"]["items"]
    sends = [i["will_send_at"] for i in items]
    assert sends == [t(14, 30).isoformat(), None, None], items       # 15:00 = expiry: not inside the boost
    assert [i["state"] for i in items] == ["agreed", "deferred", "deferred"]
    tg = FakeTelegram()
    step(data, t(14, 30), tg, todoist_ok=False)          # (todoist unknown: no task is closed as "gone")
    assert [row(data, x)["state"] for x in (a, b)] == ["sent", "deferred"]
    assert row(data, b)["last_reason"] == "one_per_tick"
    assert followups.active(data, t(15, 0)) is False and row(data, c)["sent_at"] is None


def test_reminder_after_boost_end_is_not_promised(data):
    boost(data, t(11, 30), t(15, 0))
    fid = agree(data, t(14, 0), now=t(12, 0))
    mark_sent(data, fid, t(14, 10))
    v = view(data, t(14, 20))
    assert v["promises"]["items"] == [{"due_at": t(15, 10).isoformat(), "will_send_at": None, "kind": "reminder",
                                       "state": "deferred"}], v
    assert v["next_checkin"]["state"] == "unknown"


def test_forecast_is_read_only(data):
    boost(data, t(11, 30), t(19, 30))
    for m in (12 * 60, 13 * 60):
        ledger(data, t(m // 60, m % 60), "checkin")
    agree(data, t(16, 0), now=t(12, 0))
    db = data / "ruby.db"
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(data.rglob("*")) if p.is_file()}
    conn = conn_of(data)
    try:
        n0 = conn.total_changes
        v = followups.status_view(conn, data, t(15, 0))
        assert conn.total_changes == n0
        assert conn.execute("SELECT count(*) FROM send_ledger").fetchone()[0] == 2     # nothing reserved
    finally:
        conn.close()
    controls.status(data, t(15, 0))
    after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(data.rglob("*")) if p.is_file()}
    assert before.get(db.name) == after.get(db.name)
    assert v["next_checkin"]["at"] == t(16, 0).isoformat()


def test_promise_refused_when_no_checkin_slot_is_left(data):
    boost(data, t(11, 30), t(19, 30))
    fid = agree(data, t(13, 0), now=t(12, 0))
    tg = FakeTelegram()
    step(data, t(13, 0), tg)
    for m in (13 * 60 + 10, 13 * 60 + 20, 13 * 60 + 25):
        ledger(data, t(m // 60, m % 60), "checkin")              # 4 of 4 check-ins used today
    r = row(data, fid)
    conn = conn_of(data)
    try:
        out = followups.on_reply(conn, chat_id=CHAT, message_id=r["message_id"], text="later", now=t(13, 30),
                                 source=SRC)
    finally:
        conn.close()
    assert out["state"] == "closed" and "check back around" not in out["confirm"], out
    assert view(data, t(13, 40))["next_checkin"]["state"] != "scheduled"


def test_valid_reschedule_promise_equals_status_and_real_send(data):
    boost(data, t(11, 30), t(19, 30))
    fid = agree(data, t(13, 0), now=t(12, 0))
    tg = FakeTelegram()
    step(data, t(13, 0), tg)
    r = row(data, fid)
    conn = conn_of(data)
    try:
        out = followups.on_reply(conn, chat_id=CHAT, message_id=r["message_id"], text="5:10pm", now=t(13, 15),
                                 source=SRC)
    finally:
        conn.close()
    assert out["state"] == "agreed" and out["due_at"] == store.iso(t(17, 30)), out
    assert "around 5:30pm" in out["confirm"]
    assert view(data, t(13, 20))["next_checkin"]["at"] == t(17, 30).isoformat()
    step(data, t(17, 0), tg)
    assert len(tg.calls) == 1
    step(data, t(17, 30), tg)
    assert len(tg.calls) == 2


# ================================================================ 3. expired reset wording, one reset a day

def test_expired_reset_wording_is_truthful_and_one_reset_limit_stays(data):
    assert "fresh" not in backlog.CONFIRM["expired"] and "offer" not in backlog.CONFIRM["expired"]
    conn = conn_of(data)
    try:
        conn.execute("INSERT INTO support_resets(local_date, created_at, state, expires_at, options, assessment, "
                     "chat_id, message_id, sent_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     ("2026-11-23", store.iso(t(10)), "sent", store.iso(t(12)), "[]", "{}", CHAT, "777",
                      store.iso(t(10))))
        out = backlog.on_reply(conn, chat_id=CHAT, message_id="777", text="1", now=t(12, 30), source=SRC)
        assert out["reason"] == "expired" and out["confirm"] == backlog.CONFIRM["expired"]
        again = backlog.maybe_reset(conn, data=data, cfg=paths.load_config(data), dcfg={}, snap={}, now=t(13),
                                    transport=FakeTelegram(), label="WORK")
    finally:
        conn.close()
    assert again["reason"] == "already_today"


# ================================================================ 4. conservative completed replies

AMBIGUOUS = ("done by 7pm", "done by 7", "Done by tonight", "done later", "done tomorrow", "done after lunch",
             "done soon", "done in an hour", "will be done by 7", "I'll get it done later", "it'll be done soon",
             "going to be done soon", "gonna be done by 6", "not done", "not done yet", "never done",
             "almost done", "nearly done", "done?", "done or not?", "\"done\"", "he said 'done'",
             "“done”", "done when I get home", "done if I can", "did it say 5?", "did it ever arrive",
             "finished by tonight", "not finished", "not finished yet", "completed? no", "done, not really",
             "done... not", "isn't done", "wasn't done", "done by 7pm I hope", "did it?")
EXPLICIT = ("done", "Done.", "done!", "DONE", "all done", "done, thanks", "done thanks", "done already",
            "yes done", "finished", "completed", "already did it", "did it", "it's done", "took care of it")


@pytest.mark.parametrize("text", AMBIGUOUS)
def test_ambiguous_completion_is_never_done(text):
    kind, _ = followups.classify(text, t(11, 10))
    assert kind != "done", (text, kind)


@pytest.mark.parametrize("text", EXPLICIT)
def test_explicit_completion_is_still_done(text):
    assert followups.classify(text, t(11, 10))[0] == "done", text


def _plan_block(data, ref):
    conn = conn_of(data)
    try:
        at = store.iso(t(8, 0))
        conn.execute("INSERT INTO day_plans(plan_id, local_date, day_type, mode, outcome, created_at) "
                     "VALUES ('p1','2026-11-23','weekday','live','planned',?)", (at,))
        conn.execute("INSERT INTO day_blocks(block_id, plan_id, local_date, ref, lane, planned_start, planned_end, "
                     "start, end, state, created_at, updated_at) VALUES ('blk1','p1','2026-11-23',?,'personal',?,?,?,"
                     "?, 'planned', ?, ?)", (ref, store.iso(t(10)), store.iso(t(11)), store.iso(t(10)),
                                              store.iso(t(11)), at, at))
    finally:
        conn.close()


def _sent_commitment(data, tg):
    conn = conn_of(data)
    try:
        mw._seed_commitment(conn, REF, "by 11am", msg_id="7001")
    finally:
        conn.close()
    boost(data, t(9, 0), t(17, 0))
    step(data, t(11, 0), tg)
    r = mw._q(data, "SELECT * FROM followups WHERE commitment_id IS NOT NULL")[0]
    assert r["state"] == "sent", r
    return r


@pytest.mark.parametrize("text", ("done by 7pm", "not done yet", "\"done\"", "I'll get it done later"))
def test_ambiguous_reply_changes_nothing_and_asks_to_clarify(data, text):
    _plan_block(data, REF)
    tg = FakeTelegram()
    r = _sent_commitment(data, tg)
    conn = conn_of(data)
    try:
        out = followups.on_reply(conn, chat_id=CHAT, message_id=r["message_id"], text=text, now=t(11, 10),
                                 source=SRC)
    finally:
        conn.close()
    assert out["state"] == "sent" and "confirm" in out, out
    assert "done" in out["confirm"].lower() and "noted" not in out["confirm"].lower()
    after = row(data, r["id"])
    assert after["state"] == "sent" and after["replied_at"] is None
    assert mw._q(data, "SELECT state FROM commitments WHERE id = ?", r["commitment_id"])[0]["state"] != "done"
    assert mw._q(data, "SELECT state FROM day_blocks WHERE block_id = 'blk1'")[0]["state"] == "planned"


def test_explicit_done_still_closes_commitment_and_block_and_replay_is_already(data):
    _plan_block(data, REF)
    tg = FakeTelegram()
    r = _sent_commitment(data, tg)
    conn = conn_of(data)
    try:
        assert followups.on_reply(conn, chat_id="-100999", message_id=r["message_id"], text="done", now=t(11, 10),
                                  source=SRC) is None                                    # wrong chat
        assert followups.on_reply(conn, chat_id=CHAT, message_id=r["message_id"], text="done", now=t(11, 10),
                                  source=None)["reason"] == "not_authorized"            # wrong owner
        assert row(data, r["id"])["state"] == "sent"
        out = followups.on_reply(conn, chat_id=CHAT, message_id=r["message_id"], text="Done, thanks!",
                                 now=t(11, 12), source=SRC)
        assert out["state"] == "done"
        replay = followups.on_reply(conn, chat_id=CHAT, message_id=r["message_id"], text="done", now=t(11, 13),
                                    source=SRC)
        assert replay["reason"] == "already"
    finally:
        conn.close()
    assert mw._q(data, "SELECT state FROM commitments WHERE id = ?", r["commitment_id"])[0]["state"] == "done"
    assert mw._q(data, "SELECT state FROM day_blocks WHERE block_id = 'blk1'")[0]["state"] == "done"
