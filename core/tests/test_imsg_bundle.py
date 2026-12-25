"""Bundled opt-in iMessage plugin: fictional homes only; no Messages access."""
import json
from pathlib import Path

import pytest
import rubyctl as ctlmod
from test_rubyctl import ctl

CORE = Path(__file__).resolve().parents[1]


def test_plugin_is_shipped_with_matching_shared_core():
    files = ctlmod.plugin_sources()
    assert 'ruby_imsg/adapter.py' in files
    for src in (CORE / 'ruby' / 'imsgcore').glob('*.py'):
        assert (CORE / 'plugins' / 'ruby_imsg' / 'imsgcore' / src.name).read_bytes() == src.read_bytes()


def test_setup_entry_exists():
    assert callable(getattr(ctlmod, 'imessage_cmd', None))


@pytest.mark.parametrize('enabled', [True, False])
def test_install_upgrade_verify_uninstall_keeps_existing_binding_and_enabled_state(tmp_path, enabled):
    profile = tmp_path / 'profiles' / 'ruby'
    plugin = profile / 'plugins' / 'ruby_imsg'
    plugin.mkdir(parents=True)
    # Hand-installed files, absent from the old Ruby manifest. Settings are not package files.
    import shutil
    source = CORE / 'plugins' / 'ruby_imsg'
    if source.exists():
        shutil.copytree(source, plugin, dirs_exist_ok=True)
    binding = b'{"enabled":true,"owner":"ruby","chat_guid":"iMessage;-;person@example.invalid","chat_rowid":7,"allowed_sender":"person@example.invalid"}\n'
    (profile / 'imsg.json').write_bytes(binding)
    (profile / 'config.yaml').write_text('plugins:\n  enabled: ' + ('[ruby_imsg]' if enabled else '[]') + '\n')
    r = ctl(tmp_path, 'install')
    assert r.returncode == 0, r.stdout + r.stderr
    manifest_path = profile / 'workspace' / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    # Exactly the pre-bundle upgrade state: unmanaged hand install and old manifest file set.
    shipped = manifest['files']
    manifest['files'] = {k:v for k,v in shipped.items() if 'ruby_imsg' not in Path(k).parts}
    assert len(manifest['files']) < len(shipped)
    manifest_path.write_text(json.dumps(manifest))
    r = ctl(tmp_path, 'upgrade')
    assert r.returncode == 0, r.stdout + r.stderr
    assert (plugin / 'adapter.py').exists()
    assert any('ruby_imsg' in Path(k).parts for k in json.loads(manifest_path.read_text())['files'])
    assert ctlmod._effectively_enabled(ctlmod.paths(tmp_path), 'ruby_imsg') is enabled
    assert (profile / 'imsg.json').read_bytes() == binding
    assert ctl(tmp_path, 'verify').returncode == 0
    r = ctl(tmp_path, 'uninstall')
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (plugin / 'adapter.py').exists()
    assert not ctlmod._effectively_enabled(ctlmod.paths(tmp_path), 'ruby_imsg')
    assert (profile / 'imsg.json').read_bytes() == binding


def test_fresh_install_does_not_enable_imessage(tmp_path):
    profile = tmp_path / 'profiles' / 'ruby'
    profile.mkdir(parents=True)
    r = ctl(tmp_path, 'install')
    assert r.returncode == 0, r.stdout + r.stderr
    assert (profile / 'plugins' / 'ruby_imsg' / 'adapter.py').exists()
    assert not ctlmod._effectively_enabled(ctlmod.paths(tmp_path), 'ruby_imsg')
    assert not (profile / 'imsg.json').exists()
