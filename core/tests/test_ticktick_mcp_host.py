"""Offline contract with installed Hermes, MCP and httpx2; replace only the wire."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from ticktick_fixture import task_blocks

from test_ticktick_mcp import TOOL, profile, put, tt


AGENT = Path(os.getenv("HERMES_AGENT_DIR") or Path.home() / ".hermes/hermes-agent")
pytestmark = pytest.mark.skipif(not (AGENT / "tools/mcp/auth/coordinator.py").is_file()
                                or importlib.util.find_spec("httpx2") is None
                                or importlib.util.find_spec("mcp") is None, reason="requires Hermes with MCP 2")

# Test-only isolated bootstrap. No server, network, real home or external CLI.
WIRE = r"""
import sys, os, json, runpy, pathlib
mode = sys.argv.pop(1)
sys.argv.pop(0)
home = pathlib.Path(os.environ['HERMES_HOME'])
assert pathlib.Path.home() == home.parents[2]
# A Hermes git checkout runs git once per process to learn its own version: let it, before the audit starts.
sys.path.insert(0, os.environ['HERMES_AGENT_DIR'])
from hermes_cli.version_info import get_version_info
get_version_info()
del sys.path[0]
def audit(event, args):
    if os.name == 'nt' and event in ('socket.bind', 'socket.connect') and sys._getframe(1).f_code.co_name == '_fallback_socketpair':
        return    # Windows only: the event loop wakes itself through a loopback pair that Python builds here
    if event in ('socket.getaddrinfo', 'socket.connect', 'socket.bind', 'subprocess.Popen', 'webbrowser.open'):
        (home/'blocked').write_text(event)
        raise RuntimeError('forbidden')
sys.addaudithook(audit)
import httpx2
async def response(self, request):
    from tools.mcp.auth.flows import _is_interactive
    assert not _is_interactive()
    assert str(request.url).rstrip('/') == 'https://mcp.ticktick.com'
    assert request.headers['authorization'] == 'Bearer fictional'
    req = json.loads(await request.aread())
    with (home/'requests').open('a') as f:
        print(json.dumps(req), file=f)
    if req['method'] == 'initialize':
        result = {'protocolVersion':req['params']['protocolVersion'], 'capabilities':{'tools':{}},
                  'serverInfo':{'name':'fixture','version':'1'}}
        if mode == 'hold':
            (home/'workspace/HOLD').touch()
        if mode == 'disconnect':
            (home/'workspace/ticktick.json').unlink()
        if mode == 'disable':
            (home/'config.yaml').write_text('{}')
        if mode == 'logout':
            (home/'mcp-tokens/my-tasks.json').unlink()
    elif req['method'] == 'notifications/initialized':
        return httpx2.Response(202, stream=httpx2.ByteStream(b''))
    elif req['method'] == 'tools/call':
        result = {'content':[{'type':'text','text':'[{"title":"fictional"}]'}]}
        if mode in ('scheduled', 'scheduled_meta'):
            result['content'][0]['text'] = json.dumps([{'id':'a1', 'title':'Book checkup', 'priority':5,
                                                         'dueDate':'2026-11-23', 'status':0}])
        if mode == 'scheduled_meta':
            body = {'tasks': json.loads(result['content'][0]['text'])}
            result['content'][0]['text'] = json.dumps(body)
            result.update(structuredContent=body, isError=False, _meta={'example.org/info':'private'})
        if mode in ('blocks', 'blocks_text', 'blocks_conflict'):
            result = json.loads(BLOCK_FIXTURE)
            if mode == 'blocks_text':
                del result['structuredContent']
            if mode == 'blocks_conflict':
                result['structuredContent']['result'].pop()
        if mode == 'duplicate':
            result['content'][0]['text'] = '{"tasks":[1],"tasks":[]}'
        if mode in ('structured','dup_wire','dup_sse','sse'):
            result['content'] = []
        if mode in ('structured', 'conflict','dup_wire','dup_sse','sse'):
            result['structuredContent'] = {'tasks':[]}
        if mode == 'error':
            result.update(isError=True, content=[{'type':'text','text':'private'}])
        if mode == 'oversize':
            result['content'][0]['text'] = '["' + 'x' * 2200000 + '"]'
        if mode == 'challenge':
            return httpx2.Response(403,headers={'WWW-Authenticate':'Bearer scope="tasks:write"'},
                                   stream=httpx2.ByteStream(b'private'))
    else:
        raise AssertionError(req['method'])
    data = json.dumps({'jsonrpc':'2.0','id':req['id'],'result':result}).encode()
    if req['method'] == 'tools/call':
        if mode in ('dup_wire', 'dup_sse'):
            data = data.replace(b'"tasks": []', b'"tasks": [{"id":"x"}], "tasks": []')
        if mode in ('dup_sse','sse'):
            return httpx2.Response(200, headers={'content-type':'text/event-stream'},
                                   stream=httpx2.ByteStream(b'data: ' + data + b'\r\n\r\n'))
    return httpx2.Response(200, headers={'content-type':'application/json'},stream=httpx2.ByteStream(data))
httpx2.AsyncHTTPTransport.handle_async_request = response
runpy.run_path(sys.argv[0], run_name='__main__')
"""


@pytest.mark.parametrize("mode", ["dup_wire", "dup_sse", "sse", "hold", "disconnect", "conflict", "duplicate", "scheduled", "scheduled_meta", "blocks", "blocks_text", "blocks_conflict", "text", "structured", "missing", "disable", "logout", "error", "oversize", "challenge"])
def test_real_mcp(profile, monkeypatch, mode):
    put(profile)
    home = profile.parent
    monkeypatch.setenv("HERMES_AGENT_DIR", str(AGENT))
    monkeypatch.setenv("USERPROFILE", str(home.parents[2]))
    monkeypatch.setenv("DEVELOPER_DIR", str(home / "missing"))
    state = home / "mcp-tokens"
    state.mkdir()
    if mode != "missing":
        (state / "my-tasks.json").write_text(json.dumps({"access_token": "fictional", "token_type": "Bearer",
                                                        "scope": "tasks:read"}))
        (state / "my-tasks.client.json").write_text(json.dumps({"client_id": "fixture", "token_endpoint_auth_method": "none",
                        "redirect_uris": ["http://localhost:41234/callback"], "scope": "tasks:read"}))
    run = subprocess.run
    def offline(command, **kw):
        assert command[:3] == [sys.executable, "-I", "-B"]
        return run([*command[:3], "-c", f"BLOCK_FIXTURE = {json.dumps(task_blocks())!r}\n" + WIRE, mode, *command[3:]], **kw)
    monkeypatch.setattr(subprocess, "run", offline)
    from ruby import ticktick_setup
    workspace = home / "workspace"
    workspace.mkdir(mode=0o700)
    ticktick_setup.apply(workspace, enabled=True, server="my-tasks", lane="personal",
                         expected=ticktick_setup.status(workspace))
    if mode in {"scheduled", "scheduled_meta", "blocks", "blocks_text"}:
        from ruby import snapshot, hermes_host
        from conftest import et
        seen = []
        build = snapshot.build
        def capture(*args, **kwargs):
            result = build(*args, **kwargs)
            seen.append(result)
            return result
        monkeypatch.setattr(snapshot, "build", capture)
        monkeypatch.setenv("RUBY_NOW", et(2026, 11, 23, 9).isoformat())
        assert hermes_host.main() == 0
        assert seen[0]["coverage"][0]["ok"], seen[0]["coverage"]
        records = seen[0]["records"]
        expected = [f"Errand {i}" for i in range(4)] if mode.startswith("blocks") else ["Book checkup"]
        assert sorted(row["title"] for row in records) == expected
        assert all(row["provider"] == "ticktick" and row["priority"] == "p1" and "fp" not in row
                   for row in records)
    elif mode in {"text", "structured", "sse"}:
        assert tt.read_today("my-tasks") == ({"tasks": []} if mode != "text" else [{"title": "fictional"}])
    else:
        with pytest.raises(RuntimeError, match="^ticktick_unavailable$"):
            tt.read_today("my-tasks")
    assert not (home / "blocked").exists()  # no DNS, callback, browser or other process
    log = home / "requests"
    if mode == "missing":
        assert not log.exists()
        return
    requests = [json.loads(row) for row in log.read_text().splitlines()]
    assert "sampling" not in requests[0]["params"]["capabilities"]
    methods = [row["method"] for row in requests]
    if mode in {"disable", "logout", "hold", "disconnect"}:
        assert methods == ["initialize"]
    else:
        assert methods == ["initialize", "notifications/initialized", "tools/call"]
        params = requests[-1]["params"]
        assert params.pop("_meta", {}) == {}  # SDK 2 sends an empty protocol envelope
        assert params == {"name": TOOL, "arguments": {}}


# The child up to its first network step, with everything it imports from Hermes and its packages.
IMPORTS = r"""
import asyncio, runpy, sys
sys.argv.pop(0)
import zoneinfo
bare = set(sys.path)
class ZoneInfo(zoneinfo.ZoneInfo):      # Windows: no zones until Hermes' packages (tzdata) are there
    def __new__(cls, key):
        if set(sys.path) == bare or not any('site-packages' in p for p in set(sys.path) - bare):
            raise zoneinfo.ZoneInfoNotFoundError(key)
        return super().__new__(cls, key)
zoneinfo.ZoneInfo = ZoneInfo
def run(waiting):
    waiting.close()
    import httpx2, mcp, tools.mcp.auth.coordinator, hermes_cli.config
    return ['loaded', sys.prefix == sys.base_prefix]
asyncio.run = run
runpy.run_path(sys.argv[0], run_name='__main__')
"""


def test_the_child_finds_hermes_packages_on_a_bare_python(profile, monkeypatch):
    """Hermes' Windows scheduler runs scripts on the base Python and hands its packages over in PYTHONPATH, which the
    isolated child (``-I``) ignores."""
    monkeypatch.setenv("HERMES_AGENT_DIR", str(AGENT))
    monkeypatch.setenv("DEVELOPER_DIR", str(profile.parent / "missing"))
    monkeypatch.setattr(tt, "_local", lambda server: profile.parent)
    monkeypatch.setattr(tt, "_authorization", lambda home, server: "x")
    monkeypatch.setattr(tt.sys, "executable", sys._base_executable)
    run = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda c, **kw: run([*c[:3], "-c", IMPORTS, *c[3:]], **kw))
    assert tt.read_today("my-tasks") == ["loaded", True]


def test_the_config_is_read_without_pyyaml(profile, monkeypatch):
    """Hermes' core install has ``ruamel.yaml`` but not PyYAML."""
    pytest.importorskip("ruamel.yaml")
    put(profile)
    assert tt.configured("my-tasks")
    monkeypatch.setitem(sys.modules, "yaml", None)
    assert tt.configured("my-tasks")


@pytest.mark.parametrize("attach", [lambda agent: False, lambda agent: 1 / 0], ids=["none", "broken"])
def test_the_child_goes_on_when_there_is_nothing_to_attach(monkeypatch, capfdbinary, attach):
    """A Hermes installed without its own venv: its packages are this Python's. Missing ones fail on import anyway."""
    import asyncio
    import runpy
    from ruby import paths
    monkeypatch.setenv("HERMES_AGENT_DIR", str(AGENT))
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "argv", ["x", "my-tasks", "p"])
    monkeypatch.setattr(sys, "stdout", sys.stdout)
    monkeypatch.setattr(paths, "attach_hermes_packages", attach)
    monkeypatch.setattr(asyncio, "run", lambda waiting: waiting.close() or ["read"])
    try:
        runpy.run_path(tt.__file__, run_name="__main__")
    finally:
        import logging
        logging.disable(logging.NOTSET)
    assert b"read" in capfdbinary.readouterr().out
