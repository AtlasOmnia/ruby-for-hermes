"""W4 storage4: context expiry at rest (audit3 F4) and deleted-item replay (audit3 F5).

Drives the real standalone CLI ``ruby_context.py`` as a subprocess, plus :mod:`ruby.context_store` in-process only to
build large synthetic states (tombstone bounds). Synthetic payloads only: no network, no Hermes state, no real data.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from child_env import child_env, privacy_gaps

REPO = Path(__file__).resolve().parents[1]
CLI = REPO / "ruby_context.py"
T0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
SECRET = "STORAGE4-SYNTHETIC-PRIVATE-PHRASE"

sys.path.insert(0, str(REPO))
from ruby import context_store as cs  # noqa: E402
from ruby import paths as rpaths  # noqa: E402
from ruby import win_io  # noqa: E402  (flock on POSIX, LockFileEx on Windows)


def _doc(ident="c1", text=SECRET, observed=T0, expires=T0 + timedelta(days=1), source="notes", kind="commitment"):
    return {"schema": "ruby-context/v1", "source": source, "id": ident, "kind": kind, "text": text,
            "observed_at": observed.isoformat(), "expires_at": expires.isoformat()}


def _raw(doc) -> bytes:
    return json.dumps(doc).encode("utf-8")


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "workspace"
    d.mkdir(mode=0o700)
    (tmp_path / "home").mkdir()
    (tmp_path / "tmp").mkdir()
    return d


def _env(ws: Path, now) -> dict:
    root = ws.parent
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root / "home"), "TMPDIR": str(root / "tmp"), "RUBY_NO_NETWORK": "1",
           "PYTHONDONTWRITEBYTECODE": "1", "RUBY_DATA": str(ws)}
    if now is not None:
        env["RUBY_NOW"] = now if isinstance(now, str) else now.isoformat()
    return child_env(env)


def cli(ws, *args, stdin=b"", now=T0):
    p = subprocess.run([sys.executable, "-I", "-B", str(CLI), *args], input=stdin, capture_output=True,
                       env=_env(ws, now), timeout=60)
    assert p.stderr == b""
    return json.loads(p.stdout.decode("ascii")), p.returncode


def ok(ws, *args, **kw) -> dict:
    doc, rc = cli(ws, *args, **kw)
    assert rc == 0 and doc["ok"] is True, doc
    return doc


def refused(ws, code, *args, **kw) -> None:
    doc, rc = cli(ws, *args, **kw)
    assert rc == 1 and doc == {"ok": False, "code": code}, doc


def _on(ws, *sources, now=T0):
    ok(ws, "enable", now=now)
    for s in sources:
        ok(ws, "allow", "--source", s, now=now)


def _imp(ws, doc, now=T0):
    return cli(ws, "import", "--source", doc["source"], stdin=_raw(doc), now=now)[0]


def _state_bytes(ws) -> bytes:
    return (ws / "context" / "state.json").read_bytes()


def _fingerprint(ws):
    st = os.stat(ws / "context" / "state.json")
    return st.st_ino, st.st_mtime_ns, st.st_size, sorted(os.listdir(ws / "context"))


# ---------- F4: expired text does not stay at rest after a read ----------

READS = {"status": ("status",), "list": ("list",), "suggest": ("suggest",),
         "preview": ("preview", "--source", "notes", "--id", "c1")}


@pytest.mark.parametrize("cmd", sorted(READS))
def test_each_read_command_purges_expired_text_and_feedback_at_rest(ws, cmd):
    _on(ws, "notes")
    assert _imp(ws, _doc())["result"] == "stored"
    assert _imp(ws, _doc(ident="keep", text="kept synthetic note", expires=T0 + timedelta(days=9)))["result"] == "stored"
    ok(ws, "feedback", "--source", "notes", "--id", "c1", "--label", "useful")
    after = T0 + timedelta(days=2)
    doc, rc = cli(ws, *READS[cmd], now=after)
    if cmd == "preview":
        assert rc == 1 and doc == {"ok": False, "code": "not_found"}
    else:
        assert rc == 0
    raw = _state_bytes(ws)
    assert SECRET.encode() not in raw and b"notes/c1" not in raw
    state = json.loads(raw)
    assert list(state["items"]) == ["notes/keep"] and state["feedback"] == {}
    assert privacy_gaps(ws / "context" / "state.json", 0o600) == []
    assert sorted(os.listdir(ws / "context")) == [".lock", "state.json"]   # atomic rename: no temp file left


def test_expired_text_is_purged_even_while_disabled(ws):
    _on(ws, "notes")
    _imp(ws, _doc())
    ok(ws, "disable")
    assert ok(ws, "status", now=T0 + timedelta(days=2)) == {"ok": True, "enabled": False, "sources": ["notes"],
                                                            "items": 0, "limit": 500}
    assert SECRET.encode() not in _state_bytes(ws)
    refused(ws, "context_off", "list", now=T0 + timedelta(days=2))


def test_reads_on_an_absent_store_create_nothing(ws):
    for argv in READS.values():
        cli(ws, *argv, now=T0 + timedelta(days=2))
    for argv in (("disable",), ("purge",), ("revoke", "--source", "notes"), ("delete", "--source", "notes", "--id", "c1")):
        ok(ws, *argv)
    assert list(ws.iterdir()) == []
    gone = ws.parent / "missing"
    assert cli(gone, "status")[0] == {"ok": False, "code": "no_workspace"} and not gone.exists()


@pytest.mark.parametrize("enabled", [True, False])
def test_reads_write_nothing_when_nothing_has_expired(ws, enabled):
    _on(ws, "notes")
    _imp(ws, _doc(expires=T0 + timedelta(days=9)))
    if not enabled:
        ok(ws, "disable")
        before = _fingerprint(ws)
        ok(ws, "disable")                                            # already off: no rewrite
        assert _fingerprint(ws) == before
    before = _fingerprint(ws)
    for argv in READS.values():
        cli(ws, *argv, now=T0 + timedelta(days=1))
    ok(ws, "purge", now=T0 + timedelta(days=1))                      # nothing to drop: no rewrite either
    assert _fingerprint(ws) == before


def _hold_shared(ws):
    fd = win_io.open_file(ws / "context" / ".lock", os.O_RDWR)
    win_io.lock(fd, exclusive=False, blocking=True)
    return fd


def _release(fd):
    win_io.unlock(fd)
    os.close(fd)


def test_cleanup_on_read_takes_the_exclusive_lock(ws):
    _on(ws, "notes")
    _imp(ws, _doc())
    fd = _hold_shared(ws)                                            # a concurrent reader is inside the store
    try:
        p = subprocess.Popen([sys.executable, "-I", "-B", str(CLI), "status"], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=_env(ws, T0 + timedelta(days=2)))
        time.sleep(1.5)
        assert p.poll() is None, "cleanup must wait for the exclusive lock, not purge under a shared one"
        assert SECRET.encode() in _state_bytes(ws)
    finally:
        _release(fd)
    out, err = p.communicate(timeout=60)
    assert err == b"" and json.loads(out)["items"] == 0
    assert SECRET.encode() not in _state_bytes(ws)


def test_read_without_anything_expired_stays_shared(ws):
    _on(ws, "notes")
    _imp(ws, _doc(expires=T0 + timedelta(days=9)))
    fd = _hold_shared(ws)
    try:
        assert ok(ws, "status", now=T0 + timedelta(days=1))["items"] == 1   # does not block on a shared holder
    finally:
        _release(fd)


# ---------- F5: a deleted item is not silently re-imported ----------

def test_deleted_item_stays_deleted_after_its_own_expiry_and_on_replay(ws):
    _on(ws, "notes")
    _imp(ws, _doc(ident="c2", expires=T0 + timedelta(days=1)))
    assert ok(ws, "delete", "--source", "notes", "--id", "c2")["result"] == "deleted"
    raw = _state_bytes(ws)
    assert SECRET.encode() not in raw and b'"c2"' not in raw and b"notes/c2" not in raw   # no payload or id at rest
    refused(ws, "deleted", "import", "--source", "notes", stdin=_raw(_doc(ident="c2", expires=T0 + timedelta(days=1))))
    later = T0 + timedelta(days=1, hours=1)                                    # the deleted item's own expiry passed
    refused(ws, "invalid_payload:expired", "import", "--source", "notes",
            stdin=_raw(_doc(ident="c2", expires=T0 + timedelta(days=1))), now=later)   # stale replay of the old copy
    for extra in (timedelta(days=7), timedelta(days=60), timedelta(days=400)):         # rolling export re-emits it
        refused(ws, "deleted", "import", "--source", "notes",
                stdin=_raw(_doc(ident="c2", observed=later, expires=later + extra)), now=later + extra / 2)
    assert ok(ws, "status", now=later + timedelta(days=300))["items"] == 0
    refused(ws, "deleted", "import", "--source", "notes",
            stdin=_raw(_doc(ident="c2", observed=later + timedelta(days=300), expires=later + timedelta(days=301))),
            now=later + timedelta(days=300))


def test_deleted_conversation_summary_is_not_reimported_after_expiry(ws):
    _on(ws, "hermes-export")
    exp = {"schema": "ruby-conversation-summary/v1", "source": "hermes-export", "conversation_id": "20261201_a",
           "summary": SECRET, "started_at": (T0 - timedelta(hours=2)).isoformat(),
           "ended_at": (T0 - timedelta(hours=1)).isoformat(), "turns": 3, "expires_at": (T0 + timedelta(hours=2)).isoformat()}
    ok(ws, "import-conversation", "--source", "hermes-export", stdin=_raw(exp))
    ok(ws, "delete", "--source", "hermes-export", "--id", "conv:20261201_a")
    later = T0 + timedelta(days=1)
    exp.update(ended_at=later.isoformat(), started_at=(later - timedelta(hours=1)).isoformat(),
               expires_at=(later + timedelta(days=7)).isoformat())
    refused(ws, "deleted", "import-conversation", "--source", "hermes-export", stdin=_raw(exp), now=later)


def test_stale_replay_of_an_older_observation_is_refused(ws):
    _on(ws, "notes")
    _imp(ws, _doc(text="first synthetic version", observed=T0 - timedelta(hours=2)))
    assert _imp(ws, _doc(text="second synthetic version", observed=T0 - timedelta(hours=1)))["result"] == "replaced"
    refused(ws, "stale", "import", "--source", "notes",
            stdin=_raw(_doc(text="first synthetic version", observed=T0 - timedelta(hours=2))))


def test_revocation_clears_tombstones_and_sources_stay_isolated(ws):
    _on(ws, "notes", "chat")
    for src in ("notes", "chat"):
        _imp(ws, _doc(ident="same", source=src, text=f"{src} synthetic"))
    ok(ws, "delete", "--source", "notes", "--id", "same")
    assert [i["ref"] for i in ok(ws, "list")["items"]] == ["chat/same"]        # the other source's item is untouched
    ok(ws, "delete", "--source", "chat", "--id", "same")
    ok(ws, "revoke", "--source", "notes")
    later = T0 + timedelta(days=3)
    refused(ws, "deleted", "import", "--source", "chat",                       # revoking notes keeps chat's tombstone
            stdin=_raw(_doc(ident="same", source="chat", observed=later, expires=later + timedelta(days=1))), now=later)
    refused(ws, "source_not_allowed", "import", "--source", "notes",
            stdin=_raw(_doc(ident="same", observed=later, expires=later + timedelta(days=1))), now=later)
    ok(ws, "allow", "--source", "notes", now=later)                           # explicit re-allow starts clean
    assert _imp(ws, _doc(ident="same", observed=later, expires=later + timedelta(days=1)), now=later)["result"] == "stored"
    assert "notes" not in json.loads(_state_bytes(ws))["tombstones"]


def test_disable_hides_but_keeps_while_delete_removes(ws):
    _on(ws, "notes")
    _imp(ws, _doc(expires=T0 + timedelta(days=9)))
    ok(ws, "disable")
    refused(ws, "context_off", "preview", "--source", "notes", "--id", "c1")
    assert SECRET.encode() in _state_bytes(ws)                                  # disable is not removal
    ok(ws, "enable")
    assert ok(ws, "preview", "--source", "notes", "--id", "c1")["item"]["text"] == SECRET
    ok(ws, "disable")
    assert ok(ws, "delete", "--source", "notes", "--id", "c1")["result"] == "deleted"   # removal works while off
    assert SECRET.encode() not in _state_bytes(ws)
    ok(ws, "enable")
    refused(ws, "deleted", "import", "--source", "notes", stdin=_raw(_doc(expires=T0 + timedelta(days=9))))


# ---------- tombstone bounds ----------

def _fill(ws, n_tombs, *, keep=True):
    """Build a state with ``n_tombs`` notes tombstones (plus a live ``notes/keep``) through the real store functions."""
    st = cs.empty_state()
    st["enabled"] = True
    cs.allow(st, "notes")
    cs.allow(st, "chat")
    if keep:
        cs.import_payload(st, _raw(_doc(ident="keep", expires=T0 + timedelta(days=9))), source="notes", now=T0)
    for i in range(n_tombs):
        cs.import_payload(st, _raw(_doc(ident=f"d{i}", text="synthetic")), source="notes", now=T0)
        assert cs.delete(st, "notes", f"d{i}", T0) == "deleted"
    with cs.Store(ws, create=True, write=True) as store:
        store.state = st
        store.save()


def test_tombstones_are_bounded_and_a_full_set_fails_closed_until_revoke(ws):
    cap = cs.MAX_TOMBSTONES
    assert cap == 4 * cs.MAX_ITEMS
    _fill(ws, cap)
    assert len(json.loads(_state_bytes(ws))["tombstones"]["notes"]) == cap
    t1 = T0 + timedelta(days=1)                                                 # live item stays importable/deletable
    assert _imp(ws, _doc(ident="keep", text="updated synthetic", observed=t1, expires=T0 + timedelta(days=9)),
                now=t1)["result"] == "replaced"
    assert ok(ws, "delete", "--source", "notes", "--id", "keep", now=t1)["result"] == "deleted"
    raw = _state_bytes(ws)
    assert b"updated synthetic" not in raw and len(json.loads(raw)["tombstones"]["notes"]) == cap   # never above the cap
    later = T0 + timedelta(days=30)                                             # long after every deleted item expired
    refused(ws, "deleted", "import", "--source", "notes",
            stdin=_raw(_doc(ident="d0", observed=later, expires=later + timedelta(days=1))), now=later)
    refused(ws, "deleted", "import", "--source", "notes",
            stdin=_raw(_doc(ident=f"d{cap - 1}", observed=later, expires=later + timedelta(days=1))), now=later)
    refused(ws, "tombstones_full", "import", "--source", "notes",                # a new id cannot be told apart from
            stdin=_raw(_doc(ident="new", observed=later, expires=later + timedelta(days=1))), now=later)   # an untracked one
    refused(ws, "tombstones_full", "import", "--source", "notes",                # untracked deletion stays blocked
            stdin=_raw(_doc(ident="keep", observed=later, expires=later + timedelta(days=1))), now=later)
    assert _imp(ws, _doc(ident="new", source="chat", observed=later, expires=later + timedelta(days=1)),
                now=later)["result"] == "stored"                                 # other sources are unaffected
    ok(ws, "revoke", "--source", "notes", now=later)
    ok(ws, "allow", "--source", "notes", now=later)
    assert _imp(ws, _doc(ident="keep", observed=later, expires=later + timedelta(days=1)), now=later)["result"] == "stored"


def test_a_state_above_the_tombstone_cap_is_refused_as_corrupt(ws):
    _fill(ws, 2, keep=False)
    state = json.loads(_state_bytes(ws))
    state["tombstones"]["notes"] = {f"{i:064x}": T0.isoformat() for i in range(cs.MAX_TOMBSTONES + 1)}
    path = ws / "context" / "state.json"
    path.write_text(json.dumps(state))
    assert cli(ws, "status")[0] == {"ok": False, "code": "store_corrupt"}


# ---------- archived uninstall scope ----------

def test_uninstall_archive_is_outside_expiry_and_revocation(ws, tmp_path):
    assert "context" in rpaths.STATE_NAMES                                      # uninstall archives the whole dir
    _on(ws, "notes")
    _imp(ws, _doc(expires=T0 + timedelta(days=1)))
    archive = tmp_path / "archive" / "removed-x"
    archive.mkdir(parents=True, mode=0o700)
    os.rename(ws / "context", archive / "context")                              # what uninstall's move does
    before = (archive / "context" / "state.json").read_bytes()
    later = T0 + timedelta(days=2)
    assert ok(ws, "status", now=later) == {"ok": True, "enabled": False, "sources": [], "items": 0, "limit": 500}
    assert ok(ws, "revoke", "--source", "notes", now=later) == {"ok": True, "removed": 0, "sources": []}
    assert list(ws.iterdir()) == []                                             # the live workspace stays empty
    assert (archive / "context" / "state.json").read_bytes() == before and SECRET.encode() in before


# ---------- production clock seam ----------

def test_without_ruby_now_the_wall_clock_expires_items_at_rest(ws):
    wall = datetime.now(timezone.utc)
    past = wall - timedelta(days=2)
    st = cs.empty_state()
    st["enabled"] = True
    cs.allow(st, "notes")
    cs.import_payload(st, _raw(_doc(observed=past - timedelta(hours=1), expires=wall - timedelta(days=1))),
                      source="notes", now=past)
    with cs.Store(ws, create=True, write=True) as store:
        store.state = st
        store.save()
    refused(ws, "bad_clock", "status", now="2026-12-01T10:00:00")              # a naive test clock is refused
    assert SECRET.encode() in _state_bytes(ws)                                  # ... and changes nothing
    assert ok(ws, "status", now=None)["items"] == 0                             # production: wall clock, no RUBY_NOW
    assert SECRET.encode() not in _state_bytes(ws)
    refused(ws, "not_found", "preview", "--source", "notes", "--id", "c1", now=past)   # an old clock cannot revive it
