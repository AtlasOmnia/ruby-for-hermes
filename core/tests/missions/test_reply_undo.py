"""Reply lane: approved mission undo, owner-only state (POSIX and the Windows ACL contract) and the local CLI.

Falsification cases (review-privacy.md 3, Beta5.md amendment 1): undo needs its own offer, delivery and exact reply;
the act's code cannot approve it; undo after a reversal or outside the window is unavailable; a moved occurrence
refuses undo; the reserved namespace never validates at the legacy protocol version (rollback fence); group-readable,
linked or hard-linked state is tightened or refused; Windows without the portable ACL helper is refused; the CLI
needs a local human challenge, cannot approve, and prints no content.
"""
from __future__ import annotations

import io
import json
import os
import stat
from datetime import timedelta

import pytest

from test_reply_support import CANARIES, CHAT, T0, USER, ReplyWorld

from ruby import mission_bridge as mb, mission_issuer as mi
from ruby.hands import protocol

from test_engine_support import CORE


def _load_cli():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ruby_mission_offer_cli", CORE / "scripts" / "ruby_mission_offer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cli = _load_cli()


@pytest.fixture
def w(tmp_path, monkeypatch):
    return ReplyWorld(tmp_path, monkeypatch, configured=True)


def _executed(w):
    _, view = w.ready_offer()
    assert w.approve(view)["state"] == "published"
    w.run_hands(T0 + timedelta(minutes=3))
    assert len(w.provider.posts()) == 1
    return view, w.request_of(view["offer_id"])


def test_approved_undo_restores_once_and_is_then_unavailable(w):
    view, rid = _executed(w)
    t = T0 + timedelta(minutes=40)                                   # Ruby's message spacing still applies
    undo = mb.propose_undo(w.data, request_id=rid, now=t)
    assert undo["kind"] == "undo" and undo["undo_of"] == rid and undo["tasks"] is None
    assert w.deliver(undo["offer_id"], t)["ok"]
    wrong = w.reply(undo["offer_id"], f"approve {view['confirm_code']}", now=t + timedelta(minutes=1))
    assert wrong["code"] == "reply:code" and len(w.grants()) == 1       # the act's code never approves an undo
    ok = w.approve(undo, now=t + timedelta(minutes=2))
    assert ok["state"] == "published"
    w.run_hands(t + timedelta(minutes=3))
    assert w.provider.tasks["t1"]["due"]["date"] == "2026-12-20" and len(w.provider.posts()) == 2
    w.run_hands(t + timedelta(minutes=4))
    assert len(w.provider.posts()) == 2
    st = {o["kind"]: o for o in mb.status(w.data, now=t + timedelta(minutes=5))["offers"]}
    assert st["act"]["resolution"] == "reversed" and st["act"]["undo_available"] is False
    with pytest.raises(mb.BridgeError) as exc:
        mb.propose_undo(w.data, request_id=rid, now=t + timedelta(minutes=6))
    assert exc.value.code == "undo:unavailable"


def test_undo_is_refused_before_execution_after_the_window_and_after_a_move(w):
    _, view = w.ready_offer()
    assert w.approve(view)["state"] == "published"
    rid = w.request_of(view["offer_id"])
    with pytest.raises(mb.BridgeError) as exc:                         # not executed yet: nothing to undo
        mb.propose_undo(w.data, request_id=rid, now=T0 + timedelta(minutes=3))
    assert exc.value.code == "undo:unavailable"
    w.run_hands(T0 + timedelta(minutes=3))
    with pytest.raises(mb.BridgeError) as exc:
        mb.propose_undo(w.data, request_id=rid, now=T0 + timedelta(hours=25))
    assert exc.value.code == "undo:expired"                           # explicit, and status says the same
    w.mission(revision=2)
    with pytest.raises(mb.BridgeError) as exc:
        mb.propose_undo(w.data, request_id=rid, now=T0 + timedelta(minutes=10))
    assert exc.value.code == "mission:stale_generation"
    with pytest.raises(mb.BridgeError) as exc:
        mb.propose_undo(w.data, request_id="msn_" + "0" * 32, now=T0 + timedelta(minutes=10))
    assert exc.value.code == "undo:unknown"
    assert len(w.provider.posts()) == 1


def test_reserved_requests_never_validate_at_the_legacy_version(w):
    view, rid = _executed(w)
    doc = protocol.build_mission_undo(rid, request_id="msn_" + "1" * 32, binding_id="b" + "2" * 32,
                                      origin_lane="personal", now=T0, ttl_s=600)
    assert doc["v"] == protocol.MISSION_PROTOCOL
    assert protocol.validate_request({**doc, "v": protocol.PROTOCOL}, T0) == (False, "schema:v")
    legacy = protocol.build_request("todoist.reschedule", [{"id": "t1", "seen": "0" * 16, "due_date": "2026-12-16"}],
                                    request_id="r000001-abcdef", why_ref="proposal:1", origin_lane="personal",
                                    level="ask", now=T0, evidence_sources=["todoist"])
    assert legacy["v"] == protocol.PROTOCOL
    assert protocol.validate_request({**legacy, "v": protocol.MISSION_PROTOCOL}, T0) == (False, "schema:v")


def test_state_is_owner_only_and_links_are_refused(w, tmp_path, monkeypatch):
    from test_winjoin_support import WINDOWS, add_foreign_ace, assert_owner_only, restore_owner_only
    w.enroll()
    d = w.data / mb.STATE
    assert_owner_only(d, directory=True)                              # POSIX 0700/0600; Windows owner + DACL
    for name in (mi._LEDGER, mb.CONFIG):
        assert_owner_only(d / name, directory=False)
    if WINDOWS:                              # a foreign ACE is refused (mode bits mean nothing there), never fixed
        for name in (mi._LEDGER, mb.CONFIG):
            add_foreign_ace(d / name)
            if name == mi._LEDGER:
                with pytest.raises(mi.IssuerError):
                    mi.open_ledger(d)
            else:
                assert mb.status(w.data, now=T0)["code"] == "bridge_config_invalid"
            restore_owner_only(d / name)
        add_foreign_ace(d)
        assert mb.invalidate(w.data, now=T0) is False                  # cannot prove anything through it
        restore_owner_only(d)
    else:
        os.chmod(d / mi._LEDGER, 0o644)
        mi.open_ledger(d).close()                                     # tightened back, never left readable
        assert stat.S_IMODE(os.stat(d / mi._LEDGER).st_mode) == 0o600
    os.link(d / mi._LEDGER, tmp_path / "second-name.db")
    with pytest.raises(mi.IssuerError):
        mi.open_ledger(d)
    os.unlink(tmp_path / "second-name.db")
    real = tmp_path / "elsewhere"
    real.mkdir(mode=0o700)
    linked = tmp_path / "linked-state"
    linked.symlink_to(real, target_is_directory=True)
    with pytest.raises(mi.IssuerError):
        mi.open_ledger(linked)
    other = ReplyWorld(tmp_path / "x", monkeypatch)
    (other.data / mb.STATE).symlink_to(real, target_is_directory=True)
    assert mb.invalidate(other.data, now=T0) is False                  # cannot prove anything through a link
    if WINDOWS:                                                        # nor through a junction
        import _winapi
        (other.data / mb.STATE).unlink()
        _winapi.CreateJunction(str(real), str(other.data / mb.STATE))
        assert mb.invalidate(other.data, now=T0) is False
        with pytest.raises(mi.IssuerError):
            mi.open_ledger(other.data / mb.STATE)
        assert list(real.iterdir()) == []


def test_tampered_enrollment_turns_mission_actions_off(w):
    w.enroll()
    cfg = w.data / mb.STATE / mb.CONFIG
    doc = json.loads(cfg.read_text())
    cfg.write_text(json.dumps({**doc, "lanes": ["personal", "business"], "extra": True}))
    st = mb.status(w.data, now=T0)
    assert st["enabled"] is False and st["code"] == "bridge_config_invalid"
    with pytest.raises(mb.BridgeError):
        mb.enroll(w.data, profile="ruby", lanes=["personal"], authorized=[{"chat_id": CHAT, "user_ids": [USER]}],
                  now=T0)                                              # never overwritten


def test_windows_requires_the_portable_acl_helper(tmp_path, monkeypatch):
    from ruby.missions import permissions
    assert mi._permissions() is permissions                            # the shipped helper has the API used
    monkeypatch.setattr(mi, "_WINDOWS", True)
    monkeypatch.setattr(mi, "_permissions", lambda: None)
    with pytest.raises(mi.IssuerError) as exc:
        mi.open_ledger(tmp_path / "state")
    assert exc.value.code == "ledger_acl_unavailable" and not (tmp_path / "state").exists()
    calls = []

    class Helper:
        UnsafeStorage = permissions.UnsafeStorage

        @staticmethod
        def make_private_dir(path):
            calls.append(("make", os.path.basename(path)))
            os.mkdir(path)
            return True

        @staticmethod
        def check_dir(path, *, private=True):
            calls.append(("dir", os.path.basename(path), private))

        @staticmethod
        def check_file(path, *, private=True):
            calls.append(("file", os.path.basename(path), private))
            return True

    monkeypatch.setattr(mi, "_permissions", lambda: Helper)
    mi.open_ledger(tmp_path / "state").close()
    assert ("make", "state") in calls and ("dir", "state", True) in calls and ("file", mi._LEDGER, True) in calls

    class Refusing(Helper):
        @staticmethod
        def check_file(path, *, private=True):
            raise permissions.UnsafeStorage("unsafe_acl")

    monkeypatch.setattr(mi, "_permissions", lambda: Refusing)
    with pytest.raises(mi.IssuerError) as exc:
        mi.open_ledger(tmp_path / "state")
    assert exc.value.code == "ledger_unavailable"

    class Gone(Helper):
        @staticmethod
        def check_file(path, *, private=True):
            return False                                                # vanished while checking

    monkeypatch.setattr(mi, "_permissions", lambda: Gone)
    with pytest.raises(mi.IssuerError) as exc:
        mi.open_ledger(tmp_path / "state")
    assert exc.value.code == "ledger_unavailable"


def _cli(argv, **kw):
    out = io.StringIO()
    import contextlib
    with contextlib.redirect_stdout(out):
        code = cli.main(argv, **kw)
    return code, json.loads(out.getvalue()) if out.getvalue() else None


def test_cli_needs_a_local_challenge_and_cannot_approve(w):
    base = ["--data-dir", str(w.data)]
    enroll = base + ["enroll", "--chat-id", CHAT, "--user-id", USER, "--lane", "personal"]
    code, out = _cli(enroll, challenge=lambda action: False, now=T0)
    assert (code, out["code"]) == (1, "local_challenge_failed") and not (w.data / mb.STATE).exists()
    assert _cli(["--data-dir", "relative/path", "status"], now=T0)[0] == 2
    code, out = _cli(enroll, challenge=lambda action: True, now=T0)
    assert code == 0 and out["ok"]
    mid = w.mission()
    plan = json.dumps({"action_type": "todoist.reschedule", "tasks": w.plan(), "evidence_sources": ["todoist"]})
    code, out = _cli(base + ["propose", "--mission", mid], challenge=lambda action: True, now=T0,
                     stdin=io.StringIO(plan))
    assert code == 0 and out["offer"]["state"] == "offered"
    offer_id = out["offer"]["offer_id"]
    code, out = _cli(base + ["deliver", "--offer", offer_id], transport=w.tg, now=T0)
    assert code == 0 and out["delivery"] == "confirmed"
    code, out = _cli(base + ["status"], now=T0)
    assert code == 0 and out["offers"][0]["state"] == "offered"     # delivered, still waiting for the reply
    blob = json.dumps(out).encode()
    for canary in CANARIES:
        assert canary not in blob
    assert w.grants() == [] and w.incoming() == []                   # the CLI has no approval path at all
    assert _cli(base + ["approve", "--offer", offer_id], now=T0)[0] == 2
