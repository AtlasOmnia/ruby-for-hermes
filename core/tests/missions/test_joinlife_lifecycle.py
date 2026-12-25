"""lifecyclejoin: installed payloads, default-off, the uninstall race, revocation before disable / uninstall and
rollback to the Beta 4 (b511cd1) Hands executor. Real ``rubyctl.py`` / ``handsctl.py`` subprocesses in disposable
Hermes homes with the read-only Hermes cron store API and a fake ``hermes`` CLI; synthetic data, no socket.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from child_env import privacy_gaps
from conftest import REPO
from test_joinlife_support import (BASELINE, HAS_HERMES, InstalledWorld, at, cron_jobs, handsctl, rubyctl)
from test_reply_support import T0, ReplyWorld

from ruby import mission_bridge as mb, mission_jobs as mj

pytestmark = pytest.mark.skipif(not HAS_HERMES, reason="installed Hermes not present")

RACE_DRIVER = r"""
import subprocess, sys
repo, args = sys.argv[1], sys.argv[2:]
sys.path.insert(0, repo)
import rubyctl
original = rubyctl._uninstall
def concurrent_enable_then_continue(*a, **k):
    # the window between the mission job phase and the archive: another operator shell runs `missions enable`
    r = subprocess.run([sys.executable, "-B", repo + "/rubyctl.py", "missions", "enable", *args[-2:]],
                       capture_output=True, text=True, timeout=120)
    print("CONCURRENT ENABLE rc=%d: %s" % (r.returncode, r.stdout.strip().replace("\n", " | ")))
    return original(*a, **k)
rubyctl._uninstall = concurrent_enable_then_continue
sys.argv = [repo + "/rubyctl.py", *args]
sys.exit(rubyctl.main())
"""


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _home(tmp_path) -> Path:
    hh = Path(os.path.realpath(tmp_path)) / "hh"
    (hh / "profiles" / "ruby" / "workspace").mkdir(parents=True)
    return hh


def mission_job_ids(profile: Path) -> list:
    return [j["id"] for j in cron_jobs(profile) if j.get("script") == mj.ENTRY]


def test_installed_payloads_are_complete_isolated_and_default_off(tmp_path):
    hh = _home(tmp_path)
    r = rubyctl(hh, tmp_path, "install", "--production")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    r = handsctl(hh, "install")
    assert r.returncode == 0 and "SETUP INCOMPLETE" in r.stdout, r.stdout + r.stderr
    ruby, hands = hh / "profiles" / "ruby", hh / "profiles" / "ruby-hands"

    # Ruby's manifest ships the whole trusted mission side (issuer, bridge, job entry, worker, Hands guard contract)
    # byte-identical to the source, and none of the executor-only Hands modules
    files = json.loads((ruby / "workspace" / "manifest.json").read_text())["files"]
    rel = {Path(f).relative_to(ruby / "scripts").as_posix(): h for f, h in files.items()
           if Path(f).is_relative_to(ruby / "scripts")}
    for need in ("ruby_missions.py", "ruby/mission_bridge.py", "ruby/mission_issuer.py", "ruby/mission_jobs.py",
                 "ruby/missions/worker.py", "ruby/missions/engine.py", "ruby/missions/permissions.py",
                 "ruby/hands/mission_guard.py", "ruby/hands/protocol.py", "ruby/hands/queue.py", "ruby/tick.py",
                 "ruby/feedback.py"):
        assert rel.get(need) == sha(REPO / need), need
    assert not {"ruby/hands/executor.py", "ruby/hands/todoist.py", "ruby/hands/log.py"} & set(rel)
    # Hands' manifest is exactly the executor's small closure
    hfiles = json.loads((hands / "workspace" / "hands-manifest.json").read_text())["files"]
    hrel = {Path(f).relative_to(hands / "scripts").as_posix() for f in hfiles}
    assert hrel == {"ruby_hands.py", "ruby/__init__.py"} | {f"ruby/hands/{p.name}"
                                                            for p in (REPO / "ruby" / "hands").glob("*.py")}

    # the installed Ruby package imports its mission side from the profile alone
    probe = ("import sys, json; sys.path.insert(0, sys.argv[1]);"
             "import ruby.tick, ruby.feedback, ruby.mission_bridge, ruby.mission_jobs, ruby.missions.worker;"
             "print(json.dumps(sorted({m.__file__ for n, m in sys.modules.items()"
             " if (n == 'ruby' or n.startswith('ruby.')) and getattr(m, '__file__', None)})))")
    out = subprocess.run([sys.executable, "-I", "-B", "-c", probe, str(ruby / "scripts")], capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    loaded = json.loads(out.stdout)
    assert loaded and all(str(Path(f).resolve()).startswith(str((ruby / "scripts").resolve())) for f in loaded)

    # default off everywhere: no mission job, no mission state, no Hands mission block or area, nothing enrolled
    ws = ruby / "workspace"
    assert not [n for n in (mj.DIRNAME, "missions", mb.STATE) if (ws / n).exists()]
    assert mission_job_ids(ruby) == [] and all(j["enabled"] is False for j in cron_jobs(ruby))
    assert all(j["enabled"] is False for j in cron_jobs(hands))
    assert not (hands / "workspace" / "hands.json").exists()
    st = json.loads(handsctl(hh, "missions", "status", "--json").stdout)
    assert st["enabled"] is False and st["areas"] is False and st["grant_source"] is False
    r = rubyctl(hh, tmp_path, "status")
    assert "mission job: not registered" in r.stdout and "mission actions: not enrolled" in r.stdout, r.stdout

    # bounded explicit Hands opt-in: refused without the user's grant source (never written by handsctl)
    r = handsctl(hh, "missions", "enable", "--profile", "ruby", "--lane", "personal")
    assert r.returncode == 2 and "no grant_source" in r.stdout and not (hands / "workspace" / "hands.json").exists()
    cfg = {"grant_source": {"chat_id": "424242", "user_ids": ["424242"]}, "budgets": {"todoist.reschedule":
                                                                                         {"tasks_per_day": 3}}}
    (hands / "workspace" / "hands.json").write_text(json.dumps(cfg))
    for bad in (["--profile", "ruby"], ["--profile", "Ruby!", "--lane", "personal"],
                ["--profile", "ruby", "--lane", "personal", "--lane", "personal"], ["--lane", "personal"]):
        r = handsctl(hh, "missions", "enable", *bad)
        assert r.returncode == 2 and json.loads((hands / "workspace" / "hands.json").read_text()) == cfg, bad
    assert handsctl(hh, "missions", "enable", "--profile", "ruby", "--lane", "personal", "--dry-run").returncode == 0
    assert json.loads((hands / "workspace" / "hands.json").read_text()) == cfg
    r = handsctl(hh, "missions", "enable", "--profile", "ruby", "--lane", "personal")
    assert r.returncode == 0, r.stdout + r.stderr
    doc = json.loads((hands / "workspace" / "hands.json").read_text())
    assert {k: v for k, v in doc.items() if k != "missions"} == cfg
    assert privacy_gaps(hands / "workspace" / "hands.json", 0o600) == []
    area = hands / "workspace" / "queue" / "missions"
    assert [privacy_gaps(area / d, 0o700) for d in ("", "bindings", "revocations", "receipts")] == [[]] * 4
    assert sorted(p.name for p in (hands / "workspace" / "queue" / "grants").iterdir()) == ["used", "voided"]
    assert handsctl(hh, "verify").returncode == 0
    r = handsctl(hh, "status")
    assert "mission dispatch: on (profile ruby, lanes personal)" in r.stdout, r.stdout
    r = handsctl(hh, "missions", "disable")
    assert r.returncode == 0 and json.loads((hands / "workspace" / "hands.json").read_text()) == cfg


def test_uninstall_race_a_concurrent_enable_cannot_strand_a_mission_job(tmp_path):
    hh = _home(tmp_path)
    profile = hh / "profiles" / "ruby"
    assert rubyctl(hh, tmp_path, "install").returncode == 0
    r = rubyctl(hh, tmp_path, "missions", "enable")
    assert r.returncode == 0 and "MISSIONS ENABLE OK" in r.stdout, r.stdout + r.stderr
    assert len(mission_job_ids(profile)) == 1
    r = rubyctl(hh, tmp_path, "uninstall", script=RACE_DRIVER)
    assert "CONCURRENT ENABLE rc=2" in r.stdout and "entry_missing" in r.stdout, r.stdout + r.stderr
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout, r.stdout + r.stderr
    assert mission_job_ids(profile) == [] and cron_jobs(profile) == []
    assert not (profile / "workspace" / mj.DIRNAME).exists() and not (profile / "scripts" / mj.ENTRY).exists()
    archive, = (profile / "ruby-archive").iterdir()
    assert json.loads((archive / mj.DIRNAME / mj.REGISTRY).read_text())["state"] == "absent"
    r = rubyctl(hh, tmp_path, "missions", "enable")                 # after uninstall: still nothing registers
    assert r.returncode == 2 and cron_jobs(profile) == []


def _ruby_with_offer(tmp_path, monkeypatch):
    w = ReplyWorld(tmp_path, monkeypatch, configured=False)
    r = rubyctl(w.base, tmp_path, "install")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    w.configure()                                     # missions opted in after install (install refuses state)
    _, view = w.ready_offer()
    assert w.approve(view)["state"] == "published"
    return w, view, w.request_of(view["offer_id"])


def _ruby_now(home, tmp, *args, now):
    from test_joinlife_support import clean_env, fake_hermes
    env = clean_env(HOME=str(tmp / "userhome"), RUBY_HERMES_BIN=str(fake_hermes(tmp)),
                    FAKE_HERMES_LOG=str(tmp / "fake.log"), RUBY_NOW=now.isoformat())
    (tmp / "userhome").mkdir(exist_ok=True)
    return subprocess.run([sys.executable, "-B", str(REPO / "rubyctl.py"), *args, "--hermes-home", str(home)],
                          capture_output=True, text=True, timeout=180, cwd=str(home), env=env)


def test_missions_disable_revokes_outstanding_approvals_before_stopping(tmp_path, monkeypatch):
    w, view, rid = _ruby_with_offer(tmp_path, monkeypatch)
    r = _ruby_now(w.base, tmp_path, "missions", "disable", now=at(3))
    assert r.returncode == 0 and "every outstanding approval revoked at Hands" in r.stdout, r.stdout + r.stderr
    w.run_hands(at(4))
    assert w.provider.calls == [] and w.response(rid)["code"] == "mission:revoked"
    assert "revocations pending 0" in _ruby_now(w.base, tmp_path, "status", now=at(5)).stdout


def test_uninstall_refuses_until_the_revocation_reaches_hands_then_revokes_and_archives(tmp_path, monkeypatch):
    w, view, rid = _ruby_with_offer(tmp_path, monkeypatch)
    profile = w.base / "profiles" / "ruby"
    jobs_before = cron_jobs(profile)
    rev = w.root / "missions" / "revocations"
    w.conn.close()                                    # Ruby is stopped: Windows refuses to archive a store in use
    os.rename(rev, rev.with_name("revocations-away"))
    r = _ruby_now(w.base, tmp_path, "uninstall", now=at(3))
    assert r.returncode == 2 and "could not be revoked at Hands; nothing was changed" in r.stdout, r.stdout
    assert (profile / "workspace" / "manifest.json").exists() and cron_jobs(profile) == jobs_before
    assert (profile / "workspace" / mb.STATE).is_dir()
    os.rename(rev.with_name("revocations-away"), rev)
    r = _ruby_now(w.base, tmp_path, "uninstall", now=at(4))
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout, r.stdout + r.stderr
    assert "every outstanding approval revoked at Hands" in r.stdout
    archive, = (profile / "ruby-archive").iterdir()
    assert (archive / mb.STATE / "mission_authority.db").is_file() and not (profile / "workspace" / mb.STATE).exists()
    w.run_hands(at(5))
    assert w.provider.calls == [] and w.response(rid)["status"] == "refused"
    # Ruby's workspace is archived too (so Hands now refuses earlier, on environment); the revocation itself must
    # still be at Hands and deny this exact binding on its own
    from ruby.hands import authority, mission_guard
    docs = [authority.read_json(p) for p in sorted((w.root / "missions" / "revocations").glob("r*.json"))]
    binding = mission_guard.load_binding(w.root, rid)
    assert [d["kind"] for d in docs] == ["all"] and mission_guard.denied_by(docs, binding) == "mission:revoked"
    r = rubyctl(w.base, tmp_path, "install")                         # everything was archived: reinstall works
    assert r.returncode == 0, r.stdout


def _git_show(rev: str, path: str) -> bytes:
    out = subprocess.run(["git", "-C", str(REPO), "show", f"{rev}:core/{path}"], capture_output=True, timeout=60)
    if out.returncode != 0:
        pytest.skip(f"Beta 4 pin {rev[:7]} not available in this clone")
    return out.stdout


def _rollback_hands_package(w) -> None:
    """Put the Beta 4 (b511cd1) Hands package in place of the installed one, as a downgrade would."""
    listed = subprocess.run(["git", "-C", str(REPO), "ls-tree", "--full-tree", "--name-only", BASELINE, "core/ruby/hands/"],
                            capture_output=True, text=True, timeout=60)
    if listed.returncode != 0:
        pytest.skip("Beta 4 pin not available in this clone")
    scripts = w.hands_profile / "scripts"
    old = {Path(p).relative_to("core").as_posix() for p in listed.stdout.split()} | {"scripts/ruby_hands.py",
                                                                                      "ruby/__init__.py"}
    for f in (scripts / "ruby" / "hands").glob("*.py"):
        f.unlink()
    for rel in sorted(old):
        dst = scripts / ("ruby_hands.py" if rel == "scripts/ruby_hands.py" else rel)
        dst.write_bytes(_git_show(BASELINE, rel))
    assert not (scripts / "ruby" / "hands" / "mission_guard.py").exists()


def test_rollback_to_beta4_hands_never_runs_a_queued_mission_request(tmp_path, monkeypatch):
    w = InstalledWorld(tmp_path, monkeypatch)
    assert w.install_hands().returncode == 0
    assert w.hands_cli("missions", "enable", "--profile", "ruby", "--lane", "personal").returncode == 0
    w.enroll(at(-19))
    mid = w.mission()
    view = w.propose(mid, now=at(0))
    assert w.deliver(view["offer_id"], at(0))["ok"]
    assert w.inbound(view["offer_id"], f"approve {view['confirm_code']}", now=at(2))["state"] == "published"
    rid = w.request_of(view["offer_id"])
    grant_files = w.grants()
    assert w.incoming() == [f"{rid}.json"] and len(grant_files) == 1

    # documented rollback: switch Hands' mission dispatch off first (latch + block removed), then downgrade
    assert w.hands_cli("missions", "disable", now=at(2.5)).returncode == 0
    _rollback_hands_package(w)
    counts = w.run_hands(at(3))                         # the Beta 4 executor, from the installed profile only
    assert w.todo()["calls"] == [], counts
    resp = w.response(rid)
    assert resp["status"] == "rejected" and resp["code"] == "schema:v", resp
    assert w.grants() == grant_files                     # the mission grant was never consumed
    assert "ruby.hands.mission_guard" not in w.todo()["modules"]

    # upgrade back to Beta 5 and opt in again: the old request stays finished, nothing is replayed
    r = w.hands_cli("upgrade", "--force")
    assert r.returncode == 0, r.stdout + r.stderr        # installed correctly; this world has no Todoist token
    assert r.stdout.splitlines()[-1] == "SETUP INCOMPLETE (installed correctly): missing TODOIST_API_TOKEN", r.stdout
    assert w.hands_cli("missions", "enable", "--profile", "ruby", "--lane", "personal", now=at(4)).returncode == 0
    w.run_hands(at(5))
    w.run_hands(at(6))
    assert w.todo()["calls"] == [] and w.response(rid)["code"] == "schema:v"


def test_beta4_hands_fails_closed_on_a_mission_block_left_in_place(tmp_path, monkeypatch):
    w = InstalledWorld(tmp_path, monkeypatch)
    assert w.install_hands().returncode == 0
    assert w.hands_cli("missions", "enable", "--profile", "ruby", "--lane", "personal").returncode == 0
    w.enroll(at(-19))
    view = w.propose(w.mission(), now=at(0))
    assert w.deliver(view["offer_id"], at(0))["ok"]
    assert w.inbound(view["offer_id"], f"approve {view['confirm_code']}", now=at(2))["state"] == "published"
    _rollback_hands_package(w)                           # no `missions disable` first
    assert w.run_hands(at(3)) == {"failed": 1}           # unknown hands.json key: the Beta 4 executor runs nothing
    assert w.todo()["calls"] == [] and len(w.incoming()) == 1
