"""Sustained model-outage visibility (``ruby.outage``): only real model failures count (offline / timeout / refused /
missing / router error); idle, busy, GPU-lease contention, quiet and gated ticks are neutral. A sustained outage
(>= FAIL_TICKS consecutive failing checks spanning >= SUSTAIN) is shown in ``controls.status`` and produces at most one
terse generic iMessage-only notice through the existing gates (pilot, HOLD, STOP, open hours / DND, the shared
``caps.global_claim`` budget). Recovery (any model answer) resets it. Synthetic data only; no network, fake sender."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from judge_helpers import MODEL, collectors, decision, make_router, ready_script
from ruby import caps, controls, outage, paths, phone, sender, store, tick

import test_tick_judge as ttj

T0 = ttj.T0          # Monday 09:00 local, weekday band
TASK = ttj.TASK


def rec(decision, reason, judge_outcome=None):
    return {"decision": decision, "reason": reason, "judge_outcome": judge_outcome}


OFFLINE = rec("skipped_offline", "connect", "offline")
OFFLINE_PRE = rec("skipped_offline", "connect")              # pre-wait failed: no judge call at all
TIMEOUT = rec("failed", "router:timeout", "timeout")
OK = rec("model_silent", "model", "ok")


class FakeSend:
    def __init__(self, state="confirmed"):
        self.calls, self.state = [], state

    def __call__(self, creds, text, transport, timeout=None, **kw):
        self.calls.append({"text": text, **kw})
        ok = self.state == "confirmed"
        return sender.SendResult(ok, message_id="m1" if ok else None, reason=None if ok else "ambiguous",
                                 transport="imessage", state=self.state)


@pytest.fixture
def world(data_dir, monkeypatch):
    (data_dir / "config.json").write_text(json.dumps({"mode": "shadow", "ramp": "week1"}))
    paths.set_mode(data_dir, "pilot", by="test", now=T0)
    creds = sender.Credentials(token="", chat_id="chat-guid-synthetic", channel="imessage")
    monkeypatch.setattr(sender, "load_credentials", lambda home: creds)
    fs = FakeSend()
    monkeypatch.setattr(sender, "send_text", fs)
    conn = store.open_store(data_dir)
    yield data_dir, conn, fs, creds
    conn.close()


def feed(conn, data, recs, start=T0, step_min=30, open_slot=True, send=True):
    at = start
    for r in recs:
        outage.observe(conn, dict(r), at)
        if send:
            outage.maybe_notify(conn, data=data, cfg=paths.load_config(data), now=at, transport=None,
                                open_slot=open_slot)
        at += timedelta(minutes=step_min)
    return at


def ledger(conn):
    return [dict(r) for r in conn.execute("SELECT surface, kind, counted, ref FROM send_ledger ORDER BY id")]


# ---------- classification ----------

@pytest.mark.parametrize("r,want", [
    (OFFLINE, "fail"), (OFFLINE_PRE, "fail"), (TIMEOUT, "fail"),
    (rec("failed", "router:http_error", "http_error"), "fail"),
    (rec("failed", "router:model_missing", "model_missing"), "fail"),
    (rec("failed", "router:error:RuntimeError"), "fail"),
    (rec("skipped_offline", "no_usable_endpoint", "offline"), "fail"),
    (OK, "ok"), (rec("offer", "sent", "ok"), "ok"), (rec("failed", "invalid:schema", "invalid"), "ok"),
    (rec("failed", "validator:lane", "ok"), "ok"),
    (rec("skipped_busy", "idle"), None), (rec("skipped_busy", "slots_busy"), None),
    (rec("skipped_busy", "gpu_lease"), None), (rec("lease", "tick_in_flight"), None),
    (rec("lease", "gpu_lease"), None), (rec("gated_silent", "no_change"), None),
    (rec("gated_off_band", "overnight"), None), (rec("gated_off_band", "controls_dnd"), None),
    (rec("interval_not_due", "slot_already_ran"), None), (rec("held", "HOLD"), None),
    (rec("failed", "intake:ValueError"), None), (rec("failed", "error:KeyError"), None),
    (rec("ran_noop", "snapshot"), None),
    # a Hermes policy refusal (consent scope, privacy, spent budget) is not an outage of the model
    (rec("failed", "router:error:refused:privacy_excluded"), None),
    (rec("failed", "router:error:refused:budget_exhausted"), None),
])
def test_classify_counts_only_model_failures(r, want):
    assert outage.classify(r) == want


# ---------- transient vs sustained ----------

def test_transient_failure_then_answer_is_never_degraded_and_sends_nothing(world):
    data, conn, fs, _ = world
    feed(conn, data, [OFFLINE, OFFLINE, OK])
    v = outage.view(conn, T0 + timedelta(hours=1))
    assert v["state"] == "ok" and v["failed_checks"] == 0
    assert fs.calls == [] and ledger(conn) == []


def test_idle_busy_lease_and_quiet_ticks_never_start_an_outage(world):
    data, conn, fs, _ = world
    neutral = [rec("skipped_busy", "idle"), rec("skipped_busy", "gpu_lease"), rec("lease", "tick_in_flight"),
               rec("gated_silent", "no_change"), rec("interval_not_due", "slot_already_ran")] * 4
    feed(conn, data, neutral)
    assert outage.view(conn, T0 + timedelta(hours=10))["state"] == "ok"
    assert fs.calls == []


def test_many_fast_failures_are_not_sustained_until_the_duration_passes(world):
    data, conn, fs, _ = world
    feed(conn, data, [OFFLINE] * 5, step_min=5)          # 5 failures over 20 minutes
    v = outage.view(conn, T0 + timedelta(minutes=20))
    assert v["state"] == "failing" and v["failed_checks"] == 5 and fs.calls == []


def test_long_but_too_few_failures_are_not_sustained(world):
    data, conn, fs, _ = world
    feed(conn, data, [OFFLINE, rec("gated_silent", "no_change"), OFFLINE], step_min=60)
    assert outage.view(conn, T0 + timedelta(hours=2))["state"] == "failing" and fs.calls == []


def test_sustained_outage_sends_one_generic_imessage_only_notice(world):
    data, conn, fs, _ = world
    feed(conn, data, [OFFLINE, TIMEOUT, OFFLINE] + [OFFLINE] * 6)
    assert len(fs.calls) == 1
    call = fs.calls[0]
    assert call["text"] == outage.NOTICE and call["imessage_only"] is True and call["ref"].startswith("outage:")
    assert "connect" not in call["text"] and "timeout" not in call["text"]
    assert ledger(conn) == [{"surface": "outage", "kind": "outage", "counted": 1, "ref": call["ref"]}]
    v = outage.view(conn, T0 + timedelta(hours=5))
    assert v["state"] == "degraded" and v["notice"] == "sent" and v["cause"] in outage.CAUSES


# ---------- suppression (never overrides a gate) ----------

def test_hold_suppresses_the_notice_and_it_goes_once_after_hold_lifts(world):
    data, conn, fs, _ = world
    paths.hold_path(data).write_text("{}")
    at = feed(conn, data, [OFFLINE] * 4)
    assert fs.calls == [] and ledger(conn) == []
    assert outage.view(conn, at)["notice"] == "suppressed"
    paths.hold_path(data).unlink()
    feed(conn, data, [OFFLINE] * 3, start=at)
    assert len(fs.calls) == 1


def test_closed_hours_or_dnd_suppress(world):
    data, conn, fs, _ = world
    feed(conn, data, [OFFLINE] * 6, open_slot=False)
    assert fs.calls == [] and ledger(conn) == []
    assert outage.view(conn, T0 + timedelta(hours=3))["state"] == "degraded"


def test_shadow_mode_shows_degraded_status_but_never_sends(world):
    data, conn, fs, _ = world
    paths.set_mode(data, "shadow", by="test", now=T0)
    feed(conn, data, [OFFLINE] * 6)
    assert fs.calls == [] and outage.view(conn, T0 + timedelta(hours=3))["state"] == "degraded"


def test_telegram_channel_never_carries_the_notice(world, monkeypatch):
    data, conn, fs, _ = world
    monkeypatch.setattr(sender, "load_credentials",
                        lambda home: sender.Credentials(token="t", chat_id="1", channel="telegram"))
    feed(conn, data, [OFFLINE] * 6)
    v = outage.view(conn, T0 + timedelta(hours=3))
    assert fs.calls == [] and ledger(conn) == [] and v["notice"] == "skipped" and v["state"] == "degraded"


def test_shared_budget_refusal_suppresses(world, monkeypatch):
    data, conn, fs, _ = world
    monkeypatch.setattr(caps, "global_claim", lambda *a, **k: "global_day_cap")
    feed(conn, data, [OFFLINE] * 6)
    assert fs.calls == [] and outage.view(conn, T0 + timedelta(hours=3))["notice"] == "suppressed"


def test_stop_after_the_outage_began_cancels_the_notice(world):
    data, conn, fs, _ = world
    at = feed(conn, data, [OFFLINE] * 2, send=False)
    phone.write_stop(data, command="stop", now=at, source={"test": True})
    feed(conn, data, [OFFLINE] * 6, start=at + timedelta(minutes=1))
    assert fs.calls == [] and ledger(conn) == []


def test_ambiguous_send_is_never_resent(world):
    data, conn, fs, _ = world
    fs.state = "unconfirmed"
    feed(conn, data, [OFFLINE] * 8)
    assert len(fs.calls) == 1 and outage.view(conn, T0 + timedelta(hours=4))["notice"] == "unconfirmed"


# ---------- recovery ----------

def test_recovery_resets_and_a_new_outage_the_same_day_does_not_text_again(world):
    data, conn, fs, _ = world
    at = feed(conn, data, [OFFLINE] * 4 + [OK])
    v = outage.view(conn, at)
    assert v["state"] == "ok" and v["failed_checks"] == 0 and v["recovered_at"] is not None and v["notice"] is None
    assert len(fs.calls) == 1
    at = feed(conn, data, [OFFLINE] * 4, start=at)
    v = outage.view(conn, at)
    assert v["state"] == "degraded" and len(fs.calls) == 1 and v["notice"] == "skipped"


def test_a_new_outage_on_a_later_day_can_text_once_again(world):
    data, conn, fs, _ = world
    feed(conn, data, [OFFLINE] * 4 + [OK])
    feed(conn, data, [OFFLINE] * 5, start=T0 + timedelta(days=1))
    assert len(fs.calls) == 2 and fs.calls[0]["ref"] != fs.calls[1]["ref"]


def test_stale_failure_starts_a_fresh_count(world):
    data, conn, fs, _ = world
    feed(conn, data, [OFFLINE] * 2, send=False)
    later = T0 + timedelta(hours=20)
    outage.observe(conn, dict(OFFLINE), later)
    v = outage.view(conn, later)
    assert v["state"] == "failing" and v["failed_checks"] == 1


# ---------- user-facing status ----------

def test_controls_status_shows_degraded_without_raw_errors(world):
    data, conn, fs, _ = world
    feed(conn, data, [rec("failed", "router:error:ConnectionRefusedError")] + [OFFLINE] * 4, send=False)
    conn.commit()
    st = controls.status(data, T0 + timedelta(hours=3))
    mh = st["model_health"]
    assert mh["state"] == "degraded" and mh["summary"] == outage.SUMMARY["degraded"]
    blob = json.dumps(mh)
    for raw in ("ConnectionRefused", "connect\"", "router:", "Error"):
        assert raw not in blob


def test_controls_status_without_any_outage_record_keeps_legacy_bytes(data_dir):
    (data_dir / "config.json").write_text(json.dumps({"mode": "shadow", "ramp": "week1"}))
    store.open_store(data_dir).close()
    st = controls.status(data_dir, T0)          # no v4 settings: the pre-outage status shape, byte for byte
    assert "model_health" not in st
    conn = store.open_existing(data_dir)
    try:
        mh = outage.view(conn, T0)
    finally:
        conn.close()
    assert mh["state"] == "ok" and mh["failed_checks"] == 0


# ---------- the real tick ----------

CCFG = ttj.CCFG


@pytest.fixture
def tick_world(data_dir, monkeypatch):
    (data_dir / "collectors.json").write_text(json.dumps(CCFG))
    (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    (data_dir / "config.json").write_text(json.dumps({"mode": "shadow", "ramp": "week1"}))
    (data_dir / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", "offline_grace_s": 0}))
    paths.set_mode(data_dir, "pilot", by="test", now=T0)
    creds = sender.Credentials(token="", chat_id="chat-guid-synthetic", channel="imessage")
    monkeypatch.setattr(sender, "load_credentials", lambda home: creds)
    fs = FakeSend()
    monkeypatch.setattr(sender, "send_text", fs)
    return data_dir, fs


def run_tick(at, script):
    r, t, c = make_router(script)
    return tick.run(now=at, collectors=collectors({"todoist": [TASK]}), judge_router=r, clock=c.monotonic)


def test_tick_sustained_offline_then_recovery_end_to_end(tick_world):
    data, fs = tick_world
    down = {"GET /models": [OSError("connect")]}
    decisions = []
    for i in range(5):
        decisions.append(run_tick(T0 + timedelta(minutes=30 * i), down)["decision"])
    assert decisions == ["skipped_offline"] * 5
    outage_sends = [c for c in fs.calls if c.get("ref", "").startswith("outage:")]
    assert len(outage_sends) == 1 and outage_sends[0]["text"] == outage.NOTICE
    st = controls.status(data, T0 + timedelta(minutes=125))["model_health"]
    assert st["state"] == "degraded" and st["notice"] == "sent"
    up = run_tick(T0 + timedelta(minutes=150), ready_script(decision("silent")))
    assert up["decision"] == "model_silent"
    st = controls.status(data, T0 + timedelta(minutes=151))
    assert "model_health" not in st             # recovered: a legacy (v1-v3) status is back to its old bytes
    conn = store.open_existing(data)
    try:
        v = outage.view(conn, T0 + timedelta(minutes=151))
    finally:
        conn.close()
    assert v["state"] == "ok" and v["recovered_at"] is not None
    assert len([c for c in fs.calls if c.get("ref", "").startswith("outage:")]) == 1


def test_tick_under_hold_observes_nothing_and_sends_nothing(tick_world):
    data, fs = tick_world
    run_tick(T0, {"GET /models": [OSError("connect")]})
    paths.hold_path(data).write_text("{}")
    for i in range(1, 6):
        assert run_tick(T0 + timedelta(minutes=30 * i), {"GET /models": [OSError("connect")]})["decision"] == "held"
    assert fs.calls == []
