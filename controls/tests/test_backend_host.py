"""Ruby Controls backend through the real host route, auth guard and plugin mount, with Ruby's real candidate entry
script and a real Ruby tick in a synthetic profile. Invented data only."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT, RUBY_HOME

BASE = "/api/plugins/ruby-controls"
NOW = "2026-11-23T10:00:00-05:00"   # a Monday inside the weekday band


def _s(level="quiet", **over):
    s = {"schema": "ruby-controls/v1", "profile": "ruby",
         "support": {"preset": level, "checks": level, "nudges": level}}
    s.update(over)
    return s


def _preview(client, auth, settings, base=0, target="ruby"):
    return client.post(f"{BASE}/preview", headers=auth,
                       json={"target_profile": target, "base_revision": base, "settings": settings})


def _commit(client, auth, pv, settings, **over):
    body = {"target_profile": "ruby", "intent": pv["intent"], "base_revision": pv["base_revision"],
            "digest": pv["digest"], "settings": settings}
    body.update(over)
    return client.post(f"{BASE}/commit", headers=auth, json=body)


def _tick(now=NOW):
    env = {"HERMES_HOME": str(RUBY_HOME), "PATH": "/usr/bin:/bin", "RUBY_NOW": now, "LANG": "C.UTF-8"}
    p = subprocess.run([sys.executable, "-I", "-B", str(RUBY_HOME / "scripts" / "ruby_tick.py")], env=env,
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]
    assert p.stdout == ""


def test_plugin_route_mounted_by_real_host_and_guarded(host):
    client, auth = host
    assert client.get(f"{BASE}/state").status_code == 401                         # anonymous
    assert client.get(f"{BASE}/state", headers={"X-Hermes-Session-Token": "forged"}).status_code == 401
    assert client.post(f"{BASE}/preview", json={"human": True}).status_code == 401  # a caller flag is not auth
    r = client.get(f"{BASE}/state", headers=auth)
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["scope"] == {"state": "ruby", "profile": "ruby", "target": "ruby"}
    assert st["describe"]["contract_sha256"] == st["contract_sha256"]
    assert st["describe"]["envelope"] == {"weekday": 12, "weekend": 6, "per_hour": 3, "min_gap_min": 30}
    assert str(ROOT) not in r.text                                                 # no paths leak


def test_save_roundtrip_to_real_tick_acknowledgement(host, ruby_ws, monkeypatch):
    client, auth = host
    monkeypatch.setenv("RUBY_NOW", NOW)   # status reads on the tick's Monday, not the real day (weekend cap otherwise)
    s = _s("balanced", follow_through={"tone": "gentle", "one_thing": True})
    pv = _preview(client, auth, s).json()
    assert pv["ok"] and pv["effects"]["nudges"] == {"weekday": 8, "weekend": 4, "hour": 2, "gap_min": 60}
    assert not (ruby_ws / "controls" / "settings.json").exists()                  # preview writes nothing
    c = _commit(client, auth, pv, s)
    assert c.status_code == 200 and c.json()["revision"] == 1 and c.json()["loaded"] is False
    st = client.get(f"{BASE}/state", headers=auth).json()["status"]
    assert st["pending"] is True and st["loaded"] is False and st["effective"]["revision"] == 0 \
        if st["effective"] else st["pending"] is True
    _tick()                                                                         # the real candidate tick
    st = client.get(f"{BASE}/state", headers=auth).json()["status"]
    assert st["loaded"] is True and st["pending"] is False
    eff = st["effective"]
    assert eff["revision"] == 1 and eff["settings_digest"] == pv["digest"] and eff["profile"] == "ruby"
    assert eff["observed_at"] == NOW and eff["applied"]["nudges"]["weekday"] == 8
    assert st["counters"]["day_cap"] == 8


@pytest.mark.parametrize("mutate,code", [
    ({"intent": "x" * 32}, "intent_invalid"),
    ({"digest": "0" * 64}, "intent_invalid"),
    ({"base_revision": 5}, "intent_invalid"),
    ({"intent": None}, "intent_invalid"),
])
def test_commit_requires_exact_bound_intent(host, ruby_ws, mutate, code):
    client, auth = host
    s = _s()
    pv = _preview(client, auth, s).json()
    r = _commit(client, auth, pv, s, **mutate)
    assert r.status_code == 409 and r.json()["code"] == code
    assert not (ruby_ws / "controls" / "settings.json").exists()


def test_intent_single_use_and_settings_must_match_digest(host, ruby_ws):
    client, auth = host
    s = _s()
    pv = _preview(client, auth, s).json()
    other = _s("close")
    r = _commit(client, auth, pv, other)                     # previewed quiet, tries to save close with quiet's digest
    assert r.status_code == 409 and r.json()["code"] == "digest_mismatch"
    r = _commit(client, auth, pv, s)                          # the nonce was consumed by the failed attempt
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    assert not (ruby_ws / "controls" / "settings.json").exists()


def test_stale_revision_from_second_window(host, ruby_ws):
    client, auth = host
    a, b = _s("quiet"), _s("close")
    pa, pb = _preview(client, auth, a).json(), _preview(client, auth, b).json()
    assert _commit(client, auth, pa, a).status_code == 200
    r = _commit(client, auth, pb, b)
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "stale_revision", "current_revision": 1}
    doc = json.loads((ruby_ws / "controls" / "settings.json").read_text())
    assert doc["support"]["preset"] == "quiet" and doc["revision"] == 1


@pytest.mark.parametrize("settings,code,status", [
    ({**_s(), "human": True}, "unknown_field", 400),
    ({**_s(), "executor_level": "act"}, "unknown_field", 400),
    (_s(profile="assistant"), "wrong_profile", 403),
    ({"schema": "ruby-controls/v1", "profile": "ruby", "support": {"preset": "turbo", "checks": "x",
                                                                    "nudges": "y"}}, "invalid:support", 400),
])
def test_forged_or_invalid_settings_refused(host, ruby_ws, settings, code, status):
    client, auth = host
    r = _preview(client, auth, settings)
    assert r.status_code == status and r.json()["code"] == code
    assert not (ruby_ws / "controls" / "settings.json").exists()


def test_wrong_target_profile_in_body(host, ruby_ws):
    client, auth = host
    r = _preview(client, auth, _s(), target="assistant")
    assert r.status_code == 403 and r.json()["code"] == "wrong_profile"


def test_body_limits(host):
    client, auth = host
    r = client.post(f"{BASE}/preview", headers={**auth, "content-type": "application/json"},
                    content=b"{" + b" " * 20000 + b"}")
    assert r.status_code == 413
    r = client.post(f"{BASE}/preview", headers={**auth, "content-type": "application/json"}, content=b"[1]")
    assert r.status_code == 400 and r.json()["code"] == "bad_json"


def test_symlinked_entry_script_refused(host, ruby_ws, tmp_path):
    client, auth = host
    script = RUBY_HOME / "scripts" / "ruby_controls.py"
    keep = script.read_bytes()
    target = tmp_path / "evil.py"
    target.write_text("print('{}')\n")
    script.unlink()
    script.symlink_to(target)
    try:
        st = client.get(f"{BASE}/state", headers=auth).json()
        assert st["scope"]["state"] == "unsafe_path" and "status" not in st
        r = _preview(client, auth, _s())
        assert r.status_code == 409 and r.json()["code"] == "unsafe_path"
    finally:
        script.unlink()
        script.write_bytes(keep)
    assert not (ruby_ws / "controls" / "settings.json").exists()


def test_pause_stop_resume_through_ruby_authority(host, ruby_ws):
    client, auth = host

    def act(action):
        it = client.post(f"{BASE}/control/intent", headers=auth, json={"target_profile": "ruby", "action": action})
        assert it.status_code == 200
        return client.post(f"{BASE}/control", headers=auth,
                           json={"target_profile": "ruby", "action": action, "intent": it.json()["intent"]})
    r = act("pause_1h")
    assert r.status_code == 200 and r.json()["outcome"] == "hold_set"
    hold = json.loads((ruby_ws / "HOLD").read_text())
    assert hold["by"] == "ui" and hold["command"] == "pause_1h"
    st = client.get(f"{BASE}/state", headers=auth).json()["status"]
    assert st["hold"]["held"] and st["hold"]["liftable_from_ui"]
    it = client.post(f"{BASE}/control/intent", headers=auth, json={"target_profile": "ruby", "action": "resume"})
    r = client.post(f"{BASE}/control", headers=auth,
                    json={"target_profile": "ruby", "action": "stop_today", "intent": it.json()["intent"]})
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"          # intent bound to its action
    assert act("resume").json()["outcome"] == "lifted"
    (ruby_ws / "HOLD").write_text("operator hold\n")
    assert act("resume").json()["outcome"] == "refused"
    assert (ruby_ws / "HOLD").read_text() == "operator hold\n"
    (ruby_ws / "HOLD").unlink()
    assert act("stop_today").json()["stop"] is True
    assert json.loads((ruby_ws / "STOP").read_text())["by"] == "ui"


def test_agent_half_registers_nothing():
    import importlib.util
    spec = importlib.util.spec_from_file_location("rc_init", RUBY_HOME / "plugins" / "ruby-controls" / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class Rec:
        def __getattr__(self, name):
            raise AssertionError(f"plugin touched ctx.{name}")
    assert mod.register(Rec()) is None
    meta = (RUBY_HOME / "plugins" / "ruby-controls" / "plugin.yaml").read_text().splitlines()
    assert "provides_tools: []" in meta and "provides_hooks: []" in meta


def test_host_plugin_manager_exposes_no_ruby_controls_tool():
    from hermes_cli import plugins as hp
    mgr = hp.PluginManager() if hasattr(hp, "PluginManager") else None
    if mgr is None:
        pytest.skip("PluginManager not exposed by this host")
    mgr.discover_and_load()
    names = []
    for attr in ("_tools", "tools"):
        reg = getattr(mgr, attr, None)
        if isinstance(reg, dict):
            names += list(reg)
    assert not [n for n in names if "ruby" in n.lower() and "control" in n.lower()]
