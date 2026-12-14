"""Minimal stdlib HTTP JSON getter: ``get_json(url, headers, timeout) -> (status, obj)``. Never logs headers."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

USER_AGENT = "Ruby-heartbeat/0.2 (local, read-only)"
MAX_BYTES = 4_000_000


def get_json(url: str, headers: dict | None = None, timeout: float = 15.0):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                                               **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(MAX_BYTES + 1)
            status = resp.status
    except urllib.error.HTTPError as exc:
        return exc.code, None
    if len(body) > MAX_BYTES:
        return 413, None
    try:
        return status, json.loads(body.decode("utf-8") or "null")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, None
