"""Issue #21 follow-ups for the session scan's read of a Hermes store. Invented stores only.

- The two store-wide checks before the read (the newest message old enough to read, and sessions with restricted
  content) look only at messages above the watermark (phoebsie's patch). A restricted row below the watermark still
  leaves its whole session out.
- A WAL store that nothing has open (no ``-shm``, no WAL content beside it) is ``wal_idle``, not ``db_error``.
- An observer read that runs past its time or work bounds is ``observer_timeout`` (the scan reports ``read_timeout``),
  not ``observer_unavailable``/``db_error``.
- A scan's first read of a store (no watermark yet) runs with three times the observer's bounds.
"""
from __future__ import annotations

import hashlib
import os
import signal
import sqlite3
import stat
import subprocess
import time
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import et
from observer_probe import NOT_OBSERVED, OBSERVED
from session_fixtures import db_for, make_root
from ruby import scanner
from ruby import sqlite_observer as observer

NOW = et(2026, 12, 1, 9, 0)
H = timedelta(hours=1)
OBSERVER = pytest.mark.skipif(not OBSERVED, reason=NOT_OBSERVED)
# About 17 VM instructions per generated row (SQLite 3.53): 2,000,000 rows is ~34 million instructions, over the
# normal bound (20 million) and inside the first-read bound (60 million).
COUNT_ROWS = "WITH RECURSIVE c(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM c WHERE x < 2000000) SELECT count(*) FROM c"


def scfg(root):
    return scanner.parse_config({"schema": "ruby-scan/v1", "hermes_root": str(root)})


def default_store(cfg):
    return next(s for s in cfg["stores"] if s["profile"] == "default")


def read(root, watermark=None):
    cfg = scfg(root)
    return scanner.read_store(default_store(cfg), watermark, NOW, cfg)


def texts(ex):
    return [m["text"] for m in ex["messages"]]


def fingerprint(directory: Path) -> dict:
    out = {}
    for p in sorted(directory.iterdir()):
        st = os.lstat(p)
        out[p.name] = (stat.S_IFMT(st.st_mode), st.st_size,
                       hashlib.sha256(p.read_bytes()).hexdigest() if stat.S_ISREG(st.st_mode) else None)
    return out


# ---------- the two store-wide checks look only above the watermark ----------

RESTRICTED = [("display_metadata", '{"data_use":["no_training"]}'), ("display_metadata", "{bad"),
              ("data_use", "zero_retention")]


def restricted_store(root, column, value, wal=False):
    """A restricted session whose restricted row is BELOW the watermark and whose new messages are above it."""
    db = db_for(root, "default")
    if wal:
        db.conn.execute("PRAGMA journal_mode = WAL")
        db.conn.execute("PRAGMA wal_autocheckpoint = 0")
    db.conn.execute(f"ALTER TABLE messages ADD COLUMN {column} TEXT")
    old, new = NOW - 30 * H, NOW - 2 * H
    blocked, clean = db.session(started=old), db.session(started=old)
    db.msg(blocked, "user", "invented restricted ask", old)
    db.msg(blocked, "tool", "invented restricted source", old, active=0, **{column: value})
    mark = db.msg(clean, "user", "invented old visible", old)
    db.msg(blocked, "user", "invented new restricted follow-up", new)
    db.msg(blocked, "assistant", "invented new restricted reply", new)
    db.msg(clean, "user", "invented new visible", new)
    return db, mark


@pytest.mark.parametrize("column,value", RESTRICTED)
def test_restricted_row_below_the_watermark_still_leaves_the_whole_session_out(tmp_path, column, value):
    root = make_root(tmp_path)
    db, mark = restricted_store(root, column, value)
    db.close()
    assert texts(read(root, mark)) == ["invented new visible"]
    assert texts(read(root)) == ["invented old visible", "invented new visible"]


@OBSERVER
@pytest.mark.parametrize("column,value", RESTRICTED[:1])
def test_restricted_row_below_the_watermark_is_left_out_through_the_observer(tmp_path, column, value):
    root = make_root(tmp_path)
    db, mark = restricted_store(root, column, value, wal=True)
    try:
        assert scanner.is_wal_store(root / "state.db") and Path(f"{root / 'state.db'}-shm").exists()
        before = fingerprint(root)
        ex = read(root, mark)
        assert ex["error"] is None and texts(ex) == ["invented new visible"]
        assert fingerprint(root) == before
    finally:
        db.close()


def history_store(root, old_rows):
    """Hermes' message indexes, ``old_rows`` messages in old sessions below the watermark, five new ones above it."""
    db = db_for(root, "default")
    db.conn.execute("ALTER TABLE messages ADD COLUMN display_metadata TEXT")
    db.conn.execute("CREATE INDEX idx_messages_session ON messages(session_id, timestamp)")
    db.conn.execute("CREATE INDEX idx_messages_session_id ON messages(session_id, id)")
    old = (NOW - 3 * 24 * H).timestamp()
    db.conn.execute("BEGIN")
    db.conn.executemany("INSERT INTO sessions(id, source, started_at, chat_type, profile_name) "
                        "VALUES (?, 'tui', ?, 'dm', 'default')", [(f"old{i}", old) for i in range(old_rows // 10)])
    db.conn.executemany("INSERT INTO messages(session_id, role, content, timestamp, display_metadata) "
                        "VALUES (?, 'user', ?, ?, ?)",
                        [(f"old{i // 10}", f"invented old message {i}", old + i,
                          '{"data_use":["no_training"]}' if i % 997 == 0 else None) for i in range(old_rows)])
    db.conn.execute("COMMIT")
    mark = db.conn.execute("SELECT max(id) FROM messages").fetchone()[0]
    s = db.session(started=NOW - 2 * H)
    for k in range(5):
        db.msg(s, "user", f"invented new message {k}", NOW - 2 * H)
    db.close()
    return mark


def counted_read(root, mark, monkeypatch):
    """SQLite VM work (in units of 100 instructions) of one read above ``mark``."""
    count = [0]
    real = scanner.connect_ro

    def counting(path, *a, **kw):
        conn = real(path, *a, **kw)
        conn.set_progress_handler(lambda: count.__setitem__(0, count[0] + 1), 100)
        return conn

    monkeypatch.setattr(scanner, "connect_ro", counting)
    ex = read(root, mark)
    assert ex["error"] is None and texts(ex) == [f"invented new message {k}" for k in range(5)]
    return count[0]


def test_read_work_follows_the_new_messages_not_the_store_size(tmp_path, monkeypatch):
    work = {}
    for name, rows in (("small", 2000), ("large", 40000)):
        root = make_root(tmp_path / name)
        work[name] = counted_read(root, history_store(root, rows), monkeypatch)
    small, large = work["small"], work["large"]
    # 20 times the history; the read must stay about the same size (the base reads every row: ~20 times the work).
    assert large <= small * 1.5 + 20, (small, large)


# ---------- an idle WAL store has its own code ----------

def idle_wal_store(root):
    db = db_for(root, "default")
    db.conn.execute("PRAGMA journal_mode = WAL")
    s = db.session(started=NOW - 3 * H)
    db.msg(s, "user", "invented idle question", NOW - 3 * H)
    db.close()
    path = root / "state.db"
    for side in (Path(f"{path}-wal"), Path(f"{path}-shm")):
        if side.exists():  # an empty persistent WAL may survive on Apple SQLite; no writer is open
            side.unlink()
    assert path.read_bytes()[18:20] == b"\x02\x02"
    return path


@pytest.mark.parametrize("empty_wal", [False, True])
def test_idle_wal_store_is_its_own_refusal_and_creates_nothing(tmp_path, empty_wal):
    root = make_root(tmp_path)
    path = idle_wal_store(root)
    if empty_wal:
        Path(f"{path}-wal").write_bytes(b"")
    before = fingerprint(root)
    ex = read(root)
    assert (ex["error"], ex["messages"], ex["high_water"]) == ("wal_idle", [], None)
    assert fingerprint(root) == before


def test_wal_with_content_but_no_shm_is_still_a_read_error(tmp_path):
    """Not idle: a WAL with frames and no -shm (a copy, or a writer that crashed) keeps ``db_error``."""
    root = make_root(tmp_path)
    path = idle_wal_store(root)
    Path(f"{path}-wal").write_bytes(b"\x37\x7f\x06\x82" + b"\0" * 28)
    ex = read(root)
    assert (ex["error"], ex["messages"]) == ("db_error", [])


def test_rollback_store_is_not_idle_wal(tmp_path):
    root = make_root(tmp_path)
    db = db_for(root, "default")
    s = db.session(started=NOW - 3 * H)
    db.msg(s, "user", "invented rollback question", NOW - 3 * H)
    db.close()
    ex = read(root)
    assert ex["error"] is None and texts(ex) == ["invented rollback question"]


# ---------- running out of time is its own code ----------

def live_wal(root):
    db = db_for(root, "default")
    db.conn.execute("PRAGMA journal_mode = WAL")
    db.conn.execute("PRAGMA wal_autocheckpoint = 0")
    s = db.session(started=NOW - 3 * H)
    db.msg(s, "user", "invented wal question", NOW - 3 * H)
    return db


@OBSERVER
def test_open_past_the_deadline_is_observer_timeout(tmp_path, monkeypatch):
    db = live_wal(make_root(tmp_path))
    try:
        monkeypatch.setattr(observer, "_LIFETIME", -1.0)
        with pytest.raises(sqlite3.OperationalError, match="^observer_timeout$"):
            observer.ReadOnlyConnection(db.path)
    finally:
        db.close()


@OBSERVER
def test_statement_past_the_deadline_is_observer_timeout(tmp_path):
    db = live_wal(make_root(tmp_path))
    try:
        c = observer.ReadOnlyConnection(db.path)
        c._deadline = time.monotonic() - 1
        with pytest.raises(sqlite3.OperationalError, match="^observer_timeout$"):
            c.execute("SELECT count(*) FROM messages")
        c.close()
    finally:
        db.close()


@OBSERVER
def test_statement_over_the_instruction_bound_is_observer_timeout(tmp_path):
    db = live_wal(make_root(tmp_path))
    try:
        c = observer.ReadOnlyConnection(db.path)
        with pytest.raises(sqlite3.OperationalError, match="^observer_timeout$"):
            c.execute(COUNT_ROWS)
        c.close()
    finally:
        db.close()


@OBSERVER
@pytest.mark.parametrize("sig,code", [("SIGXCPU", "observer_timeout"), ("SIGALRM", "observer_timeout"),
                                      ("SIGTERM", "observer_unavailable")])     # names: Windows has neither of the first two
def test_worker_stopped_by_its_cpu_or_wall_bound_is_observer_timeout(tmp_path, sig, code):
    """The worker's own bounds (RLIMIT_CPU sends SIGXCPU, signal.alarm sends SIGALRM) end it by signal; any other
    end stays unavailable."""
    db = live_wal(make_root(tmp_path))
    try:
        c = observer.ReadOnlyConnection(db.path)
        os.kill(c._process.pid, getattr(signal, sig))
        c._process.wait(timeout=5)
        with pytest.raises(sqlite3.OperationalError, match=f"^{code}$"):
            c.execute("SELECT count(*) FROM messages")
    finally:
        db.close()


@OBSERVER
def test_ordinary_read_error_is_unchanged(tmp_path):
    db = live_wal(make_root(tmp_path))
    try:
        c = observer.ReadOnlyConnection(db.path)
        try:
            with pytest.raises(sqlite3.DatabaseError, match="^observer_read_error$") as info:
                c.execute("SELECT * FROM no_such_table")
            assert not isinstance(info.value, sqlite3.OperationalError)
            assert c.execute("SELECT count(*) FROM messages").fetchone()[0] == 1
        finally:
            c.close()
    finally:
        db.close()


@OBSERVER
def test_scan_reports_a_read_past_the_deadline_as_read_timeout(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    db = live_wal(root)
    try:
        before = fingerprint(root)
        monkeypatch.setattr(observer, "_LIFETIME", -1.0)
        ex = read(root)
        assert (ex["error"], ex["messages"], ex["high_water"]) == ("read_timeout", [], None)
        assert fingerprint(root) == before
    finally:
        db.close()


# ---------- a first read gets three times the bounds ----------

@OBSERVER
def test_first_read_bounds_are_three_times_larger_and_still_bounded(tmp_path):
    db = live_wal(make_root(tmp_path))
    try:
        c = observer.ReadOnlyConnection(db.path, long_read=True)
        try:
            assert 14 < c._deadline - time.monotonic() <= 15
            assert c.execute(COUNT_ROWS).fetchone()[0] == 2000000
        finally:
            c.close()
        c = observer.ReadOnlyConnection(db.path, long_read=True)
        try:  # still bounded: three times the count is over three times the bound
            with pytest.raises(sqlite3.OperationalError, match="^observer_timeout$"):
                c.execute(COUNT_ROWS.replace("2000000", "6000000"))
        finally:
            c.close()
        c = observer.ReadOnlyConnection(db.path)
        try:
            assert 4 < c._deadline - time.monotonic() <= 5
        finally:
            c.close()
    finally:
        db.close()


@OBSERVER
@pytest.mark.parametrize("scale", ["2", "30", "x"])
def test_worker_refuses_any_other_bound(tmp_path, scale):
    db = live_wal(make_root(tmp_path))
    try:
        command = observer._command(db.path, long_read=True)
        assert command[-1] == "3" and observer._command(db.path)[-1] == "1"
        command[-1] = scale
        before = fingerprint(db.path.parent)
        p = subprocess.run(command, env=dict(observer._ENV), input=b"go\n", capture_output=True, timeout=10)
        assert p.returncode != 0 and b'"ready"' not in p.stdout
        assert fingerprint(db.path.parent) == before
    finally:
        db.close()


@OBSERVER
def test_scan_first_read_uses_the_long_bounds_and_later_reads_the_normal_ones(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    db = live_wal(root)
    seen = []
    real = scanner.ReadOnlyConnection

    def spy(path, **kw):
        seen.append(kw.get("long_read", False))
        return real(path, **kw)

    monkeypatch.setattr(scanner, "ReadOnlyConnection", spy)
    try:
        first = read(root)
        assert first["error"] is None and texts(first) == ["invented wal question"]
        assert seen and all(seen), seen
        seen.clear()
        later = read(root, first["high_water"])
        assert later["error"] is None and later["messages"] == []
        assert seen and not any(seen), seen
    finally:
        db.close()
