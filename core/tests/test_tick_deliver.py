"""S5 tick delivery: shadow mode cannot reach sendMessage; pilot sends validated offers within caps; snapshots for the
bench are captured without mail bodies."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import MODEL, collectors, decision, make_router, mail, ready_script, task
from send_helpers import Boom, FakeTelegram, write_env
from ruby import paths, sender, store, tick

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
T0 = et(2026, 11, 23, 9, 0)
TASK = task(1, "2026-11-23", title="Renew library card")
OFFER = decision("offer", "todoist:1", "Your library card renewal is due today.")


@pytest.fixture
def setup(data_dir):
    def _setup(mode="shadow"):
        (data_dir / "collectors.json").write_text(json.dumps(CCFG))
        (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
        paths.set_mode(data_dir, mode, by="test", now=T0)
        write_env(data_dir.parent)
        return data_dir
    return _setup


def run(now, recs, script, transport):
    r, _, c = make_router(script)
    return tick.run(now=now, collectors=collectors(recs), judge_router=r, clock=c.monotonic, transport=transport)


def q(data, sql, *a):
    conn = store.open_store(data)
    try:
        return [dict(r) for r in conn.execute(sql, a)]
    finally:
        conn.close()


def test_shadow_mode_tick_cannot_reach_send_message(setup, monkeypatch):
    data = setup("shadow")

    def never(*a, **k):
        raise AssertionError("send path reached in shadow mode")

    monkeypatch.setattr(sender, "send_text", never)
    monkeypatch.setattr(sender, "deliver_offer", never)
    t = Boom()
    rec = run(T0, {"todoist": [TASK]}, ready_script(OFFER), t)
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "shadow_prepared", "prepared")
    assert t.calls == []
    o = q(data, "SELECT shadow, state FROM offers")[0]
    assert (o["shadow"], o["state"]) == (1, "prepared")


def test_pilot_tick_sends_validated_offer_once(setup):
    data = setup("pilot")
    t = FakeTelegram()
    rec = run(T0, {"todoist": [TASK]}, ready_script(OFFER), t)
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "sent", "sent")
    assert t.texts() == ["[H1] Your library card renewal is due today.\n\n" + sender.ONBOARDING]  # v0.11 onboarding
    o = q(data, "SELECT shadow, state FROM offers")[0]
    assert (o["shadow"], o["state"]) == (0, "confirmed")
    # the next slot with the same snapshot is gated: nothing is re-sent
    rec = run(T0 + timedelta(minutes=30), {"todoist": [TASK]}, ready_script(OFFER), t)
    assert rec["decision"] == "gated_silent" and len(t.calls) == 1


def test_pilot_rejected_text_is_never_sent(setup):
    setup("pilot")
    t = Boom()
    rec = run(T0, {"todoist": [TASK]}, ready_script(decision("offer", "todoist:1", "Go to 12 Harbor View Rd.")), t)
    assert rec["reason"] == "validator:street_address" and t.calls == []


def test_pilot_respects_caps(setup):
    data = setup("pilot")
    conn = store.open_store(data)
    for i in range(4):  # week-1 weekday cap is 4
        store.create_offer(conn, tag=f"X{i}", lane="personal", item_ref=f"seed:{i}", text="seed",
                           now=T0 - timedelta(hours=2), band="weekday")
    conn.close()
    t = Boom()
    rec = run(T0, {"todoist": [TASK]}, ready_script(OFFER), t)
    assert (rec["reason"], rec["outcome"]) == ("cap_reached", "dropped") and t.calls == []


def test_pilot_spacing_blocks_second_send(setup):
    data = setup("pilot")
    t = FakeTelegram()
    run(T0, {"todoist": [TASK]}, ready_script(OFFER), t)
    other = task(2, "2026-11-23", title="Return the drill")
    rec = run(T0 + timedelta(minutes=10), {"todoist": [TASK, other]},
              ready_script(decision("offer", "todoist:2", "The drill return is due today.")), t)
    # 09:10 is the same weekday slot (09:00) -> not due; the next slot is 09:30 (30 min spacing satisfied)
    assert rec["decision"] == "interval_not_due" and len(t.calls) == 1
    # F9: a second judge message inside the rolling hour is spaced out (was: sent at the 09:30 slot)
    rec = run(T0 + timedelta(minutes=30), {"todoist": [TASK, other]},
              ready_script(decision("offer", "todoist:2", "The drill return is due today.")), t)
    assert rec["reason"] == "judge_spacing" and len(t.calls) == 1 and len(q(data, "SELECT id FROM offers")) == 1
    rec = run(T0 + timedelta(minutes=60), {"todoist": [TASK, other]},
              ready_script(decision("offer", "todoist:2", "The drill return is due today.")), t)
    assert rec["reason"] == "sent" and len(t.calls) == 2 and len(q(data, "SELECT id FROM offers")) == 2


def test_pilot_unconfirmed_send_is_recorded_and_not_retried(setup):
    data = setup("pilot")
    t = FakeTelegram([(503, b"")])
    rec = run(T0, {"todoist": [TASK]}, ready_script(OFFER), t)
    assert (rec["reason"], rec["outcome"]) == ("unconfirmed", "unconfirmed")
    assert q(data, "SELECT state FROM offers")[0]["state"] == "unconfirmed"
    assert len(t.calls) == 1


def test_pilot_without_credentials_never_sends(setup):
    data = setup("pilot")
    (data.parent / ".env").unlink()
    rec = run(T0, {"todoist": [TASK]}, ready_script(OFFER), Boom())
    assert (rec["reason"], rec["outcome"]) == ("send_refused:no_credentials", "dropped")
    assert q(data, "SELECT state FROM offers")[0]["state"] == "expired"


def test_snapshot_captured_for_bench_without_mail_bodies(setup):
    data = setup("shadow")
    m = mail(5, "Field trip form", body="Please sign the attached form by Friday.")
    rec = run(T0, {"todoist": [TASK], "mail": [m]}, ready_script(OFFER), Boom())
    snaps = q(data, "SELECT tick_id, records, facts, captured_at, band FROM tick_snapshots")
    assert len(snaps) == 1 and snaps[0]["tick_id"] == rec["tick_id"] and snaps[0]["band"] == "weekday"
    recs = json.loads(snaps[0]["records"])
    assert {r["ref"] for r in recs} == {"todoist:1", "mail:5"}
    assert all("body" not in r for r in recs)
    assert "Please sign" not in json.dumps(snaps)


def test_snapshot_capture_can_be_disabled_and_is_pruned(setup):
    data = setup("shadow")
    (data / "digest.json").write_text(json.dumps({"schema": "ruby-digest/v1", "capture_snapshots": False}))
    run(T0, {"todoist": [TASK]}, ready_script(OFFER), Boom())
    assert q(data, "SELECT count(*) n FROM tick_snapshots")[0]["n"] == 0
    conn = store.open_store(data)
    store.save_snapshot(conn, "old", T0 - timedelta(days=20), "weekday", [TASK], [])
    store.save_snapshot(conn, "new", T0, "weekday", [TASK], [])
    assert [r[0] for r in conn.execute("SELECT tick_id FROM tick_snapshots")] == ["new"]  # 14-day retention
