"""Every rename in the runtime code goes through a bounded Windows retry, or has a recorded reason not to.

Windows refuses to rename a file, or to replace one, while another process holds it open without delete sharing (a
reader, an indexer, an antivirus scan). ``ruby.win_io.replace`` and ``ruby.hands.authority.replace`` (Hands runs
without Ruby's sources) wait that out for under a second. The first part lists the direct rename calls that remain.
The second drives every converted writer through a simulated sharing violation on any platform; that checks the
writers' own code, not Windows. Tests marked ``only_windows`` hold the real file open and count only on Windows.
Synthetic temp files only, no network."""
from __future__ import annotations

import ast
import ctypes
import os
import stat
import threading
import time
import types
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ruby import feedback, goals, google_brief, host_relay, planning_boundary, store, win_io
from ruby.hands import authority, executor, mission_guard, queue
from ruby.prep import worker
from rubysim import contract

CORE = Path(__file__).resolve().parents[1]
ROOT = CORE.parent
WINDOWS = os.name == "nt"
only_windows = pytest.mark.skipif(not WINDOWS, reason="Windows-native file sharing")
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
RID = "request_0001"

# ---------------------------------------------------------------- the direct calls that remain

ARCHIVE = "uninstall moves whole state entries (directories too) into the archive and reports a failure"
ALLOWED = {   # (file, enclosing function, call): (how many, why it is not a retried replace)
    ("core/ruby/win_io.py", "replace", "os.replace"): (1, "the shared helper's POSIX branch"),
    ("core/ruby/hands/authority.py", "replace", "os.replace"): (1, "the Hands helper itself"),
    ("core/ruby/context_store.py", "Store._write_atomic", "os.replace"): (
        1, "POSIX branch, relative to a pinned directory descriptor; the Windows branch uses win_io.replace"),
    ("core/ruby/validate.py", "_write_places", "os.replace"): (
        1, "the module's bytes are pinned; both callers ignore a failed write and a later tick writes it again"),
    ("core/plugins/ruby_imsg/imsgcore/outbound.py", "trip_service_stop", "os.replace"): (
        1, "byte-identical bundled iMessage core; this transport runs on macOS only"),
    ("core/ruby/imsgcore/outbound.py", "trip_service_stop", "os.replace"): (
        1, "shared byte for byte with the separate iMessage plugin (SHA256SUMS); iMessage runs on macOS only"),
    ("core/ruby/prep/heartbeat.py", "write", "os.replace"): (
        1, "imports no other Ruby module; a missed beat leaves the previous one and the next poll writes again"),
    ("core/ruby_controls_goals.py", "_replace", "os.replace"): (
        1, "has its own bounded Windows retry, which ends in the store_busy refusal"),
    ("core/ruby/hands/queue.py", "claim", "os.rename"): (
        1, "must not overwrite on Windows; a file that cannot be moved stays in incoming for the next run"),
    ("core/ruby/intake.py", "_stage_incoming", "os.rename"): (
        1, "pickup under a new name; a file that cannot be moved stays for the next run"),
    ("core/ruby/intake.py", "_finish_file", "os.rename"): (
        1, "must not overwrite on Windows; a file that cannot be moved stays in processing for the next run"),
    ("core/handsctl.py", "uninstall", "shutil.move"): (1, ARCHIVE),
    ("core/prepctl.py", "uninstall", "shutil.move"): (1, ARCHIVE),
    ("core/rubyctl.py", "_archive_one", "shutil.move"): (1, ARCHIVE),
    ("core/rubyctl.py", "_archive_one", "os.rename"): (
        3, "Two Windows archive moves plus the checked Spaces directory move on every platform: "
           "fail on rename errors rather than copying and deleting shared workspace state"),
    ("controls/scripts/install_package.py", "install", "os.rename"): (
        1, "renames a new directory into place and must not replace anything"),
}


def _runtime_files():
    out = []
    for top in (CORE, ROOT / "controls"):
        for path in top.rglob("*.py"):
            if not {"tests", "tests_windows", "examples"} & set(path.relative_to(top).parts):
                out.append(path)
    return sorted(out)


def direct_renames(source: str) -> Counter:
    """``(enclosing function, call)`` of every direct rename: any use of ``os.replace`` / ``os.rename`` /
    ``os.renames`` / ``shutil.move`` (aliases and ``from`` imports included), and ``Path.rename`` / ``Path.replace``
    by shape: no other ``.rename`` exists here, and only ``Path.replace`` takes exactly one positional argument
    (``str.replace`` takes two, ``datetime.replace`` and ``dataclasses.replace`` use keywords)."""
    names = {"os": {"replace", "rename", "renames"}, "shutil": {"move"}}
    tree = ast.parse(source)
    modules, functions, found = {}, {}, Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update({a.asname or a.name: a.name for a in node.names if a.name in names})
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module in names:
            functions.update({a.asname or a.name: f"{node.module}.{a.name}" for a in node.names
                              if a.name in names[node.module]})

    def visit(node, where):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            where = (*where, node.name)
        at = ".".join(where) or "<module>"
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in modules:
            module = modules[node.value.id]
            if node.attr in names[module]:
                found[at, f"{module}.{node.attr}"] += 1
        elif isinstance(node, ast.Name) and node.id in functions:
            found[at, functions[node.id]] += 1
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and not (
                isinstance(node.func.value, ast.Name) and node.func.value.id in modules):
            keywords = {k.arg for k in node.keywords}
            if node.func.attr == "rename":
                found[at, "Path.rename"] += 1
            elif node.func.attr == "replace" and (len(node.args) == 1 and not keywords or keywords == {"target"}):
                found[at, "Path.replace"] += 1
        for child in ast.iter_child_nodes(node):
            visit(child, where)

    visit(tree, ())
    return found


def test_every_direct_rename_in_runtime_code_has_a_recorded_reason():
    files = _runtime_files()
    assert {"core/ruby/goals.py", "core/plugins/ruby_feedback/__init__.py", "core/scripts/ruby_hands.py",
            "controls/dashboard/plugin_api.py"} <= {p.relative_to(ROOT).as_posix() for p in files}
    found = {(path.relative_to(ROOT).as_posix(), *key): n for path in files
             for key, n in direct_renames(path.read_text(encoding="utf-8")).items()}
    assert found == {key: n for key, (n, _why) in ALLOWED.items()}, (
        "use ruby.win_io.replace (ruby.hands.authority.replace in Hands and the prep worker), or record a reason")
    assert all(why for _n, why in ALLOWED.values())


@pytest.mark.parametrize("source,call", [
    ("import os\ndef f(a, b):\n    os.replace(a, b)", "os.replace"),
    ("def f(a, b):\n    import os as o\n    o.rename(a, b)", "os.rename"),
    ("import os\ndef f(a, b):\n    move = os.renames\n    move(a, b)", "os.renames"),
    ("from os import replace as swap\ndef f(a, b):\n    swap(a, b)", "os.replace"),
    ("import shutil\ndef f(a, b):\n    shutil.move(a, b)", "shutil.move"),
    ("def f(a, b):\n    a.rename(b)", "Path.rename"),
    ("def f(a, b):\n    (a / 'x').replace(b)", "Path.replace"),
    ("def f(a, b):\n    a.replace(target=b)", "Path.replace"),
])
def test_the_scan_sees_each_way_to_rename(source, call):
    assert direct_renames(source) == {("f", call): 1}


def test_the_scan_ignores_other_replace_methods():
    assert not direct_renames("import dataclasses\nfrom . import win_io\ndef f(s, d, a, b):\n    s.replace('a', 'b')\n"
                              "    d.replace(tzinfo=None)\n    dataclasses.replace(d, x=1)\n    win_io.replace(a, b)")


# ---------------------------------------------------------------- every converted writer

def _private(tmp_path) -> Path:
    """An owner-only directory (on Windows with the protected access list some writers insist on)."""
    from ruby.missions import permissions
    base = Path(os.path.realpath(tmp_path)) / "private"
    permissions.make_private_dir(str(base))
    return base


def _hands_config(base, mp):
    import handsctl
    mp.setattr(handsctl, "_mission_modules",
               lambda: (types.SimpleNamespace(load_config=lambda _d: None), None, None, None))
    target = base / "hands.json"
    return lambda n: handsctl._write_hands_config({"workspace": base}, {"n": n}), target, target


def _bench(base, _mp):
    target = base / "bench" / "cases.jsonl"
    target.parent.mkdir()

    def write(_n):
        conn = store.open_store(base)
        try:
            feedback.export_bench(conn, target)
        finally:
            conn.close()
    return write, target, target


def _goal_notes(base, _mp):
    target = base / "notes.md"
    return lambda n: goals._write_notes(target, f"page {n}\n"), target, target


def _goal_help(base, _mp):
    from ruby import goal_help
    target = goal_help.path(base)
    target.parent.mkdir(mode=0o700)
    return lambda n: goal_help.save(base, "fact", bool(n % 2)), target, target


def _google_state(base, _mp):
    target = base / google_brief.STATE_NAME
    return lambda n: google_brief._write_state(base, {"n": n}), target, target


def _relay(base, _mp):
    target = base / host_relay.STATE_FILE
    return lambda n: host_relay._write(base, {"n": n}), target, target


def _firewall(base, _mp):
    target = base / planning_boundary.FILE_NAME

    def write(_n):
        ok, lines = planning_boundary.provision(base, NOW)
        assert ok, lines
    return write, target, target


def _void_grant(base, _mp):
    queue.ensure(base)
    source = base / "grants" / "g1.json"
    source.write_bytes(b"{}")

    def write(_n):
        if authority.void_grants(base) != 1:
            raise PermissionError("not voided")
    return write, base / "grants" / "voided" / "g1.json", source


def _stop_seen(base, mp):
    root = base / "queue"
    queue.ensure(root)
    mp.setattr(authority, "read_stop", lambda _d: {"stop_id": "s0123456789abcdef", "at": NOW})
    target = base / "stop.seen"
    return lambda _n: executor._void_on_stop(None, base, root, {"control_dir": base}, NOW, {}), target, target


def _receipt(base, _mp):
    queue.ensure(base)
    mission_guard.ensure(base)
    target = mission_guard.area(base) / mission_guard.RECEIPTS / f"{RID}.json"
    return lambda n: mission_guard.write_receipt(base, {"request_id": RID, "n": n}), target, target


def _response(base, _mp):
    queue.ensure(base)
    target = base / "responses" / f"{RID}.json"
    return lambda n: queue.write_response(base, RID, {"request_id": RID, "n": n}), target, target


def _finish(base, _mp):
    queue.ensure(base)
    source = base / "processing" / f"{RID}.json"
    source.write_bytes(b"{}")
    return lambda _n: queue.finish(base, source), base / "done" / source.name, source


def _lookup_work(base, _mp):
    (base / worker.WORK_DIR).mkdir(mode=0o700)
    target = base / worker.WORK_DIR / f"{RID}.json"
    return lambda n: worker._save_work(base, {"request_id": RID, "grant_id": "g"}, [{"n": n}]), target, target


def _sim_store(base, _mp):
    sim = contract.SimDir.open(base / "sim", create=True)
    with sim.locked():
        sim.replace_json("world.json", {"n": 0})

    def write(n):
        with sim.locked():
            sim.replace_json("world.json", {"n": n})
    return write, base / "sim" / "world.json", base / "sim" / "world.json"


WRITERS = [_hands_config, _bench, _goal_notes, _goal_help, _google_state, _relay, _firewall, _void_grant, _stop_seen, _receipt,
           _response, _finish, _lookup_work, _sim_store]
MOVES = (_void_grant, _finish)                                 # move a finished file: there is no older target
KEEPS_TEMP = (_bench, _firewall, _stop_seen, _lookup_work)     # never removed their temp file after a failed rename
each_writer = pytest.mark.parametrize("make", WRITERS, ids=lambda f: f.__name__.strip("_"))
OLD = b'{"schema": "ruby-collectors/v1"}\n'                    # valid for the one writer that reads its old file


def _prepare(make, tmp_path, monkeypatch):
    write, target, held = make(_private(tmp_path), monkeypatch)
    if make not in MOVES and make is not _sim_store:
        target.write_bytes(OLD)
        target.chmod(0o600)
    return write, target, held


def _files(tmp_path) -> dict:
    """Every file but the stores' own databases and lock files."""
    return {p.relative_to(tmp_path).as_posix(): p.read_bytes() for p in tmp_path.rglob("*")
            if p.is_file() and not p.name.startswith("ruby.db") and p.name != "lock"}


@pytest.fixture
def sharing_violation(monkeypatch):
    """The next ``state.left`` renames fail as on Windows (winerror ``state.code``), then they work. Covers both
    helpers: ``os.replace`` raises, and ``win_io.replace`` runs its Windows branch over a fake ``MoveFileExW``."""
    state = types.SimpleNamespace(left=0, code=32, tries=0, waits=[], last=0)
    real_replace, real_helper = os.replace, win_io.replace

    def busy() -> bool:
        state.tries += 1
        state.left -= 1
        return state.left >= 0

    def os_replace(src, dst, **kw):
        if busy():
            exc = PermissionError(13, "synthetic: held open", os.fspath(dst))
            exc.winerror = state.code
            raise exc
        real_replace(src, dst, **kw)

    def move_file(src, dst, _flags):
        if busy():
            state.last = state.code
            return False
        real_replace(src, dst)
        return True

    def helper(src, dst):                                      # the Windows branch for this one call only
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(win_io, "IS_WINDOWS", True)
            mp.setattr(win_io, "ctypes", ctypes, raising=False)
            mp.setattr(win_io, "_LONG_PATHS", True)
            mp.setattr(win_io, "_MoveFileExW", move_file, raising=False)
            mp.setattr(ctypes, "get_last_error", lambda: state.last, raising=False)
            mp.setattr(win_io, "_winerr", lambda code, path=None: PermissionError(13, f"winerror {code}", str(path)))
            real_helper(src, dst)

    monkeypatch.setattr(os, "replace", os_replace)
    monkeypatch.setattr(win_io, "replace", helper)
    monkeypatch.setattr(time, "sleep", state.waits.append)
    monkeypatch.setattr(authority, "_sleep", state.waits.append, raising=False)
    return state


@pytest.mark.parametrize("code", [5, 32, 33])
@each_writer
def test_writer_waits_out_a_brief_sharing_violation(make, code, tmp_path, monkeypatch, sharing_violation):
    write, target, held = _prepare(make, tmp_path, monkeypatch)
    before = target.read_bytes() if target.exists() else None
    sharing_violation.left, sharing_violation.code, sharing_violation.tries = 2, code, 0
    write(1)
    assert sharing_violation.tries == 3 and len(sharing_violation.waits) == 2
    assert target.is_file() and target.read_bytes() != before
    assert held == target or not held.exists()
    names = [Path(name).name for name in _files(tmp_path)]
    assert not [name for name in names if "tmp" in name or name.startswith((".stop.seen.", ".cases.jsonl."))]


@each_writer
def test_writer_gives_up_after_the_bound_and_keeps_the_old_file(make, tmp_path, monkeypatch, sharing_violation):
    write, _target, _held = _prepare(make, tmp_path, monkeypatch)
    before = _files(tmp_path)
    sharing_violation.left = 1000
    with pytest.raises((OSError, google_brief.GoogleBriefError, queue.QueueUnavailable)):
        write(1)
    assert 2 <= len(sharing_violation.waits) <= 12 and sum(sharing_violation.waits) < 1
    after = _files(tmp_path)
    assert {name: after.get(name) for name in before} == before
    if make not in KEEPS_TEMP:
        assert after == before


@pytest.mark.skipif(WINDOWS, reason="POSIX mode bits")
@each_writer
def test_writer_renames_once_without_waiting_on_posix(make, tmp_path, monkeypatch):
    """The file stays readable by its owner only (``stop.seen`` follows the umask; a moved file keeps its mode)."""
    write, target, _held = _prepare(make, tmp_path, monkeypatch)
    calls, real = [], os.replace
    monkeypatch.setattr(os, "replace", lambda *a, **k: calls.append(a) or real(*a, **k))
    monkeypatch.setattr(time, "sleep", lambda _s: pytest.fail("waited on POSIX"))
    write(1)
    assert len(calls) == 1 and target.is_file()
    if make not in (_stop_seen, *MOVES):
        assert stat.S_IMODE(target.stat().st_mode) == 0o600


# ---------------------------------------------------------------- the Hands helper

def test_hands_replace_uses_the_same_bound_as_the_shared_helper():
    assert authority._W_REPLACE_BUSY == win_io._REPLACE_BUSY
    assert authority._W_REPLACE_RETRY_DELAYS == win_io._REPLACE_RETRY_DELAYS


@pytest.mark.parametrize("winerror", [None, 2, 17])
def test_hands_replace_raises_any_other_error_at_once(winerror, tmp_path, monkeypatch):
    calls = []

    def refuse(src, dst):
        calls.append(src)
        exc = PermissionError(13, "synthetic")
        if winerror is not None:
            exc.winerror = winerror
        raise exc

    monkeypatch.setattr(os, "replace", refuse)
    monkeypatch.setattr(authority, "_sleep", lambda _s: pytest.fail("waited"))
    with pytest.raises(PermissionError):
        authority.replace(tmp_path / "a", tmp_path / "b")
    assert len(calls) == 1


# ---------------------------------------------------------------- native Windows

@only_windows
@each_writer
def test_native_writer_waits_out_a_real_reader(make, tmp_path, monkeypatch):
    write, target, held = _prepare(make, tmp_path, monkeypatch)
    before = target.read_bytes() if target.exists() else None
    reader = open(held, "rb")                                  # shares read and write, not delete
    timer = threading.Timer(0.2, reader.close)
    timer.start()
    try:
        write(1)
    finally:
        timer.join()
        reader.close()
    assert target.is_file() and target.read_bytes() != before
    assert held == target or not held.exists()


@only_windows
def test_native_hands_replace_gives_up_and_keeps_both_files(tmp_path):
    source, target = tmp_path / "new", tmp_path / "old"
    source.write_bytes(b"new")
    target.write_bytes(b"old")
    with open(target, "rb"):
        started = time.monotonic()
        with pytest.raises(PermissionError) as exc:
            authority.replace(source, target)
        assert time.monotonic() - started < 2
    assert exc.value.winerror in (5, 32)
    assert target.read_bytes() == b"old" and source.read_bytes() == b"new"
