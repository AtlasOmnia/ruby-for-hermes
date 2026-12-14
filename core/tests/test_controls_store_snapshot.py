"""Ruby Controls v5 bridge store reads (re-check finding 1): every status / preview reader (Goals list / show /
revision, the WORK tripwire, Steering use and mutes, Activity) reads a private, WAL-inclusive snapshot of
``workspace/ruby.db``; the profile's database and its sidecars are never opened by SQLite, and a store that is a link
to (or a hard link of) another profile's store is refused before any reader runs.

The real entry runs as a subprocess with a synthetic ``HERMES_HOME`` (profile ``ruby``) and a disposable TMPDIR.
Synthetic data only."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys

import pytest

from conftest import REPO
from ruby import goals, store

NOW = "2026-12-12T15:00:00+00:00"
PROTECTED = "Synthetic protected subject"
WAL_GOAL = "Only in the WAL"
SIBLING_GOAL = "Only in synthetic sibling"


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "profiles" / "ruby"
    ws = h / "workspace"
    (ws / "controls").mkdir(parents=True)
    store.open_store(ws).close()
    _settle(ws)
    (ws / "controls" / "goals.json").write_text('{"schema": "ruby-goals/v1", "mode": "on"}')
    (tmp_path / "tmp").mkdir()
    return h


def _settle(ws):
    """After every writer has closed: Apple's SQLite may keep an EMPTY persistent WAL / SHM. Remove only those, so
    the fixture is a genuinely idle, sidecar-free store (never active or committed WAL data)."""
    for s in ("-wal", "-shm"):
        p = ws / ("ruby.db" + s)
        if p.exists():
            assert s == "-shm" or p.stat().st_size == 0
            p.unlink()


def call(home, cmd, payload=None):
    env = {"HERMES_HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "RUBY_NOW": NOW,
           "TMPDIR": str(home.parent.parent / "tmp")}
    p = subprocess.run([sys.executable, "-I", "-B", str(REPO / "ruby_controls_goals.py"), cmd],
                       input=json.dumps(payload or {}), capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0 and p.stderr == "", p.stderr
    return json.loads(p.stdout)


def files(d):
    """Every name in the directory, with size, mtime and content hash (the -shm bytes included)."""
    return {p.name: (p.lstat().st_size, p.lstat().st_mtime_ns,
                     hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() and not p.is_symlink() else None)
            for p in d.iterdir()}


def _write_wal(conn, title=WAL_GOAL, slug="wal-only"):
    """Committed rows that live only in the WAL while ``conn`` stays open (no checkpoint)."""
    conn.execute("PRAGMA wal_autocheckpoint = 0")
    conn.executescript(goals.DDL)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.execute("INSERT INTO goals (slug, title, category, created_at, updated_at) VALUES (?,?,?,?,?)",
                 (slug, title, "other", NOW, NOW))
    conn.execute("INSERT INTO tick_snapshots (tick_id, captured_at, records) VALUES (?,?,?)",
                 ("synthetic", NOW, json.dumps([{"lane": "work", "source": "calendar", "title": PROTECTED}])))


CUSTOM = {"action": "create", "recipe": "custom", "title": "Local", "description": "A synthetic note",
          "time": "09:00", "days": "daily"}


def _readers(home):
    """Every status / preview reader of the store, through the real entry: name -> (cmd, payload)."""
    return {
        "status": ("status", {}),
        "goals_show": ("goals_show", {"goal": "wal-only"}),
        "goals_preview_protected": ("goals_preview", {"op": {"op": "create", "title": PROTECTED, "category": "other"}}),
        "goals_preview_ok": ("goals_preview", {"op": {"op": "create", "title": "Walk more", "category": "health"}}),
        "steering_preview_protected": ("steering_preview", {"text": f"Never mention {PROTECTED}."}),
        "steering_preview_ok": ("steering_preview", {"text": "Keep check-ins short."}),
        "ideas_preview_protected": ("ideas_preview", {"op": {**CUSTOM, "description": PROTECTED},
                                                      "base_revision": "r0"}),
    }


@pytest.mark.parametrize("writer", ["live", "crashed"])
def test_committed_wal_is_read_through_a_private_snapshot_and_never_touched(home, tmp_path, writer):
    ws = home / "workspace"
    if writer == "live":   # a writer holds the store open: WAL + SHM exist, the rows are not checkpointed
        conn = store.connect(store.db_path(ws))
        _write_wal(conn)
    else:                  # crash-like: DB + committed WAL, no SHM, no writer
        src = tmp_path / "src"
        conn = store.open_store(src)
        _write_wal(conn)
        for name in ("ruby.db", "ruby.db-wal"):
            shutil.copyfile(src / name, ws / name)
    try:
        assert (ws / "ruby.db-wal").stat().st_size > 0
        assert ((ws / "ruby.db-shm").exists()) == (writer == "live")
        before = files(ws)
        got = {}
        for name, (cmd, payload) in _readers(home).items():
            got[name] = call(home, cmd, payload)
            assert files(ws) == before, f"{name} touched the store"
            assert not list((tmp_path / "tmp").iterdir()), f"{name} left a private snapshot behind"
    finally:
        conn.close()
    st = got["status"]
    assert st["ok"] and [g["title"] for g in st["goals"]["goals"]] == [WAL_GOAL]   # the WAL-only row is read
    assert st["steering"]["mutes"]["ok"] and st["activity"]["ticks"]["ok"]
    assert got["goals_show"]["ok"] and got["goals_show"]["goal"]["title"] == WAL_GOAL
    for name in ("goals_preview_protected", "steering_preview_protected", "ideas_preview_protected"):
        assert got[name] == {"ok": False, "code": "work_content"}, (name, got[name])   # protected text in the WAL
    assert got["goals_preview_ok"]["ok"] and got["steering_preview_ok"]["ok"]


def test_idle_store_stays_sidecar_free(home, tmp_path):
    ws = home / "workspace"
    c = store.connect(store.db_path(ws))
    c.executescript(goals.DDL)
    c.execute("INSERT INTO goals (slug, title, category, created_at, updated_at) VALUES (?,?,?,?,?)",
              ("wal-only", WAL_GOAL, "other", NOW, NOW))
    c.close()
    _settle(ws)
    before = files(ws)
    assert set(before) == {"ruby.db", "controls"}
    for name, (cmd, payload) in _readers(home).items():
        res = call(home, cmd, payload)
        assert files(ws) == before, f"{name} touched the idle store: {sorted(set(files(ws)) - set(before))}"
        assert not list((tmp_path / "tmp").iterdir())
        if name == "status":
            assert res["ok"] and res["goals"]["goals"][0]["title"] == WAL_GOAL
        elif name.endswith("_ok"):
            assert res["ok"], (name, res)


def _sibling(tmp_path):
    """Another profile's store with its own goal and a committed WAL, held open by its writer."""
    d = tmp_path / "profiles" / "other" / "workspace"
    conn = store.open_store(d)
    _write_wal(conn, title=SIBLING_GOAL, slug="other")
    return d, conn


ALL = (("status", {}), ("goals_show", {"goal": "other"}),
       ("goals_preview", {"op": {"op": "create", "title": PROTECTED, "category": "other"}}),
       ("goals_save", {"op": {"op": "create", "title": "Walk", "category": "health"}, "digest": "0" * 64,
                       "base_revision": 0}),
       ("steering_preview", {"text": PROTECTED}), ("steering_save", {"text": "x", "digest": "0", "base_sha": None}),
       ("ideas_preview", {"op": CUSTOM, "base_revision": "r0"}),
       ("ideas_save", {"op": CUSTOM, "base_revision": "r0", "digest": "0" * 64}))


@pytest.mark.parametrize("link", ["db-symlink", "wal-symlink", "shm-symlink", "journal-symlink", "db-hardlink"])
def test_store_links_to_a_sibling_are_refused_before_any_read(home, tmp_path, link):
    ws = home / "workspace"
    sib, conn = _sibling(tmp_path)
    try:
        kind, which = link.split("-")
        name = {"db": "ruby.db", "wal": "ruby.db-wal", "shm": "ruby.db-shm", "journal": "ruby.db-journal"}[kind]
        target = sib / name
        if kind == "journal":
            target.write_bytes(b"")
        (ws / name).unlink(missing_ok=True)
        if which == "symlink":
            (ws / name).symlink_to(target)
        else:
            os.link(target, ws / name)
        sib_before, ws_before = files(sib), files(ws)
        for cmd, payload in ALL:
            res = call(home, cmd, payload)
            assert res == {"ok": False, "code": "unsafe_path"}, (link, cmd, res)
            assert files(sib) == sib_before and files(ws) == ws_before, (link, cmd)
            assert SIBLING_GOAL not in json.dumps(res)
    finally:
        conn.close()


# ---------------------------------------------------------------- the snapshot itself (in process)

@pytest.fixture
def bridge(monkeypatch, tmp_path):
    import ruby_controls_goals as b
    (tmp_path / "tmp").mkdir(exist_ok=True)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    yield b
    b._drop_snapshots()


def test_a_link_swapped_in_after_the_lstat_fence_is_still_refused(home, tmp_path, bridge):
    ws = home / "workspace"
    sib, conn = _sibling(tmp_path)
    try:
        assert bridge._db_paths_ok(ws)            # the fence passed; then the store is replaced by a link
        (ws / "ruby.db").unlink()
        (ws / "ruby.db").symlink_to(sib / "ruby.db")
        before = files(sib)
        with pytest.raises(bridge.Refusal) as e:
            bridge._snapshot(ws)                  # O_NOFOLLOW opens: never the sibling's bytes
        assert e.value.code == "unsafe_path" and files(sib) == before
        (ws / "ruby.db").unlink()
    finally:
        conn.close()
    real = tmp_path / "elsewhere"
    real.mkdir()
    shutil.move(str(ws), str(real / "workspace"))
    ws.symlink_to(real / "workspace")             # the workspace directory itself swapped for a link
    with pytest.raises(bridge.Refusal) as e:
        bridge._snapshot(ws)
    assert e.value.code == "unsafe_path"


def test_snapshot_is_query_only_private_and_unlinked(home, tmp_path, bridge):
    ws = home / "workspace"
    w = store.connect(store.db_path(ws))
    _write_wal(w)
    try:
        before = files(ws)
        snap = bridge._snapshot(ws)
        assert not list((tmp_path / "tmp").iterdir())      # the private copy is already unlinked
        assert snap.execute("SELECT title FROM goals").fetchall()[0]["title"] == WAL_GOAL
        with pytest.raises(sqlite3.OperationalError):
            snap.execute("INSERT INTO goals (slug, title, category, created_at, updated_at) VALUES "
                         "('x', 'x', 'other', 'a', 'b')")
        snap.close()
        assert files(ws) == before
    finally:
        w.close()


def test_a_store_changing_during_the_copy_is_retried_then_refused(home, tmp_path, bridge, monkeypatch):
    ws = home / "workspace"
    w = store.connect(store.db_path(ws))
    _write_wal(w)
    real_copy, n = bridge._copy, {"i": 0}

    def busy_copy(src, name, dst, want, *, disturb=lambda: True):
        real_copy(src, name, dst, want)
        if name == "ruby.db-wal" and disturb():
            n["i"] += 1     # a real commit by Ruby's writer while the snapshot is taken
            w.execute("INSERT INTO goals (slug, title, category, created_at, updated_at) VALUES (?,?,?,?,?)",
                      (f"g{n['i']}", f"Goal {n['i']}", "other", NOW, NOW))
    try:
        monkeypatch.setattr(bridge, "_copy", busy_copy)
        with pytest.raises(bridge.Refusal) as e:
            bridge._snapshot(ws)
        assert e.value.code == "store_busy" and n["i"] == bridge.SNAPSHOT_TRIES
        assert not list((tmp_path / "tmp").iterdir())
        # disturbed once: the retry takes a consistent snapshot that includes the newer commit
        monkeypatch.setattr(bridge, "_copy", lambda *a: busy_copy(*a, disturb=lambda: n["i"] < 4))
        snap = bridge._snapshot(ws)
        assert {r[0] for r in snap.execute("SELECT slug FROM goals")} == {"wal-only", "g1", "g2", "g3", "g4"}
        snap.close()
    finally:
        w.close()


def test_journal_or_orphan_sidecars_are_refused_not_read_around(home, tmp_path, bridge):
    ws = home / "workspace"
    (ws / "ruby.db-journal").write_bytes(b"")
    with pytest.raises(bridge.Refusal) as e:
        bridge._snapshot(ws)
    assert e.value.code == "store_busy"
    assert call(home, "status") == {"ok": False, "code": "store_busy"}
    (ws / "ruby.db-journal").unlink()
    (ws / "ruby.db").unlink()
    (ws / "ruby.db-wal").write_bytes(b"")
    with pytest.raises(bridge.Refusal) as e:
        bridge._snapshot(ws)
    assert e.value.code == "store_busy"
    (ws / "ruby.db-wal").unlink()
    assert bridge._snapshot(ws) is None                    # no store at all: the readers' no_store answers
    st = call(home, "status")
    assert st["ok"] and st["goals"]["code"] == "no_store" and st["steering"]["mutes"]["code"] == "no_store"
    assert not (ws / "ruby.db").exists() and not list((tmp_path / "tmp").iterdir())


def test_status_does_not_adopt_an_outside_notes_edit(home):
    """Status is a read: an outside GOAL.md edit is reported, never written back into the store by the dashboard."""
    ws = home / "workspace"
    pv = call(home, "goals_preview", {"op": {"op": "create", "title": "Read books", "category": "interests"}})
    assert call(home, "goals_save", {"op": pv["normalized"], "digest": pv["digest"],
                                     "base_revision": pv["revision"]})["ok"]
    page = next((ws / "goals").rglob("GOAL.md"))
    page.write_text(page.read_text() + "\nedited outside\n")
    _settle(ws)
    before = files(ws)
    for _ in range(2):
        g = call(home, "status")["goals"]["goals"][0]
        assert g["notes_changed_outside"] is True
        assert call(home, "goals_show", {"goal": g["slug"]})["goal"]["notes_changed_outside"] is True
    assert files(ws) == before
