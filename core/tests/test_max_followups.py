"""S18 Max FR04 / FR07: durable follow-through (``ruby.followups``). A due follow-up is sent by code while the model
is silent; it never bypasses STOP, quiet hours, busy, HOLD, caps or the validator; it survives a restart; it gets one
reminder at most; silence and ambiguous sends are never read as anything; status shows the honest next-tick bound."""
from __future__ import annotations

import importlib
import re
from datetime import timedelta

import pytest

import max_world as mw
from judge_helpers import FETCHED, cal
from max_world import CHAT, USER, t
from ruby import caps, controls, followups, paths, phone, rhythm, store, support_budget as sb
from ruby.collectors import base
from send_helpers import FakeTelegram

SHAMING = re.compile(r"\b(distract\w*|forg[eo]t\w*|lazy|ignor\w*|procrastinat\w*|slack\w*|you (still )?(didn'?t|did "
                     r"not|haven'?t|never)|again\?|behind again|failed to)\b", re.I)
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
    # unit tests of the follow-up state machine: Max is switched on with the retained, explicit operator switch
    # (user-facing activation through a Ruby Controls boost is covered in test_max_behavior_r1 / test_max_scenario)
    followups.set_mode(e["data"], "live", by="test", now=t(12, day=20))
    return e["data"]


def snap(*, busy=(), todoist_ok=True, calendar_ok=True, present=True):
    recs = []
    if present and todoist_ok:
        recs.append(base.record("personal", "todoist", REF, FETCHED, title=TITLE, due="2026-11-23",
                                due_has_time=False, overdue=False, fp="ab" * 8))
    if calendar_ok:
        recs += [cal(f"b{n}", s.isoformat(), end=e.isoformat(), title="Synthetic call") for n, (s, e) in
                 enumerate(busy)]
    return {"records": recs, "coverage": [{"source": "todoist", "ok": todoist_ok},
                                          {"source": "calendar", "ok": calendar_ok}]}


def agree(data, due, **kw):
    conn = store.open_store(data)
    try:
        return followups.agree(conn, kind="reset", ref=REF, lane="personal", title=TITLE, due_at=due,
                               now=kw.pop("now", t(12, 5)), **kw)
    finally:
        conn.close()


def step(data, now, tg, **kw):
    conn = store.open_store(data)
    try:
        return followups.step(conn, data=data, cfg=paths.load_config(data), snap=snap(**kw), now=now, transport=tg,
                              label="WORK")
    finally:
        conn.close()


def row(data, fid):
    return mw._q(data, "SELECT * FROM followups WHERE id = ?", fid)[0]


def reply(data, fid, text, now, source=SRC):
    r = row(data, fid)
    conn = store.open_store(data)
    try:
        return followups.on_reply(conn, chat_id=CHAT, message_id=r["reminder_message_id"] or r["message_id"],
                                  text=text, now=now, source=source)
    finally:
        conn.close()


def ledger(data):
    return mw._q(data, "SELECT kind, counted, surface FROM send_ledger ORDER BY id")


def test_due_followup_survives_restart_and_is_sent_by_code(data):
    fid = agree(data, t(17, 0))
    importlib.reload(followups)                          # a fresh process: only the store remembers the promise
    tg = FakeTelegram()
    assert step(data, t(16, 30), tg)["sent"] == 0 and tg.calls == []
    assert step(data, t(17, 0), tg)["sent"] == 1
    assert TITLE in tg.texts()[0] and row(data, fid)["state"] == "sent"
    assert ledger(data) == [{"kind": "checkin", "counted": 1, "surface": "support"}]
    assert not SHAMING.search(tg.texts()[0])


def test_busy_defers_visibly_to_the_honest_next_tick(data):
    fid = agree(data, t(14, 0))
    tg = FakeTelegram()
    call = [(t(13, 0), t(15, 0))]
    step(data, t(14, 0), tg, busy=call)
    assert tg.calls == [] and row(data, fid)["state"] == "deferred" and row(data, fid)["last_reason"] == "busy"
    conn = store.open_store(data)
    try:
        view = followups.status_view(conn, data, t(14, 10))
    finally:
        conn.close()
    assert view["next_checkin"] == {"state": "scheduled", "at": t(15, 0).isoformat(timespec="seconds"),
                                    "due_at": t(14, 0).isoformat(timespec="seconds"), "kind": "checkin"}
    assert view["suppression"]["last"][0]["reason"] == "busy"
    step(data, t(14, 30), tg, busy=call)
    step(data, t(15, 0), tg, busy=call)
    assert len(tg.calls) == 1 and row(data, fid)["sent_at"] == store.iso(t(15, 0))


def test_unknown_calendar_counts_as_busy(data):
    fid = agree(data, t(14, 0))
    tg = FakeTelegram()
    step(data, t(14, 0), tg, calendar_ok=False)
    assert tg.calls == [] and row(data, fid)["last_reason"] == "busy_unknown"


def test_quiet_hours_wait_for_morning_then_ttl_expires_visibly(data):
    fid = agree(data, t(22, 30), now=t(9, 0))
    tg = FakeTelegram()
    step(data, t(22, 30), tg)
    assert tg.calls == [] and row(data, fid)["last_reason"] == "quiet"
    assert followups.next_tick(t(22, 30)) == t(8, 0, day=24)
    step(data, t(8, 0, day=24), tg)
    assert len(tg.calls) == 1
    late = agree(data, t(8, 0, day=24), now=t(7, 0, day=24))
    for x in [t(8, 0, day=24) + timedelta(minutes=30 * i) for i in range(0, 26)]:
        step(data, x, tg, busy=[(t(8, 0, day=24), t(22, 0, day=24))])
    assert row(data, late)["state"] == "expired"
    assert mw._q(data, "SELECT reason FROM support_events WHERE reason = 'expired'")


def test_one_reminder_then_silence_never_inference(data):
    fid = agree(data, t(17, 0))
    tg = FakeTelegram()
    step(data, t(17, 0), tg)
    step(data, t(17, 30), tg)
    assert len(tg.calls) == 1                            # < 60 min: no reminder yet
    step(data, t(18, 0), tg)
    assert len(tg.calls) == 2 and row(data, fid)["state"] == "reminded"
    for x in (t(18, 30), t(19, 0), t(19, 30), t(20, 0)):
        step(data, x, tg)
    assert len(tg.calls) == 2 and row(data, fid)["state"] == "unanswered"
    for text in tg.texts():
        assert not SHAMING.search(text)
    assert reply(data, fid, "done", t(20, 5))["state"] == "done"     # a late answer is still welcome


def test_ambiguous_send_is_unconfirmed_never_unanswered(data):
    fid = agree(data, t(17, 0))
    tg = FakeTelegram(responses=[TimeoutError()])
    step(data, t(17, 0), tg)
    assert row(data, fid)["state"] == "unconfirmed"
    for x in (t(18, 0), t(19, 0), t(20, 0)):
        step(data, x, tg)
    assert len(tg.calls) == 1 and row(data, fid)["state"] == "unconfirmed"


@pytest.mark.parametrize("word,state", [("done", "done"), ("dismiss", "dismissed"), ("blocked", "blocked")])
def test_reply_outcomes_are_persisted(data, word, state):
    fid = agree(data, t(17, 0))
    tg = FakeTelegram()
    step(data, t(17, 0), tg)
    out = reply(data, fid, word, t(17, 5))
    assert out["state"] == state and row(data, fid)["state"] == state and out["confirm"]
    for x in (t(18, 0), t(19, 0), t(20, 0)):
        step(data, x, tg)
    assert len(tg.calls) == 1                            # no reminder after done / dismissed / blocked
    if word == "blocked":
        assert "?" in out["confirm"]
        assert reply(data, fid, "blocked", t(18, 5)).get("confirm") is None     # one fixed ask only


def test_new_time_reschedules_once_on_the_grid(data):
    fid = agree(data, t(17, 0))
    tg = FakeTelegram()
    step(data, t(17, 0), tg)
    out = reply(data, fid, "6:45pm", t(17, 5))
    assert out["confirm"] == "OK, I'll check back around 7:00pm." and row(data, fid)["due_at"] == store.iso(t(19, 0))
    step(data, t(19, 0), tg)
    assert len(tg.calls) == 2
    second = reply(data, fid, "later", t(19, 5))
    assert second["state"] == "closed" and second["reason"] == "once"


def test_reply_needs_the_authenticated_user_and_pass_words_fall_through(data):
    fid = agree(data, t(17, 0))
    step(data, t(17, 0), FakeTelegram())
    assert reply(data, fid, "done", t(17, 5), source=None)["reason"] == "not_authorized"
    assert row(data, fid)["state"] == "sent"
    assert reply(data, fid, "too much", t(17, 5)) is None


def test_stop_after_agreement_is_permanent(data):
    fid = agree(data, t(17, 0))
    phone.write_stop(data, command="stop", now=t(16, 0), source=SRC)
    tg = FakeTelegram()
    step(data, t(17, 0), tg)
    assert tg.calls == [] and row(data, fid)["state"] == "stopped"
    phone.lift_phone_hold(data)                           # resume never revives it
    step(data, t(17, 30), tg)
    assert tg.calls == [] and row(data, fid)["state"] == "stopped"


def test_hold_and_caps_are_never_bypassed(data):
    fid = agree(data, t(17, 0))
    tg = FakeTelegram()
    paths.hold_path(data).write_text("hold")
    step(data, t(17, 0), tg)
    assert tg.calls == [] and row(data, fid)["last_reason"] == "held"
    paths.hold_path(data).unlink()
    conn = store.open_store(data)
    try:
        for i in range(12):
            conn.execute("INSERT INTO send_ledger(at, local_date, surface, kind, counted) VALUES (?,?,?,?,1)",
                         (store.iso(t(9, 0) + timedelta(minutes=i)), "2026-11-23", "dayplan", "ping"))
    finally:
        conn.close()
    step(data, t(17, 30), tg)
    assert tg.calls == [] and row(data, fid)["last_reason"] == "global_day_cap"


def test_completion_from_an_ok_source_closes_silently_a_failed_source_proves_nothing(data):
    gone = agree(data, t(17, 0))
    tg = FakeTelegram()
    step(data, t(17, 0), tg, todoist_ok=False)            # unknown: still a normal, claim-free follow-up
    assert len(tg.calls) == 1 and row(data, gone)["state"] == "sent"
    other = agree(data, t(18, 0))
    step(data, t(18, 0), tg, present=False)               # gone from an ok source: closed, nothing sent
    assert row(data, other)["state"] == "closed" and row(data, other)["last_reason"] == "gone"


def test_status_view_is_the_frozen_schema_and_controls_shows_it(data):
    agree(data, t(17, 45))
    conn = store.open_store(data)
    try:
        view = followups.status_view(conn, data, t(17, 0))
    finally:
        conn.close()
    norm = sb.normalize_behavior(view)
    assert "code" not in norm and norm["next_checkin"]["at"] == t(18, 0).isoformat(timespec="seconds")
    st = controls.status(data, t(17, 0))
    assert st["next_checkin"] == t(18, 0).isoformat(timespec="seconds") and st["next_checkin_state"] == "scheduled"
    assert TITLE not in str(st)


def test_commitments_seed_followups_and_a_judge_offer_dedupes(data):
    conn = store.open_store(data)
    try:
        mw._seed_commitment(conn, REF, "by 5:45pm", msg_id="7001")
        followups.sync_commitments(conn, t(9, 0))
        fu = conn.execute("SELECT * FROM followups").fetchall()
        assert len(fu) == 1 and fu[0]["due_at"] == store.iso(t(17, 45)) and fu[0]["kind"] == "commitment"
        conn.execute("UPDATE commitments SET state = 'missed'")            # an interrupt offer reached the user
        followups.sync_commitments(conn, t(17, 50))
        assert conn.execute("SELECT state FROM followups").fetchone()[0] == "closed"
    finally:
        conn.close()


def test_store_migration_adds_v24_tables(data):
    conn = store.open_store(data)
    try:
        assert store.schema_version(conn) == store.SCHEMA_VERSION >= 24
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"followups", "support_resets", "support_events", "support_state"} <= names
    finally:
        conn.close()
    assert caps.global_claim  # unchanged API


def test_day_driver_uses_boosted_caps_only_while_a_boost_is_active(data, monkeypatch):
    from types import SimpleNamespace
    from ruby.dayplan import cadence, driver
    seen = []
    real = cadence.with_support_budget
    monkeypatch.setattr(cadence, "with_support_budget", lambda caps, active: seen.append(active) or real(caps, active))
    conn = store.open_store(data)
    try:
        dcfg = driver.load_config(data)
        rec = {}
        for active in (False, True):
            monkeypatch.setattr(controls, "for_conn", lambda c, n, a=active: (SimpleNamespace(boost_active=a), None))
            driver.step(conn, rec, dcfg=dcfg, rcfg=rhythm.load_config(data), ccfg=mw.CCFG, jcfg={}, router=None, now=t(9, 0),
                        collectors=mw.World().collectors(), data=data, cfg=paths.load_config(data), transport=None)
        assert seen == [False, True]
        assert real(dcfg["caps"], True)["weekday"] == sb.DAYPLAN["weekday"] > dcfg["caps"]["weekday"]
    finally:
        conn.close()


def _save_controls(data, **over):
    s = {"schema": controls.SCHEMA, "profile": data.parent.name}
    s.update(over)
    return controls.save(data, s, base_revision=controls.read_revision(data), now=t(9, 0, day=20))


def test_controls_no_reply_followup_off_means_no_reminder(data):
    _save_controls(data, follow_through={"no_reply_followup": False})
    fid = agree(data, t(17, 0))
    tg = FakeTelegram()
    for x in (t(17, 0), t(18, 0), t(19, 0)):
        step(data, x, tg)
    assert len(tg.calls) == 1 and row(data, fid)["state"] == "unanswered"
    assert row(data, fid)["last_reason"] == "controls_no_followup"


def test_ships_off_nothing_new_is_sent_and_status_stays_unknown(tmp_path, monkeypatch):
    e = mw.make_env(tmp_path / "w")
    for k in e["unset"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in e["env"].items():
        monkeypatch.setenv(k, v)
    r = mw.Run(e, replies=())
    mw.setup(r.data)
    followups.set_mode(r.data, "off", by="test", now=t(7, 0))
    assert followups.load_mode(r.data) == "off"
    for x in mw.tick_times():
        r._drain(x)
        r._tick(x)
    kinds = {x["kind"] for x in r.ledger()}
    assert not kinds & {"reset", "checkin"}, kinds
    assert mw._q(r.data, "SELECT count(*) n FROM followups")[0]["n"] == 0
    st = controls.status(r.data, t(17, 0))
    assert st["next_checkin"] is None and st["next_checkin_state"] == "unknown"
