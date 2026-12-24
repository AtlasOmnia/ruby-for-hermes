"""Real authenticated routes, isolated pinned snapshot of a synthetic setup module. No OAuth."""
import hashlib
import json
import os
import shlex
import sys
from pathlib import Path

import pytest

URL = "/api/plugins/ruby-controls/ticktick"
OFF = dict(enabled=False, server=None, lane=None, configured=False)
DOUBLE = """
import json

def status(data):
    p = data / 'ticktick-test.json'
    return json.loads(p.read_text()) if p.exists() else dict(enabled=False, server=None, lane=None, configured=False)

def apply(data, *, enabled, server, lane, expected):
    if expected != status(data):
        raise ValueError('private error')
    row = dict(enabled=enabled, server=server, lane=lane, configured=True)
    (data / 'ticktick-test.json').write_text(json.dumps(row))
    return row
"""


@pytest.fixture
def setup(host, ruby_ws, tmp_path, monkeypatch):
    client, auth = host
    assert client.get(URL).status_code == client.post(URL, json={}).status_code == 401
    client.get(URL, headers=auth)
    api = next(m for m in list(sys.modules.values()) if getattr(m, 'PLUGIN', None) == 'ruby-controls'
               and hasattr(m, '_intents'))
    core = tmp_path / 'core'
    (core / 'ruby').mkdir(parents=True)
    files = {'ruby/__init__.py': b'', 'ruby/ticktick_setup.py': DOUBLE.encode()}
    for rel, content in files.items():
        (core / rel).write_bytes(content)
    monkeypatch.setattr(api, 'TICKTICK_TRUST', {k: hashlib.sha256(v).hexdigest() for k, v in files.items()})
    manifest = ruby_ws / 'manifest.json'
    saved = tmp_path / 'manifest.json'
    if manifest.exists() or manifest.is_symlink():
        manifest.rename(saved)
    try:
        manifest.write_text(json.dumps({'repo': str(core), 'profile': 'ruby'}))
        yield api, core
    finally:
        (ruby_ws / 'ticktick-test.json').unlink(missing_ok=True)
        manifest.unlink(missing_ok=True)
        if saved.exists() or saved.is_symlink():
            saved.rename(manifest)


def test_ticktick_routes(host, setup, monkeypatch):
    api, core = setup
    client, auth = host

    def get():
        return client.get(URL, headers=auth)

    def post(**changes):
        body = dict(target_profile='ruby', enabled=True, consent_today_only=True, server='tasks-2', lane='work', expected=OFF)
        return client.post(URL, headers=auth, json={**body, **changes})

    assert get().json() == OFF
    assert post(target_profile='assistant').status_code != 200
    for invalid in [dict(server='https://bad.invalid'), dict(lane=''), dict(lane=[]), dict(enabled=1),
                    dict(consent_today_only=False), dict(consent_today_only=1), dict(expected={}), dict(token='private')]:
        assert post(**invalid).status_code == 400
    assert get().json() == OFF
    on = dict(enabled=True, configured=True, server='tasks-2', lane='work')
    assert post().json() == get().json() == on
    stale = post()
    assert stale.status_code == 409 and 'private' not in stale.text
    assert post(enabled=False, consent_today_only=False, expected=on).json() == get().json() == {**on, 'enabled': False}
    with monkeypatch.context() as m:
        m.setattr(api, '_scope', lambda: {'state': 'not_ruby_profile'})
        assert get().status_code != 200 and post().status_code != 200
    with monkeypatch.context() as m:
        m.setattr(api, '_caller', lambda request: None)
        assert get().status_code == post().status_code == 403
    (core / 'ruby/ticktick_setup.py').write_bytes(b'# drift')
    assert get().status_code == post().status_code == 503
    monkeypatch.setattr(api, 'TICKTICK_TRUST', {})
    assert get().status_code == post().status_code == 503


@pytest.mark.parametrize('hermes', ["print('hello')", "raise SystemExit(3)", "raise RuntimeError('private')"],
                         ids=['prints', 'exits', 'fails'])
def test_loading_hermes_never_hides_the_answer(ruby_ws, setup, monkeypatch, hermes):
    """A saved change must not look failed because Hermes printed something or stopped while its packages loaded."""
    api, core = setup
    code = f"def hermes_agent_dir():\n    return 'nowhere'\n\n\ndef attach_hermes_packages(agent):\n    {hermes}\n".encode()
    (core / 'ruby/paths.py').write_bytes(code)
    monkeypatch.setitem(api.TICKTICK_TRUST, 'ruby/paths.py', hashlib.sha256(code).hexdigest())
    on = dict(enabled=True, server='tasks-2', lane='work', configured=True)
    assert api._ticktick_call(ruby_ws.parent, dict(enabled=True, server='tasks-2', lane='work', expected=OFF)) == on
    assert api._ticktick_call(ruby_ws.parent) == on


CORE = Path(os.environ.get("RC_RUBY_CORE", "/nonexistent"))


def test_windows_children_get_the_users_own_folders(host, tmp_path, monkeypatch):
    client, auth = host
    client.get(URL, headers=auth)
    api = next(m for m in list(sys.modules.values()) if getattr(m, 'PLUGIN', None) == 'ruby-controls'
               and hasattr(m, '_intents'))
    assert set(api._hermes_agent_dir()) == {"HERMES_AGENT_DIR"}
    monkeypatch.setattr(api, "_WINDOWS", True)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", "relative")      # not a real folder: left out
    assert {k: v for k, v in api._hermes_agent_dir().items() if k != "HERMES_AGENT_DIR"} == {"LOCALAPPDATA": str(tmp_path)}


def bare_python(tmp_path):
    """The base Python of the environment Hermes selected, with no packages of its own and, as on Windows, no time
    zones until packages are attached."""
    import hermes_constants
    from pm.environments import selected_venv
    venv = selected_venv(Path(hermes_constants.__file__).resolve().parent)
    cfg = dict(line.split(" = ", 1) for line in (venv / "pyvenv.cfg").read_text().splitlines() if " = " in line)
    base = next(p for p in (Path(cfg["home"]) / n for n in ("python3", "python")) if p.is_file())
    code = """
import runpy, sys, zoneinfo
assert sys.prefix == sys.base_prefix
sys.path[:] = [p for p in sys.path if 'site-packages' not in p]
class ZoneInfo(zoneinfo.ZoneInfo):
    def __new__(cls, key):
        if not any('site-packages' in p for p in sys.path):
            raise zoneinfo.ZoneInfoNotFoundError(key)
        return super().__new__(cls, key)
zoneinfo.ZoneInfo = ZoneInfo
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""
    (tmp_path / "bare.py").write_text(code)
    exe = tmp_path / "bare-python"
    exe.write_text(f"#!/bin/sh\nfor last; do :; done\nexec {shlex.quote(str(base))} -I -B "
                   f"{shlex.quote(str(tmp_path / 'bare.py'))} \"$last\"\n")
    exe.chmod(0o700)
    return exe


@pytest.mark.skipif(os.name == "nt", reason="uses a shell wrapper")
@pytest.mark.parametrize("bare", [True, False], ids=["bare-python", "this-python"])
def test_the_real_switch_on_a_bare_python(host, ruby_ws, tmp_path, monkeypatch, bare):
    """The Hermes dashboard may run on a Python without Hermes' packages, which the switch needs to read the Hermes
    settings. Real Ruby files and trust table, invented settings; no sign-in and no network."""
    client, auth = host
    client.get(URL, headers=auth)
    api = next(m for m in list(sys.modules.values()) if getattr(m, 'PLUGIN', None) == 'ruby-controls'
               and hasattr(m, '_intents'))
    if bare:
        monkeypatch.setattr(api, "_child_python", lambda: str(bare_python(tmp_path)))
    seen, run = [], api.subprocess.run
    monkeypatch.setattr(api.subprocess, "run", lambda *a, **kw: seen.append(kw["env"]) or run(*a, **kw))
    home, manifest = ruby_ws.parent, ruby_ws / "manifest.json"
    config, saved = home / "config.yaml", tmp_path / "manifest.json"
    before = config.read_bytes()
    if manifest.exists() or manifest.is_symlink():
        manifest.rename(saved)
    entry = {"url": "https://mcp.ticktick.com", "auth": "oauth", "oauth": {"scope": "tasks:read"},
             "sampling": {"enabled": False}, "tools": {"include": ["list_undone_tasks_by_time_query"]}}
    try:
        manifest.write_text(json.dumps({"repo": str(CORE), "profile": "ruby"}))
        config.write_text(json.dumps({"plugins": {"enabled": ["ruby-controls"]}, "mcp_servers": {"my-tasks": entry}}))
        on = dict(enabled=True, server="my-tasks", lane="personal", configured=True)
        assert api._ticktick_call(home, dict(enabled=True, server="my-tasks", lane="personal", expected=OFF)) == on
        assert api._ticktick_call(home) == on
        assert api._ticktick_call(home, dict(enabled=False, server="my-tasks", lane="personal", expected=on)) == OFF
        assert {e.get("HERMES_AGENT_DIR") for e in seen} == set(api._hermes_agent_dir().values()) != set()
        if not bare:      # a folder without Hermes: the switch still answers
            monkeypatch.setattr(api, "_hermes_agent_dir", lambda: {"HERMES_AGENT_DIR": str(tmp_path / "none")})
            assert api._ticktick_call(home) == OFF
    finally:
        config.write_bytes(before)
        (ruby_ws / "ticktick.json").unlink(missing_ok=True)
        manifest.unlink(missing_ok=True)
        if saved.exists() or saved.is_symlink():
            saved.rename(manifest)
