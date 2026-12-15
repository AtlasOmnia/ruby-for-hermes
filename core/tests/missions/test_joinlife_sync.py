"""lifecyclejoin: the trusted Ruby-side ``mission_bridge.sync`` wiring (``ruby.tick.mission_sync``, run by every
``[ruby] Tick`` fire before the hours gate) and the preparation worker's isolation from Hands.

* Not enrolled: the tick reads nothing and creates nothing.
* A published request whose occurrence moved without the runtime's ``invalidate`` is revoked by the next tick, and
  Hands then refuses it with zero provider access.
* An accepted but unpublished approval is resumed only under fresh open gates (not under HOLD, not outside the
  user's hours) and exactly once.
* A revocation that missed Hands is flushed even on a closed-gate (outside hours) fire: deny-only always runs.
* The mission worker's import closure has no Hands queue, issuer, bridge, sender or grant path.
Synthetic offline world (``test_reply_support.ReplyWorld``); no socket.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import timedelta

import pytest

from test_engine_support import CORE, NOW
from test_reply_support import T0, ReplyWorld

from ruby import controls, mission_bridge as mb, mission_issuer as mi, paths, tick

NIGHT = NOW - timedelta(hours=6)                       # Tue 03:00 ET: outside the default hours


@pytest.fixture
def w(tmp_path, monkeypatch):
    return ReplyWorld(tmp_path, monkeypatch)


def _published(w):
    _, view = w.ready_offer()
    assert w.approve(view)["state"] == "published"
    return view, w.request_of(view["offer_id"])


def test_not_enrolled_tick_sync_reads_and_creates_nothing(w):
    before = sorted(p.name for p in w.data.iterdir())
    assert tick.mission_sync(w.data, T0) == {"state": "absent"}
    assert sorted(p.name for p in w.data.iterdir()) == before and not (w.data / mb.STATE).exists()


def test_tick_revokes_a_moved_occurrence_the_runtime_never_invalidated(w):
    view, rid = _published(w)
    w.mission(revision=2)                              # moved behind the bridge's back: no invalidate() call
    assert controls.tick_gate(w.data, T0 + timedelta(minutes=5))
    tick.run(now=T0 + timedelta(minutes=5))            # the real tick entry
    w.run_hands(T0 + timedelta(minutes=6))
    assert w.provider.calls == []                      # no read, no write
    resp = w.response(rid)
    assert resp["status"] == "refused" and resp["code"] in ("mission:stale_generation", "mission:revoked"), resp


def test_accepted_offer_is_resumed_only_under_open_gates_and_once(w, monkeypatch):
    _, view = w.ready_offer()
    real = mi.publish

    def unavailable(*a, **k):
        raise mi.IssuerError("hands_unavailable")
    monkeypatch.setattr(mi, "publish", unavailable)
    out = w.approve(view)
    assert out["state"] == "accepted" and out["code"] == "hands_unavailable", out
    monkeypatch.setattr(mi, "publish", real)
    assert w.incoming() == [] and w.grants() == []

    paths.hold_path(w.data).write_text("held for the test\n")
    s = tick.mission_sync(w.data, T0 + timedelta(minutes=3))
    assert s["state"] == "deny_only" and s["reason"] == "held", s
    paths.hold_path(w.data).unlink()
    s = tick.mission_sync(w.data, NIGHT + timedelta(days=1))
    assert s["state"] == "deny_only" and s["reason"] == "outside_hours", s
    assert w.incoming() == [] and w.grants() == []    # nothing reached Hands while a gate was closed

    s = tick.mission_sync(w.data, T0 + timedelta(minutes=4))
    assert s["state"] == "synced" and s["published"] == 1 and s["ok"], s
    rid = w.request_of(view["offer_id"])
    assert w.incoming() == [f"{rid}.json"]
    w.run_hands(T0 + timedelta(minutes=5))
    assert len(w.provider.posts()) == 1
    s = tick.mission_sync(w.data, T0 + timedelta(minutes=6))
    assert s["published"] == 0 and s["revoked"] == 0
    w.run_hands(T0 + timedelta(minutes=7))
    assert len(w.provider.posts()) == 1


def test_stop_voids_accepted_offer_before_tick_recovery(w, monkeypatch):
    from ruby import phone
    from test_reply_support import CHAT, USER
    _, view = w.ready_offer()
    def unavailable(*a, **k):
        raise mi.IssuerError("hands_unavailable")
    with monkeypatch.context() as m:
        m.setattr(mi, "publish", unavailable)
        assert w.approve(view)["state"] == "accepted"
    phone.write_stop(w.data, command="stop", now=T0 + timedelta(minutes=3),
                     source={"chat_id": CHAT, "message_id": "959", "user_id": USER})
    for minutes in (4, 5):
        result = tick.mission_sync(w.data, T0 + timedelta(minutes=minutes))
        assert result["state"] == "synced" and result["published"] == 0
        assert w.incoming() == [] and w.grants() == []


def test_a_revocation_that_missed_hands_is_flushed_even_outside_hours(w):
    view, rid = _published(w)
    rev = w.root / "missions" / "revocations"
    os.rename(rev, w.root / "missions" / "revocations-away")
    assert mb.invalidate(w.data, now=T0 + timedelta(minutes=3)) is False     # latched here, not at Hands
    os.rename(w.root / "missions" / "revocations-away", rev)
    led = mi.open_ledger(w.data / mb.STATE)
    try:
        assert mi.pending_revocations(led) == 1
    finally:
        led.close()
    s = tick.mission_sync(w.data, NIGHT + timedelta(days=1))
    assert s == {"state": "deny_only", "reason": "outside_hours", "ok": True, "revocations_pending": 0}, s
    w.run_hands(T0 + timedelta(minutes=10))
    assert w.provider.calls == [] and w.response(rid)["code"] == "mission:revoked"


def test_preparation_worker_has_no_path_to_hands_or_the_issuer(tmp_path):
    probe = (
        "import sys, json; sys.path.insert(0, sys.argv[1]);"
        "from pathlib import Path; from datetime import datetime, timezone;"
        "import ruby.missions.worker as w;"
        "out = w.run(Path(sys.argv[2]), now=datetime(2026, 12, 15, 14, 30, tzinfo=timezone.utc));"
        "mods = sorted(n for n in sys.modules if n == 'ruby' or n.startswith('ruby.'));"
        "print(json.dumps({'out': out, 'mods': mods}))")
    data = tmp_path / "workspace"
    data.mkdir(mode=0o700)
    r = subprocess.run([sys.executable, "-I", "-B", "-c", probe, str(CORE), str(data)], capture_output=True,
                       text=True, timeout=60, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8"})
    assert r.returncode == 0, r.stderr
    doc = json.loads(r.stdout)
    assert doc["out"] == {"status": "disabled"} and list(data.iterdir()) == []
    forbidden = {"ruby.mission_bridge", "ruby.mission_issuer", "ruby.issuer", "ruby.acting", "ruby.sender",
                 "ruby.feedback", "ruby.tick"}
    assert not forbidden & set(doc["mods"]), doc["mods"]
    assert not [m for m in doc["mods"] if m.startswith("ruby.hands")], doc["mods"]
