"""setup5: provider choices (tasks / model / messages) — preview, select, change, disconnect, stale detection.

Everything is synthetic: injected inventories through ``provider_choices.discover`` (SimpleNamespace hosts, plus the
real Hermes ``ToolRegistry`` / ``GatewayConfig`` when ``HERMES_AGENT_DIR`` is set), pytest tmp dirs, no network,
accounts or credentials.
"""
from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import sys
from contextlib import redirect_stdout
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from conftest import REPO
from missions.test_winjoin_support import WINDOWS, add_foreign_ace, assert_owner_only
from ruby import paths, provider_setup as ps, store
from ruby.provider_choices import Adapter, discover, resolve

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
TOOL_A, TOOL_B = "synthetic_board_list", "synthetic_lists_read"


def catalog(*, task_tool=TOOL_A, task_feats=("read",), route="assistant-cloud", local_route="assistant-local",
            cloud_loc="cloud"):
    return [Adapter("tasks", "boardly", task_tool, frozenset(task_feats)),
            Adapter("tasks", "listwise", TOOL_B, frozenset({"read"})),
            Adapter("messages", "private-dm", "discord", frozenset({"notify", "feedback"})),
            Adapter("messages", "matrix-dm", "matrix", frozenset({"notify"})),
            Adapter("model", "hermes-default", route, frozenset({"chat"}), cloud_loc),
            Adapter("model", "on-device", local_route, frozenset({"chat"}), "local")]


def host(adapters=None, *, tools=(TOOL_A, TOOL_B), platforms=("discord", "matrix"), routes=None):
    adapters = catalog() if adapters is None else adapters
    registry = SimpleNamespace(get_all_tool_names=lambda: list(tools))
    gateway = SimpleNamespace(get_connected_platforms=lambda: [SimpleNamespace(value=p) for p in platforms])
    routes = {a.binding: a.location for a in adapters if a.role == "model"} if routes is None else routes
    return discover(registry=registry, gateway=gateway, model_routes=routes, adapters=adapters)


def empty_host():
    return discover(registry=SimpleNamespace(get_all_tool_names=lambda: []),
                    gateway=SimpleNamespace(get_connected_platforms=lambda: []), model_routes={}, adapters=catalog())


def code(inv, key="hermes-default"):
    return ps.confirm_code(inv["model"][key])


def pick_all(d, inv):
    ps.select(d, inv, "tasks", "boardly", now=NOW)
    ps.select(d, inv, "messages", "private-dm", now=NOW)
    ps.select(d, inv, "model", "hermes-default", now=NOW, confirm_cloud=code(inv))


def cli(d, *args, inv=None):
    import rubyctl
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = rubyctl.providers_cmd(d, [*args, "--json"], host=(lambda: inv) if inv is not None else None)
    return rc, json.loads(buf.getvalue())


# ---------- fresh ----------

def test_fresh_user_without_any_owner_service_sees_actionable_empty_state(data_dir):
    rows = ps.inspect(data_dir, empty_host())
    assert {r: rows[r]["state"] for r in ps.ROLES} == dict.fromkeys(ps.ROLES, "off")
    assert all(rows[r]["options"] == [] and "Connect one in Hermes" in rows[r]["remedy"] for r in ps.ROLES)
    assert ps.read_selection(data_dir, empty_host()) == {}
    assert list(data_dir.iterdir()) == []                       # previewing writes nothing
    with pytest.raises(ps.SetupError, match="unavailable"):
        ps.select(data_dir, empty_host(), "tasks", "boardly", now=NOW)


def test_no_host_is_unverified_not_faked(data_dir):
    rows = ps.inspect(data_dir, None)
    assert all(r["host"] == "unavailable" and r["options"] == [] and r["state"] == "off"
               and r["remedy"] == ps.HOST_REMEDY for r in rows.values())    # never "nothing is connected"
    with pytest.raises(ps.SetupError, match="host_unavailable"):
        ps.select(data_dir, None, "tasks", "boardly", now=NOW)
    pick_all(data_dir, host())
    rows = ps.inspect(data_dir, None)
    assert all(r["state"] == "unverified" and r["remedy"] == ps.HOST_REMEDY for r in rows.values())


def test_choices_are_independent_and_metadata_only(data_dir):
    inv = host()
    assert ps.select(data_dir, inv, "tasks", "boardly", now=NOW)["result"] == "selected"
    assert ps.read_selection(data_dir, inv) == {"tasks": "boardly"}
    ps.select(data_dir, inv, "messages", "matrix-dm", now=NOW)
    assert ps.read_selection(data_dir, inv) == {"tasks": "boardly", "messages": "matrix-dm"}
    res = ps.select(data_dir, inv, "messages", "private-dm", now=NOW, require_existing=True)
    assert res["previous"] == "matrix-dm"
    assert ps.read_selection(data_dir, inv) == {"tasks": "boardly", "messages": "private-dm"}
    assert ps.select(data_dir, inv, "messages", "private-dm", now=NOW)["result"] == "unchanged"
    with pytest.raises(ps.SetupError, match="nothing_to_change"):
        ps.select(data_dir, inv, "model", "on-device", now=NOW, require_existing=True)
    f = data_dir / ps.FILE_NAME
    raw = f.read_text()
    assert_owner_only(f, directory=False)                          # POSIX 0o600; Windows owner + DACL entries
    assert TOOL_A not in raw and "discord" not in raw              # bindings only as digests
    doc = json.loads(raw)
    assert set(doc) == {"schema", "choices"} and set(doc["choices"]["tasks"]) == ps._RECORD_KEYS
    assert sorted(p.name for p in data_dir.iterdir()) == [ps.FILE_NAME]   # atomic: no temp file left


def test_unknown_role_or_bad_key_refused(data_dir):
    for role, key in (("calendar", "boardly"), ("tasks", "Bad Key"), ("tasks", "../x")):
        with pytest.raises(ps.SetupError):
            ps.select(data_dir, host(), role, key, now=NOW)
    with pytest.raises(ps.SetupError, match="unknown_role"):
        ps.disconnect(data_dir, "calendar")
    with pytest.raises(ps.SetupError, match="invalid_inventory"):
        ps.read_selection(data_dir, {"tasks": {}})


# ---------- upgrade ----------

def test_upgrade_keeps_existing_setup_and_all_three_choices(data_dir):
    existing = {"config.json": b'{"mode": "shadow", "ramp": "week1"}', "collectors.json": b'{"todoist": {}}',
                "router.json": b'{"client": "local"}', "ruby.db": b"SQLite format 3\x00synthetic"}
    for name, body in existing.items():
        (data_dir / name).write_bytes(body)
    pick_all(data_dir, host())
    ps.select(data_dir, host(), "model", "on-device", now=NOW)
    ps.disconnect(data_dir, "model")
    ps.select(data_dir, host(), "model", "hermes-default", now=NOW, confirm_cloud=code(host()))
    assert {n: (data_dir / n).read_bytes() for n in existing} == existing
    # a fresh invocation with a freshly discovered (equal) inventory keeps all three
    assert ps.read_selection(data_dir, host()) == {"tasks": "boardly", "messages": "private-dm",
                                                   "model": "hermes-default"}
    assert ps.FILE_NAME in paths.STATE_NAMES


@pytest.mark.skipif(WINDOWS, reason="store._private tightens POSIX mode bits only; it is a no-op on Windows")
def test_workspace_still_tightened_with_settings_present(tmp_path):
    d = tmp_path / "ws"
    d.mkdir(mode=0o755)
    os.chmod(d, 0o755)
    ps.select(d, host(), "tasks", "boardly", now=NOW)
    store._private(d)
    assert stat.S_IMODE(d.stat().st_mode) == 0o700


# ---------- stale ----------

@pytest.mark.parametrize("role,key,changed_inv,why", [
    ("tasks", "boardly", lambda: host(catalog(task_tool="synthetic_board_v2"), tools=("synthetic_board_v2", TOOL_B)),
     ["binding"]),
    ("tasks", "boardly", lambda: host(catalog(task_feats=("read", "edit"))), ["rights"]),
    ("model", "on-device", lambda: host(catalog()[:4] + [
        Adapter("model", "on-device", "assistant-local", frozenset({"chat"}), "cloud")]), ["location"]),
])
def test_same_alias_changed_behind_it_is_stale(data_dir, role, key, changed_inv, why):
    before = host()
    ps.select(data_dir, before, role, key, now=NOW)
    inv = changed_inv()
    assert key in inv[role]                                     # alias still offered ...
    row = ps.inspect(data_dir, inv)[role]
    assert row["state"] == "changed" and row["changed"] == why  # ... but reported distinctly
    assert role not in ps.read_selection(data_dir, inv)
    if inv[role][key].location == "cloud":                      # the old descriptor is no consent for the new route
        with pytest.raises(ValueError, match="confirm cloud"):
            resolve(inv, role=role, key=key, feature="chat", cloud_consent=before[role][key])


def test_removed_choice_is_unavailable_and_never_falls_back(data_dir):
    pick_all(data_dir, host())
    inv = host(tools=(TOOL_B,), platforms=("matrix",), routes={"assistant-local": "local"})
    rows = ps.inspect(data_dir, inv)
    assert {r: rows[r]["state"] for r in ps.ROLES} == dict.fromkeys(ps.ROLES, "unavailable")
    assert [o["key"] for o in rows["tasks"]["options"]] == ["listwise"]     # offered, not chosen
    assert ps.read_selection(data_dir, inv) == {}
    assert "will not switch on its own" in rows["tasks"]["remedy"]


# ---------- revoke ----------

def test_disconnect_needs_no_host_and_keeps_other_roles(data_dir):
    pick_all(data_dir, host())
    assert ps.disconnect(data_dir, "messages") == {"result": "disconnected", "removed": ["messages"],
                                                   "reset_invalid": False}
    assert ps.read_selection(data_dir, host()) == {"tasks": "boardly", "model": "hermes-default"}
    assert ps.disconnect(data_dir, "messages")["result"] == "unchanged"
    assert ps.disconnect(data_dir, "all")["removed"] == ["model", "tasks"]
    assert ps.read_selection(data_dir, host()) == {}


def test_revoked_cloud_consent_is_not_restored(data_dir):
    inv = host()
    ps.select(data_dir, inv, "model", "hermes-default", now=NOW, confirm_cloud=code(inv))
    ps.disconnect(data_dir, "model")
    ps.select(data_dir, inv, "tasks", "boardly", now=NOW)        # an unrelated change grants nothing
    assert ps.read_selection(data_dir, inv) == {"tasks": "boardly"}
    with pytest.raises(ps.SetupError, match="confirm_cloud"):
        ps.select(data_dir, inv, "model", "hermes-default", now=NOW)


# ---------- cloud ----------

def test_cloud_needs_the_shown_disclosure_code(data_dir):
    inv = host()
    opt = next(o for o in ps.inspect(data_dir, inv)["model"]["options"] if o["key"] == "hermes-default")
    assert "treats it as remote" in opt["disclosure"] and opt["confirm_code"] == code(inv)
    assert all("confirm_code" not in o for o in ps.inspect(data_dir, inv)["model"]["options"]
               if o["location"] == "local")
    for bad in (None, "0" * 12, code(inv).upper()):
        with pytest.raises(ps.SetupError, match="confirm_cloud"):
            ps.select(data_dir, inv, "model", "hermes-default", now=NOW, confirm_cloud=bad)
    assert not (data_dir / ps.FILE_NAME).exists()
    with pytest.raises(ps.SetupError, match="confirmation_not_applicable"):
        ps.select(data_dir, inv, "model", "on-device", now=NOW, confirm_cloud=code(inv))
    ps.select(data_dir, inv, "model", "hermes-default", now=NOW, confirm_cloud=opt["confirm_code"])
    assert ps.read_selection(data_dir, inv) == {"model": "hermes-default"}


def test_cloud_code_does_not_survive_a_route_or_disclosure_change(data_dir, monkeypatch):
    inv = host()
    old = code(inv)
    moved = host(catalog(route="assistant-cloud-v2"))
    with pytest.raises(ps.SetupError, match="confirm_cloud_mismatch"):
        ps.select(data_dir, moved, "model", "hermes-default", now=NOW, confirm_cloud=old)
    ps.select(data_dir, inv, "model", "hermes-default", now=NOW, confirm_cloud=old)
    assert ps.inspect(data_dir, moved)["model"]["state"] == "changed"
    monkeypatch.setattr(ps, "CLOUD_DISCLOSURE", "ruby-cloud-disclosure/v3")
    row = ps.inspect(data_dir, inv)["model"]
    assert row["state"] == "needs_confirmation" and "--confirm-cloud" in row["remedy"]
    assert ps.read_selection(data_dir, inv) == {}


def test_local_to_cloud_flip_needs_new_disclosure(data_dir):
    ps.select(data_dir, host(), "model", "on-device", now=NOW)
    flipped = [a for a in catalog() if a.key != "on-device"] + [
        Adapter("model", "on-device", "assistant-local", frozenset({"chat"}), "cloud")]
    inv = host(flipped)
    assert ps.read_selection(data_dir, inv) == {}
    with pytest.raises(ps.SetupError, match="confirm_cloud"):
        ps.select(data_dir, inv, "model", "on-device", now=NOW)


# ---------- no duplicate sign-in ----------

def test_no_sign_in_step_or_credentials_anywhere(data_dir):
    inv = host()
    pick_all(data_dir, inv)                                       # Hermes-authorized routes: chosen in one step
    assert sorted(p.name for p in data_dir.iterdir()) == [ps.FILE_NAME]   # no .env, token or account file
    text = (data_dir / ps.FILE_NAME).read_text().lower()
    for word in ("token", "password", "secret", "account", "http", "api_key", "command"):
        assert word not in text
    import rubyctl
    import inspect as pyinspect
    src = pyinspect.getsource(rubyctl.providers_cmd)
    assert "--token" not in src and "--account" not in src and "getpass" not in src
    rc, doc = cli(data_dir, "status", inv=empty_host())
    assert rc == 0 and all("sign in" not in r.get("remedy", "").lower() for r in doc["rows"].values())


# ---------- malformed / unsafe settings ----------

@pytest.mark.parametrize("body", [b"{", b'{"schema": "ruby-providers/v1"}', b"[]",
                                  b'{"schema": "ruby-providers/v1", "choices": {"tasks": {"key": "x"}}}',
                                  b'{"schema": "ruby-providers/v1", "choices": {}, "choices": {}}',
                                  b'{"schema": "ruby-providers/v2", "choices": {}}'])
def test_malformed_settings_fail_closed_and_reset_only_with_all(data_dir, body):
    f = data_dir / ps.FILE_NAME
    f.write_bytes(body)
    f.chmod(0o600)
    for call in (lambda: ps.read_selection(data_dir, host()), lambda: ps.inspect(data_dir, host()),
                 lambda: ps.select(data_dir, host(), "tasks", "boardly", now=NOW),
                 lambda: ps.disconnect(data_dir, "tasks")):
        with pytest.raises(ps.SetupError, match="invalid_settings"):
            call()
    assert f.read_bytes() == body
    assert cli(data_dir, "status", inv=host())[0] == 2
    assert ps.disconnect(data_dir, "all")["reset_invalid"] is True
    assert ps.read_selection(data_dir, host()) == {}


def test_extra_field_in_record_is_refused(data_dir):
    ps.select(data_dir, host(), "tasks", "boardly", now=NOW)
    f = data_dir / ps.FILE_NAME
    doc = json.loads(f.read_text())
    doc["choices"]["tasks"]["account"] = "someone@example.invalid"
    f.write_text(json.dumps(doc))
    with pytest.raises(ps.SetupError, match="invalid_settings"):
        ps.read_selection(data_dir, host())


def test_unsafe_settings_file_refused(data_dir, tmp_path):
    ps.select(data_dir, host(), "tasks", "boardly", now=NOW)
    f = data_dir / ps.FILE_NAME
    if WINDOWS:
        add_foreign_ace(f)               # st_mode only mirrors the read-only flag; share through the DACL instead
    else:
        f.chmod(0o644)
    with pytest.raises(ps.SetupError, match="unsafe_storage"):
        ps.read_selection(data_dir, host())
    f.unlink()
    other = tmp_path / "elsewhere.json"
    other.write_text("{}")
    other.chmod(0o600)
    try:
        f.symlink_to(other)
    except OSError:
        if WINDOWS:
            pytest.skip("this Windows account cannot create symlinks (needs Developer Mode or the privilege)")
        raise
    with pytest.raises(ps.SetupError, match="unsafe_storage"):
        ps.read_selection(data_dir, host())


# ---------- CLI ----------

def test_cli_journey_with_injected_host(data_dir):
    inv = host()
    rc, doc = cli(data_dir, "status", inv=inv)
    assert rc == 0 and doc["rows"]["model"]["state"] == "off"
    rc, doc = cli(data_dir, "select", "model", "hermes-default", inv=inv)
    assert (rc, doc["error"]) == (1, "confirm_cloud") and not (data_dir / ps.FILE_NAME).exists()
    rc, doc = cli(data_dir, "select", "model", "hermes-default", "--confirm-cloud", code(inv), inv=inv)
    assert rc == 0 and doc["rows"]["model"]["state"] == "selected"
    assert cli(data_dir, "select", "tasks", "boardly", inv=inv)[0] == 0
    rc, doc = cli(data_dir, "change", "tasks", "listwise", inv=inv)
    assert rc == 0 and doc["previous"] == "boardly"
    rc, doc = cli(data_dir, "select", "messages", "nope", inv=inv)
    assert (rc, doc["error"]) == (1, "unavailable")
    rc, doc = cli(data_dir, "disconnect", "tasks")
    assert rc == 0 and doc["removed"] == ["tasks"] and doc["rows"]["tasks"]["state"] == "off"
    assert ps.read_selection(data_dir, inv) == {"model": "hermes-default"}


def test_standalone_rubyctl_reports_host_unavailable(data_dir):
    def run(*args):
        return subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "providers", *args, "--data-dir",
                               str(data_dir), "--json"], capture_output=True, text=True, timeout=60,
                              env={**os.environ, "RUBY_NO_NETWORK": "1"})
    st = run("status")
    assert st.returncode == 0, st.stderr
    rows = json.loads(st.stdout)["rows"]
    assert all(r["host"] == "unavailable" and r["options"] == [] for r in rows.values())
    sel = run("select", "tasks", "boardly")
    assert sel.returncode == 1 and json.loads(sel.stdout)["error"] == "host_unavailable"
    assert not (data_dir / ps.FILE_NAME).exists()
    ps.select(data_dir, host(), "tasks", "boardly", now=NOW)
    assert json.loads(run("status").stdout)["rows"]["tasks"]["state"] == "unverified"
    dis = run("disconnect", "tasks")
    assert dis.returncode == 0 and json.loads(dis.stdout)["removed"] == ["tasks"]
    assert run("select", "tasks").returncode == 2                 # usage


# ---------- real Hermes host classes ----------

def test_real_hermes_registry_and_gateway_inventory(data_dir):
    root = os.environ.get("HERMES_AGENT_DIR")
    if not root or not os.path.isdir(root):
        pytest.skip("HERMES_AGENT_DIR not set")
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        from gateway.config import GatewayConfig, Platform, PlatformConfig
        from tools.registry import ToolRegistry
    except ImportError:
        pytest.skip("Hermes registry / gateway source not importable")
    reg = ToolRegistry()
    reg.register(TOOL_A, "synthetic", {"name": TOOL_A, "description": "synthetic",
                                       "parameters": {"type": "object", "properties": {}}}, lambda **_: "{}")
    gw = GatewayConfig(platforms={Platform.DISCORD: PlatformConfig(enabled=True, token="synthetic-placeholder"),
                                  Platform.MATRIX: PlatformConfig(enabled=False)})
    inv = discover(registry=reg, gateway=gw, model_routes={"assistant-local": "local"}, adapters=catalog())
    assert set(inv["tasks"]) == {"boardly"} and set(inv["messages"]) == {"private-dm"} and set(inv["model"]) == {
        "on-device"}
    ps.select(data_dir, inv, "tasks", "boardly", now=NOW)
    ps.select(data_dir, inv, "messages", "private-dm", now=NOW)
    ps.select(data_dir, inv, "model", "on-device", now=NOW)
    assert ps.read_selection(data_dir, inv) == {"tasks": "boardly", "messages": "private-dm", "model": "on-device"}
    gw.platforms[Platform.DISCORD].enabled = False                # revoked in Hermes
    inv2 = discover(registry=reg, gateway=gw, model_routes={"assistant-local": "local"}, adapters=catalog())
    assert ps.read_selection(data_dir, inv2) == {"tasks": "boardly", "model": "on-device"}
    assert ps.inspect(data_dir, inv2)["messages"]["state"] == "unavailable"
