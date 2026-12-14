"""ruby-controls/v4 through the real host route, auth guard and plugin mount, with the Ruby candidate's real entry
script and a real tick in a synthetic profile (invented data only). Against an older Ruby (v3 or earlier) every v4
write is refused by Ruby itself and nothing is saved: the 0.4.0 plugin is safe in front of the installed Ruby."""
from __future__ import annotations

import json
import subprocess
import sys

from conftest import RUBY_HOME

BASE = "/api/plugins/ruby-controls"
V4 = "d02fdbb511a295a973fa62c73a95c1e17e8fc96b3f1a7ed429f60e077e9b171d"
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
RULE = {"days": list(DAYS), "start": "08:00", "end": "22:00", "level": "max"}


def _s(rules=(RULE,), default="close"):
    return {"schema": "ruby-controls/v4", "profile": "ruby",
            "intensity": {"default": default, "schedule": list(rules), "custom": None}, "override": None,
            "hours": {"timezone": "America/New_York", "days": {d: {"start": "08:00", "end": "22:00"} for d in DAYS},
                      "evening_from": "19:00", "quiet_extra": [], "busy_suppression": False},
            "follow_through": {}}


def _preview(client, auth, settings, base=0):
    return client.post(f"{BASE}/preview", headers=auth,
                       json={"target_profile": "ruby", "base_revision": base, "settings": settings})


def _commit(client, auth, pv, settings):
    return client.post(f"{BASE}/commit", headers=auth, json={"target_profile": "ruby", "intent": pv["intent"],
                       "base_revision": pv["base_revision"], "digest": pv["digest"], "settings": settings})


def _tick(now):
    env = {"HERMES_HOME": str(RUBY_HOME), "PATH": "/usr/bin:/bin", "RUBY_NOW": now, "LANG": "C.UTF-8"}
    p = subprocess.run([sys.executable, "-I", "-B", str(RUBY_HOME / "scripts" / "ruby_tick.py")], env=env,
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]


def _state(client, auth):
    return client.get(f"{BASE}/state", headers=auth).json()


def test_state_0_4_0_asks_v4_first(host):
    client, auth = host
    st = _state(client, auth)
    assert st["version"] == "0.5.1"   # 0.4.2: Ruby R6 in-force line + unsaved hint (pin bump)
    if st["contract"] == "ruby-controls/v4":
        assert st["contract_sha256"] == st["describe"]["contract_sha256"] == V4
        assert st["describe"]["levels"] == ["quiet", "balanced", "active", "close", "max"]
    else:
        assert st["contract"] in ("ruby-controls/v1", "ruby-controls/v2", "ruby-controls/v3")
    # with a v4 Ruby the state carries Ruby's own v1-v3 -> v4 upgrade (never for a v4 file, never
    # from an older Ruby, which is not sent the payload)
    stat = st["status"]
    if st["contract"] == "ruby-controls/v4" and (stat["settings"] or {}).get("schema") != "ruby-controls/v4":
        assert "v4_upgrade" in stat and "v4_upgrade_refused" in stat
        if stat["v4_upgrade_refused"] is None:
            assert stat["v4_upgrade"]["schema"] == "ruby-controls/v4" and "quiet_extra" in stat["v4_upgrade"]["hours"]
    else:
        assert "v4_upgrade" not in stat and "v4_upgrade_refused" not in stat


def test_v4_preview_commit_tick_status_or_refused_by_old_ruby(host, ruby_ws, monkeypatch):
    client, auth = host
    monkeypatch.setenv("RUBY_NOW", "2026-12-07T07:30:00-05:00")
    s = _s()
    pv = _preview(client, auth, s)
    before = (ruby_ws / "controls" / "settings.json").read_bytes() if (ruby_ws / "controls" / "settings.json").exists() \
        else None
    if _state(client, auth)["contract"] != "ruby-controls/v4":
        assert pv.status_code == 400 and pv.json()["code"] in ("unknown_field", "invalid:schema")
        after = (ruby_ws / "controls" / "settings.json").read_bytes() \
            if (ruby_ws / "controls" / "settings.json").exists() else None
        assert after == before
        return
    assert pv.status_code == 200, pv.text
    fx = pv.json()["effects"]
    assert fx["week"]["mon"] == ["8 am\u201310 pm: Max"] and fx["permissions_change"] is False and fx["above_close"]
    base = pv.json()["base_revision"]
    c = _commit(client, auth, pv.json(), s)
    assert c.status_code == 200, c.text
    monkeypatch.setenv("RUBY_NOW", "2026-12-07T10:05:00-05:00")
    _tick("2026-12-07T10:05:00-05:00")
    st = _state(client, auth)["status"]
    assert st["loaded"] is True and st["v4"]["level"] == "max" and st["counters"]["day_cap"] == 16
    assert st["effective"]["applied"]["level"] == "max" and st["v4"]["until"] == "2026-12-07T22:00:00-05:00"
    monkeypatch.setenv("RUBY_NOW", "2026-12-07T22:30:00-05:00")
    assert _state(client, auth)["status"]["v4"]["hours_open"] is False
    # an older page's v1 save over the v4 file: refused by Ruby (downgrade guard); nothing changes
    v1 = {"schema": "ruby-controls/v1", "profile": "ruby"}
    monkeypatch.setenv("RUBY_NOW", "2026-12-07T10:10:00-05:00")
    pv1 = _preview(client, auth, v1, base=base + 1)
    assert pv1.status_code == 200
    c1 = _commit(client, auth, pv1.json(), v1)
    assert c1.status_code == 409 and c1.json()["code"] == "schema_downgrade"
    assert json.loads((ruby_ws / "controls" / "settings.json").read_text())["schema"] == "ruby-controls/v4"


def test_pause_hours_bound_into_the_intent(host, ruby_ws, monkeypatch):
    client, auth = host
    monkeypatch.setenv("RUBY_NOW", "2026-12-07T10:05:00-05:00")
    it = client.post(f"{BASE}/control/intent", headers=auth, json={"target_profile": "ruby", "action": "pause",
                                                                   "hours": 3}).json()
    bad = client.post(f"{BASE}/control", headers=auth, json={"target_profile": "ruby", "action": "pause", "hours": 5,
                                                             "intent": it["intent"]})
    assert bad.status_code == 409 and bad.json()["code"] == "intent_invalid"
    assert client.post(f"{BASE}/control/intent", headers=auth,
                       json={"target_profile": "ruby", "action": "pause", "hours": 30}).json()["code"] == "invalid:hours"
    it = client.post(f"{BASE}/control/intent", headers=auth, json={"target_profile": "ruby", "action": "pause",
                                                                   "hours": 3}).json()
    r = client.post(f"{BASE}/control", headers=auth, json={"target_profile": "ruby", "action": "pause", "hours": 3,
                                                           "intent": it["intent"]})
    if _state(client, auth)["contract"] != "ruby-controls/v4":
        assert r.status_code == 400 and r.json()["code"] == "invalid:action"     # an old Ruby has no "pause"
        return
    assert r.status_code == 200 and r.json()["expires_at"] == "2026-12-07T13:05:00-05:00"
    client.post(f"{BASE}/control/intent", headers=auth, json={"target_profile": "ruby", "action": "resume"})
