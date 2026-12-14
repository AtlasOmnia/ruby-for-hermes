"""Minimal stdlib HTTP JSON getter: ``get_json(url, headers, timeout) -> (status, obj)``. Never logs headers.

Goes through :mod:`ruby.outbound_http`: a direct connection to the URL's own host (no environment / system proxy) and
same-origin redirects only, so a collector's ``Authorization`` header never reaches another origin."""
from __future__ import annotations

import json

from .. import outbound_http

USER_AGENT = "Ruby-heartbeat/0.2 (local, read-only)"
MAX_BYTES = 4_000_000


def get_json(url: str, headers: dict | None = None, timeout: float = 15.0):
    status, body = outbound_http.request("GET", url, headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                                                              **(headers or {})},
                                         timeout=timeout, max_bytes=MAX_BYTES + 1, follow_redirects=True)
    if not 200 <= status < 300:
        return status, None
    if len(body) > MAX_BYTES:
        return 413, None
    try:
        return status, json.loads(body.decode("utf-8") or "null")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, None
