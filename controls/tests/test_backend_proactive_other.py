"""Personal-brief approval routes with a NON-Ruby launch profile (``assistant``): the scope is refused before any
Ruby code could run, so nothing is read, minted or written."""
from __future__ import annotations

from conftest import ROOT

LAUNCH_PROFILE = "assistant"
BASE = "/api/plugins/ruby-controls"


def test_non_ruby_scope_refuses_proactive(host):
    client, auth = host
    r = client.get(f"{BASE}/proactive/state", headers=auth)
    assert r.status_code == 403 and r.json() == {"ok": False, "code": "not_ruby_profile"}
    r = client.post(f"{BASE}/proactive/intent", headers=auth, json={"target_profile": "ruby", "op": "enable"})
    assert r.status_code == 403 and r.json() == {"ok": False, "code": "not_ruby_profile"}
    r = client.post(f"{BASE}/proactive/commit", headers=auth, json={
        "target_profile": "ruby", "op": "enable", "intent": "x" * 40, "ack_missions": True, "ack_stop": False})
    assert r.status_code == 403 and r.json() == {"ok": False, "code": "not_ruby_profile"}
    ws = ROOT / "profiles" / "assistant" / "workspace"
    assert not any(p.name.startswith("proactive") for p in ws.iterdir())
