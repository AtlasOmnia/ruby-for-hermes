"""Research transport (Beta 5 E): the production PublicFetcher against a controlled local TLS server and resolver
harness. The resolver answers public addresses; ``dial`` routes the pinned address to the loopback server, so the
real TLS handshake (certificate chain + host name), HTTP parsing and every limit run for real without any network.
"""
from __future__ import annotations

import os
import shutil
import socket
import ssl
import subprocess
import threading
import time

import pytest

import test_research_fixtures as F
from ruby.missions import research, transport
from ruby.missions.transport import FetchRefused, PublicFetcher

PUBLIC = "93.184.216.34"
OTHER_HOST = "other.lfsummit.example"      # allowed, resolvable, but not in the certificate
CFG = f"""[req]
distinguished_name = dn
[dn]
[v3_ca]
basicConstraints = critical,CA:TRUE
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
[leaf]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = DNS:{F.AGENDA_HOST},DNS:{F.PEOPLE_HOST}
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid,issuer
"""
# Key identifiers make the throwaway chain valid under VERIFY_X509_STRICT, which ssl.create_default_context() turns on
# from Python 3.13: the production context stays strict and the test chain meets it (nothing is relaxed).


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    openssl = shutil.which("openssl", path=None if os.name == "nt" else "/usr/bin:/bin")
    if not openssl:
        pytest.skip("openssl CLI not available to mint the throwaway test certificate")
    d = tmp_path_factory.mktemp("pki")
    (d / "cfg").write_text(CFG)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(d)}

    if os.name == "nt":
        env.update(SystemRoot=os.environ["SystemRoot"], PATH=os.path.dirname(openssl))

    def sh(*args):
        subprocess.run([openssl, *args], cwd=d, env=env, check=True, capture_output=True, timeout=60)

    sh("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem", "-days", "2",
       "-subj", "/CN=Ruby Research Test CA", "-config", "cfg", "-extensions", "v3_ca")
    sh("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "leaf.key", "-out", "leaf.csr", "-subj",
       f"/CN={F.AGENDA_HOST}", "-config", "cfg")
    sh("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-set_serial", "2", "-days", "2",
       "-out", "leaf.pem", "-extfile", "cfg", "-extensions", "leaf")
    return d


def ok(body: bytes, ctype="text/html; charset=utf-8", extra=b""):
    return (b"HTTP/1.1 200 OK\r\nContent-Type: " + ctype.encode() + b"\r\nContent-Length: "
            + str(len(body)).encode() + b"\r\n" + extra + b"Connection: close\r\n\r\n" + body)


class TLSServer:
    """Loopback TLS server; ``routes`` maps a request path to response bytes or a ``callable(conn)``."""

    def __init__(self, pki, routes):
        self.routes, self.requests, self.connections = routes, [], 0
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(pki / "leaf.pem"), str(pki / "leaf.key"))
        self.ctx = ctx
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while True:
            try:
                raw, _ = self.sock.accept()
            except OSError:
                return
            self.connections += 1
            try:
                conn = self.ctx.wrap_socket(raw, server_side=True)
            except (ssl.SSLError, OSError):
                raw.close()
                continue
            try:
                conn.settimeout(5)
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                self.requests.append(data)
                path = data.split(b" ", 2)[1].decode() if data.count(b" ") >= 2 else "/"
                resp = self.routes.get(path, b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
                resp(conn) if callable(resp) else conn.sendall(resp)
            except (OSError, ssl.SSLError):
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def close(self):
        self.sock.close()


@pytest.fixture
def server(pki):
    servers = []

    def make(routes):
        s = TLSServer(pki, routes)
        servers.append(s)
        return s
    yield make
    for s in servers:
        s.close()


def fetcher(pki, srv, *, answers=(PUBLIC,), ctx=None, **kw):
    dialed = []

    def dial(address, port, timeout):
        dialed.append((address, port))
        return socket.create_connection(("127.0.0.1", srv.port), timeout)

    def resolve(host):
        return list(answers() if callable(answers) else answers)

    f = PublicFetcher(frozenset({F.AGENDA_HOST, F.PEOPLE_HOST, OTHER_HOST}), resolver=resolve, dial=dial,
                      tls_context=ctx or ssl.create_default_context(cafile=str(pki / "ca.pem")),
                      clock=lambda: F.RETRIEVED, **kw)
    f.dialed = dialed
    return f


def refused(fn, reason):
    with pytest.raises(FetchRefused) as e:
        fn()
    assert e.value.reason == reason
    return e.value



# ---------------------------------------------------------------- success path over real TLS

def test_fetch_pins_public_address_verifies_tls_and_sends_fixed_headers(pki, server, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")
    srv = server({"/2027/agenda": ok(b"<html>agenda</html>")})
    f = fetcher(pki, srv)
    got = f(F.AGENDA_URL, gate=lambda: True)
    assert got.text == "<html>agenda</html>" and got.status == 200 and got.content_type == "text/html"
    assert got.address == PUBLIC and f.dialed == [(PUBLIC, 443)] and got.retrieved_at == F.RETRIEVED
    req = srv.requests[0].decode()
    assert req.startswith("GET /2027/agenda HTTP/1.1\r\n")
    names = [line.split(":", 1)[0].lower() for line in req.split("\r\n")[1:] if line]
    assert names == ["host", "user-agent", "accept", "accept-encoding", "connection"]
    assert f"Host: {F.AGENDA_HOST}\r\n" in req and "Accept-Encoding: identity" in req


def test_conference_packet_end_to_end_over_tls_leaks_no_private_field(pki, server):
    srv = server({"/2027/agenda": ok(F.agenda_html().encode()),
                  "/2027/speakers.txt": ok(F.SPEAKERS_TEXT.encode(), "text/plain; charset=utf-8")})
    f = fetcher(pki, srv)
    out = research.prepare(F.event(), F.catalog(), fetch=f, gate=F.Gate(), now=F.NOW)
    assert set(out) == {"brief", "comparison", "intro1", "intro2"}
    assert "Hi Ada," in out["intro1"] and "Hi Sam," in out["intro2"]
    wire = b"".join(srv.requests).lower()
    assert len(srv.requests) == 2
    for canary in (F.TITLE_CANARY, F.GOAL_CANARY, "series-lfs", "occ-2027", "cat-lfs"):
        assert canary.lower().encode() not in wire


def test_certificate_for_another_name_is_refused(pki, server):
    srv = server({"/x": ok(b"x")})
    refused(lambda: fetcher(pki, srv)(f"https://{OTHER_HOST}/x", gate=lambda: True), "tls_verify_failed")
    assert srv.requests == []


def test_untrusted_certificate_chain_is_refused(pki, server):
    srv = server({"/2027/agenda": ok(b"x")})
    refused(lambda: fetcher(pki, srv, ctx=ssl.create_default_context())(F.AGENDA_URL, gate=lambda: True),
            "tls_verify_failed")


def test_context_without_verification_is_rejected():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with pytest.raises(ValueError):
        PublicFetcher(frozenset({F.AGENDA_HOST}), tls_context=ctx)


# ---------------------------------------------------------------- response limits

@pytest.mark.parametrize("resp, reason, retryable", [
    (b"HTTP/1.1 302 Found\r\nLocation: https://agenda.lfsummit.example/next\r\nContent-Length: 0\r\n\r\n",
     "redirect_refused", False),
    (b"HTTP/1.1 301 Moved\r\nLocation: http://127.0.0.1/\r\nContent-Length: 0\r\n\r\n", "redirect_refused", False),
    (b"HTTP/1.1 503 Busy\r\nContent-Length: 0\r\n\r\n", "http_status", True),
    (b"HTTP/1.1 404 Nope\r\nContent-Length: 0\r\n\r\n", "http_status", False),
    (ok(b"alert(1)", "application/javascript"), "content_type_refused", False),
    (ok(b"<svg/>", "image/svg+xml"), "content_type_refused", False),
    (b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi", "content_type_refused", False),
    (ok(b"\x1f\x8b", "text/html", b"Content-Encoding: gzip\r\n"), "content_encoding_refused", False),
    (ok("caf\xe9".encode("latin-1"), "text/html; charset=iso-8859-1"), "charset_refused", False),
    (ok(b"\xff\xfe bad", "text/html"), "bad_encoding", False),
    (ok(b"a\x00b", "text/plain"), "bad_encoding", False),
    (b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 999999\r\n\r\n", "too_large", False),
])
def test_response_policy(pki, server, resp, reason, retryable):
    srv = server({"/2027/agenda": resp})
    err = refused(lambda: fetcher(pki, srv)(F.AGENDA_URL, gate=lambda: True), reason)
    assert err.retryable is retryable
    assert len(srv.requests) == 1                     # nothing followed


def test_chunked_body_over_the_cap_is_refused(pki, server):
    def chunked(conn):
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nTransfer-Encoding: chunked\r\n\r\n")
        for _ in range(8):
            conn.sendall(b"200\r\n" + b"a" * 512 + b"\r\n")
        conn.sendall(b"0\r\n\r\n")
    srv = server({"/2027/agenda": chunked})
    refused(lambda: fetcher(pki, srv, max_bytes=1000)(F.AGENDA_URL, gate=lambda: True), "too_large")


def test_slow_body_hits_the_overall_time_limit(pki, server):
    def trickle(conn):
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 400\r\n\r\n")
        for _ in range(20):
            conn.sendall(b"x" * 20)
            time.sleep(0.1)
    srv = server({"/2027/agenda": trickle})
    start = time.monotonic()
    err = refused(lambda: fetcher(pki, srv, timeout=0.5)(F.AGENDA_URL, gate=lambda: True), "timeout")
    assert err.retryable and time.monotonic() - start < 1.5


# ---------------------------------------------------------------- gate

def test_closed_gate_opens_no_connection(pki, server):
    srv = server({"/2027/agenda": ok(b"x")})
    f = fetcher(pki, srv)
    refused(lambda: f(F.AGENDA_URL, gate=lambda: False), "gate_closed")
    assert f.dialed == [] and srv.connections == 0


def test_gate_closing_during_read_discards_the_body(pki, server):
    srv = server({"/2027/agenda": ok(b"secret-free but late")})
    refused(lambda: fetcher(pki, srv)(F.AGENDA_URL, gate=F.Gate(1)), "gate_closed")
    assert len(srv.requests) == 1


# ---------------------------------------------------------------- resolver harness

@pytest.mark.parametrize("answers", [
    ["10.0.0.5"], [PUBLIC, "10.0.0.5"], ["127.0.0.1"], ["::1"], ["::ffff:10.0.0.1"], ["169.254.169.254"],
    ["100.64.0.1"], ["fe80::1"], ["fc00::1"], ["0.0.0.0"], ["224.0.0.1"], ["192.0.2.10"], ["2002:0a00:0001::1"],
    ["64:ff9b::a00:1"], ["198.18.0.1"],
])
def test_non_public_destinations_are_refused_before_connecting(pki, server, answers):
    srv = server({})
    f = fetcher(pki, srv, answers=answers)
    refused(lambda: f(F.AGENDA_URL, gate=lambda: True), "non_public_address")
    assert f.dialed == [] and srv.connections == 0


def test_dns_failure_is_transient_and_empty_answer_refused(pki, server):
    srv = server({})

    def boom():
        raise OSError("nxdomain")
    assert refused(lambda: fetcher(pki, srv, answers=boom)(F.AGENDA_URL, gate=lambda: True),
                   "dns_failed").retryable
    refused(lambda: fetcher(pki, srv, answers=[])(F.AGENDA_URL, gate=lambda: True), "dns_failed")


def test_rebinding_after_pinning_is_refused(pki, server):
    srv = server({"/2027/agenda": ok(b"one"), "/2027/b": ok(b"two")})
    answers = iter([[PUBLIC], ["93.184.216.99"], ["10.0.0.1"]])
    f = fetcher(pki, srv, answers=lambda: next(answers))
    assert f(F.AGENDA_URL, gate=lambda: True).text == "one"
    refused(lambda: f(f"https://{F.AGENDA_HOST}/2027/b", gate=lambda: True), "dns_changed")
    refused(lambda: f(f"https://{F.AGENDA_HOST}/2027/b", gate=lambda: True), "non_public_address")
    assert f.dialed == [(PUBLIC, 443)]


# ---------------------------------------------------------------- URL and address policy (pure)

@pytest.mark.parametrize("url, reason", [
    ("http://agenda.lfsummit.example/", "scheme_refused"),
    ("ftp://agenda.lfsummit.example/", "scheme_refused"),
    ("https://agenda.lfsummit.example:8443/", "port_refused"),
    ("https://user@agenda.lfsummit.example/", "userinfo_refused"),
    ("https://93.184.216.34/", "ip_literal_refused"),
    ("https://evil.example/", "host_not_allowed"),
    ("https://agenda.lfsummit.example.evil.example/", "host_not_allowed"),
    ("https://agenda.lfsummit.example/a#frag", "bad_url"),
    ("https://agenda.lfsummit.example/a b", "bad_url"),
    ("https://agenda.lfsummit.example/\u00e9", "bad_url"),
    ("https://xn--agnda-fsa.lfsummit.example\\@evil/", "bad_url"),
    ("https://localhost/", "bad_host"),
    ("https:///nohost", "bad_url"),
    ("https://agenda.lfsummit.example/" + "a" * 2100, "bad_url"),
    (None, "bad_url"),
])
def test_url_policy(url, reason):
    refused(lambda: transport.check_url(url, {F.AGENDA_HOST, "localhost"}), reason)


def test_url_policy_accepts_approved_https_with_default_port_and_query():
    assert transport.check_url("https://Agenda.LFSummit.example:443/a?b=1", {F.AGENDA_HOST}) == \
        (F.AGENDA_HOST, "/a?b=1")


def test_public_address_classification():
    assert transport.public_address("93.184.216.34") and transport.public_address("2606:2800:220:1:248:1893:25c8:1946")
    for a in ("10.1.1.1", "172.16.0.1", "192.168.1.1", "127.0.0.2", "::", "::ffff:8.8.8.8", "not-an-ip"):
        assert not transport.public_address(a)


def test_offline_fetcher_applies_the_same_policy():
    f = F.offline()
    refused(lambda: f("https://evil.example/x", gate=lambda: True), "host_not_allowed")
    refused(lambda: f(F.AGENDA_URL, gate=lambda: False), "gate_closed")
    g = F.offline({F.AGENDA_URL: ("application/json", b"{}")})
    refused(lambda: g(F.AGENDA_URL, gate=lambda: True), "content_type_refused")
    assert [r.url for r in f.requests] == []


def test_production_fetch_is_limited_to_catalog_hosts():
    f = transport.production_fetch([F.AGENDA_HOST])
    assert isinstance(f, PublicFetcher) and f.allowed_hosts == frozenset({F.AGENDA_HOST})
    assert f.tls_context.verify_mode == ssl.CERT_REQUIRED and f.tls_context.check_hostname
    refused(lambda: f(F.PEOPLE_URL, gate=lambda: True), "host_not_allowed")     # refused before any resolution
