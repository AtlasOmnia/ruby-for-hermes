"""lifecyclejoin: the production mission action journey through the INSTALLED, isolated Hands package.

delivery -> authenticated reply -> mutation -> sanitized receipt -> separately approved undo, with every hop on its
real path: Ruby's sender (injected Telegram transport, no socket), Ruby's inbound reply entry
``feedback.record_text_feedback`` (the gateway plugin's call), the trusted issuer and bridge, the tick's
``mission_sync`` and the ``handsctl``-installed executor in its own ``python -I`` process from
``profiles/ruby-hands/scripts`` only. Hands starts OFF (install default) and is opted in with the bounded
``handsctl missions enable``. No channel beyond the qualified Telegram path is enabled. Synthetic data only.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_joinlife_support import HAS_HERMES, InstalledWorld, at
from test_reply_support import CANARIES, CHAT, STRANGER

from ruby import mission_bridge as mb, tick

pytestmark = pytest.mark.skipif(not HAS_HERMES, reason="installed Hermes not present")


@pytest.fixture
def w(tmp_path, monkeypatch):
    world = InstalledWorld(tmp_path, monkeypatch)
    r = world.install_hands()
    assert r.returncode == 0 and "SETUP INCOMPLETE" in r.stdout, r.stdout + r.stderr
    return world


def test_installed_hands_journey_delivery_reply_mutation_receipt_undo(w):
    # default off: an installed Hands with no missions block never creates mission areas, so Ruby cannot offer
    st = json.loads(w.hands_cli("missions", "status", "--json").stdout)
    assert st["enabled"] is False and st["areas"] is False and st["grant_source"] is True
    w.run_hands(at(-20))
    assert not (w.root / "missions").exists()
    w.enroll(at(-19))
    mid = w.mission()
    with pytest.raises(mb.BridgeError) as exc:
        w.propose(mid, now=at(-18))
    assert exc.value.code == "hands_unavailable"

    # bounded explicit opt-in on the Hands side; grant_source and every other key kept byte-for-byte in meaning
    before = json.loads((w.hands / "hands.json").read_text())
    assert w.hands_cli("missions", "enable", "--profile", "ruby", "--lane", "work").returncode == 2
    r = w.hands_cli("missions", "enable", "--profile", "ruby", "--lane", "personal")
    assert r.returncode == 0 and "MISSIONS ENABLE OK" in r.stdout, r.stdout + r.stderr
    after = json.loads((w.hands / "hands.json").read_text())
    assert {k: v for k, v in after.items() if k != "missions"} == before
    assert after["missions"] == {"enabled": True, "profile": "ruby", "environment": "production",
                                 "lanes": ["personal"]}
    assert w.grants() == [] and w.incoming() == []           # opting in mints nothing and queues nothing

    # 1. delivery through Ruby's real sender: one full offer message, no content beyond counts and dates
    view = w.propose(mid, now=at(0))
    out = w.deliver(view["offer_id"], at(0))
    assert out["ok"] and out["delivery"] == "confirmed", out
    assert len(w.tg.calls) == 1 and view["confirm_code"] in w.tg.texts()[0]

    # an unqualified surface approves nothing: another chat, a stranger, a dashboard/model "confirmation"
    assert w.inbound(view["offer_id"], f"approve {view['confirm_code']}", now=at(1), chat="999") is None
    assert w.inbound(view["offer_id"], f"approve {view['confirm_code']}", now=at(1), sender=STRANGER,
                     chat_type="group") is None
    assert w.reply(view["offer_id"], f"approve {view['confirm_code']}", now=at(1), sender=STRANGER) is None
    assert w.grants() == [] and w.incoming() == []

    # 2. the authenticated reply through Ruby's own inbound entry
    res = w.inbound(view["offer_id"], f"approve {view['confirm_code']}", now=at(2))
    assert res["target"] == "mission" and res["state"] == "published", res
    rid = w.request_of(view["offer_id"])
    assert w.incoming() == [f"{rid}.json"] and len(w.grants()) == 1

    # 3. the mutation, once, by the installed Hands package alone
    counts = w.run_hands(at(3))
    assert counts.get("executed") == 1, counts
    todo = w.todo()
    assert [c for c in todo["calls"] if c[0] == "POST"] == [["POST", "t1"]]
    assert todo["tasks"]["t1"]["due"]["date"] == "2026-12-16"
    assert all("/profiles/ruby-hands/scripts/" in Path(f).as_posix() for f in todo["files"]), todo["files"]
    assert not [m for m in todo["modules"] if m != "ruby" and not m.startswith("ruby.hands")], todo["modules"]
    w.run_hands(at(4))
    assert len(w.posts()) == 1                                  # never twice

    # the tick's trusted sync keeps a current binding and resumes nothing twice
    s = tick.mission_sync(w.data, at(5))
    assert s["state"] == "synced" and s["revoked"] == 0 and s["published"] == 0, s

    # 4. sanitized receipt, readable without credentials
    status = mb.status(w.data, now=at(6))
    act = next(o for o in status["offers"] if o["kind"] == "act")
    assert act["resolution"] == "complete" and act["undo_available"] is True and act["request_id"] == rid
    receipt = json.loads((w.root / "missions" / "receipts" / f"{rid}.json").read_bytes())
    assert receipt["resolution"] == "complete" and "undo_token" not in json.dumps(receipt)
    hs = json.loads(w.hands_cli("missions", "status", "--json").stdout)
    assert hs["enabled"] and hs["bindings_consumed"] == 1 and hs["receipts"] == {"complete": 1}

    # 5. undo: its own offer, delivery and exact reply; the act's code does not approve it
    t = at(40)                                                  # Ruby's message spacing applies
    undo = mb.propose_undo(w.data, request_id=rid, now=t)
    assert w.deliver(undo["offer_id"], t)["ok"]
    wrong = w.inbound(undo["offer_id"], f"approve {view['confirm_code']}", now=at(41))
    assert wrong["state"] == "refused" and len(w.grants()) == 1
    ok = w.inbound(undo["offer_id"], f"approve {undo['confirm_code']}", now=at(42))
    assert ok["state"] == "published", ok
    w.run_hands(at(43))
    todo = w.todo()
    assert todo["tasks"]["t1"]["due"]["date"] == "2026-12-20" and len(w.posts()) == 2
    w.run_hands(at(44))
    assert len(w.posts()) == 2
    act = next(o for o in mb.status(w.data, now=at(45))["offers"] if o["kind"] == "act")
    assert act["resolution"] == "reversed" and act["undo_available"] is False

    # nothing private anywhere on the path: Telegram texts, Hands' queue, the issuer state
    blob = w.state_bytes() + "\n".join(w.tg.texts()).encode()
    for canary in CANARIES:
        assert canary not in blob
    assert b"undo_token" not in b"".join(p.read_bytes() for p in (w.root / "missions").rglob("*") if p.is_file())


def test_installed_hands_disable_revokes_before_switching_off_and_reenable_revives_nothing(w):
    assert w.hands_cli("missions", "enable", "--profile", "ruby", "--lane", "personal").returncode == 0
    w.enroll(at(-19))
    mid = w.mission()
    view = w.propose(mid, now=at(0))
    assert w.deliver(view["offer_id"], at(0))["ok"]
    assert w.inbound(view["offer_id"], f"approve {view['confirm_code']}", now=at(2))["state"] == "published"
    rid = w.request_of(view["offer_id"])
    # Ruby never revokes here (e.g. rolled back to Beta 4 in place): Hands' own switch-off must be enough
    r = w.hands_cli("missions", "disable", now=at(2.5))
    assert r.returncode == 0 and "1 profile(s) latched" in r.stdout, r.stdout + r.stderr
    assert "missions" not in json.loads((w.hands / "hands.json").read_text())        # absent = off
    r = w.hands_cli("missions", "enable", "--profile", "ruby", "--lane", "personal", now=at(2.6))
    assert r.returncode == 0
    w.run_hands(at(3))
    assert w.posts() == [] and [c for c in w.todo()["calls"] if c[0] == "GET"] == []
    assert w.response(rid)["status"] == "refused" and w.response(rid)["code"] == "mission:revoked"
    hs = json.loads(w.hands_cli("missions", "status", "--json").stdout)
    assert hs["latched_revocations"] >= 1 and hs["receipts"] == {"no_effect": 1}
