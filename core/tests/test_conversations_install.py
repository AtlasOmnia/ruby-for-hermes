"""Fresh and upgraded installs: real rubyctl entry, invented home, fake Hermes CLI, jobs paused."""
import json

from test_rubyctl import ctl, cron_jobs, pytestmark  # noqa: F401


def install(root):
    result = ctl(root, 'install')
    assert result.returncode == 0, result.stdout + result.stderr


def test_fresh_install_gets_direct_mode_but_no_jobs_are_started(tmp_path):
    data = tmp_path / 'profiles' / 'ruby' / 'workspace'
    data.mkdir(parents=True)
    dry = ctl(tmp_path, 'install', '--dry-run')
    assert dry.returncode == 0 and not (data / 'scan.json').exists()
    install(tmp_path)
    assert (data / 'scan.json').is_file(), 'new installs need the all-app reading choice'
    saved = json.loads((data / 'scan.json').read_text())
    assert saved['conversations']['mode'] == 'direct'
    assert saved['hermes_root'] == str(tmp_path)
    assert all(j['enabled'] is False for j in cron_jobs(data.parent))


def test_upgrade_keeps_existing_scan_bytes_exactly(tmp_path):
    data = tmp_path / 'profiles' / 'ruby' / 'workspace'
    data.mkdir(parents=True)
    raw = b'{"schema":"ruby-scan/v1", "sources":["telegram"], "telegram_dm_only":false}\n'
    (data / 'scan.json').write_bytes(raw)
    install(tmp_path)
    assert (data / 'scan.json').read_bytes() == raw
    upgraded = ctl(tmp_path, 'upgrade', '--force')
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert (data / 'scan.json').read_bytes() == raw


def test_old_unconfigured_install_is_not_enabled_by_upgrade(tmp_path):
    data = tmp_path / 'profiles' / 'ruby' / 'workspace'
    data.mkdir(parents=True)
    (data / 'config.json').write_text('{"mode":"shadow","ramp":"week1"}')
    install(tmp_path)
    assert not (data / 'scan.json').exists()
    upgraded = ctl(tmp_path, 'upgrade', '--force')
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert not (data / 'scan.json').exists()
