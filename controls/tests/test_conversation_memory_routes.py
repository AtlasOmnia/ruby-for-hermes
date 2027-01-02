"""Real host gate, request binding and persistence, using only the runner's throwaway profiles."""
from concurrent.futures import ThreadPoolExecutor

import pytest
import yaml
from fastapi.testclient import TestClient

from conftest import RUBY_HOME

URL = "/api/plugins/ruby-controls/conversation-memory"


@pytest.fixture
def panel(host, ruby_ws):
    path = RUBY_HOME / "config.yaml"
    original = path.read_bytes()
    try:
        config = yaml.safe_load(original)
        config.update(model={"default": "unit-model", "provider": "custom:unit", "context_length": 98304},
                      providers={"custom:unit": {"base_url": "http://127.0.0.1:9/v1", "context_length": 131072,
                                                 "models": {"unit-model": {"context_length": 131072}}}},
                      compression={"enabled": True, "threshold": 0.9, "threshold_tokens": 71680},
                      unrelated="CONTROL_CANARY")
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        client = TestClient(host[0].app, client=("127.0.0.1", 45678), headers=dict(host[1]))
        yield client, path
    finally:
        path.write_bytes(original)


def test_conversation_memory_refuses_changed_helper(panel):
    client, path = panel
    script = RUBY_HOME / "scripts/ruby/conversation_memory.py"
    original, before = script.read_bytes(), path.read_bytes()
    try:
        script.write_bytes(original + b"\n# changed\n")
        assert client.get(URL).status_code == 404
        assert client.post(URL + "/preview", json={"mode": "standard", "revision": "old"}).status_code == 400
        assert path.read_bytes() == before
    finally:
        script.write_bytes(original)


def _state(client):
    response = client.get(URL)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert "CONTROL_CANARY" not in response.text
    body = response.json()
    assert body["ok"] and body["contract"] == "ruby-context/v1"
    return body


def _preview(client):
    status = _state(client)
    request = {"revision": status["revision"], "mode": "standard"}
    review = client.post(URL + "/preview", json=request)
    assert review.status_code == 200, review.text
    assert review.json()["window"] == 65536 and review.json()["threshold"] == 49152
    return {"review": review.json()["review"]}


def test_conversation_memory_review_and_exact_write(panel):
    client, path = panel
    start = path.read_bytes()
    state = _state(client)
    assert (state["window"], state["threshold"], state["capacity"]) == (98304, 71680, 131072)
    assert "deep" not in {o["mode"] for o in state["options"]}
    review = _preview(client)
    assert path.read_bytes() == start
    reply = client.post(URL + "/confirm", json=review)
    assert reply.status_code == 200 and reply.json()["window"] == 65536, reply.text
    expected = yaml.safe_load(start)
    expected["model"]["context_length"] = 65536
    expected["compression"]["threshold_tokens"] = 49152
    assert yaml.safe_load(path.read_bytes()) == expected
    assert client.post(URL + "/confirm", json=review).status_code == 409
    assert _state(client)["threshold"] == 49152


def test_conversation_memory_access_and_stale(panel):
    client, path = panel
    start = path.read_bytes()
    state = _state(client)
    for headers in ({"Origin": "https://other.example"}, {"X-Forwarded-For": "127.0.0.1"},
                    {"X-Forwarded-Proto": "https"}, {"X-Forwarded-Host": "proxy.example"},
                    {"X-Real-IP": "192.0.2.7"}, {"Cookie": "test=1"}, {"Sec-Fetch-Site": "none"}):
        assert client.get(URL, headers=headers).status_code == 403
    for data in ({"mode": "custom", "window": True, "threshold": 8192}, {"mode": "deep"},
                 {"mode": "standard", "target_profile": "other"}, {"mode": "custom", "window": 500000, "threshold": 60000}):
        assert client.post(URL + "/preview", json={"revision": state["revision"], **data}).status_code >= 400
    review = _preview(client)
    assert client.post(URL + "/confirm", json={**review, "window": 90000}).status_code == 400
    assert path.read_bytes() == start
    changed = start.replace(b"CONTROL_CANARY", b"OTHER_CANARY")
    path.write_bytes(changed)
    assert client.post(URL + "/confirm", json=review).status_code == 409
    assert path.read_bytes() == changed


def test_conversation_memory_only_one_confirmation(panel):
    client, path = panel
    review = _preview(client)
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _: client.post(URL + "/confirm", json=review).status_code, range(2))) == [200, 409]


def test_conversation_memory_custom_route_and_automatic(panel):
    client, path = panel
    config = yaml.safe_load(path.read_bytes())
    model = config["model"]
    model.update(base_url="http://127.0.0.1:9/v1", api_mode="chat_completions")
    entry = config["providers"]["custom:unit"]
    entry.update(api=entry.pop("base_url"), transport="chat_completions", name="Unit Test", enabled=True,
                 default_model="unit-model", context_length=262144, models={"unit-model": {"context_length": 262144}})
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    state = _state(client)
    assert state["writable"] and state["minimum"] == 64000 and state["capacity"] == 262144, state
    assert state["mode"] == "balanced" and not any(o["mode"] == "light" for o in state["options"])
    for mode, size, cap in [("extended", 131072, 98304), ("custom", 131072, 80000),
                            ("automatic", 262144, None), ("balanced", 98304, 71680)]:
        doc = {"mode": mode, "revision": state["revision"]}
        if mode == "custom":
            doc.update(window=size, threshold=cap)
        before = path.read_bytes()
        review = client.post(URL + "/preview", json=doc).json()
        assert review["ok"] and review["window"] == size and before == path.read_bytes(), review
        assert cap is None or review["threshold"] == cap
        result = client.post(URL + "/confirm", json={"review": review["review"]}).json()
        state = _state(client)
        assert result["ok"] and state["window"] == size and state["threshold"] == review["threshold"]
        assert yaml.safe_load(path.read_bytes())["providers"] == config["providers"]
    assert yaml.safe_load(path.read_bytes()) == config


def test_conversation_memory_native_owner(panel, host, monkeypatch):
    import types
    gated = host[0].app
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

    async def daemon(scope, receive, send):
        await gated({**scope, "hermes.gateway_socket_peer": ("127.0.0.1", 41001)}, receive, send)

    def ticket():
        return {HEADER: store.mint(profile_id=home, subject="auth:v1:owner", purpose="native-http")}

    native = TestClient(daemon, base_url="http://127.0.0.1")
    state = native.get(URL, headers=ticket()).json()
    assert state.get("ok"), state
    offer = native.post(URL + "/preview", headers=ticket(), json={"mode": "standard", "revision": state["revision"]}).json()
    assert offer["ok"], offer
    review = {"review": offer["review"]}
    assert panel[0].post(URL + "/confirm", json=review).status_code == 409
    assert native.post(URL + "/confirm", headers=ticket(), json=review).json()["window"] == 65536
