"""authfix H2 (audit-authority): one conservative undo-eligibility predicate for proposal AND status.

Contract chosen (W4.md): a mission undo is refused whenever the act's mission is no longer current anywhere -- a
newer generation (moved), a policy change, a cancellation (Ruby mission row or issuer revocation), Missions
disabled / STOP / HOLD on Ruby's actual gate, or the Hands undo window expired. No revocation is narrowed to make an
undo possible. ``status`` reports exactly what ``propose_undo`` would do (``undo_available`` plus ``undo_blocked``).

Low level vs end to end: ``test_authority_undo`` proves the issuer and Hands *can* carry a current-generation undo
binding (contract level); the bridge, the only producer of mission offers, refuses that case end to end (here).
Offline, synthetic, disposable roots only.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from test_engine_support import NOW, Prep, event
from test_reply_support import T0, ReplyWorld

from ruby import mission_bridge as mb, mission_issuer as mi
from ruby.missions import configuration as C, engine


@pytest.fixture
def w(tmp_path, monkeypatch):
    return ReplyWorld(tmp_path, monkeypatch, configured=True)


def _executed(w):
    mid, view = w.ready_offer()
    assert w.approve(view)["state"] == "published"
    w.run_hands(T0 + timedelta(minutes=3))
    assert len(w.provider.posts()) == 1
    return mid, view, w.request_of(view["offer_id"])


def _act_status(w, now):
    return next(o for o in mb.status(w.data, now=now)["offers"] if o["kind"] == "act")


def _agree(w, rid, now, code):
    """propose_undo, undo_blocked and status agree on ``code`` (None = available)."""
    assert mb.undo_blocked(w.data, request_id=rid, now=now) == code
    st = _act_status(w, now)
    assert st["undo_available"] is (code is None) and st["undo_blocked"] == code
    if code is None:
        return mb.propose_undo(w.data, request_id=rid, now=now)
    with pytest.raises(mb.BridgeError) as exc:
        mb.propose_undo(w.data, request_id=rid, now=now)
    assert exc.value.code == code
    return None


AT = T0 + timedelta(minutes=5)


def _policy_change(w, at=AT):
    w.settings = {**w.settings, "revision": w.settings["revision"] + 1}
    engine.run_once(w.data, w.settings, [event("occ-1", hours=30, now=NOW)], now=at, gate=lambda: True,
                    prepare=Prep())


def _cancel(w, at=AT):
    engine.run_once(w.data, w.settings, [], now=at, gate=lambda: True, prepare=Prep())


def _move(w, at=AT):
    w.mission(revision=2, now=at)


def _disable(w, at=AT):
    doc = C.load(w.data)
    C.set_enabled(w.data, enabled=False, modes=None, revision=doc["revision"], now=at)


def _stop(w, at=AT):
    (w.data / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s00000000000000ab", "by": "cli", "command": "stop",
                                             "at": at.isoformat()}))


def _issuer_cancel(w, at=AT):
    led = mi.open_ledger(w.data / mb.STATE)
    try:
        offer = led.execute("SELECT lane, occurrence FROM offers WHERE kind = 'act'").fetchone()
        mi.revoke(led, w.root, kind="cancel", profile="ruby", now=at, lane=offer["lane"],
                  occurrence=offer["occurrence"])
    finally:
        led.close()


CASES = [(_policy_change, "mission:stale_policy"), (_cancel, "mission:cancelled"), (_move, "mission:stale_generation"),
         (_disable, "mission:disabled"), (_stop, "mission:stopped"), (_issuer_cancel, "mission:cancelled")]


def test_baseline_undo_is_available_and_status_agrees(w):
    _, _, rid = _executed(w)
    undo = _agree(w, rid, T0 + timedelta(minutes=40), None)
    assert undo["kind"] == "undo" and undo["undo_of"] == rid


@pytest.mark.parametrize("change,code", CASES, ids=[c[1] + ":" + c[0].__name__ for c in CASES])
def test_undo_refused_after_change_and_status_agrees(w, change, code):
    _, _, rid = _executed(w)
    grants = len(w.grants())
    change(w)
    _agree(w, rid, T0 + timedelta(minutes=40), code)
    assert len(w.grants()) == grants and len(w.provider.posts()) == 1


def test_expired_undo_window_is_explicit_in_proposal_and_status(w):
    _, _, rid = _executed(w)
    _agree(w, rid, T0 + timedelta(hours=25), "undo:expired")


def test_status_never_claims_undo_before_execution_or_after_reversal(w):
    mid, view = w.ready_offer()
    assert w.approve(view)["state"] == "published"
    rid = w.request_of(view["offer_id"])
    _agree(w, rid, T0 + timedelta(minutes=3), "undo:unavailable")         # queued, not executed
    w.run_hands(T0 + timedelta(minutes=3))
    t = T0 + timedelta(minutes=40)
    undo = _agree(w, rid, t, None)
    assert w.deliver(undo["offer_id"], t)["ok"]
    assert w.approve(undo, now=t + timedelta(minutes=2))["state"] == "published"
    w.run_hands(t + timedelta(minutes=3))
    assert len(w.provider.posts()) == 2
    _agree(w, rid, t + timedelta(minutes=5), "undo:unavailable")          # reversed
    sync = mb.sync(w.data, now=t + timedelta(minutes=6))                   # an executed undo is not "revoked" later
    assert sync["revoked"] == 0
    st = {o["kind"]: o for o in mb.status(w.data, now=t + timedelta(minutes=7))["offers"]}
    assert st["undo"]["state"] == "published" and st["undo"]["undo_available"] is False


@pytest.mark.parametrize("change", [_disable, _stop, _move], ids=lambda f: f.__name__)
def test_change_between_undo_proposal_and_reply_approves_nothing(w, change):
    _, _, rid = _executed(w)
    t = T0 + timedelta(minutes=40)
    undo = mb.propose_undo(w.data, request_id=rid, now=t)
    assert w.deliver(undo["offer_id"], t)["ok"]
    change(w, t + timedelta(minutes=1))
    out = w.approve(undo, now=t + timedelta(minutes=2))
    assert out["state"] != "published"
    assert len(w.grants()) == 1 and w.incoming() == []
    w.run_hands(t + timedelta(minutes=3))
    assert len(w.provider.posts()) == 1 and w.provider.tasks["t1"]["due"]["date"] == "2026-12-16"


def test_missions_never_set_up_on_ruby_offers_no_undo(tmp_path, monkeypatch):
    """No Ruby mission configuration at all (e.g. removed): the actual gate is closed, so no undo is offered."""
    v = ReplyWorld(tmp_path, monkeypatch)
    _, view = v.ready_offer()
    assert v.approve(view)["state"] == "published"
    v.run_hands(T0 + timedelta(minutes=3))
    (v.data / "missions" / "runtime" / C.CONFIG).unlink()  # configuration removed after execution
    _agree(v, v.request_of(view["offer_id"]), T0 + timedelta(minutes=40), "mission:not_set_up")
