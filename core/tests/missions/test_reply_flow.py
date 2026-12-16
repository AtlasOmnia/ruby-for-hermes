"""Reply lane: the full approved path and its authentication falsifiers, through the real sender, issuer and executor.

Falsification cases (review-privacy.md 1-3, Beta5.md amendment 1): generic assent, wrong or reused code, a stranger,
a reply to another message, a replayed reply, HOLD and STOP at reply time, model / dashboard style confirmation (no
authenticated source), not enrolled (nothing created), missing prerequisites (offers refused). Every case asserts the
grant / queue / provider counts.
"""
from __future__ import annotations

import inspect
from datetime import timedelta

import pytest

from test_reply_support import CANARIES, CHAT, PROFILE, STRANGER, T0, USER, ReplyWorld

from ruby import feedback, mission_bridge as mb, mission_issuer as mi, paths
from ruby.hands import protocol


@pytest.fixture
def w(tmp_path, monkeypatch):
    return ReplyWorld(tmp_path, monkeypatch, configured=True)


def test_not_enrolled_creates_nothing_and_stays_off(w):
    mid = w.mission()
    assert mb.invalidate(w.data, now=T0) is True
    assert mb.status(w.data, now=T0)["enabled"] is False
    assert mb.status(w.data, now=T0)["code"] == "not_enrolled"
    assert mb.sync(w.data, now=T0) == {"ok": True, "state": "absent"}
    with pytest.raises(mb.BridgeError) as exc:
        w.propose(mid)
    assert exc.value.code == "not_enrolled"
    assert not (w.data / mb.STATE).exists()                  # no state creation if not set up


def test_approved_offer_runs_once_with_a_sanitized_receipt(w):
    mid, view = w.ready_offer()
    assert view["state"] == "offered" and view["kind"] == "act" and view["profile"] == PROFILE
    sent = w.tg.texts()
    assert len(sent) == 1 and f"approve {view['confirm_code']}" in sent[0]
    for canary in CANARIES:                                  # title, goals, occurrence id and task text never sent
        assert canary.decode() not in sent[0]
    out = w.approve(view)
    assert out["state"] == "published" and out["confirm"] == mb.APPROVED
    rid = w.request_of(view["offer_id"])
    assert w.incoming() == [f"{rid}.json"] and len(w.grants()) == 1
    import json
    doc = json.loads((w.root / "incoming" / f"{rid}.json").read_text())
    assert doc["v"] == protocol.MISSION_PROTOCOL != protocol.PROTOCOL       # a rolled-back executor rejects it
    w.run_hands(T0 + timedelta(minutes=3))
    assert len(w.provider.posts()) == 1 and w.provider.tasks["t1"]["due"]["date"] == "2026-12-16"
    w.run_hands(T0 + timedelta(minutes=4))
    assert len(w.provider.posts()) == 1                      # never twice
    st = mb.status(w.data, now=T0 + timedelta(minutes=5))
    (o,) = st["offers"]
    assert (o["state"], o["resolution"], o["undo_available"], o["mission_id"]) == ("published", "complete", True, mid)
    blob = w.state_bytes()
    for canary in CANARIES:
        assert canary not in blob
    assert w.hands_row(rid)["undo_token"] is None and b"undo_token\":\"" not in blob


@pytest.mark.parametrize("text", ["go", "yes", "do it", "approve", "👍", "ok"])
def test_generic_assent_never_approves_and_spends_the_reply(w, text):
    _, view = w.ready_offer()
    out = w.reply(view["offer_id"], text, msg="950")
    assert out["state"] == "refused" and out["code"] == "reply:decision" and out["confirm"] == mb.NOT_APPROVED
    assert w.grants() == [] and w.incoming() == []
    again = w.reply(view["offer_id"], f"approve {view['confirm_code']}", msg="950")   # same message: spent
    assert again["code"] == "reply:replay" and w.grants() == []
    ok = w.approve(view)                                     # a fresh, exact reply still works once
    assert ok["state"] == "published" and len(w.grants()) == 1


def test_wrong_code_stranger_and_unrelated_messages_authorize_nothing(w):
    _, view = w.ready_offer()
    bad = "approve " + ("000000" if view["confirm_code"] != "000000" else "111111")
    assert w.reply(view["offer_id"], bad)["code"] == "reply:code"
    assert w.reply(view["offer_id"], f"approve {view['confirm_code']}", sender=STRANGER) is None
    assert w.reply(view["offer_id"], f"approve {view['confirm_code']}", to="123456") is None
    assert w.reply(view["offer_id"], "too much") is None     # not a consent reply: legacy handling continues
    # no authenticated source at all (a model / dashboard "confirmation" has none)
    assert mb.on_reply(w.conn, chat_id=CHAT, reply_to_message_id=w.message_of(view["offer_id"]),
                       text=f"approve {view['confirm_code']}", now=T0, source=None) is None
    assert w.grants() == [] and w.incoming() == []
    assert mi.offer_view(mi.open_ledger(w.data / mb.STATE), view["offer_id"])["state"] == "offered"


def test_hold_and_stop_at_reply_time_refuse_without_spending(w):
    _, view = w.ready_offer()
    paths.hold_path(w.data).write_text("{}")
    out = w.reply(view["offer_id"], f"approve {view['confirm_code']}", msg="960")
    assert (out["state"], out["code"], out["confirm"]) == ("refused", "held", mb.HELD)
    paths.hold_path(w.data).unlink()
    from ruby import phone
    phone.write_stop(w.data, command="stop", now=T0 + timedelta(minutes=1),
                     source={"chat_id": CHAT, "message_id": "959", "user_id": USER})
    assert phone.last_stop(w.data) is not None
    out = w.reply(view["offer_id"], f"approve {view['confirm_code']}", msg="961")
    assert out["code"] == "stopped" and w.grants() == [] and w.incoming() == []


def test_missing_prerequisites_keep_mission_actions_off(tmp_path, monkeypatch):
    w = ReplyWorld(tmp_path / "a", monkeypatch, production=False)
    w.enroll()
    mid = w.mission()
    with pytest.raises(mb.BridgeError) as exc:
        w.propose(mid)
    assert exc.value.code.startswith("workspace:")
    v = ReplyWorld(tmp_path / "b", monkeypatch, missions=False)
    v.enroll()
    mid = v.mission()
    with pytest.raises(mb.BridgeError) as exc:
        v.propose(mid)
    assert exc.value.code == "hands_unavailable"            # Hands has no mission area: never enabled there


def test_feedback_reply_path_routes_to_the_bridge_when_wired(w):
    """Runs only once the parent applies evidence/reply/feedback-wiring.patch (feedback.py is outside this lane)."""
    if "mission_bridge" not in inspect.getsource(feedback._record_text_feedback):
        pytest.skip("feedback.py wiring not applied in this tree (parent-owned)")
    _, view = w.ready_offer()
    out = feedback.record_text_feedback(w.conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private", from_bot=False,
                                        reply_to_message_id=w.message_of(view["offer_id"]),
                                        text=f"approve {view['confirm_code']}", now=T0 + timedelta(minutes=2),
                                        sender_id=USER, allowed_users={USER}, message_id="970")
    assert out["target"] == "mission" and out["state"] == "published" and out["confirm"] == mb.APPROVED
    go = feedback.record_text_feedback(w.conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private", from_bot=False,
                                       reply_to_message_id=w.message_of(view["offer_id"]), text="go",
                                       now=T0 + timedelta(minutes=3), sender_id=USER, allowed_users={USER},
                                       message_id="971")
    assert go["target"] == "mission" and go["state"] == "refused" and len(w.grants()) == 1
