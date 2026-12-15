"""W2 runtime lane: the whole unattended journey through the REAL installed Hermes cron store and no-agent runner
in a disposable profile (one subprocess per scheduler call, network denied in the driver), with the real fixed entry
``ruby_missions.py``, the real lifecycle checks and the real worker, engine and research installed in the profile.

From prior setup alone (no prompt, no model, no Almanac): fires produce two verified packets; moving one occurrence
invalidates only its packet; a killed worker is recovered by a later on-time fire; STOP and HOLD close the gate;
a Controls mode save never lifts the STOP, only turning Missions off and on again (re-consent) reopens it;
revocation keeps new work from starting; disable and remove leave a foreign job untouched. A fire with nothing set
up creates no mission state.

Runs on POSIX and on native Windows wherever an installed Hermes is present (children get a from-scratch
environment through ``test_winjoin_support.child_env``); the driver's audit guard is the same on both."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ruby.missions import configuration as C, engine
from test_runtime_support import ET, TITLE_CANARY, local_catalog, record
from test_winjoin_support import child_env

pytestmark = pytest.mark.skipif(os.name not in ("posix", "nt"), reason="POSIX or native Windows host only")

REPO = Path(__file__).resolve().parents[2]
AGENT = Path(os.environ.get("HERMES_AGENT_DIR") or Path(sys.prefix).parent)
needs_hermes = pytest.mark.skipif(not (AGENT / "cron" / "jobs.py").exists(), reason="installed Hermes not present")

DRIVER = r"""
import json, os, sys
from pathlib import Path
home = Path(sys.argv[1])
entry = str(home / 'scripts' / 'ruby_missions.py')
def guard(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'socket.bind', 'os.system'):
        raise PermissionError(event)
    if event == 'subprocess.Popen' and args[1][:2] != ['file', '-b']:
        if entry not in args[1]:
            raise PermissionError(event)
        if args[3] is None:
            return
        for key in ('HOME', 'HERMES_HOME', 'TMPDIR', 'RUBY_NO_NETWORK', 'PYTHONDONTWRITEBYTECODE', 'RUBY_NOW',
                    'SYSTEMROOT', 'WINDIR', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'PYTHONTZPATH'):
            if key in os.environ:
                args[3][key] = os.environ[key]
sys.addaudithook(guard)
sys.path.insert(0, sys.argv[2])
from ruby import ideas, mission_jobs as mj
req = json.loads(sys.stdin.read())
cmd = req["cmd"]
if cmd in ("status", "enable", "disable", "remove"):
    out = getattr(mj, cmd)(home)
else:
    cj = ideas.cron_api(home)
    with cj.use_cron_store(home):
        if cmd == "jobs":
            out = cj.load_jobs()
        elif cmd == "foreign":
            out = cj.create_job(prompt="say hi", schedule="0 9 * * *", name="someone else's job", deliver="local")
        elif cmd == "set_next":
            out = cj.update_job(req["id"], {"next_run_at": req["at"]})
        elif cmd == "fire":
            from datetime import datetime
            from unittest.mock import patch
            from cron import scheduler as sch
            job = cj.get_job(req["id"])
            with patch.object(cj, "_hermes_now", return_value=datetime.fromisoformat(job["next_run_at"])):
                assert job["id"] in {j["id"] for j in cj.get_due_jobs()}
                assert cj.advance_next_run(job["id"])
                job = cj.claim_job_for_fire(job["id"], return_job=True)
                assert job
            ok, doc, final, err = sch._run_no_agent_job(job, job["id"], job["name"], None)
            out = {"ok": ok, "final": final, "err": err, "doc": doc}
print(json.dumps(out, default=str))
"""


class Sched:
    def __init__(self, home: Path, tmp_path: Path):
        h, t = tmp_path / "userhome", tmp_path / "tmp"
        h.mkdir(exist_ok=True)
        t.mkdir(exist_ok=True)
        self.home = home
        self.env = child_env({"HERMES_HOME": str(home), "HOME": str(h), "TMPDIR": str(t), "PATH": "/usr/bin:/bin",
                              "LANG": "C.UTF-8", "RUBY_NO_NETWORK": "1", "HERMES_AGENT_DIR": str(AGENT),
                              "HERMES_MACHINE_ID": "test", "HERMES_DISABLE_LAZY_INSTALLS": "1",
                              "PYTHONDONTWRITEBYTECODE": "1"})

    def __call__(self, cmd, **req):
        p = subprocess.run([sys.executable, "-I", "-B", "-c", DRIVER, str(self.home), str(self.home / "scripts")],
                           input=json.dumps({"cmd": cmd, **req}), capture_output=True, text=True, env=self.env,
                           timeout=180)
        assert p.returncode == 0, p.stderr[-3000:]
        return json.loads(p.stdout)

    def jobs(self) -> dict:
        return {j["id"]: j for j in self("jobs")}

    def fire(self, jid: str) -> dict:
        slot = self.jobs()[jid]["next_run_at"]
        self.env["RUBY_NOW"] = slot
        out = self("fire", id=jid)
        out["slot"] = slot
        return out


def make_home(tmp_path: Path) -> Path:
    home = Path(os.path.realpath(tmp_path)) / "hh" / "profiles" / "ruby"
    ws = home / "workspace"
    ws.mkdir(parents=True)
    (ws / "collectors.json").write_text(json.dumps(
        {"firewall": {"environment": "synthetic", "strict": True, "sources": {}}}))
    sd = home / "scripts"
    sd.mkdir()
    shutil.copy2(REPO / "ruby_missions.py", sd / "ruby_missions.py")
    shutil.copytree(REPO / "ruby", sd / "ruby", ignore=shutil.ignore_patterns("__pycache__"))
    return home


def daytime_slot() -> datetime:
    """The next 10:00 America/New_York that is safely in the future (inside Ruby's hours, on the 10-minute grid)."""
    now = datetime.now(ET)
    slot = now.replace(hour=10, minute=0, second=0, microsecond=0)
    return slot if slot > now + timedelta(minutes=5) else slot + timedelta(days=1)


def control(ws: Path, op: str, payload: dict) -> tuple[int, dict]:
    p = subprocess.run([sys.executable, "-B", str(REPO / "scripts" / "ruby_mission_control.py"), "--data-dir",
                        str(ws)], input=json.dumps({"op": op, "payload": payload}), capture_output=True, text=True,
                       timeout=60, env=child_env({"PATH": "/usr/bin:/bin", "HOME": str(ws.parent), "LANG": "C.UTF-8"}))
    return p.returncode, json.loads(p.stdout)


def complete(ws: Path) -> dict:
    return {m["occurrence_id"]: m for m in engine.status(ws)["missions"] if m["status"] == "complete"}


def listed(ws: Path, mid: str) -> list:
    return [a["artifact_id"] for a in engine.inspect(ws, mid)["artifacts"] if a["state"] == "listed"]


KILLER = r"""
import os, sys
from datetime import datetime
sys.path.insert(0, sys.argv[1])
from ruby.missions import engine, worker
def die(name):
    if name == "staged":
        os._exit(9)
engine._checkpoint = die
print(worker.run(sys.argv[2], now=datetime.fromisoformat(sys.argv[3])))
"""


@needs_hermes
def test_unattended_conference_journey_through_the_real_scheduler(tmp_path, monkeypatch):
    monkeypatch.delitem(sys.modules, C.BRIDGE_MODULE, raising=False)
    home = make_home(tmp_path)
    ws = home / "workspace"
    s = Sched(home, tmp_path)
    foreign = s("foreign")
    assert s("status")["state"] == "absent" and set(s.jobs()) == {foreign["id"]}   # install alone: no job

    # A registered job with nothing set up: the fire reaches the worker, which does nothing and creates nothing.
    jid = s("enable")["job_id"]
    first = daytime_slot()
    s("set_next", id=jid, at=first.isoformat())
    out = s.fire(jid)
    assert out["ok"] is True and out["err"] is None and "ruby missions" not in (out["doc"] or ""), out
    assert not (ws / "missions").exists()

    # Prior configuration only (synthetic local catalog + two occurrences); no prompt, model or Almanac later.
    real = datetime.now(timezone.utc)
    deadline = (first + timedelta(hours=30)).isoformat()
    cat = local_catalog()
    for src in cat["sources"]:
        src["as_of"] = (first - timedelta(days=1)).date().isoformat()
    doc = C.setup(ws, {"lanes": ["business"], "cleanup_consent": False}, revision=0, now=real)
    doc = C.put_catalog(ws, cat, revision=doc["revision"], now=real, replace=False)
    for occ in ("day1", "day2"):
        doc = C.put_event(ws, record(occ, deadline=deadline), revision=doc["revision"], now=real, replace=False)
    doc = C.set_enabled(ws, enabled=True, modes=C.suggested_modes(doc), revision=doc["revision"], now=real)

    out = s.fire(jid)
    assert out["ok"] is True and "ruby missions: 2 packet(s) ready" in out["doc"], out
    assert TITLE_CANARY not in json.dumps(out) and "Mira" not in json.dumps(out)
    done = complete(ws)
    assert set(done) == {"hsf:day1", "hsf:day2"}
    for occ, m in done.items():
        texts = {}
        for aid in listed(ws, m["mission_id"]):
            r = engine.read_artifact(ws, C.engine_settings(C.load(ws)), aid, now=datetime.fromisoformat(out["slot"]))
            texts[r["name"]] = r["text"]
        assert set(texts) == {"brief", "comparison", "intro1", "intro2"}
        assert "## Choice (inference)" in texts["comparison"] and texts["intro1"] != texts["intro2"]
        assert texts["intro1"].startswith("DRAFT - not sent.") and "## Most relevant sessions" in texts["brief"]

    # Move one occurrence: only its packet is invalidated; the other keeps its exact artifacts.
    keep_mid, keep_arts = done["hsf:day2"]["mission_id"], listed(ws, done["hsf:day2"]["mission_id"])
    old_mid = done["hsf:day1"]["mission_id"]
    doc = C.put_event(ws, record("day1", deadline=(first + timedelta(hours=31)).isoformat()),
                      revision=C.load(ws)["revision"], now=real, replace=True)
    out = s.fire(jid)
    assert out["ok"] is True and "1 packet(s) ready" in out["doc"], out
    done = complete(ws)
    assert done["hsf:day1"]["mission_id"] != old_mid and done["hsf:day1"]["generation"] == 2
    assert done["hsf:day2"]["mission_id"] == keep_mid and listed(ws, keep_mid) == keep_arts
    assert engine.inspect(ws, old_mid)["status"] == "superseded" and listed(ws, old_mid) == []

    # Next day (the 3 missions/day cap is used up): process death mid-run after staging, then a later on-time
    # fire recovers without a second packet.
    C.put_event(ws, record("day2", deadline=(first + timedelta(hours=32)).isoformat()),
                revision=C.load(ws)["revision"], now=real, replace=True)
    kill_at = (first + timedelta(days=1)).isoformat()
    p = subprocess.run([sys.executable, "-B", "-c", KILLER, str(home / "scripts"), str(ws), kill_at],
                       capture_output=True, text=True, timeout=120, env=child_env({"PATH": "/usr/bin:/bin",
                                                                                   "HOME": str(tmp_path)}))
    assert p.returncode == 9, (p.stdout, p.stderr)
    s("set_next", id=jid, at=(datetime.fromisoformat(kill_at) + timedelta(minutes=10)).isoformat())
    out = s.fire(jid)
    assert out["ok"] is True and "1 packet(s) ready" in out["doc"], out
    m2 = complete(ws)["hsf:day2"]
    assert m2["generation"] == 2 and m2["attempts"] <= 2 and len(listed(ws, m2["mission_id"])) == 4
    assert [m["status"] for m in engine.status(ws)["missions"]].count("complete") == 2

    # STOP after consent closes the gate (no work for a new revision); HOLD stops the fire before the worker.
    C.put_event(ws, record("day2", deadline=(first + timedelta(hours=33)).isoformat()),
                revision=C.load(ws)["revision"], now=real, replace=True)
    stop_at = datetime.now(timezone.utc).replace(microsecond=0)
    (ws / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s" + "2" * 16, "at": stop_at.isoformat(),
                                         "by": "phone", "command": "stop", "source": {}}))
    before = engine.status(ws)["missions"]
    out = s.fire(jid)
    assert out["ok"] is True and "packet" not in (out["doc"] or ""), out
    assert engine.status(ws)["missions"] == before
    (ws / "HOLD").write_text("operator hold")
    out = s.fire(jid)
    assert out["ok"] is False and "not run (held)" in out["err"], out
    (ws / "HOLD").unlink()

    # A Controls mode save (narrowing drafts) while Missions are on is not consent: the STOP still closes the gate.
    time.sleep(1.1)
    narrowed = {"local_brief": "auto", "local_drafts": "off", "deadline_check": "auto", "public_research": "off"}
    summary = control(ws, "summary", {})[1]
    assert summary["gate"] == "stopped"
    rc, res = control(ws, "configure", {"revision": summary["revision"], "enabled": True, "capabilities": narrowed})
    assert (rc, res) == (0, {"ok": True})
    out = s.fire(jid)
    assert out["ok"] is True and "packet" not in (out["doc"] or ""), out
    assert engine.status(ws)["missions"] == before and control(ws, "summary", {})[1]["gate"] == "stopped"

    # Re-consent = turning Missions off, then on (Controls' explicit review): the moved occurrence is not started
    # again because drafts are now off.
    rev = control(ws, "summary", {})[1]["revision"]
    assert control(ws, "configure", {"revision": rev, "enabled": False, "capabilities": narrowed}) == (0, {"ok": True})
    rc, res = control(ws, "configure", {"revision": rev + 1, "enabled": True, "capabilities": narrowed})
    assert (rc, res) == (0, {"ok": True})
    assert control(ws, "summary", {})[1]["gate"] is None
    out = s.fire(jid)
    assert out["ok"] is True and "packet" not in (out["doc"] or ""), out
    day2 = [m for m in engine.status(ws)["missions"] if m["occurrence_id"] == "hsf:day2"]
    assert [m["status"] for m in day2] == ["superseded", "superseded"]     # old packet withdrawn, nothing new
    summary = control(ws, "summary", {})[1]
    assert summary["capabilities"]["local_drafts"] == "off" and TITLE_CANARY not in json.dumps(summary)

    # Disable and remove the job: no further fires, the foreign job is byte-identical.
    assert s("disable")["state"] == "disabled"
    assert s("remove")["state"] == "absent"
    jobs = s.jobs()
    # Hermes' own due scan books dispatch fields on every job under the simulated clock; its definition is unchanged.
    keys = ("id", "name", "prompt", "schedule", "deliver", "enabled", "script", "no_agent", "created_at", "timezone")
    strip = lambda j: {k: j.get(k) for k in keys}  # noqa: E731
    assert set(jobs) == {foreign["id"]} and strip(jobs[foreign["id"]]) == strip(foreign)
