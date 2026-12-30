"""Phase 1 backend tests: GET/POST /checkin-mode through the real authenticated Hermes host."""
from __future__ import annotations

URL = "/api/plugins/ruby-controls/checkin-mode"


def test_checkin_mode_auth_and_roundtrip(host):
    client, auth = host
    # Unauthenticated requests rejected
    assert client.get(URL).status_code == 401
    assert client.post(URL, json={}).status_code == 401

    # Initial state defaults to strict / 320 / off
    r = client.get(URL, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["contract"] == "ruby-checkin-mode/v1"
    assert body["checkins"] == {"prose_mode": "strict", "max_chars": 320, "multi_item": "off"}

    # Update prose_mode -> model_first
    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "prose_mode", "value": "model_first"})
    assert r.status_code == 200
    assert r.json()["checkins"] == {"prose_mode": "model_first", "max_chars": 320, "multi_item": "off"}

    # Update max_chars -> 600
    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "max_chars", "value": 600})
    assert r.status_code == 200
    assert r.json()["checkins"] == {"prose_mode": "model_first", "max_chars": 600, "multi_item": "off"}

    # Update multi_item -> on
    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "multi_item", "value": "on"})
    assert r.status_code == 200
    assert r.json()["checkins"] == {"prose_mode": "model_first", "max_chars": 600, "multi_item": "on"}

    # GET reflects persisted changes
    r = client.get(URL, headers=auth)
    assert r.status_code == 200
    assert r.json()["checkins"] == {"prose_mode": "model_first", "max_chars": 600, "multi_item": "on"}

    # Invalid payloads rejected
    for bad in (
        {"target_profile": "ruby", "key": "prose_mode", "value": "yolo"},
        {"target_profile": "ruby", "key": "max_chars", "value": 500},
        {"target_profile": "ruby", "key": "max_chars", "value": "600"},
        {"target_profile": "ruby", "key": "unknown", "value": "on"},
        {"target_profile": "other", "key": "prose_mode", "value": "strict"},
    ):
        resp = client.post(URL, headers=auth, json=bad)
        assert resp.status_code in (400, 403)
