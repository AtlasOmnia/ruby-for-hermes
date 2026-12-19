"""W7 channel7: the selected private channel wired into the real Hermes gateway hooks, and the legacy Telegram /
iMessage hooks fenced once another channel is saved.

Synthetic and offline. The ``ruby_feedback`` plugin is registered through the installed Hermes ``PluginContext`` on
the real per-home ``PluginManager`` and driven by the real ``GatewayRunner._handle_message`` pipeline
(``pre_gateway_dispatch`` before auth, the runner's auth seam, ``post_gateway_admission`` after it), with real
``MessageEvent`` / ``SessionSource`` / ``GatewayConfig`` objects. The runner is built the way Hermes' own
``tests/gateway/test_post_gateway_admission.py`` builds it (``object.__new__`` plus stubbed adapter, stores and agent).

Host side: this candidate ships no ``ruby/hermes_host.py`` (host7 owns it). Production therefore resolves no host and
records nothing (``test_shipped_package_has_no_host_and_records_nothing``). The other bridge tests copy the package to a
scratch dir and add a TEST-ONLY ``hermes_host.py`` whose ``build_host`` returns the in-memory host a test installs: a
real ``GatewayConfig`` for the connected platforms, a reviewed binding, a membership read and a ``send`` that fails the
test if the gateway path ever sends.
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.util
import json
import os
import shutil
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from conftest import REPO, et
from send_helpers import CHAT, FakeTelegram, write_env
from ruby import acting, paths, provider_setup, sender, store
from ruby import channel_adapter as ca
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
HOST_STUB = '''"""TEST-ONLY stand-in for host7's ``ruby.hermes_host`` (never shipped): returns the host a test installed."""
FACTORY = None


def build_host(data):
    return None if FACTORY is None else FACTORY(data)
'''


def _hermes():
    root = os.environ.get("HERMES_AGENT_DIR")
    if not root or not os.path.isdir(root):
        return None
    if root not in sys.path:
        sys.path.insert(0, root)
    # Importing ``gateway.run`` runs ``hermes_bootstrap``: on a self-updating install it may finish a pending source
    # update (dependency sync) and re-exec the interpreter. Never from a test: no installs, no relaunch.
    os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    try:
        from gateway.config import GatewayConfig, Platform, PlatformConfig
        from gateway.platforms.base import SendResult
        from gateway.platforms.event import MessageEvent
        from gateway.run import GatewayRunner
        from gateway.session import SessionSource
        from hermes_cli import plugins as hplugins
        from hermes_cli.plugins_context import PluginContext
        from hermes_cli.plugins_manifest import PluginManifest
    except Exception:  # noqa: BLE001
        return None
    return SimpleNamespace(GatewayConfig=GatewayConfig, Platform=Platform, PlatformConfig=PlatformConfig,
                           SendResult=SendResult, MessageEvent=MessageEvent, SessionSource=SessionSource,
                           GatewayRunner=GatewayRunner, plugins=hplugins, PluginContext=PluginContext,
                           PluginManifest=PluginManifest)


H = _hermes()
pytestmark = pytest.mark.skipif(H is None, reason="HERMES_AGENT_DIR gateway source not importable")


# ---------- the synthetic profile and the host side ----------

class Host:
    """Host side: a real GatewayConfig, a send bridge (used only by the tick-side delivery) and a DM membership read."""

    def __init__(self, tmp, platforms=("discord", "matrix")):
        self.cfg = H.GatewayConfig(platforms={H.Platform(p): H.PlatformConfig(enabled=True, token="synthetic-not-a-key")
                                              for p in platforms}, sessions_dir=tmp / "sessions")
        self.accounts = {p: v[0] for p, v in PLATFORMS.items()}
        self.members = {(p, v[2]): {v[1]} for p, v in PLATFORMS.items()}
        self.calls, self.member_reads = [], []
        self.next_id = 1300000000000000000

    def send(self, platform, chat_id, content, metadata):
        self.calls.append((platform, chat_id))
        self.next_id += 1
        return H.SendResult(success=True, message_id=str(self.next_id))

    def read_members(self, platform, chat_id):
        self.member_reads.append((platform, chat_id))
        return self.members.get((platform, chat_id))

    def disconnect(self, platform):
        self.cfg.platforms[H.Platform(platform)].enabled = False


def _binding_kw(platform, **over):
    account, owner, dest, scope = PLATFORMS[platform]
    kw = dict(key=f"private-{platform}", platform=platform, profile=PROFILE, account=account, owner_id=owner,
              destination=dest, scope=scope)
    kw.update(over)
    return kw


def _catalog(mod, features=frozenset({"notify", "feedback"})):
    return [mod.Adapter("messages", f"private-{p}", p, features) for p in PLATFORMS]


@pytest.fixture
def world(tmp_path, monkeypatch):
    home = tmp_path / "hermes" / "profiles" / PROFILE
    data = home / "workspace"
    data.mkdir(parents=True)
    for k in ("RUBY_MODE", "RUBY_NOW", "RUBY_GPU_LEASE", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("RUBY_DATA", str(data))
    monkeypatch.setenv("HERMES_HOME", str(home))
    paths.set_mode(data, "pilot", by="t", now=T0)
    conn = store.open_store(data)
    pkg = tmp_path / "pkg" / "ruby"
    shutil.copytree(REPO / "ruby", pkg, ignore=shutil.ignore_patterns("__pycache__"))
    (pkg / "hermes_host.py").write_text(HOST_STUB)
    H.plugins._reset_plugin_managers_for_tests()
    w = SimpleNamespace(home=home, data=data, conn=conn, tmp=tmp_path, pkg=pkg, host=Host(tmp_path),
                        ledger_path=data / "channels" / "ledger.sqlite3")
    yield w
    conn.close()
    H.plugins._reset_plugin_managers_for_tests()


def inventory(w, features=frozenset({"notify", "feedback"})):
    return discover(registry=None, gateway=w.host.cfg, model_routes={},
                    adapters=[Adapter("messages", f"private-{p}", p, features) for p in PLATFORMS])


def save_choice(w, platform="discord"):
    return provider_setup.select(w.data, inventory(w), "messages", f"private-{platform}", now=T0)


def tick_route(w, platform, **over):
    """The tick side (gateway5 / runtime6 path): what ``sender.deliver_offer(channel_binding=)`` receives."""
    gw = ca.HostGateway(profile=PROFILE, accounts=w.host.accounts, connected=w.host.cfg.get_connected_platforms,
                        send=w.host.send, members=w.host.read_members)
    return ca.ChannelRoute(binding=ca.Binding(**_binding_kw(platform, **over)), gateway=gw, inventory=inventory(w),
                           ledger_path=w.ledger_path)


def offer(w, text="Your library card renewal is due today."):
    return store.create_offer(w.conn, tag=store.next_offer_tag(w.conn), lane="personal", item_ref="tasks:1", text=text,
                              now=T0, band="weekday", expires_at=T0 + timedelta(hours=3))


def deliver_channel(w, platform, **over):
    oid = offer(w, text=f"Your library card renewal is due today ({platform}).")
    assert sender.deliver_offer(w.conn, oid, data=w.data, now=T0, transport=FakeTelegram(), revalidate=OK,
                                work_taint=False, channel_binding=tick_route(w, platform, **over)) == "confirmed"
    return oid, w.conn.execute("SELECT message_ref FROM deliveries WHERE offer_id = ?", (oid,)).fetchone()[0]


def labels(w, oid):
    return [tuple(r) for r in w.conn.execute("SELECT label, reaction, source FROM feedback WHERE offer_id = ?", (oid,))]


# ---------- the plugin on the real Hermes plugin manager ----------

def load_plugin(w, monkeypatch, *, package=None, with_members=True, gateway_send=None):
    """Register ``ruby_feedback`` through the real ``PluginContext`` on the active home's real ``PluginManager``."""
    monkeypatch.setenv("RUBY_PACKAGE_DIR", str(package or w.pkg))
    name = f"ruby_feedback_c7_{id(w)}_{len(sys.modules)}"
    spec = importlib.util.spec_from_file_location(name, REPO / "plugins" / "ruby_feedback" / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    manager = H.plugins.get_plugin_manager()
    manager._discovered = True                       # no on-disk plugins in the synthetic home
    manifest = H.PluginManifest(name="ruby_feedback", version="0.20.0", source="user",
                                path=str(REPO / "plugins" / "ruby_feedback"))
    mod.register(H.PluginContext(manifest, manager))
    gateway_sends = []

    def no_gateway_send(*a, **k):                    # the gateway-side feedback path must never send
        gateway_sends.append(a)
        raise AssertionError("gateway feedback path sent a message")

    def factory(data):
        P = SimpleNamespace(**{m: importlib.import_module(f"{pkgname}.{m}")
                               for m in ("channel_adapter", "provider_runtime", "provider_choices")})
        gw = P.channel_adapter.HostGateway(profile=PROFILE, accounts=w.host.accounts,
                                           connected=w.host.cfg.get_connected_platforms,
                                           send=gateway_send or no_gateway_send,
                                           members=w.host.read_members if with_members else None)
        inv = lambda: P.provider_choices.discover(  # noqa: E731
            registry=None, gateway=w.host.cfg, model_routes={},
            adapters=[P.provider_choices.Adapter("messages", f"private-{p}", p, frozenset({"notify", "feedback"}))
                      for p in PLATFORMS])
        bindings = {f"private-{p}": P.channel_adapter.Binding(**_binding_kw(p)) for p in PLATFORMS}
        return P.provider_runtime.RuntimeHost(inventory=inv, channels=P.provider_runtime.ChannelHost(
            gateway=gw, bindings=bindings))

    pkgname = mod._modules(w.home)[0].__name__.rsplit(".", 1)[0]
    if package is None:
        importlib.import_module(f"{pkgname}.hermes_host").FACTORY = factory
    return SimpleNamespace(mod=mod, manager=manager, pkgname=pkgname, gateway_sends=gateway_sends)


def runner(platforms=("discord", "matrix"), authorized=None):
    """A GatewayRunner exactly as Hermes' own post_gateway_admission tests build it; auth admits only ``authorized``."""
    r = object.__new__(H.GatewayRunner)
    r.config = H.GatewayConfig(platforms={H.Platform(p): H.PlatformConfig(enabled=True) for p in platforms},
                               multiplex_profiles=False)
    adapter = SimpleNamespace(send=AsyncMock())
    r.adapters = {H.Platform(p): adapter for p in platforms}
    r.pairing_store = MagicMock()
    r.session_store = MagicMock()
    allowed = set(authorized if authorized is not None else (v[1] for v in PLATFORMS.values()))
    r._is_user_authorized_for_source = lambda s: s.user_id in allowed
    r._admit_bot_message_for_source = lambda _s: True     # the runner's bot-loop admission (humans pass)
    r._delivery_adapter_for = lambda _s: adapter
    r._intake_adapter_for = lambda _s: adapter
    r._rescue_orphaned_overflow = lambda _k, _a: None
    r._enqueue_fifo = MagicMock()
    r._handle_message_with_agent = AsyncMock(return_value="agent-ok")
    r._run_post_turn_hooks = AsyncMock()
    r.adapter = adapter
    return r


def dm_event(platform, *, text, reply_to, mid, **src_over):
    account, owner, dest, scope = PLATFORMS[platform]
    kw = dict(platform=H.Platform(platform), chat_id=dest, chat_type="dm", user_id=owner, user_name="owner",
              scope_id=scope)
    kw.update(src_over)
    return H.MessageEvent(text=text, message_id=mid, source=H.SessionSource(**kw), reply_to_message_id=reply_to)


def inbound(r, ev, monkeypatch, at=T1):
    monkeypatch.setenv("RUBY_NOW", at.isoformat())
    return asyncio.run(r._handle_message(ev))


# ---------- registered hooks ----------

def test_plugin_registers_real_hermes_hooks_and_needs_one_manifest_line(world, monkeypatch):
    p = load_plugin(world, monkeypatch)
    mine = {n for n, cbs in p.manager._hooks.items() if any(getattr(cb, "__module__", "") == p.mod.__name__
                                                               for cb in cbs)}
    assert mine == {"gateway_platform_event", "pre_gateway_dispatch", "post_gateway_admission", "pre_llm_call"}
    assert mine <= H.plugins.VALID_HOOKS
    declared = set()
    for line in (REPO / "plugins" / "ruby_feedback" / "plugin.yaml").read_text().splitlines():
        if line.startswith("  - "):
            declared.add(line[4:].strip())
    # parent-owned manifest: exactly one ``provides_hooks`` line is missing (``hermes plugins validate`` reports it)
    assert mine - declared == {"post_gateway_admission"} and declared <= mine


# ---------- the bridge through the real gateway pipeline ----------

@pytest.mark.parametrize("platform", ["discord", "matrix"])
def test_bound_owner_reply_is_noted_pre_auth_admitted_post_auth_and_labelled_once(world, monkeypatch, platform):
    save_choice(world, platform)
    oid, anchor = deliver_channel(world, platform)
    p = load_plugin(world, monkeypatch)
    r = runner()
    assert inbound(r, dm_event(platform, text="👍", reply_to=anchor, mid=f"{platform}-in-1"), monkeypatch) is None
    assert p.mod.LAST_CHANNEL_OUTCOME == "labelled"
    assert labels(world, oid) == [("useful", "👍", "reply")]
    r._handle_message_with_agent.assert_not_awaited()            # handled: no model turn
    assert inbound(r, dm_event(platform, text="Too much!", reply_to=anchor, mid=f"{platform}-in-2"),
                   monkeypatch) is None
    assert labels(world, oid) == [("not_useful", "too much", "reply")]
    assert inbound(r, dm_event(platform, text="👍", reply_to=anchor, mid=f"{platform}-in-2"), monkeypatch) == "agent-ok"
    assert p.mod.LAST_CHANNEL_OUTCOME == "replay"                 # same inbound id again: never a second label
    assert labels(world, oid) == [("not_useful", "too much", "reply")]
    assert p.gateway_sends == [] and r.adapter.send.await_count == 0 and len(world.host.calls) == 1
    assert world.host.member_reads.count((platform, PLATFORMS[platform][2])) >= 2   # send + every accepted reply


def test_unauthorized_or_unbound_senders_never_label(world, monkeypatch):
    save_choice(world)
    oid, anchor = deliver_channel(world, "discord")
    p = load_plugin(world, monkeypatch)
    stranger = "999888777666555444"
    r = runner()                                                  # gateway auth admits only the two owners
    assert inbound(r, dm_event("discord", text="👍", reply_to=anchor, mid="s-1", user_id=stranger),
                   monkeypatch) is None                           # refused by auth: post-admission never runs
    assert p.mod.LAST_CHANNEL_OUTCOME is None and labels(world, oid) == []
    r2 = runner(authorized=[stranger, PLATFORMS["discord"][1]])   # auth admits a second user in that chat id
    assert inbound(r2, dm_event("discord", text="👍", reply_to=anchor, mid="s-2", user_id=stranger),
                   monkeypatch) == "agent-ok"
    assert p.mod.LAST_CHANNEL_OUTCOME == "wrong_sender" and labels(world, oid) == []
    for over, code in (({"chat_type": "group"}, "not_noted"), ({"thread_id": "t1"}, "ambiguous"),
                       ({"chat_id": "123123123123123123"}, "wrong_chat")):
        assert inbound(r, dm_event("discord", text="👍", reply_to=anchor, mid=f"x-{code}", **over),
                       monkeypatch) == "agent-ok"
        assert p.mod.LAST_CHANNEL_OUTCOME == code
    assert labels(world, oid) == []


def test_pre_auth_note_alone_never_labels_and_never_skips(world, monkeypatch):
    save_choice(world)
    oid, anchor = deliver_channel(world, "discord")
    p = load_plugin(world, monkeypatch)
    monkeypatch.setenv("RUBY_NOW", T1.isoformat())
    ev = dm_event("discord", text="👍", reply_to=anchor, mid="pre-1")
    pre = [cb for cb in p.manager._hooks["pre_gateway_dispatch"] if cb.__module__ == p.mod.__name__][0]
    assert pre(event=ev, gateway=runner(), session_store=None) is None
    assert labels(world, oid) == []
    post = [cb for cb in p.manager._hooks["post_gateway_admission"] if cb.__module__ == p.mod.__name__][0]
    payload = ev.source.to_dict()
    assert post(session_key="k", platform="discord", source={**payload, "chat_id": "1"}, message_id="pre-1",
                text="👍") is None and p.mod.LAST_CHANNEL_OUTCOME == "ambiguous"     # note consumed, mismatch
    assert post(session_key="k", platform="discord", source=payload, message_id="pre-1", text="👍") is None
    assert p.mod.LAST_CHANNEL_OUTCOME == "not_noted" and labels(world, oid) == []   # one admission per note


def test_text_rewritten_between_the_hooks_is_ambiguous(world, monkeypatch):
    save_choice(world)
    oid, anchor = deliver_channel(world, "discord")
    p = load_plugin(world, monkeypatch)
    p.manager._hooks["pre_gateway_dispatch"].append(lambda **k: {"action": "rewrite", "text": "👍"})
    r = runner()
    assert inbound(r, dm_event("discord", text="what is this", reply_to=anchor, mid="rw-1"), monkeypatch) == "agent-ok"
    assert p.mod.LAST_CHANNEL_OUTCOME == "ambiguous" and labels(world, oid) == []


def test_control_words_from_the_bound_owner_are_handled_without_any_authority(world, monkeypatch):
    save_choice(world)
    oid, anchor = deliver_channel(world, "discord")
    p = load_plugin(world, monkeypatch)
    pkg = SimpleNamespace(**{m: importlib.import_module(f"{p.pkgname}.{m}") for m in ("acting", "phone")})
    for mod_, attr in ((pkg.acting, "apply_by_message"), (pkg.acting, "undo_by_message"), (pkg.phone, "handle"),
                       (pkg.phone, "confirm"), (acting, "apply_by_message")):
        monkeypatch.setattr(mod_, attr, lambda *a, **k: (_ for _ in ()).throw(AssertionError("authority reached")))
    r = runner()
    for i, word in enumerate(("go", "stop", "approve 1234", "undo", "resume", "yes")):
        assert inbound(r, dm_event("discord", text=word, reply_to=anchor, mid=f"cw-{i}"), monkeypatch) is None
        assert p.mod.LAST_CHANNEL_OUTCOME == "no_authority"
    assert labels(world, oid) == [] and not paths.hold_path(world.data).exists()
    r._handle_message_with_agent.assert_not_awaited()


def test_plain_text_from_the_owner_reaches_the_normal_turn(world, monkeypatch):
    save_choice(world)
    oid, anchor = deliver_channel(world, "discord")
    p = load_plugin(world, monkeypatch)
    r = runner()
    assert inbound(r, dm_event("discord", text="thanks, see you", reply_to=anchor, mid="pt-1"),
                   monkeypatch) == "agent-ok"
    assert p.mod.LAST_CHANNEL_OUTCOME == "not_feedback" and labels(world, oid) == []


def test_shipped_package_has_no_host_and_records_nothing(world, monkeypatch):
    save_choice(world)
    oid, anchor = deliver_channel(world, "discord")
    (world.pkg / "hermes_host.py").unlink()  # simulate a hostless installation in this test copy
    p = load_plugin(world, monkeypatch, package=world.pkg)
    r = runner()
    assert inbound(r, dm_event("discord", text="👍", reply_to=anchor, mid="nh-1"), monkeypatch) == "agent-ok"
    assert p.mod.LAST_CHANNEL_OUTCOME == "no_host" and labels(world, oid) == []


def test_missing_host_membership_read_refuses(world, monkeypatch):
    save_choice(world)
    oid, anchor = deliver_channel(world, "discord")
    p = load_plugin(world, monkeypatch, with_members=False)
    r = runner()
    assert inbound(r, dm_event("discord", text="👍", reply_to=anchor, mid="mb-1"), monkeypatch) == "agent-ok"
    assert p.mod.LAST_CHANNEL_OUTCOME == "membership_unavailable" and labels(world, oid) == []
    world.host.members[("discord", PLATFORMS["discord"][2])] = {PLATFORMS["discord"][1], "222"}
    p2 = load_plugin(world, monkeypatch)
    assert inbound(runner(), dm_event("discord", text="👍", reply_to=anchor, mid="mb-2"), monkeypatch) == "agent-ok"
    assert p2.mod.LAST_CHANNEL_OUTCOME == "not_private_membership" and labels(world, oid) == []


def test_revocations_refuse_and_never_fall_back(world, monkeypatch):
    save_choice(world)
    oid, anchor = deliver_channel(world, "discord")
    p = load_plugin(world, monkeypatch)
    r = runner()
    led = ca.Ledger(world.ledger_path)
    led.revoke(ca.Binding(**_binding_kw("discord")), now=T0)
    led.close()
    assert inbound(r, dm_event("discord", text="👍", reply_to=anchor, mid="rv-1"), monkeypatch) == "agent-ok"
    assert p.mod.LAST_CHANNEL_OUTCOME == "revoked"
    world2_oid, anchor2 = deliver_channel(world, "matrix")
    world.host.disconnect("matrix")                               # revoked in Hermes after the send
    assert inbound(r, dm_event("matrix", text="👍", reply_to=anchor2, mid="rv-2"), monkeypatch) == "agent-ok"
    assert p.mod.LAST_CHANNEL_OUTCOME == "wrong_platform"         # the saved choice is discord, not matrix
    provider_setup.disconnect(world.data, "messages")              # disconnected in Ruby
    assert inbound(r, dm_event("discord", text="👍", reply_to=anchor, mid="rv-3"), monkeypatch) == "agent-ok"
    assert p.mod.LAST_CHANNEL_OUTCOME == "disconnected"          # no legacy reactivation
    assert labels(world, oid) == [] and labels(world, world2_oid) == []


def test_choice_unavailable_in_hermes_refuses(world, monkeypatch):
    save_choice(world)
    oid, anchor = deliver_channel(world, "discord")
    p = load_plugin(world, monkeypatch)
    world.host.disconnect("discord")
    assert inbound(runner(), dm_event("discord", text="👍", reply_to=anchor, mid="ua-1"), monkeypatch) == "agent-ok"
    assert p.mod.LAST_CHANNEL_OUTCOME == "unavailable" and labels(world, oid) == []


# ---------- legacy hooks: fenced after a saved alternate choice; never matched against other transports ----------

def _telegram_profile(w):
    write_env(w.home)
    with (w.home / ".env").open("a") as fh:
        fh.write("TELEGRAM_ALLOWED_USERS=4242\n")


def _telegram_ask(w):
    oid = offer(w)
    sender.deliver_offer(w.conn, oid, data=w.data, now=T0, transport=FakeTelegram(), revalidate=OK, work_taint=False)
    d = w.conn.execute("SELECT transport, message_ref FROM deliveries WHERE offer_id = ?", (oid,)).fetchone()
    assert d["transport"] == "telegram"
    pid = acting.create_proposal(w.conn, kind="judge", action_type="todoist.reschedule", level="ask",
                                 plan=[{"id": "101", "seen": "0123456789abcdef", "due_date": "2026-12-16"}],
                                 origin_lane="personal", offer_id=oid, now=T0, reason_ref="tasks:1",
                                 evidence_sources=["todoist"])
    return oid, d["message_ref"], pid


def _tg_event(text, *, reply_to=None, mid="9001", user="4242"):
    src = H.SessionSource(platform=H.Platform("telegram"), chat_id=CHAT, chat_type="dm", user_id=user)
    return H.MessageEvent(text=text, message_id=mid, source=src, reply_to_message_id=reply_to)


def _hooks(p, name):
    return [cb for cb in p.manager._hooks[name] if cb.__module__ == p.mod.__name__][0]


def _requests(w):
    return w.conn.execute("SELECT COUNT(*) FROM proposals WHERE status != 'offered'").fetchone()[0]


def test_saved_channel_fences_legacy_telegram_feedback_but_keeps_stop(world, monkeypatch):
    _telegram_profile(world)
    oid, ref, pid = _telegram_ask(world)
    save_choice(world)
    p = load_plugin(world, monkeypatch)
    monkeypatch.setenv("RUBY_NOW", T1.isoformat())
    p.mod.TRANSPORT = FakeTelegram()
    react, pre = _hooks(p, "gateway_platform_event"), _hooks(p, "pre_gateway_dispatch")
    assert react(platform="telegram", event_type="reaction", payload={"chat_id": CHAT, "message_id": ref,
                                                                       "emojis": ["👍"]}) is None
    assert labels(world, oid) == []
    for i, word in enumerate(("go", "do it", "undo", "done", "yes")):
        assert pre(event=_tg_event(word, reply_to=ref, mid=f"f{i}"), gateway=None, session_store=None) == \
            {"action": "skip", "reason": "ruby_legacy_fenced"}
    assert pre(event=_tg_event("too much", reply_to=ref, mid="f9"), gateway=None, session_store=None) is None
    assert pre(event=_tg_event("how is it going", reply_to=ref, mid="f10"), gateway=None, session_store=None) is None
    assert labels(world, oid) == [] and _requests(world) == 0
    assert pre(event=_tg_event("stop", mid="f11"), gateway=None, session_store=None) == \
        {"action": "skip", "reason": "ruby_control"}
    assert paths.hold_path(world.data).exists()                    # STOP still works on the legacy chat
    assert pre(event=_tg_event("resume", mid="f12"), gateway=None, session_store=None) == \
        {"action": "skip", "reason": "ruby_legacy_fenced"}
    assert paths.hold_path(world.data).exists()                    # resume never widens from a fenced chat
    assert p.mod.TRANSPORT.calls == []                            # no Telegram confirmation while fenced
    assert pre(event=_tg_event("resume", mid="f13", user="5555"), gateway=None, session_store=None) is None
    provider_setup.disconnect(world.data, "messages")              # safe revoke: explicit disconnect only
    assert react(platform="telegram", event_type="reaction", payload={"chat_id": CHAT, "message_id": ref,
                                                                       "emojis": ["👍"]}) is None
    assert labels(world, oid) == []  # disconnect cannot silently reactivate Telegram


def test_unreadable_choices_fence_legacy_paths(world, monkeypatch):
    _telegram_profile(world)
    oid, ref, _ = _telegram_ask(world)
    path = world.data / "providers.json"
    path.write_text("{not json")
    os.chmod(path, 0o600)
    p = load_plugin(world, monkeypatch)
    monkeypatch.setenv("RUBY_NOW", T1.isoformat())
    assert _hooks(p, "gateway_platform_event")(platform="telegram", event_type="reaction",
                                              payload={"chat_id": CHAT, "message_id": ref, "emojis": ["👍"]}) is None
    assert labels(world, oid) == []
    assert _hooks(p, "pre_gateway_dispatch")(event=_tg_event("go", reply_to=ref, mid="u1"), gateway=None,
                                             session_store=None) == {"action": "skip", "reason": "ruby_legacy_fenced"}


def test_telegram_events_never_match_a_channel_delivery(world, monkeypatch):
    """Without any saved choice (legacy active), a Telegram event whose chat and message ids equal a Discord
    delivery's is refused: the label, answer and action paths only bind to their own transport."""
    _telegram_profile(world)
    world.host.members[("discord", CHAT)] = {PLATFORMS["discord"][1]}
    oid, anchor = deliver_channel(world, "discord", destination=CHAT)      # same chat id string as Telegram home
    pid = acting.create_proposal(world.conn, kind="judge", action_type="todoist.reschedule", level="ask",
                                 plan=[{"id": "101", "seen": "0123456789abcdef", "due_date": "2026-12-16"}],
                                 origin_lane="personal", offer_id=oid, now=T0, reason_ref="tasks:1",
                                 evidence_sources=["todoist"])
    assert provider_setup.load(world.data) == {}
    p = load_plugin(world, monkeypatch)
    monkeypatch.setenv("RUBY_NOW", T1.isoformat())
    p.mod.TRANSPORT = FakeTelegram()
    assert _hooks(p, "gateway_platform_event")(platform="telegram", event_type="reaction",
                                              payload={"chat_id": CHAT, "message_id": anchor,
                                                       "emojis": ["👎"]}) is None
    for i, word in enumerate(("go", "too much", "undo")):
        assert _hooks(p, "pre_gateway_dispatch")(event=_tg_event(word, reply_to=anchor, mid=f"x{i}"), gateway=None,
                                                 session_store=None) is None
    assert labels(world, oid) == [] and _requests(world) == 0 and p.mod.TRANSPORT.calls == []
    assert feedback.record_reaction(world.conn, chat_id=CHAT, message_id=anchor, emojis=["👍"], now=T1) is None
    assert feedback.record_text_feedback(world.conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="dm", from_bot=False,
                                         reply_to_message_id=anchor, text="too much", now=T1, sender_id="4242",
                                         allowed_users={"4242"}) is None
    assert feedback.record_tapback(world.conn, chat_id=CHAT, message_id=anchor, reaction_type="like", is_add=True,
                                   now=T1) is None
    assert labels(world, oid) == []


def test_foreign_delivery_is_exact_per_transport(world):
    oid = offer(world)
    did = store.claim_send(world.conn, oid, T0, transport="imessage", chat_id="c")
    store.finish_send(world.conn, oid, did, T0, confirmed=True, message_id="m")
    assert feedback.foreign_delivery(world.conn, "c", "m") is False                 # legacy default
    assert feedback.foreign_delivery(world.conn, "c", "m", "imessage") is False
    assert feedback.foreign_delivery(world.conn, "c", "m", "telegram") is True      # telegram never binds imessage
    assert feedback.foreign_delivery(world.conn, "c", "other") is False


def test_output_reply_admitted_once_without_agent(world, monkeypatch):
    save_choice(world, "discord")
    oid, anchor = deliver_channel(world, "discord")
    load_plugin(world, monkeypatch)
    r = runner()
    ev = dm_event("discord", text="This was helpful!", reply_to=anchor, mid="rate-1")
    assert inbound(r, ev, monkeypatch) is None
    assert labels(world, oid) == [("useful", "useful", "reply")]
    r._handle_message_with_agent.assert_not_awaited()
    ev = dm_event("discord", text="Not useful", reply_to=anchor, mid="rate-1")
    inbound(r, ev, monkeypatch)
    assert labels(world, oid) == [("useful", "useful", "reply")]
