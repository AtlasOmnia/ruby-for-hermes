"""Goal check at entry (Ruby's "goal help") through the real host route POST ``/goals/check`` and Ruby's real entry
``ruby_goal_check.py``: off by default, one read by a stand-in model on a loopback port this test opens, its own time
limit, and nothing saved. Invented goals only."""
from __future__ import annotations

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import RUBY_HOME
from test_backend_v5_ideas import BASE, BRIDGE, WS, _plugin, _state, swap  # noqa: F401

ENTRY = RUBY_HOME / "scripts" / "ruby_goal_check.py"
SWITCH = WS / "controls" / "goal_help.json"
ROUTER = WS / "router.json"
MODEL = "daily/test-model"

pytestmark = pytest.mark.skipif(not ENTRY.exists() or not BRIDGE.exists(),
                                reason="the candidate Ruby has no goal check entry (or no v5 entry beside it)")


class _Model(BaseHTTPRequestHandler):
    answer: dict = {}
    posts: list = []

    def _send(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):  # noqa: N802
        self._send({"object": "list", "data": [{"id": MODEL, "object": "model", "status": {"value": "loaded"}}]}
                   if self.path.endswith("/models") else [{"id": 0, "is_processing": False}])

    def do_POST(self):  # noqa: N802
        type(self).posts.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self._send({"model": MODEL, "usage": {"prompt_tokens": 600, "completion_tokens": 40},
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": json.dumps(type(self).answer)}}]})

    def log_message(self, *a):
        pass


@pytest.fixture
def model():
    """A stand-in model server and Ruby's ``router.json`` pointing at it; the switch stays off unless a test turns it on."""
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Model)
    _Model.answer, _Model.posts = {"verdict": "clear", "title": "", "target": None, "questions": []}, []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ROUTER.write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL, "base_url": f"http://127.0.0.1:{srv.server_port}"}))
    yield _Model
    srv.shutdown()
    srv.server_close()
    ROUTER.unlink(missing_ok=True)
    SWITCH.unlink(missing_ok=True)


def turn_on():
    SWITCH.parent.mkdir(exist_ok=True)
    SWITCH.write_text(json.dumps({"schema": "ruby-goal-help/v1", "check": "on", "fact": "off", "offers": "off"}))


def check(client, auth, **body):
    return client.post(f"{BASE}/goals/check", headers=auth, json={"target_profile": "ruby", **body})


def test_off_by_default_nothing_is_shown_and_no_model_is_called(host, model):
    client, auth = host
    model.answer = {"verdict": "ask", "title": "", "target": None, "questions": ["How much?"]}
    r = check(client, auth, title="read more books")
    assert r.status_code == 200 and r.json() == {"ok": True, "check": None}
    assert model.posts == []
    assert "check" not in _state(client, auth)["v5"]["status"]["goals"]      # /v5/state reads as it did before


def test_on_a_wording_and_a_question_reach_the_page_and_nothing_is_saved(host, model):
    client, auth = host
    turn_on()
    goals = _state(client, auth)["v5"]["status"]["goals"]
    assert goals["check"] == "on"
    intents = len(_plugin()._intents)
    model.answer = {"verdict": "rewrite", "title": "Save $3,200 for a used piano", "target": "2027-08-31", "questions": []}
    r = check(client, auth, title="save 3200 dollars, used piano, by August 31 2027", why="For the school hall", target="")
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "check": {"verdict": "rewrite", "title": "Save $3,200 for a used piano", "target": "2027-08-31"}}
    sent = json.loads(model.posts[-1]["messages"][-1]["content"])
    assert sent["goal"] == "save 3200 dollars, used piano, by August 31 2027" and sent["finish_by"] is None
    model.answer = {"verdict": "ask", "title": "", "target": None, "questions": ["How many books, and by which date?"]}
    assert check(client, auth, title="read more books").json()["check"] == {"verdict": "ask", "questions": ["How many books, and by which date?"]}
    model.answer = {"verdict": "rewrite", "title": "Read 24 books", "target": None, "questions": []}     # an invented figure
    shown = check(client, auth, title="read more books").json()["check"]
    assert shown["verdict"] == "ask" and "10" not in json.dumps(shown)
    model.answer = {"verdict": "clear", "title": "", "target": None, "questions": []}
    assert check(client, auth, title="Run a 10k race", target="2027-05-01").json() == {"ok": True, "check": None}
    after = _state(client, auth)["v5"]["status"]["goals"]
    assert after["revision"] == goals["revision"] and after.get("goals") == goals.get("goals")
    assert len(_plugin()._intents) == intents                                  # a check mints no approval


def test_a_model_that_is_gone_shows_nothing_and_does_not_fail(host, model):
    client, auth = host
    turn_on()
    ROUTER.write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL, "base_url": "http://127.0.0.1:9", "connect_timeout_s": 0.5}))
    r = check(client, auth, title="read more books")
    assert r.status_code == 200 and r.json() == {"ok": True, "check": None}
    ROUTER.unlink()
    assert check(client, auth, title="read more books").json() == {"ok": True, "check": None}


def test_wrong_profile_unknown_field_and_missing_entry_are_refused(host, model, swap):  # noqa: F811
    client, auth = host
    turn_on()
    for body, status, code in (({"target_profile": "assistant", "title": "x"}, 403, "wrong_profile"),
                               ({"target_profile": "ruby", "title": "x", "op": {"op": "create"}}, 400, "invalid:field"),
                               ({"target_profile": "ruby", "title": 7}, 400, "invalid:field")):
        r = client.post(f"{BASE}/goals/check", headers=auth, json=body)
        assert (r.status_code, r.json()["code"]) == (status, code), r.text
    assert client.post(f"{BASE}/goals/check", json={"target_profile": "ruby", "title": "x"}).status_code in (401, 403)
    swap(ENTRY, None)
    r = check(client, auth, title="read more books")
    assert (r.status_code, r.json()["code"]) == (501, "needs_goal_check")
    assert model.posts == []


def test_its_own_time_limit_and_the_other_routes_keep_theirs(host, model, monkeypatch):
    client, auth = host
    turn_on()
    plugin = _plugin()
    assert plugin.GOAL_CHECK_TIMEOUT_S == 60.0 and plugin.RUBY_TIMEOUT_S == 20.0
    seen = []
    real = subprocess.run

    def run(argv, **kw):
        seen.append((argv[-2].rsplit("/", 1)[-1], kw.get("timeout")))
        return real(argv, **kw)
    monkeypatch.setattr(plugin.subprocess, "run", run)
    assert check(client, auth, title="read more books").status_code == 200
    _state(client, auth)
    assert ("ruby_goal_check.py", 60.0) in seen
    assert {t for name, t in seen if name != "ruby_goal_check.py"} == {20.0}
    monkeypatch.setattr(plugin, "GOAL_CHECK_TIMEOUT_S", 0.01)                  # the entry cannot answer in time
    r = check(client, auth, title="read more books")
    assert (r.status_code, r.json()) == (503, {"ok": False, "code": "ruby_unavailable"})
