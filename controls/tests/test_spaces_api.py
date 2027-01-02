"""Ruby Spaces routes: the real host gate and login, a pinned snapshot child and synthetic data only.

Most cases use a double of Ruby's ``ruby_spaces.py`` bridge; first creation also runs the shipped child.
The double checks that browser callers match the digest of the locally enrolled owner."""
import hashlib
import json
import re
import sys
import time
import types
from pathlib import Path

import pytest

from conftest import RUBY_HOME

BASE = "/api/plugins/ruby-controls"
STATUS_URL, REQUEST_URL = BASE + "/spaces/status", BASE + "/spaces/request"
PAGE_URL, ASSET_URL = BASE + "/spaces/mobile", BASE + "/spaces/mobile.js"
ORIGIN = "https://fly-app.fly.dev"
OWNER = ["stub", "", "stub-org-1", "stub-user-1"]   # provider, issuer, org_id, user_id of the host's stub login
ASSET = b"document.getElementById('spaces').textContent = 'Synthetic Spaces';\n"
SPACE = {"id": "spc_0123456789ab", "title": "Client pipeline", "rev": 1, "archived": False, "pinned": False,
         "visibility": "always", "definition": {"schema": "ruby-spaces/v1", "title": "Client pipeline",
                                                "fields": [{"key": "name", "label": "Name", "type": "text"}],
                                                "widgets": [{"type": "form", "title": "Add entry"}]},
         "rows": [], "total": 0, "offset": 0, "updated": 1800000000, "projection": None}
GOOD = {"status": {"ok": True, "enabled": True, "contract": "ruby-spaces/v1"},
        "list": {"ok": True, "spaces": [{k: SPACE[k] for k in ("id", "title", "rev", "archived", "pinned",
                                                               "visibility")}]},
        "show": {"ok": True, "space": SPACE}, "export": {"ok": True, "definition": SPACE["definition"]},
        "preview": {"ok": True, "token": "t" * 32, "summary": "Create Client pipeline",
                    "change": {"kind": "create", "definition": SPACE["definition"]}, "expires": 1800000120},
        "confirm": {"ok": True, "id": SPACE["id"], "rev": 1}, "cancel": {"ok": True}}
REQUESTS = {"list": {"op": "list"}, "show": {"op": "show", "id": SPACE["id"], "offset": 0},
            "export": {"op": "export", "id": SPACE["id"]},
            "preview": {"op": "preview", "change": {"kind": "describe", "text": "Track my clients"}},
            "confirm": {"op": "confirm", "token": "t" * 32}, "cancel": {"op": "cancel", "token": "t" * 32}}
BRIDGE = '''
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from ruby.spaces.contract import CONTRACT
assert len(sys.argv) == 1
box = Path(os.environ["HERMES_HOME"]) / "workspace" / "spaces-double"
envelope = json.load(sys.stdin)
with open(box / "calls.jsonl", "a") as f:
    f.write(json.dumps({**envelope, "env": sorted(os.environ), "snapshot": str(Path(__file__).parent)}) + "\\n")
replies = json.loads((box / "replies.json").read_text())
raw = replies.get("raw")
if raw is not None:
    sys.stdout.buffer.write(raw.encode("utf-8"))
    sys.stdout.flush()
    sys.exit(replies.get("exit", 0))
if envelope["actor"] == "web" and envelope["caller"] != replies["owner"]:
    print(json.dumps({"ok": False, "code": "not_enrolled", "detail": "private canary"}))
else:
    print(json.dumps(replies[envelope["request"]["op"]]))
'''


def _api():
    return next(m for m in list(sys.modules.values())
                if getattr(m, "PLUGIN", None) == "ruby-controls" and hasattr(m, "_intents"))


def _digest(identity):
    """The enrollment digest the operator's ``owner`` request stores."""
    return hashlib.sha256(json.dumps(["session", *identity]).encode("utf-8")).hexdigest()


class Core:
    def __init__(self, root, box):
        self.root, self.box = root, box

    def replies(self, **over):
        (self.box / "replies.json").write_text(json.dumps({**GOOD, "owner": _digest(OWNER), **over}))

    def calls(self):
        p = self.box / "calls.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


@pytest.fixture
def core(host, ruby_ws, tmp_path, monkeypatch):
    client, auth = host
    client.get(BASE + "/state", headers=auth)   # the host mounts the plugin
    api = _api()
    root = tmp_path / "core"
    (root / "ruby/spaces").mkdir(parents=True)
    files = {"ruby_spaces.py": BRIDGE.encode(), "ruby/__init__.py": b"", "ruby/spaces/__init__.py": b"",
             "ruby/spaces/contract.py": b'CONTRACT = "ruby-spaces/v1"\n'}
    for rel, body in files.items():
        (root / rel).write_bytes(body)
    asset = tmp_path / "spaces_mobile.js"
    asset.write_bytes(ASSET)
    monkeypatch.setattr(api, "SPACES_TRUST", {k: hashlib.sha256(v).hexdigest() for k, v in files.items()},
                        raising=False)
    monkeypatch.setattr(api, "SPACES_MOBILE_FILE", asset, raising=False)
    box, manifest, saved = ruby_ws / "spaces-double", ruby_ws / "manifest.json", tmp_path / "manifest.json"
    box.mkdir()
    if manifest.exists() or manifest.is_symlink():
        manifest.rename(saved)
    got = Core(root, box)
    got.replies()
    try:
        manifest.write_text(json.dumps({"repo": str(root), "profile": "ruby"}))
        yield got
    finally:
        manifest.unlink(missing_ok=True)
        if saved.exists() or saved.is_symlink():
            saved.rename(manifest)
        for p in box.iterdir():
            p.unlink()
        box.rmdir()


@pytest.fixture
def gated(host, core, monkeypatch):
    """The real app behind its real sign-in gate, with the host's own stub provider. Signed out."""
    from tests.hermes_cli.test_dashboard_auth_middleware import (
        StubAuthProvider, TestClient, clear_providers, register_provider, web_server)
    clear_providers()
    register_provider(StubAuthProvider())
    for k, v in (("bound_host", "fly-app.fly.dev"), ("bound_port", 443), ("auth_required", True)):
        monkeypatch.setattr(web_server.app.state, k, v, raising=False)
    yield TestClient(web_server.app, base_url=ORIGIN)
    clear_providers()


def _login(client):
    from tests.hermes_cli.test_dashboard_auth_middleware import _complete_stub_login
    _complete_stub_login(client)
    return client


def _post(client, doc, **headers):
    return client.post(REQUEST_URL, json=doc, headers={"Origin": ORIGIN, **headers})


def _err(r, status, code):
    assert (r.status_code, r.json()) == (status, {"ok": False, "code": code})
    assert r.headers["cache-control"] == "no-store"


def _session(**over):
    return types.SimpleNamespace(**{"provider": "stub", "issuer": "", "org_id": "stub-org-1",
                                    "user_id": "stub-user-1", "expires_at": int(time.time()) + 600,
                                    "access_token": "synthetic-access", **over})


def _stamped(auth_required=True, **state):
    """Private per-request state as the host's gate leaves it, for shapes its stub login cannot produce."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.state.auth_required = auth_required
    app.include_router(_api().router, prefix=BASE)

    @app.middleware("http")
    async def gate(request, call_next):
        request.scope["state"] = dict(state)
        return await call_next(request)

    return TestClient(app, base_url=ORIGIN)


# ---------- the host's gate and the browser ----------

def test_signed_out_requests_never_reach_ruby(gated, core):
    for headers in ({}, {"Authorization": "Bearer forged"}, {"X-Hermes-Session-Token": "forged"}):
        for url in (STATUS_URL, PAGE_URL, ASSET_URL):
            assert gated.get(url, headers=headers).status_code == 401
        assert _post(gated, REQUESTS["list"], **headers).status_code == 401
    assert core.calls() == []


def test_signed_in_browser_page_is_an_empty_shell_with_a_strict_policy(gated, core):
    page = _login(gated).get(PAGE_URL)
    assert page.status_code == 200 and page.headers["content-type"] == "text/html; charset=utf-8"
    csp = dict(d.strip().split(" ", 1) for d in page.headers["content-security-policy"].split(";"))
    nonce, = re.findall(r'<script src="\./mobile\.js" nonce="([A-Za-z0-9_-]{22,})" defer></script>', page.text)
    assert csp == {"default-src": "'none'", "script-src": f"'nonce-{nonce}'", "style-src": f"'nonce-{nonce}'",
                   "img-src": "data:", "connect-src": "'self'", "base-uri": "'none'", "form-action": "'none'",
                   "frame-ancestors": "'none'"}
    assert page.text.count("<script") == 1 and '<main id="spaces"></main>' in page.text
    assert "http" not in page.text and "stub" not in page.text.lower()
    assert nonce not in gated.get(PAGE_URL).text
    asset = gated.get(ASSET_URL)
    assert asset.content == ASSET and asset.headers["content-type"] == "text/javascript; charset=utf-8"
    for r in (page, asset, gated.get(STATUS_URL)):
        assert r.headers["cache-control"] == "no-store" and r.headers["x-content-type-options"] == "nosniff"
        # The page's own writes need a real Origin, which "no-referrer" would turn into "null".
        assert r.headers["referrer-policy"] == ("same-origin" if r is page else "no-referrer")
        assert r.headers["cross-origin-resource-policy"] == "same-origin"
    assert [c["request"] for c in core.calls()] == [{"op": "status"}]   # the page and the asset start no child


def test_signed_in_owner_uses_every_operation(gated, core):
    _login(gated)
    r = gated.get(STATUS_URL)
    assert (r.status_code, r.json()) == (200, GOOD["status"])
    for op, doc in REQUESTS.items():
        r = _post(gated, doc)
        assert (r.status_code, r.json()) == (200, GOOD[op]), op
    calls = core.calls()
    assert [c["request"] for c in calls] == [{"op": "status"}, *REQUESTS.values()]
    assert {c["actor"] for c in calls} == {"web"} and {c["caller"] for c in calls} == {_digest(OWNER)}
    assert len({c["session"] for c in calls}) == 1 and len({c["event"] for c in calls}) == len(calls)
    assert all(re.fullmatch("[0-9a-f]{64}", c["session"]) and len(c["event"]) >= 32 for c in calls)
    tokens = [v for v in gated.cookies.values() if len(v) > 16]
    assert tokens and not any(t.strip('"') in json.dumps(calls) for t in tokens)
    assert set(calls[0]) == {"actor", "caller", "session", "event", "request", "env", "snapshot"}
    assert "HERMES_HOME" in calls[0]["env"] and not {"RUBY_DATA", "PYTHONPATH"} & set(calls[0]["env"])
    assert calls[0]["snapshot"] != str(core.root) and not Path(calls[0]["snapshot"]).exists()


def test_signed_in_is_not_enrolled(gated, core):
    core.replies(owner=_digest(["stub", "", "stub-org-1", "someone-else"]))
    _login(gated)
    _err(gated.get(STATUS_URL), 403, "not_enrolled")
    for doc in REQUESTS.values():
        r = _post(gated, doc)
        _err(r, 403, "not_enrolled")
        assert "canary" not in r.text
    assert {c["actor"] for c in core.calls()} == {"web"}   # never promoted to the desktop


def test_a_new_login_is_a_new_session_for_the_same_caller(host, core):
    for token in ("synthetic-one", "synthetic-one", "synthetic-two"):
        assert _stamped(session=_session(access_token=token)).get(STATUS_URL).status_code == 200
    a, b, c = core.calls()
    assert a["session"] == b["session"] != c["session"] and a["caller"] == c["caller"]
    assert hashlib.sha256(b"synthetic-one").hexdigest() != a["session"] and "synthetic" not in json.dumps([a, c])


# ---------- same-origin writes ----------

BAD_ORIGINS = {
    "missing": [], "null": [("Origin", "null")], "foreign": [("Origin", "https://evil.example")],
    "sibling": [("Origin", "https://other.fly.dev")], "port": [("Origin", ORIGIN + ":8443")],
    "suffix": [("Origin", ORIGIN + ".evil.example")], "userinfo": [("Origin", "https://fly-app.fly.dev@evil.example")],
    "path": [("Origin", ORIGIN + "/")], "scheme": [("Origin", "http://fly-app.fly.dev")],
    "twice": [("Origin", ORIGIN), ("Origin", ORIGIN)],
    "cross-site": [("Origin", ORIGIN), ("Sec-Fetch-Site", "cross-site")],
    "same-site": [("Origin", ORIGIN), ("Sec-Fetch-Site", "same-site")],
    "typed": [("Origin", ORIGIN), ("Sec-Fetch-Site", "none")],
}


@pytest.mark.parametrize("headers", BAD_ORIGINS.values(), ids=BAD_ORIGINS)
def test_browser_writes_from_another_origin_are_refused(host, core, headers):
    _err(_stamped(session=_session()).post(REQUEST_URL, json=REQUESTS["confirm"], headers=headers), 403,
         "wrong_origin")
    assert core.calls() == []


def test_foreign_write_with_a_real_login_is_refused(gated, core):
    _login(gated)
    for headers in BAD_ORIGINS.values():
        assert gated.post(REQUEST_URL, json=REQUESTS["list"], headers=headers).status_code == 403
    assert core.calls() == []


def test_own_origin_forms_a_browser_sends(host, core):
    client = _stamped(session=_session())
    for headers in ({}, {"Sec-Fetch-Site": "same-origin"}, {"Origin": ORIGIN + ":443"}):
        assert _post(client, REQUESTS["list"], **headers).status_code == 200
    # Behind a TLS proxy the app sees http. Only the browser's own verdict settles the scheme then.
    client.base_url = "http://fly-app.fly.dev"
    assert _post(client, REQUESTS["list"], **{"Sec-Fetch-Site": "same-origin"}).status_code == 200
    _err(_post(client, REQUESTS["list"]), 403, "wrong_origin")


def test_cross_site_reads_and_simple_forms_are_refused(host, core):
    client = _stamped(session=_session())
    for site in ("cross-site", "same-site"):
        _err(client.get(STATUS_URL, headers={"Sec-Fetch-Site": site}), 403, "wrong_origin")
        _err(client.get(ASSET_URL, headers={"Sec-Fetch-Site": site}), 403, "wrong_origin")
        assert client.get(PAGE_URL, headers={"Sec-Fetch-Site": site}).status_code == 200   # following a link
    for kind in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", ""):
        r = client.post(REQUEST_URL, content=json.dumps(REQUESTS["list"]),
                        headers={"Origin": ORIGIN, "Content-Type": kind})
        _err(r, 415, "wrong_type")
    assert core.calls() == []


# ---------- who may ask ----------

GRANT = dict(subject="uid:fixture", instance_id="instance", purpose="native-http", scope="profile",
             capabilities=frozenset({"http:owner"}))
REFUSED = {
    "nobody": {}, "expired": dict(session=_session(expires_at=1)),
    "no-expiry": dict(session=_session(expires_at=None)), "bool-expiry": dict(session=_session(expires_at=True)),
    "no-token": dict(session=_session(access_token="")), "no-provider": dict(session=_session(provider="")),
    "deployment-token": dict(session=_session(provider="session-token")),
    "service-token": dict(session=_session(), token_authenticated=True),
    "principal": dict(session=_session(), token_principal=object()),
    "hosted": dict(hosted_http_authenticated=True),
    "hosted-session": dict(session=_session(), hosted_http_authenticated=True),
    "hosted-binding": dict(session=_session(), hosted_http_caller_binding="v1:" + "0" * 64),
    "mixed": dict(session=_session(), native_http_principal={**GRANT, "profile_id": str(RUBY_HOME)}),
    "other-profile-grant": dict(native_http_principal={**GRANT, "profile_id": str(RUBY_HOME.parent / "assistant")}),
}


@pytest.mark.parametrize("state", REFUSED.values(), ids=REFUSED)
def test_unsupported_callers_are_refused_on_every_route(host, core, state):
    client = _stamped(**state)
    for url in (STATUS_URL, PAGE_URL, ASSET_URL):
        _err(client.get(url), 403, "caller_unknown")
    _err(_post(client, REQUESTS["list"]), 403, "caller_unknown")
    assert core.calls() == []


def test_a_session_counts_only_from_the_cookie_gate(host, core):
    _err(_stamped(auth_required=False, session=_session()).get(STATUS_URL), 403, "caller_unknown")
    client = _stamped(session=_session())
    for headers in ({"Authorization": "Bearer synthetic-access"}, {"X-Hermes-Session-Token": "synthetic-access"}):
        _err(client.get(STATUS_URL, headers=headers), 403, "caller_unknown")
        _err(_post(client, REQUESTS["list"], **headers), 403, "caller_unknown")
    assert core.calls() == []


def test_a_real_bearer_login_is_not_a_browser_session(gated, core):
    _login(gated)
    token = gated.cookies.get("__Host-hermes_session_at") or next(
        v for k, v in gated.cookies.items() if "session_at" in k)
    gated.cookies.clear()
    r = gated.get(STATUS_URL, headers={"Authorization": "Bearer " + token.strip('"')})
    _err(r, 403, "caller_unknown")
    assert core.calls() == []


# ---------- a profile named in the address ----------

TICKET = {"op": "assistant", "ticket": "0123456789abcdef" * 2}
NEWS = {"op": "news", "id": SPACE["id"], "action": "refresh", "version": 1}
NAMED = ("profile=ruby", "profile=assistant", "profile=", "profile=current", "profile=ruby&profile=ruby",
         "next=1&%70rofile=ruby")


@pytest.mark.parametrize("query", NAMED)
def test_a_browser_that_names_a_profile_is_refused_everywhere(host, core, query):
    client = _stamped(session=_session())
    for url in (STATUS_URL, PAGE_URL, ASSET_URL):
        _err(client.get(f"{url}?{query}"), 403, "wrong_profile")
    for doc in (*REQUESTS.values(), TICKET, NEWS, {"op": "enable"}):
        r = client.post(f"{REQUEST_URL}?{query}", json=doc, headers={"Origin": ORIGIN})
        _err(r, 403, "wrong_profile")
        assert TICKET["ticket"] not in r.text + str(r.headers)
    assert core.calls() == []
    assert client.get(STATUS_URL + "?next=1").status_code == 200   # any other query is ignored, as before


def test_a_named_profile_through_the_real_gate(gated, core):
    urls = [u + "?profile=" + name for name in ("ruby", "assistant", "no-such-profile")
            for u in (STATUS_URL, PAGE_URL, ASSET_URL)]
    assert {gated.get(u).status_code for u in urls} == {401}   # signed out: nothing about profiles
    _login(gated)
    for u in urls[:3]:
        _err(gated.get(u), 403, "wrong_profile")
    _err(gated.post(REQUEST_URL + "?profile=ruby", json=TICKET, headers={"Origin": ORIGIN}), 403, "wrong_profile")
    # The host itself routes the name of another profile, without the query: that profile is not Ruby's.
    others = [gated.get(u) for u in urls[3:]]
    others += [gated.post(f"{REQUEST_URL}?profile={name}", json=TICKET, headers={"Origin": ORIGIN})
               for name in ("assistant", "no-such-profile")]
    for r in others:
        assert r.status_code in (403, 404) and "<main" not in r.text and ASSET.decode() not in r.text, r.text
    assert core.calls() == []
    assert gated.get(STATUS_URL).status_code == 200


def _loopback(ws, peer="127.0.0.1"):
    from fastapi.testclient import TestClient
    return TestClient(ws.app, base_url="http://127.0.0.1", client=(peer, 50001))


def test_direct_loopback_desktop(host, core):
    import hermes_cli.web_server as ws
    _, auth = host
    client = _loopback(ws)
    assert client.get(STATUS_URL).status_code == client.post(REQUEST_URL, json={}).status_code == 401
    assert client.get(STATUS_URL, headers=auth).json() == GOOD["status"]
    for op, doc in REQUESTS.items():
        assert client.post(REQUEST_URL, json=doc, headers={**auth, "Sec-Fetch-Site": "none"}).json() == GOOD[op]
    # The Desktop names its profile on every call.
    assert client.get(STATUS_URL + "?profile=ruby", headers=auth).json() == GOOD["status"]
    assert client.post(REQUEST_URL + "?profile=ruby", json=REQUESTS["list"], headers=auth).json() == GOOD["list"]
    calls = core.calls()
    token, = auth.values()
    assert {c["actor"] for c in calls} == {"desktop"} and token not in json.dumps(calls)
    assert len({(c["caller"], c["session"]) for c in calls}) == 1 and calls[0]["caller"] != calls[0]["session"]
    for url in (PAGE_URL, ASSET_URL):   # the page belongs to a signed-in browser
        _err(client.get(url, headers=auth), 403, "caller_unknown")


def test_a_browser_or_a_proxy_on_loopback_is_not_the_desktop(host, core):
    import hermes_cli.web_server as ws
    _, auth = host
    for headers in ({"Origin": "http://127.0.0.1"}, {"Origin": "null"}, {"Sec-Fetch-Site": "same-origin"},
                    {"X-Forwarded-For": "192.0.2.7"}, {"X-Forwarded-Host": "spaces.example.org"},
                    {"Forwarded": "for=192.0.2.7"}, {"Cookie": "synthetic=1"}, {"X-Real-IP": "192.0.2.7"}):
        _err(_loopback(ws).get(STATUS_URL, headers={**auth, **headers}), 403, "caller_unknown")
        _err(_loopback(ws).post(REQUEST_URL, json=REQUESTS["list"], headers={**auth, **headers}), 403,
             "caller_unknown")
    _err(_loopback(ws, "192.0.2.7").get(STATUS_URL, headers=auth), 403, "caller_unknown")
    assert core.calls() == []


def test_verified_native_owner_ticket(host, core):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from gateway.runtime_bootstrap import TicketStore
    from hermes_cli.dashboard_auth.native_http import HEADER, authenticate_native_http, native_profile_scope

    class Registry(list):
        def for_home(self, path):
            return next((a for a in self if a.profile_id == str(path)), None)

    home, instance = str(RUBY_HOME), "fixture"
    store = TicketStore(instance, frozenset({home}))
    app = FastAPI()
    app.state.auth_required = True
    app.state.gateway_runner = types.SimpleNamespace(
        _draining=False, session_ticket_store=store,
        session_authorities=Registry([types.SimpleNamespace(instance_id=instance, profile_id=home)]),
        session_runtime_descriptor={"state": "ready", "instance_id": instance,
                                    "served_profiles": [{"profile_id": home, "home": home}]})
    app.include_router(_api().router, prefix=BASE)

    @app.middleware("http")
    async def verify(request, call_next):
        request.scope["hermes.gateway_socket_peer"] = ("127.0.0.1", 41001)
        rejection = await authenticate_native_http(request)
        if rejection is not None:
            return rejection
        with native_profile_scope(request):
            return await call_next(request)

    def ticket(user):
        return {HEADER: store.mint(profile_id=home, subject="auth:v1:" + user, purpose="native-http")}

    client = TestClient(app)
    for user in ("one", "one", "two"):
        assert client.post(REQUEST_URL, json=REQUESTS["list"], headers=ticket(user)).json() == GOOD["list"]
    a, b, c = core.calls()
    assert {x["actor"] for x in (a, b, c)} == {"desktop"}
    assert (a["caller"], a["session"]) == (b["caller"], b["session"]) != (c["caller"], c["session"])
    r = client.post(REQUEST_URL + "?profile=ruby", json=REQUESTS["list"], headers=ticket("one"))
    assert r.json() == GOOD["list"] and core.calls()[-1]["actor"] == "desktop"   # the Desktop names its profile
    assert client.post(REQUEST_URL, json=REQUESTS["list"], headers={**ticket("one"), "Origin": ORIGIN}
                       ).status_code == 401   # the host itself refuses a ticket sent by a page
    _err(client.get(PAGE_URL, headers=ticket("one")), 403, "caller_unknown")


@pytest.mark.parametrize("state", ["not_ruby_profile", "unsafe_path", "ruby_not_installed"])
def test_only_the_physical_ruby_profile(host, core, monkeypatch, state):
    client = _stamped(session=_session())
    monkeypatch.setattr(_api(), "_scope", lambda: {"state": state, "profile": "other", "target": "ruby",
                                                   "home": RUBY_HOME})
    for r in (client.get(STATUS_URL), client.get(PAGE_URL), client.get(ASSET_URL), _post(client, REQUESTS["list"])):
        _err(r, _api().STATUS[state], state)
    assert core.calls() == []


# ---------- the request ----------

BAD_REQUESTS = {
    **{f"operator-{op}": {"op": op} for op in ("enable", "disable", "status", "tick", "")},
    "owner": {"op": "owner", "identity": OWNER}, "unenroll": {"op": "owner", "identity": None},
    "grant": {"op": "grant", "id": SPACE["id"], "rev": 1, "source": "goals"},
    "revoke": {"op": "revoke", "id": SPACE["id"], "rev": 1, "source": "goals"},
    "no-op": {}, "op-list": {"op": ["list"]}, "actor": {"op": "list", "actor": "operator"},
    "target": {"op": "list", "target_profile": "ruby"}, "archived": {"op": "list", "archived": 1},
    "show-no-id": {"op": "show"}, "show-id": {"op": "show", "id": 1}, "show-empty": {"op": "show", "id": ""},
    "offset-bool": {"op": "show", "id": "a", "offset": True}, "offset-neg": {"op": "show", "id": "a", "offset": -1},
    "change": {"op": "preview", "change": "create"}, "kind": {"op": "preview", "change": {"kind": "grant"}},
    "kind-type": {"op": "preview", "change": {"kind": ["create"]}}, "no-token": {"op": "confirm"},
    "token": {"op": "confirm", "token": 1}, "long-token": {"op": "cancel", "token": "t" * 300},
    "confirm-change": {"op": "confirm", "token": "t" * 32, "change": {"kind": "archive"}},
}


@pytest.mark.parametrize("doc", BAD_REQUESTS.values(), ids=BAD_REQUESTS)
def test_operator_and_malformed_requests_never_start_a_child(host, core, doc):
    r = _post(_stamped(session=_session()), doc)
    assert r.status_code == 400 and r.json()["code"] in ("invalid:op", "invalid:payload")
    assert core.calls() == []


def test_strict_bounded_json(host, core):
    client = _stamped(session=_session())
    send = {"Origin": ORIGIN, "Content-Type": "application/json"}
    for raw in (b"", b"[]", b'{"op":"list","op":"list"}', b'{"op":"show","id":"a","offset":NaN}',
                b'{"op":"show","id":"a","offset":1e999}', b'{"op":"show","id":"\\ud800"}', b"\xff"):
        _err(client.post(REQUEST_URL, content=raw, headers=send), 400, "bad_json")
    doc = {"op": "preview", "change": {"kind": "describe", "text": ""}}
    doc["change"]["text"] = "x" * (48 * 1024 - len(json.dumps(doc)))
    raw = json.dumps(doc).encode()
    assert client.post(REQUEST_URL, content=raw, headers=send).status_code == 200
    _err(client.post(REQUEST_URL, content=raw + b" ", headers=send), 413, "too_large")
    _err(client.post(REQUEST_URL, content=iter([raw, b" "]), headers=send), 413, "too_large")   # no declared length
    assert len(core.calls()) == 1
    # Every other route keeps its own smaller limit.
    r = client.post(BASE + "/preview", content=raw, headers=send)
    assert (r.status_code, r.json()["code"]) == (413, "too_large")


@pytest.mark.parametrize("kind", ["create", "revise", "add", "update", "remove", "archive", "restore", "duplicate",
                                  "undo", "preferences", "describe", "redesign"])
def test_every_contract_change_reaches_the_preview(host, core, kind):
    doc = {"op": "preview", "change": {"kind": kind, "id": SPACE["id"], "rev": 1}}
    assert _post(_stamped(session=_session()), doc).status_code == 200
    assert core.calls()[0]["request"] == doc


# ---------- the pinned child ----------

def _get(client=None):
    return (client or _stamped(session=_session())).get(STATUS_URL)


def test_unpinned_changed_or_missing_code_is_not_run(host, core, monkeypatch):
    api = _api()
    trust = dict(api.SPACES_TRUST)
    monkeypatch.setattr(api, "SPACES_TRUST", None)
    _err(_get(), 501, "spaces_unpinned")
    monkeypatch.setattr(api, "SPACES_TRUST", {k: v for k, v in trust.items() if k != "ruby/spaces/contract.py"})
    _err(_get(), 503, "spaces_unavailable")   # an import outside the snapshot fails, it is never fetched
    assert core.calls() == []
    monkeypatch.setattr(api, "SPACES_TRUST", trust)
    entry = core.root / "ruby/spaces/contract.py"
    good = entry.read_bytes()
    entry.write_bytes(good + b"# changed\n")
    _err(_get(), 409, "contract_mismatch")
    entry.write_bytes(good)
    (core.root / "ruby_spaces.py").unlink()
    _err(_get(), 501, "needs_spaces")   # an older Ruby
    (RUBY_HOME / "workspace/manifest.json").unlink()
    _err(_get(), 501, "needs_spaces")
    assert core.calls() == []


def test_trust_file_is_a_flat_map_of_core_files(host, core, tmp_path):
    load, p = _api()._load_spaces_trust, tmp_path / "spaces_trust.json"
    good = {"ruby_spaces.py": "a" * 64, "ruby/__init__.py": "b" * 64, "ruby/spaces/service.py": "0" * 64}
    p.write_text(json.dumps(good))
    assert load(p) == good
    assert load(tmp_path / "absent.json") is None
    for bad in ({}, [], {"files": good}, {k: v for k, v in good.items() if k != "ruby_spaces.py"},
                {**good, "ruby/x.py": "A" * 64}, {**good, "ruby/x.py": "a" * 63}, {**good, "ruby/x.py": None},
                *({**good, rel: "a" * 64} for rel in ("../x.py", "/x.py", "ruby/../x.py", "ruby/x.txt", "rubyctl.py",
                                                       "ruby//x.py", "ruby\\x.py", "scripts/x.py", "ruby/.x.py"))):
        p.write_text(json.dumps(bad))
        assert load(p) is None, bad
    p.write_text('{"ruby_spaces.py": "%s", "ruby_spaces.py": "%s"}' % ("a" * 64, "b" * 64))
    assert load(p) is None
    p.unlink()
    p.symlink_to(tmp_path / "elsewhere.json")
    assert load(p) is None


BAD_REPLIES = {
    "text": dict(raw="private canary"), "list": dict(raw="[]"), "empty": dict(raw=""),
    "nan": dict(raw='{"ok":true,"enabled":NaN,"contract":"ruby-spaces/v1"}'),
    "crash": dict(raw=json.dumps(GOOD["status"]), exit=1), "large": dict(raw=json.dumps(GOOD["status"]) + " " * 1024 * 1024),
    "no-ok": dict(status={"enabled": True, "contract": "ruby-spaces/v1"}),
    "truthy": dict(status={"ok": 1, "enabled": True, "contract": "ruby-spaces/v1"}),
    "type": dict(status={"ok": True, "enabled": "yes", "contract": "ruby-spaces/v1"}),
    "contract": dict(status={"ok": True, "enabled": True, "contract": "ruby-spaces/v2"}),
    "code": dict(status={"ok": False, "code": "private canary text"}),
}


@pytest.mark.parametrize("replies", BAD_REPLIES.values(), ids=BAD_REPLIES)
def test_a_malformed_answer_is_a_fixed_code(host, core, replies):
    core.replies(**replies)
    _err(_get(), 503, "spaces_unavailable")


def test_only_contract_keys_leave_the_child(host, core):
    core.replies(status={**GOOD["status"], "debug": "private canary"},
                 list={"ok": False, "code": "hold", "message": "private canary"})
    client = _stamped(session=_session())
    assert _get(client).json() == GOOD["status"]
    _err(_post(client, REQUESTS["list"]), 409, "hold")
    core.replies(raw=json.dumps({"ok": False, "code": "disabled"}), exit=1)   # a refusal may exit non-zero
    _err(_get(client), 409, "disabled")


def test_names_in_any_language_whatever_the_host_locale(host, core, monkeypatch):
    run, seen = _api().subprocess.run, []

    def record(*args, **kwargs):
        seen.append(kwargs["encoding"])
        return run(*args, **kwargs)
    monkeypatch.setattr(_api().subprocess, "run", record)
    core.replies(raw=json.dumps({"ok": True, "spaces": [{"title": "Caf\u00e9 \u65c5\u884c"}]}, ensure_ascii=False))
    r = _post(_stamped(session=_session()), REQUESTS["list"])
    assert r.json()["spaces"][0]["title"] == "Caf\u00e9 \u65c5\u884c" and seen == ["utf-8"]


def test_a_slow_child_is_a_fixed_code(host, core, monkeypatch):
    def slow(*args, **kwargs):
        raise _api().subprocess.TimeoutExpired("private canary", 1)
    monkeypatch.setattr(_api().subprocess, "run", slow)
    _err(_get(), 503, "spaces_unavailable")


def test_a_missing_or_linked_mobile_asset_hides_the_page(host, core, monkeypatch, tmp_path):
    api, client = _api(), _stamped(session=_session())
    link = tmp_path / "link.js"
    link.symlink_to(api.SPACES_MOBILE_FILE)
    for path in (tmp_path / "absent.js", link):
        monkeypatch.setattr(api, "SPACES_MOBILE_FILE", path)
        _err(client.get(PAGE_URL), 501, "needs_spaces")
        _err(client.get(ASSET_URL), 501, "needs_spaces")


def test_shipped_paths_are_siblings_of_the_plugin(host, core):
    here = Path(_api().__file__).resolve().parent
    assert here == (RUBY_HOME / "plugins/ruby-controls/dashboard").resolve()
    assert _api().SPACES_TRUST_FILE == here / "spaces_trust.json"


def test_the_offline_check_can_still_load_the_plugin(host, core, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from rc_plugin_loader import load_plugin_api
    routes = {(m, path) for m, path, _ in load_plugin_api(Path(_api().__file__)).router.routes if "spaces" in path}
    assert routes == {("GET", "/spaces/status"), ("POST", "/spaces/request"), ("GET", "/spaces/mobile"),
                      ("GET", "/spaces/mobile.js")}

# ---------- first use, through the real pinned child ----------

FIRST = {"op": "first_preview", "change": {"kind": "describe", "text": "a book list with title and author"}}


def test_even_an_enrolled_browser_gets_no_first_use(gated, core):
    core.replies(status={**GOOD["status"], "enabled": False, "first_use": True})
    browser = _login(gated)
    assert browser.get(STATUS_URL).json() == {**GOOD["status"], "enabled": False}
    for doc in (FIRST, {"op": "first_confirm", "token": "a" * 43}, {"op": "first_cancel", "token": "a" * 43}):
        _err(_post(browser, doc), 403, "forbidden")
    assert [c["request"] for c in core.calls()] == [{"op": "status"}]


@pytest.fixture
def pristine(host, ruby_ws, tmp_path):
    import os
    import shutil
    import hermes_cli.web_server as ws
    client, auth = host
    client.get(BASE + "/state", headers=auth)
    manifest, folder = ruby_ws / "manifest.json", ruby_ws / "spaces"
    assert not folder.exists()
    backup = tmp_path / "previous.json"
    if manifest.exists():
        manifest.rename(backup)
    try:
        manifest.write_text(json.dumps({"repo": os.environ["RC_RUBY_CORE"], "profile": "ruby"}))
        local = _loopback(ws)
        local.headers.update(auth)
        yield local, folder
    finally:
        if folder.exists():
            shutil.rmtree(folder)
        manifest.unlink(missing_ok=True)
        if backup.exists():
            backup.rename(manifest)


@pytest.mark.skipif(sys.platform != "darwin", reason="first creation needs macOS write generations")
def test_first_use_real_approval_and_replay(pristine):
    local, folder = pristine
    assert local.get(STATUS_URL).json() == {**GOOD["status"], "enabled": False, "first_use": True}
    _err(local.post(REQUEST_URL, json={"op": "enable"}), 400, "invalid:op")
    _err(local.post(REQUEST_URL, json={**FIRST, "change": {"kind": "duplicate"}}), 400, "invalid:payload")
    review = local.post(REQUEST_URL, json=FIRST).json()
    assert set(review) == set(GOOD["preview"]) and review["ok"] and review["change"]["kind"] == "create"
    assert review["expires"] > time.time() and review["summary"] and not folder.exists()
    confirm = {"op": "first_confirm", "token": review["token"]}
    _err(local.post(REQUEST_URL, json={**confirm, "change": GOOD["preview"]["change"]}), 400, "invalid:payload")
    assert not folder.exists()
    saved = local.post(REQUEST_URL, json=confirm).json()
    assert saved == {"ok": True, "id": saved["id"], "rev": 1}
    _err(local.post(REQUEST_URL, json=confirm), 409, "unknown_token")
    assert local.get(STATUS_URL).json() == GOOD["status"]
    detail = local.post(REQUEST_URL, json={"op": "show", "id": saved["id"]}).json()["space"]
    assert detail["definition"] == review["change"]["definition"] and detail["rows"] == []
    _err(local.post(REQUEST_URL, json=FIRST), 409, "disabled")


@pytest.mark.skipif(sys.platform != "darwin", reason="first creation needs macOS write generations")
def test_first_use_cancel_session_and_pause(pristine, monkeypatch):
    local, folder = pristine

    def post(op, token):
        return local.post(REQUEST_URL, json={"op": op, "token": token})

    def propose():
        review = local.post(REQUEST_URL, json={"op": "first_preview", "change": GOOD["preview"]["change"]}).json()
        assert review["ok"], review
        return review["token"]

    cancelled = propose()
    assert post("first_cancel", cancelled).json() == {"ok": True}
    _err(post("first_confirm", cancelled), 409, "unknown_token")
    old = propose()
    monkeypatch.setattr(_api(), "_spaces_key", b"another host session")
    _err(post("first_confirm", old), 409, "unknown_token")
    paused = propose()
    hold = folder.parent / "HOLD"
    hold.write_text("pause")
    hold.unlink()
    _err(post("first_confirm", paused), 409, "unknown_token")
    assert not folder.exists()
