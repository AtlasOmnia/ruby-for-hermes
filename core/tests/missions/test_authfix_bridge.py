"""authfix: the bridge's revocation interface for the runtime lane.

``invalidate(data, *, now) -> bool`` is unchanged (False whenever it cannot prove Hands got the revocation or that
nothing was ever published). ``revocations_pending(data) -> bool`` is new: True while a recorded revocation has not
reached Hands' area, False when nothing is pending or the issuer state is absent, True (fail closed) when the state
cannot be read safely. It never creates, migrates, repairs or publishes anything. Offline, synthetic only.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
from datetime import timedelta

import pytest

from test_reply_support import T0, ReplyWorld

from ruby import mission_bridge as mb, mission_issuer as mi


@pytest.fixture
def w(tmp_path, monkeypatch):
    return ReplyWorld(tmp_path, monkeypatch)


def _snapshot(path):
    out = {}
    if path.is_dir():
        for p in sorted(path.rglob("*")):
            st = os.lstat(p)
            out[str(p.relative_to(path))] = (st.st_mode, st.st_size, p.read_bytes() if p.is_file() else None)
    return out


def test_absent_state_is_not_pending_and_creates_nothing(w):
    assert mb.revocations_pending(w.data) is False
    assert not (w.data / mb.STATE).exists()
    (w.data / mb.STATE).mkdir(mode=0o700)                             # a bare directory: no ledger, nothing pending
    assert mb.revocations_pending(w.data) is False
    assert list((w.data / mb.STATE).iterdir()) == []


def test_pending_follows_publication_without_side_effects(w):
    mid, view = w.ready_offer()
    assert w.approve(view)["state"] == "published"
    assert mb.revocations_pending(w.data) is False
    moved = w.root / "missions" / "revocations"
    aside = w.root / "missions" / "revocations-away"
    moved.rename(aside)                                               # Hands' area unreachable
    assert mb.invalidate(w.data, now=T0 + timedelta(minutes=5)) is False      # published before: cannot prove
    before = _snapshot(w.data / mb.STATE)
    assert mb.revocations_pending(w.data) is True
    assert mb.revocations_pending(w.data) is True
    assert _snapshot(w.data / mb.STATE) == before                     # pure read: nothing written or tightened
    aside.rename(moved)
    assert mb.revocations_pending(w.data) is True                     # still pending until someone flushes
    mb.sync(w.data, now=T0 + timedelta(minutes=6))
    assert mb.revocations_pending(w.data) is False
    assert mb.invalidate(w.data, now=T0 + timedelta(minutes=7)) is True


def test_unreadable_or_unsafe_state_is_pending_fail_closed(w, tmp_path, monkeypatch):
    w.enroll()
    d = w.data / mb.STATE
    led = d / mi._LEDGER
    assert mb.revocations_pending(w.data) is False
    if os.name != "nt":                                               # Windows: the DACL case is in test_reply_undo
        os.chmod(led, 0o644)                                          # loose mode: refused, never tightened here
        assert mb.revocations_pending(w.data) is True
        assert (os.stat(led).st_mode & 0o777) == 0o644
        os.chmod(led, 0o600)
        assert mb.revocations_pending(w.data) is False
    shutil.copy(led, tmp_path / "copy.db")
    led.write_bytes(b"not a database at all" * 10)
    assert mb.revocations_pending(w.data) is True
    shutil.copy(tmp_path / "copy.db", led)
    conn = sqlite3.connect(led)
    conn.execute("PRAGMA user_version=99")                            # a newer schema than this code knows
    conn.commit()
    conn.close()
    assert mb.revocations_pending(w.data) is True
    other = ReplyWorld(tmp_path / "x", monkeypatch)
    real = tmp_path / "elsewhere"
    real.mkdir(mode=0o700)
    (other.data / mb.STATE).symlink_to(real, target_is_directory=True)
    assert mb.revocations_pending(other.data) is True                 # never read through a link
