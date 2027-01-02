"""Where setting up links from chat stops: local operator only, never in the Controls child, never read by older Ruby.

The Controls child runs as the real entry, from a folder holding exactly the files Controls trusts. ``links`` has its own
suite; the command tests here use a stand-in for it and prove only what ``ruby_spaces.py links`` passes on."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import re
import stat
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

import ruby_spaces
from child_env import child_env
from ruby import win_io
from ruby.missions import permissions
from ruby.spaces import cli, policy, service
from ruby.spaces.contract import Context

CORE = Path(ruby_spaces.__file__).resolve().parent
CONTROLS = CORE.parent / "controls"
TRUSTED = sorted(json.loads((CONTROLS / "dashboard" / "spaces_trust.json").read_text(encoding="utf-8")))
ORIGIN = "https://reader.example.test"
OWNER = ["basic", "", "", "reader"]
CHAT_ONLY = {"ruby.spaces.links", "ruby.spaces.bot", "ruby.spaces.session"}
SET = ["links", "set", "--origin", ORIGIN, "--trust-private-origin", "--share-host-with-chat", "--verified-browser"]


@pytest.fixture
def home(tmp_path) -> Path:
    path = Path(os.path.realpath(tmp_path)) / "profiles" / "ruby"
    path.mkdir(parents=True)
    permissions.make_private_dir(path / "workspace")
    return path


@pytest.fixture
def enrolled(home) -> Path:
    for event, request in (("1", {"op": "enable"}), ("2", {"op": "owner", "identity": OWNER})):
        ctx = Context(home / "workspace", "operator", "local", "test", event, lambda: int(time.time()))
        assert service.handle(ctx, request)["ok"] is True
    return home


@pytest.fixture
def trusted(tmp_path) -> Path:
    """A folder with the files Controls copies for its child, and no other."""
    root = Path(os.path.realpath(tmp_path)) / "trusted"
    for name in TRUSTED:
        path = root.joinpath(*name.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(CORE.joinpath(*name.split("/")).read_bytes())
    return root


# --- the Controls child -----------------------------------------------------------------------------------------------

# Runs the unchanged entry and reports on stderr every Ruby module it looked for, found or not.
WATCH = """
import json, runpy, sys
asked = []
class Watch:
    def find_spec(self, name, path=None, target=None):
        asked.append(name)
sys.meta_path.insert(0, Watch())
entry = sys.argv.pop(1)
try:
    runpy.run_path(entry, run_name="__main__")
except SystemExit as done:
    code = done.code
print(json.dumps({"code": code, "asked": asked, "loaded": list(sys.modules)}), file=sys.stderr)
"""


def ask(root: Path, home: Path, actor: str, request: dict) -> tuple[dict, dict]:
    envelope = {"actor": actor, "caller": policy.owner_digest(OWNER), "session": "s-1", "event": "e-1",
                "request": request}
    env = child_env({"HERMES_HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}, home=home.parent.parent)
    done = subprocess.run([sys.executable, "-I", "-B", "-c", WATCH, str(root / "ruby_spaces.py")],
                          input=json.dumps(envelope), capture_output=True, text=True, encoding="utf-8", env=env,
                          cwd=home, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout), json.loads(done.stderr)


def test_the_trusted_files_leave_out_the_chat_side():
    assert "ruby/spaces/cli.py" in TRUSTED
    assert not {name.replace(".", "/") + ".py" for name in CHAT_ONLY} & set(TRUSTED)


@pytest.mark.parametrize("beside", [False, True], ids=["trusted-files-only", "chat-files-beside"])
def test_the_child_answers_without_the_chat_side(trusted, enrolled, beside):
    if beside:      # a child that tried to load one would stop here
        for name in CHAT_ONLY:
            path = trusted.joinpath(*name.split(".")).with_suffix(".py")
            path.write_text("raise SystemExit('loaded')\n", encoding="utf-8")
    for actor in ("desktop", "web"):
        for request, expected in (({"op": "status"}, {"enabled": True}), ({"op": "list"}, {"spaces": []}),
                                  ({"op": "assistant", "intent": {"action": "list"}}, {})):
            reply, seen = ask(trusted, enrolled, actor, request)
            assert reply["ok"] is True and expected.items() <= reply.items(), reply
            assert seen["code"] == 0 and {"ruby.spaces.cli", "ruby.spaces.service"} <= set(seen["loaded"])
            assert not CHAT_ONLY & {*seen["asked"], *seen["loaded"]}


def test_the_child_has_no_links_request(trusted, enrolled):
    for request in ({"op": "links"}, {"op": "links", "argv": ["status"]}, {"op": "links status"}):
        reply, seen = ask(trusted, enrolled, "web", request)
        assert reply == {"ok": False, "code": "op_not_allowed"}
        assert not {*CHAT_ONLY, "ruby.spaces.service"} & {*seen["asked"], *seen["loaded"]}
    assert not (enrolled / "workspace" / "controls" / "spaces_chat.json").exists()


def test_controls_made_for_an_older_command_file_close_spaces_without_running_it(trusted, enrolled):
    """Ruby Controls 0.15 trusts the ``cli.py`` of Ruby 0.25.5, so it must be updated together with this Ruby."""
    spec = importlib.util.spec_from_file_location("rc_plugin_loader", CONTROLS / "scripts" / "rc_plugin_loader.py")
    loader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loader)
    api = loader.load_plugin_api(CONTROLS / "dashboard" / "plugin_api.py")
    manifest = enrolled / "workspace" / "manifest.json"
    manifest.write_text(json.dumps({"repo": str(trusted), "profile": "ruby"}), encoding="utf-8")
    manifest.chmod(0o600)
    who = ("web", policy.owner_digest(OWNER), "s-1")
    api.SPACES_TRUST = {name: hashlib.sha256(trusted.joinpath(*name.split("/")).read_bytes()).hexdigest()
                        for name in TRUSTED}
    assert api._spaces_call(enrolled, who, {"op": "list"}) == {"ok": True, "spaces": []}
    api.SPACES_TRUST["ruby/spaces/cli.py"] = "dbc2c0cdc19f0cfe96b88e10f22e3b7b694de50d875c2339a40982392d783dfe"
    api.subprocess = None       # nothing is started for a mismatch
    for request in ({"op": "status"}, {"op": "list"}):
        assert api._spaces_call(enrolled, who, request) == {"ok": False, "code": "contract_mismatch"}


# --- the command ------------------------------------------------------------------------------------------------------

@pytest.fixture
def links(monkeypatch):
    """A stand-in for ``links``, with no store, no profile and no standard input to fall back on."""
    box = types.SimpleNamespace(calls=[], result=0)

    def main(argv):
        box.calls.append(argv)
        if isinstance(box.result, Exception):
            raise box.result
        return box.result

    module = types.ModuleType("ruby.spaces.links")
    module.main = main
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setitem(sys.modules, "ruby.spaces.service", None)
    monkeypatch.delenv("HERMES_HOME", raising=False)
    monkeypatch.setattr(sys, "stdin", None)
    return box


@pytest.mark.parametrize("argv", [["links"], ["links", "status"], ["links", "remove"], SET, [*SET, "--replace"],
                                  ["links", "--help"]])
@pytest.mark.parametrize("code", [0, 1, 2])
def test_links_gets_its_own_arguments_and_decides_the_exit_code(links, capsysbinary, argv, code):
    links.result = code
    assert cli.main(list(argv)) == code and links.calls == [argv[1:]]
    assert capsysbinary.readouterr() == (b"", b"")


@pytest.mark.parametrize("missing", [False, True])
def test_a_failure_prints_one_fixed_code(links, monkeypatch, capsysbinary, missing):
    links.result = OSError(f"CANARY {ORIGIN} /private/path")
    if missing:
        monkeypatch.setitem(sys.modules, "ruby.spaces.links", None)
    assert cli.main(list(SET)) == 1
    out, err = capsysbinary.readouterr()
    assert json.loads(out) == {"ok": False, "code": "links_unavailable"} and err == b""


@pytest.mark.parametrize("argv", [["link", "status"], ["--origin", ORIGIN], ["status", "links"],
                                  ["Links", "set", ORIGIN], ["status", "--origin", ORIGIN]])
def test_only_the_exact_command_reaches_links_and_a_mistake_is_not_repeated(links, capsysbinary, argv):
    assert cli.main(argv) == 2 and links.calls == []
    out, err = capsysbinary.readouterr()
    assert json.loads(out) == {"ok": False, "code": "usage"} and err == b""


def test_other_commands_do_not_load_links(monkeypatch, home, capsysbinary):
    monkeypatch.setitem(sys.modules, "ruby.spaces.links", None)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b""), encoding="utf-8"))
    for argv in (["enable"], ["status"], ["list"], ["--help"]):
        assert cli.main(argv) == 0, argv
    shown = capsysbinary.readouterr().out.decode("ascii")
    assert "links status | remove" in shown and all(part in shown for part in SET if part.startswith("--"))


# --- an older Ruby ----------------------------------------------------------------------------------------------------

# The link setup reader of Ruby 0.25.5, unchanged: after going back to that version it is the one that reads the file.
MAX_CONFIG = 1024      # bytes
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_BASE = re.compile(rf"https://(?=[a-z0-9.-]{{1,253}}:){_LABEL}(?:\.{_LABEL})*:9443")


def _own(path: Path, kind) -> None:
    """``path`` is a real file or folder (``kind``) of this account that nobody else may write."""
    st = path.lstat()
    if (not kind(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400      # a Windows junction
            or not win_io.IS_WINDOWS and (st.st_uid != os.geteuid() or st.st_mode & 0o022)):
        raise ValueError("unsafe")


def base_url(data: Path) -> str:
    """The configured address, or "" when there is none or anything about the file is not exactly as documented."""
    path = data / "controls" / "spaces_chat.json"
    try:
        _own(path.parent, stat.S_ISDIR)
        _own(path, stat.S_ISREG)
        fd = win_io.open_file(path, os.O_RDONLY)
        with open(fd, "rb") as file:
            raw = file.read(MAX_CONFIG + 1)
        if len(raw) > MAX_CONFIG:
            return ""
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=tuple)      # keeps a repeated key visible
    except (OSError, ValueError, RecursionError):
        return ""
    if type(doc) is not tuple or len(doc) != 1 or doc[0][0] != "base_url" or type(doc[0][1]) is not str:
        return ""
    return doc[0][1] if _BASE.fullmatch(doc[0][1]) else ""


@pytest.mark.parametrize("doc, found", [
    ({"base_url": "https://ruby.example:9443"}, "https://ruby.example:9443"),
    ({"dashboard_origin": ORIGIN}, ""), ({"dashboard_origin": f"{ORIGIN}:8443"}, ""),
    ({"dashboard_origin": f"{ORIGIN}:9443"}, ""), ({"base_url": ORIGIN}, ""),
    ({"base_url": "https://ruby.example:9443", "dashboard_origin": ORIGIN}, "")])
def test_an_older_ruby_makes_no_link_from_a_dashboard_setup(home, doc, found):
    path = home / "workspace" / "controls" / "spaces_chat.json"
    permissions.make_private_dir(path.parent)
    path.write_text(json.dumps(doc), encoding="utf-8")
    path.chmod(0o600)
    assert base_url(home / "workspace") == found
