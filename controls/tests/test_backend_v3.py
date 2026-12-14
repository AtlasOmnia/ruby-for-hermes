"""ruby-controls/v3 (daily Max support hours) through the real host route, auth guard and plugin mount, with the Ruby
candidate's real entry script and a real tick in a synthetic profile. Invented data only.

Against a v1 / v2 Ruby (no daily hours) every write is refused by Ruby itself and nothing is saved, so the same file
also proves the 0.3.0 plugin is safe in front of the previously installed Ruby."""
from __future__ import annotations

import json
import subprocess
import sys

from conftest import RUBY_HOME

BASE = "/api/plugins/ruby-controls"
DAY = {"level": "max", "start": "08:00", "end": "22:00"}


def _s(schedule=DAY, **over):
    s = {"schema": "ruby-controls/v3", "profile": "ruby",
         "support": {"preset": "balanced", "checks": "balanced", "nudges": "balanced"},
         "support_boost": None, "support_schedule": schedule}
    s.update(over)
    return s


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


def _contract(client, auth):
    return client.get(f"{BASE}/state", headers=auth).json()["contract"]


def test_state_reports_plugin_0_3_0_and_v3_policy(host):
    client, auth = host
    st = client.get(f"{BASE}/state", headers=auth).json()
    assert st["version"] == "0.5.1"   # 0.4.2: Ruby R6 in-force line + unsaved hint (pin bump)
    if st["contract"] not in ("ruby-controls/v3", "ruby-controls/v4"):
        assert "support_schedule" not in st["describe"]
        return
    pol = st["describe"]["support_schedule"]
    assert pol["allowed"] == ["08:00", "22:00"] and pol["default"] == DAY and pol["repeats"] == "daily"


def test_schedule_preview_commit_tick_status(host, ruby_ws, monkeypatch):
    client, auth = host
    monkeypatch.setenv("RUBY_NOW", "2026-11-23T07:30:00-05:00")
    s = _s()
    pv = _preview(client, auth, s)
    if _contract(client, auth) not in ("ruby-controls/v3", "ruby-controls/v4"):
        assert pv.status_code == 400 and pv.json()["code"] in ("unknown_field", "invalid:schema")
        assert not (ruby_ws / "controls" / "settings.json").exists()
        return
    assert pv.status_code == 200, pv.text
    fx = pv.json()["effects"]["support_schedule"]
    assert fx["nudges"] == {"weekday": 16, "weekend": 8, "hour": 4, "gap_min": 20}
    assert fx["permissions_change"] is False and fx["quiet_override"] is False and fx["checks_change"] is False
    assert fx["window"]["active_now"] is False and fx["window"]["next_start"] == "2026-11-23T08:00:00-05:00"
    c = _commit(client, auth, pv.json(), s)
    assert c.status_code == 200 and c.json()["revision"] == 1
    monkeypatch.setenv("RUBY_NOW", "2026-11-23T10:05:00-05:00")
    _tick("2026-11-23T10:05:00-05:00")
    st = client.get(f"{BASE}/state", headers=auth).json()["status"]
    assert st["loaded"] is True and st["effective"]["applied"]["support_schedule"]["state"] == "active"
    sb = st["support_budget"]
    assert sb["state"] == "active" and sb["source"] == "schedule" and st["counters"]["day_cap"] == 16
    assert sb["schedule"]["until"] == "2026-11-23T22:00:00-05:00"
    monkeypatch.setenv("RUBY_NOW", "2026-11-23T22:00:00-05:00")
    st = client.get(f"{BASE}/state", headers=auth).json()["status"]
    assert st["support_budget"]["schedule"]["active_now"] is False
    assert st["support_budget"]["schedule"]["next_start"] == "2026-11-24T08:00:00-05:00"
    # turning it off is a plain v1 save
    off = {"schema": "ruby-controls/v1", "profile": "ruby",
           "support": {"preset": "balanced", "checks": "balanced", "nudges": "balanced"}}
    pv = _preview(client, auth, off, base=1).json()
    c1 = _commit(client, auth, pv, off)
    doc = json.loads((ruby_ws / "controls" / "settings.json").read_text())
    if _contract(client, auth) == "ruby-controls/v4":
        # v4 Ruby: an older (v1) save over a newer file is refused (downgrade guard); nothing changes
        assert (c1.status_code, c1.json()["code"]) == (409, "schema_downgrade") and doc["schema"] == "ruby-controls/v3"
        return
    assert c1.status_code == 200
    assert doc["schema"] == "ruby-controls/v1" and "support_schedule" not in doc


def test_quiet_hour_schedule_refused_with_fixed_code(host, ruby_ws, monkeypatch):
    client, auth = host
    if _contract(client, auth) not in ("ruby-controls/v3", "ruby-controls/v4"):
        return
    monkeypatch.setenv("RUBY_NOW", "2026-11-23T10:05:00-05:00")
    for bad in ({"level": "max", "start": "07:00", "end": "22:00"}, {"level": "max", "start": "08:00", "end": "23:00"},
                {"level": "max", "start": "18:00", "end": "09:00"}):
        r = _preview(client, auth, _s(bad))
        assert r.status_code == 400 and r.json() == {"ok": False, "code": "invalid:support_schedule"}
        assert str(RUBY_HOME) not in r.text
    assert not (ruby_ws / "controls" / "settings.json").exists()
