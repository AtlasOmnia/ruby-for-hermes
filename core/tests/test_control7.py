"""control7: the model permission connected to provider setup (preview -> exact confirmation -> usable selection).

Synthetic and offline: pytest tmp dirs, ``RUBY_NO_NETWORK=1``, the real Hermes ``ToolRegistry`` / ``GatewayConfig`` /
``PluginLlm`` classes when ``HERMES_AGENT_DIR`` is importable. The fresh-process tests run the real ``rubyctl.py``
from a scratch copy of this core with a synthetic ``ruby/hermes_host.py`` that implements the declared host7 interface
(``setup_inventory(home) -> set_provider_host document``); nothing in this repository ships that stand-in.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from contextlib import redirect_stdout
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from child_env import child_env
from conftest import REPO
from missions.test_winjoin_support import assert_owner_only
from ruby import hermes_model as hm, model_binding as mb, provider_setup as ps, router as router_mod
from ruby.provider_choices import Adapter

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
PROFILE = "ruby"
AUTH = "personal"
MODEL = "synthetic-model-1"
ENDPOINT = "http://127.0.0.1:8080/v1"   # privacy10: model adapters bind their endpoint
LOCAL = Adapter("model", "on-device", "custom", frozenset({"chat"}), "local", ENDPOINT)
CLOUD = Adapter("model", "hermes-cloud", "openrouter", frozenset({"chat"}), "cloud", "hermes:openrouter")
LOCAL_LIMITS = hm.Limits(50, 100_000)
CLOUD_LIMITS = hm.Limits(20, 50_000, 2.0, 0.05)
LEGACY_ROUTER = b'{"model": "local-gguf", "base_url": "http://127.0.0.1:18080"}\n'


def doc(*, routes=None, profile=PROFILE, adapters=(LOCAL, CLOUD)):
    """The ``set_provider_host`` document shape (registry / gateway / model_routes / adapters / profile)."""
    routes = {"custom": "local", "openrouter": "cloud"} if routes is None else routes
    return {"registry": None, "gateway": None, "model_routes": routes, "adapters": list(adapters), "profile": profile}


def cli(d, *args, host=None):
    import rubyctl
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = rubyctl.providers_cmd(d, [*args, "--json"], host=host)
    return rc, json.loads(buf.getvalue())


def permit_args(*extra, key="on-device", limits=("--daily-requests", "50", "--daily-tokens", "100000")):
    return ("permit", "model", key, "--auth-profile", AUTH, "--model", MODEL, "--scope", "judge", *limits, *extra)


def grant_files(d):
    return sorted(p.name for p in d.iterdir() if p.name.startswith(("hermes-model-consent", "router")))


def local_host(d):
    """A real ``model_binding.HermesHost`` whose Hermes config reviews ``custom`` as a loopback (local) route."""
    llm = SimpleNamespace(complete=lambda *a, **k: pytest.fail("no model call in setup tests"))
    cfg = {"model": {"provider": "custom", "base_url": "http://127.0.0.1:8080/v1", "default": MODEL}}
    return mb.HermesHost(profile=PROFILE, llm=llm, read_config=lambda: cfg, custom_providers=lambda _c: [],
                         env=lambda: {}, reviewed=(mb.ReviewedRoute("on-device", "custom", "local", ENDPOINT),))


def selected_local(d):
    rc, out = cli(d, "select", "model", "on-device", host=lambda: doc())
    assert rc == 0 and out["rows"]["model"]["state"] == "selected" and out["model_permission"] == "missing"


# ---------- preview -> exact confirmation -> usable selection ----------

def test_preview_shows_exact_disclosure_and_router_plan_and_writes_nothing(data_dir):
    selected_local(data_dir)
    before = sorted(p.name for p in data_dir.iterdir())
    rc, out = cli(data_dir, *permit_args(), host=lambda: doc())
    assert rc == 0
    p = out["preview"]
    assert p["disclosure"] == hm.disclosure(LOCAL, AUTH, MODEL, PROFILE, frozenset({"judge"}), LOCAL_LIMITS)
    assert p["router"] == {"action": "create", "from": None, "text": ps._router_text({"action": "create"})}
    assert len(p["confirm_permission"]) == 16
    assert sorted(p.name for p in data_dir.iterdir()) == before          # declined: nothing granted or written
    assert not (data_dir / mb.CONSENT_FILE).exists() and not (data_dir / "router.json").exists()


def test_exact_confirmation_grants_and_the_tick_can_build_the_router(data_dir):
    selected_local(data_dir)
    code = cli(data_dir, *permit_args(), host=lambda: doc())[1]["preview"]["confirm_permission"]
    rc, out = cli(data_dir, *permit_args("--confirm-permission", code), host=lambda: doc())
    assert rc == 0 and out["result"] == "granted" and out["router_action"] == "create"
    assert out["model_permission"] == "granted" and out["router"] == {"client": "hermes", "rollback": True}
    cfg = router_mod.load_config(data_dir)                                   # no hand-editing of router.json
    assert (cfg["client"], cfg["model"], cfg["hermes"]) == ("hermes", MODEL, {"route": "on-device", "account": AUTH})
    assert_owner_only(data_dir / "router.json", directory=False)   # POSIX 0o600; Windows owner + DACL entries
    consent = mb.ConsentStore(data_dir).load(PROFILE)
    assert consent.route == LOCAL and consent.scopes == frozenset({"judge"}) and consent.limits == LOCAL_LIMITS
    host = local_host(data_dir)
    assert mb.unavailable(host, data_dir) is None
    r = mb.router_factory(host)(data_dir)
    assert r.hermes.consent.grant == consent.grant and r.hermes.location == "local"
    rc, again = cli(data_dir, *permit_args("--confirm-permission", code), host=lambda: doc())
    assert rc == 1 and again["error"] == "permission_mismatch"            # the router now exists: a new preview


def test_wrong_or_stale_code_grants_nothing(data_dir):
    selected_local(data_dir)
    code = cli(data_dir, *permit_args(), host=lambda: doc())[1]["preview"]["confirm_permission"]
    for args in (permit_args("--confirm-permission", "0" * 16),
                 permit_args("--confirm-permission", code, limits=("--daily-requests", "51", "--daily-tokens",
                                                                   "100000")),
                 ("permit", "model", "on-device", "--auth-profile", "other", "--model", MODEL, "--scope", "judge",
                  "--daily-requests", "50", "--daily-tokens", "100000", "--confirm-permission", code),
                 ("permit", "model", "on-device", "--auth-profile", AUTH, "--model", MODEL, "--scope", "judge",
                  "--scope", "dream", "--daily-requests", "50", "--daily-tokens", "100000",
                  "--confirm-permission", code)):
        rc, out = cli(data_dir, *args, host=lambda: doc())
        assert rc == 1 and out["error"] == "permission_mismatch", args
    rc, out = cli(data_dir, *permit_args("--confirm-permission", code), host=lambda: doc(profile="other"))
    assert rc == 1 and out["error"] == "permission_mismatch"                # another Hermes profile
    (data_dir / "router.json").write_bytes(LEGACY_ROUTER)                    # router appeared after the preview
    rc, out = cli(data_dir, *permit_args("--confirm-permission", code), host=lambda: doc())
    assert rc == 1 and out["error"] == "permission_mismatch"
    assert grant_files(data_dir) == ["router.json"] and (data_dir / "router.json").read_bytes() == LEGACY_ROUTER


def test_route_changed_or_removed_after_preview_grants_nothing(data_dir):
    selected_local(data_dir)
    code = cli(data_dir, *permit_args(), host=lambda: doc())[1]["preview"]["confirm_permission"]
    moved = Adapter("model", "on-device", "custom:lan", frozenset({"chat"}), "local", ENDPOINT)
    for host, why in ((lambda: doc(adapters=(moved, CLOUD), routes={"custom:lan": "local"}), "select_first"),
                      (lambda: doc(routes={}), "select_first"), (lambda: doc(profile=None), "profile_unverified")):
        rc, out = cli(data_dir, *permit_args("--confirm-permission", code), host=host)
        assert rc == 1 and out["error"] == why
    rc, out = cli(data_dir, *permit_args("--confirm-permission", code), host=None)
    assert rc == 1 and out["error"] == "host_unavailable"
    assert grant_files(data_dir) == []


def test_unselected_or_unconfirmed_cloud_model_cannot_be_permitted(data_dir):
    rc, out = cli(data_dir, *permit_args(), host=lambda: doc())
    assert rc == 1 and out["error"] == "select_first"
    cc = ps.confirm_code(CLOUD)
    assert cli(data_dir, "select", "model", "hermes-cloud", "--confirm-cloud", cc, host=lambda: doc())[0] == 0
    rc, out = cli(data_dir, *permit_args(key="hermes-cloud"), host=lambda: doc())
    assert rc == 1 and out["error"] == "invalid_permission"                 # a cloud route needs a cost cap
    cloud = ("--daily-requests", "20", "--daily-tokens", "50000", "--daily-cost-usd", "2", "--reserve-usd", "0.05")
    rc, out = cli(data_dir, *permit_args(key="hermes-cloud", limits=cloud), host=lambda: doc())
    assert rc == 0
    assert out["preview"]["disclosure"] == hm.disclosure(CLOUD, AUTH, MODEL, PROFILE, frozenset({"judge"}),
                                                         CLOUD_LIMITS)
    assert "2.00 USD per UTC day" in out["preview"]["disclosure"]
    rc, out = cli(data_dir, *permit_args("--confirm-permission", out["preview"]["confirm_permission"],
                                         key="hermes-cloud", limits=cloud), host=lambda: doc())
    assert rc == 0 and out["model_permission"] == "granted"
    assert mb.ConsentStore(data_dir).load(PROFILE).route == CLOUD


# ---------- existing router: explicit switch and rollback ----------

def test_existing_router_is_never_replaced_without_explicit_switch_and_rolls_back_exactly(data_dir):
    (data_dir / "router.json").write_bytes(LEGACY_ROUTER)
    (data_dir / "router.json").chmod(0o644)
    selected_local(data_dir)
    rc, out = cli(data_dir, *permit_args(), host=lambda: doc())
    plan, code = out["preview"]["router"], out["preview"]["confirm_permission"]
    assert plan["action"] == "switch" and plan["from"] == "llama.cpp" and "--switch-router" in plan["text"]
    rc, out = cli(data_dir, *permit_args("--confirm-permission", code), host=lambda: doc())
    assert rc == 1 and out["error"] == "router_switch_required"
    assert grant_files(data_dir) == ["router.json"] and (data_dir / "router.json").read_bytes() == LEGACY_ROUTER
    rc, out = cli(data_dir, *permit_args("--confirm-permission", code, "--switch-router"), host=lambda: doc())
    assert rc == 0 and out["router_action"] == "switch" and out["model_permission"] == "granted"
    assert router_mod.load_config(data_dir)["client"] == "hermes"
    assert_owner_only(data_dir / ps.SWITCH_FILE, directory=False)
    rc, out = cli(data_dir, "rollback", "router", host=None)               # needs no host
    assert rc == 0 and out["router_action"] == "restored" and out["withdrawn"] == "withdrawn"
    assert out["removed"] == ["model"] and out["rows"]["model"]["state"] == "off"
    assert (data_dir / "router.json").read_bytes() == LEGACY_ROUTER and not (data_dir / ps.SWITCH_FILE).exists()
    with pytest.raises(hm.Refused, match="no_choice"):
        mb.ConsentStore(data_dir).load(PROFILE)
    rc, out = cli(data_dir, "rollback", "router")
    assert rc == 1 and out["error"] == "no_router_switch"


def test_switch_flag_without_a_switch_is_refused_and_created_router_rolls_back_to_none(data_dir):
    selected_local(data_dir)
    code = cli(data_dir, *permit_args(), host=lambda: doc())[1]["preview"]["confirm_permission"]
    rc, out = cli(data_dir, *permit_args("--confirm-permission", code, "--switch-router"), host=lambda: doc())
    assert rc == 1 and out["error"] == "switch_not_applicable" and grant_files(data_dir) == []
    assert cli(data_dir, *permit_args("--confirm-permission", code), host=lambda: doc())[0] == 0
    rc, out = cli(data_dir, "rollback", "router")
    assert rc == 0 and out["router_action"] == "removed" and not (data_dir / "router.json").exists()


def test_router_edited_after_the_switch_is_never_clobbered(data_dir):
    (data_dir / "router.json").write_bytes(LEGACY_ROUTER)
    selected_local(data_dir)
    code = cli(data_dir, *permit_args(), host=lambda: doc())[1]["preview"]["confirm_permission"]
    assert cli(data_dir, *permit_args("--confirm-permission", code, "--switch-router"), host=lambda: doc())[0] == 0
    edited = (data_dir / "router.json").read_bytes().replace(b"\n}", b',\n "temperature": 0.1\n}')
    (data_dir / "router.json").write_bytes(edited)
    rc, out = cli(data_dir, "rollback", "router")
    assert rc == 1 and out["error"] == "router_changed"
    assert (data_dir / "router.json").read_bytes() == edited and mb.ConsentStore(data_dir).load(PROFILE)
    rc, out = cli(data_dir, *permit_args(), host=lambda: doc())
    assert rc == 1 and out["error"] == "router_record_stale"


def test_regrant_with_the_same_router_keeps_it_and_supersedes_the_old_grant(data_dir):
    selected_local(data_dir)
    code = cli(data_dir, *permit_args(), host=lambda: doc())[1]["preview"]["confirm_permission"]
    cli(data_dir, *permit_args("--confirm-permission", code), host=lambda: doc())
    first = mb.ConsentStore(data_dir).load(PROFILE)
    router_bytes = (data_dir / "router.json").read_bytes()
    more = ("--daily-requests", "60", "--daily-tokens", "100000")
    rc, out = cli(data_dir, *permit_args(limits=more), host=lambda: doc())
    assert out["preview"]["router"]["action"] == "keep"
    rc, out = cli(data_dir, *permit_args("--confirm-permission", out["preview"]["confirm_permission"], limits=more),
                  host=lambda: doc())
    assert rc == 0 and out["router_action"] == "keep" and (data_dir / "router.json").read_bytes() == router_bytes
    assert not mb.ConsentStore(data_dir).is_current(first)
    assert mb.ConsentStore(data_dir).load(PROFILE).limits == hm.Limits(60, 100_000)


# ---------- revoke ----------

def test_revoke_and_disconnect_withdraw_the_permission_and_nothing_falls_back(data_dir):
    selected_local(data_dir)
    code = cli(data_dir, *permit_args(), host=lambda: doc())[1]["preview"]["confirm_permission"]
    cli(data_dir, *permit_args("--confirm-permission", code), host=lambda: doc())
    rc, out = cli(data_dir, "revoke", "model")                               # no host needed
    assert rc == 0 and out["withdrawn"] == "withdrawn"
    assert cli(data_dir, "status", host=lambda: doc())[1]["model_permission"] == "missing"
    with pytest.raises(router_mod.ConfigError, match="no_choice"):
        mb.router_factory(local_host(data_dir))(data_dir)                    # router.json kept; no fallback
    code = cli(data_dir, *permit_args(), host=lambda: doc())[1]["preview"]["confirm_permission"]
    assert cli(data_dir, *permit_args("--confirm-permission", code), host=lambda: doc())[0] == 0
    rc, out = cli(data_dir, "disconnect", "model", host=None)
    assert rc == 0 and out["withdrawn"] == "withdrawn" and out["rows"]["model"]["state"] == "off"
    assert cli(data_dir, "revoke", "model")[1]["withdrawn"] == "none"


def test_status_reads_create_no_consent_files_and_host_errors_offer_nothing(data_dir):
    selected_local(data_dir)
    names = sorted(p.name for p in data_dir.iterdir())
    assert cli(data_dir, "status", host=lambda: doc())[1]["model_permission"] == "missing"
    assert sorted(p.name for p in data_dir.iterdir()) == names

    def boom():
        raise RuntimeError("host down")
    for verb in (("status",), permit_args()):
        rc, out = cli(data_dir, *verb, host=boom)
        assert rc == 1 and out["error"] == "host_error"
    rc, out = cli(data_dir, "disconnect", "tasks", host=boom)              # a change needing no host still works
    assert rc == 0 and out["host"] == "host_error" and out["rows"]["model"]["state"] == "unverified"
    with pytest.raises(ps.SetupError, match="invalid_inventory"):
        ps.from_host({"adapters": [{"role": "model"}], "profile": PROFILE})
    with pytest.raises(ps.SetupError, match="invalid_inventory"):
        ps.from_host({**doc(), "inventory": {}})


# ---------- fresh processes through the real rubyctl.py ----------

HOST_STANDIN = r'''"""SYNTHETIC test stand-in for host7's ruby.hermes_host (declared interface only)."""
import json
import os
import sys
from pathlib import Path


def setup_inventory(home):
    spec = json.loads((Path(home) / "synthetic-host.json").read_text())
    if spec.get("fail"):
        raise RuntimeError("synthetic host failure")
    registry = gateway = None
    agent = os.environ.get("HERMES_AGENT_DIR")
    if agent:
        sys.path.insert(0, agent)
        from gateway.config import GatewayConfig, Platform, PlatformConfig
        from tools.registry import ToolRegistry
        registry = ToolRegistry()
        gateway = GatewayConfig(platforms={Platform.DISCORD: PlatformConfig(enabled=False)})
    return {"registry": registry, "gateway": gateway, "model_routes": spec["routes"], "adapters": spec["adapters"],
            "profile": spec["profile"]}
'''

USABLE = r'''
import json, os, socket, sys
def refuse(*a, **k): raise AssertionError("network used")
socket.socket.connect = refuse; socket.create_connection = refuse; socket.getaddrinfo = refuse
core, data, agent = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path[:0] = [core, agent]
from pathlib import Path
from agent.plugin_llm import PluginLlm
from ruby import model_binding as mb, provider_choices as pc, provider_runtime as pr
calls = []
cfg = {"model": {"provider": "custom", "base_url": "http://127.0.0.1:8080/v1"}}
h = mb.HermesHost(profile="ruby", llm=PluginLlm(plugin_id="ruby", sync_caller=lambda **kw: calls.append(kw)),
                  read_config=lambda: cfg, custom_providers=lambda _c: [], env=lambda: {},
                  reviewed=(mb.ReviewedRoute("on-device", "custom", "local", "http://127.0.0.1:8080/v1"),))
inv = lambda: pc.discover(registry=None, gateway=None, model_routes={"custom": "local"},
                          adapters=[r.adapter("http://127.0.0.1:8080/v1") for r in h.reviewed])
rt = pr.resolve(Path(data), pr.RuntimeHost(inventory=inv, model=h))
print(json.dumps({"summary": rt.summary(), "route": rt.router.hermes.consent.route.key if rt.router else None,
                  "sampler": rt.router.sampler if rt.router else None,
                  "refusal": rt.router.hermes.refusal() if rt.router else None, "calls": len(calls)}))
'''


@pytest.fixture
def fresh(tmp_path):
    agent = os.environ.get("HERMES_AGENT_DIR")
    if not agent or not os.path.isdir(agent):
        pytest.skip("HERMES_AGENT_DIR not set")
    core = tmp_path / "core"
    shutil.copytree(REPO, core, ignore=shutil.ignore_patterns("tests", "__pycache__", "*.pyc"))
    (core / "ruby" / "hermes_host.py").write_text(HOST_STANDIN)
    root = tmp_path / "hermes"
    prof = root / "profiles" / "ruby"
    (prof / "workspace").mkdir(parents=True)
    spec = {"routes": {"custom": "local"}, "profile": "ruby",
            "adapters": [{"role": "model", "key": "on-device", "binding": "custom", "features": ["chat"],
                          "location": "local", "endpoint": ENDPOINT}]}   # privacy10: the host names the endpoint
    (prof / "synthetic-host.json").write_text(json.dumps(spec))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "RUBY_NO_NETWORK": "1",
           "PYTHONDONTWRITEBYTECODE": "1", "HERMES_AGENT_DIR": agent}
    env = child_env(env)

    def run(*args, checkout=core):
        p = subprocess.run([sys.executable, str(checkout / "rubyctl.py"), "providers", *args, "--hermes-home",
                            str(root), "--json"], capture_output=True, text=True, timeout=120, env=env)
        assert p.stderr == "", p.stderr
        return p.returncode, json.loads(p.stdout)
    return SimpleNamespace(core=core, root=root, prof=prof, data=prof / "workspace", spec=spec, env=env, run=run,
                           agent=agent)


def test_fresh_process_cli_journey_to_a_usable_model_selection(fresh):
    (fresh.data / "router.json").write_bytes(LEGACY_ROUTER)
    rc, st = fresh.run("status")
    assert rc == 0 and st["rows"]["model"]["options"][0]["key"] == "on-device" and st["router"]["client"] == "llama.cpp"
    assert fresh.run("select", "model", "on-device")[1]["model_permission"] == "missing"
    rc, pv = fresh.run(*permit_args())
    code = pv["preview"]["confirm_permission"]
    assert rc == 0 and pv["preview"]["router"]["action"] == "switch" and not (fresh.data / mb.CONSENT_FILE).exists()
    assert fresh.run(*permit_args("--confirm-permission", code))[1]["error"] == "router_switch_required"
    rc, ok = fresh.run(*permit_args("--confirm-permission", code, "--switch-router"))
    assert rc == 0 and ok["model_permission"] == "granted" and ok["router"] == {"client": "hermes", "rollback": True}
    p = subprocess.run([sys.executable, "-c", USABLE, str(fresh.core), str(fresh.data), fresh.agent],
                       capture_output=True, text=True, timeout=120, env=fresh.env)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got["summary"] == {"model": "selected", "tasks": "legacy", "messages": "legacy"}
    assert got["route"] == "on-device" and got["calls"] == 0
    assert got["sampler"]["client"] == "hermes" and got["sampler"]["location"] == "local"
    assert got["refusal"] == "no_network"                                     # offline: usable, but nothing sent
    rc, rb = fresh.run("rollback", "router")
    assert rc == 0 and rb["router_action"] == "restored" and (fresh.data / "router.json").read_bytes() == LEGACY_ROUTER


def test_fresh_process_without_or_with_a_broken_host_module_grants_nothing(fresh, tmp_path):
    plain = tmp_path / "plain"
    shutil.copytree(REPO, plain, ignore=shutil.ignore_patterns("tests", "__pycache__", "*.pyc", "hermes_host.py"))
    rc, out = fresh.run(*permit_args(), checkout=plain)                      # this checkout ships no host module
    assert rc == 1 and out["error"] == "host_unavailable"
    (fresh.prof / "synthetic-host.json").write_text(json.dumps({**fresh.spec, "fail": True}))
    rc, out = fresh.run("select", "model", "on-device")
    assert rc == 1 and out["error"] == "host_error"
    (fresh.core / "ruby" / "hermes_host.py").write_text("raise ImportError('synthetic broken host')\n")
    rc, out = fresh.run(*permit_args())
    assert rc == 1 and out["error"] == "host_error"
    assert sorted(p.name for p in fresh.data.iterdir()) == []
