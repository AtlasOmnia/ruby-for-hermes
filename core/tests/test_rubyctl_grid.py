"""Controls v4 (P1.4): `rubyctl reschedule` and the narrow `rubyctl verify` "reschedule pending" rule.

A pre-v4 install has the tick on the legacy grid ``*/30 8-22 * * *`` and no per-job timezone. `verify` reports
exactly that (and only that) as "reschedule pending" with exit 0; every other schedule or timezone mismatch stays
a fault. `reschedule` brings Ruby's existing jobs to ``jobs/jobs.json`` through the supported cron API, keeps
job ids and every other field, and never touches jobs that are not Ruby's.
Needs the Hermes agent (cron store API): run with ``HERMES_AGENT_DIR`` set, or these tests are skipped.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from test_rubyctl import AGENT, PY, cron_jobs, ctl

pytestmark = pytest.mark.skipif(not (AGENT / "cron" / "jobs.py").exists(), reason="Hermes agent not present")

LEGACY_TICK = "*/30 8-22 * * *"
SPEC = {j["key"]: j for j in json.loads((Path(__file__).resolve().parents[1] / "jobs" / "jobs.json").read_text())["jobs"]}


def _install(home: Path, foreign: bool = False) -> Path:
    profile = home / "profiles" / "ruby"
    (profile / "workspace").mkdir(parents=True)
    if foreign:
        _add_foreign_job(profile)   # a baseline (pre-install) job that is not Ruby's
    r = ctl(home, "install")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    return profile


def _store(profile: Path) -> Path:
    return profile / "cron" / "jobs.json"


def _edit(profile: Path, name: str, expr: str | None = None, tz: object = "keep") -> None:
    """Edit one job in the profile's store file directly (as an older install / hand edit would leave it)."""
    doc = json.loads(_store(profile).read_text())
    for j in doc["jobs"]:
        if j["name"] == name:
            if expr is not None:
                j["schedule"]["expr"] = expr
            if tz is None:
                j.pop("timezone", None)
            elif tz != "keep":
                j["timezone"] = tz
    _store(profile).write_text(json.dumps(doc))


def _make_pre_v4(profile: Path) -> None:
    """The shape the live install has today: legacy tick grid, no timezone on any of the three jobs."""
    _edit(profile, "[ruby] Tick", LEGACY_TICK, None)
    _edit(profile, "[ruby] Shadow digest", tz=None)
    _edit(profile, "[ruby] Dream", tz=None)


def _by_name(profile: Path) -> dict:
    return {j["name"]: j for j in cron_jobs(profile)}


def _add_foreign_job(profile: Path) -> str:
    """A non-Ruby job in the same profile store, created through the supported API."""
    code = ("import os,sys,json; os.environ['HERMES_HOME']=sys.argv[1]; sys.path.insert(0, sys.argv[2]);"
            "from cron import jobs as cj\n"
            "with cj.use_cron_store(sys.argv[1]):\n"
            " j=cj.create_job(prompt='', schedule='0 9 * * *', name='[other] Job', deliver='local',"
            " script='other.py', enabled_toolsets=[], no_agent=True, catch_up=False)\n"
            "print(json.dumps(j['id']))")
    r = subprocess.run([str(PY), "-c", code, str(profile), str(AGENT)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_verify_reports_legacy_grid_and_missing_timezone_as_pending(tmp_path):
    profile = _install(tmp_path)
    _make_pre_v4(profile)
    r = ctl(tmp_path, "verify")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "VERIFY OK" in r.stdout and "NOTE reschedule pending" in r.stdout
    assert "legacy grid" in r.stdout and r.stdout.count("timezone not pinned yet") == 3


def test_verify_pending_is_narrow_everything_else_is_a_fault(tmp_path):
    profile = _install(tmp_path)
    tick = _by_name(profile)["[ruby] Tick"]["id"]
    # a tick grid that is neither the v4 grid nor the exact legacy expression
    _edit(profile, "[ruby] Tick", "*/15 8-22 * * *")
    r = ctl(tmp_path, "verify")
    assert r.returncode == 1 and "VERIFY FAILED" in r.stdout and f"job {tick} schedule=" in r.stdout
    assert "reschedule pending" not in r.stdout
    # the legacy expression is pending only for the tick: on the digest job it is a fault
    _edit(profile, "[ruby] Tick", SPEC["tick"]["schedule"])
    _edit(profile, "[ruby] Shadow digest", LEGACY_TICK)
    r = ctl(tmp_path, "verify")
    assert r.returncode == 1 and "VERIFY FAILED" in r.stdout and "reschedule pending" not in r.stdout
    # a wrong (not missing) timezone is a fault, not pending
    _edit(profile, "[ruby] Shadow digest", SPEC["digest"]["schedule"])
    _edit(profile, "[ruby] Dream", tz="Europe/London")
    r = ctl(tmp_path, "verify")
    assert r.returncode == 1 and "timezone='Europe/London'" in r.stdout and "reschedule pending" not in r.stdout
    # and pending never hides a real fault next to it
    _edit(profile, "[ruby] Dream", tz=None)
    _edit(profile, "[ruby] Tick", LEGACY_TICK)
    _edit(profile, "[ruby] Shadow digest", "0 21 * * *")
    r = ctl(tmp_path, "verify")
    assert r.returncode == 1 and "VERIFY FAILED" in r.stdout and "NOTE reschedule pending" in r.stdout


def test_reschedule_dry_run_changes_nothing(tmp_path):
    profile = _install(tmp_path)
    _make_pre_v4(profile)
    before = _store(profile).read_bytes()
    r = ctl(tmp_path, "reschedule", "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DRY RUN RESCHEDULE" in r.stdout and r.stdout.count("reschedule job ") == 3
    assert f"'{LEGACY_TICK}' tz None -> '{SPEC['tick']['schedule']}' tz 'America/New_York'" in r.stdout
    assert _store(profile).read_bytes() == before


def test_reschedule_applies_grid_and_timezone_keeps_ids_and_foreign_jobs(tmp_path):
    profile = _install(tmp_path, foreign=True)
    foreign = _by_name(profile)["[other] Job"]
    _make_pre_v4(profile)
    before = _by_name(profile)
    r = ctl(tmp_path, "reschedule")
    assert r.returncode == 0 and "RESCHEDULE OK" in r.stdout, r.stdout + r.stderr
    after = _by_name(profile)
    assert set(after) == set(before)
    for key, want in SPEC.items():
        j = after[want["name"]]
        assert j["id"] == before[want["name"]]["id"]
        assert j["schedule"]["expr"] == want["schedule"] and j.get("timezone") == want["timezone"]
        for field in ("name", "script", "deliver", "no_agent", "enabled_toolsets"):
            assert j.get(field) == before[want["name"]].get(field), (key, field)
    assert after["[other] Job"] == foreign
    r = ctl(tmp_path, "verify")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "reschedule pending" not in r.stdout
    r = ctl(tmp_path, "reschedule")
    assert r.returncode == 0 and "(nothing to do)" in r.stdout


def test_reschedule_refuses_when_a_job_is_missing(tmp_path):
    profile = _install(tmp_path)
    _make_pre_v4(profile)
    doc = json.loads(_store(profile).read_text())
    doc["jobs"] = [j for j in doc["jobs"] if j["name"] != "[ruby] Dream"]
    _store(profile).write_text(json.dumps(doc))
    before = _store(profile).read_bytes()
    r = ctl(tmp_path, "reschedule")
    assert r.returncode == 2 and "REFUSED: job missing: dream" in r.stdout
    assert _store(profile).read_bytes() == before
