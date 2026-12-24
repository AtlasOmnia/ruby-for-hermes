"""Beta 6 provider5: the persistent, explicit Hermes model binding (``ruby.model_binding``) end to end.

Synthetic and offline: no sockets, providers, live profiles or credentials. The Hermes side is the real
``agent.plugin_llm.PluginLlm`` (and, in a fresh process, the real Hermes config loader) with an injected caller standing
in for the authenticated ``call_llm``, when ``HERMES_AGENT_DIR`` is set; otherwise a ``PluginLlm``-shaped fake.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from child_env import child_env
from conftest import et
from judge_helpers import MODEL, collectors, decision, task
from missions.test_winjoin_support import WINDOWS, add_foreign_ace, assert_owner_only, restore_owner_only
from ruby import hermes_model as hm, model_binding as mb, paths, router as router_mod, store, tick, win_io

CORE = Path(__file__).resolve().parents[1]
AGENT = os.environ.get("HERMES_AGENT_DIR", "")
HAVE_AGENT = bool(AGENT) and (Path(AGENT) / "agent" / "plugin_llm.py").is_file()
PROFILE = "synthetic-profile"
ACCOUNT = "personal-acct"
T0 = et(2026, 11, 23, 9, 0)
TASK = task(1, "2026-11-23", title="Renew library card")
WORK = task(2, "2026-11-23", lane="work", title="Quarterly planning deck")
OFFER = decision("offer", "todoist:1", "Your library card renewal is due today.")
CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
          "properties": {"items": {"type": "array", "maxItems": 3, "items": {"type": "string", "maxLength": 40}}}}
MSGS = [{"role": "system", "content": "Reply with JSON."}, {"role": "user", "content": "invented note"}]
GOOD = {"items": ["alpha"]}

# A realistic Hermes profile config (config.yaml shape): hosted main model plus v12 ``providers`` custom endpoints.
HCFG = {
    "model": {"provider": "openrouter", "default": MODEL},
    "providers": {"desk": {"name": "desk", "base_url": "http://127.0.0.1:8080/v1", "default_model": MODEL},
                  "gateway": {"base_url": "http://127.0.0.1:4000/v1"},          # a loopback proxy to a provider
                  "lan-box": {"base_url": "http://192.168.1.20:11434/v1"},
                  "tail": {"base_url": "http://100.101.2.3:11434/v1"},
                  "compose": {"base_url": "http://ollama:11434/v1"},
                  "sdk": {"base_url": "process://claude-sdk"}},
}
# What ``hermes_cli.config.get_compatible_custom_providers(HCFG)`` returns (checked against the real one below).
CUSTOM = [{"name": "desk", "base_url": "http://127.0.0.1:8080/v1", "provider_key": "desk", "model": MODEL},
          {"name": "gateway", "base_url": "http://127.0.0.1:4000/v1", "provider_key": "gateway"},
          {"name": "lan-box", "base_url": "http://192.168.1.20:11434/v1", "provider_key": "lan-box"},
          {"name": "tail", "base_url": "http://100.101.2.3:11434/v1", "provider_key": "tail"},
          {"name": "compose", "base_url": "http://ollama:11434/v1", "provider_key": "compose"},
          {"name": "sdk", "base_url": "process://claude-sdk", "provider_key": "sdk"}]
CLOUD_R = mb.ReviewedRoute("assistant", "openrouter", "cloud")
LOCAL_R = mb.ReviewedRoute("desk", "custom:desk", "local", "http://127.0.0.1:8080/v1")   # privacy10: the reviewed local assurance
REVIEWED = (CLOUD_R, LOCAL_R)
CLOUD_LIMITS = hm.Limits(max_requests_per_day=10, max_tokens_per_day=200_000, max_cost_usd_per_day=1.0,
                         reserve_usd_per_request=0.05)
LOCAL_LIMITS = hm.Limits(max_requests_per_day=10, max_tokens_per_day=200_000)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("real network used")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)   # lifted only to prove the green path; re-set below


def share(path):
    """Give other users read access. POSIX: mode 0o644. Windows: an Everyone read entry in the DACL (``st_mode`` only
    mirrors the read-only attribute there, so ``chmod`` grants nobody anything)."""
    if WINDOWS:
        add_foreign_ace(path)
    else:
        os.chmod(path, 0o644)


def unshare(path):
    if WINDOWS:
        restore_owner_only(path)
    else:
        os.chmod(path, 0o600)


def file_symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError:
        if WINDOWS:
            pytest.skip("this Windows account cannot create symlinks (needs Developer Mode or the privilege)")
        raise


class FakeLlm:
    """``PluginLlm.complete``-shaped; records calls. ``cost=None`` is what the real facade reports today."""

    def __init__(self, reply=GOOD, *, cost=None, provider=None):
        self.reply, self.cost, self.provider, self.calls = reply, cost, provider, []

    def complete(self, messages, *, provider=None, model=None, temperature=None, max_tokens=None, timeout=None,
                 agent_id=None, profile=None, purpose=None, task=None):
        self.calls.append(dict(provider=provider, model=model, profile=profile, purpose=purpose, messages=messages))
        usage = SimpleNamespace(input_tokens=120, output_tokens=30, total_tokens=150, cost_usd=self.cost)
        return SimpleNamespace(text=json.dumps(self.reply), provider=self.provider or provider, model=model,
                               usage=usage)


def real_llm(seen, *, allowed=("openrouter", "custom:desk")):
    """The real Hermes facade with an injected caller in place of the authenticated ``call_llm``."""
    if AGENT not in sys.path:
        sys.path.append(AGENT)
    plugin_llm = pytest.importorskip("agent.plugin_llm")

    def caller(**kw):
        seen.append(kw)
        msg = SimpleNamespace(content=json.dumps(OFFER if "Renew" in json.dumps(kw["messages"]) else GOOD))
        return kw["provider_override"], kw["model_override"], SimpleNamespace(
            choices=[SimpleNamespace(message=msg)], model=kw["model_override"],
            usage=SimpleNamespace(prompt_tokens=40, completion_tokens=8))
    policy = plugin_llm._TrustPolicy(plugin_id="ruby", allow_provider_override=True, allowed_providers=frozenset(allowed),
                                     allow_model_override=True, allowed_models=frozenset({MODEL.lower()}))
    return plugin_llm.make_plugin_llm_for_test(plugin_id="ruby", policy=policy, sync_caller=caller)


def host(llm=None, *, cfg=None, env=None, reviewed=REVIEWED, selected=None):
    box = {"cfg": cfg or HCFG, "env": env or {}}
    h = mb.HermesHost(profile=PROFILE, llm=llm or FakeLlm(), read_config=lambda: box["cfg"],
                      custom_providers=lambda c: [e for e in CUSTOM if e["provider_key"] in c.get("providers", {})],
                      env=lambda: box["env"], reviewed=tuple(reviewed), selected=selected)
    return h, box


def grant(data, h, reviewed=CLOUD_R, *, scopes=("judge",), limits=None, confirm=True):
    cfg = h.read_config()   # privacy10: the adapter carries the endpoint the profile configures now
    route = reviewed.adapter(mb.route_endpoint(reviewed.binding, cfg, h.custom_providers(cfg), h.env())[0] or "")
    limits = limits or (CLOUD_LIMITS if route.location == "cloud" else LOCAL_LIMITS)
    sha = hm.disclosure_sha256(route, ACCOUNT, MODEL, PROFILE, frozenset(scopes), limits) if confirm else "0" * 64
    return mb.ConsentStore(data).grant(route=route, account=ACCOUNT, model=MODEL, profile=PROFILE, scopes=scopes,
                                       limits=limits, confirmed_sha256=sha, inventory=mb.host_inventory(h))


def write_router(data, reviewed=CLOUD_R):
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "client": "hermes", "model": MODEL,
                                                  "hermes": {"route": reviewed.key, "account": ACCOUNT},
                                                  "temperature": 0.2, "max_tokens": 256, "total_timeout_s": 60}))


def complete(r):
    return r.complete(MSGS, SCHEMA, deadline_s=30, purpose="judge", restricted=False)


# ---------- route classification: proxy / local misclassification ----------

@pytest.mark.parametrize("route, env, want", [
    (CLOUD_R, {}, ("cloud", None)),
    (mb.ReviewedRoute("x", "openrouter", "local"), {}, (None, "local_unproven")),            # hosted is never local
    (LOCAL_R, {}, ("local", None)),
    (LOCAL_R, {"HTTPS_PROXY": "http://proxy.example:3128"}, (None, "local_via_proxy")),
    (LOCAL_R, {"http_proxy": "http://proxy.example:3128", "NO_PROXY": "127.0.0.1"}, ("local", None)),
    (LOCAL_R, {"ALL_PROXY": "socks5://proxy.example:1080", "no_proxy": "127.0.0.0/8"}, ("local", None)),
    (LOCAL_R, {"HTTPS_PROXY": "http://p:1", "NO_PROXY": "localhost"}, (None, "local_via_proxy")),
    (mb.ReviewedRoute("gw", "custom:gateway", "cloud"), {}, ("cloud", None)),                # loopback proxy = cloud
    # privacy10: a loopback address alone is not local; the assurance names one exact endpoint
    (mb.ReviewedRoute("desk", "custom:desk", "local"), {}, (None, "local_unproven")),
    (mb.ReviewedRoute("desk", "custom:desk", "local", "http://127.0.0.1:9999/v1"), {}, (None, "endpoint_changed")),
    (mb.ReviewedRoute("lan", "custom:lan-box", "local", "http://192.168.1.20:11434/v1"), {}, (None, "local_unproven")),
    (mb.ReviewedRoute("tail", "custom:tail", "local", "http://100.101.2.3:11434/v1"), {}, (None, "local_unproven")),
    (mb.ReviewedRoute("cmp", "custom:compose", "local", "http://ollama:11434/v1"), {}, (None, "local_unproven")),
    (mb.ReviewedRoute("sdk", "custom:sdk", "local"), {}, (None, "endpoint_unsafe")),       # process:// is not a URL
    (mb.ReviewedRoute("gone", "custom:nope", "local"), {}, (None, "route_missing")),
    (mb.ReviewedRoute("other", "anthropic", "cloud"), {}, (None, "route_missing")),           # not configured here
])
def test_only_unproxied_loopback_endpoints_are_local(route, env, want):
    assert mb.classify(route, HCFG, CUSTOM, env) == want


def test_hermes_local_endpoint_heuristic_is_not_this_computer():
    """Hermes' own ``is_local_endpoint`` calls LAN, Tailscale, compose and process:// hosts local; Ruby does not."""
    if not HAVE_AGENT:
        pytest.skip("HERMES_AGENT_DIR not set")
    if AGENT not in sys.path:
        sys.path.append(AGENT)
    from agent.model_metadata import is_local_endpoint
    for e in CUSTOM[2:]:
        r = mb.ReviewedRoute("probe", "custom:" + e["provider_key"], "local")
        assert is_local_endpoint(e["base_url"]) is True and mb.classify(r, HCFG, CUSTOM, {})[0] is None


def test_conflicting_reviews_and_bare_custom_override_are_refused():
    both = (mb.ReviewedRoute("a", "custom:desk", "local"), mb.ReviewedRoute("b", "custom:desk", "cloud"))
    got = mb.routes_from_hermes_config(HCFG, both, custom_providers=CUSTOM, env={})
    assert got["model_routes"] == {} and got["issues"] == {"a": "binding_conflict", "b": "binding_conflict"}
    bare = {"model": {"provider": "custom", "default": MODEL, "base_url": "http://127.0.0.1:8080/v1"}}
    assert mb.classify(mb.ReviewedRoute("bare", "custom", "local"), bare, [], {}) == (None, "local_unproven")
    r = mb.ReviewedRoute("bare", "custom", "local", "http://127.0.0.1:8080/v1")
    assert mb.classify(r, bare, [], {}) == ("local", None)
    assert mb.classify(r, bare, [], {"OPENAI_BASE_URL": "https://api.example/v1"}) == (None, "endpoint_ambiguous")


# ---------- consent: explicit, persistent, never replayed ----------

def test_fresh_profile_is_off_with_one_action_and_no_router(data_dir):
    h, _ = host()
    assert mb.unavailable(None, data_dir)["code"] == "no_host"
    assert mb.unavailable(h, data_dir)["state"] == "off"
    write_router(data_dir)
    with pytest.raises(router_mod.ConfigError):
        mb.router_factory(h)(data_dir)
    with pytest.raises(router_mod.ConfigError):
        mb.router_factory(None)(data_dir)
    assert not (data_dir / mb.CONSENT_FILE).exists()


def test_grant_needs_the_shown_disclosure_and_an_available_route(data_dir):
    h, _ = host()
    with pytest.raises(ValueError):
        grant(data_dir, h, confirm=False)
    with pytest.raises(ValueError):   # a reviewed local claim that Hermes routes through a proxy
        grant(data_dir, host(env={"HTTPS_PROXY": "http://p:1"})[0], LOCAL_R)
    assert not (data_dir / mb.CONSENT_FILE).exists()
    c = grant(data_dir, h)
    raw = (data_dir / mb.CONSENT_FILE).read_text()
    assert_owner_only(data_dir / mb.CONSENT_FILE, directory=False)   # POSIX 0o600; Windows owner + DACL entries
    assert "http" not in raw and "key" not in json.loads(raw)["current"]["limits"] and c.grant in raw
    assert mb.unavailable(h, data_dir) is None


def test_revoked_superseded_or_forged_consents_are_never_current(data_dir):
    h, _ = host()
    store_ = mb.ConsentStore(data_dir)
    first = grant(data_dir, h)
    old_router = router_mod.Router(json.loads(json.dumps(_rcfg())), hermes=mb.build_model(h, data_dir))
    assert store_.revoke() is True
    second = grant(data_dir, h)     # the same descriptor, confirmed again
    assert (first.key, first.disclosure_sha256) == (second.key, second.disclosure_sha256)
    assert store_.is_current(second) and not store_.is_current(first)
    assert complete(old_router).error == "refused:revoked"           # a held object never revives
    forged = hm.Consent(route=first.route, account=ACCOUNT, model=MODEL, profile=PROFILE, scopes=first.scopes,
                        limits=first.limits, disclosure_sha256=first.disclosure_sha256)
    assert not store_.is_current(forged)
    assert h.llm.calls == []


def test_tampered_unsafe_or_foreign_consent_files_fail_closed(data_dir):
    h, _ = host()
    grant(data_dir, h)
    path = data_dir / mb.CONSENT_FILE
    doc = json.loads(path.read_text())
    doc["current"]["scopes"] = ["dream", "judge"]          # widened without a new disclosure
    path.write_text(json.dumps(doc))
    with pytest.raises(hm.Refused, match="consent_stale"):
        mb.ConsentStore(data_dir).load(PROFILE)
    path.write_text("{broken")
    with pytest.raises(hm.Refused, match="consent_unreadable"):
        mb.ConsentStore(data_dir).load(PROFILE)
    assert path.read_text() == "{broken"
    share(path)
    with pytest.raises(hm.Refused, match="consent_unsafe"):
        mb.ConsentStore(data_dir).load(PROFILE)
    path.unlink()
    target = data_dir / "elsewhere.json"
    target.write_text("{}")
    file_symlink(path, target)
    with pytest.raises(hm.Refused, match="consent_unsafe"):
        mb.ConsentStore(data_dir).load(PROFILE)
    path.unlink()
    grant(data_dir, h)
    with pytest.raises(hm.Refused, match="profile_mismatch"):
        mb.ConsentStore(data_dir).load("another-profile")


def _rcfg(reviewed=CLOUD_R):
    return {"schema": "ruby-router/v1", "client": "hermes", "model": MODEL,
            "hermes": {"route": reviewed.key, "account": ACCOUNT}, "temperature": 0.2, "max_tokens": 256,
            "total_timeout_s": 60}


# ---------- budget, location and no fallback across fresh invocations ----------

def test_budget_persists_across_fresh_bindings_and_regrant(data_dir):
    h, _ = host()
    grant(data_dir, h, limits=hm.Limits(2, 200_000, 1.0, 0.05))
    write_router(data_dir)
    make = mb.router_factory(h)
    assert complete(make(data_dir)).outcome == "ok"                 # "tick process" 1
    mb.ConsentStore(data_dir).revoke()
    grant(data_dir, h, limits=hm.Limits(2, 200_000, 1.0, 0.05))     # re-confirming never resets the day's budget
    assert complete(make(data_dir)).outcome == "ok"                 # "tick process" 2
    assert complete(make(data_dir)).error == "refused:quota_requests"
    assert len(h.llm.calls) == 2


def test_long_lived_and_fresh_bindings_decide_identically(data_dir):
    """Local/server parity: a host process holding one router and a fresh tick router share consent and budget."""
    h, box = host()
    grant(data_dir, h, LOCAL_R, limits=hm.Limits(3, 200_000))
    write_router(data_dir, LOCAL_R)
    server = mb.router_factory(h)(data_dir)
    assert complete(server).outcome == "ok" and complete(mb.router_factory(h)(data_dir)).outcome == "ok"
    box["env"] = {"HTTPS_PROXY": "http://proxy.example:3128"}       # Hermes would now proxy the loopback URL
    assert complete(server).error == complete(mb.router_factory(h)(data_dir)).error == "refused:route_unavailable"
    assert mb.unavailable(h, data_dir)["code"] == "local_via_proxy"
    box["env"] = {}
    mb.ConsentStore(data_dir).revoke()
    assert complete(server).error == "refused:revoked"
    with pytest.raises(router_mod.ConfigError):
        mb.router_factory(h)(data_dir)
    assert len(h.llm.calls) == 2


def test_removed_route_never_falls_back_to_another_available_one(data_dir):
    h, box = host()
    grant(data_dir, h, LOCAL_R)
    write_router(data_dir, LOCAL_R)
    r = mb.router_factory(h)(data_dir)
    box["cfg"] = {"model": HCFG["model"], "providers": {}}           # desk removed; openrouter still configured
    assert "assistant" in mb.host_inventory(h)["model"]
    assert complete(r).error == "refused:route_unavailable"
    assert mb.unavailable(h, data_dir)["code"] == "route_missing" and h.llm.calls == []


def test_setup_selection_is_an_extra_gate_not_a_selector(data_dir):
    pick = {"model": "assistant"}
    h, _ = host(selected=lambda: pick["model"])
    grant(data_dir, h)
    write_router(data_dir)
    r = mb.router_factory(h)(data_dir)
    assert complete(r).outcome == "ok"
    pick["model"] = "desk"
    assert complete(r).error == "refused:revoked" and len(h.llm.calls) == 1


def test_ledger_refuses_symlinks_and_shared_files(data_dir):
    h, _ = host()
    grant(data_dir, h)
    write_router(data_dir)
    ledger = data_dir / mb.LEDGER_FILE
    target = data_dir / "victim.json"
    target.write_text("keep")
    os.chmod(target, 0o600)   # owner-only, so only the no-follow open stops it
    file_symlink(ledger, target)
    assert complete(mb.router_factory(h)(data_dir)).error == "refused:ledger_unsafe"
    ledger.unlink()
    assert complete(mb.router_factory(h)(data_dir)).outcome == "ok"
    share(ledger)
    assert complete(mb.router_factory(h)(data_dir)).error == "refused:ledger_unsafe"
    unshare(ledger)
    file_symlink(data_dir / (mb.LEDGER_FILE + ".tmp"), target)      # a planted temp link is replaced, not followed
    assert complete(mb.router_factory(h)(data_dir)).outcome == "ok"
    assert target.read_text() == "keep" and len(h.llm.calls) == 2


# ---------- native locks and crash safety (POSIX flock, Windows LockFileEx; consent and budget alike) ----------

@pytest.mark.parametrize("name, code", [(mb.CONSENT_FILE, "consent_unsafe"), (mb.LEDGER_FILE, "ledger_unsafe")])
def test_consent_and_budget_locks_are_exclusive_owner_only_and_refuse_when_shared(data_dir, name, code):
    path, lock = data_dir / name, data_dir / (name + ".lock")
    with hm._exclusive(path, code):
        other = win_io.open_file(lock, os.O_RDWR)          # a second handle, as another process would hold
        try:
            with pytest.raises(BlockingIOError):
                win_io.lock(other, exclusive=True, blocking=False)
        finally:
            os.close(other)
    assert_owner_only(lock, directory=False)
    other = win_io.open_file(lock, os.O_RDWR)              # released when the block ended
    try:
        win_io.lock(other, exclusive=True, blocking=False)
        win_io.unlock(other)
    finally:
        os.close(other)
    share(lock)
    with pytest.raises(hm.Refused, match=code):
        with hm._exclusive(path, code):
            pytest.fail("a shared lock file was used")
    use = (lambda: mb.ConsentStore(data_dir).load(PROFILE)) if name == mb.CONSENT_FILE else \
        (lambda: hm.FileLedger(path).usage("k" * 32, "2026-11-23"))
    with pytest.raises(hm.Refused, match=code):
        use()


def test_interrupted_consent_write_keeps_the_previous_state_and_no_temp_file(data_dir, monkeypatch):
    h, _ = host()
    path, tmp = data_dir / mb.CONSENT_FILE, data_dir / (mb.CONSENT_FILE + ".tmp")
    tmp.write_bytes(b"leftover from a crash")              # removed and recreated exclusively, never reused
    first = grant(data_dir, h)
    before = path.read_bytes()
    assert not tmp.exists()

    def crash(src, dst):
        raise OSError("synthetic crash before the rename")
    with monkeypatch.context() as m, pytest.raises(OSError, match="synthetic crash"):
        m.setattr(win_io, "replace", crash)
        mb.ConsentStore(data_dir).revoke()
    assert path.read_bytes() == before and not tmp.exists() and mb.ConsentStore(data_dir).is_current(first)


@pytest.mark.skipif(not WINDOWS, reason="Windows applies no mode bits to a new file; it inherits the directory DACL")
def test_windows_inherited_foreign_ace_refuses_before_any_consent_or_budget_byte_is_written(data_dir):
    from missions.test_winjoin_support import EVERYONE, READ, owner_entries, set_dacl
    h, _ = host()
    first = grant(data_dir, h)                             # lock and consent files exist owner-only
    before = (data_dir / mb.CONSENT_FILE).read_bytes()
    set_dacl(data_dir, owner_entries((0, 0x3, READ, EVERYONE)))   # new children inherit an Everyone read entry
    try:
        with pytest.raises(hm.Refused, match="consent_unsafe"):
            mb.ConsentStore(data_dir).revoke()
        with pytest.raises(hm.Refused, match="ledger_unsafe"):   # its new lock file inherits the entry too
            hm.FileLedger(data_dir / mb.LEDGER_FILE).usage("k" * 32, "2026-11-23")
    finally:
        set_dacl(data_dir, owner_entries())
    assert (data_dir / mb.CONSENT_FILE).read_bytes() == before
    assert not (data_dir / (mb.CONSENT_FILE + ".tmp")).exists() and not (data_dir / mb.LEDGER_FILE).exists()
    assert mb.ConsentStore(data_dir).is_current(first)


# ---------- cost attribution ----------

def test_cost_is_attributed_reported_reserved_or_local(data_dir):
    h, _ = host(FakeLlm(cost=0.002))
    grant(data_dir, h)
    write_router(data_dir)
    res = complete(mb.router_factory(h)(data_dir))
    assert (res.sampler["cost_usd"], res.sampler["cost_basis"]) == (0.002, "reported")
    led = hm.FileLedger(data_dir / mb.LEDGER_FILE)
    key = mb.ConsentStore(data_dir).load(PROFILE).key
    day = mb.build_model(h, data_dir).day()
    assert led.usage(key, day)["cost"] == pytest.approx(0.002)
    h2, _ = host(FakeLlm(cost=None))                                  # what PluginLlm reports today
    res = complete(mb.router_factory(h2)(data_dir))
    assert (res.sampler["cost_usd"], res.sampler["cost_basis"]) == (0.05, "reserved")
    assert led.usage(key, day)["cost"] == pytest.approx(0.052)


def test_a_cost_reported_for_a_local_route_stays_visible(data_dir):
    h, _ = host(FakeLlm(cost=0.01))
    grant(data_dir, h, LOCAL_R)
    write_router(data_dir, LOCAL_R)
    res = complete(mb.router_factory(h)(data_dir))
    assert res.outcome == "ok"   # not refused: a host price estimate for a local model id is not proof of billing
    assert (res.sampler["cost_usd"], res.sampler["cost_basis"]) == (0.01, "local_reported")
    key = mb.ConsentStore(data_dir).load(PROFILE).key
    assert hm.FileLedger(data_dir / mb.LEDGER_FILE).usage(key, mb.build_model(h, data_dir).day())["cost"] == 0.0


# ---------- the actual judgment path: tick -> judge_tick -> judge -> Router -> real PluginLlm ----------

def _setup(data, reviewed):
    (data / "collectors.json").write_text(json.dumps(CCFG))
    write_router(data, reviewed)
    (data / "config.json").write_text(json.dumps({"mode": "shadow", "ramp": "week1"}))
    paths.set_mode(data, "shadow", by="test", now=T0)


def _rows(data, sql):
    conn = store.open_store(data)
    try:
        return [dict(r) for r in conn.execute(sql)]
    finally:
        conn.close()


@pytest.mark.parametrize("reviewed", [CLOUD_R, LOCAL_R])
def test_tick_judges_through_the_factory_with_the_real_hermes_facade(data_dir, reviewed):
    if not HAVE_AGENT:
        pytest.skip("HERMES_AGENT_DIR not set")
    seen = []
    h, _ = host(real_llm(seen))
    grant(data_dir, h, reviewed)
    _setup(data_dir, reviewed)
    rec = tick.run(now=T0, collectors=collectors({"todoist": [TASK]}), judge_router=mb.router_factory(h)(data_dir))
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "shadow_prepared", "prepared")
    (kw,) = seen
    assert (kw["provider_override"], kw["model_override"], kw["profile_override"]) == \
        (reviewed.binding, MODEL, None)   # privacy10: the label never leaves Ruby
    sampler = json.loads(_rows(data_dir, "SELECT sampler FROM ticks ORDER BY id DESC LIMIT 1")[0]["sampler"])
    assert sampler["location"] == reviewed.location
    assert (sampler["cost_usd"], sampler["cost_basis"]) == ((0.05, "reserved") if reviewed is CLOUD_R
                                                            else (0.0, "local"))
    assert "binding" not in sampler and ACCOUNT not in json.dumps(sampler)


def test_tick_keeps_work_content_local_and_honours_no_network(data_dir, monkeypatch):
    h, _ = host()
    grant(data_dir, h)
    _setup(data_dir, CLOUD_R)
    rec = tick.run(now=T0, collectors=collectors({"todoist": [TASK, WORK]}),
                   judge_router=mb.router_factory(h)(data_dir))
    # issue #3: the WORK item is left out of the request (never sent) and the rest is judged
    assert "privacy_excluded" not in str(rec["reason"]) and len(h.llm.calls) == 1
    assert "Quarterly planning deck" not in json.dumps(h.llm.calls[0]["messages"])
    assert "Renew library card" in json.dumps(h.llm.calls[0]["messages"])
    h.llm.calls.clear()
    monkeypatch.setenv("RUBY_NO_NETWORK", "1")
    rec = tick.run(now=et(2026, 11, 23, 12, 0), collectors=collectors({"todoist": [task(3, "2026-11-23")]}),
                   judge_router=mb.router_factory(h)(data_dir))
    assert rec["reason"] == "router:error:refused:no_network" and h.llm.calls == []


FRESH = r"""
import json, os, socket, sys
def refuse(*a, **k): raise AssertionError("real network used")
socket.socket.connect = refuse; socket.create_connection = refuse; socket.getaddrinfo = refuse
core, agent, mode = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path[:0] = [core, os.path.join(core, "tests"), agent]
from hermes_cli.config import load_config_readonly, get_compatible_custom_providers
from agent.plugin_llm import PluginLlm
from types import SimpleNamespace
from ruby import model_binding as mb, hermes_model as hm, paths, tick
from conftest import et
from judge_helpers import MODEL, collectors, decision, task
calls, REF = [], {"ref": None}
def caller(**kw):
    calls.append({k: kw[k] for k in ("provider_override", "model_override", "profile_override")})
    offer = decision("offer", REF["ref"], "Your library card renewal is due today.")
    msg = SimpleNamespace(content=json.dumps(offer))
    return kw["provider_override"], kw["model_override"], SimpleNamespace(
        choices=[SimpleNamespace(message=msg)], model=kw["model_override"],
        usage=SimpleNamespace(prompt_tokens=40, completion_tokens=8))
data = paths.data_dir()
h = mb.HermesHost(profile="synthetic-profile", llm=PluginLlm(plugin_id="ruby", sync_caller=caller),
                  read_config=load_config_readonly, custom_providers=get_compatible_custom_providers,
                  env=lambda: dict(os.environ), reviewed=(mb.ReviewedRoute("desk", "custom:desk", "local", "http://127.0.0.1:8080/v1"),))
out = {"custom": get_compatible_custom_providers(load_config_readonly())}
if mode == "grant":
    route = mb.host_inventory(h)["model"]["desk"]
    lim = hm.Limits(1, 200_000)
    sha = hm.disclosure_sha256(route, "personal-acct", MODEL, "synthetic-profile", frozenset({"judge"}), lim)
    mb.ConsentStore(data).grant(route=route, account="personal-acct", model=MODEL, profile="synthetic-profile",
                                scopes={"judge"}, limits=lim, confirmed_sha256=sha, inventory=mb.host_inventory(h))
else:
    hour = {"tick1": 9, "tick2": 12}[mode]
    REF["ref"] = f"todoist:{hour}"
    rec = tick.run(now=et(2026, 11, 23, hour, 0), collectors=collectors({"todoist": [task(hour, "2026-11-23")]}),
                   judge_router=mb.router_factory(h)(data))
    out.update(decision=rec["decision"], reason=rec["reason"])
out["calls"] = calls
print(json.dumps(out))
"""


def test_fresh_processes_use_real_hermes_config_consent_and_budget(data_dir, tmp_path):
    """Three separate processes (setup confirm, tick, later tick) with the real Hermes config loader and facade."""
    if not HAVE_AGENT:
        pytest.skip("HERMES_AGENT_DIR not set")
    hh = tmp_path / "hermes-home"
    hh.mkdir()
    (hh / "config.yaml").write_text(json.dumps({
        "model": HCFG["model"], "providers": {"desk": HCFG["providers"]["desk"]},
        "plugins": {"entries": {"ruby": {"llm": {
            "allow_provider_override": True, "allowed_providers": ["custom:desk"], "allow_model_override": True,
            "allowed_models": [MODEL]}}}}}))   # privacy10: no profile trust needed
    _setup(data_dir, LOCAL_R)
    py = Path(AGENT) / "venv" / "bin" / "python"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "HERMES_HOME": str(hh),
           "RUBY_DATA": str(data_dir), "PYTHONDONTWRITEBYTECODE": "1", "RUBY_NO_NETWORK": "0"}   # FRESH refuses sockets
    script = tmp_path / "fresh.py"
    script.write_text(FRESH)

    def run(mode, **extra):
        p = subprocess.run([str(py if py.exists() else sys.executable), str(script), str(CORE), AGENT, mode],
                           env=child_env({**env, **extra}), capture_output=True, text=True, timeout=120)
        assert p.returncode == 0, p.stderr[-2000:]
        return json.loads(p.stdout.strip().splitlines()[-1])

    assert run("grant")["custom"] == [CUSTOM[0]]
    first = run("tick1")
    assert (first["decision"], first["reason"]) == ("offer", "shadow_prepared")
    assert first["calls"] == [{"provider_override": "custom:desk", "model_override": MODEL,
                               "profile_override": None}]
    second = run("tick2")                                            # a later process: the day's 1 request is used
    assert (second["decision"], second["reason"], second["calls"]) == \
        ("failed", "router:error:refused:quota_requests", [])
    proxied = run("tick2", HTTPS_PROXY="http://proxy.example:3128")  # the same local route, now proxied by Hermes
    assert proxied["reason"] == "router:error:refused:route_unavailable" and proxied["calls"] == []
