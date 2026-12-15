"""Authority lane: mission undo is a separate, exact, freshly gated capability (review-privacy.md 3, Beta5.md I).

A mission action never yields an undo token; reversal needs its own offer, delivery and authenticated reply, its own
binding and grant, and passes HOLD / STOP / revocation / drift / window checks before access and every write.
Falsify: replay a receipt or reply, pause after undo approval, change the task externally, revoke mid-undo, expired
window. Expect no restore (or exactly one verified restore) and no token anywhere the mission side can read.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from ruby import mission_issuer as mi
from ruby.hands import log, protocol, queue
from test_authority_world import NOW, World, world  # noqa: F401


def _executed(w, *task_ids, **kw):
    for t in task_ids:
        w.provider.add(t)
    acc = w.approve(w.act_offer(list(task_ids), **kw))
    w.run()
    assert w.response(acc["request_id"])["status"] == "executed"
    return acc


def _undo(w, acc, now=NOW, **kw):
    return w.approve(w.undo_offer(acc["request_id"], **kw), now=now)


def test_separately_authorized_undo_restores_once_and_is_independently_verified(world):
    acc = _executed(world, "t1")
    assert world.provider.tasks["t1"]["due"]["date"] == "2026-02-03"
    undo = _undo(world, acc)
    assert undo["offer_id"] != acc["offer_id"]
    world.run()
    assert world.response(undo["request_id"])["status"] == "undone"
    assert world.provider.tasks["t1"]["due"]["date"] == "2026-01-20"
    gets_after_write = [c for c in world.provider.calls[-2:] if c[0] == "GET"]
    assert gets_after_write, "the restore is judged by a separate read-back"
    assert world.receipt(acc["request_id"])["resolution"] == "reversed"
    assert world.receipt(undo["request_id"])["resolution"] == "complete"
    assert world.receipt(acc["request_id"])["undo_available"] is False
    # a second, separately approved undo of the same action is refused and writes nothing
    posts = len(world.provider.posts())
    again = _undo(world, acc, expires=NOW + timedelta(hours=5))       # a distinct offer (same content = same offer)
    world.run()
    assert world.response(again["request_id"])["code"] == "undo_done" and len(world.provider.posts()) == posts
    conn = log.open_log(world.data)
    try:
        assert conn.execute("SELECT COUNT(*) FROM actions WHERE undo_token IS NOT NULL").fetchone()[0] == 0
    finally:
        conn.close()


def test_token_only_and_unbound_undo_cannot_reach_a_mission_action(world):
    acc = _executed(world, "t1")
    legacy = protocol.build_undo("x" * 32, request_id="u" + "0" * 20, why_ref="rubyctl:undo", now=NOW)
    queue.enqueue(world.root, legacy)
    unbound = protocol.build_mission_undo(acc["request_id"], request_id="msn_" + "9" * 32,
                                          binding_id="b" + "9" * 32, origin_lane="personal", now=NOW, ttl_s=600)
    queue.enqueue(world.root, unbound)
    posts = len(world.provider.posts())
    world.run()
    assert world.response(legacy["request_id"])["code"] == "undo_unknown"
    assert world.response(unbound["request_id"])["code"] == "mission:unbound"
    assert len(world.provider.posts()) == posts
    assert world.provider.tasks["t1"]["due"]["date"] == "2026-02-03"


def test_undo_needs_its_own_reply_and_a_published_same_occurrence_target(world):
    acc = _executed(world, "t1")
    view, delivered = world.offer_and_deliver(world.undo_offer(acc["request_id"]))
    act_reply = world.ledger.execute("SELECT reply_message_id FROM acceptances WHERE offer_id=?",
                                     (acc["offer_id"],)).fetchone()[0]
    with pytest.raises(mi.IssuerError) as exc:              # the approval of the action is not an undo approval
        world.accept(world.reply(view, delivered, msg=act_reply))
    assert exc.value.code == "reply:replay"
    with pytest.raises(mi.IssuerError) as exc:
        mi.register_offer(world.ledger, world.undo_offer(acc["request_id"], occurrence="occ-other"), now=NOW)
    assert exc.value.code == "offer:undo_target"
    with pytest.raises(mi.IssuerError) as exc:
        mi.register_offer(world.ledger, world.undo_offer("msn_" + "7" * 32), now=NOW)
    assert exc.value.code == "offer:undo_target"


def test_pause_after_undo_approval_restores_nothing(world):
    acc = _executed(world, "t1")
    undo = _undo(world, acc)
    (world.control / "HOLD").write_text("held")
    posts, calls = len(world.provider.posts()), len(world.provider.calls)
    world.run()
    assert world.response(undo["request_id"])["code"] == "held"
    assert len(world.provider.calls) == calls                    # paused: not even a discretionary read
    assert len(world.files("grants")) == 1                       # the undo grant is not consumed under HOLD
    (world.control / "HOLD").unlink()
    world.run()
    world.run()
    assert len(world.provider.posts()) == posts and world.provider.tasks["t1"]["due"]["date"] == "2026-02-03"


def test_stop_after_undo_approval_voids_it(world):
    acc = _executed(world, "t1")
    undo = _undo(world, acc)
    (world.control / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s00000000000000aa",
                                                    "at": (NOW + timedelta(seconds=1)).isoformat(), "by": "cli",
                                                    "command": "stop"}))
    posts = len(world.provider.posts())
    world.run(now=NOW + timedelta(seconds=5))
    assert world.response(undo["request_id"])["code"] == "stopped" and len(world.provider.posts()) == posts


def test_external_change_after_the_action_refuses_the_undo(world):
    acc = _executed(world, "t1")
    undo = _undo(world, acc)
    world.provider.edit("t1", priority=4)                     # the user edited the task in Todoist
    posts = len(world.provider.posts())
    world.run()
    assert world.response(undo["request_id"])["code"] == "undo_drift" and len(world.provider.posts()) == posts
    assert world.provider.tasks["t1"]["due"]["date"] == "2026-02-03"


@pytest.mark.parametrize("kind", ["binding", "cancel"])
def test_revoked_undo_binding_restores_nothing(world, kind):
    acc = _executed(world, "t1")
    undo = _undo(world, acc)
    if kind == "binding":
        world.revoke(kind="binding", binding_id=undo["binding_id"])
    else:
        world.revoke(kind="cancel", lane="personal", occurrence="conf-2026-03:occ-1")
    posts = len(world.provider.posts())
    world.run()
    world.run()
    assert world.response(undo["request_id"])["code"] in ("mission:revoked", "mission:cancelled")
    assert len(world.provider.posts()) == posts


def test_revocation_during_undo_stops_before_the_next_restore_write(world):
    acc = _executed(world, "t1", "t2")
    undo = _undo(world, acc)
    world.provider.after_post.append(lambda task_id, body: world.revoke(kind="binding", binding_id=undo["binding_id"]))
    posts = len(world.provider.posts())
    world.run()
    world.provider.after_post.clear()
    resp = world.response(undo["request_id"])
    assert resp["status"] == "failed" and resp["code"] == "partial_restored"
    assert len(world.provider.posts()) == posts + 1           # exactly one restore write, then the guard refused
    assert world.receipt(acc["request_id"])["resolution"] == "complete"   # original stays executed, not "reversed"
    assert world.receipt(undo["request_id"])["resolution"] == "unresolved"


def test_low_level_issuer_and_hands_carry_a_current_generation_undo_binding(world):
    """Contract level only: the issuer and Hands can carry an undo bound to the current generation after a move.
    End to end the bridge (the only producer of mission offers) refuses undo after a move, a policy change, a
    cancellation, disable, STOP or an expired window (``test_authfix_undo``), so no such offer is ever registered
    in production; this pins that Hands' generation floor is not what forbids it."""
    acc = _executed(world, "t1")
    world.revoke(kind="occurrence", lane="personal", occurrence="conf-2026-03:occ-1", min_generation=2)
    with pytest.raises(mi.IssuerError):                       # a stale-generation undo offer is refused
        _undo(world, acc)
    undo = _undo(world, acc, generation=2)
    world.run()
    assert world.response(undo["request_id"])["status"] == "undone"
    assert world.provider.tasks["t1"]["due"]["date"] == "2026-01-20"


def test_expired_undo_window_refuses(world):
    acc = _executed(world, "t1")
    later = NOW + timedelta(hours=25)
    undo = _undo(world, acc, now=later, expires=later + timedelta(hours=1))
    posts = len(world.provider.posts())
    world.run(now=later)
    assert world.response(undo["request_id"])["code"] == "undo_expired" and len(world.provider.posts()) == posts
