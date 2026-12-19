"""Action ports: the synthetic tool catalog and the in-memory port. Simulation only.

``CATALOG`` names one closed synthetic tool per simulated action (``sim_<action>``; schema exactly
``contract.tool_schema``). There is no send, pay, delete or confirm tool: an action outside ``ACTIONS`` has no tool.

A port is the one place a simulated provider-side change happens (``ActionPort.call`` IS the simulated commit). Both
ports refuse before any dispatch when the tool is unknown (``not_simulable``) or the arguments are not exactly the
action's parameters (``malformed``: a missing or extra argument never reaches the world), then call the world's
``apply(action, args, now=)`` once and pass the answer through ``contract.check_tool_result``. They never raise for a
refusal and never retry. Once the world was entered, anything unreadable is ``uncertain`` (it may have happened:
reconcile, never re-submit); a ``SimRefusal`` raised by the world keeps its code.

Imports: the frozen contract and the stdlib only.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, Callable, Mapping, Optional

from rubysim import contract as _c

Clock = Callable[[], datetime]


def plain(value):
    """Deep copy into plain JSON types (Mapping -> dict, tuple/list -> list)."""
    if isinstance(value, Mapping):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value


def _frozen(value):
    if isinstance(value, Mapping):
        return MappingProxyType({k: _frozen(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_frozen(v) for v in value)
    return value


@dataclass(frozen=True)
class ToolSpec:
    """One synthetic tool: ``schema`` is the deep read-only ``contract.tool_schema(action)``; ``required`` every
    parameter name in contract order (all are required; nullable ones accept ``null``)."""
    name: str
    action: str
    schema: Mapping
    required: tuple


CATALOG: Mapping[str, ToolSpec] = MappingProxyType({
    spec.tool: ToolSpec(spec.tool, name, _frozen(_c.tool_schema(name)), tuple(p.name for p in spec.params))
    for name, spec in _c.ACTIONS.items()
})


def result(ok: bool, code: str, action: Optional[str] = None, ref: Optional[str] = None,
           state: Optional[Mapping] = None) -> dict:
    """A checked tool-result document (``contract.check_tool_result`` shape)."""
    return _c.check_tool_result({"ok": ok, "code": code, "action": action, "ref": ref, "state": state})


def refusal(code: str, action: Optional[str] = None, ref: Optional[str] = None) -> dict:
    return result(False, code, action, ref, None)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def check_clock(clock) -> Clock:
    if clock is None:
        return _utc_now
    if not callable(clock):
        raise _c.SimRefusal("malformed")
    return clock


def read_clock(clock: Clock) -> datetime:
    """One aware ``now`` from ``clock``; naive or non-datetime -> ``malformed``."""
    now = clock()
    try:
        return _c.require_aware(now)
    except ValueError:
        raise _c.SimRefusal("malformed") from None


def admit_call(tool, args) -> tuple[str, dict, str]:
    """``(action, plain args, target)`` for a call, or ``SimRefusal``: unknown tool -> ``not_simulable``; args not
    exactly the action's parameters, or invalid -> ``malformed``. Nothing is dispatched before this passes."""
    spec = CATALOG.get(tool) if isinstance(tool, str) else None
    if spec is None:
        raise _c.SimRefusal("not_simulable")
    action = spec.action
    try:
        checked = _c.validate_params(action, args)
        copy = _c.loads_strict(_c.dumps(checked))       # normalised, plain, bounded, detached from the caller
    except (TypeError, ValueError):                     # SimRefusal is a ValueError
        raise _c.SimRefusal("malformed") from None
    return action, copy, checked[_c.ACTIONS[action].target_param]


def apply_once(world, action: str, args: dict, target: str, now: datetime) -> dict:
    """Enter the world exactly once and check its answer. Refusal codes raised by the world are kept; anything else
    after entry is ``uncertain`` (the change may have happened). Before entry, a world that offers
    ``check_writable`` (a ``SimWorld`` bound to a SimDir) is asked whether the caller holds its lock: when not, that
    ``RuntimeError`` is raised (a caller bug, nothing changed), never reported as ``uncertain``."""
    check = getattr(world, "check_writable", None)
    if callable(check):
        check()
    try:
        answer = world.apply(action, args, now=now)
    except _c.SimRefusal as exc:
        return refusal(exc.code, action, target)
    except Exception:  # noqa: BLE001 - the world was entered: never claim nothing happened
        return refusal("uncertain", action, target)
    try:
        doc = _c.check_tool_result(answer)
    except (_c.SimRefusal, TypeError, ValueError):
        return refusal("uncertain", action, target)
    if doc["action"] is not None and doc["action"] != action:
        return refusal("uncertain", action, target)
    return doc


def check_world(world) -> Any:
    if not callable(getattr(world, "apply", None)):
        raise _c.SimRefusal("malformed")
    return world


class SimPort:
    """In-memory port (route ``sim-memory``): validates, then ONE ``world.apply``. ``clock`` supplies ``now``
    (default: aware UTC wall clock; the demo/CLI/integration inject ``SIM_NOW``)."""
    route = "sim-memory"

    def __init__(self, world, *, clock: Optional[Clock] = None):
        self._world = check_world(world)
        self._clock = check_clock(clock)

    def call(self, tool, args) -> dict:
        try:
            action, copy, target = admit_call(tool, args)
        except _c.SimRefusal as exc:
            return refusal(exc.code, CATALOG[tool].action if exc.code == "malformed" else None)
        try:
            now = read_clock(self._clock)
        except _c.SimRefusal as exc:
            return refusal(exc.code, action, target)
        return apply_once(self._world, action, copy, target, now)
