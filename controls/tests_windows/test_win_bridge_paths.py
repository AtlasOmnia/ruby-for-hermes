"""ruby_controls_goals.py on Windows, in-process: the private store snapshot, the path fences, the cron reader, the
private temp dir and the steering page bytes. ``mode`` runs this platform's branch and, on POSIX, the Windows branch
forced (no directory fds, in-memory snapshot, TEMP-only private dir). Synthetic data only."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from pathlib import Path

import pytest

from conftest import WINDOWS, make_dir_link, make_junction

ROW = "Synthetic WAL-only row"


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "profiles" / "ruby" / "workspace"
    ws.mkdir(parents=True)
    return ws


def _live_wal_store(ws: Path) -> sqlite3.Connection:
    """A WAL store whose newest committed row exists only in ``ruby.db-wal`` (the writer stays open)."""
    c = sqlite3.connect(str(ws / "ruby.db"), isolation_level=None)
    c.execute("PRAGMA journal_mode = WAL")
    c.execute("PRAGMA wal_autocheckpoint = 0")
    c.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.execute("INSERT INTO notes (body) VALUES (?)", (ROW,))
    return c


def _digest(ws: Path) -> dict:
    """Content hashes; ``-shm`` by size / mtime on Windows (an open SQLite connection may hold byte locks in it)."""
    out = {}
    for p in sorted(ws.iterdir()):
        if not p.is_file():
            continue
        if WINDOWS and p.name.endswith("-shm"):
            st = p.stat()
            out[p.name] = (st.st_size, st.st_mtime_ns)
        else:
            out[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _leftovers() -> list:
    t = Path(os.environ["TEMP"])
    return sorted(p.name for p in t.iterdir() if p.name.startswith("ruby-controls-ro-"))


def test_snapshot_reads_committed_wal_rows_and_leaves_no_copy(bridge, mode, tmp_path):
    ws = _ws(tmp_path)
    w = _live_wal_store(ws)
    try:
        assert (ws / "ruby.db-wal").stat().st_size > 0
        before = _digest(ws)
        with bridge._store(ws) as conn:
            assert [r["body"] for r in conn.execute("SELECT body FROM notes")] == [ROW]
            with pytest.raises(sqlite3.OperationalError):
                conn.execute("INSERT INTO notes (body) VALUES ('x')")      # query-only
            assert _leftovers() == []                                       # no private copy outlives the snapshot
        assert _digest(ws) == before                                        # source bytes untouched (-shm too)
    finally:
        w.close()
    bridge._drop_snapshots()


def test_snapshot_of_an_idle_store_and_of_no_store(bridge, mode, tmp_path):
    ws = _ws(tmp_path)
    with bridge._store(ws) as conn:
        assert conn is None                                                 # no store yet: nothing created
    assert sorted(p.name for p in ws.iterdir()) == []
    bridge._drop_snapshots()
    c = sqlite3.connect(str(ws / "ruby.db"))
    c.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
    c.execute("INSERT INTO notes (body) VALUES ('idle')")
    c.commit()
    c.close()
    before = _digest(ws)
    with bridge._store(ws) as conn:
        assert conn.execute("SELECT body FROM notes").fetchone()[0] == "idle"
    assert _digest(ws) == before and _leftovers() == []


@pytest.mark.parametrize("name", ["ruby.db", "ruby.db-wal", "ruby.db-shm"])
def test_hard_linked_store_file_is_unsafe(bridge, mode, tmp_path, name):
    ws = _ws(tmp_path)
    w = _live_wal_store(ws)
    w.close()
    sibling = tmp_path / "sibling.bin"
    (ws / name).replace(sibling) if (ws / name).exists() else sibling.write_bytes(b"synthetic")
    try:
        os.link(sibling, ws / name)
    except OSError:
        pytest.skip("hard links unavailable here")
    with pytest.raises(bridge.Refusal) as e:
        with bridge._store(ws):
            pass
    assert e.value.code == "unsafe_path"


def test_portable_snapshot_refuses_a_chain_redirected_mid_copy(bridge, mode, tmp_path, monkeypatch):
    """The directory is swapped for a link to the very same files while the copy runs: the stamps still match, so
    only the post-copy chain re-check can refuse it (POSIX pinned branch: the pinned fd never left the real dir)."""
    ws = _ws(tmp_path)
    _crashed_wal_store(ws, tmp_path)
    real_copy, calls = bridge._copy, []

    def copy_then_swap(*a, **kw):
        real_copy(*a, **kw)
        calls.append(a[1])
        if a[1] == "ruby.db-wal":
            moved = tmp_path / "moved-ruby"
            ws.parent.rename(moved)
            make_dir_link(moved, ws.parent)
    monkeypatch.setattr(bridge, "_copy", copy_then_swap)
    if bridge._PINNED:
        with bridge._store(ws) as conn:
            assert [r[0] for r in conn.execute("SELECT body FROM notes")] == [ROW]
    else:
        with pytest.raises(bridge.Refusal) as e:
            bridge._snapshot(ws)
        assert e.value.code == "unsafe_path"
        assert _leftovers() == []
    assert "ruby.db-wal" in calls


def _crashed_wal_store(ws: Path, tmp_path: Path) -> None:
    """``ruby.db`` + a ``-wal`` holding a committed row and no open connection (a writer that died): the bytes are
    captured while the writer is open, then put back after it closed (its close checkpointed and removed the WAL)."""
    w = _live_wal_store(ws)
    saved = {n: (ws / n).read_bytes() for n in ("ruby.db", "ruby.db-wal")}
    w.close()
    for p in ws.glob("ruby.db*"):
        p.unlink()
    for n, raw in saved.items():
        (ws / n).write_bytes(raw)


def test_snapshot_of_a_crashed_writer_includes_its_wal(bridge, mode, tmp_path):
    ws = _ws(tmp_path)
    _crashed_wal_store(ws, tmp_path)
    before = _digest(ws)
    with bridge._store(ws) as conn:
        assert [r[0] for r in conn.execute("SELECT body FROM notes")] == [ROW]
    assert _digest(ws) == before and sorted(p.name for p in ws.iterdir()) == ["ruby.db", "ruby.db-wal"]


def test_sidecars_without_a_database_are_refused(bridge, mode, tmp_path):
    ws = _ws(tmp_path)
    (ws / "ruby.db-wal").write_bytes(b"synthetic")
    with pytest.raises(bridge.Refusal) as e:
        bridge._snapshot(ws)
    assert e.value.code == "store_busy"


def test_linked_workspace_chain_is_unsafe(bridge, mode, tmp_path):
    ws = _ws(tmp_path)
    real = tmp_path / "elsewhere"
    ws.parent.rename(real)
    make_dir_link(real, ws.parent)                                          # profiles/ruby -> elsewhere
    with pytest.raises(bridge.Refusal) as e:
        bridge._snapshot(ws)
    assert e.value.code == "unsafe_path"
    with pytest.raises(bridge.Refusal) as e:
        bridge._snapshot(tmp_path / "profiles" / "nobody" / "workspace")
    assert e.value.code == "no_workspace"


def test_windows_junction_is_refused_by_every_fence(bridge, tmp_path):
    if not WINDOWS:
        pytest.skip("junctions are Windows-only")
    home = tmp_path / "profiles" / "ruby"
    (home / "workspace").mkdir(parents=True)
    real = tmp_path / "other-cron"
    real.mkdir()
    (real / "jobs.json").write_text('{"jobs": []}', encoding="utf-8")
    assert make_junction(real, home / "cron")
    assert bridge._ideas_paths_ok(home) is False
    assert bridge._cron_jobs(home)["code"] == "unsafe_path"
    real_ws = tmp_path / "other-ws"
    (home / "workspace").rename(real_ws)
    assert make_junction(real_ws, home / "workspace")
    with pytest.raises(bridge.Refusal):
        bridge._chain(home / "workspace")


def test_private_dir_never_falls_back_to_the_working_directory(bridge, mode, tmp_path, monkeypatch):
    if hasattr(os, "geteuid"):
        pytest.skip("POSIX branch: owner and mode bits are checked instead")
    for k in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(bridge.Refusal) as e:
        bridge._private_dir()
    assert e.value.code == "store_busy" and list(tmp_path.glob("ruby-controls-ro-*")) == []
    monkeypatch.setenv("TEMP", "relative-temp")
    with pytest.raises(bridge.Refusal):
        bridge._private_dir()
    good = tmp_path / "t"
    good.mkdir()
    monkeypatch.setenv("TEMP", str(good))
    d = Path(bridge._private_dir())
    assert d.parent == good and d.is_dir()
    d.rmdir()


def test_cron_reader_is_binary_and_fenced(bridge, mode, tmp_path):
    home = tmp_path / "profiles" / "ruby"
    (home / "workspace").mkdir(parents=True)
    assert bridge._cron_jobs(home)["code"] == "no_cron_file"
    (home / "cron").mkdir()
    assert bridge._cron_jobs(home)["code"] == "no_cron_file"
    jobs = {"jobs": [{"name": "[ruby-p0] synthetic", "last_status": "ok", "failure_streak": 0},
                     {"name": "synthetic failing", "last_status": "error", "failure_streak": 3}]}
    raw = json.dumps(jobs, indent=1).replace("\n", "\r\n").encode()           # CRLF on disk (a Windows editor)
    (home / "cron" / "jobs.json").write_bytes(raw)
    if not bridge._PINNED:
        assert bridge._cron_read_portable(home) == raw                        # exact bytes, no CRLF translation
    got = bridge._cron_jobs(home)
    assert got["ok"] and [j["state"] for j in got["jobs"]] == ["ok", "failed"] and got["jobs"][1]["red"]
    other = tmp_path / "jobs-elsewhere.json"
    (home / "cron" / "jobs.json").replace(other)
    try:
        os.link(other, home / "cron" / "jobs.json")
    except OSError:
        pytest.skip("hard links unavailable here")
    assert bridge._cron_jobs(home)["code"] == "unsafe_path"


def test_portable_cron_reader_refuses_a_file_swapped_after_lstat(bridge, mode, tmp_path, monkeypatch):
    """The name is re-pointed between the lstat check and the open: the handle's identity must equal the stamp."""
    if bridge._PINNED:
        pytest.skip("POSIX pinned branch: the opened file itself is checked, there is no lstat-then-open gap")
    home = tmp_path / "profiles" / "ruby"
    (home / "cron").mkdir(parents=True)
    jobs = home / "cron" / "jobs.json"
    jobs.write_text('{"jobs": []}', encoding="utf-8")
    swap = tmp_path / "swap.json"
    swap.write_text('{"jobs": [{"name": "planted", "last_status": "ok"}]}', encoding="utf-8")
    real_open = os.open

    def racing_open(path, flags, *a, **kw):
        if str(path) == str(jobs):
            os.replace(swap, jobs)          # a new file (new identity) under the checked name
        return real_open(path, flags, *a, **kw)
    monkeypatch.setattr(os, "open", racing_open)
    assert bridge._cron_read_portable(home) is None
    monkeypatch.setattr(os, "open", real_open)
    assert bridge._cron_jobs(home)["ok"]   # the planted file, now checked from the start, is a normal read


def test_steering_page_is_saved_as_exact_lf_bytes(bridge, mode, tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    now = bridge._now()
    text = "Keep check-ins short.\r\nNo nudges before 9.\r\n\r\n"
    pv = bridge.steering_preview(ws, {"text": text}, now)
    assert pv["base_sha"] == "absent" and pv["normalized"] == "Keep check-ins short.\nNo nudges before 9.\n"
    sv = bridge.steering_save(ws, {"text": text, "digest": pv["digest"], "base_sha": pv["base_sha"]}, now)
    on_disk = (ws / bridge.STEERING_FILE).read_bytes()
    assert on_disk == pv["normalized"].encode("utf-8") and b"\r" not in on_disk
    assert sv["sha"] == hashlib.sha256(on_disk).hexdigest()                  # the next preview's base_sha
    assert bridge._read_steering(ws)[1] == sv["sha"]
    assert sorted(p.name for p in ws.iterdir()) == [bridge.STEERING_FILE]   # no temp file left behind


def test_steering_save_rides_out_a_briefly_held_page_then_refuses(bridge, mode, tmp_path, monkeypatch):
    """Windows: ``os.replace`` over a page another process holds open fails with PermissionError for a moment."""
    ws = _ws(tmp_path)
    now = bridge._now()
    monkeypatch.setattr(bridge, "REPLACE_TRIES", 5)
    monkeypatch.setattr(bridge.time, "sleep", lambda s: None)
    real_replace, fails = os.replace, {"left": 2}

    def held(src, dst):
        if fails["left"]:
            fails["left"] -= 1
            raise PermissionError(13, "synthetic: held open")
        return real_replace(src, dst)
    monkeypatch.setattr(os, "replace", held)
    pv = bridge.steering_preview(ws, {"text": "First page.\n"}, now)
    bridge.steering_save(ws, {"text": "First page.\n", "digest": pv["digest"], "base_sha": pv["base_sha"]}, now)
    assert (ws / bridge.STEERING_FILE).read_bytes() == b"First page.\n" and fails["left"] == 0
    fails["left"] = 99
    pv = bridge.steering_preview(ws, {"text": "Second page.\n"}, now)
    with pytest.raises(bridge.Refusal) as e:
        bridge.steering_save(ws, {"text": "Second page.\n", "digest": pv["digest"], "base_sha": pv["base_sha"]}, now)
    assert e.value.code == "store_busy"
    assert (ws / bridge.STEERING_FILE).read_bytes() == b"First page.\n"
    assert sorted(p.name for p in ws.iterdir()) == [bridge.STEERING_FILE]     # the temp file was removed


def test_steering_page_behind_a_link_is_unsafe(bridge, tmp_path):
    ws = _ws(tmp_path)
    real = tmp_path / "page.md"
    real.write_text("synthetic", encoding="utf-8")
    try:
        os.symlink(real, ws / bridge.STEERING_FILE)
    except (OSError, NotImplementedError):
        pytest.skip("cannot create a file symlink here (Windows without the symlink privilege)")
    with pytest.raises(bridge.Refusal) as e:
        bridge._read_steering(ws)
    assert e.value.code == "unsafe_path"


def test_entry_level_fences_on_a_linked_workspace(bridge, tmp_path, monkeypatch):
    home = tmp_path / "profiles" / "ruby"
    home.mkdir(parents=True)
    real = tmp_path / "elsewhere-ws"
    real.mkdir()
    kind = make_dir_link(real, home / "workspace")
    monkeypatch.setenv("HERMES_HOME", str(home))
    assert bridge.run("status", {}) == {"ok": False, "code": "unsafe_path"}, kind
    st = os.lstat(home / "workspace")
    assert stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400


def test_module_imports_without_posix_only_flags(bridge):
    """The import itself used to need ``os.O_DIRECTORY`` / ``os.O_NOFOLLOW`` (absent on Windows)."""
    assert isinstance(bridge._O_DIR, int) and isinstance(bridge._O_SRC, int)
    assert bridge._PINNED is (not WINDOWS) or not WINDOWS
    if WINDOWS:
        assert bridge._PINNED is False and bridge._UNLINK_OPEN is False and bridge._O_BINARY
