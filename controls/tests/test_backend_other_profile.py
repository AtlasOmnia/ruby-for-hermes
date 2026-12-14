"""Ruby Controls installed and enabled in a NON-Ruby profile (here the launch profile ``assistant`` of the real host app):
the panel stays visible but every write is refused and nothing is read or written anywhere."""
from __future__ import annotations

from conftest import ROOT

LAUNCH_PROFILE = "assistant"
BASE = "/api/plugins/ruby-controls"


def test_non_ruby_scope_disables_writes(host):
    client, auth = host
    assert client.get(f"{BASE}/state").status_code == 401
    st = client.get(f"{BASE}/state", headers=auth).json()
    assert st["scope"] == {"state": "not_ruby_profile", "profile": "assistant", "target": "ruby"}
    assert "status" not in st and "describe" not in st
    s = {"schema": "ruby-controls/v1", "profile": "ruby",
         "support": {"preset": "quiet", "checks": "quiet", "nudges": "quiet"}}
    r = client.post(f"{BASE}/preview", headers=auth, json={"target_profile": "ruby", "base_revision": 0,
                                                            "settings": s})
    assert r.status_code == 403 and r.json()["code"] == "not_ruby_profile"
    r = client.post(f"{BASE}/control/intent", headers=auth, json={"target_profile": "ruby", "action": "pause_1h"})
    assert r.status_code == 403
    r = client.post(f"{BASE}/commit", headers=auth, json={"target_profile": "ruby", "intent": "x" * 32,
                                                           "base_revision": 0, "digest": "0" * 64, "settings": s})
    assert r.status_code == 403
    ws = ROOT / "profiles" / "assistant" / "workspace"
    assert not (ws / "controls").exists() and not (ws / "HOLD").exists()


def test_non_ruby_scope_refuses_ideas_writes(host):
    client, auth = host
    op = {"action": "create", "recipe": "morning-plan", "title": "Morning plan", "description": "",
          "time": "07:30", "days": "weekdays"}
    for path in ("/ideas/preview", "/ideas/commit"):
        r = client.post(f"{BASE}{path}", headers=auth, json={"target_profile": "ruby", "base_revision": "r0", "op": op,
                                                              "intent": "x" * 32, "digest": "d" * 64})
        assert r.status_code == 403 and r.json() == {"ok": False, "code": "not_ruby_profile"}
    st = client.get(f"{BASE}/v5/state", headers=auth).json()
    assert st["scope"]["state"] == "not_ruby_profile" and "v5" not in st
