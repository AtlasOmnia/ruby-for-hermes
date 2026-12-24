"""Source-scoped settings saves with synthetic private workspaces."""
import json
import os
from pathlib import Path

import pytest


def api():
    import ruby
    from importlib import import_module
    assert (Path(ruby.__file__).parent / 'collectors_setup.py').is_file(), 'safe source-scoped writer missing'
    return import_module('ruby.collectors_setup')


def workspace(tmp_path):
    tmp_path.chmod(0o700)
    return tmp_path


def seed(data, raw):
    path = data / 'collectors.json'
    path.write_bytes(raw)
    path.chmod(0o600)
    return path


def test_preserves_unrelated_and_unnamed_keys(tmp_path):
    s = api()
    data = workspace(tmp_path)
    raw = b'{"_comment":"hand written", "weather":{"lat":12,"lon":30,"hours":12}, "bills":{"enabled":false}, "future":{"x":[1,2]}}'
    p = seed(data, raw)
    rev = s.revision(data)
    s.update(data, 'weather', {'lon': 31}, expected_revision=rev)
    expected = json.loads(raw)
    expected['weather']['lon'] = 31
    assert json.loads(p.read_bytes()) == expected
    assert s.revision(data) != rev
    with pytest.raises(ValueError):
        s.update(data, 'weather', {'lat': 10}, expected_revision=rev)
    assert json.loads(p.read_bytes()) == expected


def test_absent_and_nested_notes(tmp_path):
    s = api()
    data = workspace(tmp_path)
    s.update(data, 'notes.obsidian', {'enabled': False}, expected_revision=s.revision(data))
    assert json.loads((data / 'collectors.json').read_bytes()) == {'notes': {'obsidian': {'enabled': False}}}


@pytest.mark.parametrize('raw', [b'{"weather":{},"weather":{}}', b'{"weather":null}', b'{bad', b'{"x":NaN}'])
def test_invalid_unchanged(tmp_path, raw):
    s = api()
    data = workspace(tmp_path)
    p = seed(data, raw)
    with pytest.raises(ValueError):
        s.update(data, 'weather', {'lat': 1}, expected_revision=None)
    assert p.read_bytes() == raw


def test_unsafe_links_refused(tmp_path):
    s = api()
    data = workspace(tmp_path)
    other = data / 'other'
    other.write_bytes(b'{}')
    other.chmod(0o600)
    p = data / 'collectors.json'
    try:
        p.symlink_to(other)
    except OSError:
        pytest.skip('symlinks unavailable')
    with pytest.raises((ValueError, RuntimeError)):
        s.update(data, 'weather', {'lat': 1}, expected_revision=None)
    assert other.read_bytes() == b'{}'


def test_unknown_source_and_invalid_changes_refused(tmp_path):
    s = api()
    data = workspace(tmp_path)
    for source, changes in [('schema', {'x': 1}), ('weather', {'lat': 'wrong'})]:
        with pytest.raises(ValueError):
            s.update(data, source, changes, expected_revision=s.revision(data))
    assert not (data / 'collectors.json').exists()

def test_hardlink_and_public_settings_refused(tmp_path):
    s = api()
    data = workspace(tmp_path)
    p = seed(data, b'{}')
    if os.name == 'posix':
        p.chmod(0o644)
        with pytest.raises(ValueError):
            s.revision(data)
        p.chmod(0o600)
    link = data / 'linked'
    try:
        os.link(p, link)
    except OSError:
        pytest.skip('hard links unavailable')
    with pytest.raises(ValueError):
        s.revision(data)
    assert p.read_bytes() == b'{}'
