"""Phase 4 backend tests: GET/POST /autonomy-mode through the real authenticated Hermes host."""
from __future__ import annotations

URL = "/api/plugins/ruby-controls/autonomy-mode"


def test_autonomy_mode_auth_and_roundtrip(host):
    client, auth = host
    assert client.get(URL).status_code == 401
    assert client.post(URL, json={}).status_code == 401

    r = client.get(URL, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["contract"] == "ruby-autonomy-mode/v1"
    assert body["autonomy"] == {
        "drafts": "off", "tasks_calendar": "off", "browser_legwork": "off",
        "opportunity_scans": "off", "scan_categories": ["bills_renewals"],
        "require_risk_review": "on",
    }

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "drafts", "value": "auto_draft"})
    assert r.status_code == 200
    assert r.json()["autonomy"]["drafts"] == "auto_draft"

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "tasks_calendar", "value": "act_with_undo"})
    assert r.status_code == 200
    assert r.json()["autonomy"]["tasks_calendar"] == "act_with_undo"

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "opportunity_scans", "value": "on"})
    assert r.status_code == 200
    assert r.json()["autonomy"]["opportunity_scans"] == "on"

    r = client.post(URL, headers=auth, json={"target_profile": "ruby", "key": "scan_categories",
                                             "value": ["bills_renewals", "price_watch"]})
    assert r.status_code == 200
    assert r.json()["autonomy"]["scan_categories"] == ["bills_renewals", "price_watch"]

    for bad in (
        {"target_profile": "ruby", "key": "drafts", "value": "auto_send"},
        {"target_profile": "ruby", "key": "scan_categories", "value": []},
        {"target_profile": "ruby", "key": "scan_categories", "value": ["secrets"]},
        {"target_profile": "other", "key": "drafts", "value": "off"},
    ):
        resp = client.post(URL, headers=auth, json=bad)
        assert resp.status_code in (400, 403)
