"""controls8: the Choices tab discovers Hermes Kanban without ``set_provider_host``.

Through the REAL host app (``hermes_cli.web_server.app``, its auth gate and plugin mount) in the synthetic root of
``scripts/run_backend_tests.sh``. No in-process host is installed: the backend runs Ruby's pinned profile host
(``ruby.hermes_host.setup_inventory``, ``HOST_TRUST``) from the trusted checkout in a child process against the real
installed Hermes registry, built-in Kanban tools and profile checks. The only switch is the profile's own
``toolsets`` entry in its ``config.yaml``, exactly as an owner would set it in Hermes. Synthetic data only.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT, RUBY_HOME

BASE = "/api/plugins/ruby-controls"
WS = RUBY_HOME / "workspace"
MANIFEST = WS / "manifest.json"
CONFIG = RUBY_HOME / "config.yaml"
CORE = Path(os.environ.get("RC_RUBY_CORE", "/nonexistent"))
KANBAN = {"key": "hermes_kanban", "features": ["read"], "location": ""}
WORKSPACE_FILES = ("manifest.json", "providers.json", "hermes-model-consent.json", "hermes-model-consent.json.lock",
                   "router.json", "router-switch.json")
# controls11: loopback endpoints in the profile's own config.yaml. Never dialed (no model call is made); Ruby treats
# them as remote anyway, because a server on this computer may forward the prompts anywhere.
MODEL_A = "http://127.0.0.1:9/v1"
MODEL_B = "http://127.0.0.1:10/v1"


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


def _tree(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))


def _snapshots() -> list[str]:
    import tempfile
    return sorted(p.name for p in Path(tempfile.gettempdir()).glob("rc-host-*"))


@pytest.fixture
def checkout(tmp_path_factory):
    """A synthetic trusted checkout with Ruby's real provider and host files, named by the install manifest."""
    _clean()
    api = _plugin()
    if not (CORE / api.HOST_ENTRY).is_file():
        pytest.fail(f"RC_RUBY_CORE has no {api.HOST_ENTRY}: {CORE}")
    root = Path(tmp_path_factory.mktemp("host-core", numbered=True))
    assert root.resolve() == root and RUBY_HOME not in root.parents
    for rel in sorted({*api.PROVIDER_TRUST, *api.HOST_TRUST}):
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CORE / rel, dst)
        dst.chmod(0o644)
    for d in (root, *(p for p in root.rglob("*") if p.is_dir())):
        d.chmod(0o755)
    MANIFEST.write_text(json.dumps({"repo": str(root), "commit": "0" * 40, "profile": "ruby",
                                    "hermes_home": str(RUBY_HOME.parent.parent), "files": {}}))
    api.set_provider_host(None)          # nothing installed in-process: discovery is the built-in host's own
    yield root
    _clean()


@pytest.fixture
def toolsets():
    """Set this profile's Hermes ``toolsets`` (what ``hermes tools`` writes); restores the config afterwards."""
    before = CONFIG.read_bytes()

    def put(names):
        CONFIG.write_bytes(before + ("toolsets:\n" + "".join(f"  - {n}\n" for n in names)
                                     if names else "toolsets: []\n").encode())
    yield put
    CONFIG.write_bytes(before)


@pytest.fixture
def model_route():
    """Set this profile's main Hermes model to a custom endpoint (what ``hermes model`` writes), no toolsets."""
    before = CONFIG.read_bytes()

    def put(base_url):
        CONFIG.write_bytes(before + ("toolsets: []\nmodel:\n  provider: custom\n  default: synthetic-model\n"
                                     f"  base_url: {base_url}\n").encode())
    yield put
    CONFIG.write_bytes(before)


@pytest.fixture
def calls(monkeypatch):
    api = _plugin()
    real, seen = api._builtin_host, []

    def spy(home):
        got = real(home)
        seen.append((Path(home), got[1]))
        return got
    monkeypatch.setattr(api, "_builtin_host", spy)
    return seen


def _pv(client, auth, keep=None):
    r = client.get(f"{BASE}/providers/state", headers=auth)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["scope"]["state"] == "ruby"
    if keep:
        _keep(keep, out)
    return out["providers"]


def _keep(name, doc):
    """The real replies, kept in the disposable root for the jsdom suite's provenance (evidence only)."""
    path = ROOT / "discovery-views.json"
    views = json.loads(path.read_text()) if path.exists() else {}
    views[name] = doc
    path.write_text(json.dumps(views, indent=1, sort_keys=True))


def _intent(client, auth, op, payload):
    return client.post(f"{BASE}/providers/intent", headers=auth,
                       json={"target_profile": "ruby", "op": op, "payload": payload})


def _commit(client, auth, it):
    return client.post(f"{BASE}/providers/commit", headers=auth,
                       json={"target_profile": "ruby", "op": it["op"], "payload": it["payload"],
                             "intent": it["intent"]})


def test_host_pins_are_the_candidate_cores_files(host):
    pins = _plugin().HOST_TRUST
    got = {rel: hashlib.sha256((CORE / rel).read_bytes()).hexdigest() for rel in pins}
    assert got == pins, "Ruby's host files changed: re-pin HOST_TRUST in dashboard/plugin_api.py"
    shared = set(pins) & set(_plugin().PROVIDER_TRUST)
    assert shared and all(pins[r] == _plugin().PROVIDER_TRUST[r] for r in shared)


def test_kanban_is_discovered_chosen_and_withdrawn_without_set_provider_host(host, checkout, toolsets, calls):
    client, auth = host
    toolsets(["kanban"])
    home_before, snaps_before = _tree(RUBY_HOME), _snapshots()
    pv = _pv(client, auth, keep="kanban_offered")
    assert pv["host"] == "supplied", pv
    assert pv["roles"]["tasks"]["options"] == [KANBAN]
    assert pv["roles"]["model"]["options"] == [] and pv["roles"]["messages"]["options"] == []
    assert "kanban_list" not in json.dumps(pv)                       # the raw tool id never reaches the page
    assert _pv(client, auth)["roles"]["tasks"]["options"] == [KANBAN]
    # Reads leave no snapshot and write nothing of Ruby's. The only new files allowed are Hermes' own bounded (5),
    # content-deduplicated last-known-good copies of this profile's config.yaml (``hermes_cli.config_backups``), which
    # any Hermes process (this dashboard included) writes when it loads a changed config.yaml for its home.
    after = _tree(RUBY_HOME)
    added = set(after) - set(home_before)
    assert set(home_before) <= set(after) and _snapshots() == snaps_before
    assert [a for a in after if a.startswith("workspace")] == [a for a in home_before if a.startswith("workspace")]
    assert all(a in ("backups", "backups/config") or a.startswith("backups/config/config.yaml.good.") for a in added), added
    assert calls == [(RUBY_HOME, "supplied")] * 2                    # the scoped profile home, nothing else
    it = _intent(client, auth, "select", {"role": "tasks", "key": "hermes_kanban"})
    assert it.status_code == 200, it.text
    _keep("kanban_intent", it.json())
    assert it.json()["effects"][:2] == ["Use \u2018hermes_kanban\u2019 as your task manager.",
                                        "It may read tasks, and nothing else."]
    done = _commit(client, auth, it.json())
    assert done.status_code == 200, done.text
    _keep("kanban_commit", done.json())
    assert done.json() == {"ok": True, "op": "select", "role": "tasks", "key": "hermes_kanban", "result": "selected"}
    pv = _pv(client, auth, keep="kanban_selected")
    assert (pv["roles"]["tasks"]["selected"], pv["roles"]["tasks"]["state"]) == ("hermes_kanban", "selected")
    assert "kanban_list" not in (WS / "providers.json").read_text()
    # The owner turns the toolset off in Hermes: the choice is unavailable, never replaced or treated as working.
    toolsets([])
    pv = _pv(client, auth, keep="kanban_revoked")
    assert pv["host"] == "supplied"
    assert (pv["roles"]["tasks"]["selected"], pv["roles"]["tasks"]["state"], pv["roles"]["tasks"]["options"]) \
        == ("hermes_kanban", "unavailable", [])
    r = _intent(client, auth, "select", {"role": "tasks", "key": "hermes_kanban"})
    assert r.status_code == 409 and r.json()["code"] == "unavailable"
    it = _intent(client, auth, "disconnect", {"role": "tasks"}).json()
    assert _commit(client, auth, it).json()["removed"] == ["tasks"]
    assert _snapshots() == snaps_before


def test_review_is_bound_to_what_hermes_exposed(host, checkout, toolsets):
    client, auth = host
    toolsets(["kanban"])
    it = _intent(client, auth, "select", {"role": "tasks", "key": "hermes_kanban"}).json()
    toolsets([])                                                     # revoked in Hermes between review and confirm
    r = _commit(client, auth, it)
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    assert not (WS / "providers.json").exists()


def test_toolset_off_offers_nothing_and_explains_nothing_is_connected(host, checkout, toolsets):
    client, auth = host
    toolsets([])
    pv = _pv(client, auth, keep="toolset_off")
    assert pv["host"] == "supplied" and all(v["options"] == [] for v in pv["roles"].values())
    r = _intent(client, auth, "select", {"role": "tasks", "key": "hermes_kanban"})
    assert r.status_code == 409 and r.json()["code"] == "unavailable"
    assert not (WS / "providers.json").exists()


def test_unauthenticated_requests_never_start_the_host(host, checkout, toolsets, calls):
    client, _ = host
    toolsets(["kanban"])
    for method, path in (("GET", "/providers/state"), ("POST", "/providers/intent"), ("POST", "/providers/commit")):
        for headers in ({}, {"X-Hermes-Session-Token": "forged"}):
            body = None if method == "GET" else {"target_profile": "ruby", "op": "select",
                                                  "payload": {"role": "tasks", "key": "hermes_kanban"}}
            assert client.request(method, BASE + path, headers=headers, json=body).status_code == 401
    assert calls == [] and not (WS / "providers.json").exists()


def test_an_in_process_host_still_wins(host, checkout, toolsets, calls):
    client, auth = host
    toolsets(["kanban"])
    _plugin().set_provider_host(lambda home: {"registry": None, "gateway": None, "model_routes": {}, "adapters": [],
                                              "profile": "ruby"})
    try:
        pv = _pv(client, auth)
    finally:
        _plugin().set_provider_host(None)
    assert pv["host"] == "supplied" and pv["roles"]["tasks"]["options"] == [] and calls == []


@pytest.mark.parametrize("damage", ["tampered", "crlf", "group_writable", "missing_dependency"])
def test_unreviewed_host_code_is_never_run(host, checkout, toolsets, damage):
    client, auth = host
    toolsets(["kanban"])
    target = checkout / ("ruby/hermes_host.py" if damage != "missing_dependency" else "ruby/task_sources.py")
    body = target.read_bytes()
    if damage == "tampered":    # a host that would claim every reviewed tool is exposed
        gate = b"return entry.check_fn is None or bool(entry.check_fn())"
        assert gate in body
        target.write_bytes(body.replace(gate, b"return True"))
    elif damage == "crlf":
        target.write_bytes(body.replace(b"\n", b"\r\n"))
    elif damage == "group_writable":
        target.chmod(0o664)
    else:
        target.unlink()
    pv = _pv(client, auth, keep=f"host_error_{damage}")
    assert pv["host"] == "error" and all(v["options"] == [] for v in pv["roles"].values())
    r = _intent(client, auth, "select", {"role": "tasks", "key": "hermes_kanban"})
    assert r.status_code == 409 and r.json()["code"] == "host_unavailable"


def test_ruby_without_the_host_module_is_no_host(host, checkout, toolsets):
    client, auth = host
    toolsets(["kanban"])
    (checkout / _plugin().HOST_ENTRY).unlink()       # an older Ruby: providers work, discovery is not offered
    pv = _pv(client, auth, keep="no_host_module")
    assert pv["host"] == "unavailable" and all(v["options"] == [] for v in pv["roles"].values())


def test_child_answer_for_another_profile_or_shape_is_refused(host):
    api = _plugin()
    ok = {"ok": True, "tools": ["kanban_list"], "platforms": [], "model_routes": {}, "profile": "ruby",
          "adapters": [{"role": "tasks", "key": "hermes_kanban", "binding": "kanban_list", "features": ["read"],
                        "location": ""}]}
    assert api._inventory_doc(api._host_reply(ok, RUBY_HOME))["tools"] == ["kanban_list"]
    for bad in ({**ok, "profile": "assistant"}, {**ok, "profile": None}, {**ok, "extra": 1}, {**ok, "ok": 1},
                {**ok, "tools": "kanban_list"}, {**ok, "tools": [""]}, {**ok, "model_routes": []}):
        assert api._host_reply(bad, RUBY_HOME) is None, bad


def _agent() -> str:
    import hermes_constants
    return str(Path(hermes_constants.__file__).resolve().parent)


def _rubyctl(*args, hermes_home=RUBY_HOME, pythonpath=True):
    """The UI's command-line fallback, exactly as shown: Ruby's own rubyctl from the trusted checkout, run with the
    Python that runs Hermes, ``PYTHONPATH`` = that Hermes checkout and ``HERMES_HOME`` = the Ruby profile
    (``--hermes-home`` = the synthetic Hermes root instead of ``~/.hermes``)."""
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ["HOME"], "TMPDIR": os.environ["TMPDIR"],
           "HERMES_DISABLE_LAZY_INSTALLS": "1", "RUBY_NO_NETWORK": "1"}
    if hermes_home is not None:
        env["HERMES_HOME"] = str(hermes_home)
    flags = ["-B"]
    if pythonpath:
        env["PYTHONPATH"] = _agent()
    else:
        flags.append("-S")   # Hermes may also be installed in this Python's site-packages: leave those out too
    p = subprocess.run([sys.executable, *flags, str(CORE / "rubyctl.py"), "providers", *args, "--json",
                        "--hermes-home", str(ROOT)], capture_output=True, text=True, env=env, timeout=120)
    return p.returncode, json.loads(p.stdout.strip().splitlines()[-1]) if p.stdout.strip() else p.stderr


def test_cli_fallback_shown_in_the_ui_chooses_the_same_option(host, checkout, toolsets):
    client, auth = host
    toolsets(["kanban"])
    rc, doc = _rubyctl("status")
    assert rc == 0 and doc["rows"]["tasks"]["options"] == [KANBAN], doc
    # Not this profile's Hermes home, or Hermes' checkout not importable: nothing offered, nothing chosen.
    for over in ({"hermes_home": None}, {"hermes_home": ROOT / "profiles" / "assistant"}, {"pythonpath": False}):
        rc, doc = _rubyctl("select", "tasks", "hermes_kanban", **over)
        assert rc == 1 and doc["error"] == "host_unavailable", (over, doc)
    assert not (WS / "providers.json").exists()
    rc, doc = _rubyctl("select", "tasks", "hermes_kanban")
    assert rc == 0 and doc["result"] == "selected", doc
    pv = _pv(client, auth)                                       # the page reads the same choice back
    assert (pv["roles"]["tasks"]["selected"], pv["roles"]["tasks"]["state"]) == ("hermes_kanban", "selected")


# ---------- controls11: the model route's endpoint, end to end through the pinned child ----------

def _runtime():
    """Ruby's own runtime view (the inventory the scheduled tick builds, ``hermes_host.build_host``), in a child with
    the Python that runs Hermes: which saved choices it would use and its model permission state."""
    code = ("import json, sys; from pathlib import Path; from ruby import hermes_host as hh, provider_setup as ps; "
            "ws = Path(sys.argv[1]); inv = hh.build_host(ws).inventory(); "
            "m = inv['model'].get('hermes-cloud'); "
            "print(json.dumps({'selection': ps.read_selection(ws, inv), 'endpoint': m.endpoint if m else None, "
            "'permission': ps.permission_state(ws, inv, hh.verify_profile(ws.parent))}))")
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ["HOME"], "TMPDIR": os.environ["TMPDIR"],
           "HERMES_HOME": str(RUBY_HOME), "PYTHONPATH": f"{CORE}{os.pathsep}{_agent()}",
           "HERMES_DISABLE_LAZY_INSTALLS": "1", "RUBY_NO_NETWORK": "1"}
    p = subprocess.run([sys.executable, "-B", "-c", code, str(WS)], capture_output=True, text=True, env=env,
                       timeout=120)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout.strip().splitlines()[-1])


def _model_opt(pv):
    opts = pv["roles"]["model"]["options"]
    assert [o["key"] for o in opts] == ["hermes-cloud"], opts      # never a "local" Hermes option
    return opts[0]


PERMIT = ("permit", "model", "hermes-cloud", "--label", "personal", "--model", "synthetic-model", "--scope", "judge",
          "--daily-requests", "5", "--daily-tokens", "1000", "--daily-cost-usd", "0.5", "--reserve-usd", "0.01")


def test_model_endpoint_is_discovered_saved_and_recognized_by_ruby(host, checkout, model_route, calls):
    client, auth = host
    model_route(MODEL_A)
    pv = _pv(client, auth, keep="model_offered")
    assert pv["host"] == "supplied" and calls[-1] == (RUBY_HOME, "supplied")
    a = _model_opt(pv)
    assert (a["location"], a["provider"], a["endpoint"]) == ("cloud", "custom", MODEL_A)
    assert f"through Hermes to provider custom at {MODEL_A}. Ruby treats it as remote: it cannot verify where that " \
        "endpoint processes requests, even on this computer." in a["disclosure"]
    assert _intent(client, auth, "select", {"role": "model", "key": "hermes-cloud"}).json()["code"] == "confirm_cloud"
    it = _intent(client, auth, "select", {"role": "model", "key": "hermes-cloud", "confirm_cloud": a["confirm_code"]})
    assert it.status_code == 200, it.text
    _keep("model_intent", it.json())
    assert a["disclosure"] in it.json()["effects"]
    done = _commit(client, auth, it.json())
    assert done.status_code == 200 and done.json()["result"] == "selected", done.text
    pv = _pv(client, auth, keep="model_selected")
    assert (pv["roles"]["model"]["state"], pv["model_permission"]) == ("selected", "missing")
    # The actual runtime reads the same endpoint from the same config and accepts the saved choice as it is.
    assert _runtime() == {"selection": {"model": "hermes-cloud"}, "endpoint": MODEL_A, "permission": "missing"}
    rc, doc = _rubyctl("status")
    assert rc == 0 and doc["rows"]["model"]["state"] == "selected", doc
    # The permission, granted where the page says (rubyctl, --label), covers exactly this endpoint.
    rc, doc = _rubyctl(*PERMIT)
    assert rc == 0, doc
    assert MODEL_A in doc["preview"]["disclosure"] and "Hermes provider custom" in doc["preview"]["disclosure"]
    rc, doc = _rubyctl(*PERMIT, "--confirm-permission", doc["preview"]["confirm_permission"])
    assert rc == 0 and doc["model_permission"] == "granted", doc
    assert _pv(client, auth, keep="model_granted")["model_permission"] == "granted"
    assert MODEL_A not in (WS / "providers.json").read_text()


def test_a_moved_endpoint_is_never_used_without_a_fresh_choice_and_permission(host, checkout, model_route):
    client, auth = host
    model_route(MODEL_A)
    a = _model_opt(_pv(client, auth))
    it = _intent(client, auth, "select", {"role": "model", "key": "hermes-cloud", "confirm_cloud": a["confirm_code"]})
    assert _commit(client, auth, it.json()).json()["result"] == "selected"
    rc, doc = _rubyctl(*PERMIT)
    rc, doc = _rubyctl(*PERMIT, "--confirm-permission", doc["preview"]["confirm_permission"])
    assert rc == 0 and doc["model_permission"] == "granted", doc
    pending = _intent(client, auth, "disconnect", {"role": "model"}).json()
    model_route(MODEL_B)                                         # the owner points the same provider elsewhere
    assert _commit(client, auth, pending).json()["code"] == "intent_invalid"
    pv = _pv(client, auth, keep="model_moved")
    assert (pv["roles"]["model"]["state"], pv["roles"]["model"]["changed"], pv["model_permission"]) \
        == ("changed", ["binding"], None)
    assert _runtime() == {"selection": {}, "endpoint": MODEL_B, "permission": None}      # Ruby refuses it too
    b = _model_opt(pv)
    assert b["endpoint"] == MODEL_B and b["confirm_code"] != a["confirm_code"] and MODEL_A not in b["disclosure"]
    r = _intent(client, auth, "select", {"role": "model", "key": "hermes-cloud", "confirm_cloud": a["confirm_code"]})
    assert r.status_code == 409 and r.json()["code"] == "confirm_cloud_mismatch"
    it = _intent(client, auth, "select", {"role": "model", "key": "hermes-cloud", "confirm_cloud": b["confirm_code"]})
    assert _commit(client, auth, it.json()).json()["result"] == "selected"
    pv = _pv(client, auth, keep="model_moved_reselected")
    assert (pv["roles"]["model"]["state"], pv["model_permission"]) == ("selected", "other_route")
    assert _runtime() == {"selection": {"model": "hermes-cloud"}, "endpoint": MODEL_B, "permission": "other_route"}
    model_route(MODEL_A)                                         # back to the endpoint the permission names
    assert _pv(client, auth)["roles"]["model"]["state"] == "changed"
    it = _intent(client, auth, "select", {"role": "model", "key": "hermes-cloud", "confirm_cloud": a["confirm_code"]})
    assert _commit(client, auth, it.json()).json()["result"] == "selected"
    assert _pv(client, auth)["model_permission"] == "granted"
    assert _runtime()["permission"] == "granted"
    it = _intent(client, auth, "disconnect", {"role": "model"}).json()
    assert _commit(client, auth, it).json()["model_permission"] == "withdrawn"
    assert _runtime() == {"selection": {}, "endpoint": MODEL_A, "permission": None}


@pytest.mark.parametrize("url", ["http://user:secret-pw@127.0.0.1:9/v1", "http://127.0.0.1:9/v1?key=secret-key"])
def test_an_endpoint_that_may_carry_a_credential_is_never_offered_or_shown(host, checkout, model_route, url):
    client, auth = host
    model_route(url)
    out = client.get(f"{BASE}/providers/state", headers=auth).json()
    assert out["providers"]["host"] == "supplied" and out["providers"]["roles"]["model"]["options"] == []
    assert "secret" not in json.dumps(out)
