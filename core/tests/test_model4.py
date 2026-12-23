"""Beta 6 model4: explicit Hermes model route (local or cloud) through the real Router and the normal judge tick.

Synthetic only: the Hermes LLM facade is a fake with the shape of ``agent.plugin_llm.PluginLlm.complete`` (and, when
HERMES_AGENT_DIR is set, the real facade with an injected caller). No sockets, providers, profiles or credentials.
"""
from __future__ import annotations

import json
import os
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import et
from judge_helpers import MODEL, collectors, decision, task
from missions.test_winjoin_support import assert_owner_only
from router_helpers import FakeClock
from ruby import hermes_model as hm, paths, router as router_mod, store, tick
from ruby.provider_choices import Adapter, discover

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
T0 = et(2026, 11, 23, 9, 0)  # Monday, weekday band
TASK = task(1, "2026-11-23", title="Renew library card")
WORK = task(2, "2026-11-23", lane="work", title="Quarterly planning deck")
OFFER = decision("offer", "todoist:1", "Your library card renewal is due today.")
ACCOUNT = "personal-acct"
PROFILE = "synthetic-profile"
CLOUD = Adapter("model", "assistant", "hosted-route", frozenset({"chat"}), "cloud", "https://api.hosted.example/v1")
LOCAL = Adapter("model", "desk", "desk-route", frozenset({"chat"}), "local", "http://127.0.0.1:8080/v1")
CLOUD_LIMITS = hm.Limits(max_requests_per_day=10, max_tokens_per_day=200_000, max_cost_usd_per_day=1.0,
                         reserve_usd_per_request=0.05)
LOCAL_LIMITS = hm.Limits(max_requests_per_day=10, max_tokens_per_day=200_000)
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
          "properties": {"items": {"type": "array", "maxItems": 3, "items": {"type": "string", "maxLength": 40}}}}
MSGS = [{"role": "system", "content": "Reply with JSON."}, {"role": "user", "content": "invented note"}]
GOOD = {"items": ["alpha"]}


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """No socket may be opened; RUBY_NO_NETWORK is lifted only where a test proves the fake-host green path."""
    def refuse(*a, **k):
        raise AssertionError("real network used")
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)


class FakeLlm:
    """``PluginLlm.complete``-shaped host facade. Records every call; never touches a network."""

    def __init__(self, *replies, provider=None, model=None, cost=0.001, on_call=None):
        self.replies = list(replies) or [GOOD]
        self.provider, self.model, self.cost, self.on_call = provider, model, cost, on_call
        self.calls = []

    def complete(self, messages, *, provider=None, model=None, temperature=None, max_tokens=None, timeout=None,
                 agent_id=None, profile=None, purpose=None, task=None):
        self.calls.append(dict(messages=messages, provider=provider, model=model, temperature=temperature,
                               max_tokens=max_tokens, timeout=timeout, agent_id=agent_id, profile=profile,
                               purpose=purpose, task=task))
        if self.on_call:
            self.on_call()
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, BaseException):
            raise reply
        usage = SimpleNamespace(input_tokens=120, output_tokens=30, total_tokens=150, cost_usd=self.cost)
        return SimpleNamespace(text=reply if isinstance(reply, str) else json.dumps(reply),
                               provider=self.provider or provider, model=self.model or model, agent_id="default",
                               usage=usage, audit={})


def consent(route=CLOUD, *, scopes=("judge",), limits=None, account=ACCOUNT, model=MODEL, profile=PROFILE, sha=None):
    limits = limits or (CLOUD_LIMITS if route.location == "cloud" else LOCAL_LIMITS)
    scopes = frozenset(scopes)
    return hm.Consent(route, account, model, profile, scopes, limits,
                      sha or hm.disclosure_sha256(route, account, model, profile, scopes, limits))


def inventory(*adapters):
    return discover(registry=None, gateway=None, model_routes={a.binding: a.location for a in adapters},
                    adapters=list(adapters))


def binding(route=CLOUD, *, llm=None, adapters=None, current=lambda: True, ledger=None, **ckw):
    adapters = (route,) if adapters is None else adapters
    return hm.HermesModel(consent=consent(route, **ckw), profile=PROFILE, llm=llm or FakeLlm(),
                          inventory=lambda: inventory(*adapters), choice_current=current,
                          ledger=ledger if ledger is not None else hm.MemoryLedger())


def hcfg(route=CLOUD, **over):
    return {"schema": "ruby-router/v1", "client": "hermes", "model": MODEL,
            "hermes": {"route": route.key, "account": ACCOUNT}, "poll_interval_s": 5, **over}


def make(route=CLOUD, *, gpu_lease=None, cfg=None, **bkw):
    clock = FakeClock()
    b = binding(route, **bkw)
    r = router_mod.Router(cfg or hcfg(route), hermes=b, clock=clock.monotonic, sleep=clock.sleep, gpu_lease=gpu_lease)
    return r, b, clock


# ---------- configuration: explicit, no URL, no credential, never a loopback client turned remote ----------

def test_hermes_client_requires_injected_binding_and_matching_explicit_choice():
    with pytest.raises(router_mod.ConfigError):
        router_mod.Router(hcfg())                                   # router.json alone never reaches a model
    for over in ({"model": "other-model"}, {"hermes": {"route": "other", "account": ACCOUNT}},
                 {"hermes": {"route": CLOUD.key, "account": "other-acct"}}):
        with pytest.raises(router_mod.ConfigError):
            router_mod.Router({**hcfg(), **over}, hermes=binding())
    for bad in (None, {}, {"route": CLOUD.key}, {"route": CLOUD.key, "account": ACCOUNT, "url": "x"},
                {"route": "Bad Route", "account": ACCOUNT}):
        with pytest.raises(router_mod.ConfigError):
            router_mod.parse_config({**hcfg(), "hermes": bad})


@pytest.mark.parametrize("over", [
    {"base_url": "http://127.0.0.1:9999"}, {"base_url": "https://models.example.invalid"},
    {"allowed_hosts": ["10.0.0.2"]}, {"api_key_env": "HERMES_PROVIDER_X_API_KEY"},
    {"fallbacks": [{"label": "b", "base_url": "http://127.0.0.1:9", "model": "m"}]},
    {"context_limit_tokens": 4096}, {"gpu_lease_path": "/tmp/lease"}, {"top_k": 5}, {"enable_thinking": True},
    {"allow_load_when_idle": True}, {"slots_path": "/slots2"},
])
def test_hermes_config_refuses_urls_credentials_fallbacks_and_llama_knobs(over):
    with pytest.raises(router_mod.ConfigError):
        router_mod.parse_config(hcfg(**over))


def test_existing_loopback_clients_cannot_be_given_a_hermes_route():
    for cfg in ({"model": MODEL}, {"client": "openai-local", "base_url": "http://127.0.0.1:1234", "model": MODEL}):
        with pytest.raises(router_mod.ConfigError):
            router_mod.Router(cfg, hermes=binding())
        with pytest.raises(router_mod.ConfigError):
            router_mod.parse_config({**cfg, "hermes": {"route": CLOUD.key, "account": ACCOUNT}})
    with pytest.raises(router_mod.ConfigError):
        router_mod.Router(hcfg(), hermes=binding(), transport=lambda *a, **k: (200, {}))
    with pytest.raises(router_mod.ConfigError):
        router_mod.Router(hcfg(), hermes=binding(), local_transport=lambda *a, **k: (200, b"{}"))


def test_consent_must_match_disclosure_profile_and_location_rules():
    with pytest.raises(ValueError, match="disclosure"):
        consent(sha="0" * 64).check()
    with pytest.raises(ValueError, match="disclosure"):     # a changed limit changes the disclosure
        c = consent()
        hm.Consent(c.route, c.account, c.model, c.profile, c.scopes,
                   hm.Limits(99, 200_000, 1.0, 0.05), c.disclosure_sha256).check()
    with pytest.raises(ValueError):
        consent(CLOUD, limits=hm.Limits(10, 1000)).check()   # cloud needs a cost cap and reserve
    with pytest.raises(ValueError):
        consent(LOCAL, limits=hm.Limits(10, 1000, 1.0, 0.1)).check()
    with pytest.raises(ValueError):
        consent(scopes=("judge", "everything")).check()
    with pytest.raises(ValueError, match="profile"):
        hm.HermesModel(consent=consent(), profile="another-profile", llm=FakeLlm(), inventory=dict,
                       choice_current=lambda: True, ledger=hm.MemoryLedger())
    text = hm.disclosure(CLOUD, ACCOUNT, MODEL, PROFILE, {"judge"}, CLOUD_LIMITS)
    assert "cloud" in text and "1.00 USD" in text and "WORK" in text and "No other model" in text


# ---------- the actual pathway ----------

def test_cloud_route_sends_only_route_account_and_model_ids_through_the_host():
    r, b, _ = make(CLOUD)
    res = r.complete(MSGS, SCHEMA, deadline_s=60, purpose="judge", restricted=False, transport_retries=1)
    assert (res.outcome, res.data, res.model) == ("ok", GOOD, MODEL)
    (call,) = b.llm.calls
    assert call["provider"] == "hosted-route" and call["model"] == MODEL and call["profile"] is None   # privacy10: the label is never sent
    assert call["purpose"] == "ruby:judge" and call["max_tokens"] == r.cfg["max_tokens"]
    assert 0 < call["timeout"] <= r.cfg["total_timeout_s"] and call["messages"] == MSGS
    assert "http" not in json.dumps({k: v for k, v in call.items() if k != "messages"})
    assert (res.tokens_in, res.tokens_out) == (120, 30)
    assert res.sampler["client"] == "hermes" and res.sampler["location"] == "cloud"
    assert ACCOUNT not in json.dumps(res.record())
    assert b.ledger.usage(b.consent.key, b.day()) == {"requests": 1, "tokens": 150, "cost": 0.001}


def test_cloud_route_needs_no_gpu_lease_slot_or_idle_poll():
    r, b, _ = make(CLOUD, gpu_lease=lambda: True)
    assert r.wait_available(0).outcome == "ok"
    assert r.complete(MSGS, SCHEMA, deadline_s=0, purpose="judge", restricted=False).outcome == "ok"
    assert len(b.llm.calls) == 1


def test_local_route_waits_on_the_gpu_lease_and_never_calls_while_held():
    r, b, clock = make(LOCAL, gpu_lease=lambda: True)
    res = r.complete(MSGS, SCHEMA, deadline_s=20, purpose="judge")
    assert (res.outcome, res.wait_reason) == ("busy_timeout", "gpu_lease") and b.llm.calls == []
    assert clock.sleeps
    r2, b2, _ = make(LOCAL)
    assert r2.complete(MSGS, SCHEMA, deadline_s=20, purpose="judge").outcome == "ok"   # restricted allowed locally
    assert b2.llm.calls[0]["provider"] == "desk-route"


def test_idle_dependent_gates_stay_closed_unless_dream_is_explicitly_permitted():
    for route in (CLOUD, LOCAL):
        r, b, _ = make(route)
        res = r.wait_ready(30)
        assert (res.outcome, res.error) == ("busy_timeout", "idle_unprovable") and b.llm.calls == []
        assert r.complete(MSGS, SCHEMA, deadline_s=30, purpose="dream", restricted=False).error == "refused:scope"
        r, b, _ = make(route, scopes=("judge", "dream"))
        assert r.wait_ready(30).outcome == "ok"
    r, b, _ = make(CLOUD, scopes=("judge", "dream"))
    assert r.complete(MSGS, SCHEMA, deadline_s=30).error == "refused:scope_missing"   # direct callers name no scope
    assert b.llm.calls == []


@pytest.mark.parametrize("case,code", [
    ("no_network", "no_network"), ("revoked", "revoked"), ("revoked_check_raises", "revoked"),
    ("route_removed", "route_unavailable"), ("route_moved_local", "route_unavailable"),
    ("route_rebound", "route_unavailable"), ("privacy_default", "privacy_excluded"),
    ("privacy_work", "privacy_excluded"), ("bad_messages", "messages_invalid"),
])
def test_refusals_happen_before_any_host_call(monkeypatch, case, code):
    kw, ckw = {}, {"restricted": False}
    if case == "no_network":
        monkeypatch.setenv("RUBY_NO_NETWORK", "1")
    elif case == "revoked":
        kw["current"] = lambda: False
    elif case == "revoked_check_raises":
        kw["current"] = lambda: 1 / 0
    elif case == "route_removed":
        kw["adapters"] = ()
    elif case == "route_moved_local":
        kw["adapters"] = (Adapter("model", CLOUD.key, CLOUD.binding, CLOUD.features, "local", CLOUD.endpoint),)
    elif case == "route_rebound":
        kw["adapters"] = (Adapter("model", CLOUD.key, "other-route", CLOUD.features, "cloud", CLOUD.endpoint),)
    elif case == "privacy_default":
        ckw = {}
    elif case == "privacy_work":
        ckw = {"restricted": True}
    r, b, _ = make(CLOUD, **kw)
    msgs = [{"role": "tool", "content": "x"}] if case == "bad_messages" else MSGS
    res = r.complete(msgs, SCHEMA, deadline_s=30, purpose="judge", **ckw)
    assert (res.outcome, res.error, res.data) == ("error", f"refused:{code}", None)
    assert b.llm.calls == [] and b.ledger.usage(b.consent.key, b.day())["requests"] == 0


def test_local_consent_never_becomes_cloud_without_a_new_choice():
    moved = Adapter("model", LOCAL.key, LOCAL.binding, LOCAL.features, "cloud", LOCAL.endpoint)
    r, b, _ = make(LOCAL, adapters=(moved,))
    assert r.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge").error == "refused:route_unavailable"
    assert b.llm.calls == []


@pytest.mark.parametrize("limits,code", [
    (hm.Limits(1, 200_000, 1.0, 0.05), "quota_requests"),
    (hm.Limits(10, 1200, 1.0, 0.05), "quota_tokens"),
    (hm.Limits(10, 200_000, 0.06, 0.05), "quota_cost"),
])
def test_quota_and_cost_limits_refuse_the_next_request(limits, code):
    r, b, _ = make(CLOUD, limits=limits, llm=FakeLlm(cost=None))
    first = r.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", restricted=False)
    assert first.outcome == "ok"
    second = r.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", restricted=False)
    assert second.error == f"refused:{code}" and len(b.llm.calls) == 1


def test_revocation_during_the_call_discards_the_answer():
    state = {"on": True}
    llm = FakeLlm(on_call=lambda: state.update(on=False))
    r, b, _ = make(CLOUD, llm=llm, current=lambda: state["on"])
    res = r.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", restricted=False)
    assert (res.outcome, res.error, res.data) == ("error", "refused:revoked_during_call", None)
    assert r.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", restricted=False).error == "refused:revoked"
    assert len(llm.calls) == 1


@pytest.mark.parametrize("llm", [FakeLlm(model="other-model"), FakeLlm(provider="fallback-route")])
def test_host_side_fallback_is_detected_and_never_used(llm):
    r, _, _ = make(CLOUD, llm=llm)
    res = r.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", restricted=False)
    assert (res.outcome, res.error, res.data) == ("error", "refused:attribution_mismatch", None)


@pytest.mark.parametrize("exc,outcome,error", [
    (PermissionError("synthetic host detail"), "error", "refused:host_denied"),
    (TimeoutError(), "timeout", "host_timeout"),
    (ConnectionResetError(), "error", "host:ConnectionResetError"),
])
def test_host_errors_are_final_and_never_resent(exc, outcome, error):
    llm = FakeLlm(exc)
    r, _, _ = make(CLOUD, llm=llm)
    res = r.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", restricted=False, transport_retries=1)
    assert (res.outcome, res.error) == (outcome, error) and len(llm.calls) == 1
    assert "synthetic host detail" not in json.dumps(res.record())


@pytest.mark.parametrize("reply,error", [("not json", "unparseable"), ({"items": "x"}, "schema:1"),
                                         ("x" * 300_000, "response_too_large")],
                         ids=["unparseable", "schema", "too_large"])   # short ids: pytest puts the id in an env var
def test_invalid_host_output_is_an_outcome_not_data(reply, error):
    r, _, _ = make(CLOUD, llm=FakeLlm(reply))
    res = r.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", restricted=False)
    assert (res.outcome, res.error, res.data) == ("invalid_output", error, None)


def test_file_ledger_is_durable_private_and_fails_closed(tmp_path):
    path = tmp_path / "hermes-ledger.json"
    limits = hm.Limits(1, 200_000, 1.0, 0.05)
    r, b, _ = make(CLOUD, limits=limits, ledger=hm.FileLedger(path))
    assert r.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", restricted=False).outcome == "ok"
    assert_owner_only(path, directory=False)          # POSIX 0o600; Windows owner + every DACL allow entry
    r2, b2, _ = make(CLOUD, limits=limits, ledger=hm.FileLedger(path))   # a later tick process
    assert r2.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", restricted=False).error == "refused:quota_requests"
    path.write_text("{broken")
    r3, b3, _ = make(CLOUD, limits=hm.Limits(5, 200_000, 1.0, 0.05), ledger=hm.FileLedger(path))
    assert r3.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", restricted=False).error == \
        "refused:ledger_unreadable"
    assert b2.llm.calls == [] and b3.llm.calls == [] and path.read_text() == "{broken"


def test_real_hermes_plugin_llm_facade_contract():
    agent_dir = os.environ.get("HERMES_AGENT_DIR")
    if not agent_dir or not (Path(agent_dir) / "agent" / "plugin_llm.py").is_file():
        pytest.skip("HERMES_AGENT_DIR not set")
    if agent_dir not in sys.path:
        sys.path.append(agent_dir)
    plugin_llm = pytest.importorskip("agent.plugin_llm")
    seen = []

    def caller(**kw):
        seen.append(kw)
        msg = SimpleNamespace(content=json.dumps(GOOD))
        resp = SimpleNamespace(choices=[SimpleNamespace(message=msg)], model=kw["model_override"],
                               usage=SimpleNamespace(prompt_tokens=40, completion_tokens=8))
        return kw["provider_override"], kw["model_override"], resp

    trusted = plugin_llm._TrustPolicy(plugin_id="ruby", allow_provider_override=True,
                                      allowed_providers=frozenset({"hosted-route"}), allow_model_override=True,
                                      allowed_models=frozenset({MODEL.lower()}))   # privacy10: no profile trust
    llm = plugin_llm.make_plugin_llm_for_test(plugin_id="ruby", policy=trusted, sync_caller=caller)
    r, _, _ = make(CLOUD, llm=llm)
    res = r.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", restricted=False)
    assert (res.outcome, res.data, res.tokens_in, res.tokens_out) == ("ok", GOOD, 40, 8)
    assert seen[0]["provider_override"] == "hosted-route" and seen[0]["profile_override"] is None
    untrusted = plugin_llm.make_plugin_llm_for_test(plugin_id="ruby", policy=plugin_llm._TrustPolicy("ruby"),
                                                    sync_caller=caller)
    r, _, _ = make(CLOUD, llm=untrusted)
    assert r.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", restricted=False).error == "refused:host_denied"
    assert len(seen) == 1


# ---------- the normal decision pathway: tick -> judge_tick -> judge -> Router -> fake Hermes host ----------

@pytest.fixture
def setup(data_dir):
    def _setup(route=CLOUD):
        (data_dir / "collectors.json").write_text(json.dumps(CCFG))
        (data_dir / "router.json").write_text(json.dumps(hcfg(route)))
        (data_dir / "config.json").write_text(json.dumps({"mode": "shadow", "ramp": "week1"}))
        paths.set_mode(data_dir, "shadow", by="test", now=T0)
        return data_dir
    return _setup


def rows(data_dir, sql):
    conn = store.open_store(data_dir)
    try:
        return [dict(r) for r in conn.execute(sql)]
    finally:
        conn.close()


def run_tick(route, records, llm, gpu_lease=None, **bkw):
    r, b, clock = make(route, llm=llm, gpu_lease=gpu_lease, **bkw)
    rec = tick.run(now=T0, collectors=collectors(records), judge_router=r, clock=clock.monotonic)
    return rec, b


@pytest.mark.parametrize("route", [CLOUD, LOCAL])
def test_tick_judges_through_the_chosen_hermes_route_and_prepares_the_offer(setup, route):
    data = setup(route)
    llm = FakeLlm(OFFER)
    rec, b = run_tick(route, {"todoist": [TASK]}, llm, gpu_lease=(lambda: True) if route is CLOUD else None)
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "shadow_prepared", "prepared")
    (call,) = llm.calls
    assert call["provider"] == route.binding and call["model"] == MODEL and call["purpose"] == "ruby:judge"
    assert "Renew library card" in call["messages"][-1]["content"]
    offer = rows(data, "SELECT item_ref, shadow, text FROM offers")
    assert offer == [{"item_ref": "todoist:1", "shadow": 1, "text": OFFER["text"]}]
    assert rows(data, "SELECT sampler FROM ticks ORDER BY id DESC LIMIT 1")[0]["sampler"].count(route.location)


def test_tick_never_sends_work_or_local_only_content_to_the_cloud(setup):
    """Issue #3: the WORK item is left out of the cloud request and the rest is judged."""
    setup(CLOUD)
    llm = FakeLlm(OFFER)
    rec, _ = run_tick(CLOUD, {"todoist": [TASK, WORK]}, llm)
    assert (rec["decision"], rec["reason"]) == ("offer", "shadow_prepared")
    assert len(llm.calls) == 1 and "Quarterly planning deck" not in json.dumps(llm.calls[0]["messages"])


def test_tick_on_the_reviewed_local_route_still_shows_work_content(setup):
    """Split from the test above (issue #3): that tick now uses the slot, so the local one needs its own store."""
    local = FakeLlm(OFFER)
    setup(LOCAL)
    rec, _ = run_tick(LOCAL, {"todoist": [TASK, WORK]}, local)
    assert len(local.calls) == 1 and "Quarterly planning deck" in local.calls[0]["messages"][-1]["content"]


def test_tick_with_revoked_choice_or_no_network_makes_no_request(setup, monkeypatch):
    setup(CLOUD)
    llm = FakeLlm(OFFER)
    rec, _ = run_tick(CLOUD, {"todoist": [TASK]}, llm, current=lambda: False)
    assert (rec["decision"], rec["reason"]) == ("failed", "router:error:refused:revoked") and llm.calls == []
    monkeypatch.setenv("RUBY_NO_NETWORK", "1")
    rec, _ = run_tick(CLOUD, {"todoist": [TASK]}, llm)
    assert (rec["decision"], rec["reason"]) == ("failed", "router:error:refused:no_network") and llm.calls == []


def test_unwired_hermes_router_json_fails_closed_as_config_invalid(setup):
    setup(CLOUD)
    rec = tick.run(now=T0, collectors=collectors({"todoist": [TASK]}))
    assert (rec["decision"], rec["reason"]) == ("held", "config_invalid")
