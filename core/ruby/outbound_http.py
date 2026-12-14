"""Hardened outbound HTTP for the requests that carry a credential (the Telegram bot token in the URL path, a
collector's ``Authorization`` header). Stdlib ``http.client`` only, so Ruby opens a connection only to what is
configured:

- One direct connection to the URL's own host and port. No environment (``HTTP(S)_PROXY`` / ``ALL_PROXY``) or system
  proxy is ever consulted, so ambient configuration cannot route a credential through another host.
- ``https`` is verified with the default TLS context.
- A redirect to another origin (scheme, host or port differ, or userinfo in the target) is never followed: the 3xx
  status comes back as is. With ``follow_redirects`` (GET / HEAD only) at most :data:`MAX_REDIRECTS` same-origin hops are
  followed with the same headers; a POST is never redirected.
- Only absolute ``http`` / ``https`` URLs with a host and no userinfo; anything else raises ``ValueError``.

``request`` returns ``(status, body)`` for every HTTP status (4xx / 5xx included) and raises ``OSError`` /
``http.client.HTTPException`` on network failure. It never logs a URL, header or body.
"""
from __future__ import annotations

import http.client
import ssl
from urllib.parse import urljoin, urlsplit

MAX_REDIRECTS = 3
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_TLS: ssl.SSLContext | None = None


def _tls() -> ssl.SSLContext:
    global _TLS
    if _TLS is None:
        _TLS = ssl.create_default_context()
    return _TLS


def origin(url: str) -> tuple[str, str, int]:
    """``(scheme, host, port)`` of an absolute http(s) URL; ``ValueError`` for anything else (or userinfo)."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("only absolute http(s) URLs")
    if "@" in parts.netloc:
        raise ValueError("userinfo in URL refused")
    return scheme, parts.hostname.lower(), parts.port or (443 if scheme == "https" else 80)


def _once(method: str, url: str, body: bytes | None, headers: dict, timeout: float, max_bytes: int):
    scheme, host, port = origin(url)
    parts = urlsplit(url)
    if scheme == "https":
        conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=_tls())
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        status = int(resp.status)
        location = resp.getheader("Location")
        data = resp.read(max_bytes)
    finally:
        conn.close()
    return status, data, location


def request(method: str, url: str, *, body: bytes | None = None, headers: dict | None = None, timeout: float,
            max_bytes: int, follow_redirects: bool = False) -> tuple[int, bytes]:
    method = method.upper()
    headers = dict(headers or {})
    status, data, location = _once(method, url, body, headers, timeout, max_bytes)
    hops = 0
    while (follow_redirects and method in ("GET", "HEAD") and status in REDIRECT_STATUSES and location
           and hops < MAX_REDIRECTS):
        target = urljoin(url, location)
        try:
            if origin(target) != origin(url):
                break                                     # another origin: never follow, return the 3xx
        except ValueError:
            break
        url, hops = target, hops + 1
        status, data, location = _once(method, url, None, headers, timeout, max_bytes)
    return status, data
