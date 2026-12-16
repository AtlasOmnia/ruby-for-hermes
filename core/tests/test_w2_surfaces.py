"""W2 surfaces: Ruby's scheduled jobs follow the workspace time zone (validated v4 ``hours.timezone``, legacy default).

`rubyctl install` / `upgrade` pin the zone on the jobs they create, `rubyctl reschedule` moves existing jobs to it
(schedule + timezone only: ids, pause state and every other field kept, foreign jobs untouched), and `rubyctl verify`
reports a settings zone the jobs have not followed yet as "reschedule pending" (a Controls save never moves jobs).
With the zone on the job, Hermes evaluates the */30 grids on the user's wall clock, so checks land on :00/:30 local
even in 45-minute zones, and the digest / dream grids are local evening / night.

Ruby's baseline validator still refuses every zone but America/New_York. Foreign settings are therefore written and
read through a TEST-ONLY seam (``hours.validate`` with ``runtime_tz=None``, as in ``test_zone_portability.py``): in
process for the save, and in the rubyctl subprocess through a launcher that applies the same patch before running
``rubyctl.py`` unmodified. Without the seam the real CLI refuses the file and keeps the legacy zone (tested).
Needs the Hermes agent (cron store API): run with ``HERMES_AGENT_DIR`` set, or these tests are skipped.
"""
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from conftest import REPO
from ruby import controls, hours as H
from test_rubyctl import AGENT, PY, cron_jobs, ctl, fake_hermes

pytestmark = pytest.mark.skipif(not (AGENT / "cron" / "jobs.py").exists(), reason="Hermes agent not present")

NY = "America/New_York"
KTM = "Asia/Kathmandu"
SPEC = {j["key"]: j for j in json.loads((REPO / "jobs" / "jobs.json").read_text())["jobs"]}
NAMES = {k: j["name"] for k, j in SPEC.items()}

# TEST-ONLY seam for the rubyctl subprocess: accept any IANA zone in hours.validate, then run rubyctl.py unmodified.
SEAM = ("import runpy, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from ruby import hours as H\n"
        "_real = H.validate\n"
        "H.validate = lambda h, runtime_tz=None: _real(h, runtime_tz=None)\n"
        "sys.argv = [sys.argv[1] + '/rubyctl.py', *sys.argv[2:]]\n"
        "runpy.run_path(sys.argv[0], run_name='__main__')\n")


def ctl_zones(home: Path, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items()
           if k not in {"PYTHONPATH", "HERMES_HOME", "RUBY_DATA", "RUBY_MODE", "RUBY_NOW", "RUBY_GPU_LEASE"}}
    exe, log = fake_hermes(home)
    env.update({"RUBY_HERMES_BIN": str(exe), "FAKE_HERMES_LOG": str(log)})
    return subprocess.run([str(PY), "-c", SEAM, str(REPO), *args, "--hermes-home", str(home)],
                          capture_output=True, text=True, timeout=120, cwd=str(home), env=env)


@pytest.fixture
def foreign_zones(monkeypatch):
    """TEST-ONLY seam (in process): the same switch as ``test_zone_portability.foreign_zones``."""
    real = H.validate
    monkeypatch.setattr(H, "validate", lambda h, runtime_tz=None: real(h, runtime_tz=None))


def v4(tz: str) -> dict:
    return {"schema": "ruby-controls/v4", "profile": "ruby",
            "intensity": {"default": "close", "schedule": [], "custom": None}, "override": None,
            "hours": {"timezone": tz, "days": {d: {"start": "08:00", "end": "22:00"} for d in H.DAYS},
                      "evening_from": "19:00", "quiet_extra": [], "busy_suppression": False},
            "follow_through": {}}


def save_settings(profile: Path, tz: str) -> int:
    data = profile / "workspace"
    at = datetime(2026, 12, 7, 10, 0, tzinfo=ZoneInfo(NY))
    dg = controls.preview(data, v4(tz), now=at)["digest"]
    return controls.save(data, v4(tz), base_revision=controls.read_revision(data), now=at, digest=dg)["revision"]


def install(home: Path, *flags: str, settings: str | None = None, foreign_job: bool = False) -> Path:
    profile = home / "profiles" / "ruby"
    (profile / "workspace").mkdir(parents=True)
    if settings:
        save_settings(profile, settings)
    if foreign_job:
        _add_foreign_job(profile)
    r = ctl_zones(home, "install", *flags)
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    return profile


def _add_foreign_job(profile: Path) -> None:
    code = ("import os,sys; os.environ['HERMES_HOME']=sys.argv[1]; sys.path.insert(0, sys.argv[2]);"
            "from cron import jobs as cj\n"
            "with cj.use_cron_store(sys.argv[1]):\n"
            " cj.create_job(prompt='', schedule='0 9 * * *', name='[other] Job', deliver='local',"
            " script='other.py', enabled_toolsets=[], no_agent=True, catch_up=False, timezone='Europe/Paris')\n")
    r = subprocess.run([str(PY), "-c", code, str(profile), str(AGENT)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def _resume(profile: Path, job_id: str) -> None:
    code = ("import os,sys; os.environ['HERMES_HOME']=sys.argv[1]; sys.path.insert(0, sys.argv[2]);"
            "from cron import jobs as cj\n"
            "with cj.use_cron_store(sys.argv[1]):\n"
            " assert cj.resume_job(sys.argv[3]) is not None\n")
    r = subprocess.run([str(PY), "-c", code, str(profile), str(AGENT), job_id], capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0, r.stderr


def by_name(profile: Path) -> dict:
    return {j["name"]: j for j in cron_jobs(profile)}


def ruby_tz(profile: Path) -> dict:
    jobs = by_name(profile)
    return {k: jobs[n].get("timezone") for k, n in NAMES.items()}


def tree(p: Path) -> dict:
    return {str(f.relative_to(p)): f.read_bytes() for f in sorted(p.rglob("*")) if f.is_file()}


def fires(expr: str, tz: str, start: str, n: int) -> list[datetime]:
    """The next *n* fire instants Hermes' own ``compute_next_run`` gives a job pinned to *tz*."""
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); from cron import jobs as cj\n"
            "s = cj.parse_schedule(sys.argv[2], timezone=sys.argv[3]); t = sys.argv[4]; out = []\n"
            "for _ in range(int(sys.argv[5])):\n"
            " t = cj.compute_next_run(s, t, timezone=sys.argv[3]); out.append(t)\n"
            "print(json.dumps(out))")
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "HERMES_HOME"}}
    r = subprocess.run([str(PY), "-c", code, str(AGENT), expr, tz, start, str(n)], capture_output=True, text=True,
                       timeout=60, env=env)
    assert r.returncode == 0, r.stderr
    return [datetime.fromisoformat(x) for x in json.loads(r.stdout)]


# ---------------------------------------------------------------- legacy default + refusal

def test_no_settings_keeps_the_legacy_new_york_zone(tmp_path):
    profile = install(tmp_path)
    assert ruby_tz(profile) == {k: NY for k in SPEC}
    r = ctl(tmp_path, "verify")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "reschedule pending" not in r.stdout
    assert f"jobs timezone: {NY} (legacy default)" in r.stdout
    r = ctl(tmp_path, "reschedule", "--dry-run")
    assert r.returncode == 0 and f"DRY RUN RESCHEDULE (nothing to do) timezone {NY} (legacy default)" in r.stdout


def test_real_cli_moves_jobs_to_saved_zone_only_after_reschedule(tmp_path):
    profile = install(tmp_path)
    save_settings(profile, "Asia/Kolkata")
    jobs = profile / "cron" / "jobs.json"
    before = jobs.read_bytes()
    preview = ctl(tmp_path, "reschedule", "--dry-run")
    assert preview.returncode == 0 and "Asia/Kolkata" in preview.stdout
    assert jobs.read_bytes() == before
    r = ctl(tmp_path, "reschedule")
    assert r.returncode == 0 and "RESCHEDULE OK" in r.stdout
    assert jobs.read_bytes() != before
    r = ctl(tmp_path, "verify")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "reschedule pending" not in r.stdout
    assert "jobs timezone: Asia/Kolkata" in r.stdout


def test_an_unloadable_stored_zone_is_refused_and_jobs_keep_new_york(tmp_path, foreign_zones):
    profile = install(tmp_path)
    save_settings(profile, NY)
    path = next((profile / "workspace").rglob("settings.json"))
    doc = json.loads(path.read_text())
    doc["hours"]["timezone"] = "Mars/Olympus"            # hand edit: valid-looking name, no such zone
    path.write_text(json.dumps(doc))
    r = ctl_zones(tmp_path, "reschedule", "--dry-run")
    assert r.returncode == 2 and "REFUSED: jobs timezone unknown (v4 settings refused:" in r.stdout, r.stdout
    assert ruby_tz(profile) == {k: NY for k in SPEC}


# ---------------------------------------------------------------- settings zone -> create / verify / reschedule

def test_install_with_v4_settings_pins_the_settings_zone(tmp_path, foreign_zones):
    profile = install(tmp_path, settings=KTM)
    assert ruby_tz(profile) == {k: KTM for k in SPEC}
    assert all(j.get("state") == "paused" for j in by_name(profile).values())   # practice default unchanged
    r = ctl_zones(tmp_path, "verify")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "reschedule pending" not in r.stdout
    assert f"jobs timezone: {KTM} (settings rev 1)" in r.stdout


def test_settings_change_is_pending_until_reschedule_which_keeps_ids_pause_and_foreign_jobs(tmp_path, foreign_zones):
    profile = install(tmp_path, foreign_job=True)
    tick_id = by_name(profile)[NAMES["tick"]]["id"]
    _resume(profile, tick_id)                            # operator resumed the tick; digest and dream stay paused
    rev = save_settings(profile, KTM)                    # what a Controls save does: no job is touched
    before = by_name(profile)
    assert ruby_tz(profile) == {k: NY for k in SPEC}

    r = ctl_zones(tmp_path, "verify")
    assert r.returncode == 1 and "VERIFY FAILED" in r.stdout and "reschedule pending" not in r.stdout, r.stdout
    assert r.stdout.count(f"timezone '{NY}', settings now '{KTM}'") == 3
    assert r.stdout.count("until you run `rubyctl reschedule`") == 3
    assert f"jobs timezone: {KTM} (settings rev {rev})" in r.stdout

    store, ws = profile / "cron" / "jobs.json", tree(profile / "workspace")
    raw = store.read_bytes()
    r = ctl_zones(tmp_path, "reschedule", "--dry-run")
    assert r.returncode == 0 and r.stdout.count("reschedule job ") == 3, r.stdout
    assert f"'{SPEC['tick']['schedule']}' tz '{NY}' -> '{SPEC['tick']['schedule']}' tz '{KTM}'" in r.stdout
    assert store.read_bytes() == raw and tree(profile / "workspace") == ws

    r = ctl_zones(tmp_path, "reschedule")
    assert r.returncode == 0 and "RESCHEDULE OK" in r.stdout, r.stdout + r.stderr
    after = by_name(profile)
    assert set(after) == set(before)
    assert after["[other] Job"] == before["[other] Job"]
    for key, name in NAMES.items():
        a, b = after[name], before[name]
        assert a["id"] == b["id"] and a["timezone"] == KTM and a["schedule"]["expr"] == SPEC[key]["schedule"]
        for field in ("state", "enabled", "paused_reason", "name", "script", "deliver", "no_agent",
                      "enabled_toolsets", "catch_up"):
            assert a.get(field) == b.get(field), (key, field)
    assert after[NAMES["tick"]]["state"] != "paused" and after[NAMES["digest"]]["state"] == "paused"
    # the resumed tick's next fire was recomputed on Kathmandu's wall clock (:00 / :30 local, not :15 / :45)
    nxt = datetime.fromisoformat(after[NAMES["tick"]]["next_run_at"]).astimezone(ZoneInfo(KTM))
    assert nxt.minute in (0, 30) and nxt.utcoffset() == timedelta(hours=5, minutes=45)
    assert tree(profile / "workspace") == ws             # reschedule never writes settings

    r = ctl_zones(tmp_path, "verify")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "reschedule pending" not in r.stdout
    r = ctl_zones(tmp_path, "reschedule")
    assert r.returncode == 0 and "(nothing to do)" in r.stdout          # idempotent

    save_settings(profile, NY)                           # back to the default: the same explicit step returns
    r = ctl_zones(tmp_path, "verify")
    assert r.returncode == 1 and r.stdout.count(f"timezone '{KTM}', settings now '{NY}'") == 3
    r = ctl_zones(tmp_path, "reschedule")
    assert r.returncode == 0 and "RESCHEDULE OK" in r.stdout and ruby_tz(profile) == {k: NY for k in SPEC}
    assert by_name(profile)["[other] Job"] == before["[other] Job"]


def test_mixed_job_zones_are_a_fault_not_pending(tmp_path, foreign_zones):
    profile = install(tmp_path, settings=KTM)
    doc = json.loads((profile / "cron" / "jobs.json").read_text())
    for j in doc["jobs"]:
        if j["name"] == NAMES["dream"]:
            j["timezone"] = "Europe/London"
    (profile / "cron" / "jobs.json").write_text(json.dumps(doc))
    r = ctl_zones(tmp_path, "verify")
    assert r.returncode == 1 and "VERIFY FAILED" in r.stdout and "timezone='Europe/London'" in r.stdout
    assert "reschedule pending" not in r.stdout


def test_upgrade_recreates_a_missing_job_in_the_settings_zone(tmp_path, foreign_zones):
    profile = install(tmp_path, settings=KTM)
    doc = json.loads((profile / "cron" / "jobs.json").read_text())
    doc["jobs"] = [j for j in doc["jobs"] if j["name"] != NAMES["digest"]]
    (profile / "cron" / "jobs.json").write_text(json.dumps(doc))
    r = ctl_zones(tmp_path, "upgrade", "--force")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    j = by_name(profile)[NAMES["digest"]]
    assert j["timezone"] == KTM and j["state"] == "paused"


# ---------------------------------------------------------------- local fire grids (Hermes' own next-run maths)

@pytest.mark.parametrize("tz,start", [
    (KTM, "2026-12-07T00:00:00+05:45"),                 # +05:45
    ("Asia/Kolkata", "2026-12-07T00:00:00+05:30"),      # +05:30
    ("Australia/Lord_Howe", "2026-04-04T12:00:00+11:00"),   # 30-minute DST fall-back (2026-04-05 02:00)
    ("Europe/London", "2026-03-28T12:00:00+00:00"),     # spring gap 2026-03-29 01:00
    ("Europe/London", "2026-10-24T12:00:00+01:00"),     # repeated hour 2026-10-25 01:00
])
def test_tick_fires_on_local_hour_and_half_hour(tz, start):
    out = fires(SPEC["tick"]["schedule"], tz, start, 96)
    assert all(b > a for a, b in zip(out, out[1:]))      # strictly increasing: no duplicate, no backwards step
    assert len({t.timestamp() for t in out}) == len(out)
    for t in out:
        assert t.astimezone(ZoneInfo(tz)).minute in (0, 30), (tz, t)


def test_new_york_pinned_tick_lands_15_min_off_in_kathmandu():
    """Why the zone must be on the job: pinned to New York, the */30 grid reaches a Kathmandu user at :15 / :45."""
    out = fires(SPEC["tick"]["schedule"], NY, "2026-12-07T00:00:00-05:00", 8)
    assert {t.astimezone(ZoneInfo(KTM)).minute for t in out} == {15, 45}


def test_digest_and_dream_grids_are_local_evening_and_night_in_kathmandu():
    digest = fires(SPEC["digest"]["schedule"], KTM, "2026-12-07T12:00:00+05:45", 8)
    loc = [t.astimezone(ZoneInfo(KTM)) for t in digest]
    assert [x.strftime("%H:%M") for x in loc] == ["19:00", "19:30", "20:00", "20:30", "21:00", "21:30", "22:00", "22:30"]
    assert {x.date().isoformat() for x in loc} == {"2026-12-07"}
    dream = fires(SPEC["dream"]["schedule"], KTM, "2026-12-07T12:00:00+05:45", 22)
    hours = [t.astimezone(ZoneInfo(KTM)) for t in dream]
    assert hours[0].strftime("%H:%M") == "22:00" and hours[-1].strftime("%d %H:%M") == "08 08:30"
    assert all(x.hour in (0, 1, 2, 3, 4, 5, 6, 7, 8, 22, 23) and x.minute in (0, 30) for x in hours)
    # the digest's 21:00 local default time is a fire; on the New York grid Kathmandu's 21:00 is never one
    assert any(x.strftime("%H:%M") == "21:00" for x in loc)
    ny = fires(SPEC["digest"]["schedule"], NY, "2026-12-07T00:00:00-05:00", 16)
    assert not any(t.astimezone(ZoneInfo(KTM)).strftime("%H:%M") == "21:00" for t in ny)
