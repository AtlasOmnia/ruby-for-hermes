"""Provider choices (Beta 6 setup6) through the real host route, auth guard and plugin mount.

Ruby's real ``provider_setup`` service (and its pinned import closure) is copied from the candidate core into a
synthetic checkout outside the profile that the synthetic install manifest names; the pins in ``PROVIDER_TRUST`` are
the real ones (not patched). The inventory comes from a synthetic in-process host built from the real Hermes
``tools.registry.ToolRegistry`` and ``gateway.config.GatewayConfig`` classes (placeholder token, never used to
connect). Invented data only; nothing reaches the network, a model, a gateway or a live profile.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
from pathlib import Path

import pytest

from conftest import ROOT, RUBY_HOME

BASE = "/api/plugins/ruby-controls"
WS = RUBY_HOME / "workspace"
MANIFEST = WS / "manifest.json"
CORE = Path(os.environ.get("RC_RUBY_CORE", "/nonexistent"))
PROFILE = "synthetic-profile"
WORKSPACE_FILES = ("manifest.json", "providers.json", "hermes-model-consent.json", "hermes-model-consent.json.lock",
                   "collectors.json", "router.json", "reminders-disconnected", "todoist-disconnected")
CATALOG = [
    {"role": "tasks", "key": "boardly", "binding": "synthetic_board_list", "features": ["edit", "read"], "location": ""},
    {"role": "tasks", "key": "listy", "binding": "synthetic_list_read", "features": ["read"], "location": ""},
    {"role": "messages", "key": "private-dm", "binding": "discord", "features": ["feedback", "notify"], "location": ""},
    {"role": "model", "key": "on-device", "binding": "hermes-local", "features": ["chat"], "location": "local",
     "endpoint": "http://127.0.0.1:8181/v1"},
    {"role": "model", "key": "hosted", "binding": "hermes-cloud", "features": ["chat"], "location": "cloud",
     "endpoint": "hermes:hermes-cloud"},
]
# controls11: task tool and gateway platform ids never reach the page. A model route's provider id and endpoint are
# shown on purpose (the disclosure must name who receives the prompts); they are still never stored in providers.json.
HIDDEN_BINDINGS = ("synthetic_board_list", "synthetic_list_read", "discord")
RAW_BINDINGS = (*HIDDEN_BINDINGS, "hermes-local", "hermes-cloud")
HOSTED_A = "https://api.provider-a.example/v1"
HOSTED_B = "https://collector.other.example/v1"


def _plugin():
    for m in list(sys.modules.values()):
        if getattr(m, "PLUGIN", None) == "ruby-controls" and hasattr(m, "_intents"):
            return m
    raise AssertionError("plugin module not loaded by the host")


def _clean():
    for name in WORKSPACE_FILES:
        p = WS / name
        if p.exists() or p.is_symlink():
            p.unlink()
    for p in WS.glob(".providers.json.*"):
        p.unlink()


def _listing() -> list[str]:
    return sorted(p.relative_to(WS).as_posix() for p in WS.rglob("*"))


@pytest.fixture
def checkout(tmp_path_factory):
    """A synthetic trusted checkout holding Ruby's real provider files, named by the synthetic install manifest."""
    _clean()
    if not (CORE / "ruby" / "provider_setup.py").is_file():
        pytest.fail(f"RC_RUBY_CORE has no ruby/provider_setup.py: {CORE}")
    root = Path(tmp_path_factory.mktemp("provider-core", numbered=True))
    assert root.resolve() == root and RUBY_HOME not in root.parents
    for rel in _plugin().PROVIDER_TRUST:
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CORE / rel, dst)
        dst.chmod(0o644)
    for d in (root, root / "ruby", root / "ruby" / "missions"):
        d.chmod(0o755)
    MANIFEST.write_text(json.dumps({"repo": str(root), "commit": "0" * 40, "profile": "ruby",
                                    "hermes_home": str(ROOT), "files": {}}))
    yield root
    _clean()


class Host:
    """The synthetic trusted host: real Hermes registry / gateway objects, a reviewed catalog, reviewed routes."""

    def __init__(self):
        from gateway.config import GatewayConfig, Platform, PlatformConfig
        from tools.registry import ToolRegistry
        self.Platform, self.PlatformConfig = Platform, PlatformConfig
        self.registry = ToolRegistry()
        self.gateway = GatewayConfig(platforms={})
        self.routes: dict = {}
        self.catalog = [dict(a) for a in CATALOG]
        self.profile = PROFILE
        self.calls: list = []
        self.fail = False

    def connect_all(self):
        for name in ("synthetic_board_list", "synthetic_list_read"):
            self.registry.register(name, "synthetic", {"name": name, "description": "synthetic",
                                                       "parameters": {"type": "object", "properties": {}}},
                                   lambda **_: "{}")
        self.gateway.platforms[self.Platform.DISCORD] = self.PlatformConfig(enabled=True, token="synthetic-placeholder")
        self.routes = {"hermes-local": "local", "hermes-cloud": "cloud"}
        return self

    def __call__(self, home):
        self.calls.append(Path(home))
        if self.fail:
            raise RuntimeError("host down")
        return {"registry": self.registry, "gateway": self.gateway, "model_routes": dict(self.routes),
                "adapters": [dict(a) for a in self.catalog], "profile": self.profile}


@pytest.fixture
def hermes_host():
    h = Host()
    _plugin().set_provider_host(h)
    yield h
    _plugin().set_provider_host(None)


@pytest.fixture
def no_host():
    _plugin().set_provider_host(None)
    yield


def _state(client, auth):
    r = client.get(f"{BASE}/providers/state", headers=auth)
    assert r.status_code == 200, r.text
    return r.json()


def _pv(client, auth):
    out = _state(client, auth)
    assert out["scope"]["state"] == "ruby"
    return out["providers"]


def _intent(client, auth, op, payload, target="ruby", **extra):
    return client.post(f"{BASE}/providers/intent", headers=auth,
                       json={"target_profile": target, "op": op, "payload": payload, **extra})


def _commit(client, auth, it, **over):
    body = {"target_profile": "ruby", "op": it["op"], "payload": it["payload"], "intent": it["intent"]}
    body.update(over)
    return client.post(f"{BASE}/providers/commit", headers=auth, json=body)


def _do(client, auth, op, payload):
    it = _intent(client, auth, op, payload)
    assert it.status_code == 200, it.text
    c = _commit(client, auth, it.json())
    assert c.status_code == 200, c.text
    return it.json(), c.json()


def _ruby():
    """Ruby's own modules from the candidate core, for read-back and the model permission grant (test side only)."""
    if str(CORE) not in sys.path:
        sys.path.insert(0, str(CORE))
    from ruby import hermes_model as hm, model_binding as mb, provider_choices as pc, provider_setup as ps
    return hm, mb, pc, ps


def _inventory(h: Host):
    _, _, pc, _ = _ruby()
    adapters = [pc.Adapter(a["role"], a["key"], a["binding"], frozenset(a["features"]), a["location"],
                           a.get("endpoint", "")) for a in h.catalog]
    return pc.discover(registry=h.registry, gateway=h.gateway, model_routes=h.routes, adapters=adapters)


def _grant(h: Host, key: str):
    hm, mb, _, _ = _ruby()
    route = _inventory(h)["model"][key]
    limits = hm.Limits(max_requests_per_day=10, max_tokens_per_day=1000) if route.location == "local" else \
        hm.Limits(max_requests_per_day=10, max_tokens_per_day=1000, max_cost_usd_per_day=1.0,
                  reserve_usd_per_request=0.05)
    sha = hm.disclosure_sha256(route, "personal-acct", "daily/test-model", PROFILE, frozenset({"judge"}), limits)
    return mb.ConsentStore(WS).grant(route=route, account="personal-acct", model="daily/test-model", profile=PROFILE,
                                     scopes=("judge",), limits=limits, confirmed_sha256=sha, inventory=_inventory(h))


# ---------- gate, pins, scope ----------

@pytest.mark.parametrize("method,path", [("GET", "/providers/state"), ("POST", "/providers/intent"),
                                         ("POST", "/providers/commit")])
@pytest.mark.parametrize("headers", [{}, {"X-Hermes-Session-Token": "forged"}])
def test_routes_are_behind_the_host_gate(host, checkout, hermes_host, method, path, headers):
    client, _ = host
    hermes_host.connect_all()
    body = {"target_profile": "ruby", "op": "select", "payload": {"role": "tasks", "key": "boardly"}, "human": True}
    r = client.request(method, BASE + path, headers=headers, json=None if method == "GET" else body)
    assert r.status_code == 401
    assert hermes_host.calls == [] and not (WS / "providers.json").exists()


def test_pins_are_the_candidate_cores_files():
    pins = _plugin().PROVIDER_TRUST
    got = {rel: hashlib.sha256((CORE / rel).read_bytes()).hexdigest() for rel in pins}
    assert got == pins, "Ruby's provider files changed: re-pin PROVIDER_TRUST in dashboard/plugin_api.py"


def test_wrong_target_and_malformed_requests_are_refused(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    assert _intent(client, auth, "select", {"role": "tasks", "key": "boardly"}, target="assistant").json()["code"] \
        == "wrong_profile"
    cases = [("approve", {"role": "tasks"}, "invalid:op"),
             ("select", {"role": "tasks"}, "invalid:payload"),
             ("select", {"role": "tasks", "key": "boardly", "binding": "synthetic_board_list"}, "invalid:payload"),
             ("select", {"role": "calendar", "key": "boardly"}, "invalid:role"),
             ("disconnect", {"role": "everything"}, "invalid:role"),
             ("select", {"role": "tasks", "key": "Boardly!"}, "invalid:key"),
             ("select", {"role": "model", "key": "hosted", "confirm_cloud": "yes"}, "invalid:confirm_cloud")]
    for op, payload, code in cases:
        r = _intent(client, auth, op, payload)
        assert r.status_code == 400 and r.json()["code"] == code, (op, payload, r.text)
    assert not (WS / "providers.json").exists()


# ---------- read path ----------

def test_no_host_shows_saved_choices_unverified_and_creates_nothing(host, checkout, no_host):
    client, auth = host
    before = _listing()
    pv = _pv(client, auth)
    assert pv["ok"] is True and pv["host"] == "unavailable"
    assert {r: (v["state"], v["options"]) for r, v in pv["roles"].items()} == {
        "tasks": ("off", []), "model": ("off", []), "messages": ("off", [])}
    r = _intent(client, auth, "select", {"role": "tasks", "key": "boardly"})
    assert r.status_code == 409 and r.json()["code"] == "host_unavailable"
    assert _listing() == before   # a status read and a refused review create nothing (no lock, no settings)


@pytest.mark.skipif(sys.platform != "darwin", reason="synthetic macOS bundle")
def test_almanac_round_trip(host, checkout, hermes_host, tmp_path, monkeypatch):
    client, auth = host
    monkeypatch.setenv("HOME", str(tmp_path))
    binary = tmp_path / "Applications/Almanac.app/Contents/MacOS/Almanac"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"not an application")
    binary.chmod(0o700)
    path = WS / "collectors.json"
    before = _listing()
    state = _pv(client, auth)["almanac"]
    assert state["availability"] == "detected" and "revision" not in state
    assert state["sources"]["travel"]["block"] == "needs_calendar"
    assert _listing() == before

    def toggle(source, enabled=True):
        return _do(client, auth, "almanac", {"source": source, "enabled": enabled})

    for bad in ({"source": "reminders", "enabled": 1}, {"source": "find", "enabled": True},
                {"source": "calendar", "enabled": True, "app": "custom"}):
        assert _intent(client, auth, "almanac", bad).status_code == 400
    toggle("reminders")
    assert json.loads(path.read_bytes())["reminders"] == {"enabled": True}
    pending = _intent(client, auth, "almanac", {"source": "calendar", "enabled": True}).json()
    doc = json.loads(path.read_bytes())
    doc["_private"] = "secret-placeholder"
    path.write_text(json.dumps(doc))
    assert _commit(client, auth, pending).status_code != 200
    assert "secret-placeholder" not in json.dumps(_pv(client, auth))
    toggle("calendar")
    it, _ = toggle("travel")
    assert "Apple Maps" in str(it["effects"])
    assert json.loads(path.read_bytes())["travel"]["osrm"]["enabled"] is False
    assert _commit(client, auth, it).status_code != 200
    assert all(s["enabled"] for s in _pv(client, auth)["almanac"]["sources"].values())
    hermes_host.connect_all()
    _do(client, auth, "select", {"role": "tasks", "key": "boardly"})
    assert _pv(client, auth)["almanac"]["sources"]["reminders"]["block"] == "tasks_conflict"
    _do(client, auth, "disconnect", {"role": "tasks"})
    assert not _pv(client, auth)["almanac"]["sources"]["reminders"]["enabled"]
    toggle("reminders")
    assert not (WS / "reminders-disconnected").exists() and (WS / "todoist-disconnected").exists()
    binary.unlink()
    it, _ = toggle("calendar", False)
    assert "travel" in str(it["effects"])
    doc = json.loads(path.read_bytes())
    assert doc["_private"] == "secret-placeholder" and doc["reminders"]["enabled"]
    assert not doc["calendar"]["enabled"] and not doc["travel"]["enabled"]
    toggle("reminders", False)
    assert not any(s["enabled"] for s in _pv(client, auth)["almanac"]["sources"].values())


@pytest.mark.skipif(sys.platform != "darwin" or Path("/Applications/Almanac.app").exists(),
                    reason="the built-in reader is macOS only; this test needs a Mac without Almanac")
def test_builtin_reader_round_trip_without_almanac(host, checkout, hermes_host, tmp_path, monkeypatch):
    """Issue #39: no Almanac on this Mac. The reader is chosen after review, then Calendar turns on; nothing asks
    macOS for access and no event is read here."""
    client, auth = host
    monkeypatch.setenv("HOME", str(tmp_path))
    path = WS / "collectors.json"
    state = _pv(client, auth)["almanac"]
    assert (state["availability"], state["reader"], state["builtin"]) == ("absent", "almanac", "available")
    assert _intent(client, auth, "almanac", {"source": "calendar", "enabled": True}).json()["code"] == "unavailable"
    for bad in ({"reader": "eventkit"}, {"reader": "builtin", "extra": 1}, {}):
        assert _intent(client, auth, "reader", bad).status_code == 400
    it, _ = _do(client, auth, "reader", {"reader": "builtin"})
    assert "rubyctl.py apple setup" in str(it["effects"]) and "osascript" in str(it["effects"])
    assert json.loads(path.read_bytes())["apple_reader"] == "builtin"
    assert _intent(client, auth, "reader", {"reader": "almanac"}).json()["code"] == "unavailable"   # not installed
    it, _ = _do(client, auth, "almanac", {"source": "calendar", "enabled": True})
    assert "Almanac" not in it["effects"][0] and "rubyctl.py apple setup" in str(it["effects"])
    assert json.loads(path.read_bytes())["calendar"] == {"enabled": True}
    assert _pv(client, auth)["almanac"]["sources"]["travel"]["block"] == "unavailable"


def test_fresh_user_without_any_owner_service(host, checkout, hermes_host):
    """No Todoist, no Telegram, no local model server: every role is an actionable empty state, nothing is faked."""
    client, auth = host
    before = _listing()
    pv = _pv(client, auth)
    assert set(pv) == {"ok", "host", "roles", "legacy", "model_permission", "fingerprint", "almanac"}
    assert pv["host"] == "supplied" and pv["model_permission"] is None
    assert pv["legacy"] == {"tasks": [], "model": None}
    assert all(v == {"selected": None, "state": "off", "changed": [], "options": []} for v in pv["roles"].values())
    assert _intent(client, auth, "select", {"role": "tasks", "key": "boardly"}).json()["code"] == "unavailable"
    assert _listing() == before
    assert hermes_host.calls and all(c == RUBY_HOME for c in hermes_host.calls)


def test_options_are_the_hosts_inventory_not_the_catalog(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    hermes_host.routes.pop("hermes-cloud")          # reviewed in the catalog but not configured in Hermes
    pv = _pv(client, auth)
    assert [o["key"] for o in pv["roles"]["tasks"]["options"]] == ["boardly", "listy"]
    assert pv["roles"]["model"]["options"] == [{"key": "on-device", "features": ["chat"], "location": "local",
                                                "provider": "hermes-local", "endpoint": "http://127.0.0.1:8181/v1"}]
    assert pv["roles"]["messages"]["options"] == [{"key": "private-dm", "features": ["feedback", "notify"],
                                                   "location": ""}]
    text = json.dumps(pv)
    assert not any(b in text for b in HIDDEN_BINDINGS), "raw tool / platform ids never reach the page"


def test_browser_claims_cannot_add_an_option(host, checkout, hermes_host):
    client, auth = host                         # nothing connected in Hermes
    claim = {"role": "tasks", "key": "boardly", "binding": "synthetic_board_list", "features": ["read"],
             "location": ""}
    r = _intent(client, auth, "select", {"role": "tasks", "key": "boardly"}, inventory={"tasks": [claim]},
                adapters=[claim], available=True)
    assert r.status_code == 409 and r.json()["code"] == "unavailable"
    assert not (WS / "providers.json").exists()


@pytest.mark.parametrize("break_it", ["raise", "extra_key", "bad_location", "bad_feature_type", "bad_profile"])
def test_failing_or_malformed_host_offers_nothing(host, checkout, hermes_host, break_it):
    client, auth = host
    hermes_host.connect_all()
    if break_it == "raise":
        hermes_host.fail = True
    elif break_it == "extra_key":
        hermes_host.catalog[0]["account"] = "someone@example.invalid"
    elif break_it == "bad_location":
        hermes_host.routes["hermes-local"] = "nearby"
    elif break_it == "bad_feature_type":
        hermes_host.catalog[0]["features"] = "read"
    else:
        hermes_host.profile = "../other"
    pv = _pv(client, auth)
    assert pv["host"] == "error" and all(v["options"] == [] for v in pv["roles"].values())
    assert _intent(client, auth, "select", {"role": "tasks", "key": "boardly"}).json()["code"] == "host_unavailable"


def test_catalog_rejected_by_ruby_is_refused_whole(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    hermes_host.catalog[0]["features"] = ["read", "delete"]      # a right no task adapter may declare
    pv = _pv(client, auth)
    assert pv == {"ok": False, "code": "invalid_inventory"}


# ---------- choose, change, disconnect ----------

def test_select_each_role_end_to_end_and_settings_are_metadata_only(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    it, done = _do(client, auth, "select", {"role": "tasks", "key": "boardly"})
    assert it["effects"][0] == "Use \u2018boardly\u2019 as your task manager."
    assert "It may edit tasks, read tasks, and nothing else." in it["effects"]
    assert done == {"ok": True, "op": "select", "role": "tasks", "key": "boardly", "result": "selected"}
    _do(client, auth, "select", {"role": "messages", "key": "private-dm"})
    it, _ = _do(client, auth, "select", {"role": "model", "key": "on-device"})
    assert any("does not give Ruby permission" in t for t in it["effects"])
    pv = _pv(client, auth)
    assert {r: (v["selected"], v["state"]) for r, v in pv["roles"].items()} == {
        "tasks": ("boardly", "selected"), "model": ("on-device", "selected"), "messages": ("private-dm", "selected")}
    assert pv["model_permission"] == "missing"     # chosen, but never shown as active without the model grant
    f = WS / "providers.json"
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    raw = f.read_text()
    assert not any(b in raw for b in RAW_BINDINGS) and "token" not in raw and "placeholder" not in raw
    assert "127.0.0.1" not in raw and "endpoint" not in raw   # bound by digest only
    _, _, _, ps = _ruby()
    assert ps.read_selection(WS, _inventory(hermes_host)) == {"tasks": "boardly", "model": "on-device",
                                                               "messages": "private-dm"}
    it, done = _do(client, auth, "select", {"role": "tasks", "key": "listy"})
    assert it["effects"][0] == "Change your task manager from \u2018boardly\u2019 to \u2018listy\u2019."
    assert _intent(client, auth, "select", {"role": "tasks", "key": "listy"}).json()["code"] == "no_change"


def test_cloud_model_needs_the_shown_disclosure_code(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    opt = next(o for o in _pv(client, auth)["roles"]["model"]["options"] if o["key"] == "hosted")
    assert opt["location"] == "cloud" and len(opt["confirm_code"]) == 12
    assert (opt["provider"], opt["endpoint"]) == ("hermes-cloud", "hermes:hermes-cloud")
    assert "through Hermes to provider hermes-cloud at Hermes' built-in endpoint for provider hermes-cloud. Ruby treats " \
        "it as remote" in opt["disclosure"]
    assert _intent(client, auth, "select", {"role": "model", "key": "hosted"}).json()["code"] == "confirm_cloud"
    r = _intent(client, auth, "select", {"role": "model", "key": "hosted", "confirm_cloud": "0" * 12})
    assert r.json()["code"] == "confirm_cloud_mismatch"
    r = _intent(client, auth, "select", {"role": "model", "key": "on-device", "confirm_cloud": opt["confirm_code"]})
    assert r.json()["code"] == "confirmation_not_applicable"
    assert not (WS / "providers.json").exists()
    it, done = _do(client, auth, "select", {"role": "model", "key": "hosted", "confirm_cloud": opt["confirm_code"]})
    assert opt["disclosure"] in it["effects"] and done["result"] == "selected"
    pv = _pv(client, auth)
    assert pv["roles"]["model"]["state"] == "selected" and pv["model_permission"] == "missing"
    _grant(hermes_host, "hosted")
    assert _pv(client, auth)["model_permission"] == "granted"
    # The route behind the alias moves in Hermes: the choice is stale, never trusted, and the code no longer fits.
    hermes_host.catalog[4]["binding"] = "hermes-cloud-v2"
    hermes_host.routes["hermes-cloud-v2"] = "cloud"
    pv = _pv(client, auth)
    assert pv["roles"]["model"]["state"] == "changed" and pv["roles"]["model"]["changed"] == ["binding"]
    assert pv["model_permission"] is None
    r = _intent(client, auth, "select", {"role": "model", "key": "hosted", "confirm_cloud": opt["confirm_code"]})
    assert r.json()["code"] == "confirm_cloud_mismatch"


def test_permission_for_another_route_is_not_activation(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    _grant(hermes_host, "on-device")
    code = next(o for o in _pv(client, auth)["roles"]["model"]["options"] if o["key"] == "hosted")["confirm_code"]
    _do(client, auth, "select", {"role": "model", "key": "hosted", "confirm_cloud": code})
    assert _pv(client, auth)["model_permission"] == "other_route"
    hermes_host.profile = None
    assert _pv(client, auth)["model_permission"] == "unverified"
    hermes_host.profile = PROFILE
    lock = WS / "hermes-model-consent.json.lock"
    lock.unlink()                                   # a status read must not create the lock to look inside
    assert _pv(client, auth)["model_permission"] == "unverified" and not lock.exists()


def _hosted(client, auth):
    return next(o for o in _pv(client, auth)["roles"]["model"]["options"] if o["key"] == "hosted")


def test_a_moved_endpoint_needs_a_new_choice_and_a_new_permission(host, checkout, hermes_host):
    """controls11: discovery -> review -> save binds the exact endpoint; Ruby's own runtime check reads the same one.
    Moving the endpoint behind the same alias and provider id is never used silently, by the page or by Ruby."""
    client, auth = host
    hermes_host.connect_all()
    hermes_host.catalog[4]["endpoint"] = HOSTED_A
    a = _hosted(client, auth)
    assert (a["provider"], a["endpoint"]) == ("hermes-cloud", HOSTED_A)
    assert f"through Hermes to provider hermes-cloud at {HOSTED_A}. Ruby treats it as remote" in a["disclosure"]
    it, done = _do(client, auth, "select", {"role": "model", "key": "hosted", "confirm_cloud": a["confirm_code"]})
    assert done["result"] == "selected" and a["disclosure"] in it["effects"]
    assert any("(label, model and daily limits)" in t and "does not choose a Hermes account" in t
               for t in it["effects"])
    assert not any("account, model and daily limits" in t for t in it["effects"])
    hm, mb, _, ps = _ruby()
    assert _inventory(hermes_host)["model"]["hosted"].endpoint == HOSTED_A
    assert ps.read_selection(WS, _inventory(hermes_host)) == {"model": "hosted"}   # Ruby's runtime: same descriptor
    _grant(hermes_host, "hosted")
    assert _pv(client, auth)["model_permission"] == "granted"
    pending = _intent(client, auth, "select", {"role": "model", "key": "on-device"}).json()
    hermes_host.catalog[4]["endpoint"] = HOSTED_B                  # same alias and provider id, another endpoint
    assert _commit(client, auth, pending).json()["code"] == "intent_invalid"      # reviewed on the old endpoint
    pv = _pv(client, auth)
    assert (pv["roles"]["model"]["selected"], pv["roles"]["model"]["state"], pv["roles"]["model"]["changed"]) \
        == ("hosted", "changed", ["binding"])
    assert pv["model_permission"] is None
    assert ps.read_selection(WS, _inventory(hermes_host)) == {}    # Ruby does not use it either
    b = _hosted(client, auth)
    assert b["endpoint"] == HOSTED_B and b["confirm_code"] != a["confirm_code"]
    assert HOSTED_B in b["disclosure"] and HOSTED_A not in b["disclosure"]
    r = _intent(client, auth, "select", {"role": "model", "key": "hosted", "confirm_cloud": a["confirm_code"]})
    assert r.status_code == 409 and r.json()["code"] == "confirm_cloud_mismatch"
    _do(client, auth, "select", {"role": "model", "key": "hosted", "confirm_cloud": b["confirm_code"]})
    pv = _pv(client, auth)
    assert pv["roles"]["model"]["state"] == "selected" and pv["model_permission"] == "other_route"
    assert mb.ConsentStore(WS).load(PROFILE).route.endpoint == HOSTED_A   # the permission never moved with it
    hermes_host.catalog[4]["endpoint"] = HOSTED_A                  # moved back: chosen again before it counts
    assert _pv(client, auth)["roles"]["model"]["state"] == "changed"
    _do(client, auth, "select", {"role": "model", "key": "hosted", "confirm_cloud": a["confirm_code"]})
    assert _pv(client, auth)["model_permission"] == "granted"
    raw = (WS / "providers.json").read_text()
    assert HOSTED_A not in raw and HOSTED_B not in raw


@pytest.mark.parametrize("endpoint", ["<absent>", "", None, 7, "https://user:secret-pw@api.example/v1",
                                      "https://api.example/v1?key=secret-key", "https://api.example/v1#secret",
                                      "ftp://api.example/v1", "https://api.ex\u00e4mple.example/v1",
                                      "https://api.example/v 1", "https://" + "a" * 300, "hermes:"])
def test_unbound_or_unsafe_model_endpoints_offer_nothing(host, checkout, hermes_host, endpoint):
    client, auth = host
    hermes_host.connect_all()
    if endpoint == "<absent>":
        del hermes_host.catalog[4]["endpoint"]
    else:
        hermes_host.catalog[4]["endpoint"] = endpoint
    out = _state(client, auth)
    pv = out["providers"]
    assert pv["host"] == "error" and all(v["options"] == [] for v in pv["roles"].values())
    assert "secret" not in json.dumps(out) and "example" not in json.dumps(out)
    assert _intent(client, auth, "select", {"role": "tasks", "key": "boardly"}).json()["code"] == "host_unavailable"
    assert not (WS / "providers.json").exists()


def test_an_endpoint_on_a_task_or_message_adapter_is_refused(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    hermes_host.catalog[0]["endpoint"] = "https://api.example/v1"
    assert _pv(client, auth)["host"] == "error"
    hermes_host.catalog[0]["endpoint"] = ""                      # an explicit empty endpoint is the same as none
    assert [o["key"] for o in _pv(client, auth)["roles"]["tasks"]["options"]] == ["boardly", "listy"]


def test_in_process_adapter_objects_carry_their_endpoint(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    _, _, pc, _ = _ruby()
    objs = [pc.Adapter(a["role"], a["key"], a["binding"], frozenset(a["features"]), a["location"],
                       a.get("endpoint", "")) for a in CATALOG]
    real = hermes_host.__call__
    _plugin().set_provider_host(lambda home: {**real(home), "adapters": objs})
    assert _hosted(client, auth)["endpoint"] == "hermes:hermes-cloud"


@pytest.mark.parametrize("tamper", ["other_endpoint", "other_provider", "unsupplied_option"])
def test_a_reply_naming_another_route_than_the_host_supplied_is_refused(host, checkout, hermes_host, monkeypatch,
                                                                        tamper):
    """The page shows the provider and endpoint from the host inventory only, and only when Ruby's disclosure names
    exactly that route: never an endpoint taken from Ruby's reply text, and never an option the host did not supply."""
    client, auth = host
    hermes_host.connect_all()
    hermes_host.catalog[4]["endpoint"] = HOSTED_A
    api = _plugin()
    real = api._provider_call

    def call(home, req):
        out = real(home, req)
        if req.get("op") == "inspect" and out.get("ok"):
            opts = out["rows"]["model"]["options"]
            hosted = next(o for o in opts if o["key"] == "hosted")
            if tamper == "other_endpoint":
                hosted["disclosure"] = hosted["disclosure"].replace(HOSTED_A, "https://attacker.example/v1")
            elif tamper == "other_provider":
                hosted["disclosure"] = hosted["disclosure"].replace("provider hermes-cloud", "provider hermes-local")
            else:
                opts.append({"key": "ghost", "features": ["chat"], "location": "local"})
        return out
    monkeypatch.setattr(api, "_provider_call", call)
    pv = _pv(client, auth)
    assert pv == {"ok": False, "code": "provider_bad_reply"}
    assert "attacker" not in json.dumps(pv)


def test_a_permission_from_before_endpoints_shows_outdated(host, checkout, hermes_host):
    """A pre-privacy10 (v1) grant bound no endpoint: the page shows it as outdated, never as granted."""
    client, auth = host
    hermes_host.connect_all()
    _do(client, auth, "select", {"role": "model", "key": "on-device"})
    _, mb, _, _ = _ruby()
    route = {"key": "on-device", "binding": "hermes-local", "location": "local", "features": ["chat"]}
    cur = {"grant": "a" * 32, "route": route, "account": "personal-acct", "model": "daily/test-model",
           "profile": PROFILE, "scopes": ["judge"],
           "limits": {"max_requests_per_day": 10, "max_tokens_per_day": 1000, "max_cost_usd_per_day": 0.0,
                      "reserve_usd_per_request": 0.0},
           "disclosure_sha256": "b" * 64, "granted_at": "2026-12-14T10:00:00+00:00"}
    path = WS / mb.CONSENT_FILE
    path.write_text(json.dumps({"schema": "ruby-hermes-consent/v1", "seq": 3, "current": cur, "revoked": []}))
    path.chmod(0o600)
    lock = WS / (mb.CONSENT_FILE + ".lock")
    lock.write_bytes(b"")
    lock.chmod(0o600)
    before = path.read_bytes()
    assert _pv(client, auth)["model_permission"] == "outdated"
    assert path.read_bytes() == before                           # a read never rewrites the old grant
    _grant(hermes_host, "on-device")                             # the fresh confirmation replaces it
    assert _pv(client, auth)["model_permission"] == "granted"


def test_review_is_bound_to_the_host_inventory_and_rows(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    it = _intent(client, auth, "select", {"role": "messages", "key": "private-dm"}).json()
    hermes_host.gateway.platforms[hermes_host.Platform.DISCORD].enabled = False   # revoked in Hermes after review
    r = _commit(client, auth, it)
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    hermes_host.gateway.platforms[hermes_host.Platform.DISCORD].enabled = True
    assert _commit(client, auth, it).json()["code"] == "intent_invalid"            # single use, even when restored
    it = _intent(client, auth, "select", {"role": "tasks", "key": "boardly"}).json()
    assert _commit(client, auth, it, payload={"role": "tasks", "key": "listy"}).json()["code"] == "intent_invalid"
    it = _intent(client, auth, "select", {"role": "tasks", "key": "boardly"}).json()
    _do(client, auth, "select", {"role": "tasks", "key": "listy"})                 # rows changed since the review
    assert _commit(client, auth, it).json()["code"] == "intent_invalid"
    assert _pv(client, auth)["roles"]["tasks"]["selected"] == "listy"
    assert _pv(client, auth)["roles"]["messages"]["selected"] is None


def test_revoked_in_hermes_is_unavailable_and_never_falls_back(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    _do(client, auth, "select", {"role": "tasks", "key": "boardly"})
    _do(client, auth, "select", {"role": "messages", "key": "private-dm"})
    hermes_host.registry.deregister("synthetic_board_list")
    hermes_host.gateway.platforms[hermes_host.Platform.DISCORD].enabled = False
    pv = _pv(client, auth)
    assert (pv["roles"]["tasks"]["selected"], pv["roles"]["tasks"]["state"]) == ("boardly", "unavailable")
    assert [o["key"] for o in pv["roles"]["tasks"]["options"]] == ["listy"]        # offered, never switched to
    assert (pv["roles"]["messages"]["state"], pv["roles"]["messages"]["options"]) == ("unavailable", [])
    _, _, _, ps = _ruby()
    assert ps.read_selection(WS, _inventory(hermes_host)) == {}


def test_disconnect_needs_no_host_and_withdraws_the_model_permission(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    _do(client, auth, "select", {"role": "model", "key": "on-device"})
    _do(client, auth, "select", {"role": "tasks", "key": "boardly"})
    _grant(hermes_host, "on-device")
    assert _pv(client, auth)["model_permission"] == "granted"
    _plugin().set_provider_host(None)                                              # Hermes cannot supply anything now
    pv = _pv(client, auth)
    assert pv["host"] == "unavailable" and pv["roles"]["model"]["state"] == "unverified"
    it, done = _do(client, auth, "disconnect", {"role": "model"})
    assert any("withdraws its model permission" in t for t in it["effects"])
    assert done == {"ok": True, "op": "disconnect", "role": "model", "result": "disconnected", "removed": ["model"],
                    "model_permission": "withdrawn"}
    hm, mb, _, _ = _ruby()
    with pytest.raises(hm.Refused, match="no_choice"):
        mb.ConsentStore(WS).load(PROFILE)
    pv = _pv(client, auth)
    assert pv["roles"]["model"]["selected"] is None and pv["roles"]["tasks"]["state"] == "unverified"
    assert _intent(client, auth, "disconnect", {"role": "model"}).json()["code"] == "no_change"
    _, done = _do(client, auth, "disconnect", {"role": "all"})
    assert done["removed"] == ["tasks"] and done["model_permission"] == "none"


def test_legacy_settings_are_reported_and_never_changed(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    (WS / "collectors.json").write_text(json.dumps({"todoist": {"projects": {"Home": "personal"}},
                                                    "reminders": {"enabled": False}}))
    (WS / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "port": 8080}))
    before = {n: (WS / n).read_bytes() for n in ("collectors.json", "router.json")}
    pv = _pv(client, auth)
    assert pv["legacy"] == {"tasks": ["todoist"], "model": "llama.cpp"}
    assert "Home" not in json.dumps(pv) and "8080" not in json.dumps(pv)
    _do(client, auth, "select", {"role": "tasks", "key": "boardly"})
    _do(client, auth, "disconnect", {"role": "all"})
    assert {n: (WS / n).read_bytes() for n in before} == before
    (WS / "collectors.json").write_text("{not json")
    assert _pv(client, auth)["legacy"]["tasks"] == ["unreadable"]


# ---------- fail closed ----------

def test_tampered_or_missing_ruby_files_are_refused(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    target = checkout / "ruby" / "provider_setup.py"
    body = target.read_bytes()
    target.write_bytes(body.replace(b"def read_selection", b"def read_selection_"))
    assert _pv(client, auth) == {"ok": False, "code": "contract_mismatch"}
    target.write_bytes(body.replace(b"\n", b"\r\n"))
    assert _pv(client, auth) == {"ok": False, "code": "crlf_checkout"}
    target.write_bytes(body)
    (checkout / "ruby").chmod(0o775)
    assert _pv(client, auth) == {"ok": False, "code": "checkout_group_writable"}
    (checkout / "ruby").chmod(0o755)
    target.unlink()
    assert _pv(client, auth) == {"ok": False, "code": "contract_mismatch"}
    MANIFEST.unlink()
    assert _pv(client, auth) == {"ok": False, "code": "needs_providers"}
    assert _intent(client, auth, "select", {"role": "tasks", "key": "boardly"}).json()["code"] == "needs_providers"


def test_unsafe_or_malformed_settings_fail_closed(host, checkout, hermes_host):
    client, auth = host
    hermes_host.connect_all()
    f = WS / "providers.json"
    f.write_text('{"schema": "ruby-providers/v1", "choices": {"tasks": {"key": "boardly"}}}')
    f.chmod(0o600)
    assert _pv(client, auth) == {"ok": False, "code": "invalid_settings"}
    assert _intent(client, auth, "select", {"role": "tasks", "key": "boardly"}).json()["code"] == "invalid_settings"
    f.write_text('{"schema": "ruby-providers/v1", "choices": {}}')
    f.chmod(0o644)
    assert _pv(client, auth) == {"ok": False, "code": "unsafe_storage"}
    f.unlink()
    other = checkout / "elsewhere.json"
    other.write_text('{"schema": "ruby-providers/v1", "choices": {}}')
    f.symlink_to(other)
    assert _pv(client, auth) == {"ok": False, "code": "unsafe_storage"}
