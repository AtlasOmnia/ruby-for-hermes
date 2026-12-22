"""Routines (Goals & routines) follow the saved time zone when the user runs `rubyctl.py reschedule`, not before.

Same clock time in the new zone; id, history, approval and paused state kept; safe to repeat and to interrupt; nothing
is written for a user who never saved another zone. Runs against the installed Hermes cron store in a disposable home,
with pinned clocks and synthetic data.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from ruby import controls, hours as H, ideas, schedule
from test_ideas_engine import (HAS_HERMES, action, approve, claim, home, make_home, op_create, scheduler)  # noqa: F401
from test_rubyctl import AGENT, ctl
from test_w2_surfaces import install, save_settings, v4

pytestmark = pytest.mark.skipif(not HAS_HERMES, reason="installed Hermes agent not present")
needs_cli = pytest.mark.skipif(not (AGENT / "cron" / "jobs.py").exists(), reason="HERMES_AGENT_DIR not set")

UTC = timezone.utc
NY, LONDON, KOLKATA = "America/New_York", "Europe/London", "Asia/Kolkata"
HOWE, AUCKLAND, APIA, PAGO = "Australia/Lord_Howe", "Pacific/Auckland", "Pacific/Apia", "Pacific/Pago_Pago"
KEPT = ("id", "recipe", "title", "description", "time", "days", "enabled", "job_id", "job_created_at", "created_at")
MOVED = {"timezone", "next_run_at"}


def at(tz, *parts):
    return datetime(*parts, tzinfo=ZoneInfo(tz))


@pytest.fixture
def clock(scheduler, monkeypatch):  # noqa: F811
    def pin(now):
        monkeypatch.setenv("RUBY_NOW", now.isoformat())
        monkeypatch.setattr(scheduler, "_hermes_now", lambda: now)
        return now
    return pin


def save_zone(home, tz):  # noqa: F811
    save_settings(home, tz)


def registry(home):  # noqa: F811
    return ideas.load_registry(home / "workspace")


def reg_bytes(home):  # noqa: F811
    return (home / "workspace/ideas/routines.json").read_bytes()


def move(cj, home, tz):  # noqa: F811
    todo = ideas.zone_moves(registry(home), tz)
    for r in todo:
        ideas.move_routine(cj, home, r["id"], tz)
    return [r["id"] for r in todo]


def run_at(cj, home, r, now, monkeypatch):  # noqa: F811
    claim(cj, r, now, monkeypatch)
    out = ideas.run_due(home, now)
    assert cj.mark_job_run(r["job_id"], True)
    return out


# ---------------------------------------------------------------- moving

@pytest.mark.parametrize("tz,now", [
    (LONDON, at(NY, 2027, 3, 20, 12)), (KOLKATA, at(NY, 2026, 12, 8, 12)), (HOWE, at(NY, 2026, 10, 2, 12)),
    (AUCKLAND, at(NY, 2026, 9, 25, 12)), (APIA, at(NY, 2026, 12, 8, 12)), (PAGO, at(NY, 2026, 12, 8, 12)),
])
def test_same_clock_time_in_the_new_zone_and_everything_else_kept(home, scheduler, clock, tz, now):  # noqa: F811
    clock(now)
    row = approve(home, op_create(time="21:00", days="weekdays"))[0]
    job = scheduler.get_job(row["job_id"])
    save_zone(home, tz)
    clock(now + timedelta(minutes=5))
    assert move(scheduler, home, tz) == [row["id"]]
    got, after = registry(home)["routines"][0], scheduler.get_job(row["job_id"])
    assert {k: got[k] for k in KEPT} == {k: row[k] for k in KEPT} and got["timezone"] == tz
    assert {k for k in after if after[k] != job.get(k)} == MOVED and set(after) == set(job)
    nxt = datetime.fromisoformat(after["next_run_at"]).astimezone(ZoneInfo(tz))
    assert nxt.strftime("%H:%M") == "21:00" and nxt.weekday() < 5 and nxt > now
    assert ideas.ownership(got, ideas.snapshot(home))[0] == "ok"
    assert ideas.view(home)["routines"][0]["enabled"] is True


def test_nothing_moves_before_reschedule(home, scheduler, clock, monkeypatch):  # noqa: F811
    clock(at(NY, 2026, 12, 8, 12))
    row = approve(home, op_create())[0]
    reg, jobs = reg_bytes(home), (home / "cron/jobs.json").read_bytes()
    save_zone(home, LONDON)
    view = ideas.view(home)["routines"][0]
    assert view["enabled"] is True
    assert (reg_bytes(home), (home / "cron/jobs.json").read_bytes()) == (reg, jobs)
    assert run_at(scheduler, home, row, at(NY, 2026, 12, 8, 21), monkeypatch)["ran"] == [row["id"]]


def test_a_paused_routine_stays_paused_and_resumes_in_the_new_zone(home, scheduler, clock):  # noqa: F811
    clock(at(NY, 2026, 12, 8, 12))
    row = approve(home, op_create())[0]
    approve(home, action(row, "pause"))
    before = scheduler.get_job(row["job_id"])
    move(scheduler, home, KOLKATA)
    after = scheduler.get_job(row["job_id"])
    for k in ("enabled", "state", "paused_at", "paused_reason", "created_at"):
        assert after[k] == before[k], k
    assert registry(home)["routines"][0]["enabled"] is False
    approve(home, action(row, "resume"))
    nxt = datetime.fromisoformat(scheduler.get_job(row["job_id"])["next_run_at"]).astimezone(ZoneInfo(KOLKATA))
    assert nxt.strftime("%H:%M") == "21:00"


def test_moving_again_or_back_is_idempotent(home, scheduler, clock):  # noqa: F811
    clock(at(NY, 2026, 12, 8, 12))
    row = approve(home, op_create())[0]
    job = scheduler.get_job(row["job_id"])
    move(scheduler, home, LONDON)
    state = reg_bytes(home), (home / "cron/jobs.json").read_bytes()
    assert move(scheduler, home, LONDON) == []
    assert (reg_bytes(home), (home / "cron/jobs.json").read_bytes()) == state
    move(scheduler, home, NY)
    back = registry(home)["routines"][0]
    assert set(back) == set(row)                         # exactly the shape an earlier version wrote
    assert {k: back[k] for k in KEPT} == {k: row[k] for k in KEPT}
    assert scheduler.get_job(row["job_id"]) == job


def test_history_survives_and_the_note_uses_the_routines_date(home, scheduler, clock, monkeypatch):  # noqa: F811
    clock(at(NY, 2026, 12, 8, 6))
    row = approve(home, op_create(recipe="morning-plan", description="", time="07:30"))[0]
    run_at(scheduler, home, row, at(NY, 2026, 12, 8, 7, 30), monkeypatch)
    kept = ideas.load_results(home / "workspace")
    assert "Tuesday 08 December" in kept[row["id"]]["last_result"]
    clock(at(NY, 2026, 12, 8, 12))
    move(scheduler, home, AUCKLAND)
    assert ideas.load_results(home / "workspace") == kept
    slot = at(AUCKLAND, 2026, 12, 10, 7, 30)             # still Wednesday December 9 in New York
    clock(slot - timedelta(days=1))
    now = at(AUCKLAND, 2026, 12, 9, 7, 30)
    assert datetime.fromisoformat(scheduler.get_job(row["job_id"])["next_run_at"]) == now
    assert run_at(scheduler, home, registry(home)["routines"][0], now, monkeypatch)["ran"] == [row["id"]]
    assert "Wednesday 09 December" in ideas.load_results(home / "workspace")[row["id"]]["last_result"]
    assert schedule.get_shape() is None


# ---------------------------------------------------------------- across the date line

def test_date_line_westward_does_not_repeat_a_date(home, scheduler, clock, monkeypatch):  # noqa: F811
    clock(at(APIA, 2026, 12, 8, 12))
    save_zone(home, APIA)
    row = approve(home, op_create(time="09:00"))[0]
    assert run_at(scheduler, home, row, at(APIA, 2026, 12, 9, 9), monkeypatch)["ran"] == [row["id"]]
    clock(at(APIA, 2026, 12, 9, 12))                     # December 8, 12:00 in Pago Pago
    move(scheduler, home, PAGO)
    r = registry(home)["routines"][0]
    again = run_at(scheduler, home, r, at(PAGO, 2026, 12, 9, 9), monkeypatch)
    assert again == {"ran": [], "held": 0, "already_done": 1}
    assert run_at(scheduler, home, r, at(PAGO, 2026, 12, 10, 9), monkeypatch)["ran"] == [row["id"]]


def test_date_line_eastward_skips_the_missing_date_without_a_backfill(home, scheduler, clock, monkeypatch):  # noqa: F811
    clock(at(PAGO, 2026, 12, 8, 6))
    save_zone(home, PAGO)
    row = approve(home, op_create(time="09:00"))[0]
    run_at(scheduler, home, row, at(PAGO, 2026, 12, 8, 9), monkeypatch)
    now = clock(at(PAGO, 2026, 12, 8, 12))               # December 9, 12:00 in Apia: 09:00 is already past
    move(scheduler, home, APIA)
    r = registry(home)["routines"][0]
    assert datetime.fromisoformat(scheduler.get_job(row["job_id"])["next_run_at"]) == at(APIA, 2026, 12, 10, 9)
    assert ideas.run_due(home, now) == {"ran": [], "held": 0, "already_done": 0}
    assert run_at(scheduler, home, r, at(APIA, 2026, 12, 10, 9), monkeypatch)["ran"] == [row["id"]]


# ---------------------------------------------------------------- new routines, defaults, damage

def test_new_routine_uses_the_saved_zone_and_the_preview_names_it(home, scheduler, clock):  # noqa: F811
    clock(at(NY, 2026, 12, 8, 12))
    old = approve(home, op_create())[0]
    save_zone(home, LONDON)
    rev = ideas.view(home)["revision"]
    assert "(Europe/London)" in ideas.preview(home, op_create(), rev)["effects"][0]
    assert "(America/New_York)" in ideas.preview(home, action(old, "pause"), rev)["effects"][0]
    new = approve(home, op_create())[1]
    assert new["timezone"] == LONDON == scheduler.get_job(new["job_id"])["timezone"]
    edited = approve(home, {**op_create(time="20:00"), "action": "edit", "id": old["id"]})[0]
    assert "timezone" not in edited and scheduler.get_job(old["job_id"])["timezone"] == NY


@pytest.mark.parametrize("settings", (None, NY))
def test_new_york_users_get_the_same_records_as_before(home, scheduler, clock, settings):  # noqa: F811
    clock(at(NY, 2026, 12, 8, 12))
    if settings:
        save_zone(home, settings)
    row = approve(home, op_create())[0]
    assert "timezone" not in row and scheduler.get_job(row["job_id"])["timezone"] == NY
    state = reg_bytes(home), (home / "cron/jobs.json").read_bytes()
    assert move(scheduler, home, NY) == []
    assert (reg_bytes(home), (home / "cron/jobs.json").read_bytes()) == state


def test_an_unusable_saved_zone_refuses_a_new_routine(home, scheduler, clock):  # noqa: F811
    clock(at(NY, 2026, 12, 8, 12))
    save_zone(home, LONDON)
    path = home / "workspace/controls/settings.json"
    doc = json.loads(path.read_text())
    doc["hours"]["timezone"] = "Mars/Olympus"
    path.write_text(json.dumps(doc))
    got = ideas.preview(home, op_create(), ideas.view(home)["revision"])
    assert got == {"ok": False, "code": "invalid:hours_timezone"}


def test_a_job_changed_outside_ruby_is_left_alone(home, scheduler, clock):  # noqa: F811
    clock(at(NY, 2026, 12, 8, 12))
    row = approve(home, op_create())[0]
    scheduler.update_job(row["job_id"], {"schedule": "0 5 * * *"})
    state = reg_bytes(home), (home / "cron/jobs.json").read_bytes()
    with pytest.raises(ideas.IdeasError) as e:
        ideas.move_routine(scheduler, home, row["id"], LONDON)
    assert e.value.code == "job_drift"
    assert (reg_bytes(home), (home / "cron/jobs.json").read_bytes()) == state


def test_a_routine_with_an_unknown_zone_never_runs(home, scheduler, clock):  # noqa: F811
    clock(at(NY, 2026, 12, 8, 12))
    row = approve(home, op_create())[0]
    assert ideas.ownership({**row, "timezone": "Mars/Olympus"}, ideas.snapshot(home))[0] == "drift"
    assert ideas.ownership({**row, "timezone": LONDON}, ideas.snapshot(home))[0] == "drift"
    assert not ideas._valid_routine({**row, "timezone": 5})


# ---------------------------------------------------------------- interruption

class Killed(BaseException):
    """Stands for the process ending there: ordinary error handling must not see it."""


def interrupt(cj, home, monkeypatch, point, row, tz):  # noqa: F811
    with monkeypatch.context() as m:
        if point == "before_job":
            m.setattr(cj, "update_job", lambda *a: (_ for _ in ()).throw(Killed()))
        else:
            real, seen = ideas._save_registry, []

            def save(data, reg):
                seen.append(1)
                if len(seen) == 2:
                    raise Killed()
                real(data, reg)
            m.setattr(ideas, "_save_registry", save)
        with pytest.raises(Killed):
            ideas.move_routine(cj, home, row["id"], tz)


@pytest.mark.parametrize("point", ("before_job", "after_job"))
@pytest.mark.parametrize("target", (LONDON, KOLKATA, NY))   # finish the move, a different zone, or go back
@pytest.mark.parametrize("paused", (False, True))
def test_an_interrupted_move_stops_safely_and_the_next_run_finishes(home, scheduler, clock, monkeypatch, point,  # noqa: F811
                                                                   target, paused):
    clock(at(NY, 2026, 12, 8, 12))
    row, other = approve(home, op_create()) and approve(home, op_create(title="Second"))
    if paused:
        row = approve(home, action(row, "pause"))[0]
    interrupt(scheduler, home, monkeypatch, point, row, LONDON)
    assert registry(home)["pending"]["action"] == "move"
    assert ideas.run_due(home, at(NY, 2026, 12, 8, 21)) == {"ran": [], "held": 0, "already_done": 0}
    rev = ideas.view(home)["revision"]
    assert ideas.preview(home, action(other, "pause"), rev)["code"] == "registry_pending"
    assert row["id"] in move(scheduler, home, target)
    reg, jobs = registry(home), ideas.snapshot(home)
    assert reg["pending"] is None and len(jobs) == 2
    for r, was in zip(reg["routines"], (row, other)):
        assert {k: r[k] for k in KEPT} == {k: was[k] for k in KEPT}
        assert ideas.routine_zone(r) == target == jobs[r["job_id"]]["timezone"]
        assert ideas.ownership(r, jobs)[0] == "ok" and jobs[r["job_id"]]["enabled"] is r["enabled"]


@pytest.mark.parametrize("damage", ("changed", "removed"))
def test_an_interrupted_move_whose_job_changed_since_does_not_block_the_others(home, scheduler, clock,  # noqa: F811
                                                                               monkeypatch, damage):
    clock(at(NY, 2026, 12, 8, 12))
    approve(home, op_create())
    row, other = approve(home, op_create(title="Second"))
    interrupt(scheduler, home, monkeypatch, "after_job", row, LONDON)
    if damage == "changed":
        scheduler.update_job(row["job_id"], {"schedule": "0 5 * * *"})
    else:
        scheduler.remove_job(row["job_id"])
    with pytest.raises(ideas.IdeasError) as e:
        ideas.move_routine(scheduler, home, row["id"], LONDON)
    assert e.value.code == {"changed": "job_drift", "removed": "job_missing"}[damage]
    assert registry(home)["pending"] is None and registry(home)["routines"][0] == row
    ideas.move_routine(scheduler, home, other["id"], LONDON)
    assert [r["enabled"] for r in ideas.view(home)["routines"]] == [False, True]
    approve(home, action(row, "remove"))


def test_a_scheduler_refusal_changes_nothing_and_blocks_nothing(home, scheduler, clock, monkeypatch):  # noqa: F811
    clock(at(NY, 2026, 12, 8, 12))
    row = approve(home, op_create())[0]
    state = json.loads(reg_bytes(home)), ideas.snapshot(home)
    with monkeypatch.context() as m:
        m.setattr(scheduler, "update_job", lambda *a: (_ for _ in ()).throw(ValueError("refused")))
        with pytest.raises(ideas.IdeasError):
            ideas.move_routine(scheduler, home, row["id"], LONDON)
    assert (json.loads(reg_bytes(home)), ideas.snapshot(home)) == state


def test_another_interrupted_change_is_not_touched(home, scheduler, clock):  # noqa: F811
    clock(at(NY, 2026, 12, 8, 12))
    row = approve(home, op_create())[0]
    reg = registry(home)
    reg["pending"] = {"action": "edit", "id": row["id"], "before": row, "after": row, "digest": "0" * 64}
    ideas._save_registry(home / "workspace", reg)
    before = reg_bytes(home)
    with pytest.raises(ideas.IdeasError) as e:
        ideas.move_routine(scheduler, home, row["id"], LONDON)
    assert e.value.code == "registry_pending" and reg_bytes(home) == before


# ---------------------------------------------------------------- the command

@pytest.fixture
def installed(tmp_path, monkeypatch):
    profile = install(tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(profile))
    monkeypatch.setenv("HERMES_AGENT_DIR", str(AGENT))
    cj = ideas.cron_api(profile)
    with cj.use_cron_store(profile):
        rows = approve(profile, op_create())
        approve(profile, action(rows[0], "pause"))
        rows = approve(profile, op_create(title="Second", time="08:15", days="weekly:mon"))
    return tmp_path, profile, rows


def stored(profile):
    return (profile / "cron/jobs.json").read_bytes(), (profile / "workspace/ideas/routines.json").read_bytes()


@needs_cli
def test_reschedule_previews_then_moves_routines_with_the_other_jobs(installed):
    root, profile, rows = installed
    before = stored(profile)
    r = ctl(root, "reschedule")
    assert r.returncode == 0 and "(nothing to do)" in r.stdout and "routine" not in r.stdout
    assert stored(profile) == before                      # never saved another zone: no writes
    save_settings(profile, LONDON)
    r = ctl(root, "reschedule", "--dry-run")
    assert r.returncode == 0 and r.stdout.count("  reschedule job ") == 3
    for row in rows:
        assert f"  reschedule routine {row['id']}: {row['time']} {row['days']} tz '{NY}' -> tz '{LONDON}'" in r.stdout
    assert "Second" not in r.stdout and stored(profile) == before
    r = ctl(root, "reschedule")
    assert r.returncode == 0 and "RESCHEDULE OK" in r.stdout, r.stdout + r.stderr
    reg, jobs = registry(profile), ideas.snapshot(profile)
    assert [r_["enabled"] for r_ in reg["routines"]] == [False, True]
    assert all(j["timezone"] == LONDON for j in jobs.values())
    r = ctl(root, "verify")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "reschedule pending" not in r.stdout
    after = stored(profile)
    r = ctl(root, "reschedule")
    assert r.returncode == 0 and "(nothing to do)" in r.stdout and stored(profile) == after


@needs_cli
def test_verify_notes_routines_left_on_an_earlier_zone(installed):
    """An existing setup: the other jobs already moved, the routines did not. They still run, so it is a note."""
    root, profile, rows = installed
    before = stored(profile)[1]
    save_settings(profile, LONDON)
    assert ctl(root, "reschedule").returncode == 0
    cj = ideas.cron_api(profile)
    with cj.use_cron_store(profile):
        for r in rows:
            ideas.move_routine(cj, profile, r["id"], NY)
    assert set(json.loads(before)["routines"][0]) == set(registry(profile)["routines"][0])
    r = ctl(root, "verify")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout
    for row in rows:
        assert f"routine {row['id']} still on {NY}" in r.stdout
    r = ctl(root, "reschedule", "--dry-run")
    assert "reschedule job " not in r.stdout and r.stdout.count("  reschedule routine ") == 2


@needs_cli
def test_reschedule_moves_the_rest_and_reports_a_routine_it_leaves_alone(installed):
    root, profile, rows = installed
    cj = ideas.cron_api(profile)
    with cj.use_cron_store(profile):
        cj.update_job(rows[1]["job_id"], {"schedule": "0 5 * * *"})
    save_settings(profile, LONDON)
    r = ctl(root, "reschedule", "--dry-run")
    assert f"routine {rows[1]['id']}: left alone (job_drift)" in r.stdout
    r = ctl(root, "reschedule")
    assert r.returncode == 1 and "RESCHEDULE INCOMPLETE" in r.stdout and "RESCHEDULE OK" not in r.stdout
    jobs = ideas.snapshot(profile)
    assert jobs[rows[0]["job_id"]]["timezone"] == LONDON and jobs[rows[1]["job_id"]]["timezone"] == NY
    assert sum(j["timezone"] == LONDON for j in jobs.values()) == 4


@needs_cli
def test_reschedule_leaves_routines_alone_until_the_installed_ruby_is_upgraded(installed):
    root, profile, _ = installed
    save_settings(profile, LONDON)
    before = stored(profile)[1]
    with (profile / "scripts/ruby/ideas.py").open("a") as f:
        f.write("# another version\n")
    r = ctl(root, "reschedule")
    assert r.returncode == 1 and "run upgrade first" in r.stdout and "RESCHEDULE INCOMPLETE" in r.stdout
    assert stored(profile)[1] == before
    assert sum(j["timezone"] == NY for j in ideas.snapshot(profile).values()) == 2


@needs_cli
def test_a_damaged_interrupted_move_is_released_even_when_nothing_else_moves(installed, monkeypatch):
    root, profile, rows = installed
    save_settings(profile, LONDON)
    assert ctl(root, "reschedule").returncode == 0
    save_settings(profile, NY)
    cj = ideas.cron_api(profile)
    with cj.use_cron_store(profile):
        ideas.move_routine(cj, profile, rows[0]["id"], NY)
        interrupt(cj, profile, monkeypatch, "before_job", registry(profile)["routines"][1], NY)
        cj.update_job(rows[1]["job_id"], {"schedule": "0 5 * * *"})
    r = ctl(root, "reschedule")
    assert r.returncode == 1 and "left alone (job_drift)" in r.stdout
    assert registry(profile)["pending"] is None


@needs_cli
@pytest.mark.parametrize("damaged", (False, True))
def test_reschedule_run_again_after_an_interruption_finishes(installed, monkeypatch, damaged):
    root, profile, rows = installed
    save_settings(profile, LONDON)
    cj = ideas.cron_api(profile)
    with cj.use_cron_store(profile):
        interrupt(cj, profile, monkeypatch, "after_job", rows[1], LONDON)
        if damaged:
            cj.update_job(rows[1]["job_id"], {"schedule": "0 5 * * *"})
    r = ctl(root, "verify")
    assert r.returncode == 1 and "interrupted Ideas commit" in r.stdout
    r = ctl(root, "reschedule")
    assert r.returncode == (1 if damaged else 0), r.stdout + r.stderr
    reg = registry(profile)
    assert reg["pending"] is None
    assert [ideas.routine_zone(x) for x in reg["routines"]] == [LONDON, NY if damaged else LONDON]
    assert ctl(root, "verify").returncode == (1 if damaged else 0)
