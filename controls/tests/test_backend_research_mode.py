"""Phase 2 backend tests: GET/POST /research-mode through the real authenticated Hermes host."""
from __future__ import annotations

URL = "/api/plugins/ruby-controls/research-mode"


def test_research_mode_auth_and_roundtrip(host):
    client, auth = host
    assert client.get(URL).status_code == 401
    assert client.post(URL, json={}).status_code == 401

    r = client.get(URL, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["contract"] == "ruby-research-mode/v1"
    assert body["research"] == {
        "mode": "off", "sources": ["web"], "daily_runs": 3, "max_budget_usd": 1.0, "auto_deliver": "off"
    }
    assert body["jobs"] == []

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "mode", "value": "offer_only"})
    assert r.status_code == 200
    assert r.json()["research"]["mode"] == "offer_only"

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "sources", "value": ["web", "local_docs"]})
    assert r.status_code == 200
    assert r.json()["research"]["sources"] == ["web", "local_docs"]

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "daily_runs", "value": 5})
    assert r.status_code == 200
    assert r.json()["research"]["daily_runs"] == 5

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "max_budget_usd", "value": 2.5})
    assert r.status_code == 200
    assert r.json()["research"]["max_budget_usd"] == 2.5

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "auto_deliver", "value": "on"})
    assert r.status_code == 200
    assert r.json()["research"]["auto_deliver"] == "on"

    for bad in (
        {"target_profile": "ruby", "key": "mode", "value": "yolo"},
        {"target_profile": "ruby", "key": "sources", "value": []},
        {"target_profile": "ruby", "key": "sources", "value": ["shell"]},
        {"target_profile": "ruby", "key": "daily_runs", "value": 25},
        {"target_profile": "ruby", "key": "max_budget_usd", "value": 50.0},
        {"target_profile": "other", "key": "mode", "value": "off"},
    ):
        resp = client.post(URL, headers=auth, json=bad)
        assert resp.status_code in (400, 403)
