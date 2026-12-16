"""Loopback-only HTTP for the opt-in local chat client (Beta 6 T3, ``router.json`` ``"client": "openai-local"``).

- One direct ``http.client`` connection to the fixed numeric host ``127.0.0.1`` on a configured port. The host is
  not a parameter, so a name, another address or a remote URL cannot be reached through this module. No proxy
  (``HTTP(S)_PROXY`` / ``ALL_PROXY``) is consulted, no tunnel is set and no credential, cookie or ``Authorization``
  header is ever sent.
- Only ``GET /v1/models`` and ``POST /v1/chat/completions``. A 3xx is returned as is and never followed.
- Bounded: the request body (``MAX_REQUEST_BYTES``), the response body (``max_bytes``, checked against
  ``Content-Length`` before reading and while reading), a separate connect timeout and one total deadline that also
  covers a slowly dripped body. A compressed response (``Content-Encoding`` other than identity) is refused.
- ``RUBY_NO_NETWORK=1`` refuses every call before any socket is created (:class:`NetworkRefused`).

``request`` returns ``(status, raw_body_bytes)``; errors are ``OSError`` subclasses and never carry a body. An error
raised after the response status line arrived is tagged ``exc.ruby_phase = "response"`` (the router's S14.3 rule:
a request the server answered is never re-sent).
"""
from __future__ import annotations

import http.client
import os
import time

HOST = "127.0.0.1"
PATHS = {"GET": "/v1/models", "POST": "/v1/chat/completions"}
MAX_REQUEST_BYTES = 262_144
MAX_RESPONSE_BYTES = 262_144
READ_CHUNK = 16_384
RESPONSE_PHASE = "response"


class NetworkRefused(ConnectionRefusedError):
    """``RUBY_NO_NETWORK=1``: nothing was sent and no socket was created."""


class ResponseRefused(OSError):
    """The server answered with something this client will not read (too large, compressed, too slow)."""


def network_disabled() -> bool:
    return os.environ.get("RUBY_NO_NETWORK") == "1"


def _check(method, port, path, body, connect_timeout, total_timeout, max_bytes) -> None:
    if method not in PATHS or path != PATHS[method]:
        raise ValueError("local_transport: method/path not allowed")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("local_transport: invalid port")
    if method == "GET" and body is not None:
        raise ValueError("local_transport: GET has no body")
    if method == "POST" and (type(body) is not bytes or len(body) > MAX_REQUEST_BYTES):
        raise ValueError("local_transport: invalid body")
    for t in (connect_timeout, total_timeout):
        if isinstance(t, bool) or not isinstance(t, (int, float)) or not 0 < t <= 3600:
            raise ValueError("local_transport: invalid timeout")
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_RESPONSE_BYTES:
        raise ValueError("local_transport: invalid max_bytes")


def _tag(exc: BaseException) -> BaseException:
    try:
        setattr(exc, "ruby_phase", RESPONSE_PHASE)
    except AttributeError:  # pragma: no cover — an exception type without a __dict__
        pass
    return exc


def request(method: str, port: int, path: str, body: bytes | None, connect_timeout: float, total_timeout: float,
            *, max_bytes: int = MAX_RESPONSE_BYTES, clock=time.monotonic) -> tuple[int, bytes]:
    """One loopback HTTP exchange -> ``(status, raw)``. See the module docstring for every bound."""
    _check(method, port, path, body, connect_timeout, total_timeout, max_bytes)
    if network_disabled():
        raise NetworkRefused("RUBY_NO_NETWORK")
    start = clock()
    conn = http.client.HTTPConnection(HOST, port, timeout=min(connect_timeout, total_timeout))
    responded = False
    try:
        conn.connect()
        left = total_timeout - (clock() - start)
        if left <= 0:
            raise TimeoutError("total timeout")
        conn.sock.settimeout(left)
        headers = {"Host": f"{HOST}:{port}", "Accept": "application/json", "Accept-Encoding": "identity",
                   "User-Agent": "Ruby-local/0.3", "Connection": "close"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        responded = True
        status = int(resp.status)
        encoding = (resp.getheader("Content-Encoding") or "identity").strip().lower()
        if encoding != "identity":
            raise ResponseRefused("compressed response")
        length = resp.getheader("Content-Length")
        if length is not None and length.strip().isdigit() and int(length) > max_bytes:
            raise ResponseRefused("response too large")
        chunks, size = [], 0
        while True:
            left = total_timeout - (clock() - start)
            if left <= 0:
                raise TimeoutError("total timeout")
            if conn.sock is not None:
                conn.sock.settimeout(left)
            chunk = resp.read(min(READ_CHUNK, max_bytes + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > max_bytes:
                raise ResponseRefused("response too large")
        if clock() - start > total_timeout:
            raise TimeoutError("total timeout")
        return status, b"".join(chunks)
    except (OSError, http.client.HTTPException) as exc:
        err = exc if isinstance(exc, OSError) else ConnectionError(type(exc).__name__)
        if responded:
            _tag(err)
        if err is exc:
            raise
        raise err from None
    finally:
        conn.close()
