"""The macOS-only SQLite observer on real Windows: every entry point refuses with the fixed code
``observer_confinement_unavailable`` before a pipe, worker or file exists, leaves the source store byte-identical and
unlocked, and its consumers report unavailable rather than empty data. Runs natively on Windows only (no platform
monkeypatching); the darwin confinement itself is covered by ``test_sqlite_observer_*``. Synthetic temp stores only."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ruby import runtime_status, scanner, sqlite_observer
from ruby import support_budget as sb

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="real Windows refusal of the macOS-only observer")

CORE = Path(__file__).resolve().parents[1]
REFUSED = "observer_confinement_unavailable"


def fingerprint(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def wal_store(directory):
    """A WAL store with a live writer: ruby.db, -wal and -shm all on disk, as an observed store would be."""
    directory.mkdir(parents=True, exist_ok=True)
    db = directory / "ruby.db"
    w = sqlite3.connect(db)
    w.execute("PRAGMA journal_mode=WAL")
    w.execute("PRAGMA wal_autocheckpoint=0")
    w.execute("CREATE TABLE marker(id INTEGER PRIMARY KEY, value)")
    w.commit()
    w.execute("INSERT INTO marker VALUES (7, 'current')")
    w.commit()
    assert {p.name for p in directory.iterdir()} == {"ruby.db", "ruby.db-wal", "ruby.db-shm"}
    return db, w


@pytest.fixture
def no_launch(monkeypatch):
    """Record (and refuse) every pipe or process the observer module could create."""
    calls = []
    def pipe():
        calls.append("os.pipe")
        raise AssertionError("observer created a pipe on Windows")
    def popen(*a, **kw):
        calls.append(("Popen", a))
        raise AssertionError("observer launched a process on Windows")
    monkeypatch.setattr(sqlite_observer.os, "pipe", pipe)
    monkeypatch.setattr(sqlite_observer.subprocess, "Popen", popen)
    return calls


@pytest.mark.parametrize("name", ["plain", "n\u00e4me \u65e5\u672c", "open(paren"])
def test_live_wal_store_is_refused_before_any_launch_and_left_untouched(tmp_path, no_launch, name):
    db, w = wal_store(tmp_path / name)
    try:
        before = fingerprint(tmp_path)
        for open_ in (sqlite_observer.ReadOnlyConnection, runtime_status.open_readonly):
            with pytest.raises(sqlite3.OperationalError) as exc:
                open_(db)
            assert str(exc.value) == REFUSED
        assert no_launch == []
        assert getattr(sqlite_observer._SPAWN, "command", None) is None
        assert fingerprint(tmp_path) == before
        # Nothing issued, so no exact launch is authorized for the audit fence either.
        assert not sqlite_observer.allows_audit_spawn(
            ("/usr/bin/sandbox-exec", ["/usr/bin/sandbox-exec"], None, dict(sqlite_observer._ENV)))
        # The observer holds no lock or handle: the live writer still commits.
        w.execute("UPDATE marker SET value='new' WHERE id=7")
        w.commit()
    finally:
        w.close()


def test_rollback_store_refusal_leaves_no_open_handle(tmp_path, no_launch):
    db = tmp_path / "rollback.db"
    c = sqlite3.connect(db); c.execute("CREATE TABLE t(n)"); c.execute("INSERT INTO t VALUES (42)"); c.commit(); c.close()
    before = fingerprint(tmp_path)
    with pytest.raises(sqlite3.OperationalError) as exc:
        runtime_status.open_readonly(db)
    assert str(exc.value) == REFUSED and no_launch == []
    assert fingerprint(tmp_path) == before
    db.unlink()   # WinError 32 here would mean the refused observer kept the file open
    assert list(tmp_path.iterdir()) == []


def test_consumers_report_unavailable_not_empty_data(tmp_path, no_launch):
    data = tmp_path / "workspace"
    db, w = wal_store(data)
    try:
        before = fingerprint(tmp_path)
        with pytest.raises(sqlite3.OperationalError) as exc:
            scanner.connect_ro(db)
        assert str(exc.value) == REFUSED
        out = runtime_status.snapshot(data, datetime(2026, 11, 23, 14, 0, tzinfo=timezone.utc))
        assert out["store"] == {"state": "unavailable", "code": "read_error"}
        assert out["counters"] is None and out["behavior"] == sb.behavior_unknown("provider_error")
        assert no_launch == []
        assert fingerprint(tmp_path) == before
    finally:
        w.close()


CHILD = r'''
import json, os, sqlite3, subprocess, sys
sys.path.insert(0, sys.argv[2])
from ruby.runtime_status import _read_only_audit, open_readonly
from ruby.sqlite_observer import ReadOnlyConnection
if sys.argv[3] == "audited":
    sys.addaudithook(_read_only_audit)
out = {}
for name, open_ in (("observer", ReadOnlyConnection), ("open_readonly", open_readonly)):
    try:
        open_(sys.argv[1]); out[name] = "opened"
    except sqlite3.OperationalError as exc:
        out[name] = str(exc)
if sys.argv[3] == "audited":
    for name, act in (("spawn", lambda: subprocess.run([sys.executable, "-c", "pass"])),
                      ("write", lambda: open(sys.argv[1], "r+b").close()), ("remove", lambda: os.remove(sys.argv[1]))):
        try:
            act(); out[name] = "allowed"
        except PermissionError:
            out[name] = "refused"
print(json.dumps(out, sort_keys=True))
'''


@pytest.mark.parametrize("mode", ["plain", "audited"])
def test_fresh_interpreter_refuses_and_writes_nothing(tmp_path, mode):
    """Production modules in a fresh isolated interpreter, with and without the observational audit fence."""
    db = tmp_path / "approved.db"
    c = sqlite3.connect(db); c.execute("CREATE TABLE t(n)"); c.execute("INSERT INTO t VALUES (5)"); c.commit(); c.close()
    before = fingerprint(tmp_path)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path)}
    p = subprocess.run([str(Path(sys.executable).resolve()), "-I", "-B", "-c", CHILD, str(db), str(CORE), mode],
                       env=env, capture_output=True, text=True, timeout=30)
    assert (p.returncode, p.stderr) == (0, ""), (p.returncode, p.stderr)
    expected = {"observer": REFUSED, "open_readonly": REFUSED}
    if mode == "audited":
        expected.update(spawn="refused", write="refused", remove="refused")
    assert json.loads(p.stdout) == expected
    assert fingerprint(tmp_path) == before
