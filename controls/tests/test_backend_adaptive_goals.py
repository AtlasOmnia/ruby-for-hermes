"""Phase 3 backend tests: GET/POST /adaptive-goals through the real authenticated Hermes host."""
from __future__ import annotations

URL = "/api/plugins/ruby-controls/adaptive-goals"


def test_adaptive_goals_auth_and_roundtrip(host):
    client, auth = host
    assert client.get(URL).status_code == 401
    assert client.post(URL, json={}).status_code == 401

    r = client.get(URL, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["contract"] == "ruby-adaptive-goals/v1"
    assert body["adaptive_goals"] == {
        "mode": "off", "max_exception_days": 7,
        "allow_difficulty_step_down": "on", "spawn_prep_work": "off",
    }

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "mode", "value": "suggest"})
    assert r.status_code == 200
    assert r.json()["adaptive_goals"]["mode"] == "suggest"

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "max_exception_days", "value": 5})
    assert r.status_code == 200
    assert r.json()["adaptive_goals"]["max_exception_days"] == 5

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "spawn_prep_work", "value": "on"})
    assert r.status_code == 200
    assert r.json()["adaptive_goals"]["spawn_prep_work"] == "on"

    for bad in (
        {"target_profile": "ruby", "key": "mode", "value": "yolo"},
        {"target_profile": "ruby", "key": "max_exception_days", "value": 30},
        {"target_profile": "ruby", "key": "spawn_prep_work", "value": "maybe"},
        {"target_profile": "other", "key": "mode", "value": "off"},
    ):
        resp = client.post(URL, headers=auth, json=bad)
        assert resp.status_code in (400, 403)
