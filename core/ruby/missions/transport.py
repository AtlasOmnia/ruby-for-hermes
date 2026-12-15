"""Bounded public HTTPS reads for mission research (Beta 5 E).

:class:`PublicFetcher` is the production transport; :class:`OfflineFetcher` is the injected offline equivalent with
the same URL policy and response checks but no sockets. Both are called as ``fetch(url, *, gate) -> Fetched`` and
raise :class:`FetchRefused` (``reason`` code, ``retryable`` flag) for everything else. Neither writes files, logs a
URL / header / body, or keeps cookies.

URL policy (:func:`check_url`): absolute ``https`` only, port 443, ASCII LDH host name (no IP literal, no
userinfo, no fragment, no control or space characters, at most 2048 characters), host exactly in the fetcher's
operator-approved allowlist. URLs come only from an approved catalog, never from an event, a page or a model.

Connection policy (:class:`PublicFetcher`):

- one overall deadline (``timeout`` seconds) covers the whole read: the host name lookup, the connection and TLS
  handshake (each bounded by the time left) and every read of the status line, headers and body (each read is
  bounded by the time left, so a server that drips bytes cannot stretch it). The system resolver cannot be
  cancelled, so the lookup runs on a daemon thread that is abandoned at the deadline (``dns_timeout``, retryable);
  while an abandoned lookup is still running the fetcher starts no other (no thread pile-up), and its late answer is
  never used or pinned. Same system resolver, same host: no new network path;
- the host is resolved once per fetcher (one mission invocation); every address must be global unicast (no
  loopback, private, link-local, shared, reserved, multicast, documentation, IPv4-mapped / NAT64 / 6to4 private
  ...). The first answer is pinned: a later answer for the same host that differs is refused (``dns_changed``) and the
  connection always goes to the pinned address, so DNS rebinding cannot redirect it;
- one direct TCP connection to that address (no environment or system proxy is ever consulted), TLS with
  certificate verification and the host name checked against the certificate (SNI = host); a context without
  ``CERT_REQUIRED`` and ``check_hostname`` is refused;
- one ``GET`` with fixed headers (no cookie, credential, referrer, or caller-supplied header); ``Accept-Encoding:
  identity``;
- the response must be ``200`` (3xx = ``redirect_refused``: redirects are never followed), ``text/html`` or
  ``text/plain``, UTF-8 / ASCII charset, no content coding, at most ``max_bytes`` (declared or read), within
  ``timeout`` seconds overall (checked between reads). Bodies are decoded strictly as UTF-8.

Nothing in a body is executed or followed: no scripts, subresources, links, refreshes or "next" instructions.
``gate()`` (fresh zero-argument bool) is checked before the connection is opened and again before the body is
released to the caller; a closed gate discards the body (``gate_closed``).
"""
from __future__ import annotations

import hashlib
import http.client
import io
import ipaddress
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterable
from urllib.parse import urlsplit

USER_AGENT = "Ruby-Missions/0.1 (local research; no cookies)"
MAX_URL = 2048
MAX_BYTES = 512 * 1024
TIMEOUT_S = 10.0
CONTENT_TYPES = frozenset({"text/html", "text/plain"})
_CHARSETS = frozenset({"utf-8", "utf8", "us-ascii", "ascii"})
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class FetchRefused(Exception):
    """A read that did not produce a usable public document. ``reason`` is a stable code; no URL or body text."""

    def __init__(self, reason: str, *, retryable: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.retryable = retryable


@dataclass(frozen=True)
class Fetched:
    url: str
    host: str
    address: str | None          # pinned peer address (None for offline)
    status: int
    content_type: str
    text: str
    sha256: str
    size: int
    retrieved_at: datetime       # aware


@dataclass(frozen=True)
class Request:
    """What a fetcher sent (kept in memory for inspection by tests and diagnostics; never persisted)."""
    url: str
    host: str
    address: str | None
    headers: tuple[tuple[str, str], ...]


def check_url(url: object, allowed_hosts: Iterable[str]) -> tuple[str, str]:
    """``(host, path_and_query)`` of an allowed public https URL; ``FetchRefused`` otherwise."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL:
        raise FetchRefused("bad_url")
    if any(ord(c) <= 32 or ord(c) >= 127 for c in url) or "\\" in url:
        raise FetchRefused("bad_url")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise FetchRefused("bad_url") from None
    if parts.scheme != "https":
        raise FetchRefused("scheme_refused")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise FetchRefused("userinfo_refused")
    if port not in (None, 443):
        raise FetchRefused("port_refused")
    if parts.fragment or "#" in url:
        raise FetchRefused("bad_url")
    host = (parts.hostname or "").lower()
    if not host or host != parts.netloc.lower().removesuffix(":443"):
        raise FetchRefused("bad_url")
    try:
        ipaddress.ip_address(host.strip("[]"))
        raise FetchRefused("ip_literal_refused")
    except ValueError:
        pass
    labels = host.split(".")
    if len(labels) < 2 or len(host) > 253 or not all(_LABEL.match(x) for x in labels) or labels[-1].isdigit():
        raise FetchRefused("bad_host")
    allowed = {h.lower() for h in allowed_hosts}
    if host not in allowed:
        raise FetchRefused("host_not_allowed")
    path = parts.path or "/"
    if not path.startswith("/"):
        raise FetchRefused("bad_url")
    return host, path + (f"?{parts.query}" if parts.query else "")


def public_address(text: str) -> bool:
    """True only for a global unicast address that is not a tunnelled / mapped private one."""
    try:
        ip = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None or ip.sixtofour is not None or ip.teredo is not None:
            return False
        if ip in ipaddress.ip_network("64:ff9b::/96") or ip in ipaddress.ip_network("64:ff9b:1::/48"):
            return False
    if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
        return False
    if isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("100.64.0.0/10"):
        return False
    return True


def _system_resolve(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    return [str(info[4][0]) for info in infos]


def _system_dial(address: str, port: int, timeout: float) -> socket.socket:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect((address, port))
    except BaseException:
        sock.close()
        raise
    return sock


def _media(content_type: str | None) -> tuple[str, str | None]:
    if not content_type:
        raise FetchRefused("content_type_refused")
    main, *params = [p.strip() for p in content_type.split(";")]
    charset = None
    for p in params:
        k, _, v = p.partition("=")
        if k.strip().lower() == "charset":
            charset = v.strip().strip('"').lower()
    return main.lower(), charset


def accept_body(content_type: str | None, encoding: str | None, body: bytes, max_bytes: int) -> tuple[str, str]:
    """``(media type, text)`` of an acceptable body; shared by the online and offline fetchers."""
    if encoding and encoding.strip().lower() not in ("identity",):
        raise FetchRefused("content_encoding_refused")
    media, charset = _media(content_type)
    if media not in CONTENT_TYPES:
        raise FetchRefused("content_type_refused")
    if charset is not None and charset not in _CHARSETS:
        raise FetchRefused("charset_refused")
    if len(body) > max_bytes:
        raise FetchRefused("too_large")
    try:
        text = body.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise FetchRefused("bad_encoding") from None
    if "\x00" in text:
        raise FetchRefused("bad_encoding")
    return media, text


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _left(deadline: float) -> float:
    """Seconds left before ``deadline`` (monotonic); ``timeout`` once it has passed."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise FetchRefused("timeout", retryable=True)
    return remaining


class _DeadlineRaw(io.RawIOBase):
    """Raw reader over the TLS socket: every ``recv`` is bounded by the time left before the overall deadline."""

    def __init__(self, sock, deadline: float):
        super().__init__()
        self._sock, self._io, self._deadline = sock, sock.makefile("rb", buffering=0), deadline

    def readable(self):
        return True

    def readinto(self, buf):
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("read deadline")
        self._sock.settimeout(remaining)
        return self._io.readinto(buf)

    def close(self):
        try:
            self._io.close()
        finally:
            super().close()


def _deadline_response(deadline: float):
    def make(sock, *args, **kwargs):
        resp = http.client.HTTPResponse(sock, *args, **kwargs)
        resp.fp.close()                                    # replace the unbounded socket file before any read
        resp.fp = io.BufferedReader(_DeadlineRaw(sock, deadline))
        return resp
    return make


def _require_gate(gate: Callable[[], bool]) -> None:
    if not callable(gate) or gate() is not True:
        raise FetchRefused("gate_closed")


class _PinnedConnection(http.client.HTTPConnection):
    """HTTP over TLS to a pinned address, with the certificate checked for ``host``. Never uses a proxy."""
    default_port = 443

    def __init__(self, host: str, address: str, *, timeout: float, context: ssl.SSLContext, dial):
        super().__init__(host, 443, timeout=timeout)
        self._address, self._context, self._dial = address, context, dial

    def connect(self):  # noqa: D102 - http.client hook
        raw = self._dial(self._address, 443, self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


@dataclass
class PublicFetcher:
    """Production transport. One instance per mission invocation (DNS answers are pinned for its lifetime).

    ``resolver(host) -> [address]``, ``dial(address, port, timeout) -> socket`` and ``tls_context`` are injectable
    for offline tests (a controlled resolver and a local TLS server); production uses the system resolver, a direct
    socket and ``ssl.create_default_context()``.
    """
    allowed_hosts: frozenset[str]
    resolver: Callable[[str], list[str]] | None = None
    dial: Callable[[str, int, float], socket.socket] | None = None
    tls_context: ssl.SSLContext | None = None
    clock: Callable[[], datetime] | None = None
    timeout: float = TIMEOUT_S
    max_bytes: int = MAX_BYTES
    requests: list[Request] = field(default_factory=list)
    _pins: dict[str, tuple[str, ...]] = field(default_factory=dict)
    _lookup: threading.Thread | None = field(default=None, repr=False)

    def __post_init__(self):
        self.allowed_hosts = frozenset(h.lower() for h in self.allowed_hosts)
        ctx = self.tls_context or ssl.create_default_context()
        if ctx.verify_mode != ssl.CERT_REQUIRED or not ctx.check_hostname:
            raise ValueError("TLS context must verify certificates and host names")
        self.tls_context = ctx
        self._context: ssl.SSLContext = ctx

    def _resolve(self, host: str, deadline: float) -> list:
        """The resolver's answer within the deadline; an unfinished lookup is abandoned, never awaited further."""
        if self._lookup is not None and self._lookup.is_alive():
            raise FetchRefused("dns_timeout", retryable=True)
        resolver = self.resolver or _system_resolve
        box: dict = {}

        def lookup():
            try:
                box["answer"] = list(resolver(host))
            except Exception as exc:  # noqa: BLE001 - handed back to the caller below
                box["error"] = exc
        worker = threading.Thread(target=lookup, name="ruby-missions-dns", daemon=True)
        self._lookup = worker
        worker.start()
        worker.join(max(0.0, deadline - time.monotonic()))
        if worker.is_alive():
            raise FetchRefused("dns_timeout", retryable=True)
        if "error" in box:
            if isinstance(box["error"], (OSError, UnicodeError)):
                raise FetchRefused("dns_failed", retryable=True)
            raise box["error"]
        return box.get("answer") or []

    def _pin(self, host: str, deadline: float) -> str:
        answer = self._resolve(host, deadline)
        addresses = tuple(sorted({str(a) for a in answer}))
        if not addresses:
            raise FetchRefused("dns_failed", retryable=True)
        if not all(public_address(a) for a in addresses):
            raise FetchRefused("non_public_address")
        pinned = self._pins.setdefault(host, addresses)
        if pinned != addresses:
            raise FetchRefused("dns_changed")
        return pinned[0]

    def __call__(self, url: str, *, gate: Callable[[], bool]) -> Fetched:
        host, target = check_url(url, self.allowed_hosts)
        _require_gate(gate)
        deadline = time.monotonic() + self.timeout          # one deadline for lookup, connect, handshake and reads
        address = self._pin(host, deadline)
        headers = (("Host", host), ("User-Agent", USER_AGENT), ("Accept", "text/html, text/plain;q=0.9"),
                   ("Accept-Encoding", "identity"), ("Connection", "close"))
        self.requests.append(Request(url, host, address, headers))
        conn = _PinnedConnection(host, address, timeout=_left(deadline), context=self._context,
                                 dial=self.dial or _system_dial)
        conn.response_class = _deadline_response(deadline)
        chunks: list[bytes] = []
        try:
            conn.connect()                                  # dial + handshake, each bounded by the time left
            conn.sock.settimeout(_left(deadline))
            conn.putrequest("GET", target, skip_host=True, skip_accept_encoding=True)
            for k, v in headers:
                conn.putheader(k, v)
            conn.endheaders()
            resp = conn.getresponse()
            status = int(resp.status)
            if 300 <= status < 400:
                raise FetchRefused("redirect_refused")
            if status != 200:
                raise FetchRefused("http_status", retryable=status in _RETRYABLE_STATUS)
            content_type = resp.getheader("Content-Type")
            encoding = resp.getheader("Content-Encoding")
            _media(content_type)
            declared = resp.getheader("Content-Length")
            if declared is not None and declared.strip().isdigit() and int(declared) > self.max_bytes:
                raise FetchRefused("too_large")
            size = 0
            while True:
                _left(deadline)
                chunk = resp.read1(16384)
                if not chunk:
                    break
                size += len(chunk)
                if size > self.max_bytes:
                    raise FetchRefused("too_large")
                chunks.append(chunk)
            if time.monotonic() > deadline:
                raise FetchRefused("timeout", retryable=True)
        except FetchRefused:
            raise
        except ssl.SSLCertVerificationError:
            raise FetchRefused("tls_verify_failed") from None
        except ssl.SSLError:
            raise FetchRefused("tls_failed", retryable=True) from None
        except (TimeoutError, socket.timeout):
            raise FetchRefused("timeout", retryable=True) from None
        except (OSError, http.client.HTTPException):
            raise FetchRefused("network_failed", retryable=True) from None
        finally:
            conn.close()
        body = b"".join(chunks)
        media, text = accept_body(content_type, encoding, body, self.max_bytes)
        _require_gate(gate)
        return Fetched(url, host, address, status, media, text, hashlib.sha256(body).hexdigest(), len(body),
                       (self.clock or _utc_now)())


@dataclass
class OfflineFetcher:
    """Injected offline equivalent: ``pages`` maps a URL to ``(content_type, body bytes)`` or to a
    :class:`FetchRefused` to raise. Same URL policy, gate and body checks as :class:`PublicFetcher`; no sockets.
    Offline success is not evidence of web capability."""
    allowed_hosts: frozenset[str]
    pages: dict
    clock: Callable[[], datetime] | None = None
    max_bytes: int = MAX_BYTES
    requests: list[Request] = field(default_factory=list)

    def __call__(self, url: str, *, gate: Callable[[], bool]) -> Fetched:
        host, _ = check_url(url, {h.lower() for h in self.allowed_hosts})
        _require_gate(gate)
        self.requests.append(Request(url, host, None, (("Host", host), ("User-Agent", USER_AGENT))))
        page = self.pages.get(url)
        if page is None:
            raise FetchRefused("http_status")
        if isinstance(page, FetchRefused):
            raise page
        content_type, body = page
        media, text = accept_body(content_type, None, body, self.max_bytes)
        _require_gate(gate)
        return Fetched(url, host, None, 200, media, text, hashlib.sha256(body).hexdigest(), len(body),
                       (self.clock or _utc_now)())


def production_fetch(allowed_hosts: Iterable[str]) -> PublicFetcher:
    """The real transport for one invocation, limited to an approved catalog's hosts."""
    return PublicFetcher(frozenset(allowed_hosts))
