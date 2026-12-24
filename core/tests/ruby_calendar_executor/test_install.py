"""Exercise the installed package, not merely repository imports."""
import json
import os
from pathlib import Path
import subprocess
import sys

import calendarctl
from ruby.calendar import setup


def test_install_verify_and_installed_worker_without_calendar(tmp_path):
    home = tmp_path / "hermes"
    home.mkdir(mode=0o700)
    profile = calendarctl.install(home)
    result = calendarctl.verify(home)
    assert result["installed"] and result["state"] == "not_set_up"
    assert not list(profile.rglob("*todoist*"))
    assert not (home / "profiles" / "ruby-hands").exists()
    manifest = setup.read(profile / "workspace" / "calendar-manifest.json")
    assert manifest["job_id"]
    import rubyctl
    cj = rubyctl.cron_api(profile)
    with cj.use_cron_store(profile):
        job = cj.get_job(manifest["job_id"])
    assert job["no_agent"] is True and job["enabled_toolsets"] == []
    assert job["enabled"] is False and job["state"] == "paused"
    assert job["schedule"]["expr"] == "* 8-22 * * *"  # retain the original quiet-hour window
    env = {**os.environ, "HOME": str(tmp_path), "HERMES_HOME": str(profile)}
    cp = subprocess.run([sys.executable, "-I", "-B", str(profile / "scripts" / "ruby_calendar.py")],
                        env=env, text=True, capture_output=True, timeout=20)
    assert cp.returncode == 2
    assert "config_missing" in cp.stderr
    assert not (profile / "google_token.json").exists()


def test_host_oauth_scope_is_narrow_and_profile_is_required(tmp_path, monkeypatch):
    from ruby.calendar import host
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "ruby-hands"))
    try:
        host.load("setup")
    except ValueError as exc:
        assert str(exc) == "calendar_profile_required"
    else:
        raise AssertionError("wrong profile accepted")
    assert host.SCOPE.endswith("/calendar.app.created")


def test_calendar_lifecycle_through_installed_rubyctl_outside_repo(tmp_path):
    import rubyctl
    home = tmp_path / 'isolated-home'
    scripts = home / 'profiles/ruby/scripts'
    scripts.mkdir(parents=True, mode=0o700)
    for rel, source in rubyctl.sources().items():
        target = scripts / rel
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        target.write_bytes(source.read_bytes())
        target.chmod(0o600)
    env = {**os.environ, 'HOME': str(tmp_path), 'HERMES_HOME': str(home)}
    for op in ('install', 'status', 'verify', 'upgrade', 'uninstall'):
        cp = subprocess.run([sys.executable, '-I', '-B', str(scripts / 'rubyctl.py'), 'calendar', op,
                             '--hermes-home', str(home)], env=env, capture_output=True, text=True, timeout=60)
        assert cp.returncode == 0, (op, cp.stdout, cp.stderr)
    assert not (home / 'profiles/ruby-calendar').exists()
    assert list((home / 'calendar-archive').glob('removed-*'))
    assert not (home / 'profiles/ruby-hands').exists()


def test_upgrade_from_round1_package_adds_dependency_without_losing_calendar_choice(tmp_path):
    home = tmp_path / 'hermes'
    home.mkdir(mode=0o700)
    profile = calendarctl.install(home)
    manifest_path = profile / 'workspace/calendar-manifest.json'
    manifest = setup.read(manifest_path)
    # Round one shipped this exact closure without paths.py; installed code is still hash-verified.
    manifest['files'].pop('scripts/ruby/paths.py')
    (profile / 'scripts/ruby/paths.py').unlink()
    setup.save(manifest_path, manifest)
    setup.save(profile / 'workspace/calendar.json', {'calendar_id': 'invented@group.calendar.google.com'})
    before = (profile / 'workspace/calendar.json').read_bytes()
    calendarctl.upgrade(home)
    assert (profile / 'workspace/calendar.json').read_bytes() == before
    assert (profile / 'scripts/ruby/paths.py').is_file()
    assert calendarctl.verify(home)['installed']
