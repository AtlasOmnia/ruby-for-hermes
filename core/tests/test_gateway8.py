"""W8 gateway8: does the installed Hermes give Ruby a real private-delivery and DM-membership path?

Offline and synthetic. Everything below runs the installed Hermes code (``HERMES_AGENT_DIR``) as it is: its public
plugin facade, adapter base class, platform registry, control socket and the real Discord adapter class. The only
substitutes are the network edge (a synthetic ``discord`` client object on the real adapter) and synthetic profile
homes. The findings these tests pin:

* Delivery id: the real Discord adapter's ``send`` returns a ``SendResult`` with the platform message id (only inside
  the gateway process, where the adapter lives).
* Membership: no installed Hermes operation reports who is in a chat. ``PlatformActions`` (the only plugin facade
  over live adapters) has ``add_reaction`` / ``set_thread_title`` only, the adapter base class and ``PlatformEntry``
  have no peer read, and no control-socket verb sends or reads membership. ``get_chat_info`` answers ``type: dm`` with
  no client, for an unresolved channel and on any exception, so it is never used as proof.
* Production therefore builds no channel capability, and Ruby's wired route refuses before any claim or send.

If an upstream Hermes adds a send or peer verb, the surface tests fail on purpose: re-evaluate the binding then.
"""
from __future__ import annotations

import ast
import asyncio
import json
import os
import re
import sqlite3
import subprocess
import sys
import textwrap
from dataclasses import fields
from datetime import timedelta
from pathlib import Path

import pytest

from child_env import child_env
from conftest import REPO, et
from ruby import channel_adapter as ca
from ruby.provider_choices import Adapter, discover

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
pytestmark = pytest.mark.skipif(not (AGENT / "gateway" / "control_socket.py").exists()
                                or not (AGENT / "plugins" / "platforms" / "discord" / "adapter.py").exists(),
                                reason="installed Hermes (HERMES_AGENT_DIR) not present")

T0 = et(2026, 12, 15, 10, 0)
PROFILE = "ruby"
ALIAS, OWNER, DM, BOT = "ruby-bot-1", "111222333444555666", "900800700600500400", 424242424242424242
PEERISH = re.compile(r"member|peer|recipient|participant|roster", re.I)
SENDISH = re.compile(r"send|deliver|post|message|notify|platform-action", re.I)


@pytest.fixture(scope="module")
def H():
    if str(AGENT) not in sys.path:
        sys.path.insert(0, str(AGENT))
    os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"     # never a dependency sync or relaunch from a test
    from gateway.config import GatewayConfig, Platform, PlatformConfig
    from gateway.platform_registry import PlatformEntry
    from gateway.platforms.base import BasePlatformAdapter, SendResult
    from hermes_cli import platform_actions
    import plugins.platforms.discord.adapter as discord_adapter
    return type("H", (), dict(GatewayConfig=GatewayConfig, Platform=Platform, PlatformConfig=PlatformConfig,
                              PlatformEntry=PlatformEntry, Base=BasePlatformAdapter, SendResult=SendResult,
                              actions=platform_actions, discord=discord_adapter))


# ---------------------------------------------------------------- the installed host surfaces

def _public(cls) -> set[str]:
    return {n for n in dir(cls) if not n.startswith("_")}


def test_platform_actions_offers_no_send_and_no_membership_verb(H):
    """The one capability-gated, profile-aware plugin facade over live adapters: two verbs, contract v1."""
    assert H.actions.ACTIONS_CONTRACT_VERSION == 1
    assert set(H.actions._VERBS) == {"add_reaction", "set_thread_title"}
    assert _public(H.actions.PlatformActions) == {"add_reaction", "set_thread_title"}


def test_adapter_base_and_registry_have_a_send_receipt_but_no_peer_read(H):
    assert {"message_id", "continuation_message_ids", "error_kind"} <= {f.name for f in fields(H.SendResult)}
    assert {"send", "get_chat_info"} <= _public(H.Base)
    assert not [n for n in _public(H.Base) if PEERISH.search(n)]
    entry = {f.name for f in fields(H.PlatformEntry)}
    assert "standalone_sender_fn" in entry                      # send-only, out-of-process
    assert not [n for n in entry if PEERISH.search(n)]
    assert not [n for n in _public(H.discord.DiscordAdapter) if PEERISH.search(n)]


def _dict_keys(node) -> list[str]:
    return [k.value if isinstance(k, ast.Constant) else f"<{ast.unparse(k)}>" for k in node.keys if k is not None]


def _control_verbs() -> set[str]:
    """Every verb the installed gateway registers on its control socket, read from its source."""
    verbs = {"identify", "status", "resolve-profile", "session-ticket"}
    boot = ast.parse((AGENT / "gateway" / "run_bootstrap.py").read_text(encoding="utf-8"))
    for node in ast.walk(boot):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "GatewayControlServer":
            for kw in node.keywords:
                if kw.arg == "verb_handlers" and isinstance(kw.value, ast.Dict):
                    verbs.update(_dict_keys(kw.value))
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript) \
                and ast.unparse(node.targets[0].value) == "pool_verbs":
            verbs.add(node.targets[0].slice.value)
    for rel in ("gateway/webapp_listener.py", "gateway/session_hosted_transport.py"):
        for node in ast.walk(ast.parse((AGENT / rel).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("private_handlers.update"):
                verbs.update(_dict_keys(node.args[0]))
    from gateway import cron_fire
    named = {f"<{n}>": getattr(cron_fire, n) for n in ("FIRE_VERB", "RUN_NOW_VERB") if hasattr(cron_fire, n)}
    return {named.get(v, v) for v in verbs}


def test_control_socket_has_no_delivery_or_membership_verb(H, tmp_path):
    verbs = _control_verbs()
    assert {"identify", "reload-plugins", "reconcile-platforms", "webapp-status", "hosted-producer"} <= verbs
    assert not [v for v in verbs if not v.startswith("<") and (PEERISH.search(v) or SENDISH.search(v))], verbs
    from gateway.control_socket import GatewayControlServer
    server = GatewayControlServer(home=tmp_path)               # the real handler, no listener bound
    for verb in ("send", "platform-action", "chat-members"):
        out = json.loads(server.handle_request_line(json.dumps({"verb": verb, "id": 1, "protocol": 1}).encode()))
        assert out["ok"] is False and out["error"].startswith("unknown verb")


def test_public_plugin_api_excludes_the_runner_and_outbound_senders(H):
    doc = json.loads((AGENT / "hermes_cli" / "data" / "plugin_api.json").read_text(encoding="utf-8"))
    mods = {e.split(":", 1)[0] for g in doc["groups"] for e in g["entries"]}
    assert {"gateway.config", "gateway.platform_registry", "gateway.platforms.base", "hermes_cli.platform_actions"} <= mods
    assert not mods & {"gateway.run", "gateway.outbound.send", "gateway.outbound.senders", "gateway.delivery",
                       "gateway.control_socket", "gateway.authz_mixin"}


# ---------------------------------------------------------------- the real Discord adapter, synthetic client edge

class _Msg:
    def __init__(self, mid):
        self.id = mid


class _Channel:
    """What the network would hand back for a Discord channel; ``send`` is the outbound network edge."""
    guild = None

    def __init__(self, sends):
        self.id, self.sends = int(DM), sends

    async def send(self, content=None, **_kw):
        self.sends.append(content)
        return _Msg(987654321098765432)


class _Client:
    user = type("U", (), {"id": BOT})()

    def __init__(self, channel=None, fetch_error=None):
        self.channel, self.fetch_error = channel, fetch_error

    def get_channel(self, _cid):
        return self.channel

    async def fetch_channel(self, _cid):
        if self.fetch_error:
            raise self.fetch_error
        return self.channel

    def is_closed(self):
        return False


def _adapter(H, client):
    ad = H.discord.DiscordAdapter(H.PlatformConfig(enabled=True, token="synthetic-not-a-key"))
    ad._client = client                                        # the network edge only
    return ad


@pytest.mark.parametrize("client", ["none", "unresolved", "raises"])
def test_discord_get_chat_info_answers_dm_without_any_proof(H, client):
    c = {"none": None, "unresolved": _Client(), "raises": _Client(fetch_error=RuntimeError("synthetic"))}[client]
    assert asyncio.run(_adapter(H, c).get_chat_info(DM))["type"] == "dm"


def test_discord_adapter_send_returns_the_platform_delivery_id(H):
    sends = []
    out = asyncio.run(_adapter(H, _Client(_Channel(sends))).send(DM, "Synthetic check-in."))
    assert isinstance(out, H.SendResult) and out.success is True and out.message_id == "987654321098765432"
    assert sends == ["Synthetic check-in."]


def _config(H, *, enabled=True):
    return H.GatewayConfig(platforms={H.Platform("discord"): H.PlatformConfig(enabled=enabled,
                                                                              token="synthetic-not-a-key")})


def _route(H, tmp_path, sends, *, enabled=True, profile=PROFILE, account=ALIAS, members="unavailable",
           disable_at_dispatch=False):
    """Ruby's wired route over the real host pieces that exist today: the real GatewayConfig inventory and connected
    list, and a synchronous bridge to the real Discord adapter's ``send``. ``members`` is what a host could supply."""
    cfg = _config(H, enabled=enabled)
    ad = _adapter(H, _Client(_Channel(sends)))
    read = {"unavailable": None,
            "chat_info": lambda _p, cid: asyncio.run(ad.get_chat_info(cid))}[members]
    gw = ca.HostGateway(profile=profile, accounts={"discord": account}, connected=cfg.get_connected_platforms,
                        send=lambda _p, cid, text, meta: asyncio.run(ad.send(cid, text, metadata=meta)),
                        members=read)
    inv = discover(registry=None, gateway=cfg, model_routes={},
                   adapters=[Adapter("messages", "private-discord", "discord", frozenset({"notify", "feedback"}))])
    binding = ca.Binding(key="private-discord", platform="discord", profile=PROFILE, account=ALIAS, owner_id=OWNER,
                         destination=DM)
    if disable_at_dispatch:                                    # turned off in Hermes after the choice was discovered
        cfg.platforms[H.Platform("discord")].enabled = False
    return ca.ChannelRoute(binding=binding, gateway=gw, inventory=inv,
                           ledger_path=tmp_path / "workspace" / "channels" / "ledger.sqlite3")


def _receipts(route) -> list:
    if not route.ledger_path.exists():
        return []
    with sqlite3.connect(route.ledger_path) as c:
        return c.execute("SELECT state, reason FROM receipts").fetchall()


@pytest.mark.parametrize("case,reason", [
    ("no_membership_read", "membership_unavailable"),
    ("chat_info_as_membership", "not_private_membership"),
    ("disabled_in_hermes", "channel_unavailable"),
    ("disabled_at_dispatch", "channel_unavailable"),
    ("other_profile", "wrong_profile"),
    ("other_bot", "wrong_account"),
])
def test_ruby_route_over_the_real_adapter_refuses_before_any_claim_or_send(H, tmp_path, case, reason):
    sends = []
    kw = {"no_membership_read": {}, "chat_info_as_membership": {"members": "chat_info"},
          "disabled_in_hermes": {"enabled": False}, "disabled_at_dispatch": {"disable_at_dispatch": True},
          "other_profile": {"profile": "work"}, "other_bot": {"account": "default-bot"}}[case]
    route = _route(H, tmp_path, sends, **kw)
    out = ca.deliver(route, "Synthetic check-in.", ref="delivery:1", now=T0)
    assert (out.confirmed, out.state, out.reason) == (False, "refused", reason)
    assert sends == [] and _receipts(route) == []


# ---------------------------------------------------------------- the production host (fresh process, synthetic profile)

HOST_RUN = """
import json, os
from datetime import datetime, timezone
from pathlib import Path
from gateway.config import GatewayConfig, Platform, PlatformConfig
from ruby import channel_feedback, hermes_host, provider_choices, provider_runtime, provider_setup
home = Path(os.environ["HERMES_HOME"]); ws = home / "workspace"
# A messages choice saved while some host offered Discord (what an upgraded or hand-edited profile can hold).
offered = provider_choices.discover(
    registry=None, gateway=GatewayConfig(platforms={Platform("discord"): PlatformConfig(enabled=True, token="x")}),
    model_routes={}, adapters=[provider_choices.Adapter("messages", "private-discord", "discord",
                                                        frozenset({"notify", "feedback"}))])
saved = provider_setup.select(ws, offered, "messages", "private-discord", now=datetime.now(timezone.utc))["result"]
doc = hermes_host.setup_inventory(home)
host = hermes_host.build_host(ws)
rt = provider_runtime.resolve(ws, host)
route, code = channel_feedback.gateway_route(ws, host)
print(json.dumps({"saved": saved, "setup_gateway": doc["gateway"], "channels": host.channels is None,
                  "offered_messages": sorted(host.inventory().get("messages", {})),
                  "tick_route": rt.channel_route is None, "tick_refused": rt.refused.get("messages"),
                  "gateway_route": route is None, "gateway_code": code}))
"""


def test_production_host_supplies_no_channel_and_a_saved_choice_is_refused(tmp_path):
    profile = tmp_path / "h" / ".hermes" / "profiles" / PROFILE
    (profile / "workspace").mkdir(parents=True)
    (profile / "config.yaml").write_text("toolsets: []\n")
    src = "import sys\nsys.path[0:0] = " + repr([str(REPO), str(AGENT)]) + "\n" + textwrap.dedent(HOST_RUN)
    env = {"PATH": "/opt/homebrew/bin:/usr/bin:/bin", "HOME": str(tmp_path / "h"), "TMPDIR": str(tmp_path),
           "HERMES_HOME": str(profile), "PYTHONDONTWRITEBYTECODE": "1", "RUBY_NO_NETWORK": "1",
           "HERMES_DISABLE_LAZY_INSTALLS": "1"}
    env = child_env(env)
    r = subprocess.run([sys.executable, "-c", src], capture_output=True, text=True, timeout=240, cwd=str(tmp_path),
                       env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out == {"saved": "selected", "setup_gateway": None, "channels": True, "offered_messages": [],
                   "tick_route": True, "tick_refused": "unavailable", "gateway_route": True,
                   "gateway_code": "unavailable"}
