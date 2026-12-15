"""Beta 4 hosted connector transport (``ruby.collectors.hosted_read``).

In-process: the allowlist, account / timeout / argument checks, result unwrapping, error-code sanitising, data-use
refusal, the bounded wait and the one-dispatch slot, against an injected dispatch. Out of process: the REAL installed
Hermes dispatch (``HERMES_AGENT_DIR``) in a disposable ``HERMES_HOME`` against a fake connector gateway on loopback,
including a fire through Hermes' own no-agent cron job path. Every child process blocks any network target but the
fake gateway with an audit hook. Synthetic data and a synthetic guest token only; no provider, no real profile.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from child_env import child_env
from conftest import REPO
from ruby.collectors import hosted_read
from ruby.collectors.base import CollectorError

AGENT = Path(os.environ.get("HERMES_AGENT_DIR") or Path(sys.prefix).parent)   # the Hermes venv's owning checkout
HAS_HERMES = (AGENT / "tools" / "calls.py").exists() and (AGENT / "tools" / "connectors" / "dispatch.py").exists()
needs_hermes = pytest.mark.skipif(not HAS_HERMES, reason="installed Hermes agent not present")

GMAIL = "connectors__gmail__FETCH_EMAILS"
CAL = "connectors__googlecalendar__EVENTS_LIST"
TASKS = "connectors__todoist_mcp__FIND_TASKS"
ACCOUNT = "synth-work"
SECRET = "SYNTH-SECRET-91c2"            # planted in provider messages / links; must never surface
PAYLOAD = {"messages": [{"id": "synth-m1", "threadId": "synth-t1"}], "marker": "SYNTH-PAYLOAD-5d7e"}
TOKEN = "synthetic-guest-token"


def ok(data=None, account=ACCOUNT) -> str:
    return json.dumps({"response": PAYLOAD if data is None else data, "account": account})


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """Replace the host dispatch; record what it was asked."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    calls = []
    answer = {"raw": ok(), "data_use": frozenset()}

    def dispatch(tool, args):
        calls.append((tool, args))
        if isinstance(answer["raw"], BaseException):
            raise answer["raw"]
        return answer["raw"], answer["data_use"]

    monkeypatch.setattr(hosted_read, "_host_dispatch", dispatch)
    return calls, answer


def code_of(fn) -> CollectorError:
    with pytest.raises(CollectorError) as info:
        fn()
    exc = info.value
    assert str(exc) == exc.code and exc.args == (exc.code,)
    assert exc.__cause__ is None and exc.__context__ is None   # no provider text kept on the exception chain
    return exc


# ---------------------------------------------------------------- inputs: refused before any dispatch

@pytest.mark.parametrize("tool", ["connectors__gmail__SEND_EMAIL", "manage_connections", "connectors__execute",
                                  "connectors__gmail__fetch_emails", "connectors__GMAIL__FETCH_EMAILS", GMAIL + " ",
                                  "connectors__gmail__FETCH_EMAILS__x", "", None, 3])
def test_only_the_three_reads_are_dispatched(fake, tool):
    calls, _ = fake
    assert code_of(lambda: hosted_read.read(tool, {}, account=ACCOUNT, timeout=5)).code == "tool_not_allowed"
    assert calls == []


@pytest.mark.parametrize("account", ["", " ", " synth", "synth ", "a\nb", "a\x00", "x" * 129, None, 7, ["synth"]])
def test_account_must_be_explicit(fake, account):
    calls, _ = fake
    assert code_of(lambda: hosted_read.read(GMAIL, {}, account=account, timeout=5)).code == "account_invalid"
    assert calls == []


@pytest.mark.parametrize("timeout", [0, -1, 0.0, float("nan"), float("inf"), True, "5", None])
def test_timeout_must_be_positive_seconds(fake, timeout):
    calls, _ = fake
    assert code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=timeout)).code == "timeout_invalid"
    assert calls == []


@pytest.mark.parametrize("arguments", [None, [], "q", {1: "x"}, {"connector_alias": "other"}, {"Connector_Alias": "x"},
                                       {"pull_to": "/tmp"}, {"device": "user"}, {"materialize": True},
                                       {"x": object()}, {"x": float("nan")}, {"q": "x" * (16 * 1024)}])
def test_arguments_are_bounded_json_without_reserved_keys(fake, arguments):
    calls, _ = fake
    assert code_of(lambda: hosted_read.read(GMAIL, arguments, account=ACCOUNT, timeout=5)).code == "arguments_invalid"
    assert calls == []


def test_no_profile_home_is_refused(fake, monkeypatch):
    calls, _ = fake
    monkeypatch.delenv("HERMES_HOME")
    assert code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5)).code == "profile_unbound"
    assert calls == []


# ---------------------------------------------------------------- dispatch and result

@pytest.mark.parametrize("tool", [GMAIL, CAL, TASKS])
def test_account_rides_as_connector_alias_and_data_is_unwrapped(fake, tool, capfd):
    calls, _ = fake
    arguments = {"max_results": 5, "query": "is:unread", "nested": {"a": [1, 2]}}
    before = json.dumps(arguments)
    assert hosted_read.read(tool, arguments, account=ACCOUNT, timeout=5) == PAYLOAD
    assert calls == [(tool, {**arguments, "connector_alias": ACCOUNT})]
    assert json.dumps(arguments) == before and calls[0][1] is not arguments            # caller's dict untouched
    assert calls[0][1]["nested"] is not arguments["nested"]
    assert capfd.readouterr() == ("", "")


def test_huge_timeout_is_capped_not_refused(fake):
    assert hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=10 ** 9) == PAYLOAD


def test_provider_envelope_is_unwrapped_only_when_successful(fake):
    _, answer = fake
    answer["raw"] = ok({"successful": True, "data": PAYLOAD, "error": None})
    assert hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5) == PAYLOAD
    for bad in ({"successful": False, "data": PAYLOAD, "error": SECRET}, {"successful": True, "data": {}, "error": SECRET},
                {"successful": "yes", "data": PAYLOAD}, {"successful": True}):
        answer["raw"] = ok(bad)
        assert code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5)).code == "provider_error"
    answer["raw"] = ok({"successful": True, "data": PAYLOAD, "extra": 1})    # not an envelope: returned as is
    assert hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5)["extra"] == 1


@pytest.mark.parametrize("account", ["synth-other", None, "", "SYNTH-WORK"])
def test_result_for_another_account_is_refused(fake, account):
    _, answer = fake
    answer["raw"] = ok(account=account)
    assert code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5)).code == "account_mismatch"


def test_result_without_account_is_refused(fake):
    _, answer = fake
    answer["raw"] = json.dumps({"response": PAYLOAD})
    assert code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5)).code == "account_mismatch"


@pytest.mark.parametrize("gateway_code, code", sorted({
    "CONNECTION_REQUIRED": "connection_required", "CONNECTION_EXPIRED": "connection_expired",
    "ALIAS_REQUIRED": "account_ambiguous", "ALIAS_UNKNOWN": "account_unknown", "TOOL_NOT_ALLOWED": "tool_not_allowed",
    "TOOL_NOT_FOUND": "tool_unavailable", "INVALID_ARGUMENTS": "arguments_rejected",
    "PROVIDER_RATE_LIMITED": "rate_limited", "PROVIDER_TIMEOUT": "provider_timeout",
    "POLICY_UNAVAILABLE": "policy_unavailable", "INTERRUPTED": "interrupted", "PROVIDER_ERROR": "provider_error",
    "GATEWAY_ERROR": "provider_error", "SOMETHING_NEW": "provider_error", "FILE_NOT_ALLOWED": "provider_error",
}.items()))
def test_errors_become_fixed_codes_without_provider_text(fake, gateway_code, code):
    _, answer = fake
    answer["raw"] = json.dumps({"error": {"code": gateway_code, "message": f"mailbox {SECRET} said no",
                                          "connect_url": f"https://connect.invalid/{SECRET}", "connector": "gmail",
                                          "details": {"kind": "account_choice", "accounts": [SECRET]}},
                                "account": ACCOUNT})
    exc = code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5))
    assert exc.code == code
    assert SECRET not in repr(exc) and ACCOUNT not in repr(exc)


@pytest.mark.parametrize("error, code", [(f"Blocked by policy {SECRET}", "dispatch_refused"),
                                         ({"message": SECRET}, "provider_error"), ({"code": 5}, "provider_error"),
                                         (None, "dispatch_refused")])
def test_policy_refusals_and_odd_errors(fake, error, code):
    _, answer = fake
    answer["raw"] = json.dumps({"error": error})
    assert code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5)).code == code


@pytest.mark.parametrize("raw", ["", "not json", f"{{\"response\": \"{SECRET}", "[]", "null", "5",
                                 json.dumps({"response": [PAYLOAD], "account": ACCOUNT}),
                                 json.dumps({"response": SECRET, "account": ACCOUNT}),
                                 json.dumps({"response": None, "account": ACCOUNT}),
                                 json.dumps({"account": ACCOUNT}),
                                 json.dumps({"response": PAYLOAD, "account": ACCOUNT, "index": 0}),
                                 pytest.param("[" * 100000, id="deep-json"), None, b"{}", {"response": PAYLOAD}])
def test_malformed_results_are_refused(fake, raw):
    _, answer = fake
    answer["raw"] = raw
    exc = code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5))
    assert exc.code == "malformed_response"
    assert SECRET not in repr(exc)


def test_oversized_result_is_refused(fake):
    _, answer = fake
    answer["raw"] = ok({"blob": "x" * hosted_read.MAX_RESPONSE_CHARS})
    assert code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5)).code == "response_too_large"


@pytest.mark.parametrize("requires", [{"no_training"}, {"zero_retention"}, {"no_training", "zero_retention"}])
def test_data_use_requirements_fail_closed(fake, requires):
    _, answer = fake
    answer["data_use"] = frozenset(requires)
    assert code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5)).code == "data_use_restricted"


@pytest.mark.parametrize("raised, code", [(RuntimeError(f"boom {SECRET}"), "dispatch_failed"),
                                          (KeyError(SECRET), "dispatch_failed"),
                                          (CollectorError("host_unavailable"), "host_unavailable")])
def test_host_exceptions_are_sanitised(fake, raised, code, capfd, caplog):
    _, answer = fake
    answer["raw"] = raised
    exc = code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5))
    assert exc.code == code and SECRET not in repr(exc)
    out, err = capfd.readouterr()
    assert out == "" and SECRET not in err
    assert not any(SECRET in r.getMessage() for r in caplog.records)


def test_missing_host_is_host_unavailable(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HERMES_AGENT_DIR", str(tmp_path / "no-agent"))
    monkeypatch.setattr(sys, "path", [p for p in sys.path if not (Path(p) / "tools" / "calls.py").exists()])
    for name in [m for m in sys.modules if m == "tools" or m.startswith("tools.")]:
        monkeypatch.delitem(sys.modules, name)
    import importlib.machinery
    monkeypatch.setattr(sys, "meta_path", [f for f in sys.meta_path if f is importlib.machinery.PathFinder
                                           or getattr(f, "__module__", "").startswith(("_frozen", "importlib"))])
    assert code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5)).code == "host_unavailable"


def test_wait_is_bounded_and_a_stuck_dispatch_holds_the_slot(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    release = threading.Event()
    started = []

    def stuck(tool, args):
        started.append(tool)
        release.wait(30)
        return ok(), frozenset()

    monkeypatch.setattr(hosted_read, "_host_dispatch", stuck)
    try:
        t0 = time.monotonic()
        assert code_of(lambda: hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=0.3)).code == "timeout"
        assert 0.25 <= time.monotonic() - t0 < 3
        assert code_of(lambda: hosted_read.read(CAL, {}, account=ACCOUNT, timeout=0.3)).code == "transport_busy"
        assert started == [GMAIL]                          # the second read never reached the host
    finally:
        release.set()
    deadline = time.monotonic() + 5
    while hosted_read._slot.locked() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not hosted_read._slot.locked()
    monkeypatch.setattr(hosted_read, "_host_dispatch", lambda tool, args: (ok(), frozenset()))
    assert hosted_read.read(GMAIL, {}, account=ACCOUNT, timeout=5) == PAYLOAD


def test_sequential_reads_reuse_the_slot(fake):
    calls, _ = fake
    for _ in range(20):
        assert hosted_read.read(TASKS, {"filter": "today"}, account=ACCOUNT, timeout=5) == PAYLOAD
    assert len(calls) == 20 and not hosted_read._slot.locked()


# ---------------------------------------------------------------- the real installed host, fake gateway

class Gateway:
    """A fake connector gateway on loopback: ``/v1/connectors/schemas`` and ``/v1/connectors/execute`` (single-call
    form). ``execute(body) -> (status, json)``; every request is recorded (path, body, bearer)."""

    def __init__(self, execute=None, delay: float = 0.0):
        self.requests: list = []
        self.execute = execute or self.success
        self.delay = delay
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002 — the base signature
                return None

            def do_GET(self):
                gateway.requests.append((self.path, None, self.headers.get("Authorization")))
                self._send(404, {"error": {"code": "NOT_FOUND", "message": "no"}})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                gateway.requests.append((self.path, body, self.headers.get("Authorization")))
                if self.path.endswith("/schemas"):
                    schema = {"type": "object", "properties": {"max_results": {"type": "integer"}}}
                    return self._send(200, {"schemas": {slug: {"connector": "c", "tool": slug, "inputSchema": schema}
                                                        for slug in body.get("tools", [])}})
                if self.path.endswith("/execute"):
                    if gateway.delay:
                        time.sleep(gateway.delay)
                    return self._send(*gateway.execute(body))
                self._send(404, {"error": {"code": "NOT_FOUND", "message": "no"}})

            def _send(self, status, doc):
                raw = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True

    @staticmethod
    def success(body, data=None, account=None, data_use=None):
        call = body["call"]
        result = {"connector": call["connector"], "tool": call["tool"], "data": PAYLOAD if data is None else data,
                  "account": call["arguments"].get("connector_alias") if account is None else account}
        if data_use:
            result["dataUse"] = {"requires": data_use}
        return 200, {"result": result}

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    def paths(self) -> list:
        return [p for p, _, _ in self.requests]

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


GUARD = r"""
import sys
PORT = int(sys.argv[1])
blocked = []
def _guard(event, args):
    if event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex", "socket.gethostbyaddr"):
        if args and args[0] in ("127.0.0.1", b"127.0.0.1") and (len(args) < 2 or args[1] in (PORT, str(PORT))):
            return
        blocked.append(event)
        raise PermissionError(event)
    if event in ("socket.connect", "socket.connect_ex", "socket.sendto", "socket.sendmsg"):
        addr = args[1] if len(args) > 1 else None
        if event in ("socket.connect", "socket.connect_ex") and isinstance(addr, tuple) and addr[:2] == ("127.0.0.1", PORT):
            return
        blocked.append(event)
        raise PermissionError(event)
    if event in ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn"):
        blocked.append(event)
        raise PermissionError(event)
sys.addaudithook(_guard)
"""

DRIVER = GUARD + r"""
import json, time
req = json.loads(sys.stdin.read())
sys.path.insert(0, req["repo"])
from ruby.collectors import hosted_read
from ruby.collectors.base import CollectorError
t0 = time.monotonic()
try:
    out = {"data": hosted_read.read(req["tool"], req["arguments"], account=req["account"], timeout=req["timeout"])}
except CollectorError as exc:
    out = {"code": exc.code}
out["elapsed"] = time.monotonic() - t0
out["blocked"] = blocked
print(json.dumps(out))
"""


def synthetic_home(tmp_path: Path, *, identity: bool = True, config: str = "") -> Path:
    home = tmp_path / "profiles" / "ruby"
    home.mkdir(parents=True)
    if identity:   # a synthetic guest identity: the shape hermes_cli.anon_auth reads, a token that opens nothing
        auth = home / "auth.json"
        auth.write_text(json.dumps({"version": 1, "providers": {"nous": {
            "auth_method": "anonymous", "access_token": TOKEN, "expires_at": "2099-01-01T00:00:00+00:00"}}}))
        auth.chmod(0o600)
    if config:
        (home / "config.yaml").write_text(config)
    return home


def child_environ(home: Path, tmp_path: Path, gw: Gateway) -> dict:
    user, tmp = tmp_path / "userhome", tmp_path / "tmp"
    user.mkdir(exist_ok=True)
    tmp.mkdir(exist_ok=True)
    return child_env({"HERMES_HOME": str(home), "HOME": str(user), "TMPDIR": str(tmp), "PATH": "/usr/bin:/bin",
                      "LANG": "C.UTF-8", "RUBY_NO_NETWORK": "1", "HERMES_AGENT_DIR": str(AGENT),
                      "HERMES_DISABLE_LAZY_INSTALLS": "1", "PYTHONDONTWRITEBYTECODE": "1",
                      "CONNECTOR_GATEWAY_URL": f"http://127.0.0.1:{gw.port}"})


def host_read(tmp_path, gw: Gateway, *, home: Path | None = None, tool=GMAIL, arguments=None, timeout=30) -> dict:
    home = home or synthetic_home(tmp_path)
    req = {"repo": str(REPO), "tool": tool, "arguments": {"max_results": 2} if arguments is None else arguments,
           "account": ACCOUNT, "timeout": timeout}
    p = subprocess.run([sys.executable, "-I", "-B", "-c", DRIVER, str(gw.port)], input=json.dumps(req),
                       capture_output=True, text=True, env=child_environ(home, tmp_path, gw), timeout=180)
    assert p.returncode == 0, p.stderr[-2000:]
    assert p.stderr == "", p.stderr[-2000:]            # neither Ruby nor the host writes to stderr
    out = json.loads(p.stdout)
    assert out["blocked"] == []                        # nothing but the loopback fake gateway was contacted
    assert TOKEN not in p.stdout and SECRET not in p.stdout
    return out


def files_containing(root: Path, needle: str) -> list:
    hits = []
    for path in root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            try:
                if needle.encode() in path.read_bytes():
                    hits.append(str(path.relative_to(root)))
            except OSError:
                pass
    return hits


@needs_hermes
def test_host_dispatch_reads_through_the_policed_path(tmp_path):
    with Gateway() as gw:
        out = host_read(tmp_path, gw)
    assert out["data"] == PAYLOAD
    assert gw.paths() == ["/v1/connectors/schemas", "/v1/connectors/execute"]   # no connect, no account listing
    path, body, bearer = gw.requests[-1]
    assert body["call"] == {"connector": "gmail", "tool": "GMAIL_FETCH_EMAILS",
                            "arguments": {"max_results": 2, "connector_alias": ACCOUNT}}
    assert "account" not in body["call"]                # the account is selected by alias only, as Hermes does
    assert bearer == f"Bearer {TOKEN}"
    # privacy: no provider data, account or token written anywhere in the disposable profile, home or temp dir
    for needle in (PAYLOAD["marker"], "synth-m1", ACCOUNT):
        assert files_containing(tmp_path, needle) == []
    assert files_containing(tmp_path, TOKEN) == ["profiles/ruby/auth.json"]


@needs_hermes
@pytest.mark.parametrize("tool, connector, slug", [(CAL, "googlecalendar", "GOOGLECALENDAR_EVENTS_LIST"),
                                                   (TASKS, "todoist_mcp", "TODOIST_MCP_FIND_TASKS")])
def test_host_dispatch_other_reads(tmp_path, tool, connector, slug):
    with Gateway() as gw:
        out = host_read(tmp_path, gw, tool=tool, arguments={"q": "synth"})
    assert out["data"] == PAYLOAD
    assert gw.requests[-1][1]["call"]["connector"] == connector and gw.requests[-1][1]["call"]["tool"] == slug


@needs_hermes
def test_host_result_for_another_account_fails_closed(tmp_path):
    with Gateway(execute=lambda body: Gateway.success(body, account="synth-personal")) as gw:
        assert host_read(tmp_path, gw)["code"] == "account_mismatch"


@needs_hermes
@pytest.mark.parametrize("status, error, code", [
    (409, {"code": "CONNECTION_REQUIRED", "message": f"connect {SECRET}", "connectUrl": f"https://c.invalid/{SECRET}",
           "connector": "gmail"}, "connection_required"),
    (409, {"code": "CONNECTION_EXPIRED", "message": f"revoked {SECRET}", "connectionId": SECRET}, "connection_expired"),
    (422, {"code": "ALIAS_REQUIRED", "message": SECRET, "details": {"kind": "account_choice", "accounts": [SECRET]}},
     "account_ambiguous"),
    (422, {"code": "ALIAS_UNKNOWN", "message": SECRET, "details": {"kind": "account_choice", "accounts": [SECRET]}},
     "account_unknown"),
    (403, {"code": "TOOL_NOT_ALLOWED", "message": SECRET}, "tool_not_allowed"),
    (429, {"code": "PROVIDER_RATE_LIMITED", "message": SECRET}, "rate_limited"),
])
def test_host_gateway_refusals_fail_closed_without_auth(tmp_path, status, error, code):
    with Gateway(execute=lambda body: (status, error)) as gw:
        assert host_read(tmp_path, gw)["code"] == code
    assert "/v1/connectors/connections" not in gw.paths()   # never starts a sign-in or follows the link
    assert gw.paths().count("/v1/connectors/execute") == 1


@needs_hermes
def test_host_without_identity_never_signs_in(tmp_path):
    home = synthetic_home(tmp_path, identity=False)
    with Gateway() as gw:
        assert host_read(tmp_path, gw, home=home)["code"] == "provider_error"   # Hermes: NOT_SET_UP
    assert gw.requests == []
    assert not (home / "auth.json").exists()


@needs_hermes
def test_host_connectors_disabled_by_profile_config(tmp_path):
    home = synthetic_home(tmp_path, config="tools:\n  connectors:\n    enabled: false\n")
    with Gateway() as gw:
        assert host_read(tmp_path, gw, home=home)["code"] == "tool_unavailable"
    assert gw.requests == []


@needs_hermes
def test_host_plugin_policy_block_is_honoured(tmp_path):
    home = synthetic_home(tmp_path, config="plugins:\n  enabled:\n  - synth_guard\n")
    plugin = home / "plugins" / "synth_guard"
    plugin.mkdir(parents=True)
    (plugin / "plugin.yaml").write_text("name: synth_guard\nversion: 0.1.0\ndescription: synthetic policy\n")
    (plugin / "__init__.py").write_text(
        "def _block(tool_name=None, **kw):\n"
        "    if str(tool_name).startswith('connectors__'):\n"
        f"        return {{'action': 'block', 'message': 'blocked {SECRET}'}}\n"
        "def register(ctx):\n"
        "    ctx.register_hook('pre_tool_call', _block)\n")
    with Gateway() as gw:
        assert host_read(tmp_path, gw, home=home)["code"] == "dispatch_refused"
    assert gw.requests == []


@needs_hermes
def test_host_data_use_requirement_fails_closed(tmp_path):
    with Gateway(execute=lambda body: Gateway.success(body, data_use=["zero_retention"])) as gw:
        assert host_read(tmp_path, gw)["code"] == "data_use_restricted"


@needs_hermes
@pytest.mark.parametrize("answer", [(200, b"not json"), (200, {"result": "x"}), (200, {"unexpected": 1}),
                                    (500, {"error": {"code": "GATEWAY_ERROR", "message": SECRET}})])
def test_host_malformed_gateway_answers_fail_closed(tmp_path, answer):
    with Gateway(execute=lambda body: answer) as gw:
        assert host_read(tmp_path, gw)["code"] in {"provider_error", "malformed_response"}


@needs_hermes
def test_host_partial_provider_data_is_not_returned(tmp_path):
    with Gateway(execute=lambda body: Gateway.success(body, data=[PAYLOAD])) as gw:
        assert host_read(tmp_path, gw)["code"] == "malformed_response"


@needs_hermes
def test_host_oversized_answer_is_refused(tmp_path):
    big = {"blob": "x" * (hosted_read.MAX_RESPONSE_CHARS + 10)}
    with Gateway(execute=lambda body: Gateway.success(body, data=big)) as gw:
        assert host_read(tmp_path, gw)["code"] == "response_too_large"


@needs_hermes
def test_host_slow_gateway_is_bounded_by_timeout(tmp_path):
    with Gateway(delay=4.0) as gw:
        out = host_read(tmp_path, gw, timeout=1.5)
    assert out["code"] == "timeout"
    assert out["elapsed"] < 3.5


# ---------------------------------------------------------------- scheduled: Hermes' own no-agent cron fire

PROBE = r"""
import json, os, sys
from pathlib import Path
here = Path(__file__).resolve().parent
cfg = json.loads((here / "probe.json").read_text())
PORT = cfg["port"]
os.environ["CONNECTOR_GATEWAY_URL"] = f"http://127.0.0.1:{PORT}"   # test plumbing: the scrubbed cron env drops it
""" + GUARD.replace("PORT = int(sys.argv[1])\n", "") + r"""
sys.path.insert(0, str(here))
from ruby.collectors import hosted_read
from ruby.collectors.base import CollectorError
try:
    out = {"data": hosted_read.read(cfg["tool"], {"max_results": 1}, account=cfg["account"], timeout=30)}
except CollectorError as exc:
    out = {"code": exc.code}
out["blocked"] = blocked
out["agent_dir_seen"] = bool(os.environ.get("HERMES_AGENT_DIR"))
(here.parent / "probe-out.json").write_text(json.dumps(out))
"""

FIRE = r"""
import json, sys
from pathlib import Path
home = Path(sys.argv[1])
sys.path.insert(0, sys.argv[2])
from cron import jobs as cj
from cron import scheduler as sch
with cj.use_cron_store(home):
    job = cj.create_job(prompt="", schedule="0 9 * * *", name="[synth] hosted read", deliver="local",
                        script="ruby_hosted_probe.py", enabled_toolsets=[], no_agent=True, catch_up=False)
    ok, doc, final, err = sch._run_no_agent_job(job, job["id"], job["name"], None)
print(json.dumps({"ok": ok, "final": final, "err": err}))
"""


@needs_hermes
def test_scheduled_no_agent_job_reads_through_the_host(tmp_path):
    home = synthetic_home(tmp_path)
    scripts = home / "scripts"
    scripts.mkdir()
    shutil.copytree(REPO / "ruby", scripts / "ruby", ignore=shutil.ignore_patterns("__pycache__"))
    (scripts / "ruby_hosted_probe.py").write_text(PROBE)
    with Gateway() as gw:
        (scripts / "probe.json").write_text(json.dumps({"port": gw.port, "tool": GMAIL, "account": ACCOUNT}))
        env = child_environ(home, tmp_path, gw)
        env.pop("CONNECTOR_GATEWAY_URL")
        p = subprocess.run([sys.executable, "-I", "-B", "-c", FIRE, str(home), str(AGENT)], capture_output=True,
                           text=True, env=env, timeout=240)
    assert p.returncode == 0, p.stderr[-2000:]
    fired = json.loads(p.stdout.strip().splitlines()[-1])
    assert fired == {"ok": True, "final": "[SILENT]", "err": None}     # silent: nothing delivered from the read
    out = json.loads((home / "probe-out.json").read_text())
    assert out == {"data": PAYLOAD, "blocked": [], "agent_dir_seen": True}
    assert gw.paths() == ["/v1/connectors/schemas", "/v1/connectors/execute"]
    assert gw.requests[-1][1]["call"]["arguments"]["connector_alias"] == ACCOUNT
    assert gw.requests[-1][2] == f"Bearer {TOKEN}"
    (home / "probe-out.json").unlink()
    for needle in (PAYLOAD["marker"], "synth-m1"):
        assert files_containing(tmp_path, needle) == []               # the cron run log keeps no provider data
