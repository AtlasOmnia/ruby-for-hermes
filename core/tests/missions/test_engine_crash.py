"""Crash, concurrency, clock and fencing behaviour (criterion 03) with real processes killed at each commit."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import pytest

from ruby.missions import engine, store
from test_engine_support import CORE, NOW, Prep, event, listed, make_data, missions, rows, run, settings

MISSIONS_TESTS = Path(__file__).resolve().parent

CHILD = r"""
import json, os, sys, time
from datetime import datetime
from pathlib import Path
import test_engine_support as s
from ruby.missions import engine

mode, target, data, counter, now = sys.argv[1], sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4]), \
    datetime.fromisoformat(sys.argv[5])
hook = None
if mode == "crash":
    def cp(name):
        if name == target:
            os._exit(137)                       # no finally, no lease release, no rollback hooks
    engine._checkpoint = cp
else:
    started, go = counter.with_suffix(".started"), counter.with_suffix(".go")
    def hook(ev, gate):
        started.write_text("1")
        for _ in range(800):
            if go.exists():
                return
            time.sleep(0.025)
out = s.run(data, s.settings(), [s.event()], now=now, prepare=s.Prep(counter=counter, hook=hook))
print(json.dumps(out))
"""


def child(mode, target, data, counter, now=NOW, wait=True):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = os.pathsep.join([str(CORE), str(MISSIONS_TESTS)])
    args = [sys.executable, "-B", "-c", CHILD, mode, target, str(data), str(counter), now.isoformat()]
    p = subprocess.Popen(args, cwd=str(CORE), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if not wait:
        return p
    out, err = p.communicate(timeout=60)
    return p.returncode, out, err


def calls(counter: Path) -> int:
    return len(counter.read_text().splitlines()) if counter.exists() else 0


POINTS = ["lease", "reconciled", "admitted", "claimed", "prepared", "staged", "written", "verified", "listed"]


@pytest.mark.parametrize("point", POINTS)
def test_kill_at_each_commit_then_restart_completes_exactly_once(tmp_path, point):
    data = make_data(tmp_path)
    counter = tmp_path / "prepare-calls.txt"
    code, out, err = child("crash", point, data, counter)
    assert code == 137, (out, err)
    crashed_calls = calls(counter)
    files_after_crash = {p.name: p.read_bytes() for p in (data / "missions" / "artifacts").iterdir()}

    prep = Prep(counter=counter)
    assert run(data, settings(), [event()], now=NOW + timedelta(seconds=30), prepare=prep) == {"status": "busy"}
    assert prep.calls == []                                        # the dead owner's lease is still live

    out = run(data, settings(), [event()], now=NOW + timedelta(minutes=2), prepare=prep)
    assert out["status"] == "ran", out
    (m,) = missions(data)
    assert m["status"] == "complete" and m["listed"] == 1 and m["attempts"] <= 2
    assert calls(counter) <= 2 and crashed_calls <= 1
    s = settings()
    names = []
    for a in listed(data):
        got = engine.read_artifact(data, s, a["id"], now=NOW + timedelta(minutes=2))
        assert got["ok"], got
        names.append(a["name"])
    assert names == ["brief", "comparison", "intro1", "intro2"]
    for name, content in files_after_crash.items():               # nothing written before the kill was clobbered
        assert (data / "missions" / "artifacts" / name).read_bytes() == content
    fences = rows(data, "SELECT fence FROM worker_lease")[0]["fence"]
    assert fences == 2                                             # one takeover, monotonic fence

    before = calls(counter)
    out = run(data, settings(), [event()], now=NOW + timedelta(minutes=12), prepare=prep)
    assert out["admitted"] == out["completed"] == [] and calls(counter) == before


def test_two_processes_one_owner(tmp_path):
    data = make_data(tmp_path)
    counter = tmp_path / "calls.txt"
    proc = child("hold", "-", data, counter, wait=False)
    started = counter.with_suffix(".started")
    for _ in range(400):
        if started.exists():
            break
        time.sleep(0.025)
    assert started.exists(), proc.stderr.read() if proc.poll() is not None else "child did not start"
    prep = Prep()
    assert run(data, settings(), [event()], now=NOW + timedelta(seconds=5), prepare=prep) == {"status": "busy"}
    assert engine.status(data)["lease"]["held"] is True and prep.calls == []
    counter.with_suffix(".go").write_text("1")
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 0, err
    assert len(json.loads(out)["completed"]) == 1
    assert [m["status"] for m in missions(data)] == ["complete"] and calls(counter) == 1
    assert engine.status(data)["lease"]["held"] is False


def test_clock_jump_forward_takes_over_and_backward_is_refused(tmp_path):
    data = make_data(tmp_path)
    counter = tmp_path / "calls.txt"
    code, _, _ = child("crash", "prepared", data, counter)
    assert code == 137
    out = run(data, settings(), [event()], now=NOW + timedelta(hours=3), prepare=Prep())
    assert len(out["completed"]) == 1
    prep = Prep()
    assert run(data, settings(), [event()], now=NOW + timedelta(hours=2), prepare=prep) == \
        {"status": "refused", "reason": "clock_regressed"}
    assert run(data, settings(), [event()], now=NOW + timedelta(hours=2, minutes=56), prepare=prep)["status"] == "ran"
    assert prep.calls == []


def _steal(data):
    conn = sqlite3.connect(str(Path(data) / "missions" / "ledger.db"), isolation_level=None)
    try:
        conn.execute("UPDATE worker_lease SET owner = 'other-worker', fence = fence + 1, expires_at = ? WHERE slot = 1",
                     ("2026-12-15T14:01:30.000000Z",))
    finally:
        conn.close()


def test_stale_worker_cannot_commit_after_takeover_during_prepare(tmp_path):
    data = make_data(tmp_path)
    seen = []

    def hook(ev, gate):
        _steal(data)
        seen.append(gate())
    out = run(data, settings(), [event()], prepare=Prep(hook=hook))
    assert seen == [False] and out["completed"] == []
    (m,) = missions(data)
    assert m["status"] == "running"                                # the stale owner changed nothing
    assert rows(data, "SELECT * FROM artifacts") == []
    assert rows(data, "SELECT owner FROM worker_lease")[0]["owner"] == "other-worker"
    out = run(data, settings(), [event()], now=NOW + timedelta(minutes=5), prepare=Prep())
    assert len(out["completed"]) == 1


def test_takeover_after_staging_rejects_stale_commit_and_successor_adopts_verified_files(tmp_path, monkeypatch):
    data = make_data(tmp_path)

    def cp(name):
        if name == "staged":
            _steal(data)
    monkeypatch.setattr(engine, "_checkpoint", cp)
    prep = Prep()
    out = run(data, settings(), [event()], prepare=prep)
    assert out["status"] == "fence_lost" and listed(data) == []
    assert missions(data)[0]["status"] == "running"
    monkeypatch.setattr(engine, "_checkpoint", lambda name: None)
    out = run(data, settings(), [event()], now=NOW + timedelta(minutes=5), prepare=prep)
    assert len(out["completed"]) == 1 and len(prep.calls) == 1     # receipts re-read, no blind re-preparation
    assert [h["reason"] for h in engine.inspect(data, out["completed"][0])["history"]][-2:] == ["recovered",
                                                                                               "verified"]


def test_lease_expiry_bounds_a_hung_worker(tmp_path):
    data = make_data(tmp_path)
    code, _, _ = child("crash", "claimed", data, tmp_path / "c.txt")
    assert code == 137
    lease = rows(data, "SELECT * FROM worker_lease")[0]
    assert lease["owner"] and lease["expires_at"] == store.ts(NOW + timedelta(seconds=90))   # 30 s budget + margin
    assert run(data, settings(), [event()], now=NOW + timedelta(seconds=89), prepare=Prep()) == {"status": "busy"}
    assert run(data, settings(), [event()], now=NOW + timedelta(seconds=91), prepare=Prep())["status"] == "ran"
