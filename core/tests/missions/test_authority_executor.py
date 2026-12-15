"""Authority lane: Hands executor protections for mission requests, through the real ``executor.run_once`` with an
injected offline provider.

Falsification cases from review-privacy.md 2, review-runtime.md 1-2 and Beta5.md amendment 1: mission downgrade,
missing / swapped / replayed binding, local profile / environment / lane binding, expiry, revocation after enqueue,
after grant consumption, during preflight and mid-batch, latched revocation, malformed revocation input, kill after a
provider mutation then restart twice (with cancellation and with mission dispatch turned off), STOP. Every case asserts
the provider calls: zero duplicate or stale writes.
"""
from __future__ import annotations

import json
import shutil
from datetime import timedelta

import pytest

from ruby import mission_issuer as mi
from ruby.hands import authority, executor, mission_guard, protocol, queue
from test_authority_world import NOW, PROFILE, TOKEN, Killed, World, world  # noqa: F401


def _one(w, *task_ids, **kw):
    for t in task_ids:
        w.provider.add(t)
    return w.approve(w.act_offer(list(task_ids), **kw))


def test_bound_mission_request_executes_once_without_any_undo_token(world):
    acc = _one(world, "t1")
    rid = acc["request_id"]
    counts = world.run()
    assert counts.get("executed") == 1
    assert [c[:2] for c in world.provider.posts()] == [("POST", "t1")]
    assert world.provider.tasks["t1"]["due"]["date"] == "2026-02-03"
    resp = world.response(rid)
    assert resp["status"] == "executed" and resp["undo_token"] is None
    assert world.row(rid)["undo_token"] is None
    rec = world.receipt(rid)
    assert rec["resolution"] == "complete" and rec["undo_available"] is True and rec["binding_id"] == acc["binding_id"]
    assert set(rec) == mi.RECEIPT_KEYS | {"undo_available"}
    world.run()
    world.run()
    assert len(world.provider.posts()) == 1                             # restart: never replayed
    assert b"Synthetic task" not in world.all_bytes()                    # no task text in queue, receipts, ledger


def test_mission_dispatch_off_refuses_before_any_provider_access(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    acc = _one(w, "t1")
    w.write_config(missions=False)
    w.run()
    assert w.response(acc["request_id"])["code"] == "mission:disabled"
    assert w.provider.calls == [] and len(w.files("grants")) == 1        # grant left unconsumed


def test_legacy_unconfigured_workspace_never_runs_a_mission(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    acc = _one(w, "t1")
    (w.control / "collectors.json").unlink()                              # legacy: not provably production
    w.run()
    assert w.response(acc["request_id"])["code"] == "mission:environment" and w.provider.calls == []


@pytest.mark.parametrize("mutate,code", [
    (lambda d: d.update(request_id="request_0001"), "mission:downgrade"),          # why_ref claims, id does not
    (lambda d: d.update(why_ref="proposal:1"), "mission:downgrade"),               # id claims, why_ref does not
    (lambda d: d.update(why_ref="mission:b" + "f" * 32), "mission:binding_mismatch"),
    (lambda d: d.update(request_id="msn_" + "e" * 32), "mission:unbound"),        # no binding was published
])
def test_partial_or_forged_namespace_claims_never_fall_back_to_legacy(world, mutate, code):
    acc = _one(world, "t1")
    path = world.root / "incoming" / f"{acc['request_id']}.json"
    doc = json.loads(path.read_text())
    mutate(doc)
    path.unlink()
    # the user's legacy grant for exactly this request also exists: a downgrade would make it executable
    g = authority.build_grant(request_id=doc["request_id"], action_type=doc["action_type"], params=doc["params"],
                              source={"chat_id": "424242", "message_id": "901", "user_id": "424242"}, now=NOW)
    authority.write_grant(world.root, g)
    queue.enqueue(world.root, doc)
    world.run()
    assert world.response(doc["request_id"])["code"] == code
    assert world.provider.calls == []


def test_missing_or_tampered_binding_is_refused_and_the_grant_survives(world):
    acc = _one(world, "t1")
    rid = acc["request_id"]
    path = mission_guard.binding_path(world.root, rid)
    binding = json.loads(path.read_text())
    path.unlink()
    path.write_text(json.dumps({**binding, "generation": 9}))            # edited after publication
    world.run()
    assert world.response(rid)["code"] == "mission:binding_invalid"
    assert world.provider.calls == [] and len(world.files("grants")) == 1


def test_swapped_bindings_and_grants_between_two_offers_refuse(world):
    a = _one(world, "t1")
    b = _one(world, "t2", occurrence="occ-2")
    pa, pb = (mission_guard.binding_path(world.root, x["request_id"]) for x in (a, b))
    tmp = pa.with_suffix(".swap")
    shutil.move(pa, tmp)
    shutil.move(pb, pa)
    shutil.move(tmp, pb)
    world.run()
    for x in (a, b):
        assert world.response(x["request_id"])["code"] == "mission:binding_mismatch"
    assert world.provider.calls == [] and len(world.files("grants")) == 2


def test_binding_names_the_exact_grant_a_substitute_grant_is_left_unused(world):
    acc = _one(world, "t1")
    rid = acc["request_id"]
    original = world.files("grants")[0]
    good = json.loads((world.root / "grants" / original).read_text())
    (world.root / "grants" / original).unlink()
    doc = json.loads((world.root / "incoming" / f"{rid}.json").read_text())
    other = authority.build_grant(request_id=rid, action_type=doc["action_type"], params=doc["params"],
                                  source=good["source"], now=NOW)          # valid grant, not the bound one
    authority.write_grant(world.root, other)
    world.run()
    assert world.response(rid)["code"] == "grant:binding"
    assert world.provider.calls == [] and world.files("grants") == [f"{other['grant_id']}.json"]


@pytest.mark.parametrize("missions,code", [
    ({"profile": "other"}, "mission:local_binding"),
    ({"lanes": ["business"]}, "mission:local_binding"),
])
def test_executor_local_binding_is_deny_only(tmp_path, monkeypatch, missions, code):
    w = World(tmp_path, monkeypatch)
    acc = _one(w, "t1")
    cfg = json.loads((w.data / "hands.json").read_text())
    cfg["missions"].update(missions)
    (w.data / "hands.json").write_text(json.dumps(cfg))
    w.run()
    assert w.response(acc["request_id"])["code"] == code and w.provider.calls == []


def test_expired_binding_is_refused_at_admission(world):
    acc = _one(world, "t1", expires=NOW + timedelta(minutes=20))
    world.run(now=NOW + timedelta(minutes=21))
    assert world.response(acc["request_id"])["code"] in ("expired", "mission:expired")
    assert world.provider.calls == []


@pytest.mark.parametrize("revoke,code", [
    ({"kind": "occurrence", "lane": "personal", "occurrence": "conf-2026-03:occ-1", "min_generation": 2},
     "mission:stale_generation"),                               # the event moved: generation 2 now current
    ({"kind": "cancel", "lane": "personal", "occurrence": "conf-2026-03:occ-1"}, "mission:cancelled"),
    ({"kind": "policy", "min_revision": 2}, "mission:stale_policy"),
    ({"kind": "all"}, "mission:revoked"),
])
def test_revocation_after_enqueue_refuses_before_provider_access(world, revoke, code):
    acc = _one(world, "t1")
    if revoke["kind"] == "all":
        world.revoke(now=NOW + timedelta(seconds=1), **revoke)
    else:
        world.revoke(**revoke)
    for _ in range(2):                                          # revoke, then retry twice
        world.run(now=NOW + timedelta(seconds=2))
    assert world.response(acc["request_id"])["code"] == code
    assert world.provider.calls == [] and world.receipt(acc["request_id"])["resolution"] == "no_effect"
    assert len(world.files("grants")) == 1 and world.files("grants/used") == []   # refused before consumption


def test_revoking_one_binding_leaves_another_occurrence_untouched(world):
    a = _one(world, "t1")
    b = _one(world, "t2", occurrence="occ-2")
    world.revoke(kind="binding", binding_id=a["binding_id"])
    world.run()
    assert world.response(a["request_id"])["code"] == "mission:revoked"
    assert world.response(b["request_id"])["status"] == "executed"
    assert [c[1] for c in world.provider.posts()] == ["t2"]


def test_occurrence_moved_after_grant_consumption_writes_nothing(world, monkeypatch):
    acc = _one(world, "t1")
    real = authority.authorize_bound

    def consume_then_move(*a, **k):
        out = real(*a, **k)
        world.revoke(kind="occurrence", lane="personal", occurrence="conf-2026-03:occ-1", min_generation=2)
        return out
    monkeypatch.setattr(authority, "authorize_bound", consume_then_move)
    world.run()
    assert world.response(acc["request_id"])["code"] == "mission:stale_generation"
    assert world.provider.calls == [] and len(world.files("grants/used")) == 1   # consumed, never acted on
    monkeypatch.setattr(authority, "authorize_bound", real)
    world.run()
    world.run()
    assert world.provider.calls == []


def test_revocation_during_preflight_reads_prevents_every_write(world):
    acc = _one(world, "t1", "t2")
    world.provider.before_get.append(lambda task_id: task_id == "t2" and world.revoke(
        kind="cancel", lane="personal", occurrence="conf-2026-03:occ-1"))
    world.run()
    assert world.response(acc["request_id"])["code"] == "mission:cancelled"
    assert world.provider.posts() == []


def test_revocation_mid_batch_stops_the_next_write_and_restores_the_first(world):
    acc = _one(world, "t1", "t2")
    before = world.provider.tasks["t1"]["due"]["date"]
    world.provider.after_post.append(lambda task_id, body: task_id == "t1" and body.get("due_date") == "2026-02-03"
                                     and world.revoke(kind="binding", binding_id=acc["binding_id"]))
    world.run()
    resp = world.response(acc["request_id"])
    assert resp["status"] == "failed" and resp["code"] == "mission:revoked"
    targets = [(c[1], c[2]) for c in world.provider.posts()]
    assert targets == [("t1", {"due_date": "2026-02-03"}), ("t1", {"due_date": before})]   # t2 never written
    assert world.provider.tasks["t1"]["due"]["date"] == before
    assert world.receipt(acc["request_id"])["resolution"] == "no_effect"


def test_a_seen_revocation_is_latched_and_deleting_the_file_never_revives(world):
    a = _one(world, "t1")
    world.revoke(kind="occurrence", lane="personal", occurrence="conf-2026-03:occ-1", min_generation=2)
    world.run()
    assert world.response(a["request_id"])["code"] == "mission:stale_generation"
    for name in world.files("missions/revocations"):
        (world.root / "missions" / "revocations" / name).unlink()
    # a second generation-1 approval published by a confused (or replayed) issuer state
    world.ledger.execute("DELETE FROM revocations")
    b = _one(world, "t2")
    world.run()
    assert world.response(b["request_id"])["code"] == "mission:stale_generation"
    assert world.provider.calls == []


@pytest.mark.parametrize("plant", ["garbage", "unknown_kind", "misnamed", "missing_area"])
def test_unreadable_revocation_input_denies_every_mission(world, plant):
    acc = _one(world, "t1")
    area = world.root / "missions" / "revocations"
    if plant == "garbage":
        (area / "rdeadbeef.json").write_text("{not json")
    elif plant == "unknown_kind":
        doc = {"v": 1, "schema": mission_guard.REVOCATION_SCHEMA, "kind": "allow", "profile": PROFILE,
               "at": NOW.isoformat()}
        (area / mission_guard.revocation_name(doc)).write_text(json.dumps(doc))
    elif plant == "misnamed":
        doc = {"v": 1, "schema": mission_guard.REVOCATION_SCHEMA, "kind": "all", "profile": "other",
               "at": NOW.isoformat()}
        (area / "r0000.json").write_text(json.dumps(doc))
    else:
        shutil.rmtree(area)

    def run_without_recreating():
        real = mission_guard.ensure
        mission_guard.ensure = lambda root: None
        try:
            world.run()
        finally:
            mission_guard.ensure = real
    run_without_recreating()
    import os
    refusal = world.response(acc["request_id"])["code"]
    if plant == "missing_area" and os.name == "nt":
        assert refusal == "mission:storage_unsafe"  # NTFS owner check precedes journal parsing
    else:
        assert refusal.startswith("mission:revocations_")
    assert world.provider.calls == []


def test_stop_voids_a_queued_mission_request(world):
    acc = _one(world, "t1")
    (world.control / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s0123456789abcdef", "at":
                                                    (NOW + timedelta(seconds=1)).isoformat(), "by": "cli",
                                                    "command": "stop"}))
    world.run(now=NOW + timedelta(seconds=5))
    assert world.response(acc["request_id"])["code"] == "stopped" and world.provider.calls == []


def test_kill_after_mutation_then_restart_twice_never_resubmits_and_never_claims_success(world):
    acc = _one(world, "t1")
    rid = acc["request_id"]

    def die(task_id, body):
        raise Killed()
    world.provider.after_post.append(die)                 # the write lands, the process dies before journaling
    with pytest.raises(Killed):
        world.run()
    world.provider.after_post.clear()
    assert world.row(rid)["status"] == "started"
    # the occurrence is cancelled while the executor is down
    world.revoke(kind="cancel", lane="personal", occurrence="conf-2026-03:occ-1")
    world.run()
    world.run()
    assert len(world.provider.posts()) == 1                # zero resubmission
    resp = world.response(rid)
    assert resp["status"] == "failed" and resp["code"] == "interrupted" and resp["undo_token"] is None
    rec = world.receipt(rid)
    assert rec["status"] == "interrupted" and rec["resolution"] == "unresolved"     # never inferred complete
    assert rec["reconcile"] == {"prior": 0, "applied": 1, "changed": 0, "unknown": 0}
    assert rec["undo_available"] is False


def test_unresolved_receipt_stays_visible_and_reconciled_after_missions_are_turned_off(world):
    acc = _one(world, "t1")
    rid = acc["request_id"]

    def die(task_id, body):
        raise Killed()
    world.provider.before_post.append(die)                 # dies before the write is sent: effect never landed
    with pytest.raises(Killed):
        world.run()
    world.provider.before_post.clear()
    world.write_config(missions=False)                     # the user turns missions off before the next tick
    world.run()
    rec = world.receipt(rid)
    assert rec is not None and rec["status"] == "interrupted"
    assert rec["reconcile"] == {"prior": 1, "applied": 0, "changed": 0, "unknown": 0}
    assert rec["resolution"] == "no_effect" and world.provider.posts() == [("POST", "t1", {"due_date": "2026-02-03"})]
    st = mi.status(world.ledger, world.root, acc["offer_id"], now=NOW)
    assert st["receipt"]["resolution"] == "no_effect" and st["state"] == "published"


def test_hold_pauses_mission_reconciliation_reads(world):
    acc = _one(world, "t1")

    def die(task_id, body):
        raise Killed()
    world.provider.after_post.append(die)
    with pytest.raises(Killed):
        world.run()
    world.provider.after_post.clear()
    (world.control / "HOLD").write_text("held")
    calls = len(world.provider.calls)
    world.run()
    assert len(world.provider.calls) == calls                # paused: no discretionary reads
    assert world.receipt(acc["request_id"])["resolution"] == "unresolved"
    (world.control / "HOLD").unlink()
    world.run()
    assert world.receipt(acc["request_id"])["reconcile"]["applied"] == 1
