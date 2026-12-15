"""Authority lane: trusted issuer (offer -> verified delivery -> one authenticated exact reply -> durable publication).

Falsification cases from review-privacy.md 1-2 and Beta5.md amendment 1: replace the plan under the same offer,
replay a reply, generic / model / dashboard assent, wrong user, expired offer, revocation before acceptance and before
publication, and kill between publications then restart twice. Each expects zero extra grants and queue entries.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from ruby import mission_issuer as mi
from ruby.hands import authority, mission_guard, protocol
from test_authority_world import CHAT, NOW, PROFILE, STRANGER, USER, Killed, world  # noqa: F401


def _counts(w):
    return (len(w.files("grants")), len(w.files("grants/used")), len(w.files("incoming")),
            len(w.files("missions/bindings")))


def test_exact_reply_publishes_one_binding_grant_and_request(world):
    world.provider.add("t1")
    offer = world.act_offer(["t1"])
    view, delivered = world.offer_and_deliver(offer)
    assert view["state"] == "offered" and len(view["confirm_code"]) == mi.CONFIRM_LEN
    assert view["tasks"] == offer["tasks"] and view["generation"] == 1    # exactly what the user is shown
    accepted = world.accept(world.reply(view, delivered))
    assert _counts(world) == (0, 0, 0, 0)                                # nothing published before publish()
    out = mi.publish(world.ledger, world.root, view["offer_id"], now=NOW)
    rid = out["request_id"]
    assert rid == accepted["request_id"] and protocol.MISSION_REQUEST_ID_RE.fullmatch(rid)
    assert _counts(world) == (1, 0, 1, 1)
    doc = json.loads((world.root / "incoming" / f"{rid}.json").read_text())
    assert doc["why_ref"] == f"mission:{out['binding_id']}" and doc["level"] == "ask"
    binding = mission_guard.load_binding(world.root, rid)
    grant = json.loads((world.root / "grants" / world.files("grants")[0]).read_text())
    assert binding["grant_id"] == grant["grant_id"] and grant["request_id"] == rid
    assert binding["params_sha256"] == grant["params_sha256"] == authority.params_sha256(doc["params"])
    assert binding["reply"] == grant["source"] and binding["delivery"]["message_id"] == delivered
    assert binding["offer_digest"] == view["offer_digest"] and binding["generation"] == 1
    assert mission_guard.binding_digest(binding) == binding["binding_sha256"]
    # republishing (a crash-restart replay) changes nothing
    mi.publish(world.ledger, world.root, view["offer_id"], now=NOW)
    assert _counts(world) == (1, 0, 1, 1)


def test_offer_identity_is_content_and_a_delivered_message_carries_one_offer(world):
    world.provider.add("t1")
    offer = world.act_offer(["t1"])
    view, delivered = world.offer_and_deliver(offer)
    assert mi.register_offer(world.ledger, offer, now=NOW)["offer_id"] == view["offer_id"]   # idempotent
    swapped = world.act_offer(["t1"], due="2026-02-09")                                    # a replaced plan
    other = mi.register_offer(world.ledger, swapped, now=NOW)
    assert other["offer_id"] != view["offer_id"] and other["confirm_code"] != view["confirm_code"]
    with pytest.raises(mi.IssuerError) as exc:          # cannot be slipped under the already-delivered message
        mi.record_delivery(world.ledger, other["offer_id"], chat_id=CHAT, message_id=delivered, now=NOW)
    assert exc.value.code == "delivery:conflict"
    with pytest.raises(mi.IssuerError):
        mi.record_delivery(world.ledger, view["offer_id"], chat_id=CHAT, message_id="99999", now=NOW)
    # the reply to the delivered message binds only the delivered plan; the swapped code does not approve it
    with pytest.raises(mi.IssuerError) as exc:
        world.accept(world.reply(view, delivered, code=other["confirm_code"]))
    assert exc.value.code == "reply:code"
    assert _counts(world) == (0, 0, 0, 0)


@pytest.mark.parametrize("change,code", [
    ({"code": "OK"}, "reply:code"),                     # generic assent / thumbs-up
    ({"code": ""}, "reply:code"),
    ({"decision": "maybe"}, "reply:decision"),
    ({"channel": "dashboard"}, "reply:channel"),        # a Controls click is not an authenticated channel reply
    ({"channel": "model"}, "reply:channel"),
    ({"user": STRANGER}, "reply:source"),
])
def test_unqualified_replies_mint_nothing(world, change, code):
    world.provider.add("t1")
    view, delivered = world.offer_and_deliver(world.act_offer(["t1"]))
    with pytest.raises(mi.IssuerError) as exc:
        world.accept(world.reply(view, delivered, **change))
    assert exc.value.code == code
    assert world.ledger.execute("SELECT COUNT(*) FROM acceptances").fetchone()[0] == 0
    with pytest.raises(mi.IssuerError):
        mi.publish(world.ledger, world.root, view["offer_id"], now=NOW)
    assert _counts(world) == (0, 0, 0, 0)


def test_model_generated_or_unbound_confirmations_are_refused(world):
    world.provider.add("t1")
    view, delivered = world.offer_and_deliver(world.act_offer(["t1"]))
    fake = {"channel": "telegram", "chat_id": CHAT, "message_id": "8001", "user_id": USER,
            "in_reply_to": delivered, "decision": "approve", "confirm_code": view["confirm_code"]}
    with pytest.raises(mi.IssuerError) as exc:          # a dict a model produced is not an adapter observation
        world.accept(fake)
    assert exc.value.code == "reply:unauthenticated"
    with pytest.raises(mi.IssuerError) as exc:          # answering some other message is not answering the offer
        world.accept(world.reply(view, "5555"))
    assert exc.value.code == "reply:no_delivery"
    with pytest.raises(mi.IssuerError) as exc:          # the offer message itself is not a reply
        world.accept(world.reply(view, delivered, msg=delivered))
    assert exc.value.code == "reply:no_delivery"
    assert _counts(world) == (0, 0, 0, 0)


def test_a_reply_message_is_usable_once_even_after_a_refusal(world):
    world.provider.add("t1")
    world.provider.add("t2")
    view, delivered = world.offer_and_deliver(world.act_offer(["t1"]))
    reply = world.reply(view, delivered)
    world.accept(reply)
    with pytest.raises(mi.IssuerError) as exc:
        world.accept(reply)                                                 # replay
    assert exc.value.code == "reply:replay"
    view2, delivered2 = world.offer_and_deliver(world.act_offer(["t2"]))
    bad = world.reply(view2, delivered2, code="000000")
    with pytest.raises(mi.IssuerError):
        world.accept(bad)
    fixed = mi.AuthenticatedReply(**{**bad.__dict__, "confirm_code": view2["confirm_code"]})
    with pytest.raises(mi.IssuerError) as exc:          # the same message re-submitted with a corrected code
        world.accept(fixed)
    assert exc.value.code == "reply:replay"
    with pytest.raises(mi.IssuerError) as exc:          # an accepted offer is never re-accepted by another reply
        world.accept(world.reply(view, delivered))
    assert exc.value.code == "offer:accepted"
    assert world.ledger.execute("SELECT COUNT(*) FROM acceptances").fetchone()[0] == 1


def test_expired_offer_and_out_of_lane_offers_are_refused(world):
    world.provider.add("t1")
    view, delivered = world.offer_and_deliver(world.act_offer(["t1"], expires=NOW + timedelta(minutes=30)))
    with pytest.raises(mi.IssuerError) as exc:
        world.accept(world.reply(view, delivered), now=NOW + timedelta(minutes=31))
    assert exc.value.code == "offer:expired"
    with pytest.raises(mi.IssuerError) as exc:
        mi.register_offer(world.ledger, world.act_offer(["t1"], lane="work"), now=NOW)
    assert exc.value.code == "never:work_lane"
    with pytest.raises(mi.IssuerError):
        mi.register_offer(world.ledger, {**world.act_offer(["t1"]), "action_type": "email.send"}, now=NOW)
    with pytest.raises(mi.IssuerError):
        mi.register_offer(world.ledger, world.act_offer(["t1"], expires=NOW + timedelta(days=3)), now=NOW)
    with pytest.raises(mi.IssuerError):
        mi.register_offer(world.ledger, {**world.act_offer(["t1"]), "environment": "demo"}, now=NOW)
    assert _counts(world) == (0, 0, 0, 0)


def test_revocation_before_acceptance_and_before_publication_blocks_issuance(world):
    world.provider.add("t1")
    world.provider.add("t2")
    view, delivered = world.offer_and_deliver(world.act_offer(["t1"]))
    world.revoke(kind="occurrence", lane="personal", occurrence="conf-2026-03:occ-1", min_generation=2)
    with pytest.raises(mi.IssuerError) as exc:
        world.accept(world.reply(view, delivered))
    assert exc.value.code == "offer:revoked"
    view2, delivered2 = world.offer_and_deliver(world.act_offer(["t2"], occurrence="occ-2"))
    world.accept(world.reply(view2, delivered2))
    world.revoke(kind="cancel", lane="personal", occurrence="occ-2")
    with pytest.raises(mi.IssuerError) as exc:
        mi.publish(world.ledger, world.root, view2["offer_id"], now=NOW)
    assert exc.value.code == "offer:revoked"
    assert _counts(world) == (0, 0, 0, 0)
    assert len(world.files("missions/revocations")) == 2
    with pytest.raises(mi.IssuerError):                 # a stale generation cannot even be offered again
        mi.register_offer(world.ledger, world.act_offer(["t1"], due="2026-02-05"), now=NOW)


@pytest.mark.parametrize("die_at", ["binding", "grant", "request"])
def test_kill_between_publications_then_restart_twice_has_no_duplicate(world, monkeypatch, die_at):
    world.provider.add("t1")
    accepted = world.approve(world.act_offer(["t1"]), publish=False)
    offer_id = accepted["offer_id"]
    from ruby import issuer
    from ruby.hands import queue as hq
    target = {"binding": (mi, "_write_new"), "grant": (issuer, "publish"), "request": (hq, "enqueue")}[die_at]
    real = getattr(*target)

    def dying(*a, **k):
        real(*a, **k)                          # the step lands, then the process dies before recording it
        raise Killed()
    monkeypatch.setattr(*target, dying)
    with pytest.raises(Killed):
        mi.publish(world.ledger, world.root, offer_id, now=NOW)
    monkeypatch.setattr(*target, real)
    assert mi.recover(world.ledger, world.root, now=NOW) == [(offer_id, "published")]
    assert mi.recover(world.ledger, world.root, now=NOW) == []
    mi.publish(world.ledger, world.root, offer_id, now=NOW)
    assert _counts(world) == (1, 0, 1, 1)
    assert mi.status(world.ledger, world.root, offer_id, now=NOW)["published"] == ["binding", "grant", "request"]
    world.run()
    world.run()
    assert len(world.provider.posts()) == 1 and _counts(world) == (0, 1, 0, 1)


def test_publication_never_creates_hands_directories(tmp_path, monkeypatch):
    from test_authority_world import World
    w = World(tmp_path, monkeypatch, missions=False)       # missions off: Hands made no mission area
    w.provider.add("t1")
    accepted = w.approve(w.act_offer(["t1"]), publish=False)
    with pytest.raises(mi.IssuerError) as exc:
        mi.publish(w.ledger, w.root, accepted["offer_id"], now=NOW)
    assert exc.value.code == "hands_unavailable"
    assert not (w.root / "missions").exists() and _counts(w) == (0, 0, 0, 0)
    assert w.revoke(kind="all")["published"] is False       # reported, never silently "revoked"


def test_ledger_rejects_links_and_is_owner_only(tmp_path):
    from ruby.missions import permissions
    from test_winjoin_support import WINDOWS, add_foreign_ace, assert_owner_only, restore_owner_only
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(mi.IssuerError):
        mi.open_ledger(link)
    if WINDOWS:                                          # a junction is a reparse point too, never followed
        import _winapi
        junction = tmp_path / "junction"
        _winapi.CreateJunction(str(real), str(junction))
        with pytest.raises(mi.IssuerError):
            mi.open_ledger(junction)
        assert list(real.iterdir()) == []
    conn = mi.open_ledger(tmp_path / "ledger dir")
    conn.close()
    assert_owner_only(tmp_path / "ledger dir", directory=True)      # POSIX 0700/0600; Windows owner + DACL
    assert_owner_only(tmp_path / "ledger dir" / "mission_authority.db", directory=False)
    if WINDOWS:                                          # an untrusted ACE is refused, never repaired
        ledger = tmp_path / "ledger dir" / "mission_authority.db"
        add_foreign_ace(ledger)
        with pytest.raises(mi.IssuerError) as exc:
            mi.open_ledger(tmp_path / "ledger dir")
        assert exc.value.code == "ledger_unavailable"
        with pytest.raises(permissions.UnsafeStorage):
            permissions.check_file(ledger, private=True)
        restore_owner_only(ledger)
        mi.open_ledger(tmp_path / "ledger dir").close()
