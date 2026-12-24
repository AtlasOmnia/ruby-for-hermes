"""Beta 6 runtime6: the saved provider choices drive one real ``tick.run`` (``ruby.provider_runtime``).

Synthetic and offline. The host side is in memory: a real Hermes ``gateway.config.GatewayConfig`` with a sync send
bridge and a membership read (as in test_gateway5), a tool registry view, the real ``model_binding`` consent store and
budget, and a ``PluginLlm``-shaped model (the real ``agent.plugin_llm.PluginLlm`` with an injected caller in the main
journey). No Todoist, Telegram, local model server, socket or live profile is used.
"""
from __future__ import annotations

import copy
import json
import os
import socket
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

import test_tasks4 as t4
from child_env import child_env
from conftest import et
from judge_helpers import MODEL, collectors, decision, make_router, ready_script
from test_gateway5 import H, Host as GatewayHost, binding as channel_binding, catalog as channel_catalog
from ruby import (hermes_model as hm, model_binding as mb, paths, provider_choices, provider_runtime as pr,
                  provider_setup, store, task_sources, tick, wake)
from ruby.provider_choices import Adapter

pytestmark = pytest.mark.skipif(H is None, reason="HERMES_AGENT_DIR gateway source not importable")

CORE = Path(__file__).resolve().parents[1]
AGENT = os.environ.get("HERMES_AGENT_DIR", "")
T0 = et(2026, 12, 15, 10, 0)              # Tuesday 10:00 local
PROFILE = "ruby"
ACCOUNT = "personal-acct"
TEXT = "Your library card renewal is due today."
HCFG = {"model": {"provider": "openrouter", "default": MODEL},
        "providers": {"desk": {"name": "desk", "base_url": "http://127.0.0.1:8080/v1", "default_model": MODEL}}}
CUSTOM = [{"name": "desk", "base_url": "http://127.0.0.1:8080/v1", "provider_key": "desk", "model": MODEL}]
CLOUD_R = mb.ReviewedRoute("assistant", "openrouter", "cloud")
LOCAL_R = mb.ReviewedRoute("desk", "custom:desk", "local", "http://127.0.0.1:8080/v1")   # privacy10: reviewed assurance
CLOUD_LIMITS = hm.Limits(max_requests_per_day=10, max_tokens_per_day=200_000, max_cost_usd_per_day=1.0,
                         reserve_usd_per_request=0.05)
LOCAL_LIMITS = hm.Limits(max_requests_per_day=10, max_tokens_per_day=200_000)
TASK_CATALOG = list(t4.CATALOG)           # boardly (BIND_A) and listwise (BIND_B)
LABEL_A = task_sources.source_label("boardly", t4.ACCOUNT_A)
REF_A = f"{LABEL_A}:c-1"
# A fresh user: no Todoist / Reminders section, no Telegram .env, no local model server.
FRESH_CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2}, "weather": {}}
# An upgrade: the legacy collectors are still configured.
UPGRADE_CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
                **{k: {} for k in ("todoist", "reminders", "weather")}}
LEGACY_TASK = {"lane": "personal", "source": "todoist", "ref": "todoist:9", "title": "Legacy todoist item",
               "due": "2026-12-15", "overdue": False, "priority": "p1", "fetched_at": "2026-12-15T14:00:00+00:00"}


def doc_a():
    return t4.doc_a([t4.card("c-1", "Renew library card", "2026-12-15", urgency="urgent"),
                     t4.card("c-2", "Book dentist", "2026-12-18", urgency="normal")])


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("real network used")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)   # the Hermes route refuses it; sockets stay patched


class FakeLlm:
    """``PluginLlm.complete``-shaped. Offers the first neutral task it is shown; ``hook`` runs before answering."""

    def __init__(self):
        self.calls, self.hook = [], None

    def complete(self, messages, *, provider=None, model=None, temperature=None, max_tokens=None, timeout=None,
                 agent_id=None, profile=None, purpose=None, task=None):
        self.calls.append(dict(provider=provider, model=model, profile=profile, purpose=purpose))
        if self.hook:
            self.hook()
        reply = decision("offer", REF_A, TEXT) if REF_A in json.dumps(messages) else decision("silent")
        usage = SimpleNamespace(input_tokens=120, output_tokens=30, total_tokens=150, cost_usd=None)
        return SimpleNamespace(text=json.dumps(reply), provider=provider, model=model, usage=usage)


def real_llm(seen):
    """The real Hermes facade with an injected caller in place of the authenticated ``call_llm``."""
    if AGENT not in sys.path:
        sys.path.append(AGENT)
    plugin_llm = pytest.importorskip("agent.plugin_llm")

    def caller(**kw):
        seen.append({k: kw[k] for k in ("provider_override", "model_override", "profile_override")})
        reply = decision("offer", REF_A, TEXT) if REF_A in json.dumps(kw["messages"]) else decision("silent")
        msg = SimpleNamespace(content=json.dumps(reply))
        return kw["provider_override"], kw["model_override"], SimpleNamespace(
            choices=[SimpleNamespace(message=msg)], model=kw["model_override"],
            usage=SimpleNamespace(prompt_tokens=40, completion_tokens=8))
    policy = plugin_llm._TrustPolicy(plugin_id="ruby", allow_provider_override=True,
                                     allowed_providers=frozenset({"openrouter", "custom:desk"}),
                                     allow_model_override=True, allowed_models=frozenset({MODEL.lower()}))
    return plugin_llm.make_plugin_llm_for_test(plugin_id="ruby", policy=policy, sync_caller=caller)


class World:
    def __init__(self, data: Path, tmp: Path, *, mode="pilot", ccfg=FRESH_CCFG, llm=None):
        self.data, self.tmp = data, tmp
        self.tools = [t4.BIND_A, t4.BIND_B]
        self.hcfg = copy.deepcopy(HCFG)
        self.llm = llm or FakeLlm()
        self.model = mb.HermesHost(profile=PROFILE, llm=self.llm, read_config=lambda: self.hcfg,
                                   custom_providers=lambda c: [e for e in CUSTOM
                                                               if e["provider_key"] in c.get("providers", {})],
                                   env=lambda: {}, reviewed=(CLOUD_R, LOCAL_R))
        self.gw = GatewayHost(tmp)
        self.read = t4.FakeRead({t4.BIND_A: doc_a(), t4.BIND_B: t4.doc_b()})
        self.inventory_calls, self.legacy, self.tg = 0, [], []
        (data / "config.json").write_text(json.dumps({"mode": mode, "ramp": "week1"}))
        paths.set_mode(data, mode, by="t", now=T0 - timedelta(days=3))
        (data / "collectors.json").write_text(json.dumps(ccfg))

    def inventory(self):
        self.inventory_calls += 1
        routes = mb.host_routes(self.model)
        registry = SimpleNamespace(get_all_tool_names=lambda: list(self.tools))
        return provider_choices.discover(registry=registry, gateway=self.gw.cfg, model_routes=routes["model_routes"],
                                         adapters=TASK_CATALOG + routes["adapters"] + channel_catalog())

    def host(self, **over):
        parts = dict(inventory=self.inventory, model=self.model,
                     tasks=pr.TaskHost(read=self.read, accounts={"boardly": t4.ACCOUNT_A, "listwise": t4.ACCOUNT_B},
                                       mappings={t4.BIND_A: t4.MAP_A, t4.BIND_B: t4.MAP_B}, timeout_s=10),
                     channels=pr.ChannelHost(gateway=self.gw.capability(),
                                             bindings={f"private-{p}": channel_binding(p) for p in ("discord", "matrix")}))
        parts.update(over)
        return pr.RuntimeHost(**parts)

    def router_json(self, route=CLOUD_R, client="hermes"):
        doc = ({"schema": "ruby-router/v1", "client": "hermes", "model": MODEL,
                "hermes": {"route": route.key, "account": ACCOUNT}, "temperature": 0.2, "max_tokens": 256,
                "total_timeout_s": 60} if client == "hermes" else {"model": MODEL, "poll_interval_s": 30})
        (self.data / "router.json").write_text(json.dumps(doc))

    def grant(self, route=CLOUD_R):
        cfg = self.model.read_config()   # privacy10: the adapter binds the endpoint the profile configures now
        a = route.adapter(mb.route_endpoint(route.binding, cfg, self.model.custom_providers(cfg), {})[0])
        limits = CLOUD_LIMITS if a.location == "cloud" else LOCAL_LIMITS
        sha = hm.disclosure_sha256(a, ACCOUNT, MODEL, PROFILE, frozenset({"judge"}), limits)
        mb.ConsentStore(self.data).grant(route=a, account=ACCOUNT, model=MODEL, profile=PROFILE, scopes=("judge",),
                                         limits=limits, confirmed_sha256=sha,
                                         inventory=mb.host_inventory(self.model))

    def choose(self, tasks="boardly", model="assistant", messages="private-discord", route=CLOUD_R):
        inv = self.inventory()
        for role, key in (("tasks", tasks), ("model", model), ("messages", messages)):
            if key is None:
                continue
            a = inv[role][key]
            code = provider_setup.confirm_code(a) if a.location == "cloud" else None
            provider_setup.select(self.data, inv, role, key, now=T0 - timedelta(days=1), confirm_cloud=code)
        if model is not None:
            self.router_json(route)
            self.grant(route)
        self.inventory_calls = 0

    def telegram(self, url, payload, timeout):
        self.tg.append(url)
        raise AssertionError("telegram transport used")

    def run(self, now=T0, **kw):
        legacy = collectors({"todoist": [LEGACY_TASK]}, self.legacy)
        return tick.run(now=now, collectors=legacy, transport=self.telegram, **kw)

    def legacy_task_reads(self):
        return [s for s, _ in self.legacy if s in pr.LEGACY_TASK_SOURCES]

    def rows(self, sql, args=()):
        conn = store.open_store(self.data)
        try:
            return [dict(r) for r in conn.execute(sql, args)]
        finally:
            conn.close()


@pytest.fixture
def w(data_dir, tmp_path):
    return World(data_dir, tmp_path)


def last_tick(w):
    return w.rows("SELECT decision, reason, outcome FROM ticks ORDER BY id DESC LIMIT 1")[0]


# ---------- the real tick from saved selections ----------

def test_fresh_user_tick_runs_only_on_saved_choices_with_the_real_hermes_facade(data_dir, tmp_path):
    seen = []
    w = World(data_dir, tmp_path, llm=real_llm(seen))
    w.choose()
    assert not (tmp_path / ".env").exists()
    rec = w.run(host=w.host())
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "sent", "sent")
    assert rec["providers"] == {"tasks": "selected", "model": "selected", "messages": "selected"}
    assert w.inventory_calls >= 1
    # tasks: one read of the chosen adapter with its exact account; the other available adapter is never read
    assert [c["binding"] for c in w.read.calls] == [t4.BIND_A] and w.read.calls[0]["account"] == t4.ACCOUNT_A
    # model: the real PluginLlm got exactly the chosen route, model and account
    assert seen == [{"provider_override": "openrouter", "model_override": MODEL, "profile_override": None}]
    # messages: one host send to the bound private DM, nothing on Telegram or the other connected platform
    (send,) = w.gw.calls
    assert send[0] == "discord" and send[1] == channel_binding("discord").destination and TEXT in send[2]
    assert w.tg == [] and w.legacy_task_reads() == []
    d = w.rows("SELECT transport, status FROM deliveries")
    assert len(d) == 1 and d[0]["transport"] == "discord"
    # planning sync: the chosen source's items reached the dates ledger; the tick row holds no account or title
    links = w.rows("SELECT ref, source FROM planning_dates_links")
    assert {(x["ref"], x["source"]) for x in links} == {(f"{LABEL_A}:c-1", LABEL_A), (f"{LABEL_A}:c-2", LABEL_A)}
    blob = json.dumps(w.rows("SELECT * FROM ticks"))
    assert t4.ACCOUNT_A not in blob and ACCOUNT not in blob and "Renew" not in blob


def test_upgrade_without_saved_choices_keeps_legacy_even_with_a_host(data_dir, tmp_path):
    w = World(data_dir, tmp_path, mode="shadow", ccfg=UPGRADE_CCFG)
    r, transport, _ = make_router(ready_script(decision("offer", "todoist:9", "Your legacy todoist item is due today.")))
    rec = w.run(host=w.host(), judge_router=r)
    assert (rec["decision"], rec["outcome"]) == ("offer", "prepared")
    assert rec["providers"] == {"tasks": "legacy", "model": "legacy", "messages": "legacy"}
    assert w.inventory_calls == 0 and w.read.calls == [] and w.llm.calls == [] and w.gw.calls == []
    assert "todoist" in w.legacy_task_reads() and transport.calls


def test_disconnect_between_settings_and_resolution_cannot_resume_legacy(data_dir, tmp_path, monkeypatch):
    w = World(data_dir, tmp_path, mode="shadow", ccfg=UPGRADE_CCFG)
    w.choose(tasks="boardly", model=None, messages=None)
    resolve = pr.resolve
    calls = []

    def disconnect_then_resolve(*args, **kwargs):
        calls.append(provider_setup.disconnect(data_dir, "tasks")["result"])
        return resolve(*args, **kwargs)

    monkeypatch.setattr(pr, "resolve", disconnect_then_resolve)
    w.run(host=w.host())
    assert calls == ["disconnected"] and ("weather", T0) in w.legacy
    assert w.legacy_task_reads() == [] and w.read.calls == []


def test_upgrade_with_saved_choices_switches_the_legacy_task_collectors_off(data_dir, tmp_path):
    w = World(data_dir, tmp_path, ccfg=UPGRADE_CCFG)
    w.choose()
    rec = w.run(host=w.host())
    assert (rec["decision"], rec["reason"]) == ("offer", "sent")
    assert w.legacy_task_reads() == [] and ("weather", T0) in w.legacy        # other legacy sources still run
    assert json.loads((data_dir / "collectors.json").read_text()) == UPGRADE_CCFG   # the user's file is untouched


@pytest.mark.parametrize("saved, mode, want", [
    ({"tasks", "model", "messages"}, "pilot", "provider:model:no_host"),
    ({"tasks"}, "shadow", "provider:tasks:no_host"),
    ({"model"}, "shadow", "provider:model:no_host"),
    ({"messages"}, "pilot", "provider:messages:no_host"),
])
def test_saved_choices_without_a_host_never_run_the_legacy_provider(data_dir, tmp_path, monkeypatch, saved, mode,
                                                                   want):
    w = World(data_dir, tmp_path, mode=mode, ccfg=UPGRADE_CCFG)
    keys = {"tasks": "boardly", "model": "assistant", "messages": "private-discord"}
    w.choose(**{r: keys[r] if r in saved else None for r in keys})
    built = []
    monkeypatch.setattr(tick, "_make_router", lambda *a, **k: built.append(a) or pytest.fail("legacy router built"))
    kw = {} if "model" in saved else {"judge_router": make_router(ready_script())[0]}   # legacy model where unsaved
    rec = w.run(**kw)                               # the no-agent cron entry: no host
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("held", want, "held")
    assert last_tick(w) == {"decision": "held", "reason": want, "outcome": "held"}
    assert w.legacy_task_reads() == [] and built == [] and w.tg == [] and w.gw.calls == []


def test_shadow_with_only_a_saved_channel_runs_legacy_tasks_and_model_and_sends_nothing(data_dir, tmp_path):
    w = World(data_dir, tmp_path, mode="shadow", ccfg=UPGRADE_CCFG)
    w.choose(tasks=None, model=None)
    r, transport, _ = make_router(ready_script(decision("offer", "todoist:9", "Your legacy todoist item is due today.")))
    rec = w.run(judge_router=r)                     # no host: the channel is refused, shadow needs no channel
    assert (rec["decision"], rec["outcome"]) == ("offer", "prepared")
    assert rec["providers"]["messages"] == "refused:no_host" and w.gw.calls == [] and w.tg == []


# ---------- revocation, staleness and partial inputs ----------

def _revoke_tool(w):
    w.tools.remove(t4.BIND_A)


def _move_model(w):
    w.hcfg["model"]["provider"] = "anthropic"


def _drop_platform(w):
    w.gw.disconnect("discord")


@pytest.mark.parametrize("revoke, want", [(_revoke_tool, "provider:tasks:unavailable"),
                                          (_move_model, "provider:model:unavailable"),
                                          (_drop_platform, "provider:messages:unavailable")])
def test_revoked_in_hermes_refuses_and_never_switches_to_another_option(w, revoke, want):
    w.choose()
    assert w.run(host=w.host())["reason"] == "sent"
    sent, reads, calls = len(w.gw.calls), len(w.read.calls), len(w.llm.calls)
    revoke(w)
    rec = w.run(now=T0 + timedelta(hours=2), host=w.host())
    assert (rec["decision"], rec["reason"]) == ("held", want)
    # listwise, the local desk route and matrix all stay available and are never used in its place
    assert len(w.gw.calls) == sent and len(w.llm.calls) == calls and w.tg == []
    assert all(c["binding"] == t4.BIND_A for c in w.read.calls[reads:])
    assert not any(p == "matrix" for p, *_ in w.gw.calls)


def test_changed_route_behind_the_same_alias_is_stale_not_trusted(w):
    w.choose()
    w.tools[:] = [t4.BIND_B]                                       # "boardly" now points at another tool
    rec = w.run(host=w.host(inventory=lambda: _rebound(w)))
    assert rec["reason"] == "provider:tasks:changed" and w.read.calls == []


def _rebound(w):
    inv = w.inventory()
    inv["tasks"]["boardly"] = Adapter("tasks", "boardly", t4.BIND_B, frozenset({"read"}))
    return inv


def test_disconnect_in_ruby_never_redirects_to_legacy(w, data_dir):
    w.choose()
    provider_setup.disconnect(data_dir, "messages")
    rec = w.run(host=w.host())
    assert rec["providers"]["messages"] == "refused:disconnected"
    assert rec["reason"] == "provider:messages:disconnected" and w.gw.calls == [] and w.tg == []


def test_revocation_between_judgment_and_dispatch_never_sends(w, data_dir):
    w.choose()
    w.llm.hook = lambda: provider_setup.disconnect(data_dir, "messages")   # Ruby-side disconnect mid-tick
    rec = w.run(host=w.host())
    assert rec["decision"] == "offer" and rec["reason"].startswith("send_refused:channel")
    assert w.gw.calls == [] and w.tg == []


def test_hermes_revocation_between_judgment_and_dispatch_never_sends(w):
    w.choose()
    w.llm.hook = lambda: w.gw.disconnect("discord")           # the chosen platform disconnected in Hermes mid-tick
    rec = w.run(host=w.host())
    assert rec["reason"].startswith("send_refused:channel") and w.gw.calls == [] and w.tg == []


def test_model_choice_disconnected_after_resolve_refuses_the_request(w, data_dir):
    w.choose()
    w.read.answers[t4.BIND_A] = doc_a()

    def read(binding, arguments, *, account, timeout):           # Ruby-side disconnect during the snapshot
        provider_setup.disconnect(data_dir, "model")
        return w.read(binding, arguments, account=account, timeout=timeout)
    host = w.host(tasks=pr.TaskHost(read=read, accounts={"boardly": t4.ACCOUNT_A}, mappings={t4.BIND_A: t4.MAP_A}))
    rec = w.run(host=host)
    assert rec["decision"] == "failed" and rec["reason"].startswith("router:error:refused:")
    assert w.llm.calls == [] and w.gw.calls == []


def _no_mapping(w):
    return {"tasks": pr.TaskHost(read=w.read, accounts={"boardly": t4.ACCOUNT_A}, mappings={})}


def _no_account(w):
    return {"tasks": pr.TaskHost(read=w.read, accounts={}, mappings={t4.BIND_A: t4.MAP_A})}


def _wrong_platform(w):
    return {"channels": pr.ChannelHost(gateway=w.gw.capability(),
                                       bindings={"private-discord": channel_binding("matrix", key="private-discord")})}


def _wrong_account(w):
    return {"channels": pr.ChannelHost(gateway=w.gw.capability(),
                                       bindings={"private-discord": channel_binding("discord", account="other-bot")})}


def _raising_inventory(w):
    def boom():
        raise RuntimeError("host down")
    return {"inventory": boom}


@pytest.mark.parametrize("over, want", [
    (lambda w: {"model": None}, "provider:model:host_capability_missing"),
    (lambda w: {"tasks": None}, "provider:tasks:host_capability_missing"),
    (lambda w: {"channels": None}, "provider:messages:host_capability_missing"),
    (_no_mapping, "provider:tasks:mapping_missing"),
    (_no_account, "provider:tasks:account_missing"),
    (_wrong_platform, "provider:messages:binding_mismatch"),
    (_wrong_account, "provider:messages:account_mismatch"),
    (_raising_inventory, "provider:model:inventory_unreadable"),
    (lambda w: {"inventory": lambda: {"tasks": {}}}, "provider:model:inventory_invalid"),
])
def test_partial_host_inputs_refuse_only_safely(w, over, want):
    w.choose()
    rec = w.run(host=w.host(**over(w)))
    assert (rec["decision"], rec["reason"]) == ("held", want)
    assert w.llm.calls == [] and w.gw.calls == [] and w.tg == [] and w.legacy_task_reads() == []


def test_consent_for_another_route_or_a_legacy_router_is_refused(w, data_dir, monkeypatch):
    w.choose()
    w.grant(LOCAL_R)                                             # consent now for "desk", the selection is "assistant"
    assert w.run(host=w.host())["reason"] == "provider:model:consent_mismatch"
    w.grant(CLOUD_R)
    w.router_json(client="llama")                               # a saved model never runs on the legacy router
    monkeypatch.setattr(tick, "_make_router", lambda *a, **k: pytest.fail("legacy router built"))
    assert w.run(host=w.host())["reason"] == "provider:model:router_not_hermes"
    (data_dir / "router.json").unlink()
    assert w.run(host=w.host())["reason"] == "provider:model:router_missing"
    w.router_json()
    r, transport, _ = make_router(ready_script())
    assert w.run(host=w.host(), judge_router=r)["reason"] == "provider:model:injected_router"
    assert w.llm.calls == [] and transport.calls == [] and w.gw.calls == []


@pytest.mark.parametrize("body", [b"{", b'{"schema": "ruby-providers/v1", "choices": {"x": 1}}'])
def test_unreadable_saved_choices_hold_the_tick(w, data_dir, body):
    w.choose()
    p = data_dir / provider_setup.FILE_NAME
    p.write_bytes(body)
    os.chmod(p, 0o600)
    rec = w.run(host=w.host())
    assert (rec["decision"], rec["reason"]) == ("held", "providers_invalid")
    assert w.inventory_calls == 0 and w.read.calls == [] and w.llm.calls == [] and w.gw.calls == []


# ---------- Controls gates and fenced secondary paths ----------

def test_controls_gates_run_before_any_host_capability(w, data_dir):
    w.choose()
    night = et(2026, 12, 15, 3, 0)
    assert w.run(now=night, host=w.host())["decision"] == "off_hours"
    paths.hold_path(data_dir).write_text("hold")
    assert w.run(host=w.host())["reason"] == "HOLD"
    assert w.inventory_calls == 0 and w.read.calls == [] and w.llm.calls == [] and w.gw.calls == []
    paths.hold_path(data_dir).unlink()
    paths.set_mode(data_dir, "shadow", by="t", now=T0)
    rec = w.run(host=w.host())
    assert (rec["decision"], rec["reason"]) == ("offer", "shadow_prepared") and w.gw.calls == []
    assert w.run(now=T0 + timedelta(minutes=5), host=w.host())["decision"] == "interval_not_due"


def test_saved_choices_fence_secondary_surfaces(w, monkeypatch):
    called = []
    monkeypatch.setattr(tick, "_support_step", lambda *a, **k: called.append("support"))
    monkeypatch.setattr(tick.scan_tick, "maybe_run", lambda *a, **k: called.append("scan"))
    r, _, _ = make_router(ready_script())
    w.run(judge_router=r)                                       # legacy: both run
    assert called == ["support", "scan"]
    called.clear()
    w.choose()
    w.run(now=T0 + timedelta(hours=1), host=w.host())
    assert called == []
    assert pr.messages_fenced(w.data) is True and tick.mission_sync(w.data, T0) == {"state": "absent"}


def test_saved_channel_fences_hands_reports_outage_notices_and_mission_delivery(w, monkeypatch):
    from ruby import acting, mission_bridge, mission_issuer, outage
    seen = {}
    monkeypatch.setattr(acting, "collect", lambda conn, data, cfg, now, transport=None: seen.update(acting=cfg["mode"]))
    monkeypatch.setattr(outage, "step", lambda *a, **k: seen.update(outage=k["open_slot"]))
    w.choose(tasks=None)
    w.run(host=w.host())
    assert seen == {"acting": "shadow", "outage": False}       # a due report is recorded shadow, no notice is sent
    synced = []
    monkeypatch.setattr(mission_issuer, "ledger_exists", lambda state: True)
    monkeypatch.setattr(mission_bridge, "sync", lambda *a, **k: synced.append(1) or {})
    monkeypatch.setattr(mission_issuer, "open_ledger", lambda state, create=False: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(mission_issuer, "flush_revocations", lambda conn, root: True)
    monkeypatch.setattr(mission_issuer, "pending_revocations", lambda conn: 0)
    out = tick.mission_sync(w.data, T0)
    assert out["state"] == "deny_only" and out["reason"] == "provider_messages" and synced == []
    provider_setup.disconnect(w.data, "messages")
    assert tick.mission_sync(w.data, T0)["state"] == "deny_only" and synced == []


def test_neutral_task_sources_get_task_time_buckets():
    assert wake.NEUTRAL_TASK_SOURCE.pattern == task_sources.PREFIX_RE.pattern
    rec = {"lane": "personal", "source": LABEL_A, "ref": REF_A, "due": "2026-12-15"}
    assert wake.annotate([rec], T0)[REF_A]["buckets"] == ["task_due_today"]
    assert not wake.is_task_source("task_xyz") and wake.is_task_source("todoist")


# ---------- the real cron entry in a fresh process ----------

def test_no_agent_cron_entry_refuses_saved_choices_in_a_fresh_process(w, data_dir, tmp_path):
    w.choose()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "RUBY_DATA": str(data_dir),
           "RUBY_NOW": T0.isoformat(), "RUBY_NO_NETWORK": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    p = subprocess.run([sys.executable, "-m", "ruby.tick"], cwd=CORE, env=child_env(env), capture_output=True, text=True,
                       timeout=120)
    assert p.returncode == 0 and p.stdout == ""
    assert last_tick(w) == {"decision": "held", "reason": "provider:model:no_host", "outcome": "held"}
    assert w.gw.calls == [] and w.read.calls == []
