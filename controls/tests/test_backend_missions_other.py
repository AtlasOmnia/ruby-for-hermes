"""Missions routes with a NON-Ruby launch profile (``assistant``): the scope is refused before any Ruby code could
run, so nothing is read, minted or written."""
from __future__ import annotations

from conftest import ROOT

LAUNCH_PROFILE = "assistant"
BASE = "/api/plugins/ruby-controls"


def test_non_ruby_scope_refuses_missions(host):
    client, auth = host
    st = client.get(f"{BASE}/missions/state", headers=auth).json()
    assert st["scope"] == {"state": "not_ruby_profile", "profile": "assistant", "target": "ruby"}
    assert "missions" not in st
    for path in ("/missions/intent", "/missions/commit"):
        r = client.post(f"{BASE}{path}", headers=auth, json={"target_profile": "ruby", "op": "reset",
                                                             "payload": {"revision": 0}, "intent": "x" * 40})
        assert r.status_code == 403 and r.json() == {"ok": False, "code": "not_ruby_profile"}
    ws = ROOT / "profiles" / "assistant" / "workspace"
    assert not any(p.name.startswith("missions") for p in ws.iterdir())
