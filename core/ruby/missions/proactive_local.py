"""Opt-in meeting briefs: a single reviewed loopback chat route, no credentials or fallback."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from ruby import local_transport
from ruby.missions import permissions

FILE = "proactive-model.json"
LOCAL_PATH = "/v1/chat/completions"
CONNECT_TIMEOUT_S = 2.0
DEADLINE_S = 120.0
MAX_RESPONSE_BYTES = 262_144


def valid(route) -> bool:
    return (isinstance(route, dict) and set(route) == {"port", "model", "local_only"}
            and route["local_only"] is True and type(route["port"]) is int and 1 <= route["port"] <= 65535
            and isinstance(route["model"], str) and ".." not in route["model"] and "//" not in route["model"]
            and bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}", route["model"])))


def _pairs(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("duplicate key")
    return obj


def _finite(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("non-finite")
    return number


def parse_strict_content(content) -> dict:
    if not isinstance(content, str):
        raise ValueError("no content")
    content.encode("utf-8")
    obj = json.loads(content, object_pairs_hook=_pairs, parse_float=_finite, parse_constant=_finite)
    if not isinstance(obj, dict):
        raise ValueError("not one object")
    json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return obj


def configured(data) -> dict | None:
    """Never infer locality from a loopback address. Require explicit owner assurance, even on first use."""
    path = Path(data) / FILE
    try:
        if not permissions.check_file(path, private=True):
            return None
        raw = permissions.read_private_file(path, limit=4096)
        route = parse_strict_content(raw.decode("utf-8")) if raw else None
        return route if valid(route) else None
    except (ValueError, OSError, RecursionError, permissions.UnsafeStorage):
        return None


def _transport(port: int, body: bytes, total_timeout: float = DEADLINE_S) -> tuple[int, bytes]:
    return local_transport.request("POST", port, LOCAL_PATH, body, CONNECT_TIMEOUT_S,
                                   min(DEADLINE_S, total_timeout), max_bytes=MAX_RESPONSE_BYTES)
