"""authfix H1 (audit-authority): mission approval is limited to the qualified, authenticated Telegram reply path.

iMessage mission approval was enabled but never qualified (late delivery confirmation strands every reply). It is
now refused everywhere a mission approval could be formed: enrollment, a prior iMessage enrollment on disk, the
issuer's reply channel set, the bridge's delivery binding and, deny-only, Hands' binding admission (an
iMessage-sourced binding published by the earlier code never runs). Legacy, non-mission grants are untouched.
Offline, synthetic, disposable roots only.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from test_authority_world import CHAT, NOW, PROFILE, USER, World
from test_reply_support import T0, ReplyWorld

from ruby import mission_bridge as mb, mission_issuer as mi
from ruby.hands import mission_guard, protocol, queue

IMSG_CHAT, IMSG_USER = "imsg:" + "a" * 32, "imsg:" + "b" * 32


def test_only_telegram_is_a_qualified_reply_channel():
    assert mi.REPLY_CHANNELS == ("telegram",)


def test_enrollment_refuses_imessage_pointers(tmp_path, monkeypatch):
    w = ReplyWorld(tmp_path, monkeypatch)
    for authorized in ([{"chat_id": IMSG_CHAT, "user_ids": [IMSG_USER]}],
                       [{"chat_id": CHAT, "user_ids": [USER]}, {"chat_id": IMSG_CHAT, "user_ids": [IMSG_USER]}]):
        with pytest.raises(mb.BridgeError) as exc:
            mb.enroll(w.data, profile="ruby", lanes=["personal"], authorized=authorized, now=T0)
        assert exc.value.code == "channel_unqualified"
    assert not (w.data / mb.STATE / mb.CONFIG).exists()


def _prior_imessage_enrollment(w):
    """bridge.json exactly as the earlier (unqualified) code accepted it: an iMessage pointer pair."""
    if not (w.data / mb.STATE / mb.CONFIG).exists():
        w.enroll()
    cfg = w.data / mb.STATE / mb.CONFIG
    doc = json.loads(cfg.read_text())
    doc["authorized"] = [{"chat_id": IMSG_CHAT, "user_ids": [IMSG_USER]}]
    cfg.write_text(json.dumps(doc))
    cfg.chmod(0o600)


def test_prior_imessage_enrollment_fails_closed_everywhere(tmp_path, monkeypatch):
    w = ReplyWorld(tmp_path, monkeypatch)
    w.enroll()
    mid = w.mission()
    view = w.propose(mid)                                              # an offer made while enrolled for Telegram
    _prior_imessage_enrollment(w)
    assert mb.readiness(w.data) == (None, "channel_unqualified")
    st = mb.status(w.data, now=T0)
    assert st["enabled"] is False and st["code"] == "channel_unqualified"
    with pytest.raises(mb.BridgeError) as exc:
        w.propose(mid, now=T0 + timedelta(minutes=1))
    assert exc.value.code == "channel_unqualified"
    assert w.deliver(view["offer_id"])["code"] == "channel_unqualified"
    out = mb.sync(w.data, now=T0 + timedelta(minutes=2))               # open offers of that enrollment are retired
    assert out["revoked"] == 1
    assert mb.status(w.data, now=T0 + timedelta(minutes=3))["offers"][0]["state"] == "revoked"
    assert w.grants() == [] and w.incoming() == []
    assert mb.invalidate(w.data, now=T0 + timedelta(minutes=4)) is True


def test_issuer_refuses_an_imessage_reply_even_when_authorized(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.provider.add("t1")
    view = mi.register_offer(w.ledger, w.act_offer(["t1"]), now=NOW)
    mi.record_delivery(w.ledger, view["offer_id"], chat_id=IMSG_CHAT, message_id="imsg:" + "c" * 32, now=NOW)
    reply = mi.AuthenticatedReply(channel="imessage", chat_id=IMSG_CHAT, message_id="imsg:" + "d" * 32,
                                  user_id=IMSG_USER, in_reply_to="imsg:" + "c" * 32, decision="approve",
                                  confirm_code=view["confirm_code"])
    with pytest.raises(mi.IssuerError) as exc:
        mi.accept_reply(w.ledger, reply, authorized={"chat_id": IMSG_CHAT, "user_ids": [IMSG_USER]}, now=NOW)
    assert exc.value.code == "reply:channel"
    disguised = mi.AuthenticatedReply(**{**reply.__dict__, "channel": "telegram"})
    with pytest.raises(mi.IssuerError) as exc:                         # an imsg pointer never passes as Telegram
        mi.accept_reply(w.ledger, disguised, authorized={"chat_id": IMSG_CHAT, "user_ids": [IMSG_USER]}, now=NOW)
    assert exc.value.code == "reply:channel"
    assert w.files("grants") == [] and w.files("incoming") == []


def test_hands_never_runs_an_imessage_sourced_binding_published_earlier(tmp_path, monkeypatch):
    """A binding the earlier code could publish (reply over iMessage, Hands grant_source naming that chat) is
    refused by Hands itself, before any provider access; a legacy grant from the same source still works."""
    w = World(tmp_path, monkeypatch)
    cfg = json.loads((w.data / "hands.json").read_text())
    cfg["grant_source"] = [{"chat_id": CHAT, "user_ids": [USER]}, {"chat_id": IMSG_CHAT, "user_ids": [IMSG_USER]}]
    (w.data / "hands.json").write_text(json.dumps(cfg))
    w.provider.add("t1")
    w.provider.add("t2")
    monkeypatch.setattr(mi, "REPLY_CHANNELS", ("telegram", "imessage"))     # the earlier, unqualified issuer
    monkeypatch.setattr(mi, "_reply_source", lambda r: {"chat_id": r.chat_id, "message_id": r.message_id,
                                                        "user_id": r.user_id})
    view = mi.register_offer(w.ledger, w.act_offer(["t1"]), now=NOW)
    mi.record_delivery(w.ledger, view["offer_id"], chat_id=IMSG_CHAT, message_id="imsg:" + "c" * 32, now=NOW)
    reply = mi.AuthenticatedReply(channel="imessage", chat_id=IMSG_CHAT, message_id="imsg:" + "d" * 32,
                                  user_id=IMSG_USER, in_reply_to="imsg:" + "c" * 32, decision="approve",
                                  confirm_code=view["confirm_code"])
    acc = mi.accept_reply(w.ledger, reply, authorized={"chat_id": IMSG_CHAT, "user_ids": [IMSG_USER]}, now=NOW)
    mi.publish(w.ledger, w.root, view["offer_id"], now=NOW)
    # legacy (non-mission) path: an exact grant from the iMessage source, unchanged behaviour
    from ruby.hands import authority
    legacy = protocol.build_request("todoist.reschedule",
                                    [{"id": "t2", "seen": protocol.fingerprint(w.provider.tasks["t2"]),
                                      "due_date": "2026-02-05"}],
                                    request_id="r000001-abcdef", why_ref="proposal:1", origin_lane="personal",
                                    level="ask", now=NOW, evidence_sources=["todoist"])
    authority.write_grant(w.root, authority.build_grant(
        request_id=legacy["request_id"], action_type=legacy["action_type"], params=legacy["params"],
        source={"chat_id": IMSG_CHAT, "message_id": "imsg:" + "e" * 32, "user_id": IMSG_USER}, now=NOW,
        expires_at=NOW + timedelta(hours=1)))
    queue.enqueue(w.root, legacy)
    w.run()
    resp = w.response(acc["request_id"])
    assert resp["status"] == "refused" and resp["code"] == "mission:channel"
    assert [c for c in w.provider.calls if c[1] == "t1"] == []             # nothing read, nothing written
    assert w.response(legacy["request_id"])["status"] == "executed"       # legacy grants are not affected
    assert w.receipt(acc["request_id"])["resolution"] == "no_effect"
    b = mission_guard.load_binding(w.root, acc["request_id"])
    assert mission_guard.check_binding(b, json.loads(w.ledger.execute(
        "SELECT request_doc FROM acceptances").fetchone()[0]), NOW, config={"profile": PROFILE,
        "environment": "production", "lanes": ["personal"]}, stop=None) == "mission:channel"
