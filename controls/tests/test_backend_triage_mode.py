"""Backend host tests: GET/POST /triage-mode through the real authenticated Hermes host."""
from __future__ import annotations

URL = "/api/plugins/ruby-controls/triage-mode"


def test_triage_mode_auth_and_roundtrip(host):
    client, auth = host
    assert client.get(URL).status_code == 401
    assert client.post(URL, json={}).status_code == 401

    r = client.get(URL, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["contract"] == "ruby-triage-mode/v1"
    assert body["triage"] == {
        "mode": "off", "threshold": 0.20, "endpoint": "127.0.0.1:31825", "fail_open": "on",
    }

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "mode", "value": "glide9_triage"})
    assert r.status_code == 200 and r.json()["triage"]["mode"] == "glide9_triage"

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "threshold", "value": 0.15})
    assert r.status_code == 200 and r.json()["triage"]["threshold"] == 0.15

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "endpoint", "value": "10.0.0.2:31825"})
    assert r.status_code == 200 and r.json()["triage"]["endpoint"] == "10.0.0.2:31825"

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "fail_open", "value": "off"})
    assert r.status_code == 200 and r.json()["triage"]["fail_open"] == "off"

    for bad in (
        {"target_profile": "ruby", "key": "mode", "value": "cloud"},
        {"target_profile": "ruby", "key": "threshold", "value": 0.95},
        {"target_profile": "ruby", "key": "endpoint", "value": "example.com:8080"},
        {"target_profile": "other", "key": "mode", "value": "off"},
    ):
        resp = client.post(URL, headers=auth, json=bad)
        assert resp.status_code in (400, 403)
