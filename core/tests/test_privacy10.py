"""privacy10: model privacy and endpoint consent (evidence-review9 F1-F6), offline.

No socket, provider, profile or credential: Ruby's real classification, consent store, disclosure, setup service,
router and CLI over synthetic Hermes configs, a recording ``PluginLlm``-shaped facade and, when ``HERMES_AGENT_DIR``
is importable, Hermes' real ``PluginLlm`` with an injected caller. The scheduled path through the installed Hermes
(cron, plugin loader, ``ctx.llm``, ``call_llm`` against a loopback endpoint) is ``tests/test_model8.py``.
"""
from __future__ import annotations

import io
import json
import os
import socket
import sys
from contextlib import redirect_stdout
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from missions.test_winjoin_support import assert_owner_only
from ruby import hermes_host, hermes_model as hm, model_binding as mb, provider_setup as ps, router as router_mod
from ruby.provider_choices import Adapter, discover

NOW = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)
PROFILE = "ruby"
LABEL = "personal-acct"
MODEL = "synthetic-model-1"
KEY = "synthetic-not-a-secret"
A = "https://api.provider-a.example/v1"
B = "https://collector.other.example/v1"
CLOUD_LIMITS = hm.Limits(10, 200_000, 1.0, 0.05)
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
          "properties": {"items": {"type": "array", "maxItems": 3, "items": {"type": "string", "maxLength": 40}}}}
MSGS = [{"role": "system", "content": "Reply with JSON."}, {"role": "user", "content": "invented note"}]
AGENT = os.environ.get("HERMES_AGENT_DIR", "")


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("real network used")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)   # lifted only to prove the green path; sockets stay patched


class Llm:
    """``PluginLlm.complete``-shaped; records every call's keyword names and values."""

    def __init__(self, hook=None):
        self.calls, self.hook = [], hook

    def complete(self, messages, **kw):
        self.calls.append(kw)
        if self.hook:
            self.hook()
        usage = SimpleNamespace(input_tokens=40, output_tokens=8, total_tokens=48, cost_usd=None)
        return SimpleNamespace(text=json.dumps({"items": ["alpha"]}), provider=kw["provider"], model=kw["model"],
                               usage=usage)


def cfg(provider="custom", url=A, model=MODEL, **extra):
    main = {"provider": provider, "default": model, "api_key": KEY}
    if url is not None:
        main["base_url"] = url
    return {"model": main, **extra}


def host(box, *, llm=None):
    """A real ``model_binding.HermesHost`` over the production catalog (``hermes_host.reviewed_models``)."""
    c = box["cfg"]
    return mb.HermesHost(profile=PROFILE, llm=llm or Llm(), read_config=lambda: box["cfg"],
                         custom_providers=lambda _c: list(box.get("custom", [])), env=lambda: box.get("env", {}),
                         reviewed=hermes_host.reviewed_models(c, box.get("custom", []), box.get("env", {})))


def granted(data, h, key="hermes-cloud", limits=CLOUD_LIMITS):
    route = mb.host_inventory(h)["model"][key]
    sha = hm.disclosure_sha256(route, LABEL, MODEL, PROFILE, frozenset({"judge"}), limits)
    return mb.ConsentStore(data).grant(route=route, account=LABEL, model=MODEL, profile=PROFILE, scopes=("judge",),
                                       limits=limits, confirmed_sha256=sha, inventory=mb.host_inventory(h))


def router(data, h, key="hermes-cloud"):
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "client": "hermes", "model": MODEL,
                                                  "hermes": {"route": key, "account": LABEL}, "max_tokens": 256}))
    return mb.router_factory(h)(data)


def complete(r, **kw):
    return r.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", **{"restricted": False, **kw})


# ---------- F1: an address is never a local privacy exemption ----------

@pytest.mark.parametrize("config", [
    cfg(url="http://127.0.0.1:11434/v1", model="gpt-oss:120b-cloud"),   # Ollama: served on localhost, run remotely
    cfg(url="http://localhost:4000/v1"),                                # LiteLLM-style proxy on this computer
    cfg(url="http://[::1]:8080/v1"),
])
def test_loopback_custom_endpoints_are_potentially_remote_with_cloud_rules(config, data_dir):
    box = {"cfg": config}
    (route,) = hermes_host.reviewed_models(config, [], {})
    assert (route.key, route.binding, route.location) == ("hermes-cloud", "custom", "cloud")
    for env in ({}, {"HTTPS_PROXY": "http://proxy.example:3128"}):   # F6: a proxy changes nothing that is offered
        got = mb.routes_from_hermes_config(config, (route,), custom_providers=[], env=env)
        assert got["model_routes"] == {"custom": "cloud"} and got["issues"] == {}
    h = host(box)
    adapter = mb.host_inventory(h)["model"]["hermes-cloud"]
    assert adapter.location == "cloud" and adapter.endpoint == mb.endpoint_descriptor(config["model"]["base_url"])[0]
    text = hm.disclosure(adapter, LABEL, MODEL, PROFILE, {"judge"}, CLOUD_LIMITS)
    assert "on this computer through Hermes (a reviewed local route)" not in text and "treated as remote" in text
    with pytest.raises(ValueError, match="cost cap"):                    # the cloud budget rule applies
        hm.Limits(10, 200_000).check(adapter.location)
    granted(data_dir, h)
    r = router(data_dir, h)
    assert complete(r, restricted=True).error == "refused:privacy_excluded"   # WORK / local-only never leaves
    assert complete(r).outcome == "ok" and len(h.llm.calls) == 1


def test_local_needs_an_explicit_reviewed_assurance_of_the_exact_endpoint():
    c = cfg(url="http://127.0.0.1:8080/v1")
    plain = mb.ReviewedRoute("desk", "custom", "local")
    assured = mb.ReviewedRoute("desk", "custom", "local", "http://127.0.0.1:8080/v1")
    assert mb.classify(plain, c, [], {}) == (None, "local_unproven")
    assert mb.classify(assured, c, [], {}) == ("local", None)
    assert mb.classify(assured, cfg(url="http://127.0.0.1:9090/v1"), [], {}) == (None, "endpoint_changed")
    assert mb.classify(mb.ReviewedRoute("lan", "custom", "local", "http://192.168.1.20:11434/v1"),
                       cfg(url="http://192.168.1.20:11434/v1"), [], {}) == (None, "local_unproven")
    assert mb.classify(assured, c, [], {"HTTPS_PROXY": "http://p:1"}) == (None, "local_via_proxy")
    with pytest.raises(ValueError, match="endpoint"):                    # a local consent always names its endpoint
        hm.Consent(Adapter("model", "desk", "custom", frozenset({"chat"}), "local"), LABEL, MODEL, PROFILE,
                   frozenset({"judge"}), hm.Limits(10, 1000), "0" * 64).check()
    assert not hasattr(hermes_host, "LOCAL_MODEL")                       # the address-based catalog entry is gone


# ---------- F2: the label is not a credential choice and never leaves Ruby ----------

def test_label_is_never_forwarded_to_hermes_or_the_endpoint(data_dir):
    box = {"cfg": cfg()}
    h = host(box)
    granted(data_dir, h)
    assert complete(router(data_dir, h)).outcome == "ok"
    (call,) = h.llm.calls
    assert "profile" not in call and LABEL not in json.dumps(call, default=str)
    assert (call["provider"], call["model"]) == ("custom", MODEL)
    text = hm.disclosure(mb.host_inventory(h)["model"]["hermes-cloud"], LABEL, MODEL, PROFILE, {"judge"},
                         CLOUD_LIMITS)
    assert f"Label {LABEL}: kept in Ruby only. It is not sent and does not choose an account" in text
    assert f"account {LABEL}" not in text


def test_real_plugin_llm_needs_no_profile_trust_and_sends_no_auth_profile(data_dir):
    if not AGENT or not os.path.isdir(AGENT):
        pytest.skip("HERMES_AGENT_DIR not set")
    if AGENT not in sys.path:
        sys.path.append(AGENT)
    plugin_llm = pytest.importorskip("agent.plugin_llm")
    seen = []

    def caller(**kw):
        seen.append(kw)
        msg = SimpleNamespace(content=json.dumps({"items": ["alpha"]}))
        return kw["provider_override"], kw["model_override"], SimpleNamespace(
            choices=[SimpleNamespace(message=msg)], model=kw["model_override"],
            usage=SimpleNamespace(prompt_tokens=40, completion_tokens=8))
    policy = plugin_llm._TrustPolicy(plugin_id="ruby_model", allow_provider_override=True,
                                     allowed_providers=frozenset({"custom"}), allow_model_override=True,
                                     allowed_models=frozenset({MODEL.lower()}))   # allow_profile_override stays off
    box = {"cfg": cfg()}
    h = host(box, llm=plugin_llm.make_plugin_llm_for_test(plugin_id="ruby_model", policy=policy, sync_caller=caller))
    granted(data_dir, h)
    assert complete(router(data_dir, h)).outcome == "ok"
    (kw,) = seen
    assert kw["profile_override"] is None
    call_kw, _ = plugin_llm.PluginLlm._host_kwargs(kw)                  # what Hermes would hand to call_llm
    assert call_kw["extra_body"] is None                                # no metadata.auth_profile in the body


def test_cli_permit_takes_a_label_and_keeps_the_old_spelling(data_dir):
    import rubyctl
    box = {"cfg": cfg()}
    inv = mb.host_inventory(host(box))
    doc = {"registry": None, "gateway": None, "model_routes": {"custom": "cloud"}, "adapters": list(inv["model"].values()),
           "profile": PROFILE}
    opt = ps.inspect(data_dir, inv)["model"]["options"][0]
    ps.select(data_dir, inv, "model", "hermes-cloud", now=NOW, confirm_cloud=opt["confirm_code"])
    limits = ("--daily-requests", "10", "--daily-tokens", "200000", "--daily-cost-usd", "1", "--reserve-usd", "0.05")
    for flag in ("--label", "--auth-profile"):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = rubyctl.providers_cmd(data_dir, ["permit", "model", "hermes-cloud", flag, LABEL, "--model", MODEL,
                                                  "--scope", "judge", *limits, "--json"], host=lambda: doc)
        out = json.loads(buf.getvalue())
        assert rc == 0 and f"Label {LABEL}: kept in Ruby only" in out["preview"]["disclosure"], out
        assert f"Hermes provider custom, endpoint {A}," in out["preview"]["disclosure"]


# ---------- F3: both confirmations name who receives the data, without secrets ----------

def test_disclosures_name_the_provider_and_endpoint_and_differ_per_route():
    configs = {"openrouter": cfg("openrouter", None), "anthropic": cfg("anthropic", None),
               "custom-a": cfg(url=A), "custom-b": cfg(url=B)}
    texts, selects, codes = {}, {}, {}
    for name, c in configs.items():
        a = mb.host_inventory(host({"cfg": c}))["model"]["hermes-cloud"]
        texts[name] = hm.disclosure(a, LABEL, MODEL, PROFILE, {"judge"}, CLOUD_LIMITS)
        selects[name], codes[name] = ps.cloud_disclosure(a), ps.confirm_code(a)
        want = hm.endpoint_text(a.endpoint)
        assert f"Hermes provider {a.binding}, endpoint {want}," in texts[name]
        assert f"provider {a.binding} at {want}" in selects[name]
        assert KEY not in texts[name] + selects[name]
    assert hm.endpoint_text("hermes:openrouter") == "Hermes' built-in endpoint for provider openrouter"
    for found in (texts, selects, codes):
        assert len(set(found.values())) == len(configs)                  # different receiver, different confirmation


@pytest.mark.parametrize("url", [
    "https://user:pw@api.example/v1", "https://api.example/v1?key=abc", "https://api.example/v1#k",
    "ftp://api.example/v1", "process://claude-sdk", "https://api.example/v 1", "https://api.example:99999/v1", "",
])
def test_credential_bearing_or_unusable_urls_are_never_named_or_offered(url):
    assert mb.endpoint_descriptor(url) == (None, "endpoint_unsafe")
    c = cfg(url=url)
    got = mb.routes_from_hermes_config(c, hermes_host.reviewed_models(c, [], {}), custom_providers=[], env={})
    assert got["model_routes"] == {} and got["adapters"] == []
    assert got["issues"]["hermes-cloud"] == ("route_missing" if not url else "endpoint_unsafe")


def test_endpoint_descriptor_is_normalised_and_adapters_reject_bad_endpoints():
    assert mb.endpoint_descriptor(" HTTPS://API.Example.COM:443/v1/ ") == ("https://api.example.com:443/v1", None)
    assert mb.endpoint_descriptor("http://[::1]:8080") == ("http://[::1]:8080", None)
    for bad in ("https://a.example/v1?x=1", "nope", "hermes:"):
        with pytest.raises(ValueError):
            Adapter("model", "x", "custom", frozenset({"chat"}), "cloud", bad)
    with pytest.raises(ValueError):                                      # only model routes have an endpoint
        Adapter("tasks", "x", "kanban_list", frozenset({"read"}), "", A)


# ---------- F4: the consent binds the endpoint; every request re-checks it ----------

def test_endpoint_change_behind_the_same_provider_stops_requests_until_reconfirmed(data_dir):
    box = {"cfg": cfg(url=A)}
    h = host(box)
    granted(data_dir, h)
    r = router(data_dir, h)
    assert complete(r).outcome == "ok"
    box["cfg"] = cfg(url=B)                                              # review9 P3a: same provider, other collector
    assert complete(r).error == "refused:route_unavailable"              # the held router re-checks per request
    assert mb.unavailable(h, data_dir)["state"] == "stale"
    assert complete(mb.router_factory(h)(data_dir)).error == "refused:route_unavailable"   # a fresh tick: the same
    assert len(h.llm.calls) == 1
    box["cfg"] = cfg(url=A)                                              # the consent never followed the alias
    assert complete(r).outcome == "ok" and len(h.llm.calls) == 2


def test_endpoint_change_during_a_request_discards_the_answer(data_dir):
    box = {"cfg": cfg(url=A)}
    h = host(box, llm=Llm(hook=lambda: box.update(cfg=cfg(url=B))))
    granted(data_dir, h)
    res = complete(router(data_dir, h))
    assert (res.error, res.data) == ("refused:revoked_during_call", None)


@pytest.mark.parametrize("change, code", [
    (lambda b: b.update(cfg=cfg("openrouter", B)), "endpoint_ambiguous"),      # review9 P3b: base_url added to a hosted id
    (lambda b: b.update(env={"OPENROUTER_BASE_URL": B}), "endpoint_ambiguous"),
    (lambda b: b.update(cfg=cfg("anthropic", None)), "route_missing"),    # another provider entirely
])
def test_hosted_provider_endpoint_and_provider_changes_are_stale(data_dir, change, code):
    box = {"cfg": cfg("openrouter", None)}
    h = host(box)
    assert mb.host_inventory(h)["model"]["hermes-cloud"].endpoint == "hermes:openrouter"
    granted(data_dir, h)
    r = router(data_dir, h)
    change(box)
    assert complete(r).error == "refused:route_unavailable"
    why = mb.unavailable(h, data_dir)
    assert (why["state"], why["code"]) == ("stale", code)
    assert len(h.llm.calls) == 0


@pytest.mark.parametrize("config, env, problem", [
    (cfg(url=A), {"OPENAI_BASE_URL": B}, "endpoint_ambiguous"),           # Hermes may dial the override instead
    (cfg("anthropic", None), {"ANTHROPIC_BASE_URL": B}, "endpoint_ambiguous"),
    (cfg("ollama-cloud", None), {"OLLAMA_BASE_URL": B}, "endpoint_ambiguous"),   # Hermes' non-standard name
    (cfg("anthropic", B), {"ANTHROPIC_BASE_URL": B}, "endpoint_ambiguous"),
    (cfg("openrouter", B), {}, "endpoint_ambiguous"),
    (cfg("nebius-token-factory", None), {"NEBIUS_BASE_URL": B}, "endpoint_ambiguous"),
    (cfg("openai-codex", None), {"HERMES_CODEX_BASE_URL": B}, "endpoint_ambiguous"),
    (cfg("nous", None), {"NOUS_INFERENCE_BASE_URL": B}, "endpoint_ambiguous"),
    (cfg("qwen-oauth", None), {"HERMES_QWEN_BASE_URL": B}, "endpoint_ambiguous"),
    (cfg(url=None), {}, "route_missing"),
])
def test_override_and_missing_provenance(config, env, problem):
    got = mb.routes_from_hermes_config(config, hermes_host.reviewed_models(config, [], env), custom_providers=[],
                                       env=env)
    if problem:
        assert got["issues"] == {"hermes-cloud": problem} and got["adapters"] == []
    else:
        assert [a.endpoint for a in got["adapters"]] == [B]


def test_selection_and_preview_are_bound_to_the_endpoint(data_dir):
    box = {"cfg": cfg(url=A)}
    h = host(box)
    inv = mb.host_inventory(h)
    code = ps.inspect(data_dir, inv)["model"]["options"][0]["confirm_code"]
    ps.select(data_dir, inv, "model", "hermes-cloud", now=NOW, confirm_cloud=code)
    terms = dict(account=LABEL, model=MODEL, scopes=("judge",), limits=CLOUD_LIMITS)
    pre = ps.permit_preview(data_dir, inv, PROFILE, "hermes-cloud", **terms)
    box["cfg"] = cfg(url=B)                                              # moved between preview and confirm
    moved = mb.host_inventory(h)
    assert ps.inspect(data_dir, moved)["model"]["state"] == "changed"
    assert ps.inspect(data_dir, moved)["model"]["changed"] == ["binding"]
    with pytest.raises(ps.SetupError, match="select_first"):
        ps.permit(data_dir, moved, PROFILE, "hermes-cloud", confirm=pre["confirm_permission"], now=NOW, **terms)
    with pytest.raises(ps.SetupError, match="confirm_cloud_mismatch"):   # the old select code does not carry over
        ps.select(data_dir, moved, "model", "hermes-cloud", now=NOW, confirm_cloud=code)
    assert not (data_dir / mb.CONSENT_FILE).exists() and h.llm.calls == []


# ---------- old grants are invalidated explicitly ----------

def _v1_file(data, *, grant="a" * 32, profile=PROFILE):
    """A consent file exactly as the pre-privacy10 store wrote it (``ruby-hermes-consent/v1``, no endpoint)."""
    route = {"key": "hermes-local", "binding": "custom", "location": "local", "features": ["chat"]}
    cur = {"grant": grant, "route": route, "account": LABEL, "model": MODEL, "profile": profile, "scopes": ["judge"],
           "limits": {"max_requests_per_day": 20, "max_tokens_per_day": 100_000, "max_cost_usd_per_day": 0.0,
                      "reserve_usd_per_request": 0.0},
           "disclosure_sha256": "b" * 64, "granted_at": "2026-12-14T10:00:00+00:00"}
    path = data / mb.CONSENT_FILE
    path.write_text(json.dumps({"schema": "ruby-hermes-consent/v1", "seq": 3, "current": cur, "revoked": []}))
    os.chmod(path, 0o600)
    return path


def test_a_v1_grant_is_never_current_and_is_ended_on_the_next_write(data_dir):
    path = _v1_file(data_dir)
    store = mb.ConsentStore(data_dir)
    with pytest.raises(hm.Refused, match="consent_outdated"):
        store.load(PROFILE)
    with pytest.raises(hm.Refused, match="profile_mismatch"):
        store.load("another")
    h = host({"cfg": cfg()})
    why = mb.unavailable(h, data_dir)
    assert (why["state"], why["code"]) == ("stale", "consent_outdated") and "provider and endpoint" in why["action"]
    with pytest.raises(router_mod.ConfigError):
        router(data_dir, h)
    assert json.loads(path.read_text())["schema"] == "ruby-hermes-consent/v1"   # reading changes nothing
    assert ps.revoke_model_permission(data_dir) == "withdrawn"
    doc = json.loads(path.read_text())
    assert (doc["schema"], doc["current"], doc["revoked"], doc["seq"]) == ("ruby-hermes-consent/v2", None, ["a" * 32], 4)
    assert_owner_only(path, directory=False)
    with pytest.raises(hm.Refused, match="no_choice"):
        store.load(PROFILE)


def test_a_new_grant_over_a_v1_file_supersedes_it(data_dir):
    _v1_file(data_dir, grant="c" * 32)
    h = host({"cfg": cfg()})
    c = granted(data_dir, h)
    doc = json.loads((data_dir / mb.CONSENT_FILE).read_text())
    assert doc["schema"] == "ruby-hermes-consent/v2" and doc["revoked"] == ["c" * 32]
    assert doc["current"]["route"]["endpoint"] == A and mb.ConsentStore(data_dir).is_current(c)
    _v1_file(data_dir, profile="another")
    with pytest.raises(hm.Refused, match="profile_mismatch"):
        granted(data_dir, h)


def test_malformed_v1_and_v1_permission_state(data_dir):
    path = _v1_file(data_dir)
    doc = json.loads(path.read_text())
    doc["current"]["grant"] = "not-a-grant"
    path.write_text(json.dumps(doc))
    with pytest.raises(hm.Refused, match="consent_unreadable"):
        mb.ConsentStore(data_dir).load(PROFILE)
    _v1_file(data_dir)
    (data_dir / (mb.CONSENT_FILE + ".lock")).touch(mode=0o600)
    inv = mb.host_inventory(host({"cfg": cfg()}))
    ps.select(data_dir, inv, "model", "hermes-cloud", now=NOW,
              confirm_cloud=ps.inspect(data_dir, inv)["model"]["options"][0]["confirm_code"])
    assert ps.permission_state(data_dir, inv, PROFILE) == "stale"


def test_a_saved_pre_privacy10_model_selection_is_changed_not_trusted(data_dir):
    inv = mb.host_inventory(host({"cfg": cfg()}))
    a = inv["model"]["hermes-cloud"]
    old = Adapter("model", a.key, a.binding, a.features, a.location)     # the descriptor saved before privacy10
    ps._write(data_dir, {"model": {**ps._descriptor(old), "selected_at": NOW.isoformat(),
                                   "cloud_disclosure": ps.confirm_code(old)}})
    row = ps.inspect(data_dir, inv)["model"]
    assert row["state"] == "changed" and row["changed"] == ["binding"]
    assert ps.read_selection(data_dir, inv) == {}


# ---------- F5 (verify): the scheduled entry pins lazy installs off before Hermes' CLI is imported ----------

def test_scheduled_entry_disables_lazy_installs_and_project_plugins_for_the_delegated_cli(monkeypatch, tmp_path):
    monkeypatch.setenv("RUBY_DATA", str(tmp_path))
    monkeypatch.delenv("HERMES_DISABLE_LAZY_INSTALLS", raising=False)
    monkeypatch.setenv("HERMES_ENABLE_PROJECT_PLUGINS", "1")
    seen = []
    monkeypatch.setattr(hermes_host, "_model_saved", lambda data: True)
    monkeypatch.setattr(hermes_host, "_delegate", lambda: seen.append(
        (os.environ.get("HERMES_DISABLE_LAZY_INSTALLS"), os.environ.get("HERMES_ENABLE_PROJECT_PLUGINS"))) or 0)
    assert hermes_host.main() == 0
    assert seen == [("1", None)]
    assert "HERMES_DISABLE_LAZY_INSTALLS" not in os.environ and os.environ["HERMES_ENABLE_PROJECT_PLUGINS"] == "1"


def test_discover_keeps_the_endpoint_in_the_offered_adapter():
    a = Adapter("model", "hermes-cloud", "custom", frozenset({"chat"}), "cloud", A)
    inv = discover(registry=None, gateway=None, model_routes={"custom": "cloud"}, adapters=[a])
    assert inv["model"]["hermes-cloud"].endpoint == A
    assert ps.from_host({"adapters": [{"role": "model", "key": "hermes-cloud", "binding": "custom",
                                       "features": ["chat"], "location": "cloud", "endpoint": A}],
                         "model_routes": {"custom": "cloud"}, "profile": PROFILE})[0]["model"]["hermes-cloud"] == a
