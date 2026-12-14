"""NW2: every cited file boundary opens without following links, on POSIX (``O_NOFOLLOW``, unchanged) and natively on
Windows, where ``os.O_NOFOLLOW`` does not exist (``getattr(os, "O_NOFOLLOW", 0)`` is ``0``, so the old opens followed
symlinks). Windows opens through ``CreateFileW`` with ``FILE_FLAG_OPEN_REPARSE_POINT`` and refuses any reparse point,
directory or device: :func:`ruby.win_io.open_file` for Ruby (intake, Obsidian collector) and the stdlib-only
:func:`ruby.hands.authority.open_nofollow` for Hands (executor, queue, HOLD / STOP / grant reads), which runs from its
own profile without Ruby's sources. Legitimate reads keep working; every refusal fails closed.

The real-filesystem tests run natively on POSIX and Windows. The ``*_routes_through_*`` tests run everywhere and inject
the Windows refusal at the primitive, so a Mac proves each boundary uses it and maps it to the fail-closed result.
Synthetic temp paths only; no network.
"""
from __future__ import annotations

import ast
import errno
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ruby import intake, win_io
from ruby.collectors import notes_obsidian
from ruby.hands import authority, executor, queue

CORE = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
only_windows = pytest.mark.skipif(not WINDOWS, reason="Windows reparse-point semantics")
only_posix = pytest.mark.skipif(WINDOWS, reason="POSIX call-shape check")
CITED = ("ruby/intake.py", "ruby/hands/executor.py", "ruby/hands/queue.py", "ruby/hands/authority.py",
         "ruby/collectors/notes_obsidian.py")
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
REQUEST_ID = "request_0001"


def _file_symlink(target: Path, link: Path) -> None:
    try:
        os.symlink(target, link)
    except OSError:
        if WINDOWS:
            pytest.skip("this Windows account cannot create symlinks (needs Developer Mode or the privilege)")
        raise


def _junction(target: Path, link: Path) -> None:
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


def _expired_phone_hold() -> str:
    return json.dumps({"v": 1, "by": "phone", "expires_at": (NOW - timedelta(hours=1)).isoformat()})


def _refuse(target: Path):
    """The Windows refusal for a reparse point, injected for exactly one (regular) path."""
    def fake(real):
        def opener(path, flags, mode=0o600, **kw):
            if Path(path) == target:
                raise OSError(errno.ELOOP, "unsafe path", os.fspath(path))
            return real(path, flags, mode, **kw)
        return opener
    return fake


# ---------------------------------------------------------------- the old optional flag is gone at every cited site

def test_cited_boundaries_never_use_an_optional_nofollow_flag():
    """``getattr(os, "O_NOFOLLOW", 0)`` silently follows links on Windows; no cited module may rely on it."""
    for rel in CITED:
        tree = ast.parse((CORE / rel).read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr"
                    and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant)
                    and node.args[1].value == "O_NOFOLLOW"):
                raise AssertionError(f"{rel}:{node.lineno} uses getattr(os, 'O_NOFOLLOW', ...)")


# ---------------------------------------------------------------- Hands primitive (stdlib only)

def test_hands_open_nofollow_reads_regular_and_refuses_links(tmp_path):
    regular = tmp_path / "regular.json"
    regular.write_bytes(b'{"a":1}\r\n')
    fd = authority.open_nofollow(regular, os.O_RDONLY)
    try:
        assert os.read(fd, 64) == b'{"a":1}\r\n'             # binary on Windows too: no CR/LF translation
    finally:
        os.close(fd)
    link = tmp_path / "link.json"
    _file_symlink(regular, link)
    for flags in (os.O_RDONLY, os.O_RDWR | os.O_CREAT):
        with pytest.raises(OSError) as exc:
            authority.open_nofollow(link, flags)
        assert exc.value.errno == errno.ELOOP, flags
    with pytest.raises(FileExistsError):
        authority.open_nofollow(link, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    dangling = tmp_path / "dangling"
    _file_symlink(tmp_path / "absent", dangling)
    with pytest.raises(OSError) as exc:
        authority.open_nofollow(dangling, os.O_RDWR | os.O_CREAT)
    assert exc.value.errno == errno.ELOOP
    assert not (tmp_path / "absent").exists() and regular.read_bytes() == b'{"a":1}\r\n'
    created = tmp_path / "created.lock"
    os.close(authority.open_nofollow(created, os.O_RDWR | os.O_CREAT, 0o600))
    assert created.is_file() and not created.is_symlink()


@only_windows
def test_hands_open_nofollow_refuses_junctions_and_directories(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    junction = tmp_path / "junction"
    _junction(real, junction)
    for path in (junction, real):
        for flags in (os.O_RDONLY, os.O_RDWR | os.O_CREAT):
            with pytest.raises(OSError):
                os.close(authority.open_nofollow(path, flags))
    with pytest.raises(ValueError):
        authority.open_nofollow(tmp_path / "x", os.O_RDONLY | os.O_APPEND)
    assert sorted(os.listdir(real)) == []


@only_posix
def test_hands_posix_open_call_shapes_unchanged(tmp_path, monkeypatch):
    seen = []
    real_open = os.open

    def rec_open(path, flags, mode=0o777, **kw):
        seen.append((Path(path).name, flags, mode))
        return real_open(path, flags, mode, **kw)

    monkeypatch.setattr(os, "open", rec_open)
    (tmp_path / "HOLD").write_text("{}", encoding="utf-8")
    authority.read_json(tmp_path / "HOLD")
    root = tmp_path / "queue"
    queue.ensure(root)
    with queue.runner_lock(root):
        pass
    assert [(name, flags) for name, flags, _ in seen] == [("HOLD", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),
                                                         (queue.RUNNER_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW)]
    assert seen[1][2] == 0o600


# ---------------------------------------------------------------- Hands read boundaries (real links)

def test_hands_token_and_config_read_regular_and_refuse_links(tmp_path, monkeypatch):
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)
    data = tmp_path / "hands" / "workspace"
    data.mkdir(parents=True)
    env = data.parent / ".env"
    env.write_text("TODOIST_API_TOKEN=synthetic-token\n", encoding="utf-8")
    assert executor.read_token(data) == "synthetic-token"
    (data / "hands.json").write_text("{}", encoding="utf-8")
    assert executor.load_config(data)["queue_root"] == data / "queue"

    outside = tmp_path / "outside"
    outside.mkdir()
    env.replace(outside / "env")
    _file_symlink(outside / "env", env)
    assert executor.read_token(data) is None
    (data / "hands.json").replace(outside / "hands.json")
    _file_symlink(outside / "hands.json", data / "hands.json")
    with pytest.raises(executor.ConfigError):
        executor.load_config(data)
    assert (outside / "env").read_text(encoding="utf-8") == "TODOIST_API_TOKEN=synthetic-token\n"


def test_hold_stop_and_grant_links_are_never_read(tmp_path):
    control = tmp_path / "control"
    control.mkdir()
    (control / authority.HOLD).write_text(_expired_phone_hold(), encoding="utf-8")
    assert authority.hold_state(control, NOW) == (False, "")      # positive control: an expired phone HOLD
    outside = tmp_path / "outside-hold.json"
    (control / authority.HOLD).replace(outside)
    _file_symlink(outside, control / authority.HOLD)
    assert authority.read_json(control / authority.HOLD) is None
    assert authority.hold_state(control, NOW) == (True, "held")   # a linked HOLD holds: never read through
    os.remove(control / authority.HOLD)

    stop = {"v": 1, "stop_id": "s" + "0" * 16, "at": NOW.isoformat()}
    (control / authority.STOP).write_text(json.dumps(stop), encoding="utf-8")
    assert authority.read_stop(control)["stop_id"] == stop["stop_id"]
    (control / authority.STOP).replace(tmp_path / "outside-stop.json")
    _file_symlink(tmp_path / "outside-stop.json", control / authority.STOP)
    assert authority.read_stop(control) is None
    assert authority.hold_state(control, NOW) == (True, "stop_invalid")


def test_queue_response_and_runner_lock_refuse_links(tmp_path):
    root = tmp_path / "queue"
    queue.ensure(root)
    response = root / "responses" / f"{REQUEST_ID}.json"
    response.write_text(json.dumps({"request_id": REQUEST_ID, "status": "done"}), encoding="utf-8")
    assert queue.read_response(root, REQUEST_ID) == {"request_id": REQUEST_ID, "status": "done"}
    with queue.runner_lock(root) as held:
        assert held is True
    os.remove(root / queue.RUNNER_LOCK)

    response.replace(tmp_path / "outside-response.json")
    _file_symlink(tmp_path / "outside-response.json", response)
    assert queue.read_response(root, REQUEST_ID) is None
    _file_symlink(tmp_path / "absent.lock", root / queue.RUNNER_LOCK)
    with pytest.raises(queue.QueueUnavailable):
        with queue.runner_lock(root):
            pass
    assert not (tmp_path / "absent.lock").exists()                # never created through the link


@only_windows
def test_hands_boundaries_refuse_junctions(tmp_path):
    root = tmp_path / "queue"
    queue.ensure(root)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _junction(elsewhere, root / queue.RUNNER_LOCK)
    with pytest.raises(queue.QueueUnavailable):
        with queue.runner_lock(root):
            pass
    _junction(elsewhere, root / "responses" / f"{REQUEST_ID}.json")
    assert queue.read_response(root, REQUEST_ID) is None
    control = tmp_path / "control"
    control.mkdir()
    _junction(elsewhere, control / authority.HOLD)
    assert authority.hold_state(control, NOW) == (True, "held")
    assert os.listdir(elsewhere) == []


# ---------------------------------------------------------------- Hands wiring (Windows refusal injected)

def test_hands_boundaries_route_through_open_nofollow(tmp_path, monkeypatch):
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)
    data = tmp_path / "hands" / "workspace"
    data.mkdir(parents=True)
    env = data.parent / ".env"
    env.write_text("TODOIST_API_TOKEN=synthetic-token\n", encoding="utf-8")
    config = data / "hands.json"
    config.write_text("{}", encoding="utf-8")
    control = tmp_path / "control"
    control.mkdir()
    (control / authority.HOLD).write_text(_expired_phone_hold(), encoding="utf-8")
    root = tmp_path / "queue"
    queue.ensure(root)
    response = root / "responses" / f"{REQUEST_ID}.json"
    response.write_text(json.dumps({"request_id": REQUEST_ID}), encoding="utf-8")
    real = authority.open_nofollow
    cases = [
        (env, lambda: executor.read_token(data), None),
        (control / authority.HOLD, lambda: authority.hold_state(control, NOW), (True, "held")),
        (response, lambda: queue.read_response(root, REQUEST_ID), None),
    ]
    for target, call, refused in cases:
        monkeypatch.setattr(authority, "open_nofollow", _refuse(target)(real))
        assert call() == refused, target.name
    monkeypatch.setattr(authority, "open_nofollow", _refuse(config)(real))
    with pytest.raises(executor.ConfigError):
        executor.load_config(data)
    monkeypatch.setattr(authority, "open_nofollow", _refuse(root / queue.RUNNER_LOCK)(real))
    with pytest.raises(queue.QueueUnavailable):
        with queue.runner_lock(root):
            pass


# ---------------------------------------------------------------- Ruby: intake

def _intake_config() -> dict:
    return {"schema": intake.SCHEMA, "sources": {"sample": {"max_per_day": 3, "live": "never",
                                                            "counts_toward_precision": False,
                                                            "mute_namespace": "sample-items"}}}


def test_intake_config_item_and_reason_boundaries(tmp_path):
    data = tmp_path / "workspace"
    data.mkdir()
    (data / "intake.json").write_text(json.dumps(_intake_config()), encoding="utf-8")
    assert set(intake.load_config(data)["sources"]) == {"sample"}
    (data / "intake.json").replace(tmp_path / "outside-intake.json")
    _file_symlink(tmp_path / "outside-intake.json", data / "intake.json")
    with pytest.raises(intake.ConfigError):
        intake.load_config(data)

    item = tmp_path / f"{uuid.uuid4()}.json"
    item.write_text('{"k": 1}', encoding="utf-8")
    assert intake._read_pending(item)[0] == {"k": 1}
    link = tmp_path / f"{uuid.uuid4()}.json"
    _file_symlink(item, link)
    with pytest.raises(intake.ItemError) as exc:
        intake._read_pending(link)
    assert exc.value.code == "symlink"
    directory = tmp_path / f"{uuid.uuid4()}.json"
    directory.mkdir()
    with pytest.raises(intake.ItemError) as exc:
        intake._read_pending(directory)
    assert exc.value.code == "not_regular"                       # a directory, not a link, on both platforms

    rejected = tmp_path / "rejected"
    rejected.mkdir()
    _file_symlink(tmp_path / "absent-reason.txt", rejected / "x.json.reason.txt")
    intake._write_reason(rejected, "x.json", "invalid_json")
    written = [p for p in rejected.iterdir() if not p.is_symlink()]
    assert len(written) == 1 and written[0].read_text(encoding="utf-8").strip() == "invalid_json"
    assert not (tmp_path / "absent-reason.txt").exists()          # the planted link is never written through


@only_windows
def test_intake_refuses_junctioned_item(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    item = tmp_path / f"{uuid.uuid4()}.json"
    _junction(elsewhere, item)
    with pytest.raises(intake.ItemError) as exc:
        intake._read_pending(item)
    assert exc.value.code == "symlink"


def test_intake_boundaries_route_through_win_io(tmp_path, monkeypatch):
    data = tmp_path / "workspace"
    data.mkdir()
    config = data / "intake.json"
    config.write_text(json.dumps(_intake_config()), encoding="utf-8")
    item = tmp_path / f"{uuid.uuid4()}.json"
    item.write_text("{}", encoding="utf-8")
    real = win_io.open_file
    monkeypatch.setattr(win_io, "open_file", _refuse(config)(real))
    with pytest.raises(intake.ConfigError):
        intake.load_config(data)
    monkeypatch.setattr(win_io, "open_file", _refuse(item)(real))
    with pytest.raises(intake.ItemError):
        intake._read_pending(item)
    rejected = tmp_path / "rejected"
    rejected.mkdir()
    monkeypatch.setattr(win_io, "open_file", _refuse(rejected / "y.json.reason.txt")(real))
    with pytest.raises(OSError):
        intake._write_reason(rejected, "y.json", "invalid_json")
    assert list(rejected.iterdir()) == []


# ---------------------------------------------------------------- Ruby: Obsidian collector

def _scanned(path: Path) -> dict:
    st = os.lstat(path)
    return {"path": path, "ident": (st.st_dev, st.st_ino)}


def test_obsidian_body_read_refuses_a_link_even_to_the_scanned_file(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    note = vault / "Note.md"
    note.write_text("# Title\nbody text\n", encoding="utf-8")
    c = _scanned(note)
    assert "body text" in notes_obsidian._read(c, 4096)
    moved = vault / "Moved.md"
    note.replace(moved)
    _file_symlink(moved, note)                                     # swapped after the scan, same inode behind it
    assert notes_obsidian._read(c, 4096) is False


@only_windows
def test_obsidian_body_read_refuses_a_junction(tmp_path):
    vault = tmp_path / "vault"
    (vault / "real").mkdir(parents=True)
    note = vault / "Note.md"
    note.write_text("body", encoding="utf-8")
    c = _scanned(note)
    os.remove(note)
    _junction(vault / "real", note)
    assert notes_obsidian._read(c, 4096) is False


def test_obsidian_body_read_routes_through_win_io(tmp_path, monkeypatch):
    note = tmp_path / "Note.md"
    note.write_text("body", encoding="utf-8")
    c = _scanned(note)
    monkeypatch.setattr(win_io, "open_file", _refuse(note)(win_io.open_file))
    assert notes_obsidian._read(c, 4096) is False
