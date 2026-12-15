"""Mission Off and unconfirmed revocation must close every route to Hands."""
import sqlite3
from datetime import timedelta

import pytest
from ruby import mission_bridge as bridge, mission_issuer as issuer, tick
from ruby.missions import configuration as cfg
from test_reply_support import T0, ReplyWorld


def busy(*args, **kwargs):
    raise sqlite3.OperationalError("database is locked")


@pytest.mark.parametrize("when", ["before_offer", "before_delivery", "before_reply", "before_restart", "after_reply"])
def test_off_with_unrecorded_revocation(tmp_path, monkeypatch, when):
    w = ReplyWorld(tmp_path, monkeypatch, configured=True)
    w.enroll()
    mid = w.mission()
    if when != "before_offer":
        view = w.propose(mid)
        if when != "before_delivery":
            assert w.deliver(view["offer_id"])["ok"]
    if when == "before_restart":
        def down(*args, **kwargs):
            raise issuer.IssuerError("hands_unavailable")
        with monkeypatch.context() as m:
            m.setattr(issuer, "publish", down)
            assert w.approve(view)["state"] == "accepted"
    def disable():
        with monkeypatch.context() as m:
            m.setattr(issuer, "revoke", busy)
            doc = cfg.load(w.data)
            assert doc is not None
            off = cfg.set_enabled(w.data, enabled=False, modes=None, revision=doc["revision"],
                                  now=T0 + timedelta(minutes=3))
            assert not off["enabled"] and cfg.fence_present(w.data)
    if when == "after_reply":
        real = issuer.accept_reply
        def interrupt(*args, **kwargs):
            result = real(*args, **kwargs)
            disable()
            return result
        monkeypatch.setattr(issuer, "accept_reply", interrupt)
        assert w.approve(view)["state"] != "published"
    else:
        disable()
    now = T0 + timedelta(minutes=4)
    if when == "before_offer":
        with pytest.raises(bridge.BridgeError, match="mission:disabled"):
            w.propose(mid, now=now)
    elif when == "before_delivery":
        assert not w.deliver(view["offer_id"], now=now)["ok"]
    elif when == "before_reply":
        assert w.reply(view["offer_id"], "approve " + view["confirm_code"], now=now)["state"] == "refused"
    for _ in range(2):
        assert tick.mission_sync(w.data, now).get("published", 0) == 0
        assert bridge.sync(w.data, now=now)["published"] == 0
        w.run_hands(now)
        assert not w.grants() and not w.incoming() and not w.provider.calls
    assert not bridge.status(w.data, now=now)["enabled"]


def test_missing_configuration_cannot_offer(tmp_path, monkeypatch):
    w = ReplyWorld(tmp_path, monkeypatch, configured=False)
    w.enroll()
    with pytest.raises(bridge.BridgeError, match="mission:not_set_up"):
        w.propose(w.mission())
    assert not bridge.status(w.data, now=T0)["enabled"]
    assert not w.grants() and not w.incoming()


def test_pending_fence_with_enabled_settings_blocks_authority(tmp_path, monkeypatch):
    w = ReplyWorld(tmp_path, monkeypatch, configured=True)
    mid, view = w.ready_offer()
    doc = cfg.load(w.data)
    assert doc is not None
    modes = {k: v["mode"] for k, v in doc["capabilities"].items()}
    modes["local_drafts"] = "off"
    with monkeypatch.context() as m:
        m.setattr(issuer, "revoke", busy)
        saved = cfg.set_enabled(w.data, enabled=True, modes=modes, revision=doc["revision"], now=T0)
    assert saved["enabled"] and cfg.fence_present(w.data)
    assert bridge.status(w.data, now=T0)["code"] == "mission:revocations_pending"
    with pytest.raises(bridge.BridgeError, match="mission:revocations_pending"):
        w.propose(mid)
    assert w.approve(view)["state"] == "refused"
    assert not w.incoming() and not w.grants()


def test_new_offer_rejects_previous_policy_before_next_fire(tmp_path, monkeypatch):
    w = ReplyWorld(tmp_path, monkeypatch, configured=True)
    w.enroll()
    mid = w.mission()
    doc = cfg.load(w.data)
    assert doc is not None
    modes = {k: v["mode"] for k, v in doc["capabilities"].items()}
    modes["local_drafts"] = "off"
    changed = cfg.set_enabled(w.data, enabled=True, modes=modes, revision=doc["revision"], now=T0)
    assert changed["policy_revision"] > doc["policy_revision"]
    with pytest.raises(bridge.BridgeError, match="mission:stale_policy"):
        w.propose(mid)
    assert not w.incoming() and not w.grants()


@pytest.mark.parametrize("reason", ["hold", "busy"])
def test_final_gate_refusal_never_resumes(tmp_path, monkeypatch, reason):
    from ruby import paths
    w = ReplyWorld(tmp_path, monkeypatch, configured=True)
    _, view = w.ready_offer()
    hold = paths.hold_path(w.data)
    real = issuer.accept_reply
    with monkeypatch.context() as m:
        def deny_lock(*args, **kwargs):
            raise cfg.ConfigError("busy")

        def interrupt(*args, **kwargs):
            result = real(*args, **kwargs)
            if reason == "hold":
                hold.touch()
            else:
                m.setattr(cfg, "locked", deny_lock)
            return result

        m.setattr(issuer, "accept_reply", interrupt)
        result = w.approve(view)
    if reason == "hold":
        hold.unlink()
    now = T0 + timedelta(minutes=4)
    for _ in range(2):
        bridge.sync(w.data, now=now)
        w.run_hands(now)
        assert not w.provider.calls and not w.incoming() and not w.grants()
    assert result["state"] == "revoked" and result["confirm"] == bridge.STALE


def test_cannot_confirm_withdrawal_never_claims_refusal(tmp_path, monkeypatch):
    w = ReplyWorld(tmp_path, monkeypatch, configured=True)
    _, view = w.ready_offer()

    def deny_lock(*args, **kwargs):
        raise cfg.ConfigError("busy")

    with monkeypatch.context() as m:
        m.setattr(cfg, "locked", deny_lock)
        m.setattr(issuer, "revoke", busy)
        result = w.approve(view)
    assert result["state"] == "accepted" and "may still run" in result["confirm"]
    assert not w.provider.calls and not w.incoming()
    now = T0 + timedelta(minutes=4)
    for _ in range(2):
        bridge.sync(w.data, now=now)
        w.run_hands(now)
    assert len([call for call in w.provider.calls if call[0] == "POST"]) == 1
