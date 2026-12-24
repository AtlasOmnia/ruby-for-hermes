"""Beta 5 (G) lifecycle lane: the optional mission job (``ruby.mission_jobs``, ``ruby_missions.py``) against the REAL
installed Hermes cron store API in disposable ``HERMES_HOME`` roots (one subprocess per call, network guarded), plus
the pure rules in-process. Synthetic data only; no live profile, no real job, no network."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from child_env import child_env
from conftest import REPO
from ruby import mission_jobs as mj

AGENT = Path(os.environ.get("HERMES_AGENT_DIR") or Path(sys.prefix).parent)   # the Hermes venv's owning checkout
needs_hermes = pytest.mark.skipif(not (AGENT / "cron" / "jobs.py").exists(), reason="installed Hermes not present")

FAKE_WORKER = """
import json, os
from pathlib import Path
MODE = {mode!r}
def main():
    log = Path(__file__).resolve().parents[3] / "workspace" / "worker-fired.jsonl"
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({{"pid": os.getpid()}}) + "\\n")
    if MODE == "raise":
        raise RuntimeError("private detail must not leak")
    if MODE == "str":
        return "0"
    return 0
"""


def make_home(tmp_path: Path, worker: str | None = "ok") -> Path:
    home = Path(os.path.realpath(tmp_path)) / "hh" / "profiles" / "ruby"
    (home / "workspace").mkdir(parents=True)
    sd = home / "scripts"
    sd.mkdir()
    shutil.copy2(REPO / mj.ENTRY, sd / mj.ENTRY)
    shutil.copytree(REPO / "ruby", sd / "ruby", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.rmtree(sd / "ruby" / "missions", ignore_errors=True)   # W2's worker is provided per test, or absent
    if worker:
        put_worker(home, worker)
    return home


def put_worker(home: Path, mode: str = "ok") -> None:
    d = home / "scripts" / "ruby" / "missions"
    d.mkdir(exist_ok=True)
    if not (d / "__init__.py").exists():
        (d / "__init__.py").write_text("")
    (d / "worker.py").write_text(FAKE_WORKER.format(mode=mode))


def fired(home: Path) -> int:
    p = home / "workspace" / "worker-fired.jsonl"
    return len(p.read_text().splitlines()) if p.exists() else 0


DRIVER = r"""
import json, os, sys
from pathlib import Path
home = Path(sys.argv[1])
entry = str(home / 'scripts' / 'ruby_missions.py')
def guard(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'socket.bind', 'os.system'):
        raise PermissionError(event)
    if event == 'subprocess.Popen' and args[1][:2] != ['file', '-b']:  # croniter's platform.architecture()
        if entry not in args[1]:
            print('unexpected launcher:', args[0], file=sys.stderr)
            raise PermissionError(event)
        if args[3] is None:
            return
        for key in ('HOME', 'HERMES_HOME', 'TMPDIR', 'RUBY_NO_NETWORK', 'PYTHONDONTWRITEBYTECODE', 'RUBY_NOW'):
            if key in os.environ:
                args[3][key] = os.environ[key]
sys.addaudithook(guard)
sys.path.insert(0, sys.argv[2])
from ruby import ideas, mission_jobs as mj
req = json.loads(sys.stdin.read())
cmd = req["cmd"]
if cmd == "status":
    out = mj.status(home)
elif cmd == "preview":
    out = mj.preview(home, req["op"])
elif cmd in ("enable", "disable", "remove", "recover"):
    out = getattr(mj, cmd)(home)
else:
    cj = ideas.cron_api(home)
    with cj.use_cron_store(home):
        if cmd == "crash":
            at = req["at"]
            def after(obj, name):
                orig = getattr(obj, name)
                def boom(*a, **k):
                    orig(*a, **k)
                    os._exit(9)
                setattr(obj, name, boom)
            if at == "after_intent":
                after(mj, "_intent")
            else:
                after(cj, {"after_create": "create_job", "after_pause": "pause_job", "after_remove": "remove_job",
                           "after_resume": "update_job"}[at])
            out = getattr(mj, req["verb"])(home, cj=cj)
        elif cmd == "jobs":
            out = cj.load_jobs()
        elif cmd == "foreign":
            out = cj.create_job(prompt="say hi", schedule="0 9 * * *", name="someone else's job", deliver="local")
        elif cmd == "clone":   # a job with Ruby's exact fixed definition under a chosen name
            out = cj.create_job(schedule=mj.CADENCE, name=req["name"], timezone=ideas.tz_name(), **mj.FIXED)
        elif cmd == "update":
            out = cj.update_job(req["id"], req["updates"])
        elif cmd == "downtime":
            from datetime import datetime, timedelta
            from unittest.mock import patch
            job = cj.get_job(req["id"])
            later = datetime.fromisoformat(job["next_run_at"]) + timedelta(hours=req["hours"])
            with patch.object(cj, "_hermes_now", return_value=later):
                due = [j["id"] for j in cj.get_due_jobs()]
            out = {"due": due, "job": cj.get_job(req["id"]), "later": later.isoformat()}
        elif cmd == "fire":
            from datetime import datetime
            from unittest.mock import patch
            from cron import scheduler as sch
            job = cj.get_job(req["id"])
            if req.get("due"):
                with patch.object(cj, "_hermes_now", return_value=datetime.fromisoformat(job["next_run_at"])):
                    assert job["id"] in {j["id"] for j in cj.get_due_jobs()}
                    assert cj.advance_next_run(job["id"])
                    job = cj.claim_job_for_fire(job["id"], return_job=True)
                    assert job
            ok, doc, final, err = sch._run_no_agent_job(job, job["id"], job["name"], None)
            out = {"ok": ok, "final": final, "err": err, "doc": doc}
print(json.dumps(out, default=str))
"""


def env_for(tmp_path: Path, home: Path, **extra) -> dict:
    h, t = tmp_path / "userhome", tmp_path / "tmp"
    h.mkdir(exist_ok=True)
    t.mkdir(exist_ok=True)
    return child_env({"HERMES_HOME": str(home), "HOME": str(h), "TMPDIR": str(t), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
            "RUBY_NO_NETWORK": "1", "HERMES_AGENT_DIR": str(AGENT), "HERMES_MACHINE_ID": "test",
            "HERMES_DISABLE_LAZY_INSTALLS": "1", "PYTHONDONTWRITEBYTECODE": "1", **extra})


class Sched:
    def __init__(self, home: Path, tmp_path: Path):
        self.home, self.env = home, env_for(tmp_path, home)

    def popen(self, cmd, **req):
        p = subprocess.Popen([sys.executable, "-I", "-B", "-c", DRIVER, str(self.home), str(self.home / "scripts")],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             env=self.env)
        assert p.stdin is not None
        p.stdin.write(json.dumps({"cmd": cmd, **req}))
        p.stdin.close()
        return p

    def __call__(self, cmd, rc=0, **req):
        p = subprocess.run([sys.executable, "-I", "-B", "-c", DRIVER, str(self.home), str(self.home / "scripts")],
                           input=json.dumps({"cmd": cmd, **req}), capture_output=True, text=True, env=self.env,
                           timeout=120)
        assert p.returncode == rc, p.stderr[-2000:]
        return json.loads(p.stdout) if rc == 0 else p

    def jobs(self) -> dict:
        return {j["id"]: j for j in self("jobs")}

    def registry(self) -> dict:
        return json.loads((self.home / "workspace" / mj.DIRNAME / mj.REGISTRY).read_text())

    def entry(self, **env):
        """A manual (unscheduled) start of the installed entry, as an operator or another job might do."""
        return subprocess.run([sys.executable, "-B", str(self.home / "scripts" / mj.ENTRY)], capture_output=True,
                              text=True, timeout=60, env={**self.env, **env}, cwd=str(self.home))


@pytest.fixture
def home(tmp_path):
    return make_home(tmp_path)


@pytest.fixture
def s(home, tmp_path):
    return Sched(home, tmp_path)


# ---------------------------------------------------------------- pure rules (in-process)

def test_entry_pin_shipping_and_lazy_worker_import():
    import rubyctl
    assert hashlib.sha256((REPO / mj.ENTRY).read_bytes()).hexdigest() == mj.ENTRY_SHA256
    src = rubyctl.sources()
    assert {"ruby_missions.py", "ruby/mission_jobs.py"} <= set(src)
    assert "scripts/ruby_missions.py" not in src and "ruby_missions.py" not in rubyctl.HANDS_ONLY
    text = (REPO / "ruby" / "mission_jobs.py").read_text()
    assert "import ruby.missions" not in text and "from .missions" not in text and "from ruby.missions" not in text
    assert mj.WORKER_MODULE == "ruby.missions.worker"
    assert mj.FIXED["catch_up"] is False and mj.FIXED["no_agent"] is True and mj.FIXED["prompt"] == ""
    assert mj.FIXED["deliver"] == mj.FIXED["failure_deliver"] == "local" and mj.CADENCE == "*/10 * * * *"
    # Outside an installed profile layout, or with any argument, the entry exits before importing anything.
    for argv in ([], ["--run"]):
        r = subprocess.run([sys.executable, "-B", str(REPO / mj.ENTRY), *argv], capture_output=True, text=True,
                           timeout=60, env={"PATH": "/usr/bin:/bin"})
        assert r.returncode == 1 and r.stdout == ""


def test_latest_start_is_15_minutes_before_the_deadline():
    d = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
    assert mj.latest_start(d) == d - timedelta(minutes=15)
    assert mj.may_start(d - timedelta(minutes=16), d) and not mj.may_start(d - timedelta(minutes=15), d)
    assert not mj.may_start(d + timedelta(hours=3), d)       # after downtime: no catch-up
    with pytest.raises(mj.MissionJobError):
        mj.latest_start(datetime(2026, 12, 20, 9, 0))
    with pytest.raises(mj.MissionJobError):
        mj.may_start(datetime(2026, 12, 20, 8, 0), d)


def test_registry_shape_is_strict(tmp_path):
    data = tmp_path / "ws"
    data.mkdir()
    assert mj.load(data) == mj.empty() and not (data / mj.DIRNAME).exists()   # reading creates nothing
    (data / mj.DIRNAME).mkdir()
    for bad in ({**mj.empty(), "extra": 1}, {**mj.empty(), "state": "enabled"},
                {**mj.empty(), "pending": {"op": "create", "name": "[ruby-missions x]", "job_id": None,
                                           "at": "2026-12-15T00:00:00+00:00", "before": "absent"}},
                {**mj.empty(), "seq": True}):
        (data / mj.DIRNAME / mj.REGISTRY).write_text(json.dumps(bad))
        with pytest.raises(mj.MissionJobError) as exc:
            mj.load(data)
        assert exc.value.code == "registry_invalid"


# ---------------------------------------------------------------- real Hermes cron store (subprocess, disposable)

@needs_hermes
def test_status_on_fresh_profile_creates_nothing(s, home):
    st = s("status")
    assert st["ok"] and st["state"] == "absent" and st["job_id"] is None and st["authorizes_execution"] is False
    assert st["worker_installed"] is True and st["entry_installed"] is True and st["catch_up"] is False
    assert s("preview", op="enable")["ok"]
    assert not (home / "workspace" / mj.DIRNAME).exists() and not (home / "cron" / "jobs.json").exists()
    r = s.entry()                                     # a stray start with nothing registered
    assert r.returncode == 1 and r.stdout.strip() == "ruby missions: not run (not_enabled)"
    assert fired(home) == 0


@needs_hermes
def test_enable_refuses_without_worker_then_registers_exactly_one_job(tmp_path):
    home = make_home(tmp_path, worker=None)
    s = Sched(home, tmp_path)
    foreign = s("foreign")
    res = s("enable")
    assert res == {"ok": False, "code": "worker_missing"}
    assert set(s.jobs()) == {foreign["id"]} and s("status")["pending"] is None
    assert not (home / "workspace" / mj.DIRNAME / mj.REGISTRY).exists()     # refused before any intent
    put_worker(home)
    res = s("enable")
    assert res["ok"] and res["changed"] and res["state"] == "enabled"
    jobs = s.jobs()
    assert set(jobs) == {foreign["id"], res["job_id"]}
    j = jobs[res["job_id"]]
    assert mj.NAME_RE.match(j["name"]) and j["script"] == mj.ENTRY and j["no_agent"] is True and j["prompt"] == ""
    assert j["deliver"] == "local" and j["failure_deliver"] == "local" and j["enabled_toolsets"] == []
    assert j["catch_up"] is False and j["grace_minutes"] == 0 and j["attach_to_session"] is False
    assert j["schedule"]["expr"] == "*/10 * * * *" and j["timezone"] == "America/New_York" and j["enabled"] is True
    nxt = datetime.fromisoformat(j["next_run_at"])
    assert nxt > datetime.now(timezone.utc) and nxt.minute % 10 == 0
    for _ in range(2):                                # repeated enable: same single job
        again = s("enable")
        assert again["ok"] and again["job_id"] == res["job_id"] and again["changed"] is False
    assert set(s.jobs()) == {foreign["id"], res["job_id"]}
    assert s.jobs()[foreign["id"]] == jobs[foreign["id"]]
    st = s("status")
    assert st["ownership"] == "ok" and st["scheduler"] == "active" and st["pending"] is None


@needs_hermes
def test_concurrent_enables_create_one_job(s):
    procs = [s.popen("enable") for _ in range(5)]
    outs = []
    for p in procs:
        assert p.stdout is not None
        outs.append(json.loads(p.stdout.read()))
        assert p.wait(timeout=120) == 0
    ok = [o for o in outs if o["ok"]]
    assert ok and all(o["job_id"] == ok[0]["job_id"] for o in ok), outs
    assert all(o["ok"] or o["code"] == "busy" for o in outs), outs
    assert len(s.jobs()) == 1 and s.registry()["job_id"] == ok[0]["job_id"]


@needs_hermes
def test_interrupted_registration_before_create_is_cleared_and_retried(s, home):
    p = s("crash", rc=9, verb="enable", at="after_intent")
    assert p.returncode == 9
    reg = s.registry()
    assert reg["pending"]["op"] == "create" and reg["job_id"] is None and s.jobs() == {}
    assert s("status")["pending"] == "create"
    r = s.entry()
    assert r.returncode == 1 and "registration_pending" in r.stdout
    res = s("enable")                                 # reconciles (nothing reached the store), then creates
    assert res["ok"] and res["changed"] and len(s.jobs()) == 1
    assert s.registry()["pending"] is None and s.registry()["name"] != reg["pending"]["name"]


@needs_hermes
def test_crash_after_create_adopts_only_the_exact_owned_job(s):
    foreign = s("foreign")
    s("crash", rc=9, verb="enable", at="after_create")
    reg = s.registry()
    assert reg["pending"]["op"] == "create" and reg["job_id"] is None
    created = [j for j in s.jobs().values() if j["name"] == reg["pending"]["name"]]
    assert len(created) == 1
    rec = s("recover")
    assert rec["ok"] and rec["changed"] and rec["job_id"] == created[0]["id"] and rec["state"] == "enabled"
    for _ in range(2):
        assert s("enable")["job_id"] == created[0]["id"]
    assert set(s.jobs()) == {foreign["id"], created[0]["id"]}
    assert s("status")["ownership"] == "ok"


@needs_hermes
def test_interrupted_create_never_adopts_a_changed_or_duplicate_job(s, tmp_path):
    s("crash", rc=9, verb="enable", at="after_create")
    name = s.registry()["pending"]["name"]
    jid = next(iter(s.jobs()))
    s("update", id=jid, updates={"prompt": "Now also email my boss."})       # hand-edited after the crash
    before = s.jobs()
    assert s("recover") == {"ok": False, "code": "needs_review"}
    assert s("enable") == {"ok": False, "code": "needs_review"}
    assert s("remove") == {"ok": False, "code": "needs_review"}
    assert s.jobs() == before and s.registry()["pending"]["name"] == name

    other = Sched(make_home(tmp_path / "b"), tmp_path / "b")                 # two exact clones of the name
    other("crash", rc=9, verb="enable", at="after_intent")
    name2 = other.registry()["pending"]["name"]
    other("clone", name=name2)
    other("clone", name=name2)
    before2 = other.jobs()
    assert other("recover") == {"ok": False, "code": "needs_review"} and other.jobs() == before2
    assert other("status")["pending"] == "create"


@needs_hermes
def test_foreign_and_lookalike_jobs_are_never_touched(s):
    foreign = s("foreign")
    impostor = s("clone", name="[ruby-missions m0000000000000000]")     # exact definition, not registered
    before = {k: v for k, v in s.jobs().items()}
    res = s("enable")
    assert res["ok"] and res["job_id"] not in before
    assert s("disable")["ok"] and s("enable")["ok"] and s("remove")["ok"]
    after = s.jobs()
    assert set(after) == set(before) and after[foreign["id"]] == before[foreign["id"]]
    assert after[impostor["id"]] == before[impostor["id"]]
    assert s("remove") == {"ok": True, "state": "absent", "job_id": None, "changed": False}


@needs_hermes
def test_disable_reenable_remove_and_hand_edited_job_left_alone(s, home):
    jid = s("enable")["job_id"]
    d = s("disable")
    assert d["ok"] and d["changed"] and d["state"] == "disabled"
    j = s.jobs()[jid]
    assert j["enabled"] is False and j["state"] == "paused" and j["paused_reason"] == mj.PAUSE_REASON
    assert s("disable")["changed"] is False
    r = s.entry()
    assert r.returncode == 1 and "not_enabled" in r.stdout and fired(home) == 0
    e = s("enable")                                   # resumes the same job at a future slot (no missed replay)
    assert e["ok"] and e["changed"] and e["job_id"] == jid
    j = s.jobs()[jid]
    assert j["enabled"] is True and datetime.fromisoformat(j["next_run_at"]) > datetime.now(timezone.utc)
    s("update", id=jid, updates={"schedule": "* * * * *"})                    # hand edit
    assert s("status")["ownership"] == "drift"
    for verb in ("enable", "disable", "remove"):
        assert s(verb) == {"ok": False, "code": "job_drift"}
    assert jid in s.jobs()
    r = s.entry()
    assert r.returncode == 1 and "job_drift" in r.stdout and fired(home) == 0
    s("update", id=jid, updates={"schedule": mj.CADENCE})
    rm = s("remove")
    assert rm["ok"] and rm["changed"] and jid not in s.jobs() and s.registry()["state"] == "absent"


@needs_hermes
def test_interrupted_pause_and_remove_reconcile_from_the_store(s):
    jid = s("enable")["job_id"]
    s("crash", rc=9, verb="disable", at="after_pause")
    assert s.registry()["pending"]["op"] == "pause"
    rec = s("recover")
    assert rec["ok"] and rec["state"] == "disabled" and s.jobs()[jid]["enabled"] is False
    s("crash", rc=9, verb="enable", at="after_resume")
    assert s("recover")["state"] == "enabled" and s.jobs()[jid]["enabled"] is True
    s("crash", rc=9, verb="remove", at="after_remove")
    assert s.registry()["pending"]["op"] == "remove" and jid not in s.jobs()
    rec = s("recover")
    assert rec["ok"] and rec["state"] == "absent" and s.registry()["pending"] is None


@needs_hermes
def test_only_an_on_time_scheduled_fire_reaches_the_worker(s, home):
    jid = s("enable")["job_id"]
    r = s.entry()                                     # manual start: no live fire claim
    assert r.returncode == 1 and r.stdout.strip() == "ruby missions: not run (not_scheduled_fire)"
    slot = s.jobs()[jid]["next_run_at"]
    s.env["RUBY_NOW"] = slot
    out = s("fire", id=jid, due=True)
    assert out["ok"] is True and out["err"] is None and "silent" in out["doc"], out
    assert fired(home) == 1
    again = s("fire", id=jid)                         # the same claimed slot fired again: never a second start
    assert fired(home) == 1 and again["ok"] is False and "not run (already_started)" in again["err"], again
    # HOLD, a missing worker and a malformed worker all fail closed before or around the worker call.
    (home / "workspace" / "HOLD").write_text("2026-12-15T00:00:00-05:00")
    s.env["RUBY_NOW"] = s.jobs()[jid]["next_run_at"]
    held = s("fire", id=jid, due=True)
    assert held["ok"] is False and "not run (held)" in held["err"] and fired(home) == 1
    (home / "workspace" / "HOLD").unlink()
    shutil.rmtree(home / "scripts" / "ruby" / "missions")
    s.env["RUBY_NOW"] = s.jobs()[jid]["next_run_at"]
    gone = s("fire", id=jid, due=True)
    assert gone["ok"] is False and "not run (worker_unavailable)" in gone["err"] and fired(home) == 1
    for mode, code in (("str", "worker_result_invalid"), ("raise", "worker_failed:RuntimeError")):
        put_worker(home, mode)
        s.env["RUBY_NOW"] = s.jobs()[jid]["next_run_at"]
        bad = s("fire", id=jid, due=True)
        assert bad["ok"] is False and f"not run ({code})" in bad["err"], bad
        assert "private detail" not in json.dumps(bad)
    assert fired(home) == 3                           # the two malformed workers ran; nothing else did


@needs_hermes
def test_wake_after_downtime_never_replays_missed_slots(s, home):
    jid = s("enable")["job_id"]
    slot = s.jobs()[jid]["next_run_at"]
    out = s("downtime", id=jid, hours=3)
    if jid in out["due"]:                             # whatever Hermes decides, it is not an on-time dispatch
        assert out["job"]["last_dispatch"]["kind"] != "on_time"
    else:
        assert datetime.fromisoformat(out["job"]["next_run_at"]) > datetime.fromisoformat(out["later"])
    assert out["job"]["next_run_at"] != slot
    s.env["RUBY_NOW"] = out["later"]
    r = s.entry()
    assert r.returncode == 1 and "not_scheduled_fire" in r.stdout and fired(home) == 0
