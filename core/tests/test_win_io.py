"""ruby.win_io and its use by ruby.controls / ruby.ideas: real lock contention (in-process and cross-process, shared and
exclusive, against the lock primitive Hermes' cron.jobs uses), unsafe-path refusal (symlinks, Windows junctions,
directories, hard links), atomic replace and recovery after a crashed writer or a killed lock holder, and the
fail-closed process probe. Runs natively on POSIX and Windows; synthetic temp paths only, no network."""
from __future__ import annotations

import contextlib
import errno
import json
import os
import subprocess
import sys
import threading
import time
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ruby import controls, ideas, win_io

CORE = Path(__file__).resolve().parents[1]
WINDOWS = win_io.IS_WINDOWS
only_windows = pytest.mark.skipif(not WINDOWS, reason="Windows-native primitive")
only_posix = pytest.mark.skipif(WINDOWS, reason="POSIX call-shape check")

# Child: take a win_io lock on argv[2] (ex|sh), report, hold until stdin closes/newline, then release or exit hard.
HOLDER = r"""
import os, sys
sys.path.insert(0, sys.argv[1])
from ruby import win_io
fd = win_io.open_file(sys.argv[2], os.O_RDWR | os.O_CREAT, 0o600)
win_io.lock(fd, exclusive=sys.argv[3] == "ex", blocking=True)
print("held", flush=True)
sys.stdin.readline()
win_io.unlock(fd)
os.close(fd)
print("released", flush=True)
"""

# Child: Hermes cron.jobs' own lock call shape (open "a+", seek(0), fcntl.flock / msvcrt.locking byte 0, length 1).
HERMES_STYLE = r"""
import os, sys
fh = open(sys.argv[1], "a+", encoding="utf-8-sig")
fh.seek(0)
try:
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(3)
if sys.argv[2] == "probe":
    sys.exit(0)
print("held", flush=True)
sys.stdin.readline()
"""


def _spawn(code: str, *args: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-I", "-B", "-c", code, *args], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True)


def _hold(path: Path, mode: str = "ex") -> subprocess.Popen:
    proc = _spawn(HOLDER, str(CORE), str(path), mode)
    assert proc.stdout.readline().strip() == "held"
    return proc


def _hermes_hold(path: Path) -> subprocess.Popen:
    proc = _spawn(HERMES_STYLE, str(path), "hold")
    assert proc.stdout.readline().strip() == "held"
    return proc


def _hermes_probe(path: Path) -> int:
    """0: Hermes' primitive could take the lock now; 3: it is held elsewhere."""
    return subprocess.run([sys.executable, "-I", "-B", "-c", HERMES_STYLE, str(path), "probe"], timeout=30).returncode


def _kill(proc: subprocess.Popen) -> None:
    proc.kill()
    proc.wait(timeout=30)
    for stream in (proc.stdin, proc.stdout):
        with contextlib.suppress(Exception):
            stream.close()


def _release(proc: subprocess.Popen) -> None:
    proc.stdin.write("\n")
    proc.stdin.flush()
    assert proc.stdout.readline().strip() == "released"
    proc.wait(timeout=30)
    proc.stdin.close()
    proc.stdout.close()


def _eventually_lock(fd, *, exclusive: bool, within: float = 10.0) -> None:
    """The OS frees a dead holder's lock (Windows: 'eventually'); poll, never assume."""
    deadline = time.monotonic() + within
    while True:
        try:
            win_io.lock(fd, exclusive=exclusive, blocking=False)
            return
        except BlockingIOError:
            assert time.monotonic() < deadline, "lock of a dead holder was never released"
            time.sleep(0.05)


def _open(path: Path) -> int:
    return win_io.open_file(path, os.O_RDWR | os.O_CREAT, 0o600)


def _dir_link(target: Path, link: Path) -> None:
    """Windows: a junction (no privilege needed, and lstat calls it a directory). POSIX: a directory symlink."""
    if WINDOWS:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def _remove_dir_link(link: Path) -> None:
    if WINDOWS:
        os.rmdir(link)     # removes the junction itself, never the target's contents
    else:
        os.remove(link)


def _file_symlink(target: Path, link: Path) -> None:
    try:
        os.symlink(target, link)
    except OSError:
        if WINDOWS:
            pytest.skip("this Windows account cannot create symlinks (needs Developer Mode or the privilege)")
        raise


def _home(tmp_path: Path) -> Path:
    home = tmp_path.resolve() / "profiles" / "ruby"   # resolve: no 8.3 short names, check_paths wants home.resolve()
    (home / "workspace").mkdir(parents=True)
    return home


# ---------------------------------------------------------------- contention

def test_exclusive_excludes_everyone_until_unlocked(tmp_path):
    p = tmp_path / ".lock"
    a, b = _open(p), _open(p)
    try:
        win_io.lock(a, exclusive=True, blocking=False)
        with pytest.raises(BlockingIOError):
            win_io.lock(b, exclusive=True, blocking=False)
        with pytest.raises(BlockingIOError):
            win_io.lock(b, exclusive=False, blocking=False)
        win_io.unlock(a)
        win_io.lock(b, exclusive=True, blocking=False)
        with pytest.raises(BlockingIOError):
            win_io.lock(a, exclusive=False, blocking=False)
        win_io.unlock(b)
    finally:
        os.close(a)
        os.close(b)


def test_shared_locks_coexist_and_exclude_writers(tmp_path):
    p = tmp_path / ".lock"
    a, b, c = _open(p), _open(p), _open(p)
    try:
        win_io.lock(a, exclusive=False, blocking=False)
        win_io.lock(b, exclusive=False, blocking=False)
        with pytest.raises(BlockingIOError):
            win_io.lock(c, exclusive=True, blocking=False)
        win_io.unlock(a)
        with pytest.raises(BlockingIOError):   # one reader left still excludes the writer
            win_io.lock(c, exclusive=True, blocking=False)
        win_io.unlock(b)
        win_io.lock(c, exclusive=True, blocking=False)
        win_io.unlock(c)
    finally:
        for fd in (a, b, c):
            os.close(fd)


def test_cross_process_contention_and_dead_holder_recovery(tmp_path):
    p = tmp_path / ".lock"
    holder = _hold(p, "sh")
    fd = _open(p)
    try:
        win_io.lock(fd, exclusive=False, blocking=False)       # shared + shared across processes
        win_io.unlock(fd)
        with pytest.raises(BlockingIOError):
            win_io.lock(fd, exclusive=True, blocking=False)
        _release(holder)
        holder = _hold(p, "ex")
        with pytest.raises(BlockingIOError):
            win_io.lock(fd, exclusive=False, blocking=False)
        _kill(holder)                                          # crash while holding: the OS must free it
        _eventually_lock(fd, exclusive=True)
        win_io.unlock(fd)
    finally:
        os.close(fd)
        if holder.poll() is None:
            _kill(holder)


def test_controls_lock_blocks_until_holder_releases(tmp_path):
    data = tmp_path / "ruby" / "workspace"
    data.mkdir(parents=True)
    d = controls._cdir(data, create=True)
    holder = _hold(d / controls.LOCK, "ex")
    entered = threading.Event()

    def enter():
        with controls._Locked(d):
            entered.set()

    t = threading.Thread(target=enter, daemon=True)
    try:
        t.start()
        assert not entered.wait(0.5), "controls lock entered while another process held it"
        _release(holder)
        assert entered.wait(10)
        t.join(10)
        fd = _open(d / controls.LOCK)
        try:   # and _Locked released it on exit
            win_io.lock(fd, exclusive=True, blocking=False)
            win_io.unlock(fd)
        finally:
            os.close(fd)
    finally:
        if holder.poll() is None:
            _kill(holder)


def test_ideas_lock_busy_then_recovers_after_holder_crash(tmp_path, monkeypatch):
    home = _home(tmp_path)
    data = home / "workspace"
    d = ideas._dir(data, create=True)
    holder = _hold(d / ideas.LOCK, "ex")
    monkeypatch.setattr(ideas, "LOCK_TIMEOUT_S", 0.3)
    try:
        with pytest.raises(ideas.IdeasError) as exc:
            with ideas._locked(data):
                pytest.fail("entered while held")
        assert exc.value.code == "busy"
    finally:
        _kill(holder)
    monkeypatch.setattr(ideas, "LOCK_TIMEOUT_S", 10.0)
    with ideas._locked(data):
        fd = _open(d / ideas.LOCK)
        try:
            with pytest.raises(BlockingIOError):
                win_io.lock(fd, exclusive=False, blocking=False)
        finally:
            os.close(fd)
    fd = _open(d / ideas.LOCK)
    try:   # released on exit (Windows: explicit unlock, not "eventually")
        win_io.lock(fd, exclusive=True, blocking=False)
        win_io.unlock(fd)
    finally:
        os.close(fd)


def test_ideas_lock_refuses_lock_file_swapped_while_waiting(tmp_path, monkeypatch):
    home = _home(tmp_path)
    data = home / "workspace"
    d = ideas._dir(data, create=True)
    real = win_io.lock
    swapped = []

    def swap_then_lock(f, **kw):
        fresh = d / "fresh"
        fresh.write_bytes(b"")
        try:
            os.replace(fresh, d / ideas.LOCK)  # e.g. uninstall archived and recreated the directory meanwhile
            swapped.append(True)
        except PermissionError:
            assert WINDOWS                     # Windows may refuse to replace a file another handle has open
            os.remove(fresh)
            swapped.append(False)
        return real(f, **kw)

    monkeypatch.setattr(win_io, "lock", swap_then_lock)
    try:
        with ideas._locked(data):
            assert swapped == [False], "entered with a stale lock file"
    except ideas.IdeasError as exc:
        assert swapped == [True] and exc.code == "unsafe_path"
    assert WINDOWS or swapped == [True]


def test_shared_lock_contends_with_hermes_primitive(tmp_path):
    """run_due's shared lock and Hermes' exclusive lock on cron/.jobs.lock exclude each other in both directions."""
    p = tmp_path / ".jobs.lock"
    p.write_bytes(b"")
    hermes = _hermes_hold(p)
    fd = win_io.open_file(p, os.O_RDONLY)
    try:
        with pytest.raises(BlockingIOError):
            win_io.lock(fd, exclusive=False, blocking=False)
        _kill(hermes)
        _eventually_lock(fd, exclusive=False)
        assert _hermes_probe(p) == 3
        win_io.unlock(fd)
        assert _hermes_probe(p) == 0
    finally:
        os.close(fd)
        if hermes.poll() is None:
            _kill(hermes)


# ---------------------------------------------------------------- Hermes store transaction (fake cron.jobs)

def _hermes_acquire(handle, timeout):
    """Hermes cron.jobs._acquire_flock, both branches, verbatim in effect."""
    if not WINDOWS:
        import fcntl
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except OSError:
                if time.monotonic() > deadline:
                    return False
                time.sleep(0.1)
    import msvcrt
    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
    return True


def _fake_cj(home: Path, **over):
    cj = types.SimpleNamespace(
        fcntl=win_io.fcntl,
        use_cron_store=lambda h: contextlib.nullcontext(),
        _jobs_file_lock=threading.RLock(),
        _jobs_lock_state=threading.local(),
        _jobs_lock_file=lambda: home / "cron/.jobs.lock",
        get_cron_output_dir=lambda: home / "cron/output",
        _current_cron_store=lambda: types.SimpleNamespace(jobs_file=home / "cron/jobs.json"),
        ensure_dirs=lambda: (home / "cron/output").mkdir(parents=True, exist_ok=True),
        _acquire_flock=_hermes_acquire,
    )
    if WINDOWS:
        cj.msvcrt = win_io.msvcrt
    for k, v in over.items():
        if v is _DELETE:
            delattr(cj, k)
        else:
            setattr(cj, k, v)
    return cj


_DELETE = object()


@pytest.fixture
def hermes_home(tmp_path, monkeypatch):
    home = _home(tmp_path)
    mod = types.ModuleType("hermes_constants")
    mod.get_hermes_home = lambda: home
    monkeypatch.setitem(sys.modules, "hermes_constants", mod)
    return home


def test_store_transaction_holds_the_real_cron_lock(hermes_home):
    home = hermes_home
    lock = home / "cron/.jobs.lock"
    cj = _fake_cj(home)
    with ideas.store_transaction(cj, home) as jobs:
        assert jobs == {}
        assert cj._jobs_lock_state.depth == 1
        assert _hermes_probe(lock) == 3                      # another process' Hermes call is excluded
        fd = win_io.open_file(lock, os.O_RDONLY)
        try:
            with pytest.raises(BlockingIOError):            # and so is Ruby's own runner (shared)
                win_io.lock(fd, exclusive=False, blocking=False)
        finally:
            os.close(fd)
    assert cj._jobs_lock_state.depth == 0
    assert _hermes_probe(lock) == 0                          # released immediately on exit


def test_store_transaction_never_proceeds_without_the_lock(hermes_home):
    home = hermes_home
    for acquire in (lambda h, t: False, lambda h, t: None):
        with pytest.raises(ideas.IdeasError) as exc:
            with ideas.store_transaction(_fake_cj(home, _acquire_flock=acquire), home):
                pytest.fail("proceeded unlocked")
        assert exc.value.code == "busy"

    def gives_up(handle, timeout):
        raise OSError(errno.EDEADLK, "msvcrt LK_LOCK gave up")

    entered = False
    with pytest.raises((ideas.IdeasError, OSError)) as exc:
        with ideas.store_transaction(_fake_cj(home, _acquire_flock=gives_up), home):
            entered = True
    assert not entered
    if WINDOWS:
        assert isinstance(exc.value, ideas.IdeasError) and exc.value.code == "busy"


def test_store_transaction_held_by_hermes_elsewhere_is_busy(hermes_home):
    home = hermes_home
    (home / "cron").mkdir(exist_ok=True)
    lock = home / "cron/.jobs.lock"
    lock.write_bytes(b"")
    hermes = _hermes_hold(lock)

    def bounded(handle, timeout):   # Hermes' branch with a short wait (Windows LK_LOCK alone retries ~10 s)
        if WINDOWS:
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return False
            return True
        return _hermes_acquire(handle, 0.2)

    try:
        with pytest.raises(ideas.IdeasError) as exc:
            with ideas.store_transaction(_fake_cj(home, _acquire_flock=bounded), home):
                pytest.fail("entered while Hermes held the store lock")
        assert exc.value.code == "busy"
    finally:
        _kill(hermes)


@pytest.mark.parametrize("over", ["wrong_fcntl", "no_fcntl_attr"] + (["no_msvcrt"] if WINDOWS else []))
def test_unknown_hermes_lock_backend_is_scheduler_unavailable(hermes_home, over):
    home = hermes_home
    cj = _fake_cj(home, **{
        "wrong_fcntl": {"fcntl": types.ModuleType("fcntl")},
        "no_fcntl_attr": {"fcntl": _DELETE},
        "no_msvcrt": {"msvcrt": None},
    }[over])
    assert not ideas._hermes_lock_backend(cj)
    with pytest.raises(ideas.IdeasError) as exc:
        with ideas.store_transaction(cj, home):
            pytest.fail("proceeded with an unknown lock backend")
    assert exc.value.code == "scheduler_unavailable"
    assert ideas._hermes_lock_backend(_fake_cj(home))


# ---------------------------------------------------------------- unsafe paths

def test_open_file_refuses_symlinks(tmp_path):
    target = tmp_path / "target.json"
    target.write_text("{}")
    link = tmp_path / "link.json"
    _file_symlink(target, link)
    for flags in (os.O_RDONLY, os.O_RDWR | os.O_CREAT, os.O_WRONLY | os.O_CREAT):
        with pytest.raises(OSError) as exc:
            win_io.open_file(link, flags)
        assert exc.value.errno == errno.ELOOP, flags
    with pytest.raises(FileExistsError):
        win_io.open_file(link, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    dangling = tmp_path / "dangling"
    _file_symlink(tmp_path / "absent", dangling)
    with pytest.raises(OSError) as exc:
        win_io.open_file(dangling, os.O_RDWR | os.O_CREAT)
    assert exc.value.errno == errno.ELOOP
    assert not (tmp_path / "absent").exists() and target.read_text() == "{}"
    assert win_io.is_link(link) and win_io.is_link(dangling)


def test_open_file_refuses_directory_links_and_directories(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    _dir_link(real, link)
    for flags in (os.O_RDONLY, os.O_RDWR | os.O_CREAT):
        with pytest.raises(OSError) as exc:
            win_io.open_file(link, flags)
        assert exc.value.errno == errno.ELOOP
    assert win_io.is_link(link) and not win_io.is_dir_stat(os.lstat(link))
    assert win_io.is_dir_stat(os.lstat(real)) and not win_io.is_link(real)
    assert not win_io.is_link(tmp_path / "missing")
    if WINDOWS:   # POSIX may open a directory read-only; callers refuse it via fstat (tested below)
        with pytest.raises(win_io.UnsafePathError):
            win_io.open_file(real, os.O_RDONLY)
    with pytest.raises(OSError):
        win_io.sync_dir(link, nofollow=True)
    win_io.sync_dir(real, nofollow=True)
    win_io.sync_dir(real, nofollow=False)


def test_controls_refuses_linked_dir_linked_file_and_directory_settings(tmp_path):
    data = tmp_path / "ruby" / "workspace"
    data.mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _dir_link(elsewhere, data / controls.DIRNAME)
    for create in (False, True):
        with pytest.raises(controls.ControlsError) as exc:
            controls._cdir(data, create=create)
        assert exc.value.code == "unsafe_path"
    assert controls.read_settings(data) == (None, "invalid", "unsafe_path")
    assert list(elsewhere.iterdir()) == []

    data2 = tmp_path / "ruby2" / "workspace"
    data2.mkdir(parents=True)
    d = controls._cdir(data2, create=True)
    (d / controls.SETTINGS).mkdir()
    with pytest.raises(controls.ControlsError) as exc:
        controls._read_file(d / controls.SETTINGS)
    assert exc.value.code == "unsafe_path"


def test_controls_refuses_symlinked_settings_file(tmp_path):
    data = tmp_path / "ruby" / "workspace"
    data.mkdir(parents=True)
    d = controls._cdir(data, create=True)
    outside = tmp_path / "outside.json"
    outside.write_text('{"keep": true}')
    _file_symlink(outside, d / controls.SETTINGS)
    assert controls.read_settings(data) == (None, "invalid", "unsafe_path")
    with pytest.raises(controls.ControlsError) as exc:
        controls._atomic_write(d, controls.SETTINGS, {"x": 1})
    assert exc.value.code == "unsafe_path"
    assert outside.read_text() == '{"keep": true}'
    assert sorted(p.name for p in d.iterdir()) == [controls.SETTINGS]   # no temp file left behind


def test_ideas_refuses_linked_dirs_entries_and_hard_links(tmp_path):
    home = _home(tmp_path)
    data = home / "workspace"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _dir_link(elsewhere, data / ideas.DIRNAME)
    for call in (lambda: ideas.check_paths(home), lambda: ideas._dir(data, create=False),
                 lambda: ideas._dir(data, create=True), lambda: ideas.load_registry(data)):
        with pytest.raises(ideas.IdeasError) as exc:
            call()
        assert exc.value.code == "unsafe_path"
    with pytest.raises(ideas.IdeasError):
        with ideas._locked(data):
            pytest.fail("locked through a linked directory")
    assert list(elsewhere.iterdir()) == []
    _remove_dir_link(data / ideas.DIRNAME)
    ideas.check_paths(home)

    out = home / "cron" / "output"
    out.mkdir(parents=True)
    _dir_link(elsewhere, out / "job")
    with pytest.raises(ideas.IdeasError) as exc:
        ideas.check_paths(home)
    assert exc.value.code == "unsafe_path"
    _remove_dir_link(out / "job")
    ideas.check_paths(home)

    pkg = home / "scripts" / "ruby"
    pkg.mkdir(parents=True)
    original = tmp_path / "win_io_copy.py"
    original.write_text("# synthetic\n")
    os.link(original, pkg / "win_io.py")                 # a hard link to a file outside the profile
    with pytest.raises(ideas.IdeasError) as exc:
        ideas.check_paths(home)
    assert exc.value.code == "unsafe_path"


def test_ideas_read_json_refuses_directory_and_link(tmp_path):
    home = _home(tmp_path)
    d = ideas._dir(home / "workspace", create=True)
    (d / ideas.REGISTRY).mkdir()
    with pytest.raises(ideas.IdeasError) as exc:
        ideas._read_json(d / ideas.REGISTRY)
    assert exc.value.code == "unsafe_path"
    os.rmdir(d / ideas.REGISTRY)
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    _file_symlink(outside, d / ideas.REGISTRY)
    with pytest.raises(ideas.IdeasError) as exc:
        ideas._read_json(d / ideas.REGISTRY)
    assert exc.value.code == "unsafe_path"


def test_same_file_tracks_identity_not_name(tmp_path):
    p = tmp_path / "f"
    p.write_bytes(b"a")
    other = tmp_path / "g"
    other.write_bytes(b"b")
    fd = win_io.open_file(p, os.O_RDONLY)
    try:
        assert win_io.same_file(fd, p)
        assert not win_io.same_file(fd, other)
        os.link(p, tmp_path / "hard")
        assert win_io.same_file(fd, tmp_path / "hard")     # identity, not name
        try:
            os.replace(other, p)
        except PermissionError:
            assert WINDOWS   # the OS refused to swap an open file: the name still is this file
            assert win_io.same_file(fd, p)
            return
        assert not win_io.same_file(fd, p)
    finally:
        os.close(fd)


def test_same_file_refuses_a_link_to_the_same_file(tmp_path):
    p = tmp_path / "f"
    p.write_bytes(b"a")
    link = tmp_path / "link"
    _file_symlink(p, link)
    fd = win_io.open_file(p, os.O_RDONLY)
    try:
        assert not win_io.same_file(fd, link)
    finally:
        os.close(fd)


# ---------------------------------------------------------------- atomicity and recovery

def test_controls_atomic_write_survives_failed_replace_and_stale_temp(tmp_path, monkeypatch):
    data = tmp_path / "ruby" / "workspace"
    data.mkdir(parents=True)
    d = controls._cdir(data, create=True)
    stale = d / f".{controls.SETTINGS}.deadbeef0000.tmp"    # left by a writer that crashed before its replace
    stale.write_bytes(b"partial")
    controls._atomic_write(d, controls.SETTINGS, {"v": 1})
    controls._atomic_write(d, controls.SETTINGS, {"v": 2})
    assert controls._read_file(d / controls.SETTINGS) == {"v": 2}

    def boom(src, dst):
        raise OSError(errno.EIO, "simulated failure before the rename")

    monkeypatch.setattr(win_io, "replace", boom)
    with pytest.raises(OSError):
        controls._atomic_write(d, controls.SETTINGS, {"v": 3})
    assert controls._read_file(d / controls.SETTINGS) == {"v": 2}
    assert sorted(p.name for p in d.iterdir()) == sorted([controls.SETTINGS, stale.name])


def test_ideas_write_json_atomic_bytes_and_failed_replace(tmp_path, monkeypatch):
    home = _home(tmp_path)
    d = ideas._dir(home / "workspace", create=True)
    target = d / ideas.RESULTS
    ideas._write_json(target, {"a": {"slot": "x"}})
    ideas._write_json(target, {"a": {"slot": "y"}})
    raw = target.read_bytes()
    assert b"\r\n" not in raw and json.loads(raw) == {"a": {"slot": "y"}}   # identical bytes on every platform

    def boom(src, dst):
        raise OSError(errno.EIO, "simulated failure before the rename")

    monkeypatch.setattr(win_io, "replace", boom)
    with pytest.raises(OSError):
        ideas._write_json(target, {"a": {"slot": "z"}})
    assert json.loads(target.read_bytes()) == {"a": {"slot": "y"}}
    assert sorted(p.name for p in d.iterdir()) == [ideas.RESULTS]


CRASH_WRITER = r"""
import os, sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from ruby import ideas, win_io
win_io.replace = lambda src, dst: os._exit(9)     # die after the temp is durable, before the rename
ideas._write_json(Path(sys.argv[2]), {"v": "new"})
"""


def test_ideas_writer_crash_keeps_old_document_and_next_writer_recovers(tmp_path):
    home = _home(tmp_path)
    d = ideas._dir(home / "workspace", create=True)
    target = d / ideas.REGISTRY
    ideas._write_json(target, {"v": "old"})
    rc = subprocess.run([sys.executable, "-I", "-B", "-c", CRASH_WRITER, str(CORE), str(target)], timeout=60).returncode
    assert rc == 9
    assert json.loads(target.read_bytes()) == {"v": "old"}
    leftovers = [p.name for p in d.iterdir() if p.name != ideas.REGISTRY]
    assert len(leftovers) == 1 and leftovers[0].startswith(f".{ideas.REGISTRY}.")
    ideas._write_json(target, {"v": "next"})            # another process (pid) writes normally
    assert json.loads(target.read_bytes()) == {"v": "next"}


# ---------------------------------------------------------------- process liveness (fire claims)

def _exited_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-I", "-c", "pass"])
    proc.wait(timeout=60)
    return proc.pid


def _claim(pid: int, now: datetime) -> dict:
    import socket
    return {"by": f"{socket.gethostname()}:{pid}:{'0' * 32}", "at": now.isoformat()}


def test_claim_liveness_live_and_dead_owner():
    now = datetime.now(timezone.utc)
    assert ideas._pid_exists(os.getpid())
    assert ideas._claim_live(_claim(os.getpid(), now), now)
    dead = _exited_pid()
    assert not ideas._pid_exists(dead)
    assert not ideas._claim_live(_claim(dead, now), now)


@only_windows
def test_windows_probe_never_signals_and_fails_closed(monkeypatch):
    import ctypes

    def no_kill(*a):
        raise AssertionError("os.kill must never run on Windows")

    monkeypatch.setattr(os, "kill", no_kill)
    monkeypatch.setitem(sys.modules, "psutil", None)    # Hermes skips psutil on Windows; so must Ruby
    now = datetime.now(timezone.utc)
    assert ideas._pid_exists(os.getpid()) and not ideas._pid_exists(_exited_pid())

    def unknown(*a):
        ctypes.set_last_error(87)                      # neither proof of life nor ACCESS_DENIED
        return None

    monkeypatch.setattr(win_io, "_OpenProcess", unknown)
    assert not ideas._pid_exists(os.getpid())
    assert not ideas._claim_live(_claim(os.getpid(), now), now)   # unknown -> no publication

    def raises(*a):
        raise OSError("probe failed")

    monkeypatch.setattr(win_io, "_OpenProcess", raises)
    assert not ideas._pid_exists(os.getpid())

    def denied(*a):
        ctypes.set_last_error(5)                       # exists, other user's process
        return None

    monkeypatch.setattr(win_io, "_OpenProcess", denied)
    assert ideas._pid_exists(12345)


@only_windows
def test_windows_imports_without_fcntl():
    assert "fcntl" not in sys.modules or sys.modules["fcntl"] is None
    assert ideas.fcntl is None and win_io.msvcrt is not None


# ---------------------------------------------------------------- POSIX call shapes stay exactly as before

@only_posix
def test_posix_calls_unchanged(tmp_path, monkeypatch):
    import fcntl
    seen = []
    real_open = os.open

    def rec_open(path, flags, mode=0o777, **kw):
        seen.append(("open", flags))
        return real_open(path, flags, mode, **kw)

    monkeypatch.setattr(os, "open", rec_open)
    p = tmp_path / "f"
    os.close(win_io.open_file(p, os.O_RDWR | os.O_CREAT))
    os.close(win_io.open_file(tmp_path / "g", os.O_WRONLY | os.O_CREAT | os.O_EXCL, nofollow=False))
    win_io.sync_dir(tmp_path, nofollow=True)
    win_io.sync_dir(tmp_path, nofollow=False)
    assert seen == [("open", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW),
                    ("open", os.O_WRONLY | os.O_CREAT | os.O_EXCL),
                    ("open", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW),
                    ("open", os.O_RDONLY)]
    calls = []
    monkeypatch.setattr(fcntl, "flock", lambda f, op: calls.append(op))
    win_io.lock(3, exclusive=True, blocking=True)
    win_io.lock(3, exclusive=False, blocking=False)
    win_io.lock(3, exclusive=True, blocking=False)
    win_io.unlock(3)
    assert calls == [fcntl.LOCK_EX, fcntl.LOCK_SH | fcntl.LOCK_NB, fcntl.LOCK_EX | fcntl.LOCK_NB, fcntl.LOCK_UN]
    assert ideas.fcntl is fcntl and win_io.msvcrt is None
