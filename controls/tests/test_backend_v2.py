"""ruby-controls/v2 (S18 Max support) through the real host route, auth guard and plugin mount, with the Ruby
candidate's real entry script and a real tick in a synthetic profile. Invented data only.

The same tests run against a v1-only Ruby (an earlier release) and a v2 Ruby: each asserts the behaviour the
candidate's own describe advertises, so neither candidate is silently skipped."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys

from conftest import RUBY_HOME

BASE = "/api/plugins/ruby-controls"
NOW = "2026-11-23T10:05:00-05:00"   # Monday, bands timezone America/New_York
V1 = "7dba94251eb79c33b64de85c9c7dba54f56924c51529f4368aee613f52fe17e1"
V2 = "6e9b545151059e375b4d131c5a5f4a2471de33e4deb633dc30fd58102920378c"
V3 = "bbe1fee2969a13b42362d3c92c0ab29c073a9d9393df99e2978a895a472ec1fc"
V4 = "d02fdbb511a295a973fa62c73a95c1e17e8fc96b3f1a7ed429f60e077e9b171d"
PKG = RUBY_HOME / "plugins" / "ruby-controls"
BOOST = {"level": "max", "set_at": "2026-11-23T10:05:00-05:00", "expires_at": "2026-11-23T12:05:00-05:00"}


def _s(schema="ruby-controls/v1", **over):
    s = {"schema": schema, "profile": "ruby", "support": {"preset": "balanced", "checks": "balanced",
                                                           "nudges": "balanced"}}
    s.update(over)
    return s


def _preview(client, auth, settings, base=0):
    return client.post(f"{BASE}/preview", headers=auth,
                       json={"target_profile": "ruby", "base_revision": base, "settings": settings})


def _commit(client, auth, pv, settings):
    return client.post(f"{BASE}/commit", headers=auth, json={"target_profile": "ruby", "intent": pv["intent"],
                       "base_revision": pv["base_revision"], "digest": pv["digest"], "settings": settings})


def _tick(now=NOW):
    env = {"HERMES_HOME": str(RUBY_HOME), "PATH": "/usr/bin:/bin", "RUBY_NOW": now, "LANG": "C.UTF-8"}
    p = subprocess.run([sys.executable, "-I", "-B", str(RUBY_HOME / "scripts" / "ruby_tick.py")], env=env,
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]


def _candidate_is_v2(client, auth):
    return client.get(f"{BASE}/state", headers=auth).json()["contract"] in ("ruby-controls/v2", "ruby-controls/v3",
                                                                         "ruby-controls/v4")


def test_shipped_contracts_are_byte_identical_to_the_pinned_hashes():
    api = (PKG / "dashboard" / "plugin_api.py").read_text()
    assert re.search(rf'^CONTRACT_SHA256 = "{V1}"$', api, re.M)
    assert re.search(rf'^CONTRACT_V2_SHA256 = "{V2}"$', api, re.M)
    assert hashlib.sha256((PKG / "contract" / "controls-contract-v1.md").read_bytes()).hexdigest() == V1
    assert hashlib.sha256((PKG / "contract" / "controls-contract-v2.md").read_bytes()).hexdigest() == V2
    assert re.search(rf'^CONTRACT_V3_SHA256 = "{V3}"$', api, re.M)
    assert hashlib.sha256((PKG / "contract" / "controls-contract-v3.md").read_bytes()).hexdigest() == V3


def test_state_names_the_contract_ruby_actually_speaks(host):
    client, auth = host
    st = client.get(f"{BASE}/state", headers=auth).json()
    assert st["contract"] in ("ruby-controls/v1", "ruby-controls/v2", "ruby-controls/v3", "ruby-controls/v4")
    want = {"ruby-controls/v4": V4, "ruby-controls/v3": V3, "ruby-controls/v2": V2}.get(st["contract"], V1)
    assert st["contract_sha256"] == st["describe"]["contract_sha256"] == want
    assert st["describe"]["schema"] == st["contract"]
    if st["contract"] in ("ruby-controls/v2", "ruby-controls/v3"):
        assert st["describe"]["support_budget"]["hard_ceiling"] == {"weekday": 18, "weekend": 9, "per_hour": 4,
                                                                     "min_gap_min": 20}
        assert st["status"]["support_budget"]["state"] == "none"
        assert st["status"]["next_checkin_state"] in ("scheduled", "none", "unknown")
    assert "support_budget" not in st["status"] or st["contract"] in ("ruby-controls/v2", "ruby-controls/v3",
                                                                       "ruby-controls/v4")


def test_boost_preview_commit_tick_or_refused_by_v1(host, ruby_ws, monkeypatch):
    client, auth = host
    monkeypatch.setenv("RUBY_NOW", NOW)          # the backend forwards RUBY_NOW to Ruby (synthetic clock only)
    s = _s("ruby-controls/v2", support_boost=BOOST)
    pv = _preview(client, auth, s)
    if not _candidate_is_v2(client, auth):
        assert pv.status_code == 400 and pv.json()["code"] in ("unknown_field", "invalid:schema")  # v1-only Ruby: unknown_field
        assert not (ruby_ws / "controls" / "settings.json").exists()
        return
    assert pv.status_code == 200, pv.text
    sb = pv.json()["effects"]["support_budget"]
    assert sb["nudges"] == {"weekday": 16, "weekend": 8, "hour": 4, "gap_min": 20}
    assert sb["permissions_change"] is False and sb["quiet_override"] is False and sb["checks_change"] is False
    assert sb["restores_to"]["nudges_level"] == "balanced"
    c = _commit(client, auth, pv.json(), s)
    assert c.status_code == 200 and c.json()["revision"] == 1 and c.json()["loaded"] is False
    st = client.get(f"{BASE}/state", headers=auth).json()["status"]
    assert st["loaded"] is False                                 # saved, not yet acknowledged
    _tick()
    st = client.get(f"{BASE}/state", headers=auth).json()["status"]
    assert st["loaded"] is True and st["effective"]["revision"] == 1
    assert st["support_budget"]["state"] == "active" and st["counters"]["day_cap"] == 16
    assert st["effective"]["applied"]["support_budget"]["state"] == "active"
    # a plain v1 save (what "End Max support now" sends) drops the boost
    v1 = _s()
    pv = _preview(client, auth, v1, base=1).json()
    assert pv["effects"].get("support_budget") is None
    c1 = _commit(client, auth, pv, v1)
    doc = json.loads((ruby_ws / "controls" / "settings.json").read_text())
    if client.get(f"{BASE}/state", headers=auth).json()["contract"] == "ruby-controls/v4":
        # v4 Ruby: an older (v1) save over a newer file is refused (downgrade guard); nothing changes
        assert (c1.status_code, c1.json()["code"]) == (409, "schema_downgrade") and doc["schema"] == "ruby-controls/v2"
        return
    assert c1.status_code == 200
    assert doc["schema"] == "ruby-controls/v1" and "support_boost" not in doc


def test_boost_save_without_ruby_digest_is_refused_by_ruby(host, ruby_ws, monkeypatch):
    """The plugin always forwards the previewed digest; Ruby itself refuses a boost save without one."""
    client, auth = host
    if not _candidate_is_v2(client, auth):
        return
    monkeypatch.setenv("RUBY_NOW", NOW)
    env = {"HERMES_HOME": str(RUBY_HOME), "PATH": "/usr/bin:/bin", "RUBY_NOW": NOW, "LANG": "C.UTF-8"}
    p = subprocess.run([sys.executable, "-I", "-B", str(RUBY_HOME / "scripts" / "ruby_controls.py"), "save"],
                       input=json.dumps({"settings": _s("ruby-controls/v2", support_boost=BOOST), "base_revision": 0}),
                       env=env, capture_output=True, text=True, timeout=60)
    assert json.loads(p.stdout) == {"ok": False, "code": "digest_required"}
    assert not (ruby_ws / "controls" / "settings.json").exists()


def test_boost_past_22_local_is_refused_with_fixed_code(host, ruby_ws, monkeypatch):
    client, auth = host
    if not _candidate_is_v2(client, auth):
        return
    monkeypatch.setenv("RUBY_NOW", "2026-11-23T20:30:00-05:00")
    s = _s("ruby-controls/v2", support_boost={"level": "max", "set_at": "2026-11-23T20:30:00-05:00",
                                              "expires_at": "2026-11-23T22:30:00-05:00"})
    r = _preview(client, auth, s)
    assert r.status_code == 400 and r.json() == {"ok": False, "code": "invalid:support_boost"}
    assert str(RUBY_HOME) not in r.text
