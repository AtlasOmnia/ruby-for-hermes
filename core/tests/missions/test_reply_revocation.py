"""Reply lane: revocation, invalidation and crash recovery through the real engine, issuer, bridge and executor.

Falsification cases (review-runtime.md 1-2, review-privacy.md 2, Beta5.md amendment 1): the occurrence moves, the
policy changes or the event is cancelled after delivery / after publication; runtime invalidation after enqueue;
invalidation while Hands' area is unreachable (must report False, then flush before anything new publishes); a kill
between acceptance and publication and inside publication, then restart twice; swapped offers. Every case asserts
zero duplicate or stale provider writes.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from test_authority_world import Killed
from test_engine_support import NOW, Prep, event
from test_reply_support import T0, ReplyWorld

from ruby import issuer, mission_bridge as mb, mission_issuer as mi
from ruby.missions import engine


@pytest.fixture
def w(tmp_path, monkeypatch):
    return ReplyWorld(tmp_path, monkeypatch)


def _revocations(w) -> list:
    d = w.root / "missions" / "revocations"
    return [json.loads(p.read_text()) for p in sorted(d.glob("*.json"))]


def test_moved_occurrence_after_delivery_refuses_and_revokes(w):
    _, view = w.ready_offer()
    assert w.mission(revision=2) is not None                       # the event moved: generation 2
    out = w.approve(view)
    assert (out["state"], out["code"], out["confirm"]) == ("refused", "mission:stale_generation", mb.STALE)
    assert w.grants() == [] and w.incoming() == []
    (rev,) = _revocations(w)
    assert rev["kind"] == "occurrence" and rev["min_generation"] == 2 and rev["occurrence"] == view["occurrence"]


def test_moved_occurrence_after_publication_is_denied_at_the_executor(w):
    _, view = w.ready_offer()
    assert w.approve(view)["state"] == "published"
    w.mission(revision=2)
    assert mb.sync(w.data, now=T0 + timedelta(minutes=3))["revoked"] == 1
    w.run_hands(T0 + timedelta(minutes=4))
    rid = w.request_of(view["offer_id"])
    assert w.response(rid)["code"] == "mission:stale_generation" and w.provider.posts() == []
    assert w.provider.gets() == []                                 # no provider access at all


def test_runtime_invalidation_after_enqueue_denies_and_reports_true(w):
    _, view = w.ready_offer()
    assert w.approve(view)["state"] == "published"
    assert mb.invalidate(w.data, now=T0 + timedelta(minutes=3)) is True
    w.run_hands(T0 + timedelta(minutes=4))
    rid = w.request_of(view["offer_id"])
    assert w.response(rid)["code"] == "mission:revoked" and w.provider.calls == []
    w.run_hands(T0 + timedelta(minutes=5))
    assert w.provider.calls == []
    assert mb.status(w.data, now=T0 + timedelta(minutes=6))["offers"][0]["resolution"] == "no_effect"


def test_invalidation_before_acceptance_blocks_the_reply(w):
    _, view = w.ready_offer()
    assert mb.invalidate(w.data, now=T0 + timedelta(minutes=1)) is True
    out = w.approve(view)
    assert out["state"] == "refused" and out["code"] == "offer:revoked" and w.grants() == []


def test_invalidation_with_hands_unreachable_is_false_then_flushed_first(w):
    _, view = w.ready_offer()
    assert w.approve(view)["state"] == "published"
    area = w.root / "missions"
    aside = w.root / "missions-aside"
    area.rename(aside)
    assert mb.invalidate(w.data, now=T0 + timedelta(minutes=3)) is False     # caller must not proceed
    aside.rename(area)
    led = mi.open_ledger(w.data / mb.STATE)
    assert mi.pending_revocations(led) == 1
    led.close()
    out = mb.sync(w.data, now=T0 + timedelta(minutes=4))
    assert out["revocations_pending"] == 0
    w.run_hands(T0 + timedelta(minutes=5))
    assert w.response(w.request_of(view["offer_id"]))["code"] == "mission:revoked" and w.provider.calls == []


def test_publication_waits_for_every_pending_revocation(w):
    _, view = w.ready_offer()
    area = w.root / "missions" / "revocations"
    aside = area.with_name("revocations-aside")
    led = mi.open_ledger(w.data / mb.STATE)
    area.rename(aside)
    out = mi.revoke(led, w.root, kind="policy", profile="ruby", now=T0, min_revision=1)   # denies nothing current
    led.close()
    assert out["published"] is False
    aside.rename(area)
    from test_winjoin_support import WINDOWS, owner_entries, restore_owner_only, set_dacl, user_sid
    if WINDOWS:     # read-only attribute does not stop file creation in an NTFS directory: deny adding entries
        set_dacl(area, [(1, 0x3, 0x2 | 0x4, user_sid())] + owner_entries())
    else:
        area.chmod(0o500)                              # Hands' area readable, not writable: the flush keeps failing
    try:
        res = w.approve(view)
        assert (res["state"], res["code"], res["confirm"]) == ("accepted", "revocation:pending", mb.APPROVED_LATER)
        assert w.grants() == [] and w.incoming() == []
    finally:
        if WINDOWS:
            restore_owner_only(area)
        else:
            area.chmod(0o700)
    out = mb.sync(w.data, now=T0 + timedelta(minutes=3))
    assert out["revocations_pending"] == 0 and out["published"] == 1
    assert len(w.grants()) == 1 and len(w.incoming()) == 1


def test_policy_change_and_cancellation_refuse_with_scoped_revocations(tmp_path, monkeypatch):
    w = ReplyWorld(tmp_path / "policy", monkeypatch)
    _, view = w.ready_offer()
    w.settings = {**w.settings, "revision": w.settings["revision"] + 1}
    engine.run_once(w.data, w.settings, [event("occ-1", hours=30, now=NOW)], now=T0, gate=lambda: True,
                    prepare=Prep())
    out = w.approve(view)
    assert out["code"] == "mission:stale_policy" and w.grants() == []
    assert any(r["kind"] == "policy" and r["min_revision"] == w.settings["revision"] for r in _revocations(w))

    c = ReplyWorld(tmp_path / "cancel", monkeypatch)
    _, view = c.ready_offer()
    engine.run_once(c.data, c.settings, [], now=T0, gate=lambda: True, prepare=Prep())   # removed: cancelled
    out = c.approve(view)
    assert out["code"] == "mission:cancelled" and c.grants() == []
    assert any(r["kind"] == "cancel" for r in _revocations(c))


def test_kill_between_acceptance_and_publication_then_restart_twice(w, monkeypatch):
    _, view = w.ready_offer()
    real = mi.publish

    def die(*a, **k):
        raise Killed()

    monkeypatch.setattr(mi, "publish", die)
    with pytest.raises(Killed):
        w.approve(view)
    monkeypatch.setattr(mi, "publish", real)
    assert w.grants() == [] and w.incoming() == []
    rid = w.request_of(view["offer_id"])
    assert rid is not None                                         # original ids allocated before publication
    assert mb.sync(w.data, now=T0 + timedelta(minutes=3))["published"] == 1
    assert mb.sync(w.data, now=T0 + timedelta(minutes=3))["published"] == 0
    assert w.incoming() == [f"{rid}.json"] and len(w.grants()) == 1
    w.run_hands(T0 + timedelta(minutes=4))
    w.run_hands(T0 + timedelta(minutes=5))
    assert len(w.provider.posts()) == 1


def test_kill_inside_publication_after_the_binding_then_restart(w, monkeypatch):
    _, view = w.ready_offer()
    real = issuer.publish

    def die(*a, **k):
        raise Killed()

    monkeypatch.setattr(issuer, "publish", die)
    with pytest.raises(Killed):
        w.approve(view)
    monkeypatch.setattr(issuer, "publish", real)
    rid = w.request_of(view["offer_id"])
    assert (w.root / "missions" / "bindings" / f"{rid}.json").exists() and w.grants() == []
    w.run_hands(T0 + timedelta(minutes=3))                         # nothing runnable yet
    assert w.provider.calls == []
    for _ in range(2):
        mb.sync(w.data, now=T0 + timedelta(minutes=4))
    assert w.incoming() == [f"{rid}.json"] and len(w.grants()) == 1
    w.run_hands(T0 + timedelta(minutes=5))
    assert len(w.provider.posts()) == 1


def test_accepted_but_unpublished_offer_is_revoked_not_resumed_after_a_move(w, monkeypatch):
    _, view = w.ready_offer()
    real = mi.publish

    def die(*a, **k):
        raise Killed()

    monkeypatch.setattr(mi, "publish", die)
    with pytest.raises(Killed):
        w.approve(view)
    monkeypatch.setattr(mi, "publish", real)
    w.mission(revision=2)
    out = mb.sync(w.data, now=T0 + timedelta(minutes=3))
    assert out["revoked"] == 1 and out["published"] == 0
    assert w.incoming() == [] and w.grants() == []


def test_swapped_offers_cannot_cross_approve(w):
    w.enroll()
    m1 = w.mission()
    m2 = w.mission(ident="occ-2")
    a = w.propose(m1, ("ta",))
    b = w.propose(m2, ("tb",))
    assert w.deliver(a["offer_id"])["ok"]
    early = w.deliver(b["offer_id"], T0 + timedelta(minutes=5))
    assert early["ok"] is False and early["code"].startswith("send:")      # Ruby's own spacing / caps still apply
    assert w.deliver(b["offer_id"], T0 + timedelta(minutes=40))["ok"]
    if a["confirm_code"] == b["confirm_code"]:
        pytest.skip("confirm codes collide for this synthetic pair")
    out = w.reply(b["offer_id"], f"approve {a['confirm_code']}", now=T0 + timedelta(minutes=41))
    assert out["code"] == "reply:code" and w.grants() == []
    assert w.approve(b, now=T0 + timedelta(minutes=42))["state"] == "published"
    w.run_hands(T0 + timedelta(minutes=43))
    assert [c[1] for c in w.provider.posts()] == ["tb"]


def test_a_move_between_acceptance_and_publication_publishes_nothing(w, monkeypatch):
    _, view = w.ready_offer()
    real = mi.accept_reply

    def accept_then_move(*a, **k):
        out = real(*a, **k)
        w.mission(revision=2)                                      # the event moves right after acceptance
        return out

    monkeypatch.setattr(mi, "accept_reply", accept_then_move)
    out = w.approve(view)
    assert (out["state"], out["code"], out["confirm"]) == ("revoked", "mission:stale_generation", mb.STALE)
    assert w.grants() == [] and w.incoming() == []
    assert mb.sync(w.data, now=T0 + timedelta(minutes=3))["published"] == 0
    assert w.incoming() == []
