"""W5 gateway5: the W4 private channel (``ruby.channel_adapter`` / ``ruby.channel_feedback``) wired through the real
gated sender (``sender.deliver_offer`` / ``sender.send_text``) and the real feedback entry
(``feedback.record_channel_reply``) via the optional keyword-only ``channel_binding``.

Synthetic and offline. The host capability is initialized from the installed Hermes classes: a real
``GatewayConfig`` (synthetic, non-credential platform tokens) answers ``get_connected_platforms`` for both setup
discovery and the dispatch-time recheck, ``send`` is an in-memory sync bridge returning real ``SendResult`` objects,
inbound events are real ``MessageEvent`` / ``SessionSource`` objects, and the post-admission payload is exactly what
``gateway/run_inbound_consumer.run_post_admission_hook`` passes (``platform``, ``source.to_dict()``, ``message_id``,
``text``). Discord and Matrix are the two non-Telegram channels; no Telegram credentials exist in these workspaces.
"""
from __future__ import annotations

import os
import stat
import sys
from datetime import timedelta
from types import SimpleNamespace

import pytest

from conftest import et
from ruby import caps, paths, sender, store
from ruby import channel_adapter as ca
from ruby import channel_feedback as cf
from ruby import feedback
from ruby.provider_choices import Adapter, discover
from ruby.validate import Verdict

T0 = et(2026, 12, 15, 10, 0)
T1 = T0 + timedelta(minutes=5)
OK = lambda text: Verdict(True)  # noqa: E731
PROFILE = "ruby"
PLATFORMS = {
    # platform: (bot account alias, owner user id, private destination chat id, scope)
    "discord": ("ruby-bot-1", "111222333444555666", "900800700600500400", None),
    "matrix": ("@ruby:home.example", "@owner:home.example", "!dmroom:home.example", "home.example"),
}


def _hermes():
    root = os.environ.get("HERMES_AGENT_DIR")
    if not root or not os.path.isdir(root):
        return None
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        from gateway.config import GatewayConfig, Platform, PlatformConfig
        from gateway.platforms.base import SendResult
        from gateway.platforms.event import MessageEvent
        from gateway.session import SessionSource
    except Exception:  # noqa: BLE001
        return None
    return SimpleNamespace(GatewayConfig=GatewayConfig, Platform=Platform, PlatformConfig=PlatformConfig,
                           SendResult=SendResult, MessageEvent=MessageEvent, SessionSource=SessionSource)


H = _hermes()
pytestmark = pytest.mark.skipif(H is None, reason="HERMES_AGENT_DIR gateway source not importable")


class Host:
    """Initialized host side: a real GatewayConfig, a sync send bridge and a DM membership read (all in memory)."""

    def __init__(self, tmp, platforms=("discord", "matrix"), profile=PROFILE, accounts=None):
        self.cfg = H.GatewayConfig(platforms={H.Platform(p): H.PlatformConfig(enabled=True, token="synthetic-not-a-key")
                                              for p in platforms}, sessions_dir=tmp / "sessions")
        self.profile = profile
        self.accounts = dict(accounts or {p: v[0] for p, v in PLATFORMS.items()})
        self.members = {(p, v[2]): {v[1]} for p, v in PLATFORMS.items()}
        self.calls, self.member_reads, self.results = [], [], {}
        self.next_id = 1300000000000000000

    def send(self, platform, chat_id, content, metadata):
        self.calls.append((platform, chat_id, content, dict(metadata or {})))
        r = self.results.get(platform)
        if isinstance(r, BaseException):
            raise r
        if r is not None:
            return r
        self.next_id += 1
        return H.SendResult(success=True, message_id=str(self.next_id))

    def read_members(self, platform, chat_id):
        self.member_reads.append((platform, chat_id))
        return self.members.get((platform, chat_id))

    def disconnect(self, platform):
        self.cfg.platforms[H.Platform(platform)].enabled = False

    def capability(self, with_members=True):
        return ca.HostGateway(profile=self.profile, accounts=self.accounts, connected=self.cfg.get_connected_platforms,
                              send=self.send, members=self.read_members if with_members else None)


def catalog(features=frozenset({"notify", "feedback"})):
    return [Adapter("messages", f"private-{p}", p, features) for p in PLATFORMS]


def inventory(host, features=frozenset({"notify", "feedback"})):
    return discover(registry=None, gateway=host.cfg, model_routes={}, adapters=catalog(features))


def binding(platform, **kw):
    account, owner, dest, scope = PLATFORMS[platform]
    base = dict(key=f"private-{platform}", platform=platform, profile=PROFILE, account=account, owner_id=owner,
                destination=dest, scope=scope)
    base.update(kw)
    return ca.Binding(**base)


@pytest.fixture
def world(data_dir, tmp_path):
    paths.set_mode(data_dir, "pilot", by="t", now=T0)
    conn = store.open_store(data_dir)
    tg = []

    def telegram(url, payload, timeout):           # any call here would be a Telegram send: never expected
        tg.append(url)
        raise AssertionError("telegram transport used")
    yield SimpleNamespace(data=data_dir, conn=conn, tmp=tmp_path, telegram=telegram, tg=tg,
                          ledger_path=data_dir / "channels" / "ledger.sqlite3")
    conn.close()


def route(w, host, platform, inv=None, members=True, **kw):
    return ca.ChannelRoute(binding=binding(platform, **kw), gateway=host.capability(members),
                           inventory=inventory(host) if inv is None else inv, ledger_path=w.ledger_path)


def offer(w, text="Your library card renewal is due today.", lane="personal", now=T0):
    return store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane=lane, item_ref="tasks:1", text=text,
                              now=now, band="weekday", expires_at=now + timedelta(hours=3))


def send(w, oid, r, now=T0, **kw):
    kw.setdefault("work_taint", False)
    return sender.deliver_offer(w.conn, oid, data=w.data, now=now, transport=w.telegram, revalidate=OK,
                                channel_binding=r, **kw)


def delivery(w, oid):
    return dict(w.conn.execute("SELECT status, transport, chat_id, message_ref, error FROM deliveries "
                               "WHERE offer_id = ?", (oid,)).fetchone())


def labels(w, oid):
    return [tuple(r) for r in w.conn.execute("SELECT label, reaction, source FROM feedback WHERE offer_id = ?", (oid,))]


def budget_rows(w):
    return w.conn.execute("SELECT COUNT(*) FROM send_ledger").fetchone()[0]


def dm_source(platform, **over):
    account, owner, dest, scope = PLATFORMS[platform]
    kw = dict(platform=H.Platform(platform), chat_id=dest, chat_type="dm", user_id=owner, scope_id=scope)
    kw.update(over)
    return H.SessionSource(**kw)


def gateway_inbound(notes, platform, *, reply_to, text, mid, now=T1, admit=True, source=None, admitted_source=None,
                    admitted_text=None):
    """The host's two hooks in order: ``pre_gateway_dispatch`` (before auth) sees the whole event; only an event the
    gateway then admits reaches ``post_gateway_admission`` with ``(platform, source.to_dict(), message_id, text)``."""
    src = source or dm_source(platform)
    ev = H.MessageEvent(text=text, source=src, message_id=mid, reply_to_message_id=reply_to)
    assert notes.note(ev, now=now) is None                    # observer only: nothing to dispatch
    if not admit:
        return None
    payload = (admitted_source or src).to_dict()
    return notes.admit(platform=src.platform.value, source=payload, message_id=mid,
                       text=text if admitted_text is None else admitted_text, now=now)


def reply(w, r, admitted, now=T1):
    return feedback.record_channel_reply(w.conn, channel_binding=r, admitted=admitted, now=now)


# ---------- end to end: real sender gates -> private receipt -> admitted matched reply -> one label ----------

@pytest.mark.parametrize("platform", ["discord", "matrix"])
def test_end_to_end_private_receipt_and_matched_reply(world, platform):
    host = Host(world.tmp)
    r = route(world, host, platform)
    oid = offer(world)
    assert send(world, oid, r) == "confirmed"
    assert world.tg == [] and not (paths.profile_home(world.data) / ".env").exists()     # no Telegram at all
    assert len(host.calls) == 1
    plat, chat, content, meta = host.calls[0]
    assert (plat, chat) == (platform, PLATFORMS[platform][2]) and meta == {"ruby_ref": meta["ruby_ref"]}
    assert content == f"[H1] Your library card renewal is due today.\n\n{sender.CHANNEL_ONBOARDING}"
    assert "React" not in content                          # reactions are not forwarded on these platforms
    mid = str(host.next_id)
    d = delivery(world, oid)
    assert (d["status"], d["transport"], d["chat_id"], d["message_ref"]) == ("confirmed", platform,
                                                                             PLATFORMS[platform][2], mid)
    assert meta["ruby_ref"].startswith("delivery:") and store.offer_state(world.conn, oid) == "confirmed"
    assert budget_rows(world) == 1 and host.member_reads == [(platform, PLATFORMS[platform][2])]

    notes = cf.InboundNotes()
    out = reply(world, r, gateway_inbound(notes, platform, reply_to=mid, text="👍", mid="r-1"))
    assert out == {"target": "offer", "offer_id": oid, "label": "useful", "platform": platform, "accepted": True}
    assert labels(world, oid) == [("useful", "👍", "reply")]
    out = reply(world, r, gateway_inbound(notes, platform, reply_to=mid, text="too much", mid="r-2"))
    assert out["label"] == "not_useful" and labels(world, oid) == [("not_useful", "too much", "reply")]
    again = reply(world, r, gateway_inbound(notes, platform, reply_to=mid, text="👍", mid="r-2"))
    assert again == {"target": "channel", "accepted": False, "reason": "replay"}
    assert labels(world, oid) == [("not_useful", "too much", "reply")]


def test_second_offer_has_no_onboarding_and_both_channels_stay_separate(world):
    host = Host(world.tmp)
    rd, rm = route(world, host, "discord"), route(world, host, "matrix")
    od = offer(world)
    assert send(world, od, rd) == "confirmed"
    mid_d = str(host.next_id)
    om = offer(world, text="Pick up the dry cleaning before six.", now=T0 + timedelta(minutes=30))
    assert send(world, om, rm, now=T0 + timedelta(minutes=30)) == "confirmed"
    assert sender.CHANNEL_ONBOARDING not in host.calls[1][2]
    notes = cf.InboundNotes()
    out = reply(world, rm, gateway_inbound(notes, "matrix", reply_to=mid_d, text="👍", mid="x-1"))
    assert out["accepted"] is False and out["reason"] == "no_receipt" and labels(world, od) == []
    out = reply(world, rd, gateway_inbound(notes, "matrix", reply_to=mid_d, text="👍", mid="x-2"))
    assert out["reason"] == "wrong_platform" and labels(world, od) == []


# ---------- Telegram and iMessage stay as they were ----------

def test_no_channel_binding_keeps_the_telegram_path(world):
    from send_helpers import FakeTelegram, write_env
    write_env(world.data.parent)
    t = FakeTelegram()
    oid = offer(world)
    assert sender.deliver_offer(world.conn, oid, data=world.data, now=T0, transport=t, revalidate=OK,
                                work_taint=False) == "confirmed"
    assert len(t.calls) == 1 and t.calls[0]["payload"]["text"].endswith(sender.ONBOARDING)
    assert delivery(world, oid)["transport"] == "telegram"


def test_platform_credentials_without_a_binding_never_reach_telegram(world):
    creds = sender.Credentials(token="", chat_id=PLATFORMS["discord"][2], channel="discord")
    res = sender.send_text(creds, "[H1] hi", world.telegram, now=T0, data=world.data, ref="delivery:1")
    assert (res.confirmed, res.state, res.reason) == (False, "held", "channel:unbound") and world.tg == []
    assert PLATFORMS["discord"][2] not in repr(creds)


def test_explicit_credentials_and_a_channel_binding_conflict(world):
    host = Host(world.tmp)
    oid = offer(world)
    creds = sender.Credentials(token="t", chat_id="1")
    assert send(world, oid, route(world, host, "discord"), creds=creds) == "refused:channel_conflict"
    assert host.calls == [] and world.tg == [] and store.offer_state(world.conn, oid) == "prepared"


def test_unreviewed_channel_binding_is_refused(world):
    oid = offer(world)
    fake = SimpleNamespace(binding=binding("discord"), gateway=None, inventory={}, ledger_path=world.ledger_path)
    assert send(world, oid, fake) == "refused:channel_unreviewed"
    assert store.offer_state(world.conn, oid) == "prepared" and budget_rows(world) == 0
    with pytest.raises(ValueError):
        ca.ChannelRoute(binding=binding("discord"), gateway=SimpleNamespace(), inventory={},
                        ledger_path=world.ledger_path)
    with pytest.raises(ValueError):
        ca.ChannelRoute(binding=binding("discord"), gateway=Host(world.tmp).capability(), inventory={},
                        ledger_path="relative/ledger.sqlite3")


# ---------- work stays denied ----------

@pytest.mark.parametrize("lane,taint", [("work", False), ("personal", True), ("personal", None)])
def test_work_content_is_held_and_its_budget_released(world, lane, taint):
    host = Host(world.tmp)
    oid = offer(world, lane=lane)
    assert send(world, oid, route(world, host, "discord"), work_taint=taint) == "refused:held_work_imessage_only"
    assert host.calls == [] and world.tg == [] and budget_rows(world) == 0
    assert delivery(world, oid)["status"] == "not_sent" and store.offer_state(world.conn, oid) == "expired"


# ---------- owner / destination / account / profile ----------

def test_wrong_account_profile_or_alias_never_sends(world):
    host = Host(world.tmp, accounts={"discord": "another-bot", "matrix": "x"})
    oid = offer(world)
    assert send(world, oid, route(world, host, "discord")) == "refused:channel:wrong_account"
    other = Host(world.tmp, profile="assistant")
    oid = offer(world, text="Second personal reminder.")
    assert send(world, oid, route(world, other, "discord")) == "refused:channel:wrong_profile"
    good = Host(world.tmp)
    oid = offer(world, text="Third personal reminder.")
    assert send(world, oid, route(world, good, "discord", key="private-matrix")) == "refused:channel:channel_unavailable"
    assert host.calls == other.calls == good.calls == [] and budget_rows(world) == 0


def test_receipt_binds_owner_and_destination_on_reply(world):
    host = Host(world.tmp)
    r = route(world, host, "discord")
    oid = offer(world)
    assert send(world, oid, r) == "confirmed"
    mid, notes = str(host.next_id), cf.InboundNotes()
    stranger = dm_source("discord", user_id="999", chat_id="999-dm")
    out = reply(world, r, gateway_inbound(notes, "discord", reply_to=mid, text="👍", mid="s-1", source=stranger))
    assert out["reason"] == "wrong_chat"
    out = reply(world, r, gateway_inbound(notes, "discord", reply_to=mid, text="👍", mid="s-2",
                                          source=dm_source("discord", user_id="999")))
    assert out["reason"] == "wrong_sender"
    out = reply(world, r, gateway_inbound(notes, "discord", reply_to=mid, text="👍", mid="s-3",
                                          source=dm_source("discord", profile="assistant")))
    assert out["reason"] == "wrong_profile"
    assert labels(world, oid) == []


# ---------- service STOP, policy, HOLD, budgets ----------

def test_service_stop_refuses_before_any_send(world):
    from ruby.imsgcore import outbound
    (world.data / "imsg").mkdir()
    (world.data / "imsg" / outbound.SERVICE_STOP).write_text("")
    host = Host(world.tmp)
    oid = offer(world)
    assert send(world, oid, route(world, host, "discord")) == "unconfirmed"
    assert host.calls == [] and host.member_reads == [] and delivery(world, oid)["error"] == "service_stop"
    assert (world.data / "imsg" / outbound.REFUSED_LOG).read_text().count('"service_stop"') == 1


def test_planning_firewall_policy_refuses_before_the_claim(world):
    import json
    from ruby.collectors import config as ccfg
    (world.data / "collectors.json").write_text(json.dumps({
        "schema": ccfg.SCHEMA, "mail": {"mail_home": str(world.tmp / "m"), "accounts_db": str(world.tmp / "a.db")},
        "firewall": {"environment": "demo", "strict": True, "sources": {"mail": "demo"}}}))
    host = Host(world.tmp)
    oid = offer(world)
    assert send(world, oid, route(world, host, "discord")) == "refused:firewall:non_production_environment"
    assert host.calls == [] and budget_rows(world) == 0
    assert world.conn.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0] == 0


def test_hold_and_mode_gates_hold(world, monkeypatch):
    host = Host(world.tmp)
    r = route(world, host, "discord")
    oid = offer(world)
    paths.hold_path(world.data).write_text("")
    assert send(world, oid, r) == "refused:held"
    paths.hold_path(world.data).unlink()
    real = store.claim_send

    def claim_then_hold(*a, **k):                      # HOLD lands between the claim and the dispatch
        out = real(*a, **k)
        paths.hold_path(world.data).write_text("")
        return out
    monkeypatch.setattr(store, "claim_send", claim_then_hold)
    assert send(world, oid, r) == "refused:held_after_claim"
    assert host.calls == []
    monkeypatch.undo()
    paths.hold_path(world.data).unlink(missing_ok=True)
    paths.set_mode(world.data, "shadow", by="t", now=T0)
    assert send(world, offer(world, text="Another personal reminder."), r) == "refused:not_pilot"
    assert host.calls == []


def test_global_budget_holds_on_the_channel(world):
    host = Host(world.tmp)
    for i in range(caps.GLOBAL["per_hour"]):
        assert caps.global_claim(world.conn, T0 - timedelta(minutes=30 - i), surface="interrupt", kind="offer") is None
    oid = offer(world)
    assert send(world, oid, route(world, host, "discord")) == "refused:global_cap"
    assert host.calls == [] and store.offer_state(world.conn, oid) == "expired"


# ---------- private membership ----------

def test_private_membership_is_required_to_send(world):
    host = Host(world.tmp)
    dest = PLATFORMS["matrix"][2]
    host.members[("matrix", dest)] = {PLATFORMS["matrix"][1], "@stranger:home.example"}
    oid = offer(world)
    assert send(world, oid, route(world, host, "matrix")) == "refused:channel:not_private_membership"
    host.members[("matrix", dest)] = None                          # host cannot read the room
    oid = offer(world, text="Second personal reminder.")
    assert send(world, oid, route(world, host, "matrix")) == "refused:channel:membership_unverified"
    oid = offer(world, text="Third personal reminder.")
    assert send(world, oid, route(world, host, "matrix", members=False)) == "refused:channel:membership_unavailable"
    assert host.calls == [] and budget_rows(world) == 0


def test_membership_is_rechecked_on_reply(world):
    host = Host(world.tmp)
    r = route(world, host, "matrix")
    oid = offer(world)
    assert send(world, oid, r) == "confirmed"
    mid = str(host.next_id)
    host.members[("matrix", PLATFORMS["matrix"][2])] |= {"@stranger:home.example"}      # someone joined the room
    out = reply(world, r, gateway_inbound(cf.InboundNotes(), "matrix", reply_to=mid, text="👍", mid="j-1"))
    assert out["reason"] == "not_private_membership" and labels(world, oid) == []


def test_async_or_raising_membership_read_is_unverified(world):
    host = Host(world.tmp)

    async def later(platform, chat_id):
        raise AssertionError("never awaited")

    def boom(platform, chat_id):
        raise RuntimeError("token=abc")
    for fn in (later, boom, lambda p, c: "111222333444555666"):
        h = ca.HostGateway(profile=PROFILE, accounts=host.accounts, connected=host.cfg.get_connected_platforms,
                           send=host.send, members=fn)
        assert ca.private_membership(h, binding("discord")) == "membership_unverified"
    assert host.calls == []


# ---------- receipt recheck ----------

def test_receipt_is_rechecked_against_ruby_store(world):
    host = Host(world.tmp)
    r = route(world, host, "discord")
    oid = offer(world)
    assert send(world, oid, r) == "confirmed"
    mid, notes = str(host.next_id), cf.InboundNotes()
    world.conn.execute("UPDATE deliveries SET message_ref = 'other' WHERE offer_id = ?", (oid,))
    out = reply(world, r, gateway_inbound(notes, "discord", reply_to=mid, text="👍", mid="q-1"))
    assert out["reason"] == "receipt_mismatch" and labels(world, oid) == []
    world.conn.execute("UPDATE deliveries SET message_ref = ?, chat_id = 'elsewhere' WHERE offer_id = ?", (mid, oid))
    out = reply(world, r, gateway_inbound(notes, "discord", reply_to=mid, text="👍", mid="q-2"))
    assert out["reason"] == "receipt_mismatch" and labels(world, oid) == []
    out = reply(world, r, gateway_inbound(notes, "discord", reply_to="never-sent", text="👍", mid="q-3"))
    assert out["reason"] == "no_receipt"
    assert world.ledger_path.exists() and ca.Ledger(world.ledger_path).conn.execute(
        "SELECT COUNT(*) FROM consumed").fetchone()[0] == 0


def test_success_without_message_id_is_unconfirmed_and_unmatchable(world):
    host = Host(world.tmp)
    host.results["discord"] = H.SendResult(success=True, message_id=None)
    r = route(world, host, "discord")
    oid = offer(world)
    assert send(world, oid, r) == "unconfirmed"
    assert delivery(world, oid)["error"] == "no_receipt_id" and len(host.calls) == 1
    out = reply(world, r, gateway_inbound(cf.InboundNotes(), "discord", reply_to=None, text="👍", mid="u-1"))
    assert out["reason"] == "no_receipt" and labels(world, oid) == []


def test_failed_or_async_send_is_unconfirmed_once(world):
    host = Host(world.tmp)
    host.results["matrix"] = H.SendResult(success=False, error="M_FORBIDDEN https://x", error_kind="forbidden")
    oid = offer(world)
    assert send(world, oid, route(world, host, "matrix")) == "unconfirmed"
    assert delivery(world, oid)["error"] == "send_failed:forbidden" and len(host.calls) == 1

    async def pending():
        raise AssertionError("never awaited")
    h2 = Host(world.tmp)
    h2.results["discord"] = pending()
    oid = offer(world, text="Second personal reminder.", now=T0 + timedelta(minutes=30))
    assert send(world, oid, route(world, h2, "discord"), now=T0 + timedelta(minutes=30)) == "unconfirmed"
    assert delivery(world, oid)["error"] == "async_capability"


# ---------- revocation and disconnect ----------

def test_revocation_between_queue_and_dispatch_and_on_reply(world):
    host = Host(world.tmp)
    r = route(world, host, "discord")
    oid = offer(world)
    assert send(world, oid, r) == "confirmed"
    mid = str(host.next_id)
    led = ca.Ledger(world.ledger_path)
    led.revoke(r.binding, now=T0)
    led.close()
    oid2 = offer(world, text="Second personal reminder.", now=T0 + timedelta(minutes=30))
    assert send(world, oid2, r, now=T0 + timedelta(minutes=30)) == "refused:channel:revoked"
    assert len(host.calls) == 1 and budget_rows(world) == 1                  # the refused slot was given back
    out = reply(world, r, gateway_inbound(cf.InboundNotes(), "discord", reply_to=mid, text="👍", mid="v-1"))
    assert out["reason"] == "revoked" and labels(world, oid) == []


def test_disconnect_or_deselect_never_falls_back(world):
    host = Host(world.tmp)
    inv = inventory(host)                                    # chosen while connected
    r = route(world, host, "discord", inv=inv)
    oid = offer(world)
    assert send(world, oid, r) == "confirmed"
    mid = str(host.next_id)
    host.disconnect("discord")                               # gateway disconnect after setup
    oid2 = offer(world, text="Second personal reminder.", now=T0 + timedelta(minutes=30))
    assert send(world, oid2, r, now=T0 + timedelta(minutes=30)) == "refused:channel:channel_unavailable"
    out = reply(world, r, gateway_inbound(cf.InboundNotes(), "discord", reply_to=mid, text="👍", mid="w-1"))
    assert out["reason"] == "channel_unavailable"
    r2 = route(world, host, "discord", inv=inventory(host))  # rediscovered: the choice is gone
    oid3 = offer(world, text="Third personal reminder.", now=T0 + timedelta(minutes=40))
    assert send(world, oid3, r2, now=T0 + timedelta(minutes=40)) == "refused:channel:channel_unavailable"
    assert len(host.calls) == 1 and world.tg == [] and labels(world, oid) == []


def test_notify_only_choice_grants_no_feedback(world):
    host = Host(world.tmp)
    r = route(world, host, "discord", inv=inventory(host, features=frozenset({"notify"})))
    oid = offer(world)
    assert send(world, oid, r) == "confirmed"
    out = reply(world, r, gateway_inbound(cf.InboundNotes(), "discord", reply_to=str(host.next_id), text="👍",
                                          mid="n-1"))
    assert out["reason"] == "feedback_not_selected" and labels(world, oid) == []


# ---------- pre-auth and ambiguous private events ----------

@pytest.fixture
def sent(world):
    host = Host(world.tmp)
    r = route(world, host, "discord")
    oid = offer(world)
    assert send(world, oid, r) == "confirmed"
    return SimpleNamespace(host=host, r=r, oid=oid, mid=str(host.next_id))


def test_pre_auth_events_are_never_accepted(world, sent):
    ev = H.MessageEvent(text="👍", source=dm_source("discord"), message_id="p-1", reply_to_message_id=sent.mid)
    assert reply(world, sent.r, ev) == {"target": "channel", "accepted": False, "reason": "pre_auth"}
    fake = SimpleNamespace(event=ev, platform="discord")
    assert reply(world, sent.r, fake)["reason"] == "pre_auth"
    with pytest.raises(ValueError):
        cf.AdmittedReply(platform="discord", chat_id=PLATFORMS["discord"][2], chat_type="dm",
                         user_id=PLATFORMS["discord"][1], scope=None, profile=None, message_id="p-2",
                         reply_to=sent.mid, text="👍")
    notes = cf.InboundNotes()
    assert gateway_inbound(notes, "discord", reply_to=sent.mid, text="👍", mid="p-3", admit=False) is None
    led = ca.Ledger(world.ledger_path)                       # the pre-auth note wrote nothing durable
    assert led.conn.execute("SELECT COUNT(*) FROM consumed").fetchone()[0] == 0
    led.close()
    assert labels(world, sent.oid) == []
    assert notes.admit(platform="discord", source=dm_source("discord").to_dict(), message_id="p-4", text="👍",
                       now=T1) == "not_noted"


@pytest.mark.parametrize("over", [
    {"thread_id": "t-1"}, {"parent_chat_id": "c-1"}, {"role_authorized": True}, {"shared_session": True},
    {"is_bot": True}, {"user_id": None}, {"chat_id_alt": "g-1"},
])
def test_ambiguous_private_events_are_refused(world, sent, over):
    src = dm_source("discord", **over)
    got = gateway_inbound(cf.InboundNotes(), "discord", reply_to=sent.mid, text="👍", mid="a-1", source=src)
    assert got == "ambiguous"
    # the pre-auth note alone must catch it: is_bot / role_authorized never reach the post-admission payload at all
    clean = gateway_inbound(cf.InboundNotes(), "discord", reply_to=sent.mid, text="👍", mid="a-2", source=src,
                            admitted_source=dm_source("discord"))
    assert clean == "ambiguous"
    assert reply(world, sent.r, got)["reason"] == "pre_auth" and labels(world, sent.oid) == []


def test_relay_or_detached_route_is_ambiguous(world, sent):
    for attr, value in (("delivered_via_upstream_relay", True), ("detached_route", "k"),
                        ("profile_route_rejected", True)):
        src = dm_source("discord")
        setattr(src, attr, value)
        assert gateway_inbound(cf.InboundNotes(), "discord", reply_to=sent.mid, text="👍", mid="d-1",
                               source=src) == "ambiguous"


def test_admission_must_match_the_noted_event(world, sent):
    notes = cf.InboundNotes()
    assert gateway_inbound(notes, "discord", reply_to=sent.mid, text="👍", mid="m-1",
                           admitted_text="approve") == "ambiguous"              # rewritten between the hooks
    assert gateway_inbound(notes, "discord", reply_to=sent.mid, text="👍", mid="m-2",
                           admitted_source=dm_source("discord", chat_id="other")) == "ambiguous"
    ev1 = H.MessageEvent(text="👍", source=dm_source("discord"), message_id="m-3", reply_to_message_id=sent.mid)
    ev2 = H.MessageEvent(text="👎", source=dm_source("discord"), message_id="m-3", reply_to_message_id=sent.mid)
    for text in ("👍", "👎"):                                # two different events claim one id: neither admitted
        notes.note(ev1, now=T1)
        notes.note(ev2, now=T1)
        assert notes.admit(platform="discord", source=dm_source("discord").to_dict(), message_id="m-3", text=text,
                           now=T1) == "ambiguous"
    ev = H.MessageEvent(text="👍", source=dm_source("discord"), message_id="m-4", reply_to_message_id=sent.mid)
    notes.note(ev, now=T1)
    assert notes.admit(platform="discord", source=dm_source("discord").to_dict(), message_id="m-4", text="👍",
                       now=T1 + cf.NOTE_TTL + timedelta(seconds=1)) == "not_noted"
    adm = gateway_inbound(notes, "discord", reply_to=sent.mid, text="👍", mid="m-5")
    assert notes.admit(platform="discord", source=dm_source("discord").to_dict(), message_id="m-5", text="👍",
                       now=T1) == "not_noted"                # one admission per note
    assert reply(world, sent.r, adm)["label"] == "useful"


def test_group_or_guild_events_are_not_noted(world, sent):
    for src in (dm_source("discord", chat_type="group"), dm_source("discord", chat_type="channel")):
        got = gateway_inbound(cf.InboundNotes(), "discord", reply_to=sent.mid, text="👍", mid="g-1", source=src)
        assert got == "not_noted"
    got = gateway_inbound(cf.InboundNotes(), "discord", reply_to=sent.mid, text="👍", mid="g-2",
                          source=dm_source("discord", scope_id="guild-7"))
    assert reply(world, sent.r, got)["reason"] == "scope"
    assert labels(world, sent.oid) == []


def test_notes_are_bounded(world):
    notes = cf.InboundNotes(limit=3)
    for i in range(5):
        notes.note(H.MessageEvent(text="👍", source=dm_source("discord"), message_id=f"b-{i}",
                                  reply_to_message_id="x"), now=T1)
    assert len(notes) == 3
    assert notes.admit(platform="discord", source=dm_source("discord").to_dict(), message_id="b-0", text="👍",
                       now=T1) == "not_noted"


# ---------- no authority through the channel ----------

@pytest.mark.parametrize("text", ["go", "do it", "yes", "approve", "approve ABC123", "undo", "stop", "pause 2h",
                                  "done", "on it", "ok", "confirm"])
def test_control_words_have_no_authority(world, sent, monkeypatch, text):
    from ruby import acting, mission_bridge, phone
    for mod, name in ((acting, "apply_by_message"), (acting, "undo_by_message"), (acting, "on_label"),
                      (phone, "handle"), (mission_bridge, "on_reply")):
        monkeypatch.setattr(mod, name, lambda *a, **k: (_ for _ in ()).throw(AssertionError(name)))
    adm = gateway_inbound(cf.InboundNotes(), "discord", reply_to=sent.mid, text=text, mid="c-1")
    assert reply(world, sent.r, adm) == {"target": "channel", "accepted": False, "reason": "no_authority"}
    assert labels(world, sent.oid) == [] and len(sent.host.calls) == 1


# ---------- hygiene ----------

def test_ledger_stays_private_and_modules_offline(world, sent):
    assert stat.S_IMODE(os.stat(world.ledger_path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(world.ledger_path.parent).st_mode) == 0o700
    for mod in (ca, cf):
        src = open(mod.__file__, encoding="utf-8").read()
        for needle in ("urllib", "socket", "http.client", "requests", "outbound_http", "read_env", ".env",
                       "os.environ", "subprocess"):
            assert needle not in src, (mod.__name__, needle)
    assert PLATFORMS["discord"][2] not in repr(sent.r) and PLATFORMS["discord"][1] not in repr(sent.r)
