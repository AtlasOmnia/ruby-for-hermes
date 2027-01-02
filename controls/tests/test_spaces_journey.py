"""Ruby Spaces end to end: desktop create, signed-in browser edit, desktop reread, on synthetic data.

Real here: the host app with its gate, login and plugin mount, the shipped ``spaces_trust.json``, the snapshot child,
Ruby's service and store, and the installed operator CLI. Stand-ins: the host's own stub login provider and, for the
native desktop, the gateway runner that lists the served profile (its ticket store and verifier are the host's)."""
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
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
OWNER = ("--provider", "stub", "--org-id", "stub-org-1", "--user-id", "stub-user-1")   # the host's stub login
CORE = Path(os.environ.get("RC_RUBY_CORE", "/nonexistent"))
WS = RUBY_HOME / "workspace"
TEXT = "Track clients with name, stage (New, Talking, Won, Lost), value (money) and next follow-up date"
CANARY = "Synthetic Alder"


def _api():
    return next(m for m in list(sys.modules.values())
                if getattr(m, "PLUGIN", None) == "ruby-controls" and hasattr(m, "_intents"))


def _cli(*argv, code=0):
    """One run of the installed operator command, as its owner would type it."""
    p = subprocess.run([sys.executable, "-B", str(RUBY_HOME / "scripts/ruby_spaces.py"), *argv], capture_output=True,
                       encoding="utf-8", timeout=60, stdin=subprocess.DEVNULL, env=_api()._child_env(RUBY_HOME))
    assert p.returncode == code, p.stdout + p.stderr
    return json.loads(p.stdout)


CHAT = """
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from ruby import win_io
from ruby.missions import permissions
from ruby.spaces import bot
data = Path(sys.argv[2])
if len(sys.argv) > 4:
    permissions.make_private_dir(data / "controls")
    fd = win_io.open_file(data / "controls" / "spaces_chat.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with open(fd, "w", encoding="utf-8") as fp:
        json.dump({"base_url": sys.argv[4]}, fp)
print(bot._tool(data, {"request": sys.argv[3]}))
"""


def _chat(request, *older_address):
    """Ruby's chat tool, run as the chat process would. ``older_address`` first writes that address, owner-only."""
    p = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", CHAT, str(CORE), str(WS), request,
                        *older_address], capture_output=True, encoding="utf-8", timeout=30,
                       env=_api()._child_env(RUBY_HOME))
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


@pytest.fixture
def spaces(host, ruby_ws):
    """An installed Ruby whose manifest names the candidate checkout. Spaces is still off."""
    client, auth = host
    client.get(BASE + "/state", headers=auth)   # the host mounts the plugin
    trust = _api().SPACES_TRUST
    assert trust == json.loads(_api().SPACES_TRUST_FILE.read_text())
    assert trust == {rel: hashlib.sha256((CORE / rel).read_bytes()).hexdigest() for rel in trust}, "re-pin first"
    manifest = ruby_ws / "manifest.json"
    assert not manifest.exists() and not (ruby_ws / "spaces").exists()
    manifest.write_text(json.dumps({"repo": str(CORE), "profile": "ruby"}))
    yield manifest
    manifest.unlink()
    shutil.rmtree(ruby_ws / "spaces", ignore_errors=True)


class Surface:
    """One client of the mounted app. ``ask`` returns the answer, or the fixed code of a refusal."""

    def __init__(self, client, headers, mode=contextlib.nullcontext):
        self.client, self.headers, self.mode = client, headers, mode

    def raw(self, method, url, **kw):
        with self.mode():
            return self.client.request(method, url, headers=self.headers(), **kw)

    def ask(self, op, **args):
        r = self.raw("GET", STATUS_URL) if op == "status" else self.raw("POST", REQUEST_URL, json={"op": op, **args})
        doc = r.json()
        assert r.headers["cache-control"] == "no-store" and doc["ok"] is (r.status_code == 200), r.text
        if doc["ok"]:
            return doc
        assert set(doc) == {"ok", "code"}
        return r.status_code, doc["code"]

    def show(self, sid):
        return self.ask("show", id=sid)["space"]

    def preview(self, kind, **change):
        return self.ask("preview", change={"kind": kind, **change})

    def apply(self, kind, **change):
        return self.ask("confirm", token=self.preview(kind, **change)["token"])


@pytest.fixture
def gated(host, spaces, monkeypatch):
    """The real app behind its sign-in gate, with the host's stub provider."""
    from tests.hermes_cli.test_dashboard_auth_middleware import (
        StubAuthProvider, clear_providers, register_provider, web_server)
    clear_providers()
    register_provider(StubAuthProvider())
    for k, v in (("bound_host", "fly-app.fly.dev"), ("bound_port", 443), ("auth_required", True)):
        monkeypatch.setattr(web_server.app.state, k, v, raising=False)
    yield web_server.app
    clear_providers()


@pytest.fixture
def signed_out(gated):
    from fastapi.testclient import TestClient
    return Surface(TestClient(gated, base_url=ORIGIN), lambda: {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"})


@pytest.fixture
def browser(signed_out):
    from tests.hermes_cli.test_dashboard_auth_middleware import _complete_stub_login
    _complete_stub_login(signed_out.client)
    return signed_out


@pytest.fixture(params=["native", "loopback"])
def desktop(request, host, gated, monkeypatch):
    """``native``: a one-use owner ticket per request, on the same gated app the browser uses.
    ``loopback``: the local session token; the same process and store, with the gate off for that request."""
    from fastapi.testclient import TestClient
    if request.param == "loopback":
        @contextlib.contextmanager
        def ungated():
            with monkeypatch.context() as m:
                m.setattr(gated.state, "auth_required", False)
                m.setattr(gated.state, "bound_host", "127.0.0.1")
                yield
        return Surface(TestClient(gated, base_url="http://127.0.0.1", client=("127.0.0.1", 50001)),
                       lambda: host[1], ungated)

    from gateway.runtime_bootstrap import TicketStore
    from hermes_cli.dashboard_auth.native_http import HEADER

    class Registry(list):
        def for_home(self, path):
            return next((a for a in self if a.profile_id == str(path)), None)

    home, instance = str(RUBY_HOME), "fixture"
    store = TicketStore(instance, frozenset({home}))
    monkeypatch.setattr(gated.state, "gateway_runner", types.SimpleNamespace(
        _draining=False, session_ticket_store=store,
        session_authorities=Registry([types.SimpleNamespace(instance_id=instance, profile_id=home)]),
        session_runtime_descriptor={"state": "ready", "instance_id": instance,
                                    "served_profiles": [{"profile_id": home, "home": home}]}), raising=False)

    async def daemon(scope, receive, send):   # the gateway records the socket peer before any middleware
        await gated({**scope, "hermes.gateway_socket_peer": ("127.0.0.1", 41001)}, receive, send)

    return Surface(TestClient(daemon, base_url=ORIGIN), lambda: {
        HEADER: store.mint(profile_id=home, subject="auth:v1:owner", purpose="native-http")})


def _setup(desktop, *, owner=OWNER):
    """Turn Spaces on, enroll ``owner`` and let the desktop make one Space with one entry (revision 2)."""
    assert _cli("enable")["enabled"] is True
    if owner:
        assert _cli("owner", *owner) == {"ok": True, "enrolled": True}
    sid = desktop.apply("describe", text=TEXT)["id"]
    keys = {f["type"]: f["key"] for f in desktop.show(sid)["definition"]["fields"]}
    values = {keys["text"]: CANARY, keys["enum"]: "New", keys["money"]: 125050}
    assert desktop.apply("add", id=sid, rev=1, values=values) == {"ok": True, "id": sid, "rev": 2}
    return sid, desktop.show(sid)["rows"][0]["id"], keys


def _every_request(sid, row, key):
    return {"status": {}, "list": {}, "show": {"id": sid}, "export": {"id": sid},
            "preview": {"change": {"kind": "update", "id": sid, "rev": 2, "row": row, "values": {key: "Won"}}},
            "confirm": {"token": "t" * 43}, "cancel": {"token": "t" * 43}}




def test_chat_to_owner_to_desktop(browser, desktop):
    """A handoff locates a request. It does not stand in for sign-in or confirm it."""
    _cli("enable")
    chat = _chat
    path = WS / "controls" / "spaces_chat.json"
    try:
        question = chat("I want to make a space about tech news", "https://ruby.example:9443")
        assert len(question["choices"]) == 4 and not question["url"], question
        card = chat(next(label for label in question["choices"] if "AI and startups" in label))
        assert card["url"].startswith("https://ruby.example:9443/mobile#request="), card
        ticket = card["url"].split("=")[-1]
        assert browser.ask("assistant", ticket=ticket)[1] == "not_enrolled"
        _cli("owner", *OWNER)  # changing owners invalidates old suggestions
        card = chat(next(label for label in question["choices"] if "AI and startups" in label))
        ticket = card["url"].split("=")[-1]
        assert isinstance(browser.ask("assistant", ticket=ticket, intent={}), tuple)
        answer = browser.ask("assistant", ticket=ticket)
        assert isinstance(answer, dict), answer
        review = answer["result"]["review"]
        assert isinstance(browser.ask("assistant", ticket=ticket), tuple)
        assert not desktop.ask("list")["spaces"]
        sid = browser.ask("confirm", token=review["token"])["id"]
        feed = desktop.ask("news", id=sid, action="read")["result"]
        assert feed["focus"] == "ai_startups" and not feed["daily"] and not feed["brief"]
        queued = browser.ask("news", id=sid, action="refresh", version=feed["version"])["result"]
        assert queued["pending"] and not queued["brief"]
        assert desktop.ask("news", id=sid, action="refresh", version=feed["version"])[1] == "stale"
        for _ in range(2):
            link = chat("Open Tech News")
            assert link["url"] == "https://ruby.example:9443/mobile#tech-news", link
            opened = browser.ask("assistant", intent={"action": "open", "target": "Tech News"})
            assert opened["result"] == {"type": "open", "id": sid}
        settings = dict(id=sid, action="settings_preview", version=queued["version"], daily=False, brief=False,
                        focus="ai_only", zone="America/New_York")
        for unsafe in [[False], ["x"], ["test"] * 9, ["https://example.org"]]:
            assert isinstance(browser.ask("news", **settings, interests=unsafe), tuple)
        topics = ["local models", "iOS"]
        assert isinstance(browser.ask("news", **dict(settings, action="settings")), tuple)
        review = browser.ask("news", **settings, interests=topics)["result"]
        assert set(review) == {"version", "token", "settings"} and review["settings"]["interests"] == topics
        updated = browser.ask("news", id=sid, action="settings_confirm", token=review["token"])["result"]
        assert not updated["pending"]
        assert updated["focus"] == "ai_only" and updated["zone_set"] and updated["interests"] == topics
        assert desktop.ask("news", id=sid, action="read")["result"] == updated
        assert desktop.ask("news", **settings, interests=[])[1] == "stale"
        settings["version"] = updated["version"]
        review = desktop.ask("news", **settings)["result"]
        assert review["settings"]["interests"] == topics
        kept = desktop.ask("news", id=sid, action="settings_confirm", token=review["token"])["result"]
        assert kept["interests"] == topics
        assert "local models" not in str(chat("Open Tech News"))
        sid = desktop.apply("describe", text="a subscription tracker")["id"]
        for rev, (msg, cents) in enumerate((("Add Netflix at $24.99 a month to Subscriptions", 2499),
                                            ("Change Netflix to $29.99 in Subscriptions", 2999)), 1):
            offer = chat(msg)
            assert offer["url"], offer
            step = browser.ask("assistant", ticket=offer["url"].split("=")[-1])
            # "Subscriptions" is not the exact title: choose the intended tracker, never guess.
            assert isinstance(step, dict) and step["result"]["type"] == "choose", step
            matches = [c for c in step["result"]["choices"] if c["intent"]["target"] == "Subscription tracker"]
            assert len(matches) == 1, step
            step = browser.ask("assistant", intent=matches[0]["intent"])
            assert isinstance(step, dict) and step["result"]["type"] == "review", step
            assert desktop.show(sid)["rev"] == rev
            assert browser.ask("confirm", token=step["result"]["review"]["token"])["id"] == sid
            rows = desktop.show(sid)["rows"]
            assert len(rows) == 1 and rows[0]["values"]["cost"] == cents
        assert "Netflix" not in str(chat("show my subscriptions"))
    finally:
        path.unlink(missing_ok=True)


@pytest.mark.skipif(not (CORE / "ruby/spaces/links.py").is_file(), reason="this Core has no `links` command")
def test_the_link_from_local_setup_works_on_this_dashboard(browser):
    """Local setup, chat, sign-in, review: every address is the one Ruby made, none is put together here."""
    _cli("enable")
    _cli("owner", *OWNER)
    try:
        assert _cli("links", "set", "--origin", ORIGIN, "--trust-private-origin", "--share-host-with-chat",
                    "--verified-browser")["ok"] is True
        url = _chat("Create a subscription tracker")["url"]
        page, ticket = url.split("#request=")
        assert page == ORIGIN + PAGE_URL and len(ticket) == 32
        for address in (page, page):
            assert browser.raw("GET", address).status_code == 200
        review = browser.ask("assistant", ticket=ticket)["result"]["review"]
        assert browser.ask("assistant", ticket=ticket)[0] == 409   # once only
        sid = browser.ask("confirm", token=review["token"])["id"]
        assert [s["id"] for s in browser.ask("list")["spaces"]] == [sid]
        for _ in range(2):
            assert _chat("Open Tech News")["url"] == page + "#tech-news"
    finally:
        _cli("links", "remove")
    assert not _chat("Open Tech News")["url"]


def _lose(how, browser, monkeypatch):
    """Take access away as ``how`` says. Returns the refusal to expect and what gives access back."""
    from tests.hermes_cli.test_dashboard_auth_middleware import _complete_stub_login
    if how == "signed out":
        browser.client.cookies.clear()
        time.sleep(1.1)   # the stub login makes the same token twice within one second
        return 401, lambda: _complete_stub_login(browser.client)
    if how == "other owner":
        _cli("owner", *OWNER[:-1], "someone-else")
        return (403, "not_enrolled"), lambda: _cli("owner", *OWNER)
    if how == "off":
        _cli("disable")
        return (409, "disabled"), lambda: _cli("enable")
    if how == "hold":
        # Use the real operator commands. Unlinking HOLD by hand bypasses review invalidation.
        def pause(command):
            assert RUBY_HOME.parts[-2:] == ("profiles", "ruby")
            result = subprocess.run([sys.executable, "-B", str(CORE / "rubyctl.py"), command,
                                     "--hermes-home", str(RUBY_HOME.parent.parent)], capture_output=True,
                                    timeout=60, stdin=subprocess.DEVNULL, env=_api()._child_env(RUBY_HOME))
            assert result.returncode == 0, result.stdout + result.stderr
            assert (WS / "HOLD").exists() == (command == "hold")
        pause("hold")
        return (409, "held"), lambda: pause("unhold")
    assert how == "dashboard restarted"   # its key is new, so every login is a new session to Ruby
    monkeypatch.setattr(_api(), "_spaces_key", b"r" * 32)
    return None, lambda: None


@pytest.mark.parametrize("how", ["signed out", "other owner", "off", "hold", "dashboard restarted"])
def test_lost_access_ends_reviews_and_news_requests(browser, monkeypatch, how):
    """News and chat requests under every way to lose access: refused, and nothing waiting is revived afterwards."""
    _cli("enable")
    _cli("owner", *OWNER)
    path = WS / "controls" / "spaces_chat.json"
    try:
        make = browser.ask("assistant", intent={"action": "news", "focus": "top"})["result"]["review"]
        sid = browser.ask("confirm", token=make["token"])["id"]
        feed = browser.ask("news", id=sid, action="read")["result"]
        unused = _chat("Create a subscription tracker", "https://ruby.example:9443")["url"].split("=")[-1]
        shown = browser.ask("assistant", intent={"action": "create", "text": "a subscription tracker"})
        token = shown["result"]["review"]["token"]
        requests = {"read": {"action": "read"}, "refresh": {"action": "refresh", "version": feed["version"]},
                    "settings": {"action": "settings_preview", "version": feed["version"], "daily": True, "brief": True,
                                 "focus": "ai_only", "zone": "UTC"}}
        review = browser.ask("news", id=sid, **requests["settings"])["result"]
        requests["confirm"] = {"action": "settings_confirm", "token": review["token"]}
        refusal, restore = _lose(how, browser, monkeypatch)
        try:
            if refusal:
                every = [("news", {"id": sid, **args}) for args in requests.values()]
                every += [("assistant", {"ticket": unused}), ("confirm", {"token": token}),
                          ("assistant", {"intent": {"action": "open", "target": "Tech News"}})]
                for op, args in every:
                    if refusal == 401:
                        r = browser.raw("POST", REQUEST_URL, json={"op": op, **args})
                        assert r.status_code == 401 and "Tech News" not in r.text, (op, args)
                    else:
                        assert browser.ask(op, **args) == refusal, (op, args)
        finally:
            restore()
        assert browser.ask("news", id=sid, **requests["confirm"]) == (409, "unknown_token")
        assert browser.ask("confirm", token=token) == (409, "unknown_token")
        assert browser.ask("news", id=sid, action="read")["result"] == feed
        assert [s["id"] for s in browser.ask("list")["spaces"]] == [sid]
        # A request nobody opened is only a proposal. It survives a new sign-in, not a withdrawn permission.
        again = browser.ask("assistant", ticket=unused)
        assert isinstance(again, dict) is (how in ("signed out", "dashboard restarted")), again
    finally:
        path.unlink(missing_ok=True)


@pytest.mark.skipif(sys.platform != "darwin", reason="first use is currently supported on macOS")
def test_first_space_without_terminal(desktop, browser):
    """Local first use through the mounted host: no operator setup, enrollment or external effects."""
    status = desktop.ask("status")
    assert status.get("first_use") is True and status["enabled"] is False, status
    assert not (WS / "spaces" / "state.sqlite3").exists()
    words = "Help me track my subscriptions"
    draft = subprocess.run([sys.executable, "-IB", "-c",
                            "import sys; sys.path.insert(0,sys.argv[1]); from ruby.spaces.session import draft_tool; "
                            "print(draft_tool({'request':sys.argv[2]}))", str(RUBY_HOME / "scripts"), words],
                           env=_api()._child_env(RUBY_HOME), capture_output=True, check=True, timeout=30)
    copied = json.loads(draft.stdout)["message"].split("```")[1].strip()
    assert copied == words
    change = {"kind": "describe", "text": copied}
    assert isinstance(browser.ask("first_preview", change=change), tuple)
    abandoned = desktop.ask("first_preview", change=change)
    assert abandoned["change"]["kind"] == "create"
    assert desktop.ask("first_cancel", token=abandoned["token"])["ok"]
    assert isinstance(desktop.ask("first_confirm", token=abandoned["token"]), tuple)
    assert not (WS / "spaces" / "state.sqlite3").exists()
    review = desktop.ask("first_preview", change=change)
    assert isinstance(browser.ask("first_confirm", token=review["token"]), tuple)
    assert not (WS / "spaces" / "state.sqlite3").exists()
    # A refused attempt may invalidate a ticket. Always review again before confirming.
    review = desktop.ask("first_preview", change=change)
    created = desktop.ask("first_confirm", token=review["token"])
    assert created["rev"] == 1 and desktop.ask("status")["enabled"]
    assert desktop.show(created["id"])["definition"] == review["change"]["definition"]
    assert isinstance(desktop.ask("first_confirm", token=review["token"]), tuple)
    assert [row["id"] for row in desktop.ask("list")["spaces"]] == [created["id"]]
    assert browser.ask("list")[1] == "not_enrolled"
    assert not (WS / "controls" / "spaces_chat.json").exists()
    assert not (WS / "spaces" / "news" / "news.sqlite3").exists()
    assert _cli("disable")["enabled"] is False
    assert not desktop.ask("status").get("first_use")
    assert isinstance(desktop.ask("first_preview", change=change), tuple)


def test_desktop_create_browser_edit_desktop_reread(desktop, browser):
    assert desktop.ask("status")["enabled"] is False and desktop.ask("list") == (409, "disabled")
    assert not (WS / "spaces").exists()   # asking never sets anything up
    _cli("enable")
    _cli("owner", *OWNER)

    # Desktop: words become a reviewed layout, and nothing exists before the confirmation.
    review = desktop.preview("describe", text=TEXT)
    definition = review["change"]["definition"]
    fields = {f["type"]: f for f in definition["fields"]}
    assert review["change"]["kind"] == "create" and set(fields) == {"text", "enum", "money", "date"}
    assert fields["enum"]["options"] == ["New", "Talking", "Won", "Lost"]
    assert desktop.ask("list")["spaces"] == []
    made = desktop.ask("confirm", token=review["token"])
    sid, (name, stage, value, due) = made["id"], (fields[t]["key"] for t in ("text", "enum", "money", "date"))
    assert made["rev"] == 1
    desktop.apply("add", id=sid, rev=1, values={name: CANARY, stage: "New", value: 125050})
    before = desktop.show(sid)
    assert before["definition"] == definition and before["rev"] == 2
    assert [r["values"] for r in before["rows"]] == [{name: CANARY, stage: "New", value: 125050}]

    # Browser: the shipped page and script, then the same Space, then two reviewed edits.
    assert browser.raw("GET", PAGE_URL).status_code == 200
    assert browser.raw("GET", ASSET_URL).content == (
        Path(__file__).resolve().parents[1] / "dashboard/spaces_mobile.js").read_bytes()
    assert [s["id"] for s in browser.ask("list")["spaces"]] == [sid]
    assert browser.show(sid) == before
    row = before["rows"][0]["id"]
    edit = browser.preview("update", id=sid, rev=2, row=row, values={stage: "Won", due: "2027-01-15"})
    assert "Won" in edit["summary"] and "New" in edit["summary"]
    assert desktop.show(sid) == before   # a review changes nothing
    assert browser.ask("confirm", token=edit["token"]) == {"ok": True, "id": sid, "rev": 3}
    wider = {**definition, "title": "Client work",
             "fields": [*definition["fields"], {"key": "remarks", "label": "Remarks", "type": "note"}]}
    assert browser.apply("revise", id=sid, rev=3, definition=wider)["rev"] == 4

    # Desktop and the operator read exactly what the browser saved.
    after = desktop.show(sid)
    assert (after["title"], after["rev"], after["total"], after["definition"]) == ("Client work", 4, 1, wider)
    assert after["rows"] == [{"id": row, "values": {name: CANARY, stage: "Won", value: 125050, due: "2027-01-15"}}]
    assert browser.show(sid) == after == _cli("show", "--id", sid)["space"]
    assert browser.ask("confirm", token=edit["token"]) == (409, "already_applied")
    assert desktop.show(sid) == after


def test_who_is_refused(desktop, signed_out):
    from tests.hermes_cli.test_dashboard_auth_middleware import _complete_stub_login
    sid, row, keys = _setup(desktop, owner=None)
    before, requests = desktop.show(sid), _every_request(sid, row, keys["enum"])
    browser = signed_out
    for op, args in requests.items():
        r = browser.raw("GET", STATUS_URL) if op == "status" else browser.raw(
            "POST", REQUEST_URL, json={"op": op, **args})
        assert r.status_code == 401 and CANARY not in r.text, op

    _complete_stub_login(browser.client)   # a real login that nobody enrolled, then one that is not the owner's
    for other in (None, ("--provider", "stub", "--org-id", "stub-org-1", "--user-id", "someone-else"),
                  ("--provider", "stub", "--org-id", "another-org", "--user-id", "stub-user-1")):
        if other:
            _cli("owner", *other)
        for op, args in requests.items():
            assert browser.ask(op, **args) == (403, "not_enrolled"), (other, op)

    _cli("owner", *OWNER)
    assert browser.show(sid) == before
    for origin in ("https://evil.example", "null"):
        r = browser.client.post(REQUEST_URL, json={"op": "show", "id": sid}, headers={"Origin": origin})
        assert r.status_code == 403 and CANARY not in r.text
    for op in ("enable", "disable", "owner", "grant", "revoke", "tick"):   # set up locally, never over HTTP
        assert browser.ask(op)[0] == desktop.ask(op)[0] == 400

    # A review belongs to the surface that asked for it. Presented elsewhere it is used up, not applied.
    token = desktop.preview("archive", id=sid, rev=2)["token"]
    assert browser.ask("confirm", token=token) == (409, "unknown_token")
    assert desktop.ask("confirm", token=token) == (409, "unknown_token")
    assert desktop.show(sid) == before


def test_a_stale_browser_edit_changes_nothing(desktop, browser):
    sid, row, keys = _setup(desktop)
    stage = keys["enum"]
    edit = {"id": sid, "rev": 2, "row": row, "values": {stage: "Lost"}}
    token = browser.preview("update", **edit)["token"]
    assert desktop.apply("update", id=sid, rev=2, row=row, values={stage: "Won"})["rev"] == 3
    current = desktop.show(sid)
    assert browser.ask("confirm", token=token) == (409, "stale")
    assert browser.ask("confirm", token=token) == (409, "unknown_token")   # used up
    assert browser.preview("update", **edit) == (409, "stale")
    assert desktop.show(sid) == browser.show(sid) == current and current["rows"][0]["values"][stage] == "Won"
    assert browser.apply("update", **{**edit, "rev": current["rev"]})["rev"] == 4   # after a fresh look
    assert desktop.show(sid)["rows"][0]["values"][stage] == "Lost"


def test_revoking_the_browser_and_turning_spaces_off(desktop, browser):
    sid, row, keys = _setup(desktop)
    stage, requests = keys["enum"], _every_request(sid, row, keys["enum"])
    before = browser.show(sid)
    waiting = browser.preview("update", id=sid, rev=2, row=row, values={stage: "Lost"})["token"]

    assert _cli("owner", "--clear") == {"ok": True, "enrolled": False}
    for op, args in {**requests, "confirm": {"token": waiting}}.items():   # the same login, still signed in
        assert browser.ask(op, **args) == (403, "not_enrolled"), op
    assert desktop.show(sid) == before   # the desktop does not depend on the browser's enrollment

    _cli("owner", *OWNER)
    assert browser.ask("confirm", token=waiting) == (409, "unknown_token")   # not revived by enrolling again
    assert browser.show(sid) == before
    waiting = {s: s.preview("update", id=sid, rev=2, row=row, values={stage: "Lost"})["token"]
               for s in (browser, desktop)}
    assert _cli("disable")["enabled"] is False
    for surface, token in waiting.items():
        assert surface.ask("status")["enabled"] is False
        for op, args in {**requests, "confirm": {"token": token}}.items():
            assert op == "status" or surface.ask(op, **args) == (409, "disabled"), op
    _cli("enable")
    for surface, token in waiting.items():
        assert surface.ask("confirm", token=token) == (409, "unknown_token")
        assert surface.show(sid) == before   # the entries were kept


def test_changed_ruby_code_is_not_run_for_either_surface(desktop, browser, spaces, tmp_path):
    sid, _, _ = _setup(desktop)
    before, copy = desktop.show(sid), tmp_path / "core"
    for rel in _api().SPACES_TRUST:
        (copy / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CORE / rel, copy / rel)
    spaces.write_text(json.dumps({"repo": str(copy), "profile": "ruby"}))
    assert desktop.show(sid) == browser.show(sid) == before   # the pinned closure alone is enough
    with open(copy / "ruby/spaces/service.py", "a") as f:
        f.write("# changed\n")
    for surface in (desktop, browser):
        assert surface.ask("show", id=sid) == (409, "contract_mismatch")
