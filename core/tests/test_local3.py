"""Beta 6 T3 local3: the opt-in ``openai-local`` client inside the existing router path.

Everything is synthetic and offline: the router gets an injected fake loopback transport, ``local_transport`` is
exercised with a fake ``http.client.HTTPConnection``, and every socket entry point raises. The llama.cpp default
(``client`` unset) is pinned against the pre-T3 request shape.
"""
from __future__ import annotations

import http.client
import json
import socket

import pytest

from router_helpers import FakeClock, FakeTransport, completion_doc, models_doc, slots_doc
from ruby import local_chat, local_transport, router

MODEL = "daily/test-model"
PORT = 18080
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
          "properties": {"items": {"type": "array", "maxItems": 3, "items": {"type": "string", "maxLength": 40}}}}
MSGS = [{"role": "system", "content": "Reply with JSON."}, {"role": "user", "content": "invented note"}]
GOOD = {"items": ["alpha", "beta"]}


@pytest.fixture(autouse=True)
def _no_sockets(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("real network used")
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def local_cfg(**over):
    base = {"client": "openai-local", "base_url": f"http://127.0.0.1:{PORT}", "model": MODEL, "poll_interval_s": 5}
    base.update(over)
    return base


def raw(doc) -> bytes:
    return json.dumps(doc).encode("utf-8")


def models_raw(*ids, status=None):
    data = [{"id": i, "object": "model", **({"status": {"value": status[n]}} if status else {})}
            for n, i in enumerate(ids)]
    return raw({"object": "list", "data": data})


def reply_raw(content=None, **msg_extra):
    content = json.dumps(GOOD) if content is None else content
    return raw({"object": "chat.completion", "model": MODEL,
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": content, **msg_extra}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 9}})


class FakeLocal:
    """Scripted raw-bytes loopback transport (the ``local_transport.request`` contract). ``script`` maps
    ``"GET /v1/models"`` / ``"POST /v1/chat/completions"`` to responses consumed in order (the last repeats); a
    response is ``(status, bytes)`` or an exception instance."""

    def __init__(self, script, clock=None):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls = []
        self.clock = clock

    def __call__(self, method, port, path, body, connect_timeout, total_timeout, **kw):
        assert not kw, "no extra arguments (headers / credentials) reach the transport"
        self.calls.append((method, port, path, body, connect_timeout, total_timeout))
        seq = self.script.get(f"{method} {path}")
        if not seq:
            return 404, b""
        resp = seq[0] if len(seq) == 1 else seq.pop(0)
        if isinstance(resp, BaseException):
            raise resp
        return resp


def client(script, clock=None, gpu_lease=lambda: False, **over):
    clock = clock or FakeClock()
    t = FakeLocal(script, clock)
    r = router.Router(local_cfg(**over), local_transport=t, clock=clock.monotonic, sleep=clock.sleep,
                      gpu_lease=gpu_lease)
    return r, t, clock


READY = {"GET /v1/models": [(200, models_raw(MODEL))], "POST /v1/chat/completions": [(200, reply_raw())]}


# ---------- default unchanged (legacy parity) ----------

def test_default_client_is_llama_cpp_and_parse_is_idempotent():
    cfg = router.parse_config({"model": MODEL})
    assert cfg["client"] == "llama.cpp"
    assert router.parse_config(cfg) == cfg
    local = router.parse_config(local_cfg())
    assert router.parse_config(local) == local and local["allow_load_when_idle"] is False


def test_legacy_request_shape_and_call_sequence_unchanged():
    clock = FakeClock()
    t = FakeTransport({"GET /models": [(200, models_doc([(MODEL, "loaded")]))],
                       "GET /slots": [(200, slots_doc([False]))],
                       "POST /v1/chat/completions": [(200, completion_doc(GOOD))]}, clock)
    r = router.Router({"base_url": "http://127.0.0.1:18080", "model": MODEL}, transport=t, clock=clock.monotonic,
                      sleep=clock.sleep)
    res = r.complete(MSGS, SCHEMA, "ruby_x", deadline_s=60)
    assert res.outcome == "ok" and res.data == GOOD and r.local is False
    assert [(m, u) for m, u, *_ in t.calls] == [("GET", "http://127.0.0.1:18080/models"),
                                               ("GET", f"http://127.0.0.1:18080/slots?model={MODEL.replace('/', '%2F')}"),
                                               ("POST", "http://127.0.0.1:18080/v1/chat/completions")]
    body = t.calls[-1][2]
    assert set(body) == {"model", "messages", "stream", "temperature", "top_p", "top_k", "max_tokens",
                         "response_format", "chat_template_kwargs"}
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA and body["top_k"] == 20
    assert r.sampler == {"temperature": 0.2, "top_p": 0.9, "top_k": 20, "max_tokens": 1024, "enable_thinking": False}
    assert r.wait_available(10).outcome == "ok"   # legacy: exactly wait_ready


def test_transport_kwargs_are_not_interchangeable():
    with pytest.raises(router.ConfigError):
        router.Router(local_cfg(), transport=FakeTransport({}))
    with pytest.raises(router.ConfigError):
        router.Router({"model": MODEL}, local_transport=FakeLocal({}))


def test_default_local_transport_is_the_loopback_module():
    r = router.Router(local_cfg())
    assert r.local_transport is local_transport.request and r.port == PORT
    with pytest.raises(ConnectionRefusedError):
        r.transport("GET", "http://127.0.0.1:1/models", None, 1, 1)


# ---------- strict config ----------

@pytest.mark.parametrize("url", [
    "http://localhost:18080", "http://127.0.0.2:18080", "http://[::1]:18080", "http://127.1:18080",
    "http://127.0.0.1", "https://127.0.0.1:18080", "http://127.0.0.1:18080/v1", "http://127.0.0.1:18080?x=1",
    "http://u:p@127.0.0.1:18080", "http://10.0.0.5:18080", "http://127.0.0.1:0", "http://127.0.0.1:99999",
    "http://example.com:18080",
])
def test_local_base_url_must_be_exact_numeric_loopback(url):
    with pytest.raises(router.ConfigError):
        router.parse_config(local_cfg(base_url=url, allowed_hosts=["10.0.0.5"] if "10.0" in url else []))


@pytest.mark.parametrize("over", [
    {"fallbacks": [{"label": "lan", "base_url": "http://127.0.0.1:18081", "model": "m2"}]},
    {"allowed_hosts": ["192.168.1.5"]},
    {"api_key_env": "HERMES_PROVIDER_LOCAL_API_KEY"},
    {"context_limit_tokens": 8192},
    {"top_k": 40}, {"top_k": 20.0}, {"enable_thinking": True}, {"slots_path": "/slots2"}, {"models_path": "/v1/models"},
    {"allow_load_when_idle": True}, {"allow_load_when_idle": 0},
    {"client": "openai"}, {"client": None}, {"client": ["openai-local"]},
    {"model": "bad model"}, {"model": "a/../b"}, {"model": "http://evil//x"},
    {"unknown_key": 1},
])
def test_local_config_is_strict(over):
    with pytest.raises(router.ConfigError):
        router.parse_config(local_cfg(**over))


def test_local_config_accepts_explicit_defaults_and_trailing_slash():
    cfg = router.parse_config(local_cfg(base_url=f"http://127.0.0.1:{PORT}/", top_k=20, enable_thinking=False,
                                        allow_load_when_idle=False, gpu_lease_path="/tmp/x.lease"))
    assert cfg["base_url"] == f"http://127.0.0.1:{PORT}"


# ---------- public client: happy path ----------

def test_complete_sends_one_bounded_plain_chat_to_loopback_only():
    r, t, _ = client(READY)
    res = r.complete(MSGS, SCHEMA, "ruby_x", deadline_s=60)
    assert res.outcome == "ok" and res.data == GOOD
    assert (res.tokens_in, res.tokens_out, res.model) == (50, 9, MODEL)
    assert [(m, p, path) for m, p, path, *_ in t.calls] == [("GET", PORT, "/v1/models"),
                                                           ("POST", PORT, "/v1/chat/completions")]
    body = json.loads(t.calls[1][3])
    assert body == {"model": MODEL, "messages": MSGS, "stream": False, "max_tokens": 1024, "temperature": 0.2,
                    "top_p": 0.9, "response_format": {"type": "json_schema", "json_schema": {
                        "name": "ruby_x", "strict": True, "schema": SCHEMA}}}
    for m, p, path, b, ct, tt in t.calls:
        assert ct == 5.0 and tt <= 300.0
    assert res.sampler == {"client": "openai-local", "temperature": 0.2, "top_p": 0.9, "max_tokens": 1024}
    assert "data" not in res.record()


def test_alias_and_llama_router_status_honoured_without_slots():
    script = {"GET /v1/models": [(200, models_raw("alias-x", "other", status=["loaded", "unloaded"]))],
              "POST /v1/chat/completions": [(200, reply_raw())]}
    r, t, _ = client(script, aliases=["alias-x"])
    assert r.complete(MSGS, SCHEMA, deadline_s=30).outcome == "ok"
    assert all("/slots" not in c[2] for c in t.calls)


def test_reasoning_and_think_block_are_dropped():
    r, _, _ = client({"GET /v1/models": [(200, models_raw(MODEL))],
                      "POST /v1/chat/completions": [(200, reply_raw("<think>plan</think>" + json.dumps(GOOD),
                                                                    reasoning_content="hidden"))]})
    res = r.complete(MSGS, SCHEMA, deadline_s=30)
    assert res.outcome == "ok" and res.data == GOOD


# ---------- malformed / redirect / misleading ----------

@pytest.mark.parametrize("resp, error", [
    ((200, reply_raw(tool_calls=[{"id": "1", "type": "function", "function": {"name": "x", "arguments": "{}"}}])),
     "local_chat: tool or non-text output"),
    ((200, reply_raw('<tool_call>{"name":"x"}</tool_call>')), "local_chat: tool markup in text"),
    ((200, reply_raw('{"items": ["alp').replace(b'"stop"', b'"length"')), "truncated"),   # #33: as llama.cpp says
    ((200, reply_raw().replace(b'"stop"', b'"tool_calls"')), "local_chat: incomplete or tool finish"),
    ((200, b'{"choices": [], "choices": []}'), "local_chat: duplicate key"),
    ((200, b"not json"), "local_chat: response not json"),
    ((200, b"data: {}\n\n"), "local_chat: response not json"),
    ((200, b"x" * (local_chat.MAX_RESPONSE_BYTES + 1)), "local_chat: response too large"),
    ((200, raw({"error": {"message": "boom"}})), "local_chat: server error"),
    ((200, reply_raw('{"items": [1]}')), "schema:1"),
    ((200, reply_raw("plain prose")), "unparseable"),
])
def test_malformed_replies_are_invalid_output_never_data(resp, error):
    r, t, _ = client({"GET /v1/models": [(200, models_raw(MODEL))], "POST /v1/chat/completions": [resp]})
    res = r.complete(MSGS, SCHEMA, deadline_s=30, transport_retries=1)
    assert (res.outcome, res.error, res.data) == ("invalid_output", error, None)
    assert sum(1 for c in t.calls if c[0] == "POST") == 1   # answered: never re-sent, nowhere else


def test_a_whole_answer_that_ends_at_the_length_limit_is_read_as_on_llama_cpp():
    """#33 round 2 (L1): the reply is parsed before it is called cut off; only a partial answer is ``truncated``."""
    r, _, _ = client({"GET /v1/models": [(200, models_raw(MODEL))],
                      "POST /v1/chat/completions": [(200, reply_raw().replace(b'"stop"', b'"length"'))]})
    res = r.complete(MSGS, SCHEMA, deadline_s=30)
    assert (res.outcome, res.error, res.data) == ("ok", None, GOOD)


@pytest.mark.parametrize("code", [301, 302, 307, 308])
def test_redirect_on_post_is_not_followed(code):
    r, t, _ = client({"GET /v1/models": [(200, models_raw(MODEL))],
                      "POST /v1/chat/completions": [(code, b"")]})
    res = r.complete(MSGS, SCHEMA, deadline_s=30, transport_retries=1)
    assert (res.outcome, res.error) == ("http_error", f"http_{code}")
    assert [c[0] for c in t.calls] == ["GET", "POST"] and {c[1] for c in t.calls} == {PORT}


def test_redirect_or_garbage_on_models_is_offline_and_nothing_is_sent():
    for resp, err in (((302, b""), "models_http_302"), ((200, b"[]"), "models_invalid"),
                      ((200, b'{"data": [], "data": []}'), "models_invalid")):
        r, t, _ = client({"GET /v1/models": [resp]})
        res = r.complete(MSGS, SCHEMA, deadline_s=30, offline_grace_s=0)
        assert (res.outcome, res.error) == ("offline", err)
        assert all(c[0] == "GET" for c in t.calls)


def test_transport_contract_violation_fails_closed():
    r, t, _ = client({"GET /v1/models": [(200, models_raw(MODEL))],
                      "POST /v1/chat/completions": [(200, {"choices": []})]})   # a legacy-shaped dict, not bytes
    res = r.complete(MSGS, SCHEMA, deadline_s=30, transport_retries=1)
    assert res.outcome == "offline" and res.data is None
    assert sum(1 for c in t.calls if c[0] == "POST") == 1


def test_unacceptable_messages_are_refused_before_sending():
    r, t, _ = client(READY)
    res = r.complete([{"role": "tool", "content": "x"}], SCHEMA, deadline_s=30)
    assert (res.outcome, res.error) == ("error", "request_invalid")
    assert all(c[0] == "GET" for c in t.calls)


def test_errors_are_content_free():
    secret = "SYNTHETIC-SECRET-MARKER"
    r, _, _ = client({"GET /v1/models": [(200, models_raw(MODEL))],
                      "POST /v1/chat/completions": [(200, reply_raw(f"<tool_call>{secret}"))]})
    res = r.complete([{"role": "user", "content": secret}], SCHEMA, deadline_s=30)
    assert res.outcome == "invalid_output" and secret not in json.dumps(res.record())


# ---------- no remote fallback / failures stay local ----------

def test_offline_timeout_and_5xx_are_final_with_no_other_endpoint():
    for resp, outcome in ((ConnectionRefusedError("x"), "offline"), (socket.timeout("t"), "timeout"),
                          ((503, b""), "http_error")):
        r, t, _ = client({"GET /v1/models": [(200, models_raw(MODEL))], "POST /v1/chat/completions": [resp]})
        res = r.complete(MSGS, SCHEMA, deadline_s=30)
        assert res.outcome == outcome and res.endpoint is None and res.attempts == []
        assert {c[1] for c in t.calls} == {PORT} and r.chain == []


def test_transport_retry_once_before_response_only():
    r, t, _ = client({"GET /v1/models": [(200, models_raw(MODEL))],
                      "POST /v1/chat/completions": [ConnectionResetError("reset"), (200, reply_raw())]})
    res = r.complete(MSGS, SCHEMA, deadline_s=60, transport_retries=1)
    assert res.outcome == "ok" and res.transport_retries == 1
    answered = ConnectionResetError("after")
    answered.ruby_phase = router.RESPONSE_PHASE
    r, t, _ = client({"GET /v1/models": [(200, models_raw(MODEL))], "POST /v1/chat/completions": [answered]})
    res = r.complete(MSGS, SCHEMA, deadline_s=60, transport_retries=1)
    assert res.outcome == "offline" and sum(1 for c in t.calls if c[0] == "POST") == 1


def test_model_missing_and_not_loaded_never_send():
    r, t, _ = client({"GET /v1/models": [(200, models_raw("other"))]})
    assert r.complete(MSGS, SCHEMA, deadline_s=30).outcome == "model_missing"
    r, t, c = client({"GET /v1/models": [(200, models_raw(MODEL, status=["unloaded"]))]})
    res = r.complete(MSGS, SCHEMA, deadline_s=12)
    assert (res.outcome, res.wait_reason) == ("busy_timeout", "idle")   # never loads a model
    r, t2, _ = client({"GET /v1/models": [(200, models_raw(MODEL, "big", status=["unloaded", "loaded"]))]})
    assert r.complete(MSGS, SCHEMA, deadline_s=12).wait_reason == "other_model"
    assert all(x[0] == "GET" for x in t.calls + t2.calls)


def test_gpu_lease_is_waited_on():
    r, t, _ = client(READY, gpu_lease=lambda: True)
    res = r.complete(MSGS, SCHEMA, deadline_s=12)
    assert (res.outcome, res.wait_reason) == ("busy_timeout", "gpu_lease")
    assert all(c[0] == "GET" for c in t.calls)


# ---------- fail closed on idle-dependent gates ----------

def test_wait_ready_fails_closed_without_waiting_but_wait_available_succeeds():
    r, t, clock = client(READY)
    res = r.wait_ready(600, offline_grace_s=0)
    assert (res.outcome, res.error, res.wait_reason) == ("busy_timeout", "idle_unprovable", "idle_unprovable")
    assert clock.sleeps == [] and len(t.calls) == 1
    assert r.wait_ready(0).outcome == "busy_timeout"   # also with a zero deadline
    assert r.wait_available(600).outcome == "ok"
    assert r.status() == {"state": "available"}


# ---------- RUBY_NO_NETWORK ----------

def test_no_network_refusal_before_any_socket(monkeypatch):
    monkeypatch.setenv("RUBY_NO_NETWORK", "1")

    class Boom:
        def __init__(self, *a, **k):
            raise AssertionError("connection object created")
    monkeypatch.setattr(http.client, "HTTPConnection", Boom)
    with pytest.raises(local_transport.NetworkRefused):
        local_transport.request("GET", PORT, "/v1/models", None, 1, 2)
    clock = FakeClock()
    r = router.Router(local_cfg(), clock=clock.monotonic, sleep=clock.sleep)   # the real loopback transport
    assert r.status() == {"state": "offline", "error": "no_network"}
    res = r.complete(MSGS, SCHEMA, deadline_s=5, offline_grace_s=0)
    assert (res.outcome, res.error) == ("offline", "no_network") and res.data is None


# ---------- local_transport with a fake connection ----------

class FakeResp:
    def __init__(self, status=200, body=b"{}", headers=None, chunks=None):
        self.status = status
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}
        self._chunks = list(chunks) if chunks is not None else [body]

    def getheader(self, name, default=None):
        return self._headers.get(name.lower(), default)

    def read(self, n):
        return self._chunks.pop(0)[:n] if self._chunks else b""


class FakeConn:
    made = []
    resp = None

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.sock = type("S", (), {"settimeout": lambda s, t: None})()
        self.sent = None
        self.tunnel = False
        FakeConn.made.append(self)

    def set_tunnel(self, *a, **k):
        self.tunnel = True

    def connect(self):
        pass

    def request(self, method, path, body=None, headers=None):
        self.sent = (method, path, body, dict(headers or {}))

    def getresponse(self):
        return FakeConn.resp

    def close(self):
        pass


@pytest.fixture
def fake_conn(monkeypatch):
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy"):
        monkeypatch.setenv(k, "http://203.0.113.9:3128")
    FakeConn.made = []
    monkeypatch.setattr(http.client, "HTTPConnection", FakeConn)
    return FakeConn


def test_transport_connects_only_to_fixed_loopback_and_ignores_proxies(fake_conn):
    fake_conn.resp = FakeResp(200, b'{"ok": 1}')
    assert local_transport.request("POST", PORT, "/v1/chat/completions", b"{}", 2, 10) == (200, b'{"ok": 1}')
    c = fake_conn.made[0]
    assert (c.host, c.port, c.timeout, c.tunnel) == ("127.0.0.1", PORT, 2, False)
    method, path, body, headers = c.sent
    assert (method, path, body) == ("POST", "/v1/chat/completions", b"{}")
    assert headers["Host"] == f"127.0.0.1:{PORT}" and headers["Accept-Encoding"] == "identity"
    assert not {"authorization", "cookie", "proxy-authorization"} & {h.lower() for h in headers}


def test_transport_returns_redirect_without_following(fake_conn):
    fake_conn.resp = FakeResp(302, b"", headers={"Location": "http://203.0.113.7/v1/chat/completions"})
    assert local_transport.request("GET", PORT, "/v1/models", None, 1, 5) == (302, b"")
    assert len(fake_conn.made) == 1


@pytest.mark.parametrize("resp", [
    FakeResp(200, headers={"Content-Length": str(local_transport.MAX_RESPONSE_BYTES + 1)}),
    FakeResp(200, chunks=[b"x" * 16_384] * 17),
    FakeResp(200, b"\x1f\x8b", headers={"Content-Encoding": "gzip"}),
])
def test_transport_bounds_and_refuses_after_response(fake_conn, resp):
    fake_conn.resp = resp
    with pytest.raises(local_transport.ResponseRefused) as e:
        local_transport.request("GET", PORT, "/v1/models", None, 1, 5)
    assert getattr(e.value, "ruby_phase", None) == "response"


def test_transport_total_deadline_covers_slow_body(fake_conn):
    t = [0.0]

    def clock():
        t[0] += 2.0
        return t[0]
    fake_conn.resp = FakeResp(200, chunks=[b"a", b"b", b"c", b"d"])
    with pytest.raises(TimeoutError) as e:
        local_transport.request("GET", PORT, "/v1/models", None, 1, 5, clock=clock)
    assert getattr(e.value, "ruby_phase", None) == "response"
    assert fake_conn.resp._chunks == [b"b", b"c", b"d"]   # stopped reading at the deadline, not after the body


@pytest.mark.parametrize("args", [
    ("GET", PORT, "/v1/chat/completions", None), ("POST", PORT, "/v1/models", b"{}"), ("PUT", PORT, "/v1/models", None),
    ("GET", 0, "/v1/models", None), ("GET", True, "/v1/models", None), ("GET", "18080", "/v1/models", None),
    ("GET", PORT, "/v1/models", b"x"), ("POST", PORT, "/v1/chat/completions", "str"),
    ("POST", PORT, "/v1/chat/completions", b"x" * (local_transport.MAX_REQUEST_BYTES + 1)),
    ("GET", PORT, "//203.0.113.7/v1/models", None),
])
def test_transport_rejects_anything_outside_the_contract(fake_conn, args):
    with pytest.raises(ValueError):
        local_transport.request(*args, 1, 5)
    assert fake_conn.made == []


def test_local_chat_default_body_unchanged_and_sampler_bounded():
    _, body = local_chat.build_request(port=PORT, model="m", messages=[{"role": "user", "content": "x"}])
    assert json.loads(body) == {"model": "m", "messages": [{"role": "user", "content": "x"}], "stream": False,
                                "max_tokens": 1024}
    for kw in ({"max_tokens": 0}, {"max_tokens": 4097}, {"max_tokens": True}, {"temperature": 2.5},
               {"temperature": float("nan")}, {"top_p": 0}, {"top_p": True}):
        with pytest.raises(ValueError):
            local_chat.build_request(port=PORT, model="m", messages=[{"role": "user", "content": "x"}], **kw)
