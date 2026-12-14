"""Fake router transport + clock for router tests (no network). Responses mimic llama.cpp router shapes."""
from __future__ import annotations

import json


class FakeClock:
    def __init__(self, start: float = 1000.0):
        self.t = start
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.t += s


def models_doc(entries: list[tuple[str, str]]) -> dict:
    """[(id, status)] -> GET /models body (llama.cpp router mode)."""
    return {"object": "list", "data": [{"id": i, "object": "model", "status": {"value": s}} for i, s in entries]}


def slots_doc(busy: list[bool]) -> list[dict]:
    return [{"id": n, "is_processing": b} for n, b in enumerate(busy)]


def completion_doc(content, model: str = "daily/test-model", prompt_tokens: int = 120, completion_tokens: int = 30):
    text = content if isinstance(content, str) else json.dumps(content)
    return {"model": model, "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}}


class FakeTransport:
    """Scripted transport. ``script`` maps a path key ("GET /models", "GET /slots", "POST /v1/chat/completions")
    to a list of responses consumed in order (the last one repeats). A response is ``(status, obj)`` or an
    exception instance to raise."""

    def __init__(self, script: dict, clock: FakeClock | None = None, cost_s: float = 0.0):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls: list[tuple[str, str, dict | None, float, float]] = []
        self.clock = clock
        self.cost_s = cost_s

    def __call__(self, method: str, url: str, body: dict | None, connect_timeout: float, total_timeout: float):
        path = url.split("://", 1)[1].split("/", 1)[1] if "/" in url.split("://", 1)[1] else ""
        path = "/" + path.split("?", 1)[0]
        key = f"{method} {path}"
        self.calls.append((method, url, body, connect_timeout, total_timeout))
        if self.clock is not None and self.cost_s:
            self.clock.t += self.cost_s
        seq = self.script.get(key)
        if not seq:
            return 404, None
        resp = seq[0] if len(seq) == 1 else seq.pop(0)
        if isinstance(resp, BaseException):
            raise resp
        return resp

    def posts(self) -> list:
        return [c for c in self.calls if c[0] == "POST"]
