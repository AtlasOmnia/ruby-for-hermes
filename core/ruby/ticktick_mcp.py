"""One noninteractive, read-only TickTick call through Hermes OAuth and MCP 2.

Run the SDK in a disposable process: no shared OAuth cache, event loop, tool
registry, interactive context, server discovery or unbounded shutdown wait.
"""
from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

_URL = "https://mcp.ticktick.com"
_TOOL = "list_undone_tasks_by_time_query"
_OAUTH = {"scope": "tasks:read"}
_LIMIT = 1024 * 1024


def _require(condition):
    if not condition:
        raise ValueError("unavailable")


def _entry(servers, server):
    # Hermes folds punctuation to underscores when naming OAuth state. Refuse
    # ambiguous aliases rather than attach a different server's credentials.
    key = re.sub(r"[^\w-]", "_", server).strip("_").casefold()
    _require(sum(re.sub(r"[^\w-]", "_", name).strip("_")[:128].casefold() == key
                 for name in servers) == 1)
    cfg = servers[server]
    _require(set(cfg) <= {"url", "auth", "oauth", "enabled", "disabled", "tools", "sampling",
                          "timeout", "connect_timeout", "transport"})
    _require(cfg["url"] == _URL and cfg["auth"] == "oauth" and cfg["oauth"] == _OAUTH)
    _require(cfg.get("enabled", True) is True and cfg.get("disabled", False) is False)
    _require(cfg.get("transport", "streamable-http") == "streamable-http")
    tools = cfg.get("tools", {})
    _require(isinstance(tools, dict) and set(tools) <= {"include", "exclude"})
    for kind, patterns in tools.items():
        if isinstance(patterns, str):
            patterns = [patterns]
        _require(isinstance(patterns, list) and all(isinstance(p, str) for p in patterns))
        if kind == "include" or "include" not in tools:  # Hermes: include wins
            _require(any(fnmatch.fnmatchcase(_TOOL, p) for p in patterns) == (kind == "include"))
    return cfg


def _local(server):
    _require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", server) and not server.endswith("_"))
    _require(os.getenv("HERMES_SAFE_MODE", "").lower() in ("", "0", "false", "off", "no"))
    worker = sys.modules.get("agent.safe_worker_policy")
    _require(worker is None or not worker.safe_worker_enabled())
    home = Path(os.environ["HERMES_HOME"])
    host = sys.modules.get("hermes_constants")
    _require(host is None or host.get_hermes_home() == home)
    _require(home.is_absolute() and home.parts[-2:] == ("profiles", "ruby"))
    _require(home.resolve(strict=True) == home and not (home.parent / ".deleted/ruby").exists())
    _require(not (home / "workspace").is_symlink())
    if os.getenv("RUBY_DATA"):
        _require(Path(os.environ["RUBY_DATA"]).resolve() == home / "workspace")
    from ruby import yamlcompat
    path = home / "config.yaml"
    _require(path.is_file() and not path.is_symlink())
    with path.open("rb") as source:
        data = source.read(_LIMIT + 1)
    _require(len(data) <= _LIMIT)
    _entry(yamlcompat.safe_load(data)["mcp_servers"], server)
    return home


def configured(server: str) -> bool:
    """Local config eligibility only. Does not probe the SDK, credentials or service."""
    try:
        _local(server)
        return True
    except Exception:
        return False


def _encode(payload):
    _require(isinstance(payload, (dict, list)))
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    _require(len(data) <= _LIMIT)
    return data


def _authorization(home, server):
    # Match the original selection before each HTTP request, not just after
    # collection. In particular a HOLD during initialization blocks tools/call.
    from ruby import ticktick_setup as setup
    data = home / "workspace"
    doc = setup._selection(data)
    _require(doc and doc["server"] == server)
    try:
        setup.paths.hold_path(data).lstat()
    except FileNotFoundError:
        pass
    else:
        raise ValueError("held")
    setup.permissions.check_file(setup.config.path(data), private=False)
    cfg = setup.config.load(data)
    setup._exclusive(data, cfg)
    policy = setup.firewall.policy_of(cfg)
    if policy is not None:
        _require(policy["environment"] == setup.firewall.PRODUCTION and
                 policy["sources"].get("tasks") == setup.firewall.PRODUCTION)
    return hashlib.sha256(json.dumps([doc, policy], sort_keys=True).encode()).hexdigest()


def read_today(server: str) -> dict | list:
    """Return the tool's JSON object/array unchanged; never turn failure into an empty day."""
    try:
        home = _local(server)
        _require(os.getenv("RUBY_NO_NETWORK") != "1")
        env = {k: v for k, v in os.environ.items() if k in {
            "HOME", "USERPROFILE", "LOCALAPPDATA", "SYSTEMROOT", "SystemRoot", "TEMP", "TMP", "TMPDIR", "DEVELOPER_DIR",
            "HERMES_HOME", "HERMES_AGENT_DIR", "HERMES_SAFE_MODE", "HERMES_SAFE_WORKER", "RUBY_DATA"}}
        from ruby import paths
        env["HERMES_AGENT_DIR"] = str(paths.hermes_agent_dir())   # the child imports Hermes from here
        env["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
        result = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve()), server,
                                 _authorization(home, server)],
                                cwd=home, env=env, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, check=True, timeout=20)
        _require(_local(server) == home and len(result.stdout) <= _LIMIT)
        payload = json.loads(result.stdout)
        _encode(payload)
        return payload
    except Exception:
        # Do not retain SDK errors, task content, paths or subprocess output in exception chains.
        failure = RuntimeError("ticktick_unavailable")
    raise failure


def _client(auth, check):
    import httpx2

    remaining = 2 * _LIMIT

    class Limited(httpx2.AsyncByteStream):
        def __init__(self, stream, media):
            self.media = media
            self.stream = stream

        async def __aiter__(self):
            nonlocal remaining
            # The SDK decodes structuredContent into a dict, losing duplicate
            # keys. Validate each complete JSON message before yielding bytes.
            from ruby.ticktick_payload import _json
            buf = bytearray()
            start = 0
            async for chunk in self.stream:
                remaining -= len(chunk)
                _require(remaining >= 0)
                buf.extend(chunk)
                if self.media != "text/event-stream":
                    continue
                while True:
                    end = buf.find(b"\n", start)
                    if end < 0:
                        break
                    line = buf[start:end].removesuffix(b"\r")
                    _require(b"\r" not in line)
                    start = end + 1
                    if line:
                        continue
                    frame = bytes(buf[:start])
                    del buf[:start]
                    start = 0
                    lines = frame.decode("utf-8").replace("\r\n", "\n").split("\n")
                    fields = [line.partition(":") for line in lines]
                    _require(all(k in ("", "event", "data", "id", "retry") for k, _, _ in fields))
                    data = "\n".join(v.removeprefix(" ") for k, _, v in fields if k == "data")
                    if data:
                        _json(data)
                    yield frame
            if buf:
                _require(self.media == "application/json")
                _json(buf.decode("utf-8"))
                yield bytes(buf)

        async def aclose(self):
            await self.stream.aclose()

    async def before(request):
        check()
        # Never follow redirects, perform registration or send an anonymous
        # probe. A grant needing another endpoint must be renewed in Hermes.
        _require(request.url == httpx2.URL(_URL) and "authorization" in request.headers)

    async def after(response):
        response.raise_for_status()  # no OAuth challenge retries / step-up
        _require(response.headers.get("content-encoding", "identity") == "identity")
        media = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        response.stream = Limited(response.stream, media)

    return httpx2.AsyncClient(auth=auth, trust_env=False, follow_redirects=False, timeout=6,
                              headers={"Accept-Encoding": "identity"},
                              event_hooks={"request": [before], "response": [after]})


async def _fetch(server, permission):
    from hermes_constants import get_hermes_home
    from hermes_cli import profiles
    from hermes_cli.config import load_config_readonly
    from agent.safe_worker_policy import safe_worker_enabled
    from tools.mcp.auth.coordinator import get_manager, HermesMCPOAuthProvider
    from tools.mcp.auth.flows import suppress_interactive_oauth
    from tools.mcp.auth.storage import HermesTokenStorage
    from tools.mcp.handlers import _make_tool_filter
    from tools.mcp.models import mcp_server_enabled
    from tools.mcp.transport import _filter_suspicious_mcp_servers
    from mcp import ClientSession, types
    from mcp.client.streamable_http import streamable_http_client

    home = _local(server)
    _require(not safe_worker_enabled() and get_hermes_home() == home)
    _require(profiles.get_profile_dir("ruby") == home and profiles.profile_exists("ruby"))
    cfg = _entry(load_config_readonly()["mcp_servers"], server)
    _require(mcp_server_enabled(cfg) and _make_tool_filter(server, cfg)(_TOOL))
    _require(server in _filter_suspicious_mcp_servers({server: cfg}))
    _require(hasattr(HermesMCPOAuthProvider, "_hermes_pin_configured_scope"))
    _require(hasattr(HermesMCPOAuthProvider, "_prefetch_oauth_metadata"))
    storage = HermesTokenStorage(server, hermes_home=home)

    def check():
        _require(_local(server) == home)
        _require(_authorization(home, server) == permission)
        # Only inspect path metadata; Hermes alone handles credential bytes.
        directory = home / "mcp-tokens"
        _require(directory.resolve(strict=True) == directory)
        for path in directory.glob(server + ".*"):
            _require(path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1)
        _require(storage.has_cached_tokens())

    check()
    with suppress_interactive_oauth():
        auth = get_manager().get_or_build_provider(server, _URL, _OAUTH)
        _require(isinstance(auth, HermesMCPOAuthProvider) and auth._hermes_configured_scope == "tasks:read")
        # On a metadata cache miss this Hermes build otherwise creates its own
        # unbounded discovery client outside our endpoint fence. This provider
        # belongs solely to this one-shot worker.
        async def no_discovery():
            raise RuntimeError("discovery disabled")

        auth._prefetch_oauth_metadata = no_discovery
        async with _client(auth, check) as client, streamable_http_client(_URL, http_client=client) as streams:
            async with ClientSession(*streams, read_timeout_seconds=8) as session:
                await session.initialize()
                # call_tool() implicitly lists tools and evaluates server-provided
                # JSON Schema. Request the typed result directly instead.
                request = types.CallToolRequest(params=types.CallToolRequestParams(name=_TOOL, arguments={}))
                result = await session.send_request(request, types.CallToolResult)
        check()
    _require(not result.is_error)
    from ruby.ticktick_payload import _unwrap, _json
    envelope = result.model_dump(mode="json", by_alias=True, exclude_none=True)
    _require(envelope.pop("resultType", "complete") == "complete")
    _unwrap(envelope)  # reject duplicate keys and contradictory representations
    if result.structured_content is not None:
        return result.structured_content
    return _json(result.content[0].text)


if __name__ == "__main__":
    import logging
    logging.disable(logging.CRITICAL)
    output = sys.stdout.buffer
    sys.stdout = sys.stderr
    agent = Path(os.environ["HERMES_AGENT_DIR"])      # set by read_today
    _require(agent.is_absolute() and (agent / "hermes_constants.py").is_file())
    sys.path.insert(0, str(agent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from ruby import paths
    # A bare Python (Hermes' Windows scheduler hands its packages over in PYTHONPATH, which -I drops).
    # Nothing to attach (Hermes without its own venv): its packages are this Python's, or the imports below fail.
    try:
        paths.attach_hermes_packages(agent)
    except Exception:
        pass
    output.write(_encode(asyncio.run(asyncio.wait_for(_fetch(sys.argv[1], sys.argv[2]), timeout=14))))