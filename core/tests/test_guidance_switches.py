"""Goals and the "What Ruby should bring up" notes: on for a brand-new install, never changed for anyone else, and
``rubyctl goals on|off`` / ``notes status|on|off``. Synthetic homes, invented goals, the fake ``hermes`` CLI."""
from __future__ import annotations

import json
import os
import stat

import pytest

from test_rubyctl import cron_jobs, ctl, pytestmark  # noqa: F401

PAGE = "PROACTIVE_PREFERENCES.md"


def home_of(tmp_path):
    ws = tmp_path / "profiles" / "ruby" / "workspace"
    ws.mkdir(parents=True)
    return ws


def switch(ws, name):
    f = ws / "controls" / name
    return json.loads(f.read_text())["mode"] if f.exists() else None


def tree(d):
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


def install(home, *args):
    r = ctl(home, "install", *args)
    assert r.returncode == 0, r.stdout + r.stderr
    return r


def test_brand_new_install_can_take_a_goal_at_once_and_stays_paused(tmp_path):
    ws = home_of(tmp_path)
    ws.chmod(0o755)
    dry = install(tmp_path, "--dry-run")
    assert "goals and notes: on (new install)" in dry.stdout and tree(ws) == {}
    install(tmp_path)
    assert (switch(ws, "goals.json"), switch(ws, "steering.json")) == ("on", "on")
    if os.name == "posix":
        assert stat.S_IMODE(ws.stat().st_mode) == 0o700
        assert stat.S_IMODE((ws / "ruby.db").stat().st_mode) == 0o600
    assert not (ws / PAGE).exists() and not (ws / "goals").exists()
    jobs = cron_jobs(ws.parent)
    assert len(jobs) == 3 and all(j["enabled"] is False for j in jobs)
    assert json.loads((ws / "config.json").read_text())["mode"] == "shadow"
    r = ctl(tmp_path, "goals", "create", "--title", "Read one book a month", "--category", "interests")
    assert r.returncode == 0, r.stdout
    assert "Read one book a month" in ctl(tmp_path, "goals", "list").stdout


@pytest.mark.parametrize("left", ["page", "controls", "goals", "archive", "db", "config.json", "HOLD", "collectors.json"])
def test_a_workspace_that_had_ruby_before_is_left_as_it_is(tmp_path, left):
    ws = home_of(tmp_path)
    if left == "page":
        (ws / PAGE).write_text("Mornings are for deep work.\n")
    elif left == "HOLD":
        (ws / left).write_text("2026-12-22T09:00:00-05:00")
    elif left == "config.json":
        (ws / left).write_text('{"mode": "shadow", "ramp": "week1"}')
    elif left == "collectors.json":
        (ws / left).write_text('{"schema": "ruby-collectors/v1"}')
    elif left == "db":
        from ruby import store
        store.open_store(ws).close()
    else:
        d = ws.parent / "ruby-archive" if left == "archive" else ws / left
        d.mkdir()
    before = tree(ws)
    out = install(tmp_path).stdout
    assert "new install" not in out
    assert switch(ws, "goals.json") is None and switch(ws, "steering.json") is None
    assert {k: v for k, v in tree(ws).items() if k in before and not k.startswith("ruby.db")} \
        == {k: v for k, v in before.items() if not k.startswith("ruby.db")}


def test_upgrade_keeps_switches_goals_and_notes_byte_for_byte(tmp_path):
    ws = home_of(tmp_path)
    install(tmp_path)
    ctl(tmp_path, "goals", "create", "--title", "Learn to swim", "--category", "health")
    (ws / PAGE).write_text("## Tell me about\n- Birthdays\n")
    for modes in (("off", "off"), (None, None), ("on", "off")):
        for name, schema, mode in (("goals.json", "ruby-goals/v1", modes[0]), ("steering.json", "ruby-steering/v1", modes[1])):
            f = ws / "controls" / name
            f.unlink(missing_ok=True)
            if mode:
                f.write_text(json.dumps({"schema": schema, "mode": mode}))
        keep = {k: v for k, v in tree(ws).items() if k.startswith(("controls/", "goals/", PAGE))}
        goals = ctl(tmp_path, "goals", "list", "--json").stdout
        r = ctl(tmp_path, "upgrade", "--force")
        assert r.returncode == 0, r.stdout + r.stderr
        assert {k: v for k, v in tree(ws).items() if k.startswith(("controls/", "goals/", PAGE))} == keep
        assert ctl(tmp_path, "goals", "list", "--json").stdout == goals


def test_reinstall_after_uninstall_keeps_a_switch_the_user_turned_off(tmp_path):
    ws = home_of(tmp_path)
    install(tmp_path)
    assert ctl(tmp_path, "goals", "off").returncode == 0
    assert ctl(tmp_path, "uninstall").returncode == 0
    install(tmp_path)
    assert (switch(ws, "goals.json"), switch(ws, "steering.json")) == ("off", "on")


def test_commands_change_one_switch_and_nothing_else(tmp_path):
    ws = home_of(tmp_path)
    (ws / PAGE).write_text("Mine.\n")
    install(tmp_path)
    jobs = cron_jobs(ws.parent)
    assert ctl(tmp_path, "notes", "status").stdout.startswith("Notes are off")
    base = tree(ws)
    assert ctl(tmp_path, "notes", "on").stdout.startswith("Notes are on")
    assert set(tree(ws)) - set(base) == {"controls/steering.json"} and {k: tree(ws)[k] for k in base} == base
    r = ctl(tmp_path, "goals", "on")
    assert r.returncode == 0 and r.stdout.startswith("Goals are on") and (ws / "ruby.db").exists()
    assert ctl(tmp_path, "goals", "create", "--title", "Learn to swim", "--category", "health").returncode == 0
    assert json.loads(ctl(tmp_path, "goals", "off", "--json").stdout) == {"ok": True, "switch": "off"}
    assert "goals_off" in ctl(tmp_path, "goals", "create", "--title", "Two", "--category", "other").stdout
    assert "Learn to swim" in ctl(tmp_path, "goals", "list").stdout
    assert cron_jobs(ws.parent) == jobs and (ws / PAGE).read_text() == "Mine.\n"


def test_commands_refuse_without_an_install_and_through_a_link(tmp_path):
    ws = home_of(tmp_path)
    r = ctl(tmp_path, "goals", "on")
    assert r.returncode == 2 and "not_installed" in r.stdout and tree(ws) == {}
    for words in ((), ("maybe",), ("list",), ("on", "off")):
        r = ctl(tmp_path, "notes", *words)
        assert r.returncode == 2 and r.stdout.startswith("usage: rubyctl.py notes status|on|off")
    install(tmp_path)
    f = ws / "controls" / "goals.json"
    f.unlink()
    target = tmp_path / "elsewhere.json"
    target.write_text("{}")
    try:
        f.symlink_to(target)
    except OSError:
        pytest.skip("no symlinks here")
    r = ctl(tmp_path, "goals", "on")
    assert r.returncode == 2 and "unsafe_path" in r.stdout and target.read_text() == "{}" and f.is_symlink()


def test_goals_on_never_creates_a_store_through_a_link_and_keeps_the_workspace_private(tmp_path):
    ws = home_of(tmp_path)
    ws.chmod(0o755)
    (ws / "HOLD").write_text("2026-12-22T09:00:00-05:00")
    install(tmp_path)
    assert not (ws / "controls").exists()
    away = tmp_path / "away.db"
    try:
        (ws / "ruby.db").symlink_to(away)
    except OSError:
        pytest.skip("no symlinks here")
    r = ctl(tmp_path, "goals", "on")
    assert r.returncode == 2 and "unsafe_path" in r.stdout and not away.exists() and switch(ws, "goals.json") is None
    (ws / "ruby.db").unlink()
    assert ctl(tmp_path, "goals", "on").returncode == 0
    if os.name == "posix":
        assert stat.S_IMODE(ws.stat().st_mode) == 0o700


def test_a_switch_that_cannot_be_written_does_not_fail_the_install(tmp_path, monkeypatch):
    import rubyctl
    monkeypatch.setattr(rubyctl, "_set_guidance", lambda *a: (_ for _ in ()).throw(PermissionError("no")))
    said = rubyctl._start_guidance(tmp_path)
    assert "could not be turned on (PermissionError)" in said and "goals on" in said and "notes on" in said


def bridge(ws, cmd, payload):
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-B", str(ws.parent / "scripts" / "ruby_controls_goals.py"), cmd],
                       input=json.dumps(payload), capture_output=True, text=True, timeout=60,
                       env={**os.environ, "HERMES_HOME": str(ws.parent)})
    return json.loads(r.stdout)


def test_before_the_first_check_controls_does_not_say_the_model_works(tmp_path):
    ws = home_of(tmp_path)
    install(tmp_path)
    act = bridge(ws, "status", {})["activity"]
    assert act["model_health"] == {"state": "unknown", "code": "no_ticks"} and act["alerts"] == 0


def test_a_goal_and_a_step_that_start_with_a_dash_are_saved_as_written(tmp_path):
    ws = home_of(tmp_path)
    install(tmp_path)
    slug = None
    for op in ({"op": "create", "title": "-5kg", "category": "health"},
               {"op": "milestone_add", "goal": None, "title": "--weigh"}):
        if "goal" in op:
            op["goal"] = slug
        pv = bridge(ws, "goals_preview", {"op": op})
        assert pv["ok"], pv
        got = bridge(ws, "goals_save", {"op": op, "digest": pv["digest"], "base_revision": pv["revision"]})
        assert got["ok"], got
        slug = slug or got["goal"]
    goal = bridge(ws, "goals_show", {"goal": slug})["goal"]
    assert goal["title"] == "-5kg" and [m["title"] for m in goal["milestones"]] == ["--weigh"]


def test_goals_on_finishes_a_store_whose_creation_was_cut_short(tmp_path):
    ws = home_of(tmp_path)
    (ws / "HOLD").write_text("2026-12-22T09:00:00-05:00")
    install(tmp_path)
    (ws / "ruby.db").touch(mode=0o600)
    assert ctl(tmp_path, "goals", "on").returncode == 0
    assert ctl(tmp_path, "goals", "create", "--title", "Learn to swim", "--category", "health").returncode == 0


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes")
def test_a_switch_command_makes_the_workspace_private_first(tmp_path):
    ws = home_of(tmp_path)
    (ws / "HOLD").write_text("2026-12-22T09:00:00-05:00")
    install(tmp_path)
    ws.chmod(0o755)
    assert ctl(tmp_path, "notes", "on").returncode == 0
    assert stat.S_IMODE(ws.stat().st_mode) == 0o700
