"""T11 (issue #2, Windows): ruby.win_io binary descriptors, bounded replace under file contention, MAX_PATH
handling (long-path success or a clear refusal before anything is written), the rollup / paths writers going
through win_io, and the Hands runner lock across processes.

Tests marked ``only_windows`` exercise the native primitives and only count when run on Windows. The others run
on every platform; on POSIX the Windows branch is reached by patching ``win_io.IS_WINDOWS`` and the kernel32 calls,
which checks call shapes only and does not qualify Windows. Synthetic temp paths only, no network."""
from __future__ import annotations

import contextlib
import ctypes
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

from ruby import paths, rollup, win_io
from ruby.hands import queue

CORE = Path(__file__).resolve().parents[1]
WINDOWS = win_io.IS_WINDOWS
only_windows = pytest.mark.skipif(not WINDOWS, reason="Windows-native primitive")
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
DOC = {"note": "caf\u00e9 \u2014 \U0001F642", "n": 1, "lines": "a\nb\r\nc"}


def _doc_bytes(doc) -> bytes:
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False).encode("utf-8")


def _long_dir(base: Path) -> Path:
    d = base.resolve()
    while len(str(d)) < 320:
        d = d / ("long-segment-" + "x" * 40)
    return d


# ---------------------------------------------------------------- Windows branch call shapes (any platform)

@pytest.fixture
def fake_windows(monkeypatch):
    """Route win_io's Windows branch to recorded fakes (no kernel32). Returns the shared state."""
    st = types.SimpleNamespace(err=0, moves=[], sleeps=[], osf_flags=[], opened=[], codes=[])
    monkeypatch.setattr(win_io, "IS_WINDOWS", True)
    monkeypatch.setattr(win_io, "ctypes", ctypes, raising=False)   # imported by win_io only on Windows
    monkeypatch.setattr(win_io, "_LONG_PATHS", True, raising=False)
    monkeypatch.setattr(os, "O_BINARY", getattr(os, "O_BINARY", 0x8000), raising=False)
    monkeypatch.setattr(os, "O_NOINHERIT", getattr(os, "O_NOINHERIT", 0x0080), raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: st.err, raising=False)
    monkeypatch.setattr(ctypes, "FormatError", lambda code=0: f"winerror {code}", raising=False)

    def move(src, dst, flags):
        st.moves.append((src, dst, flags))
        st.err = st.codes.pop(0) if st.codes else 0
        return st.err == 0

    def open_entry(path, access, disposition, flags):
        st.opened.append(os.fspath(path))
        return 4242

    monkeypatch.setattr(win_io, "_MoveFileExW", move, raising=False)
    monkeypatch.setattr(win_io, "_open_entry", open_entry, raising=False)
    monkeypatch.setattr(win_io, "_GetFileType", lambda h: 1, raising=False)
    monkeypatch.setattr(win_io, "_attributes", lambda h: 0x80, raising=False)
    monkeypatch.setattr(win_io, "_CloseHandle", lambda h: True, raising=False)
    monkeypatch.setattr(win_io, "msvcrt", types.SimpleNamespace(
        open_osfhandle=lambda h, fl: st.osf_flags.append(fl) or 77))
    monkeypatch.setattr(time, "sleep", lambda s: st.sleeps.append(s))
    return st


def test_windows_descriptor_is_opened_binary(fake_windows, tmp_path):
    assert win_io.open_file(tmp_path / "f", os.O_RDWR | os.O_CREAT) == 77
    assert win_io.open_file(tmp_path / "f", os.O_RDONLY) == 77
    assert fake_windows.osf_flags and all(fl & os.O_BINARY for fl in fake_windows.osf_flags), fake_windows.osf_flags


def test_windows_replace_retries_contention_then_succeeds(fake_windows, tmp_path):
    fake_windows.codes = [32, 5, 33]          # sharing violation, access denied (open without share-delete), lock
    win_io.replace(tmp_path / "a", tmp_path / "b")
    assert len(fake_windows.moves) == 4
    assert {m[2] for m in fake_windows.moves} == {0x1 | 0x8}
    assert len(fake_windows.sleeps) == 3 and all(0 < s <= 0.5 for s in fake_windows.sleeps)


def test_windows_replace_is_bounded_then_raises(fake_windows, tmp_path):
    fake_windows.codes = [32] * 1000
    with pytest.raises(OSError) as exc:
        win_io.replace(tmp_path / "a", tmp_path / "b")
    assert exc.value.filename == os.fspath(tmp_path / "b")
    assert 2 <= len(fake_windows.moves) <= 12, len(fake_windows.moves)
    assert sum(fake_windows.sleeps) <= 1.5 and len(fake_windows.sleeps) == len(fake_windows.moves) - 1


def test_windows_replace_does_not_retry_other_errors(fake_windows, tmp_path):
    fake_windows.codes = [2]                  # FILE_NOT_FOUND: not contention
    with pytest.raises(OSError):
        win_io.replace(tmp_path / "a", tmp_path / "b")
    assert len(fake_windows.moves) == 1 and fake_windows.sleeps == []


def test_windows_long_path_without_support_is_refused_before_any_write(fake_windows, monkeypatch, tmp_path):
    monkeypatch.setattr(win_io, "_LONG_PATHS", False, raising=False)
    deep = _long_dir(tmp_path / "deep")
    deep.mkdir(parents=True)                                    # POSIX can hold it; Windows would not get here
    for call in (lambda: win_io.open_file(deep / "f", os.O_RDWR | os.O_CREAT),
                 lambda: win_io.replace(deep / "a", deep / "b"),
                 lambda: rollup.write_atomic(deep / "metrics" / "daily.json", {"a": 1}),
                 lambda: paths._write_config(deep, {"mode": "shadow"})):
        with pytest.raises(OSError) as exc:
            call()
        assert exc.value.errno == errno.ENAMETOOLONG and "long" in str(exc.value).lower()
    assert fake_windows.opened == [] and fake_windows.moves == [] and list(deep.iterdir()) == []
    short = tmp_path / "s"
    assert win_io.open_file(short, os.O_RDWR) == 77               # fake descriptor: nothing to close
    assert fake_windows.opened == [os.fspath(short)]           # a short path is not affected


# ---------------------------------------------------------------- rollup / paths writers (any platform)

def test_rollup_and_paths_writers_replace_through_win_io(tmp_path, monkeypatch):
    seen = []
    real = win_io.replace

    def rec(src, dst):
        seen.append(Path(dst).name)
        real(src, dst)

    monkeypatch.setattr(win_io, "replace", rec)
    rollup.write_atomic(tmp_path / "metrics" / "daily.json", {"a": 1})
    paths.set_mode(tmp_path, "shadow", by="test", now=NOW)
    assert seen == ["daily.json", "config.json"]


def test_writers_produce_identical_utf8_lf_bytes(tmp_path):
    target = tmp_path / "metrics" / "daily.json"
    rollup.write_atomic(target, DOC)
    assert target.read_bytes() == _doc_bytes(DOC)
    paths.set_mode(tmp_path, "shadow", by="t\u00e9st \u2014 \U0001F642", now=NOW)
    paths.set_ramp(tmp_path, "week1", by="test", now=NOW)
    raw = (tmp_path / "config.json").read_bytes()
    assert b"\r\n" not in raw and json.loads(raw.decode("utf-8"))["mode_set_by"] == "t\u00e9st \u2014 \U0001F642"
    hist = (tmp_path / "mode-history.jsonl").read_bytes()
    assert b"\r" not in hist and hist.count(b"\n") == 2
    assert paths.load_config(tmp_path)["mode"] == "shadow"


def test_failed_replace_keeps_old_documents_and_leaves_no_temp(tmp_path, monkeypatch):
    target = tmp_path / "metrics" / "daily.json"
    rollup.write_atomic(target, {"v": 1})
    paths.set_mode(tmp_path, "shadow", by="first", now=NOW)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}

    def busy(src, dst):
        raise PermissionError(errno.EACCES, "simulated: target held open by a reader", os.fspath(dst))

    monkeypatch.setattr(os, "replace", busy)
    monkeypatch.setattr(win_io, "replace", busy)
    with pytest.raises(PermissionError):
        rollup.write_atomic(target, {"v": 2})
    with pytest.raises(PermissionError):
        paths.set_mode(tmp_path, "shadow", by="second", now=NOW)
    assert target.read_bytes() == _doc_bytes({"v": 1})
    assert [p.name for p in target.parent.iterdir()] == ["daily.json"]
    after = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    assert after == before, sorted(set(after) ^ set(before))


# ---------------------------------------------------------------- Hands runner lock across processes (any platform)

QUEUE_HOLDER = r"""
import sys
sys.path.insert(0, sys.argv[1])
from ruby.hands import queue
with queue.runner_lock(sys.argv[2]) as held:
    print("held" if held else "busy", flush=True)
    sys.stdin.readline()
"""


def _queue_child(root: Path) -> tuple[subprocess.Popen, str]:
    proc = subprocess.Popen([sys.executable, "-I", "-B", "-c", QUEUE_HOLDER, str(CORE), str(root)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    return proc, proc.stdout.readline().strip()


def _end(proc: subprocess.Popen, *, kill: bool) -> None:
    if kill:
        proc.kill()
    else:
        proc.stdin.write("\n")
        proc.stdin.flush()
    proc.wait(timeout=30)
    for stream in (proc.stdin, proc.stdout):
        with contextlib.suppress(Exception):
            stream.close()


def test_runner_lock_excludes_second_runner_and_recovers_after_crash(tmp_path):
    root = tmp_path / "hands"
    root.mkdir()
    holder, state = _queue_child(root)
    try:
        assert state == "held"
        with queue.runner_lock(root) as mine:
            assert mine is False                                 # a live runner owns the queue
        other, state2 = _queue_child(root)
        _end(other, kill=False)
        assert state2 == "busy"
        _end(holder, kill=True)                                  # crash: the OS drops the dead holder's lock
        deadline = time.monotonic() + 10
        while True:
            with queue.runner_lock(root) as mine:
                if mine:
                    break
            assert time.monotonic() < deadline, "a crashed runner's lock was never released"
            time.sleep(0.05)
        with queue.runner_lock(root) as again:                   # released on exit, reusable
            assert again is True
            third, state3 = _queue_child(root)
            _end(third, kill=False)
            assert state3 == "busy"
    finally:
        if holder.poll() is None:
            _end(holder, kill=True)
    assert sorted(p.name for p in root.iterdir()) == [queue.RUNNER_LOCK]


def test_runner_lock_refuses_a_directory_in_its_place(tmp_path):
    root = tmp_path / "hands"
    (root / queue.RUNNER_LOCK).mkdir(parents=True)
    with pytest.raises(queue.QueueUnavailable):
        with queue.runner_lock(root):
            pass


# ---------------------------------------------------------------- native Windows

@only_windows
def test_native_binary_round_trip(tmp_path):
    import msvcrt
    data = bytes(range(256)) + b"\r\n\n\x1a\x00tail\r"
    p = tmp_path / "bin"
    fd = win_io.open_file(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        assert msvcrt.setmode(fd, os.O_BINARY) == os.O_BINARY  # it already was binary
        assert os.write(fd, data) == len(data)
    finally:
        os.close(fd)
    assert p.read_bytes() == data
    fd = win_io.open_file(p, os.O_RDONLY)
    try:
        got = b""
        while chunk := os.read(fd, 97):
            got += chunk
    finally:
        os.close(fd)
    assert got == data
    with os.fdopen(win_io.open_file(p, os.O_RDWR), "r+b") as fh:
        assert fh.read() == data
        fh.seek(0)
        fh.write(b"\n\r\n")
    assert p.read_bytes() == b"\n\r\n" + data[3:]


def _hold_open(path: Path):
    """A reader that holds ``path`` the way ordinary Python code does (no FILE_SHARE_DELETE)."""
    return open(path, "rb")


@only_windows
def test_native_replace_waits_out_a_brief_reader(tmp_path):
    dst, src = tmp_path / "doc.json", tmp_path / ".doc.json.tmp"
    dst.write_bytes(b"old")
    src.write_bytes(b"new")
    fh = _hold_open(dst)
    timer = threading.Timer(0.2, fh.close)
    timer.start()
    try:
        win_io.replace(src, dst)
    finally:
        timer.join()
        fh.close()
    assert dst.read_bytes() == b"new" and not src.exists()


@only_windows
def test_native_replace_gives_up_within_bound_and_keeps_both_files(tmp_path):
    dst, src = tmp_path / "doc.json", tmp_path / ".doc.json.tmp"
    dst.write_bytes(b"old")
    src.write_bytes(b"new")
    with _hold_open(dst):
        t0 = time.monotonic()
        with pytest.raises(PermissionError) as exc:
            win_io.replace(src, dst)
        elapsed = time.monotonic() - t0
    assert exc.value.winerror in (5, 32) and elapsed < 2.0, (exc.value, elapsed)
    assert dst.read_bytes() == b"old" and src.read_bytes() == b"new"


@only_windows
def test_native_rollup_and_paths_under_contention(tmp_path):
    target = tmp_path / "metrics" / "daily.json"
    rollup.write_atomic(target, {"v": 1})
    paths.set_mode(tmp_path, "shadow", by="first", now=NOW)
    cfg = tmp_path / "config.json"
    for fh_path, write in ((target, lambda: rollup.write_atomic(target, DOC)),
                           (cfg, lambda: paths.set_mode(tmp_path, "shadow", by="second", now=NOW))):
        fh = _hold_open(fh_path)
        timer = threading.Timer(0.2, fh.close)
        timer.start()
        try:
            write()
        finally:
            timer.join()
            fh.close()
    assert target.read_bytes() == _doc_bytes(DOC)
    assert paths.load_config(tmp_path)["mode_set_by"] == "second"
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    with _hold_open(target), _hold_open(cfg):
        with pytest.raises(PermissionError):
            rollup.write_atomic(target, {"v": 3})
        with pytest.raises(PermissionError):
            paths._write_config(tmp_path, {"mode": "shadow"})
    assert target.read_bytes() == _doc_bytes(DOC)
    assert [p.name for p in target.parent.iterdir()] == ["daily.json"]
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()} == before


@only_windows
def test_native_long_path_succeeds_or_is_refused_cleanly(tmp_path):
    deep = _long_dir(tmp_path / "deep")
    assert len(str(deep)) > 300
    if not win_io._LONG_PATHS:
        with pytest.raises(OSError) as exc:
            rollup.write_atomic(deep / "metrics" / "daily.json", DOC)
        assert exc.value.errno == errno.ENAMETOOLONG
        assert not (tmp_path / "deep").exists()
        pytest.skip("long paths are disabled for this process: clean refusal verified, success not testable")
    deep.mkdir(parents=True)
    p = deep / "bin"
    fd = win_io.open_file(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        os.write(fd, b"a\r\nb\x1a")
    finally:
        os.close(fd)
    win_io.replace(p, deep / "bin2")
    assert (deep / "bin2").read_bytes() == b"a\r\nb\x1a" and not p.exists()
    fd = win_io.open_file(deep / "bin2", os.O_RDONLY)
    try:
        assert win_io.same_file(fd, deep / "bin2")
    finally:
        os.close(fd)
    rollup.write_atomic(deep / "metrics" / "daily.json", DOC)
    assert (deep / "metrics" / "daily.json").read_bytes() == _doc_bytes(DOC)
    paths.set_mode(deep, "shadow", by="long", now=NOW)
    assert paths.load_config(deep)["mode_set_by"] == "long"
    (deep / "hands").mkdir()
    with queue.runner_lock(deep / "hands") as held:
        assert held is True


@only_windows
def test_native_long_path_refusal_when_support_is_off(tmp_path, monkeypatch):
    monkeypatch.setattr(win_io, "_LONG_PATHS", False)
    deep = _long_dir(tmp_path / "deep")
    for call in (lambda: rollup.write_atomic(deep / "metrics" / "daily.json", DOC),
                 lambda: win_io.open_file(deep / "f", os.O_RDWR | os.O_CREAT)):
        with pytest.raises(OSError) as exc:
            call()
        assert exc.value.errno == errno.ENAMETOOLONG
    assert not (tmp_path / "deep").exists()
