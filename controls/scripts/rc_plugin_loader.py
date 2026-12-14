"""Load the shipped ``dashboard/plugin_api.py`` outside the Hermes host (source-only helper, never shipped).

Used by ``offline_check.py`` and ``tests_windows/``. FastAPI / Starlette are replaced by minimal stand-ins (the route
functions are plain ``async def``s; only ``APIRouter`` decorators, ``Request``, ``JSONResponse`` and
``run_in_threadpool`` are touched), so a Windows interpreter without the host's web stack can run the backend's own
scope, environment and subprocess code unchanged. ``hermes_constants`` is imported by the plugin at call time; callers
install ``hermes_constants_stub(...)`` in ``sys.modules`` while they call it.
"""
from __future__ import annotations

import importlib.util
import itertools
import sys
import types
from pathlib import Path

STUBBED = ("fastapi", "fastapi.responses", "starlette", "starlette.concurrency")
_seq = itertools.count()


class APIRouter:
    def __init__(self, *a, **kw):
        self.routes: list[tuple[str, str, object]] = []

    def _add(self, method: str, path: str):
        def deco(fn):
            self.routes.append((method, path, fn))
            return fn
        return deco

    def get(self, path, **kw):
        return self._add("GET", path)

    def post(self, path, **kw):
        return self._add("POST", path)


class Request:
    """``await request.body()`` only."""

    def __init__(self, raw: bytes = b""):
        self._raw = raw

    async def body(self) -> bytes:
        return self._raw


class JSONResponse:
    def __init__(self, content, status_code: int = 200):
        self.content, self.status_code = content, status_code


async def run_in_threadpool(fn, *a, **kw):
    return fn(*a, **kw)


def _stub_modules() -> dict:
    fastapi = types.ModuleType("fastapi")
    fastapi.APIRouter, fastapi.Request = APIRouter, Request
    responses = types.ModuleType("fastapi.responses")
    responses.JSONResponse = JSONResponse
    fastapi.responses = responses
    starlette = types.ModuleType("starlette")
    concurrency = types.ModuleType("starlette.concurrency")
    concurrency.run_in_threadpool = run_in_threadpool
    starlette.concurrency = concurrency
    return {"fastapi": fastapi, "fastapi.responses": responses, "starlette": starlette,
            "starlette.concurrency": concurrency}


def load_plugin_api(path: Path):
    """Import ``path`` as a fresh, uniquely named module with the stand-ins; ``sys.modules`` is restored after."""
    path = Path(path)
    saved = {k: sys.modules.get(k) for k in STUBBED}
    try:
        sys.modules.update(_stub_modules())
        spec = importlib.util.spec_from_file_location(f"rc_plugin_api_{next(_seq)}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    return mod


def hermes_constants_stub(home, agent_dir: Path | None = None) -> types.ModuleType:
    """A stand-in for the host's ``hermes_constants``: ``get_hermes_home()`` returns ``home`` (a path or a
    zero-argument callable); ``__file__`` sits in ``agent_dir`` (the Hermes checkout) when given."""
    mod = types.ModuleType("hermes_constants")
    mod.get_hermes_home = (lambda: Path(home())) if callable(home) else (lambda: Path(home))
    mod.__file__ = str(Path(agent_dir) / "hermes_constants.py") if agent_dir else str(
        Path(__file__).resolve().parent / "no-hermes-checkout" / "hermes_constants.py")
    return mod


def response(res):
    """``(status, body)`` for a route result: a ``JSONResponse`` stand-in or a plain dict (200)."""
    if isinstance(res, JSONResponse):
        return res.status_code, res.content
    return 200, res


def run_route(coro):
    """Drive a route coroutine to completion without an event loop (with the stand-ins nothing ever suspends; no
    loop means no self-pipe socket pair, so this also works with sockets disabled)."""
    try:
        coro.send(None)
    except StopIteration as done:
        return done.value
    coro.close()
    raise RuntimeError("route suspended: not supported outside the host")
