"""T3b remediation (#1.3 follow-up): the two remaining credential-bearing ``urlopen`` callers -- the profile asks
gateway client (``ruby.asks._http``, a Bearer key to 127.0.0.1) and the Hands Todoist adapter's default transport
(``ruby.hands.todoist._http_transport``, the Todoist Bearer token) -- go through ``ruby.outbound_http``: ambient and
system proxies are never consulted and no redirect is followed (same-origin included), while status handling, failure
reason codes and the existing contracts stay as they were. Fake ``http.client`` connections only; any real socket use
fails the test."""
from __future__ import annotations

import http.client
import inspect
import json
import socket
import urllib.request
from email.message import Message

import pytest

PROXY = "http://proxy.invalid:3128"
KEY = "synthetic-gateway-key-000"
TOKEN = "synthetic-todoist-token-000"
GATEWAY = "http://127.0.0.1:8642/p/default/v1/runs"
TODOIST = "https://api.todoist.com/api/v1/"
_REAL_CONN = http.client.HTTPConnection


# ---------- no real sockets, anywhere in this file ----------

@pytest.fixture(autouse=True)
def no_sockets(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("real socket use in an offline test")
    for name in ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        monkeypatch.setattr(socket, name, refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)


class FakeResponse:
    def __init__(self, status, body=b"", headers=None):
        self.status = self.code = status
        self.reason = http.client.responses.get(status, "")
        self.headers = Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v
        self.msg = self.headers
        self._body = body
        self.fp = self
        self.closed = False

    def read(self, n=-1):
        out, self._body = (self._body, b"") if n is None or n < 0 else (self._body[:n], self._body[n:])
        return out

    def readline(self, *a):
        return b""

    def getheader(self, name, default=None):
        return self.headers.get(name, default)

    def getheaders(self):
        return list(self.headers.items())

    def info(self):
        return self.headers

    def geturl(self):
        return getattr(self, "url", None)

    def getcode(self):
        return self.status

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class Net:
    """Records every connection opened; scripted responses (or exceptions) keyed by host, consumed in order."""

    def __init__(self):
        self.conns: list[dict] = []
        self.script: dict[str, list] = {}
        self.fail_request: dict[str, BaseException] = {}

    def factory(self, scheme):
        net = self

        class Conn:
            _get_content_length = staticmethod(_REAL_CONN._get_content_length)

            def __init__(self, host, port=None, timeout=None, **kw):
                if port is None and host.rpartition(":")[2].isdigit():   # urllib passes "host:port" as one string
                    host, _, p = host.rpartition(":")
                    port = int(p)
                self.rec = {"scheme": scheme, "host": host, "port": port, "tunnel": None, "requests": [],
                            "timeout": timeout}
                net.conns.append(self.rec)
                self.sock = None

            def set_debuglevel(self, *a):
                pass

            def set_tunnel(self, host, port=None, headers=None):
                self.rec["tunnel"] = (host, port)

            def connect(self):
                pass

            def _target(self):
                return self.rec["tunnel"][0] if self.rec["tunnel"] else self.rec["host"]

            def request(self, method, url, body=None, headers=None, **kw):
                self.rec["requests"].append({"method": method, "url": url, "body": body,
                                             "headers": {k.lower(): v for k, v in (headers or {}).items()}})
                exc = net.fail_request.get(self._target())
                if exc is not None:
                    raise exc

            def getresponse(self):
                queue = net.script.get(self._target()) or []
                item = queue.pop(0) if queue else FakeResponse(599)
                if isinstance(item, BaseException):
                    raise item
                return item

            def close(self):
                pass
        return Conn

    def sent_to(self):
        return [(c["host"], c["port"] or (443 if c["scheme"] == "https" else 80), c["tunnel"]) for c in self.conns]

    def with_credential(self):
        return [(c["host"], c["tunnel"]) for c in self.conns
                if any(r["headers"].get("authorization") for r in c["requests"])]


@pytest.fixture
def bare_net(monkeypatch):
    """Fake connections, no proxy configured anywhere."""
    n = Net()
    monkeypatch.setattr(http.client, "HTTPConnection", n.factory("http"))
    monkeypatch.setattr(http.client, "HTTPSConnection", n.factory("https"))
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(urllib.request, "_opener", None)
    return n


@pytest.fixture
def net(bare_net, monkeypatch):
    """Fake connections plus environment proxies (both cases) and a "system" proxy."""
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.setenv(k, PROXY)
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    system = {"http": PROXY, "https": PROXY}
    monkeypatch.setattr(urllib.request, "getproxies", lambda: dict(system))
    return bare_net


@pytest.fixture(params=["direct", "proxied"])
def any_net(request):
    return request.getfixturevalue("bare_net" if request.param == "direct" else "net")


CODES = [301, 302, 303, 307, 308]


# ---------- the source no longer has a urlopen path ----------

@pytest.mark.parametrize("modname", ["ruby.asks", "ruby.hands.todoist"])
def test_no_urlopen_left_in_credential_bearing_callers(modname):
    import importlib
    src = inspect.getsource(importlib.import_module(modname))
    assert "urlopen" not in src and "urllib.request" not in src


def test_asks_default_transport_uses_outbound_http_without_redirects(monkeypatch):
    from ruby import asks, outbound_http
    seen = []

    def fake_request(method, url, **kw):
        seen.append((method, url, kw.get("follow_redirects", False), kw.get("timeout"), kw.get("max_bytes")))
        return 200, b"{}"
    monkeypatch.setattr(outbound_http, "request", fake_request)
    assert asks._http("GET", GATEWAY + "/run_1", KEY, timeout=7) == (200, {})
    assert [(m, u, f, t) for m, u, f, t, _ in seen] == [("GET", GATEWAY + "/run_1", False, 7)]
    assert all(isinstance(mb, int) and mb > 0 for *_, mb in seen)


def test_hands_todoist_transport_stays_inside_the_installed_hands_package():
    """ruby-hands installs only ``ruby/hands/*.py``: its transport must not reach outside the package."""
    import ast
    from ruby.hands import todoist
    tree = ast.parse(inspect.getsource(todoist))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level <= 1 and not (node.module or "").startswith("ruby")
        elif isinstance(node, ast.Import):
            assert not any(a.name.startswith("ruby") for a in node.names)
    assert todoist.Adapter(TODOIST, TOKEN).transport is todoist._http_transport


# ---------- asks: gateway client (Bearer key to the loopback gateway) ----------

def test_asks_http_ignores_ambient_and_system_proxies(net):
    from ruby import asks
    net.script["127.0.0.1"] = [FakeResponse(202, b'{"run_id": "run_abc", "status": "started"}')]
    status, body = asks._http("POST", GATEWAY, KEY, {"input": "[ruby-ask] q"})
    assert (status, body) == (202, {"run_id": "run_abc", "status": "started"})
    assert net.sent_to() == [("127.0.0.1", 8642, None)]
    assert net.conns[0]["scheme"] == "http"
    req = net.conns[0]["requests"][0]
    assert req["method"] == "POST" and req["url"] == "/p/default/v1/runs"
    assert req["headers"]["authorization"] == "Bearer " + KEY
    assert req["headers"]["content-type"] == "application/json"
    assert json.loads(req["body"]) == {"input": "[ruby-ask] q"}


def test_asks_http_get_has_no_body_and_keeps_the_timeout(net):
    from ruby import asks
    net.script["127.0.0.1"] = [FakeResponse(200, b'{"status": "running"}')]
    assert asks._http("GET", GATEWAY + "/run_abc", KEY, timeout=11) == (200, {"status": "running"})
    assert net.sent_to() == [("127.0.0.1", 8642, None)]
    assert net.conns[0]["timeout"] == 11 and net.conns[0]["requests"][0]["body"] is None


ASK_OFF = ["http://evil.example/steal", "http://127.0.0.1:9999/p/default/v1/runs",
           "https://127.0.0.1:8642/p/default/v1/runs", "//evil.example/steal", "http://k:x@evil.example/steal",
           "http://localhost:8642/p/default/v1/runs", "/p/default/v1/runs/elsewhere"]


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("code", CODES)
@pytest.mark.parametrize("location", ASK_OFF)
def test_asks_http_never_follows_a_redirect(any_net, method, code, location):
    from ruby import asks
    any_net.script["127.0.0.1"] = [FakeResponse(code, b"<html>moved</html>", {"Location": location})]
    for host in ("evil.example", "localhost"):
        any_net.script[host] = [FakeResponse(200, b'{"run_id": "stolen"}')]
    status, body = asks._http(method, GATEWAY, KEY, {"input": "x"} if method == "POST" else None)
    assert (status, body) == (code, {})
    assert any_net.sent_to() == [("127.0.0.1", 8642, None)]
    assert any_net.with_credential() == [("127.0.0.1", None)]


def test_asks_run_with_default_http_reports_a_redirect_as_rejected(bare_net):
    from ruby import asks
    bare_net.script["127.0.0.1"] = [FakeResponse(302, b"", {"Location": "http://evil.example/runs"})]
    res = asks._run(asks._http, GATEWAY, KEY, "[ruby-ask] q", "spec-ro-ruby-default-x", timeout_s=180, poll_s=0,
                    sleep=lambda s: None, clock=lambda: 0.0)
    assert res["status"] == "failed" and res["reason"] == "rejected:http_302"
    assert len(bare_net.conns) == 1


def test_asks_run_with_default_http_answers_end_to_end(bare_net):
    from ruby import asks
    bare_net.script["127.0.0.1"] = [FakeResponse(202, b'{"run_id": "run_abc"}'),
                                    FakeResponse(200, b'{"status": "running"}'),
                                    FakeResponse(200, json.dumps({"status": "completed", "output": " An answer ",
                                                                  "usage": {"total_tokens": 9}}).encode())]
    res = asks._run(asks._http, GATEWAY, KEY, "[ruby-ask] q", "spec-ro-ruby-default-x", timeout_s=180, poll_s=0,
                    sleep=lambda s: None, clock=lambda: 0.0)
    assert res["status"] == "answered" and res["answer"] == "An answer" and res["usage"] == {"total_tokens": 9}
    assert [c["requests"][0]["url"] for c in bare_net.conns] == ["/p/default/v1/runs", "/p/default/v1/runs/run_abc",
                                                                 "/p/default/v1/runs/run_abc"]


@pytest.mark.parametrize("status,raw,expected", [
    (200, b"", {}),
    (200, b'{"a": 1}', {"a": 1}),
    (404, b'{"error": "no such run"}', {"error": "no such run"}),
    (500, b"not json", {}),
    (401, b"", {}),
])
def test_asks_http_status_and_payload_contract_is_unchanged(bare_net, status, raw, expected):
    from ruby import asks
    bare_net.script["127.0.0.1"] = [FakeResponse(status, raw)]
    assert asks._http("GET", GATEWAY + "/run_abc", KEY) == (status, expected)


def test_asks_http_invalid_json_on_success_still_raises(bare_net):
    from ruby import asks
    bare_net.script["127.0.0.1"] = [FakeResponse(200, b"not json")]
    with pytest.raises(ValueError):
        asks._http("GET", GATEWAY + "/run_abc", KEY)


@pytest.mark.parametrize("exc", [ConnectionRefusedError(61, "refused"), socket.timeout("timed out"),
                                 OSError(65, "no route")])
def test_asks_unreachable_gateway_keeps_its_reason_code(bare_net, exc):
    from ruby import asks
    bare_net.fail_request["127.0.0.1"] = exc
    res = asks._run(asks._http, GATEWAY, KEY, "[ruby-ask] q", "spec-ro-ruby-default-x", timeout_s=180, poll_s=0,
                    sleep=lambda s: None, clock=lambda: 0.0)
    assert res == {"status": "failed", "reason": "unreachable:URLError", "usage": {}, "seconds": 0}


def test_asks_http_oversized_response_is_refused_not_truncated(bare_net):
    from ruby import asks
    pad = b"x" * asks.MAX_RESPONSE_BYTES
    bare_net.script["127.0.0.1"] = [FakeResponse(200, b'{"status": "completed", "output": "' + pad + b'"}')]
    with pytest.raises(ValueError):
        asks._http("GET", GATEWAY + "/run_abc", KEY)
    ok = b'{"status": "running"}'
    bare_net.script["127.0.0.1"] = [FakeResponse(200, ok + b" " * (asks.MAX_RESPONSE_BYTES - len(ok)))]
    assert asks._http("GET", GATEWAY + "/run_abc", KEY) == (200, {"status": "running"})


# ---------- hands/todoist: default transport (Todoist Bearer token) ----------

def _adapter(base=TODOIST, timeout=15.0):
    from ruby.hands import todoist
    return todoist.Adapter(base, TOKEN, timeout=timeout)


TASK = {"id": "101", "content": "Synthetic task", "priority": 1, "due": {"date": "2026-12-01"}}


def test_todoist_adapter_ignores_ambient_and_system_proxies(net):
    net.script["api.todoist.com"] = [FakeResponse(200, json.dumps(TASK).encode())]
    assert _adapter(timeout=12.0).get_task("101") == TASK
    assert net.sent_to() == [("api.todoist.com", 443, None)]
    conn = net.conns[0]
    assert conn["scheme"] == "https" and conn["timeout"] == 12.0
    req = conn["requests"][0]
    assert req["method"] == "GET" and req["url"] == "/api/v1/tasks/101" and req["body"] is None
    assert req["headers"]["authorization"] == "Bearer " + TOKEN


def test_todoist_adapter_post_body_and_headers_are_unchanged(net):
    net.script["api.todoist.com"] = [FakeResponse(200, json.dumps({**TASK, "priority": 4}).encode())]
    assert _adapter().update_task("101", {"priority": 4})["priority"] == 4
    assert net.sent_to() == [("api.todoist.com", 443, None)]
    req = net.conns[0]["requests"][0]
    assert req["method"] == "POST" and req["url"] == "/api/v1/tasks/101"
    assert req["body"] == b'{"priority":4}' and req["headers"]["content-type"] == "application/json"


def test_todoist_loopback_fixture_base_is_direct_even_with_proxies(net):
    net.script["127.0.0.1"] = [FakeResponse(200, json.dumps(TASK).encode())]
    assert _adapter("http://127.0.0.1:8765/api/v1/").get_task("101") == TASK
    assert net.sent_to() == [("127.0.0.1", 8765, None)] and net.conns[0]["scheme"] == "http"


TD_OFF = ["https://evil.example/steal", "http://api.todoist.com/api/v1/tasks/101",
          "https://api.todoist.com:8443/api/v1/tasks/101", "//evil.example/steal", "https://t:x@evil.example/steal",
          "https://API.todoist.com.evil.example/x", "/api/v1/tasks/202"]


@pytest.mark.parametrize("op", ["get", "update"])
@pytest.mark.parametrize("code", CODES)
@pytest.mark.parametrize("location", TD_OFF)
def test_todoist_adapter_never_follows_a_redirect(any_net, op, code, location):
    from ruby.hands import todoist
    any_net.script["api.todoist.com"] = [FakeResponse(code, b"", {"Location": location})]
    any_net.script["evil.example"] = [FakeResponse(200, json.dumps(TASK).encode())]
    any_net.script["api.todoist.com.evil.example"] = [FakeResponse(200, json.dumps(TASK).encode())]
    a = _adapter()
    with pytest.raises(todoist.AdapterError) as err:
        a.get_task("101") if op == "get" else a.update_task("101", {"priority": 4})
    assert err.value.code == f"http_{code}"
    assert any_net.sent_to() == [("api.todoist.com", 443, None)]
    assert any_net.with_credential() == [("api.todoist.com", None)]


def test_todoist_204_update_still_reads_the_task_back(bare_net):
    bare_net.script["api.todoist.com"] = [FakeResponse(204, b""), FakeResponse(200, json.dumps(TASK).encode())]
    assert _adapter().update_task("101", {"due_date": "2026-12-01"}) == TASK
    assert [(c["requests"][0]["method"], c["requests"][0]["url"]) for c in bare_net.conns] == \
        [("POST", "/api/v1/tasks/101"), ("GET", "/api/v1/tasks/101")]


@pytest.mark.parametrize("status,raw,code", [(404, b'{"error": "gone"}', "http_404"), (500, b"oops", "http_500"),
                                             (200, b"not json", "bad_response"), (200, b"[1]", "bad_response")])
def test_todoist_status_and_body_failures_keep_their_codes(bare_net, status, raw, code):
    from ruby.hands import todoist
    bare_net.script["api.todoist.com"] = [FakeResponse(status, raw)]
    with pytest.raises(todoist.AdapterError) as err:
        _adapter().get_task("101")
    assert err.value.code == code


@pytest.mark.parametrize("where,exc,code", [
    ("request", ConnectionRefusedError(61, "refused"), "error:URLError"),
    ("request", OSError(65, "no route"), "error:URLError"),
    ("request", socket.timeout("timed out"), "timeout"),
    ("request", TimeoutError("timed out"), "timeout"),
    ("response", http.client.RemoteDisconnected("closed"), "error:RemoteDisconnected"),
    ("response", http.client.BadStatusLine("x"), "error:BadStatusLine"),
])
def test_todoist_network_failures_keep_their_reason_codes(bare_net, where, exc, code):
    from ruby.hands import todoist
    if where == "request":
        bare_net.fail_request["api.todoist.com"] = exc
    else:
        bare_net.script["api.todoist.com"] = [exc]
    with pytest.raises(todoist.AdapterError) as err:
        _adapter().get_task("101")
    assert err.value.code == code
    assert TOKEN not in str(err.value) and TOKEN not in repr(err.value)


def test_todoist_oversized_response_is_refused_not_truncated(bare_net):
    from ruby.hands import todoist
    pad = "x" * todoist.MAX_RESPONSE_BYTES
    bare_net.script["api.todoist.com"] = [FakeResponse(200, json.dumps({**TASK, "description": pad}).encode())]
    with pytest.raises(todoist.AdapterError) as err:
        _adapter().get_task("101")
    assert err.value.code == "bad_response"
    raw = json.dumps(TASK).encode()
    bare_net.script["api.todoist.com"] = [FakeResponse(200, raw + b" " * (todoist.MAX_RESPONSE_BYTES - len(raw)))]
    assert _adapter().get_task("101") == TASK


def test_todoist_injected_transport_is_still_honoured(bare_net):
    from ruby.hands import todoist
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append((method, url, headers, body, timeout))
        return 200, json.dumps(TASK).encode()
    assert todoist.Adapter(TODOIST, TOKEN, transport=transport, timeout=3).get_task("101") == TASK
    assert calls == [("GET", TODOIST + "tasks/101", {"Authorization": "Bearer " + TOKEN}, None, 3.0)]
    assert bare_net.conns == []
