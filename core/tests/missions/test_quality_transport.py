"""Quality lane: transport deadlines and a real loopback TLS journey through the scheduled worker.

Every read has one overall deadline: the system resolver (which cannot be cancelled) runs on an abandoned daemon
thread, and every read after the handshake is bounded by the time left. The end-to-end case runs the production
``PublicFetcher`` over real TLS to a loopback server (controlled resolver answer, test CA) inside ``worker.run``
with the real engine and research, while an audit hook proves no connection or lookup left the loopback interface.
"""
from __future__ import annotations

import json
import socket
import ssl
import sys
import threading
import time

import pytest

import test_research_fixtures as F
import test_runtime_support as S
from test_research_transport import PUBLIC, fetcher, ok, pki, server  # noqa: F401 - pytest fixtures
from ruby.missions import configuration as C, engine, transport, worker
from ruby.missions.transport import FetchRefused, PublicFetcher


def timed(fn, *, guard=8.0):
    """(exception or result, seconds); fails instead of hanging if ``fn`` outlives ``guard``."""
    box = {}

    def run():
        t0 = time.monotonic()
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box["value"] = exc
        box["took"] = time.monotonic() - t0
    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(guard)
    assert not th.is_alive(), f"fetch still running after {guard}s: deadline not enforced"
    return box["value"], box["took"]


class HungResolver:
    def __init__(self, answer=(PUBLIC,)):
        self.release, self.calls, self.answer = threading.Event(), 0, list(answer)

    def __call__(self, host):
        self.calls += 1
        self.release.wait(10)
        return self.answer


def test_a_hung_dns_lookup_is_abandoned_at_the_deadline_and_never_piles_up(pki, server):
    srv = server({"/2027/agenda": ok(b"<html>agenda</html>")})
    hung = HungResolver()
    f = fetcher(pki, srv, timeout=0.4)
    f.resolver = hung
    err, took = timed(lambda: f(F.AGENDA_URL, gate=lambda: True))
    assert isinstance(err, FetchRefused) and err.reason == "dns_timeout" and err.retryable
    assert took < 1.5 and f.dialed == [] and srv.connections == 0
    err, took = timed(lambda: f(F.PEOPLE_URL, gate=lambda: True))          # lookup still stuck: refuse at once
    assert isinstance(err, FetchRefused) and err.reason == "dns_timeout" and took < 0.2
    assert hung.calls == 1 and f._lookup.daemon and f._lookup.name == "ruby-missions-dns"
    hung.release.set()
    f._lookup.join(2)
    assert f._pins == {}                                                    # the late answer is never pinned
    got = f(F.AGENDA_URL, gate=lambda: True)                               # a fresh lookup works afterwards
    assert got.text == "<html>agenda</html>" and hung.calls == 2


def test_resolver_errors_stay_retryable_dns_failures(pki, server):
    srv = server({})
    f = fetcher(pki, srv)

    def broken(host):
        raise socket.gaierror(8, "nodename nor servname provided")
    f.resolver = broken
    err, _ = timed(lambda: f(F.AGENDA_URL, gate=lambda: True))
    assert isinstance(err, FetchRefused) and err.reason == "dns_failed" and err.retryable


def test_one_deadline_covers_lookup_connect_and_a_stalled_response(pki, server):
    def stall(conn):
        time.sleep(3)
    srv = server({"/2027/agenda": stall})
    f = fetcher(pki, srv, timeout=1.0)
    f.resolver = lambda host: (time.sleep(0.7), [PUBLIC])[1]
    err, took = timed(lambda: f(F.AGENDA_URL, gate=lambda: True))
    assert isinstance(err, FetchRefused) and err.reason == "timeout" and err.retryable
    assert took < 1.45, took                       # before: 0.7 s lookup + a fresh 1.0 s socket timeout


def test_a_server_dripping_header_bytes_cannot_stretch_the_deadline(pki, server):
    def drip(conn):
        conn.sendall(b"HTTP/1.1 200 OK\r\nX-Pad: ")
        for _ in range(200):                       # 10 s of one byte per 50 ms, each well inside a socket timeout
            conn.sendall(b"a")
            time.sleep(0.05)
    srv = server({"/2027/agenda": drip})
    f = fetcher(pki, srv, timeout=0.6)
    err, took = timed(lambda: f(F.AGENDA_URL, gate=lambda: True))
    assert isinstance(err, FetchRefused) and err.reason == "timeout", err
    assert took < 1.5, took


def test_a_server_dripping_body_bytes_is_cut_at_the_deadline(pki, server):
    def drip(conn):
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 5000\r\n\r\n")
        for _ in range(200):
            conn.sendall(b"a")
            time.sleep(0.05)
    srv = server({"/2027/agenda": drip})
    err, took = timed(lambda: fetcher(pki, srv, timeout=0.6)(F.AGENDA_URL, gate=lambda: True))
    assert isinstance(err, FetchRefused) and err.reason == "timeout" and took < 1.5


def test_production_fetcher_uses_only_the_system_resolver_and_a_direct_socket():
    f = transport.production_fetch(["agenda.example.org"])
    assert f.resolver is None and f.dial is None and f.allowed_hosts == frozenset({"agenda.example.org"})
    assert f.tls_context.verify_mode == ssl.CERT_REQUIRED and f.tls_context.check_hostname


# ---------------------------------------------------------------- real loopback TLS through the scheduled worker

_WATCH: list[list] = []


def _audit(event, args):
    if _WATCH and event in ("socket.connect", "socket.getaddrinfo"):
        _WATCH[-1].append((event, args[1] if event == "socket.connect" else args[0]))


sys.addaudithook(_audit)


def test_worker_prepares_a_public_packet_over_real_loopback_tls_with_no_external_traffic(pki, server, tmp_path,
                                                                                          monkeypatch):
    monkeypatch.delitem(sys.modules, C.BRIDGE_MODULE, raising=False)
    srv = server({"/2027/agenda": ok(F.agenda_html().encode()),
                  "/2027/speakers.txt": ok(F.SPEAKERS_TEXT.encode(), "text/plain; charset=utf-8")})
    data = S.make_ws(tmp_path)
    S.enroll(data, catalogs=[F.catalog()], records=[S.record("2027", series="lfs", catalog_id="cat-lfs-2027")],
             disclose=True)
    built = []

    def factory(hosts):                                   # the production class; only test seams are injected
        f = PublicFetcher(frozenset(hosts), resolver=lambda host: [PUBLIC],
                          dial=lambda address, port, timeout: socket.create_connection(("127.0.0.1", srv.port),
                                                                                       timeout),
                          tls_context=ssl.create_default_context(cafile=str(pki / "ca.pem")))
        built.append(f)
        return f
    _WATCH.append([])
    try:
        out = worker.run(data, now=S.NOW, fetch_factory=factory)
    finally:
        seen = _WATCH.pop()
    assert out["status"] == "ran" and len(out["completed"]) == 1, out
    connects = [a for e, a in seen if e == "socket.connect"]
    lookups = [a for e, a in seen if e == "socket.getaddrinfo"]
    assert len(connects) == 2 and all(a[0] == "127.0.0.1" and a[1] == srv.port for a in connects), connects
    assert set(lookups) <= {"127.0.0.1"}                  # numeric loopback only: no name ever reached a resolver
    assert [r.url for f in built for r in f.requests] == [F.AGENDA_URL, F.PEOPLE_URL]
    wire = b"".join(srv.requests).decode()
    for canary in (S.TITLE_CANARY, S.GOAL_CANARY, "lfs:2027", "cat-lfs-2027"):
        assert canary not in wire
    doc = C.load(data)
    mid = out["completed"][0]
    texts = {a["name"]: engine.read_artifact(data, C.engine_settings(doc), a["artifact_id"], now=S.NOW)["text"]
             for a in engine.inspect(data, mid)["artifacts"] if a["state"] == "listed"}
    assert set(texts) == {"brief", "comparison", "intro1", "intro2"}
    assert "- **Summit agenda** — public url agenda.lfsummit.example/2027/agenda · retrieved " in texts["brief"]
    assert "- **Speaker list** — public url people.lfsummit.example/2027/speakers.txt · retrieved " in texts["brief"]
    assert "Hi Ada," in texts["intro1"] and "Hi Sam," in texts["intro2"]
    assert S.TITLE_CANARY not in json.dumps(out)
