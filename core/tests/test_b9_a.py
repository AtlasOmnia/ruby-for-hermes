"""Ruby Beta 9: action ports, the private Hermes registry seam and legacy Hands preservation.

The ``ToolRegistry`` double models the dispatch behaviour required by the port. The registry rejects
unknown tools and undeclared arguments before calling the handler, but passes missing required arguments
through to the handler. It converts handler exceptions to ``{"error": ...}``. No real host is imported.

``FakeWorld`` stands in at the ``apply(action, args, *, now)`` seam. All data is fictional; simulation only.
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest

CORE = Path(__file__).resolve().parents[1]
FIX = CORE / "tests" / "fixtures" / "b9"
UTC = timezone.utc
NOW = datetime(2027, 3, 9, 15, 0, tzinfo=UTC)

PARAMS = {
    "task.create": {"task_ref": "task-7", "title": "Pack the test kit", "due_date": "2027-03-10"},
    "task.reschedule": {"task_ref": "task-7", "seen": "0123456789abcdef", "due_date": "2027-03-11"},
    "email.draft": {"draft_ref": "d-1", "to": ["sam@example.com"], "subject": "Draft for review",
                    "body": "Hi Sam,\nThis is a fictional draft."},
    "document.organize": {"batch_ref": "b-1", "moves": [{"doc_ref": "doc-1", "seen": "0123456789abcdef",
                                                         "to_folder": "Receipts"}]},
    "calendar.hold": {"hold_ref": "h-1", "start": "2027-03-10T14:00:00Z", "end": "2027-03-10T15:00:00Z",
                      "title": "Focus block"},
    "calendar.release": {"hold_ref": "h-1", "seen": "0123456789abcdef"},
    "meeting.materials": {"meeting_ref": "m-1", "sources": ["doc-1", "doc-2"], "title": "Planning notes"},
    "delivery.track": {"shipment_ref": "s-1", "status": "shipped", "observed_at": "2027-03-09T14:00:00Z"},
    "return.track": {"return_ref": "r-1", "status": "label_ready", "observed_at": "2027-03-09T14:00:00Z"},
    "reservation.book": {"itinerary_ref": "stay-1", "offer_ref": "H2", "terms_digest": "a" * 64},
    "reservation.cancel": {"itinerary_ref": "stay-1", "booking_ref": "H1", "replacement_ref": "bk-2",
                           "terms_digest": "b" * 64},
    "purchase.place": {"order_ref": "o-1", "offer_ref": "P1", "terms_digest": "c" * 64},
    "purchase.cancel": {"order_ref": "o-1", "terms_digest": "d" * 64},
}


def C():
    from rubysim import contract
    return contract


def P():
    from rubysim import ports
    return ports


def H():
    from rubysim import hermes_port
    return hermes_port


def L():
    from rubysim import legacy
    return legacy


def tool(action):
    return C().ACTIONS[action].tool


# ---------------------------------------------------------------- test doubles

class FakeWorld:
    """Stands in for ``SimWorld.apply`` (provider side). ``faults[action]`` injects one behaviour."""

    def __init__(self, faults=None):
        self.applied = []
        self.records = {}
        self.faults = dict(faults or {})

    def apply(self, action, args, *, now):
        c = C()
        assert type(args) is dict and json.loads(json.dumps(args)) == args     # plain JSON, never the caller's
        self.applied.append((action, copy.deepcopy(args), now))
        spec = c.ACTIONS[action]
        target = args[spec.target_param]
        mode = self.faults.get(action)
        if mode == "port_failed":
            return {"ok": False, "code": "port_failed", "action": action, "ref": target, "state": None}
        if mode == "refuse_changed":
            raise c.SimRefusal("changed")
        if mode == "crash":
            raise RuntimeError("provider exploded after the change")
        if mode == "bad_doc":
            return {"ok": True, "code": "ok"}
        if mode == "float":
            return {"ok": True, "code": "ok", "action": action, "ref": target, "state": {"x": 1.5}}
        if mode == "other_action":
            return {"ok": True, "code": "ok", "action": "task.create" if action != "task.create" else "email.draft",
                    "ref": target, "state": {}}
        record = {"state": "simulated", "args": c.digest(args)}
        self.records[(spec.state, target)] = record
        return {"ok": True, "code": "ok", "action": action, "ref": target, "state": record}


class FakeRegistry:
    """Model the host registry’s dispatch behaviour:
    third-party closed schemas refuse undeclared names before the handler; a missing required argument is NOT
    refused for a non-builtin tool; handler exceptions become ``{"error": "Tool execution failed: ..."}``."""

    def __init__(self, builtin=False):
        self._tools = {}
        self.dispatched = []
        self.builtin = builtin

    def register(self, name, toolset, schema, handler, **kw):
        if not isinstance(schema, dict):
            raise ValueError("schema must be a dict")
        existing = self._tools.get(name)
        if existing is not None and existing.toolset != toolset:
            return                                  # host: cross-toolset shadow rejected with a log line only
        self._tools[name] = SimpleNamespace(name=name, toolset=toolset, schema=schema, handler=handler,
                                            check_fn=kw.get("check_fn"))

    def get_entry(self, name, *, scope=None):
        return self._tools.get(name)

    def is_builtin(self, entry):
        return self.builtin

    def dispatch(self, name, args, *, scope=None, **kw):
        self.dispatched.append((name, copy.deepcopy(args)))
        entry = self._tools.get(name)
        if entry is None:
            return json.dumps({"error": f"Unknown tool: {name}"})
        params = entry.schema["parameters"]
        unknown = [k for k in args if k not in params["properties"]]
        if unknown and params.get("additionalProperties") is False:
            return json.dumps({"error": f"{', '.join(unknown)}: not a parameter of {name}. The tool was NOT "
                                        f"invoked. Valid parameters: {', '.join(params['properties'])}."})
        try:
            return entry.handler(args)
        except Exception as exc:  # noqa: BLE001 - mirrors the host's dispatch boundary
            return json.dumps({"error": f"Tool execution failed: {type(exc).__name__}: {exc}"})


def refused(result, code):
    C().check_tool_result(result)
    return result["ok"] is False and result["code"] == code


# ---------------------------------------------------------------- catalog

def test_catalog_has_exactly_one_closed_tool_per_action():
    c, p = C(), P()
    assert set(p.CATALOG) == set(c.TOOLS) and len(p.CATALOG) == len(c.ACTIONS) == 13
    assert isinstance(p.CATALOG, MappingProxyType)
    for name, spec in p.CATALOG.items():
        action = c.TOOLS[name]
        assert spec.name == name == c.ACTIONS[action].tool and spec.action == action
        assert p.plain(spec.schema) == c.tool_schema(action)
        assert spec.required == tuple(x.name for x in c.ACTIONS[action].params)
        assert spec.schema["parameters"]["additionalProperties"] is False
        with pytest.raises(TypeError):
            spec.schema["parameters"]["required"] = []          # deep read-only
    with pytest.raises(Exception):
        p.CATALOG["sim_task_create"].name = "sim_send_email"    # frozen dataclass
    assert not any("send" in n or "pay" in n or "delete" in n for n in p.CATALOG)


# ---------------------------------------------------------------- SimPort

def test_simport_is_an_action_port_and_simulates_every_action_once():
    c, p = C(), P()
    world = FakeWorld()
    port = p.SimPort(world, clock=lambda: NOW)
    assert port.route == "sim-memory" and isinstance(port, c.ActionPort)
    for action, args in PARAMS.items():
        before = copy.deepcopy(args)
        result = port.call(tool(action), args)
        assert c.check_tool_result(result) == result
        assert result["ok"] and result["action"] == action and result["ref"] == args[c.ACTIONS[action].target_param]
        assert args == before                                     # caller's mapping untouched
    assert [a for a, _, _ in world.applied] == list(PARAMS) and all(n == NOW for _, _, n in world.applied)


def test_simport_accepts_validated_read_only_params():
    c, p = C(), P()
    world = FakeWorld()
    frozen = c.validate_params("document.organize", PARAMS["document.organize"])
    result = p.SimPort(world, clock=lambda: NOW).call("sim_document_organize", frozen)
    assert result["ok"] and world.applied[0][1] == PARAMS["document.organize"]


@pytest.mark.parametrize("tool_name", ["sim_email_send", "sim_payment_capture", "send_message", "", None, 7,
                                       "task.create", "sim_task_create "])
def test_simport_unknown_tool_is_not_simulable_before_any_dispatch(tool_name):
    world = FakeWorld()
    result = P().SimPort(world, clock=lambda: NOW).call(tool_name, PARAMS["task.create"])
    assert refused(result, "not_simulable") and world.applied == []


@pytest.mark.parametrize("action", sorted(PARAMS))
def test_simport_missing_extra_or_bad_args_are_malformed_and_never_reach_the_world(action):
    p = P()
    world = FakeWorld()
    port = p.SimPort(world, clock=lambda: NOW)
    args = PARAMS[action]
    for bad in ({k: v for k, v in args.items() if k != sorted(args)[0]},       # one required arg missing
                {**args, "evil": 1},                                          # one undeclared arg
                {**args, "send": True},
                {},
                {k: 1.5 for k in args},                                       # floats / wrong types
                "not-a-mapping", None, [args]):
        result = port.call(tool(action), bad)
        assert refused(result, "malformed"), (action, bad)
    assert world.applied == []


def test_simport_maps_world_faults_to_fail_closed_codes():
    c, p = C(), P()
    cases = {"port_failed": "port_failed", "refuse_changed": "changed", "crash": "uncertain",
             "bad_doc": "uncertain", "float": "uncertain", "other_action": "uncertain"}
    for mode, code in cases.items():
        world = FakeWorld({"task.create": mode})
        result = p.SimPort(world, clock=lambda: NOW).call("sim_task_create", PARAMS["task.create"])
        assert refused(result, code), (mode, result)
        assert len(world.applied) == 1                                 # one call, never retried


def test_simport_default_clock_is_aware_utc_and_clock_must_be_aware():
    p = P()
    world = FakeWorld()
    assert p.SimPort(world).call("sim_task_create", PARAMS["task.create"])["ok"]
    assert world.applied[0][2].utcoffset() == timedelta(0)
    world = FakeWorld()
    result = p.SimPort(world, clock=lambda: datetime(2027, 3, 9, 15, 0)).call("sim_task_create", PARAMS["task.create"])
    assert refused(result, "malformed") and world.applied == []


def test_simport_refuses_a_world_without_apply():
    with pytest.raises(C().SimRefusal) as exc:
        P().SimPort(object())
    assert exc.value.code == "malformed"


# ---------------------------------------------------------------- RegistryPort (private registry seam)

def port_on(registry=None, world=None, **kw):
    registry = registry or FakeRegistry()
    world = world or FakeWorld()
    return H().RegistryPort(registry, world=world, clock=lambda: NOW, **kw), registry, world


def test_registryport_registers_every_catalog_tool_in_the_private_toolset():
    c, p = C(), P()
    port, reg, _ = port_on()
    assert port.route == "sim-registry" and isinstance(port, c.ActionPort)
    assert set(reg._tools) == set(p.CATALOG)
    for name, entry in reg._tools.items():
        assert entry.toolset == c.TOOLSET == "ruby-sim"
        assert entry.schema == c.tool_schema(c.TOOLS[name]) and type(entry.schema) is dict
        assert entry.handler.__module__ == "rubysim.hermes_port"
        assert entry.check_fn is None


def test_registryport_dispatches_every_action_exactly_once():
    c = C()
    port, reg, world = port_on()
    for action, args in PARAMS.items():
        result = port.call(tool(action), args)
        assert c.check_tool_result(result) == result and result["ok"] and result["action"] == action
    assert [n for n, _ in reg.dispatched] == [tool(a) for a in PARAMS]
    assert [a for a, _, _ in world.applied] == list(PARAMS)


def test_registryport_refuses_the_host_singleton(monkeypatch):
    singleton = FakeRegistry()
    monkeypatch.setitem(sys.modules, "tools.registry", SimpleNamespace(registry=singleton))
    with pytest.raises(C().SimRefusal) as exc:
        H().RegistryPort(singleton, world=FakeWorld(), clock=lambda: NOW)
    assert exc.value.code == "wrong_route" and singleton._tools == {}
    port, reg, _ = port_on()                                   # a private instance is still accepted
    assert reg is not singleton and set(reg._tools)


def test_registryport_refuses_builtin_shadowed_or_non_registry_targets():
    c, h = C(), H()
    with pytest.raises(c.SimRefusal) as exc:
        port_on(FakeRegistry(builtin=True))
    assert exc.value.code == "wrong_route"
    hijacked = FakeRegistry()
    hijacked.register("sim_task_create", "kanban", {"name": "x", "parameters": {}}, lambda a: "{}")
    with pytest.raises(c.SimRefusal) as exc:
        port_on(hijacked)
    assert exc.value.code == "wrong_route"
    for bad in (object(), None, SimpleNamespace(register=lambda *a, **k: None)):
        with pytest.raises(c.SimRefusal) as exc:
            h.RegistryPort(bad, world=FakeWorld())
        assert exc.value.code == "malformed"
    for toolset in ("kanban", "mcp-ruby-sim", "", None):
        with pytest.raises(c.SimRefusal):
            port_on(toolset=toolset)


def test_registryport_unknown_tool_never_dispatches():
    port, reg, world = port_on()
    for name in ("sim_email_send", "kanban_list", "terminal", None):
        assert refused(port.call(name, {}), "not_simulable")
    assert reg.dispatched == [] and world.applied == []


@pytest.mark.parametrize("action", sorted(PARAMS))
def test_registryport_missing_or_extra_args_are_refused_before_dispatch(action):
    port, reg, world = port_on()
    args = PARAMS[action]
    for bad in ({k: v for k, v in args.items() if k != sorted(args)[-1]}, {**args, "evil": "x"}, {}):
        assert refused(port.call(tool(action), bad), "malformed")
    assert reg.dispatched == [] and world.applied == []


@pytest.mark.parametrize("action", sorted(PARAMS))
def test_handler_self_checks_required_args_when_the_host_does_not(action):
    """Direct host dispatch (bypassing the port): the host lets a missing required argument through for a
    non-builtin tool, so the handler's own exact check must refuse it without touching the world. A complete direct
    dispatch is not the commit either (``tests/test_b9_repair.py``): outside ``RegistryPort.call`` it refuses
    ``wrong_route`` and the world is never entered."""
    c = C()
    _, reg, world = port_on()
    args = PARAMS[action]
    for name in args:
        partial = {k: v for k, v in args.items() if k != name}
        raw = reg.dispatch(tool(action), partial)
        doc = c.loads_strict(raw)
        assert refused(doc, "malformed") and doc["action"] == action
    extra = json.loads(reg.dispatch(tool(action), {**args, "evil": 1}))
    assert "NOT invoked" in extra["error"]
    assert world.applied == []
    assert refused(c.loads_strict(reg.dispatch(tool(action), dict(args))), "wrong_route") and world.applied == []


def test_registryport_maps_host_errors_before_the_handler_to_codes():
    cases = {
        json.dumps({"error": "Unknown tool: sim_task_create"}): "not_simulable",
        json.dumps({"error": "evil: not a parameter of sim_task_create. The tool was NOT invoked."}): "malformed",
        json.dumps({"error": "sim_task_create is missing required argument(s): title. The tool was NOT invoked."}):
            "malformed",
        json.dumps({"error": "Tool 'sim_task_create' is not available in this hosted scope"}): "port_failed",
        "not json": "port_failed",
        '{"ok": true, "ok": false}': "port_failed",
        "[1, 2]": "port_failed",
        "": "port_failed",
        json.dumps({"_multimodal": True, "content": []}): "port_failed",
    }
    for raw, code in cases.items():
        port, reg, world = port_on()
        reg.dispatch = lambda name, args, raw=raw, **kw: raw
        assert refused(port.call("sim_task_create", PARAMS["task.create"]), code), raw
        assert world.applied == []
    port, reg, world = port_on()
    reg.dispatch = lambda name, args, **kw: {"_multimodal": True, "content": []}     # non-string envelope
    assert refused(port.call("sim_task_create", PARAMS["task.create"]), "port_failed")


def test_registryport_garbled_result_after_the_handler_ran_is_uncertain():
    """Once the handler entered the world, any unreadable answer may hide a change: ``uncertain``, never retried."""
    for post in (lambda s: "not json", lambda s: s[:-1], lambda s: s.replace('"ok":true', '"ok":true,"ok":true'),
                 lambda s: json.dumps({**json.loads(s), "_warning": "x"}),
                 lambda s: json.dumps({"error": "Tool execution failed: RuntimeError: boom"})):
        port, reg, world = port_on()
        inner = reg.dispatch
        reg.dispatch = lambda name, args, inner=inner, post=post, **kw: post(inner(name, args))
        assert refused(port.call("sim_task_create", PARAMS["task.create"]), "uncertain")
        assert len(world.applied) == 1


def test_registryport_maps_world_faults_like_simport():
    cases = {"port_failed": "port_failed", "refuse_changed": "changed", "crash": "uncertain",
             "bad_doc": "uncertain", "float": "uncertain", "other_action": "uncertain"}
    for mode, code in cases.items():
        port, reg, world = port_on(world=FakeWorld({"calendar.hold": mode}))
        assert refused(port.call("sim_calendar_hold", PARAMS["calendar.hold"]), code), mode
        assert len(world.applied) == 1 and len(reg.dispatched) == 1


def test_registryport_passes_plain_json_args_to_the_host():
    c = C()
    port, reg, world = port_on()
    frozen = c.validate_params("email.draft", PARAMS["email.draft"])
    assert port.call("sim_email_draft", frozen)["ok"]
    name, sent = reg.dispatched[0]
    assert type(sent) is dict and sent == PARAMS["email.draft"] and type(sent["to"]) is list


# ---------------------------------------------------------------- import boundaries

def child_env():
    return {"HOME": os.environ.get("HOME", "/nonexistent-ruby9-home"), "PATH": "/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(CORE), "LANG": "C.UTF-8",
            "TMPDIR": os.environ.get("TMPDIR", "/nonexistent-ruby9-tmp")}


def loaded(module):
    out = subprocess.run([sys.executable, "-B", "-c",
                          f"import sys, {module}; print('\\n'.join(sorted(m for m in sys.modules "
                          f"if m.split('.')[0] in ('ruby','rubysim','tools','hermes_constants','hermes_cli'))))"],
                         env=child_env(), cwd=str(CORE), capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout.split()


CONTRACT_CLOSURE = ["ruby", "ruby.hands", "ruby.hands.authority", "ruby.hands.protocol", "ruby.missions",
                    "ruby.missions.permissions", "ruby.win_io", "rubysim", "rubysim.contract"]


def test_ports_and_hermes_port_import_no_host_and_no_executor():
    assert loaded("rubysim.ports") == sorted(CONTRACT_CLOSURE + ["rubysim.ports"])
    assert loaded("rubysim.hermes_port") == sorted(CONTRACT_CLOSURE + ["rubysim.ports", "rubysim.hermes_port"])


def test_only_legacy_loads_the_real_executor():
    mods = loaded("rubysim.legacy")
    assert "ruby.hands.executor" in mods and not any(m.startswith(("tools", "hermes_")) for m in mods)
    assert "rubysim.ports" not in mods and "rubysim.hermes_port" not in mods


# ---------------------------------------------------------------- legacy preservation (real Hands executor)

def legacy_fixture():
    return C().loads_strict((FIX / "a_legacy.json").read_bytes(), limit=64 * 1024)


def test_legacy_replay_of_fixture_matches_the_real_executor_verdicts():
    fx = legacy_fixture()
    tasks = copy.deepcopy(fx["tasks"])
    calls = []
    out = L().legacy_replay([c["request"] for c in fx["cases"]], now=datetime.fromisoformat(fx["now"]),
                            tasks=tasks, calls=calls)
    assert tasks == fx["tasks"]                                   # caller's tasks never mutated
    assert len(out) == len(fx["cases"])
    for case, response in zip(fx["cases"], out):
        assert (response["status"], response["code"]) == (case["expect"]["status"], case["expect"]["code"]), \
            case["name"]
        assert response["undo_token"] in (None, L().UNDO_TOKEN_MARK)
    executed = [r for r in out if r["status"] == "executed"]
    assert executed and all(r["undo_token"] == L().UNDO_TOKEN_MARK for r in executed)
    updates = [c for c in calls if c[0] == "update"]
    assert [u[1] for u in updates] == ["task-001", "task-003", "task-004"]    # replayed id is never re-run
    final = calls[-1]
    assert final[0] == "tasks" and final[1]["task-001"]["due"]["date"] == "2026-01-09"
    assert final[1]["task-003"]["due"]["is_recurring"] is True and final[1]["task-004"]["priority"] == 3
    assert final[1]["task-002"] == fx["tasks"]["task-002"]


def test_every_beta9_action_is_rejected_by_the_real_executor_with_zero_adapter_calls():
    c = C()
    fx = legacy_fixture()
    docs = {case["request"]["action_type"]: case for case in fx["cases"] if case["name"].startswith("beta9_")}
    assert set(docs) == set(c.ACTIONS)
    for action, case in docs.items():
        calls = []
        [response] = L().legacy_replay([case["request"]], now=datetime.fromisoformat(fx["now"]),
                                       tasks=fx["tasks"], calls=calls)
        assert response["status"] == "rejected" and not response["ok"]
        assert response["code"] == c.hands_fence(action, now=datetime.fromisoformat(fx["now"]))
        assert response["code"] == case["expect"]["code"]
        assert calls == [["tasks", fx["tasks"]]]                  # no get, no update


def test_legacy_replay_is_deterministic_and_leaves_no_files(tmp_path):
    fx = legacy_fixture()
    now = datetime.fromisoformat(fx["now"])
    reqs = [c["request"] for c in fx["cases"]]
    tmp = Path(os.environ.get("TMPDIR") or "/tmp")
    before = sorted(p.name for p in tmp.iterdir() if p.name.startswith("rubysim-legacy-"))
    one = L().replay_bytes(reqs, now=now, tasks=fx["tasks"])
    two = L().replay_bytes(reqs, now=now, tasks=fx["tasks"])
    assert one == two and b"<undo-token>" in one
    after = sorted(p.name for p in tmp.iterdir() if p.name.startswith("rubysim-legacy-"))
    assert before == after


def test_legacy_replay_of_the_grants_contract_fixture_is_deterministic():
    spec = json.loads((CORE / "tests" / "fixtures" / "grants" / "contract.json").read_text(encoding="utf-8"))
    now = datetime.fromisoformat(spec["now"])
    reqs = [case["request"] for case in spec["cases"]]
    out = L().legacy_replay(reqs, now=now, tasks={})
    assert len(out) == len(reqs)
    assert all(r["ok"] is False and r["status"] in ("rejected", "refused", "failed") for r in out)
    assert L().replay_bytes(reqs, now=now, tasks={}) == L().replay_bytes(reqs, now=now, tasks={})


def test_legacy_replay_requires_an_aware_clock():
    with pytest.raises(ValueError):
        L().legacy_replay([], now=datetime(2026, 1, 2, 15, 0), tasks={})
