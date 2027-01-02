"""``links`` (``ruby.spaces.links``): the operator's address for links from chat, on the real Spaces store and files.
Every address is invented and nothing connects to one."""
from __future__ import annotations

import inspect
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from child_env import child_env, link_dir, privacy_gaps
from ruby import win_io
from ruby.missions import permissions
from ruby.spaces import links, service
from ruby.spaces.contract import Context

CORE = Path(__file__).resolve().parents[1]
NAME = "reader.example.test"
ORIGIN, OTHER, LEGACY = f"https://{NAME}", "https://other.example.test:8443", "https://ruby.example:9443"
PAGE = "/api/plugins/ruby-controls/spaces/mobile"
SWORN = ("--trust-private-origin", "--share-host-with-chat", "--verified-browser")
NONE = ("", "")
posix = pytest.mark.skipif(os.name != "posix", reason="POSIX modes, links and pipes")
mac = pytest.mark.skipif(sys.platform != "darwin", reason="macOS access lists")
windows = pytest.mark.skipif(os.name != "nt", reason="Windows access lists")


class World:
    def __init__(self, home, capsys):
        self.home, self.data, self.capsys = home, home / "workspace", capsys
        self.folder = self.data / "controls"
        self.path = self.folder / "spaces_chat.json"
        self.n = 0

    def op(self, op, **fields):
        self.n += 1
        ctx = Context(self.data, "operator", "local-operator", "local-cli", f"event-{self.n}", lambda: 1_800_000_000)
        out = service.handle(ctx, {"op": op, **fields})
        assert out["ok"] is True, out

    def enroll(self):
        self.op("enable")
        self.op("owner", identity=["basic", "", "", "user-a"])

    def run(self, *argv):
        """``(exit code, mode or refusal code)``. No answer has more in it than that."""
        code = links.main(list(argv))
        out, err = self.capsys.readouterr()
        doc = json.loads(out)
        assert err == "" and out.isascii() and "example" not in out and str(self.home) not in out
        assert set(doc) == ({"ok", "mode"} if code == 0 else {"ok", "code"}) and doc["ok"] is (code == 0)
        return code, doc["mode" if code == 0 else "code"]

    def set(self, origin=ORIGIN, *more):
        return self.run("set", "--origin", origin, *SWORN, *more)

    def write(self, text, *, mode=0o600, folder=0o700):
        if not self.folder.exists():
            permissions.make_private_dir(self.folder)
        self.path.write_bytes(text if isinstance(text, bytes) else text.encode())
        self.path.chmod(mode)
        self.folder.chmod(folder)

    def files(self):
        return sorted(p.name for p in self.folder.iterdir()) if self.folder.exists() else None


@pytest.fixture
def w(tmp_path, monkeypatch, capsys):
    home = Path(os.path.realpath(tmp_path)) / "profiles" / "ruby"
    (home / "workspace").mkdir(parents=True, mode=0o700)
    monkeypatch.setenv("HERMES_HOME", str(home))
    return World(home, capsys)


@pytest.fixture
def ready(w):
    w.enroll()
    return w


def legacy(origin=LEGACY):
    return json.dumps({"base_url": origin})


def dashboard(origin=ORIGIN):
    return json.dumps({"dashboard_origin": origin})


# ---------- the whole way ----------

def test_set_status_replace_and_remove(ready):
    w, store = ready, ready.data / "spaces" / "state.sqlite3"
    before = store.read_bytes()
    assert w.run("status") == (0, "off") and links.destination(w.data) == NONE and w.files() is None
    assert w.set() == (0, "dashboard") == w.run("status")
    assert links.destination(w.data) == (ORIGIN, PAGE)
    assert json.loads(w.path.read_bytes()) == {"dashboard_origin": ORIGIN}
    assert privacy_gaps(w.folder, 0o700) == privacy_gaps(w.path, 0o600) == []
    assert w.set(OTHER) == (1, "already_set") and links.destination(w.data) == (ORIGIN, PAGE)
    assert w.set(OTHER, "--replace") == (0, "dashboard") and links.destination(w.data) == (OTHER, PAGE)
    assert w.files() == ["spaces_chat.json"]
    assert w.run("remove") == (0, "off") == w.run("remove") == w.run("status")
    assert w.files() == [] and links.destination(w.data) == NONE
    assert store.read_bytes() == before


def test_a_real_process_prints_neither_the_address_nor_a_traceback(ready):
    def run(*argv):
        env = child_env({"HERMES_HOME": str(ready.home), "HOME": str(ready.home.parent), "PATH": os.defpath})
        code = "import sys; from ruby.spaces import links; sys.exit(links.main(sys.argv[1:]))"
        got = subprocess.run([sys.executable, "-B", "-c", code, *argv], cwd=CORE, env=env, capture_output=True,
                             text=True, timeout=60)
        assert got.stderr == "" and "example" not in got.stdout
        return got.returncode, json.loads(got.stdout)
    assert run("set", "--origin", ORIGIN, *SWORN) == (0, {"ok": True, "mode": "dashboard"})
    assert run("status") == (0, {"ok": True, "mode": "dashboard"})
    assert run("set", "--origin", ORIGIN + "/secret", *SWORN) == (1, {"ok": False, "code": "invalid_origin"})
    assert run("set", "--origin", ORIGIN, *SWORN, ORIGIN) == (2, {"ok": False, "code": "usage"})
    assert run("remove") == (0, {"ok": True, "mode": "off"})


def test_of_several_first_runs_at_once_only_one_saves(ready):
    code = ("import sys; from ruby.spaces import links; sys.stdin.read(1); "
            "sys.exit(links.main(['set', '--origin', *sys.argv[1:]]))")
    env = child_env({"HERMES_HOME": str(ready.home), "HOME": str(ready.home.parent), "PATH": os.defpath})
    origins = [f"https://r{n}.example.test" for n in range(5)]
    runs = [subprocess.Popen([sys.executable, "-B", "-c", code, origin, *SWORN], cwd=CORE, env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            for origin in origins]
    for run in runs:
        run.stdin.write(b"x")
        run.stdin.flush()
    answers = [json.loads(run.communicate(timeout=60)[0]) for run in runs]
    won = [origin for origin, answer in zip(origins, answers) if answer["ok"]]
    assert len(won) == 1 and links.destination(ready.data) == (won[0], PAGE)
    assert [a["code"] for a in answers if not a["ok"]] == ["already_set"] * 4
    assert ready.files() == ["spaces_chat.json"]


# ---------- consent and the owner ----------

@pytest.mark.parametrize("missing", SWORN)
def test_each_statement_is_needed_on_its_own(ready, missing):
    given = [word for word in SWORN if word != missing]
    code = missing[2:].replace("-", "_") + "_required"
    assert ready.run("set", "--origin", ORIGIN, *given) == (1, code)
    assert ready.run("set", "--origin", ORIGIN, *given, "--replace") == (1, code) and ready.files() is None


@pytest.mark.parametrize("argv", [
    [], ["set"], ["set", *SWORN], ["set", *SWORN, "--origin"], ["set", "--origin", "", *SWORN], ["Status"],
    ["status", "--origin", ORIGIN], ["remove", ORIGIN], ["remove", "--force"], ["links", "status"], [ORIGIN],
    ["set", "--origin", ORIGIN, "--origin", OTHER, *SWORN], ["set", "--origin", ORIGIN, *SWORN, SWORN[0]],
    ["set", "--origin", ORIGIN, *SWORN, "--yes"], ["set", "--origin", ORIGIN, "--trust", *SWORN[1:]],
    ["set", f"--origin={ORIGIN}", *SWORN], ["set", ORIGIN, *SWORN]])
def test_anything_else_is_a_usage_error_and_changes_nothing(ready, argv):
    assert ready.run(*argv) == (2, "usage") and ready.files() is None


def test_set_needs_spaces_on_an_owner_and_no_hold(w):
    assert w.set() == (1, "disabled") and list(w.data.iterdir()) == []      # Spaces was never enabled
    w.op("enable")
    assert w.set() == (1, "not_enrolled")
    w.op("owner", identity=["basic", "", "", "user-a"])
    (w.data / "HOLD").write_text("x")
    assert w.set() == (1, "held")
    (w.data / "HOLD").unlink()
    w.op("owner", identity=None)
    assert w.set() == (1, "not_enrolled")
    w.op("disable")
    assert w.set() == (1, "disabled") and w.files() is None


def test_set_refuses_a_store_copied_from_another_profile(ready, monkeypatch):
    other = ready.home.parent.parent / "copy" / "profiles" / "ruby"
    (other / "workspace" / "spaces").mkdir(parents=True, mode=0o700)
    copy = other / "workspace" / "spaces" / "state.sqlite3"
    copy.write_bytes((ready.data / "spaces" / "state.sqlite3").read_bytes())
    for path, mode in ((copy, 0o600), (copy.parent, 0o700), (other / "workspace", 0o700)):
        path.chmod(mode)
    monkeypatch.setenv("HERMES_HOME", str(other))
    assert ready.set() == (1, "wrong_profile") and not (other / "workspace" / "controls").exists()


def test_only_the_ruby_profile_named_by_hermes_home_is_used(w, monkeypatch):
    for home, code in ((w.home.parent / "other", "wrong_profile"), ("", "wrong_profile"),
                       (w.home.parent / "x" / "profiles" / "ruby", "no_workspace")):
        monkeypatch.setenv("HERMES_HOME", str(home))
        assert [w.run("status"), w.run("remove"), w.set()] == [(1, code)] * 3


def test_remove_works_without_a_usable_store(ready):
    w = ready
    for spoil in (lambda: w.op("disable"), lambda: (w.data / "HOLD").write_text("x"),
                  lambda: (w.data / "spaces" / "state.sqlite3").write_bytes(b"damaged")):
        w.write(dashboard())
        spoil()
        assert w.run("status") == (0, "dashboard") and w.run("remove") == (0, "off") and w.files() == []


# ---------- the address ----------

GOOD = [ORIGIN, "https://a.b", "https://r-1.example.test:1", f"{ORIGIN}:8443", f"{ORIGIN}:65535", "https://1.example",
        "https://0x7f.example", "https://a--b.example.test", "https://" + "a" * 63 + ".test", "https://x.1a",
        "https://x.0xg", "https://" + ".".join(["a" * 63] * 3 + ["b" * 61])]
BAD = [
    # a browser reads these as IP addresses
    "https://192.168.1.10", "https://127.1", "https://0x7f.0.0.1", "https://2130706433", "https://0x7f000001",
    "https://0177.0.0.1", "https://1.2.3.0x", "https://example.0x1f", "https://example.08", "https://[::1]",
    "https://10.0.0.1:8443",
    # names
    "https://reader", "https://localhost", "https://xn--bcher-kva.example", "https://reader.xn--p1ai",
    "https://b\u00fccher.example", "https://Reader.example.test", "HTTPS://reader.example.test", ORIGIN + ".",
    "https://.example.test", "https://reader..test", "https://-a.example", "https://a-.example", "https://a_b.example",
    "https://" + "a" * 64 + ".test", "https://" + ".".join(["a" * 63] * 3 + ["b" * 62]), "https://reader\u3002test",
    # ports
    f"{ORIGIN}:", f"{ORIGIN}:443", f"{ORIGIN}:9443", f"{ORIGIN}:0", f"{ORIGIN}:08443", f"{ORIGIN}:65536",
    f"{ORIGIN}:+80", f"{ORIGIN}:8443:1", f"{ORIGIN}:\u0661",
    # anything around the origin
    "http://reader.example.test", "//reader.example.test", NAME, f"{ORIGIN}/", f"{ORIGIN}{PAGE}", f"{ORIGIN}?profile=x",
    f"{ORIGIN}#x", f"{ORIGIN}\\x", "https://me@reader.example.test", "https://me:pw@reader.example.test",
    "https://reader%2eexample.test", f"{ORIGIN}\n", f" {ORIGIN}", f"{ORIGIN} ", f"{ORIGIN}\0",
    "https:/reader.example.test", "https://", "javascript:alert(1)", "\udcff"]


@pytest.mark.parametrize("origin", GOOD)
def test_an_accepted_address_is_used_letter_for_letter(ready, origin):
    assert ready.set(origin) == (0, "dashboard")
    assert "".join(links.destination(ready.data)) == origin + PAGE


@pytest.mark.parametrize("origin", BAD)
def test_any_other_address_is_refused_by_set_and_by_the_reader(ready, origin):
    assert ready.set(origin) == (1, "invalid_origin") and ready.files() is None
    ready.write(dashboard(origin))
    assert ready.run("status") == (1, "invalid_config") and links.destination(ready.data) == NONE


def test_the_earlier_format_keeps_its_own_port_and_page(w):
    for origin in (LEGACY, "https://ruby:9443"):
        w.write(legacy(origin))
        assert w.run("status") == (0, "legacy") and links.destination(w.data) == (origin, "/mobile")
    for origin in (ORIGIN, f"{ORIGIN}:443", f"{ORIGIN}:8443", f"{LEGACY}/", f"{LEGACY}\n", "https://Ruby.example:9443",
                   "http://ruby.example:9443", "https://" + "a." * 130 + "b:9443"):
        w.write(legacy(origin))
        assert w.run("status") == (1, "invalid_config") and links.destination(w.data) == NONE


@pytest.mark.parametrize("text", [
    "", "{", "{}", "[]", "null", '"x"', json.dumps([["dashboard_origin", ORIGIN]]), b"\xff",
    b"\xef\xbb\xbf" + dashboard().encode(),
    json.dumps({"dashboard_origin": ORIGIN, "base_url": LEGACY}), json.dumps({"dashboard_origin": ORIGIN, "note": 1}),
    f'{{"dashboard_origin": "{ORIGIN}", "dashboard_origin": "{ORIGIN}"}}', json.dumps({"Dashboard_origin": ORIGIN}),
    json.dumps({"dashboard_origin": [ORIGIN]}), json.dumps({"dashboard_origin": None}),
    json.dumps({"dashboard_origin": {"dashboard_origin": ORIGIN}}), "[" * 1000, dashboard() + dashboard()])
def test_any_other_document_gives_no_link_until_it_is_replaced(ready, text):
    ready.write(text)
    assert ready.run("status") == (1, "invalid_config") and links.destination(ready.data) == NONE
    assert ready.set() == (1, "already_set")
    assert ready.set(ORIGIN, "--replace") == (0, "dashboard") and links.destination(ready.data) == (ORIGIN, PAGE)


def test_an_oversized_document_is_refused_and_can_be_removed(w):
    w.write(dashboard() + " " * 1024)
    assert w.run("status") == (1, "file_too_large") and links.destination(w.data) == NONE
    assert w.run("remove") == (0, "off") and w.files() == []


# ---------- who else may reach the file ----------

@posix
@pytest.mark.parametrize("text", [dashboard(), legacy()])
@pytest.mark.parametrize("folder, mode, code", [
    (0o700, 0o640, "file_unsafe_permissions"), (0o700, 0o604, "file_unsafe_permissions"),
    (0o755, 0o600, "folder_unsafe_permissions"), (0o755, 0o644, "folder_unsafe_permissions"),
    (0o700, 0o620, "file_unsafe_permissions"), (0o770, 0o600, "folder_unsafe_permissions")])
def test_both_formats_must_be_private_and_nothing_is_repaired(w, text, folder, mode, code):
    w.write(text, mode=mode, folder=folder)
    old = "base_url" in text and not (folder | mode) & 0o022             # what older versions still read
    assert w.run("status") == (1, "legacy_not_private" if old else code) and links.destination(w.data) == NONE
    assert (w.path.stat().st_mode & 0o777, w.folder.stat().st_mode & 0o777) == (mode, folder)
    w.path.chmod(0o600)
    w.folder.chmod(0o700)
    assert w.run("status") == (0, "legacy" if "base_url" in text else "dashboard")


@posix
def test_a_readable_earlier_file_can_be_removed_or_replaced_as_it_is(ready):
    w = ready
    w.write(legacy(), mode=0o644, folder=0o755)
    assert w.set(ORIGIN, "--replace") == (1, "folder_unsafe_permissions")
    assert w.run("remove") == (0, "off") and w.files() == []
    w.write(legacy(), mode=0o644)
    assert w.set() == (1, "already_set") and w.path.stat().st_mode & 0o777 == 0o644
    assert w.set(ORIGIN, "--replace") == (0, "dashboard") and privacy_gaps(w.path, 0o600) == []


@posix
def test_a_link_a_second_name_or_a_pipe_is_refused_and_left_alone(ready):
    w, target = ready, ready.data / "elsewhere.json"
    target.write_text(legacy())
    target.chmod(0o600)
    w.folder.mkdir(mode=0o700)
    for make, code in ((lambda: w.path.symlink_to(target), "file_unsafe_link"),
                       (lambda: w.path.symlink_to(w.data / "missing"), "file_unsafe_link"),
                       (lambda: os.link(target, w.path), "file_unsafe_links"),
                       (lambda: os.mkfifo(w.path, 0o600), "file_unsafe_type")):
        make()
        before = os.lstat(w.path)
        assert [w.run("status"), w.run("remove"), w.set(ORIGIN, "--replace")] == [(1, code)] * 3
        assert links.destination(w.data) == NONE and os.path.samestat(before, os.lstat(w.path))
        assert target.read_text() == legacy()
        w.path.unlink()
    w.path.mkdir()
    assert [w.run("status"), w.run("remove"), w.set(ORIGIN, "--replace")] == [(1, "file_unsafe_type")] * 3


def test_a_linked_folder_is_refused_and_left_alone(ready):
    w, real = ready, ready.data / "elsewhere"
    permissions.make_private_dir(real)
    (real / "spaces_chat.json").write_text(dashboard())
    link_dir(w.folder, real)
    assert [w.run("status"), w.run("remove"), w.set(ORIGIN, "--replace")] == [(1, "folder_unsafe_link")] * 3
    assert links.destination(w.data) == NONE and (real / "spaces_chat.json").read_text() == dashboard()


@posix
def test_a_linked_or_shared_workspace_gives_no_link(w, tmp_path):
    w.write(dashboard())
    link = Path(os.path.realpath(tmp_path)) / "link"
    link.symlink_to(w.data)
    assert links.destination(link) == NONE and links.destination(w.data) == (ORIGIN, PAGE)
    link.unlink()
    link.symlink_to(w.home)
    assert links.destination(link / "workspace") == NONE
    w.data.chmod(0o777)
    assert links.destination(w.data) == NONE and w.run("status") == (1, "workspace_unsafe_permissions")
    assert w.run("remove") == (1, "workspace_unsafe_permissions") and w.files() == ["spaces_chat.json"]


@posix
def test_another_accounts_file_is_refused(w, monkeypatch):
    w.write(dashboard())
    monkeypatch.setattr(permissions.os, "getuid", lambda uid=os.getuid(): uid + 1)
    assert w.run("status")[1].endswith("_unsafe_owner") and links.destination(w.data) == NONE
    assert w.run("remove")[0] == 1 and w.path.exists()


@mac
@pytest.mark.parametrize("where", ["folder", "file"])
def test_a_mac_access_list_entry_is_seen_behind_private_modes(ready, where):
    w, path = ready, ready.folder if where == "folder" else ready.path
    w.write(legacy())
    subprocess.run(["/bin/chmod", "+a", "everyone allow read", str(path)], check=True)
    assert w.run("status") == (1, "legacy_not_private") and links.destination(w.data) == NONE
    w.path.write_text(dashboard())
    assert w.run("status") == (1, f"{where}_unsafe_acl") and links.destination(w.data) == NONE
    if where == "folder":
        assert w.set(ORIGIN, "--replace") == (1, "folder_unsafe_acl")
    subprocess.run(["/bin/chmod", "-N", str(path)], check=True)
    assert w.run("status") == (0, "dashboard")


@windows
@pytest.mark.parametrize("where", ["folder", "file"])
def test_a_windows_access_list_entry_for_others_is_seen(ready, where):
    w = ready
    permissions.make_private_dir(w.folder)
    path = w.folder if where == "folder" else w.path
    tool = os.path.join(os.environ["SYSTEMROOT"], "System32", "icacls.exe")

    def change(*args):
        subprocess.run([tool, str(path), *args], check=True, capture_output=True, timeout=30)
    w.path.write_text(legacy())
    change("/grant", "*S-1-1-0:(R)")
    assert w.run("status") == (1, "legacy_not_private") and links.destination(w.data) == NONE
    w.path.write_text(dashboard())
    assert w.run("status") == (1, f"{where}_unsafe_acl") and links.destination(w.data) == NONE
    change("/remove:g", "*S-1-1-0")
    assert w.run("status") == (0, "dashboard")


# ---------- interrupted runs ----------

@pytest.mark.parametrize("step", ["replace", "fsync"])
def test_a_failed_save_keeps_the_old_address_and_no_leftover(ready, monkeypatch, step):
    def fail(*_args):
        raise OSError(f"CANARY {ORIGIN}")
    assert ready.set() == (0, "dashboard")
    with monkeypatch.context() as m:
        m.setattr(win_io if step == "replace" else links.os, step, fail)
        assert ready.set(OTHER, "--replace") == (1, "storage_error")
    assert links.destination(ready.data) == (ORIGIN, PAGE) and ready.files() == ["spaces_chat.json"]


def test_the_leftover_of_a_killed_run_is_never_read_and_goes_away(ready):
    w, part = ready, ready.folder / "spaces_chat.json.part"
    for command in (lambda: w.set(), lambda: w.run("remove")):
        permissions.make_private_dir(w.folder)
        part.write_text(dashboard(OTHER))
        part.chmod(0o600)
        assert links.destination(w.data)[0] != OTHER
        assert command()[0] == 0 and not part.exists()


@posix
def test_a_link_in_place_of_the_leftover_is_not_written_through(ready):
    w, target = ready, ready.data / "elsewhere.json"
    w.write(dashboard())
    target.write_text("keep")
    (w.folder / "spaces_chat.json.part").symlink_to(target)
    assert w.set(OTHER, "--replace") == (1, "file_unsafe_link") == w.run("remove")
    assert target.read_text() == "keep" and links.destination(w.data) == (ORIGIN, PAGE)


def test_an_unexpected_error_is_not_shown(ready, monkeypatch):
    def fail(*_args, **_kwargs):
        raise RuntimeError(f"CANARY {ORIGIN}")
    ready.write(dashboard())
    monkeypatch.setattr(permissions, "check_dir", fail)
    assert ready.run("status") == (1, "storage_error") and links.destination(ready.data) == NONE


# ---------- what chat can reach ----------

def test_the_reader_opens_no_store_and_no_connection(w, monkeypatch):
    w.write(dashboard())
    before = sorted(w.data.rglob("*"))
    for name in ("storage", "service", "policy", "cli"):
        monkeypatch.setitem(sys.modules, f"ruby.spaces.{name}", None)
    monkeypatch.setattr(socket, "socket", None)
    assert list(inspect.signature(links.destination).parameters) == ["data"]
    assert links.destination(w.data) == (ORIGIN, PAGE) and sorted(w.data.rglob("*")) == before


def test_importing_the_module_loads_neither_the_store_nor_the_commands(w):
    code = ("import sys; from ruby.spaces import links; "
            "print([n for n in ('cli', 'policy', 'service', 'storage', 'bot') if 'ruby.spaces.' + n in sys.modules])")
    env = child_env({"HOME": str(w.home), "PATH": os.defpath})
    got = subprocess.run([sys.executable, "-B", "-c", code], cwd=CORE, env=env, capture_output=True, text=True,
                         timeout=60)
    assert (got.stdout.strip(), got.stderr) == ("[]", "")


def test_the_help_names_every_option_and_the_supported_setup(capsys):
    assert links.main(["--help"]) == 0
    out, err = capsys.readouterr()
    assert out.isascii() and err == "" and max(map(len, out.splitlines())) <= 120
    for part in ("links set", "links status", "links remove", "--origin", "--replace", *SWORN, "dashboard.public_url",
                 "X-Forwarded-Proto: https", "Hermes 1.1.2", "legacy_not_private", "chmod 600"):
        assert part in out, part
