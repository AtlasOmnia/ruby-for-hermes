"""rubyctl: a fresh install is practice (shadow) mode with every Ruby job PAUSED; ``--activate`` creates the jobs
active (still shadow); ``--live`` is the explicit live opt-in (pilot at the week-1 ramp, jobs active); ``--shadow`` (or
a pre-seeded config) is kept; upgrade never changes an existing mode (subprocess, temporary HERMES_HOME, fake hermes
CLI)."""
from __future__ import annotations

import json

import pytest

from test_rubyctl import AGENT, ctl

pytestmark = pytest.mark.skipif(not (AGENT / "cron" / "jobs.py").exists(), reason="Hermes agent not present")


def make_profile(home):
    profile = home / "profiles" / "ruby"
    (profile / "workspace").mkdir(parents=True)
    return profile


def config(profile) -> dict:
    return json.loads((profile / "workspace" / "config.json").read_text())


def ruby_jobs(profile) -> list[dict]:
    doc = json.loads((profile / "cron" / "jobs.json").read_text())
    jobs = doc["jobs"] if isinstance(doc, dict) else doc
    return [j for j in jobs if str(j.get("name", "")).startswith("[ruby]")]


def test_fresh_install_is_practice_with_paused_jobs_and_upgrade_preserves_both_modes(tmp_path):
    profile = make_profile(tmp_path)
    r = ctl(tmp_path, "install", "--dry-run")
    assert r.returncode == 0 and "mode shadow (practice mode, install default" in r.stdout, r.stdout
    assert "PAUSED until explicit opt-in" in r.stdout
    assert not (profile / "workspace" / "config.json").exists()

    r = ctl(tmp_path, "install")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    cfg = config(profile)
    assert (cfg["mode"], cfg["ramp"], cfg["mode_set_by"], cfg["mode_set_via"]) == (
        "shadow", "week1", "install-default", "rubyctl")
    assert cfg["installed_on"]
    jobs = ruby_jobs(profile)
    assert len(jobs) == 3                                             # tick, digest, dream
    assert all(j["enabled"] is False and j["state"] == "paused" and j.get("next_run_at") is None for j in jobs), jobs
    assert "created PAUSED" in r.stdout
    assert "mode shadow (ramp week1; set by install-default" in ctl(tmp_path, "status").stdout
    assert "mode shadow (ramp week1; set by install-default" in ctl(tmp_path, "mode").stdout

    # upgrade keeps shadow and never resumes a paused job
    r = ctl(tmp_path, "upgrade")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "mode kept: shadow" in r.stdout, r.stdout
    assert config(profile) == cfg
    assert all(j["enabled"] is False for j in ruby_jobs(profile))

    # the owner switches to pilot; upgrade keeps pilot
    assert ctl(tmp_path, "mode", "pilot", "--by", "owner").returncode == 0
    before = config(profile)
    r = ctl(tmp_path, "upgrade")
    assert r.returncode == 0 and "mode kept: pilot" in r.stdout
    assert config(profile) == before and before["mode"] == "pilot"

    # a legacy install without config.json stays shadow (no config is created on upgrade)
    (profile / "workspace" / "config.json").unlink()
    r = ctl(tmp_path, "upgrade")
    assert r.returncode == 0 and "mode kept: shadow" in r.stdout
    assert not (profile / "workspace" / "config.json").exists()

    r = ctl(tmp_path, "uninstall")
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout


def test_install_activate_creates_active_jobs_but_stays_practice(tmp_path):
    profile = make_profile(tmp_path)
    r = ctl(tmp_path, "install", "--activate")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    assert config(profile)["mode"] == "shadow"
    jobs = ruby_jobs(profile)
    assert len(jobs) == 3 and all(j["enabled"] is True and j["state"] == "scheduled" for j in jobs), jobs
    assert "created PAUSED" not in r.stdout


def test_install_live_is_the_explicit_live_opt_in(tmp_path):
    profile = make_profile(tmp_path)
    r = ctl(tmp_path, "install", "--live", "--dry-run")
    assert r.returncode == 0 and "mode pilot (ramp week1, install --live" in r.stdout, r.stdout
    r = ctl(tmp_path, "install", "--live")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    cfg = config(profile)
    assert (cfg["mode"], cfg["ramp"], cfg["mode_set_by"]) == ("pilot", "week1", "install --live")
    assert all(j["enabled"] is True for j in ruby_jobs(profile))


def test_install_shadow_opt_in(tmp_path):
    profile = make_profile(tmp_path)
    r = ctl(tmp_path, "install", "--shadow")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    cfg = config(profile)
    assert cfg["mode"] == "shadow" and cfg["mode_set_by"] == "install --shadow"
    assert all(j["enabled"] is False for j in ruby_jobs(profile))
    assert ctl(tmp_path, "mode", "pilot", "--by", "owner").returncode == 0     # `rubyctl mode` unchanged
    assert config(profile)["mode"] == "pilot"


def test_preseeded_config_is_kept_on_install(tmp_path):
    profile = make_profile(tmp_path)
    (profile / "workspace" / "config.json").write_text(json.dumps({"mode": "shadow", "ramp": "week1"}))
    r = ctl(tmp_path, "install")
    assert r.returncode == 0 and "existing config.json kept (mode shadow)" in r.stdout, r.stdout
    assert config(profile) == {"mode": "shadow", "ramp": "week1"}


@pytest.mark.parametrize("flag", ["--shadow", "--live", "--activate"])
def test_install_flags_are_install_only(tmp_path, flag):
    make_profile(tmp_path)
    r = ctl(tmp_path, "upgrade", flag)
    assert r.returncode == 2 and flag in (r.stdout + r.stderr)


def test_shadow_and_live_are_exclusive(tmp_path):
    profile = make_profile(tmp_path)
    r = ctl(tmp_path, "install", "--shadow", "--live")
    assert r.returncode == 2 and "exclusive" in (r.stdout + r.stderr)
    assert not (profile / "workspace" / "config.json").exists()
