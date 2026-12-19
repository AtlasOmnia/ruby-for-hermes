"""Private Hermes registry port (route ``sim-registry``). Simulation only.

:class:`RegistryPort` registers the :data:`rubysim.ports.CATALOG` tools on a private ``ToolRegistry``
instance supplied by the caller. It invokes that registry’s ``dispatch`` method. The handlers act
only on the injected simulated world. The caller must isolate the host from real profiles
and the network.
Boundary rules:


* Nothing from the host is imported here, at module level or later; the host singleton is recognised only through
  ``sys.modules`` and refused (``wrong_route``), as is a registry that already has any catalog name, would report a
  sim tool as builtin, or did not keep the exact handler and toolset we registered.
* Unknown tool -> ``not_simulable`` and arguments that are not exactly the action's parameters -> ``malformed``,
  both before ``dispatch``. The host refuses undeclared arguments itself but lets a missing required argument reach
  a non-builtin handler, so every handler re-checks the exact parameter set before touching the world.
* The dispatch answer is parsed strictly (``loads_strict``) and checked (``check_tool_result``). Host error strings
  produced before our handler ran map to ``not_simulable`` / ``malformed`` / ``port_failed`` (nothing changed); once
  the handler entered the world, an unreadable or foreign answer is ``uncertain``.
* A handler enters the world only inside :meth:`RegistryPort.call`: each call binds exactly one handler run to the
  calling thread and that tool, and the run consumes the binding. A direct ``registry.dispatch`` (what a host agent
  loop does for a model tool call), another thread, or a second run inside the same call refuses ``wrong_route``
  and changes nothing: the commit is the port call behind admission, never the registry.
* A ``RuntimeError`` from the world (written outside ``SimDir.locked()``; nothing changed) is raised by ``call``
  even when the host's ``dispatch`` swallows it into an error string.
"""
from __future__ import annotations

import re
import sys
import threading
from typing import Optional

from rubysim import contract as _c
from rubysim.ports import (CATALOG, Clock, check_world, admit_call, apply_once, check_clock, plain, read_clock,
                           refusal)

TOOLSET_RE = re.compile(r"ruby-sim(-[a-z0-9]{1,16})?", re.ASCII)
_NOT_INVOKED = "The tool was NOT invoked"


def is_host_singleton(registry) -> bool:
    """True when ``registry`` is the host's process-global ``tools.registry.registry`` (seen only if loaded)."""
    module = sys.modules.get("tools.registry")
    return module is not None and getattr(module, "registry", None) is registry


def host_error_code(message) -> str:
    """Code for a host ``{"error": ...}`` produced BEFORE our handler ran (nothing changed)."""
    if isinstance(message, str):
        if message.startswith("Unknown tool:"):
            return "not_simulable"
        if _NOT_INVOKED in message:
            return "malformed"
    return "port_failed"


class RegistryPort:
    """Route ``sim-registry``: CATALOG tools on an injected PRIVATE ``ToolRegistry`` over ``world``."""
    route = "sim-registry"

    def __init__(self, registry, *, world, toolset: str = _c.TOOLSET, clock: Optional[Clock] = None):
        if not all(callable(getattr(registry, name, None)) for name in ("register", "dispatch", "get_entry",
                                                                        "is_builtin")):
            raise _c.SimRefusal("malformed")
        if is_host_singleton(registry):
            raise _c.SimRefusal("wrong_route")
        if not isinstance(toolset, str) or TOOLSET_RE.fullmatch(toolset) is None:
            raise _c.SimRefusal("wrong_route")
        self._world = check_world(world)
        self._clock = check_clock(clock)
        self._registry = registry
        self._toolset = toolset
        self._lock = threading.RLock()
        self._entered = False
        self._bind_lock = threading.Lock()
        self._binding = None                              # (thread id, tool) for the one handler run of a call
        self._raised = None
        if any(registry.get_entry(name) is not None for name in CATALOG):
            raise _c.SimRefusal("wrong_route")            # never shadow or share: one port per private registry
        handlers = {}
        for name, spec in CATALOG.items():
            handlers[name] = self._handler(name)
            registry.register(name=name, toolset=toolset, schema=plain(spec.schema), handler=handlers[name])
        for name, handler in handlers.items():
            entry = registry.get_entry(name)
            if (entry is None or getattr(entry, "handler", None) is not handler
                    or getattr(entry, "toolset", None) != toolset or registry.is_builtin(entry) is not False):
                self._withdraw(handlers)
                raise _c.SimRefusal("wrong_route")

    def _withdraw(self, handlers) -> None:
        drop = getattr(self._registry, "deregister", None)
        for name, handler in handlers.items():
            entry = self._registry.get_entry(name)
            if callable(drop) and entry is not None and getattr(entry, "handler", None) is handler:
                drop(name)

    def _claim(self, tool: str, args_digest: str) -> bool:
        """Consume the binding set by :meth:`call` when it names this thread, ``tool`` and exactly these args."""
        with self._bind_lock:
            if self._binding != (threading.get_ident(), tool, args_digest):
                return False
            self._binding = None
            return True

    def _handler(self, tool: str):
        port = self

        def handler(args):
            """Synthetic handler: exact parameter self-check, the call binding, then ONE world.apply; returns
            canonical JSON."""
            try:
                action, copy, target = admit_call(tool, args)
            except _c.SimRefusal as exc:
                return _c.dumps(refusal(exc.code, CATALOG[tool].action)).decode("utf-8")
            if not port._claim(tool, _c.digest(copy)):    # not inside RegistryPort.call: never commit
                return _c.dumps(refusal("wrong_route", action, target)).decode("utf-8")
            try:
                now = read_clock(port._clock)
            except _c.SimRefusal as exc:
                return _c.dumps(refusal(exc.code, action, target)).decode("utf-8")
            port._entered = True
            try:
                answer = apply_once(port._world, action, copy, target, now)
            except RuntimeError as exc:
                port._raised = exc
                raise
            return _c.dumps(answer).decode("utf-8")

        handler.__name__ = handler.__qualname__ = "sim_handler_" + tool
        return handler

    def call(self, tool, args) -> dict:
        try:
            action, copy, target = admit_call(tool, args)
        except _c.SimRefusal as exc:
            return refusal(exc.code, CATALOG[tool].action if exc.code == "malformed" else None)
        with self._lock:
            self._entered = False
            self._raised = None
            with self._bind_lock:
                self._binding = (threading.get_ident(), tool, _c.digest(copy))
            try:
                raw = self._registry.dispatch(tool, copy)
            except Exception:  # noqa: BLE001 - the host raised: whether our handler ran decides
                raised = self._raised
                if raised is not None:
                    raise raised from None
                return refusal("uncertain" if self._entered else "port_failed", action, target)
            finally:
                with self._bind_lock:
                    self._binding = None
            if self._raised is not None:
                raise self._raised                        # the host turned it into an error string: still a bug
            return self._read(raw, action, target, self._entered)

    @staticmethod
    def _read(raw, action: str, target: str, entered: bool) -> dict:
        lost = "uncertain" if entered else "port_failed"
        if not isinstance(raw, str):
            return refusal(lost, action, target)
        try:
            doc = _c.loads_strict(raw)
        except _c.SimRefusal:
            return refusal(lost, action, target)
        if not entered:
            if set(doc) != _c.TOOL_RESULT_KEYS and "error" in doc:
                return refusal(host_error_code(doc["error"]), action, target)
            try:
                doc = _c.check_tool_result(doc)
            except _c.SimRefusal:
                return refusal("port_failed", action, target)
            if doc["ok"] or doc["action"] not in (None, action):
                return refusal("port_failed", action, target)      # not produced by our handler for this call
            return doc
        try:
            doc = _c.check_tool_result(doc)
        except _c.SimRefusal:
            return refusal("uncertain", action, target)
        if doc["action"] is not None and doc["action"] != action:
            return refusal("uncertain", action, target)
        return doc
