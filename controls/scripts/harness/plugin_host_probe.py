"""Real-host probe (harness, NOT shipped): secondary-profile routing through the REAL plugin host child.

Run under the synthetic root's own committed Hermes launch Python (the plugin host child re-execs into it via
``hermes_bootstrap``; a foreign test interpreter loses the host's protocol pipes across that exec), with the
synthetic isolation environment of ``scripts/run_backend_tests.sh`` and HERMES_HOME = <root>/profiles/assistant.
The launch profile is ``assistant`` (not Ruby); ``?profile=ruby`` selects Ruby, so ``/api/plugins/ruby-controls/*`` is
answered by the Ruby profile's plugin host process. Invented data only. Prints PROBE_OK at the end.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ["RC_SYNTH_ROOT"])
RUBY = ROOT / "profiles" / "ruby"
assert Path(os.environ["HERMES_HOME"]).resolve() == (ROOT / "profiles" / "assistant").resolve()
assert ".hermes" not in str(ROOT.resolve()).split(os.sep)[-3:]

from fastapi.testclient import TestClient  # noqa: E402
import hermes_cli.web_server as ws  # noqa: E402  (test tooling may read the session token; the shipped plugin never imports this)

BASE, Q, NOW = "/api/plugins/ruby-controls", "?profile=ruby", "2026-11-23T10:00:00-05:00"
S = {"schema": "ruby-controls/v1", "profile": "ruby", "support": {"preset": "quiet", "checks": "quiet", "nudges": "quiet"}}
client, auth = TestClient(ws.app), {ws._SESSION_HEADER_NAME: ws._SESSION_TOKEN}
wsdir = RUBY / "workspace"
for p in (wsdir / "controls" / "settings.json", wsdir / "controls" / "effective.json", wsdir / "HOLD", wsdir / "STOP"):
    p.unlink(missing_ok=True)


def check(label, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + label + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        sys.exit(1)


for h in ({}, {"X-Hermes-Session-Token": "forged"}, {"Authorization": "Bearer forged"}):
    for m, path in (("GET", "/state"), ("POST", "/preview"), ("POST", "/commit"), ("POST", "/control/intent"), ("POST", "/control")):
        r = client.request(m, BASE + path + Q, headers=h, json=None if m == "GET" else {"human": True, "target_profile": "ruby"})
        check(f"unauth {m} {path} {sorted(h)} -> 401", r.status_code == 401, r.status_code)
r = client.get(f"{BASE}/state{Q}", headers=auth)
check("authed state via plugin host 200", r.status_code == 200, r.text[:300])
st = r.json()
check("scope is ruby inside the host child", st["scope"] == {"state": "ruby", "profile": "ruby", "target": "ruby"}, st.get("scope"))
from hermes_cli.plugin_isolation import requested_plugin_host  # noqa: E402
from hermes_cli.web_server_profiles import _config_profile_scope  # noqa: E402
with _config_profile_scope("ruby"):
    ph = requested_plugin_host()
proc = getattr(ph, "_proc", None)
check("separate live plugin-host child process", proc is not None and proc.poll() is None and proc.pid != os.getpid())
print("PLUGIN_HOST_CHILD pid", proc.pid, "parent", os.getpid(), "home", Path(ph.home).name)
pv = client.post(f"{BASE}/preview{Q}", headers=auth, json={"target_profile": "ruby", "base_revision": 0, "settings": S})
check("preview 200", pv.status_code == 200, pv.text[:300])
pv = pv.json()
bad = client.post(f"{BASE}/commit{Q}", headers=auth, json={"target_profile": "ruby", "intent": pv["intent"],
                  "base_revision": pv["base_revision"], "digest": "0" * 64, "settings": S})
check("mismatched digest refused 409", bad.status_code == 409, bad.text[:200])
pv = client.post(f"{BASE}/preview{Q}", headers=auth, json={"target_profile": "ruby", "base_revision": 0, "settings": S}).json()
cm = client.post(f"{BASE}/commit{Q}", headers=auth, json={"target_profile": "ruby", "intent": pv["intent"],
                 "base_revision": pv["base_revision"], "digest": pv["digest"], "settings": S})
check("commit 200", cm.status_code == 200, cm.text[:300])
again = client.post(f"{BASE}/commit{Q}", headers=auth, json={"target_profile": "ruby", "intent": pv["intent"],
                    "base_revision": pv["base_revision"], "digest": pv["digest"], "settings": S})
check("intent single-use (replay refused)", again.status_code == 409, again.status_code)
saved = json.loads((wsdir / "controls" / "settings.json").read_text())
check("settings.json rev 1 in the ruby workspace", saved.get("revision") == 1, saved.get("revision"))
check("nothing written in the launch (assistant) profile", not (ROOT / "profiles" / "assistant" / "workspace" / "controls").exists())
env = {"HERMES_HOME": str(RUBY), "PATH": "/usr/bin:/bin", "RUBY_NOW": NOW, "LANG": "C.UTF-8"}
p = subprocess.run([sys.executable, "-I", "-B", str(RUBY / "scripts" / "ruby_tick.py")], env=env, capture_output=True, text=True, timeout=120)
check("real Ruby tick exit 0, silent", p.returncode == 0 and p.stdout == "", p.stderr[-500:])
eff = json.loads((wsdir / "controls" / "effective.json").read_text())
check("effective.json acknowledges rev 1", eff.get("revision") == 1, eff.get("revision"))
st = client.get(f"{BASE}/state{Q}", headers=auth).json()
print("STATUS_AFTER_TICK", json.dumps(st.get("status"), sort_keys=True)[:400])
ci = client.post(f"{BASE}/control/intent{Q}", headers=auth, json={"target_profile": "ruby", "action": "pause_1h"})
check("pause intent 200", ci.status_code == 200, ci.text[:200])
c = client.post(f"{BASE}/control{Q}", headers=auth, json={"target_profile": "ruby", "action": "pause_1h", "intent": ci.json()["intent"]})
check("pause 200", c.status_code == 200, c.text[:200])
check("HOLD by ui in ruby workspace", json.loads((wsdir / "HOLD").read_text()).get("by") == "ui")
ci = client.post(f"{BASE}/control/intent{Q}", headers=auth, json={"target_profile": "ruby", "action": "resume"}).json()
c = client.post(f"{BASE}/control{Q}", headers=auth, json={"target_profile": "ruby", "action": "resume", "intent": ci["intent"]})
check("resume 200 and HOLD cleared", c.status_code == 200 and not (wsdir / "HOLD").exists(), c.text[:200])
st = client.get(f"{BASE}/state", headers=auth).json()
check("same process without ?profile stays not_ruby_profile", st["scope"]["state"] == "not_ruby_profile", st["scope"])
ph.shutdown()
print("PROBE_OK")
