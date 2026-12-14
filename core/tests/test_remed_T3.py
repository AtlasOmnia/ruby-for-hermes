"""T3 remediation (#1.3, #1.5): the imsg service stop refuses every channel -- the Telegram-only path and the
Telegram fallback included -- before any send, and outbound HTTP never honours ambient/system proxies nor follows a
redirect to another origin with credentials. Fake transports and fake ``http.client`` connections only; any real
socket use fails the test."""
from __future__ import annotations

import http.client
import json
import socket
import urllib.request
from datetime import datetime, timedelta
from email.message import Message
from types import SimpleNamespace

import pytest

from imsg_helpers import NOT_STARTED, FakeImsg, write_binding
from send_helpers import CHAT, TOKEN, Boom, FakeTelegram, write_env

T0 = datetime.fromisoformat("2026-11-27T09:00:00-05:00")
PROXY = "http://proxy.invalid:3128"
BEARER = "Bearer synthetic-todoist-credential-000"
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


@pytest.fixture
def world(tmp_path, monkeypatch):
    from ruby import paths, store
    home = tmp_path / "profiles" / "ruby"
    data = home / "workspace"
    data.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(data))
    for k in ("RUBY_MODE", "RUBY_NOW", "RUBY_GPU_LEASE", "RUBY_PACKAGE_DIR", "HERMES_HOME"):
        monkeypatch.delenv(k, raising=False)
    paths.set_mode(data, "pilot", by="t", now=T0 - timedelta(days=1))
    write_env(home)
    store.open_store(data).close()
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    return SimpleNamespace(home=home, data=data, fake=fake, tmp=tmp_path)


def _stop(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"refused_service {T0.isoformat()}\n")
    return path


def _tg_creds():
    from ruby import sender
    return sender.Credentials(token=TOKEN, chat_id=CHAT)


def _offer(conn, text="A task offer"):
    from ruby import store
    return store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="todoist:101",
                              text=text, now=T0, band="weekday", expires_at=T0 + timedelta(hours=8))


def _deliver(conn, w, oid, transport):
    from ruby import sender
    from ruby.validate import Verdict
    return sender.deliver_offer(conn, oid, data=w.data, now=T0, transport=transport,
                                revalidate=lambda x: Verdict(True), work_taint=False)


# ---------- #1.5 service stop on every channel ----------

@pytest.mark.parametrize("pass_data", [True, False])
def test_service_stop_refuses_telegram_only_send_before_transport(world, pass_data):
    from ruby import sender
    _stop(world.data / "imsg" / "SERVICE_STOP")
    tg = Boom()
    res = sender.send_text(_tg_creds(), "[H1] hello", tg, now=T0, data=world.data if pass_data else None,
                           ref="delivery:1")
    assert tg.calls == []
    assert res.confirmed is False and res.reason == "service_stop" and res.state == "refused"
    log = [json.loads(x) for x in (world.data / "imsg" / "SERVICE_STOP.refused.jsonl").read_text().splitlines()]
    assert [(r["reason"], r["ref"]) for r in log] == [("service_stop", "delivery:1")]
    assert "hello" not in json.dumps(log) and TOKEN not in json.dumps(log)


def test_service_stop_refuses_deliver_offer_on_telegram_profile(world):
    from ruby import store
    _stop(world.data / "imsg" / "SERVICE_STOP")
    conn = store.open_store(world.data)
    tg = Boom()
    assert _deliver(conn, world, _offer(conn), tg) != "confirmed"
    assert tg.calls == []


def test_service_stop_of_disabled_binding_with_custom_ledger_still_refuses_telegram(world):
    from ruby import sender
    ledger = world.tmp / "elsewhere" / "ledger.sqlite"
    write_binding(world.home, world.fake, enabled=False, ledger=str(ledger))
    _stop(ledger.parent / "SERVICE_STOP")
    creds = sender.load_credentials(world.home)
    assert creds.channel == "telegram"
    tg = Boom()
    res = sender.send_text(creds, "[H1] hello", tg, now=T0, data=world.data)
    assert tg.calls == [] and res.confirmed is False and res.reason == "service_stop"


def test_service_stop_refuses_imessage_and_its_telegram_fallback(world):
    from ruby import sender
    write_binding(world.home, world.fake, fallback="telegram")
    world.fake.set({"send": {"error": NOT_STARTED}})
    _stop(world.data / "imsg" / "SERVICE_STOP")
    tg = Boom()
    res = sender.send_text(sender.load_credentials(world.home), "[H1] hello", tg, now=T0, data=world.data)
    assert res.confirmed is False and res.reason == "service_stop"
    assert tg.calls == [] and world.fake.calls("send") == []


def test_stop_tripped_during_imessage_attempt_blocks_the_telegram_fallback(world, monkeypatch):
    from ruby import sender
    from ruby.imsgcore import ledger, outbound
    write_binding(world.home, world.fake, fallback="telegram")

    def attempt(cfg, conn, iid, body, now, correlation, rpc_factory):
        outbound.trip_service_stop(cfg, now)                  # e.g. the inbound watcher saw an SMS row meanwhile
        ledger.transition(conn, iid, "not_sent", now, reason="not_started:-32603")
        return outbound.Outcome("not_sent", reason="not_started:-32603")
    monkeypatch.setattr(outbound, "_attempt", attempt)
    tg = Boom()
    res = sender.send_text(sender.load_credentials(world.home), "[H1] hello", tg, now=T0, data=world.data)
    assert tg.calls == [] and res.confirmed is False


def test_stop_tripped_during_imessage_attempt_blocks_fallback_without_data(world, monkeypatch):
    from ruby import sender
    from ruby.imsgcore import ledger, outbound
    write_binding(world.home, world.fake, fallback="telegram")

    def attempt(cfg, conn, iid, body, now, correlation, rpc_factory):
        outbound.trip_service_stop(cfg, now)
        ledger.transition(conn, iid, "not_sent", now, reason="not_started:-32603")
        return outbound.Outcome("not_sent", reason="not_started:-32603")
    monkeypatch.setattr(outbound, "_attempt", attempt)
    tg = Boom()
    res = sender.send_text(sender.load_credentials(world.home), "[H1] hello", tg, now=T0)
    assert tg.calls == [] and res.confirmed is False


def test_unset_stop_permits_intended_telegram_delivery(world):
    from ruby import store
    conn = store.open_store(world.data)
    tg = FakeTelegram()
    assert _deliver(conn, world, _offer(conn), tg) == "confirmed"
    assert len(tg.calls) == 1 and not (world.data / "imsg" / "SERVICE_STOP.refused.jsonl").exists()


def test_unset_stop_permits_intended_fallback(world):
    from ruby import sender
    write_binding(world.home, world.fake, fallback="telegram")
    world.fake.set({"send": {"error": NOT_STARTED}})
    tg = FakeTelegram()
    res = sender.send_text(sender.load_credentials(world.home), "[H1] hello", tg, now=T0, data=world.data)
    assert res.confirmed is True and res.transport == "telegram" and len(tg.calls) == 1


# ---------- #1.3 hardened outbound HTTP (fake http.client connections) ----------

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
    """Records every connection the code opens; scripted responses keyed by host, consumed in order."""

    def __init__(self):
        self.conns: list[dict] = []
        self.script: dict[str, list] = {}

    def factory(self, scheme):
        net = self

        class Conn:
            _get_content_length = staticmethod(_REAL_CONN._get_content_length)

            def __init__(self, host, port=None, timeout=None, **kw):
                self.rec = {"scheme": scheme, "host": host, "port": port, "tunnel": None, "requests": []}
                net.conns.append(self.rec)
                self.sock = None

            def set_debuglevel(self, *a):
                pass

            def set_tunnel(self, host, port=None, headers=None):
                self.rec["tunnel"] = (host, port)

            def connect(self):
                pass

            def request(self, method, url, body=None, headers=None, **kw):
                self.rec["requests"].append({"method": method, "url": url, "body": body,
                                             "headers": {k.lower(): v for k, v in (headers or {}).items()}})

            def getresponse(self):
                queue = net.script.get(self.rec["tunnel"][0] if self.rec["tunnel"] else self.rec["host"]) or []
                return queue.pop(0) if queue else FakeResponse(599)

            def close(self):
                pass
        return Conn

    def sent_to(self):
        return [(c["host"], c["tunnel"]) for c in self.conns]


@pytest.fixture
def bare_net(monkeypatch):
    """Fake connections, no proxy configured anywhere (redirect behaviour on its own)."""
    n = Net()
    monkeypatch.setattr(http.client, "HTTPConnection", n.factory("http"))
    monkeypatch.setattr(http.client, "HTTPSConnection", n.factory("https"))
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(urllib.request, "_opener", None)
    return n


@pytest.fixture(params=["direct", "proxied"])
def any_net(request):
    return request.getfixturevalue("bare_net" if request.param == "direct" else "net")


@pytest.fixture
def net(bare_net, monkeypatch):
    n = bare_net
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.setenv(k, PROXY)
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    system = {"http": PROXY, "https": PROXY}
    monkeypatch.setattr(urllib.request, "getproxies", lambda: dict(system))       # a "system" proxy too
    return n


def test_telegram_transport_ignores_ambient_and_system_proxies(net):
    from ruby import sender
    net.script["api.telegram.org"] = [FakeResponse(200, b'{"ok": true}')]
    status, body = sender.urllib_transport(f"https://api.telegram.org/bot{TOKEN}/sendMessage", {"text": "x"}, 5.0)
    assert (status, body) == (200, b'{"ok": true}')
    assert net.sent_to() == [("api.telegram.org", None)]
    req = net.conns[0]["requests"][0]
    assert net.conns[0]["scheme"] == "https" and req["method"] == "POST" and req["url"] == f"/bot{TOKEN}/sendMessage"
    assert json.loads(req["body"]) == {"text": "x"}


def test_collector_get_json_ignores_ambient_and_system_proxies(net):
    from ruby.collectors import http as chttp
    net.script["api.todoist.com"] = [FakeResponse(200, b'{"results": []}')]
    status, doc = chttp.get_json("https://api.todoist.com/api/v1/projects?limit=200", {"Authorization": BEARER}, 5.0)
    assert (status, doc) == (200, {"results": []})
    assert net.sent_to() == [("api.todoist.com", None)]
    assert net.conns[0]["requests"][0]["url"] == "/api/v1/projects?limit=200"


OFF_ORIGIN = ["https://evil.example/steal", "http://api.todoist.com/api/v1/projects",
              "https://api.todoist.com:8443/api/v1/projects", "//evil.example/steal",
              "https://api.todoist.com@evil.example/steal", "https://API.todoist.com.evil.example/x"]


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("location", OFF_ORIGIN)
def test_collector_redirect_to_another_origin_is_never_followed(any_net, code, location):
    from ruby.collectors import http as chttp
    any_net.script["api.todoist.com"] = [FakeResponse(code, b"", {"Location": location})]
    any_net.script["evil.example"] = [FakeResponse(200, b'{"stolen": true}')]
    status, doc = chttp.get_json("https://api.todoist.com/api/v1/projects", {"Authorization": BEARER}, 5.0)
    assert status == code and doc is None
    assert any_net.sent_to() == [("api.todoist.com", None)]
    assert [(c["host"], c["tunnel"]) for c in any_net.conns
            if any(r["headers"].get("authorization") for r in c["requests"])] == [("api.todoist.com", None)]


def test_collector_same_origin_redirect_keeps_working(any_net):
    from ruby.collectors import http as chttp
    any_net.script["api.todoist.com"] = [FakeResponse(302, b"", {"Location": "/api/v1/projects?cursor=2"}),
                                     FakeResponse(200, b'{"results": [1]}')]
    status, doc = chttp.get_json("https://api.todoist.com/api/v1/projects", {"Authorization": BEARER}, 5.0)
    assert (status, doc) == (200, {"results": [1]})
    assert [h for h, _ in any_net.sent_to()] == ["api.todoist.com", "api.todoist.com"]
    assert [c["requests"][0]["url"] for c in any_net.conns] == ["/api/v1/projects", "/api/v1/projects?cursor=2"]


@pytest.mark.parametrize("location", OFF_ORIGIN + ["/bot0:other/sendMessage"])
def test_telegram_redirect_is_never_followed(any_net, location):
    from ruby import sender
    any_net.script["api.telegram.org"] = [FakeResponse(302, b"", {"Location": location})]
    res = sender._send_telegram(_tg_creds(), "[H1] hi", sender.urllib_transport, 5.0)
    assert res.confirmed is False and res.reason == "http_302"
    assert any_net.sent_to() == [("api.telegram.org", None)]


def test_redirect_with_too_many_hops_stops(any_net):
    from ruby.collectors import http as chttp
    any_net.script["api.todoist.com"] = [FakeResponse(302, b"", {"Location": f"/hop{i}"}) for i in range(10)]
    status, doc = chttp.get_json("https://api.todoist.com/start", {"Authorization": BEARER}, 5.0)
    assert status == 302 and doc is None and len(any_net.conns) <= 6


def test_group_admin_check_default_transport_is_hardened(net, world):
    from ruby import questions, sender
    group = "-1001"
    write_env(world.home, chat=group)
    net.script["api.telegram.org"] = [FakeResponse(200, json.dumps({"ok": True, "result": {"status": "administrator"}})
                                                   .encode())]
    assert str(questions.home_identity(world.home)["home_chat_id"]) == group
    level, _ = sender.group_admin_check(world.home)
    assert level == "ok" and net.sent_to() == [("api.telegram.org", None)]
