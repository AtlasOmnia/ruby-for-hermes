"""W4 gatefix (runtime): restrictive requests behind a durable local fence, the STOP/HOLD consent contract in core
and the local CLI, interference-free gating, learning gates, the network disclosure and the offline ``run-once``.

Synthetic disposable workspaces only; the reply bridge is a double (or the shipped bridge facing an untrusted
state dir); nothing touches the network, a real profile or Hands."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from datetime import timedelta
from pathlib import Path

import pytest

from ruby.missions import cli, configuration as C, engine, feedback, research, service, transport, worker
from test_runtime_support import (NOW, TITLE_CANARY, Tty, enroll, local_catalog, make_ws, public_catalog, record,
                                  tree)
from test_winjoin_support import WINDOWS, child_env

CORE = Path(__file__).resolve().parents[2]
SUGGESTED = {"local_brief": "auto", "local_drafts": "auto", "deadline_check": "auto", "public_research": "off"}
NARROW = dict(SUGGESTED, local_drafts="off")


@pytest.fixture(autouse=True)
def fresh_bridge(monkeypatch):
    monkeypatch.delitem(sys.modules, C.BRIDGE_MODULE, raising=False)


class Bridge:
    """Reply-bridge double: ``ok`` is what ``invalidate`` returns (or ``"raise"``); ``pending`` (when not None)
    is the optional ``revocations_pending`` helper's answer."""

    def __init__(self, monkeypatch, ok=False, pending=None):
        self.ok, self.pending, self.calls = ok, pending, 0
        mod = types.ModuleType(C.BRIDGE_MODULE)

        def invalidate(data, *, now):
            self.calls += 1
            if self.ok == "raise":
                raise RuntimeError("detail")
            return self.ok
        mod.invalidate = invalidate
        if pending is not None:
            mod.revocations_pending = lambda data: self.pending
        monkeypatch.setitem(sys.modules, C.BRIDGE_MODULE, mod)


def cmd(data, op, payload=None, now=NOW):
    return service.command(data, op, {} if payload is None else payload, now=now)


def rev(data):
    return C.load(data)["revision"]


def _stop(data, at, n="1"):
    (data / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s" + n * 16, "at": at.isoformat(), "by": "phone",
                                           "command": "stop", "source": {}}))


def _cli(data, *args, tty=True, t=None):
    t = t or Tty(tty=tty)
    rc = cli.main(["--data-dir", str(data), *args], stdin=t, stdout=t, now=NOW)
    out = t.getvalue()
    for i in (i for i, ch in enumerate(out) if ch == "{"):
        try:
            return rc, json.loads(out[i:]), out
        except ValueError:
            continue
    raise AssertionError(out)


# ---------------------------------------------------------------- audit-runtime #1: restrictive requests

@pytest.mark.parametrize("ok", [False, "raise"])
def test_off_applies_behind_fence(tmp_path, monkeypatch, ok):
    data = make_ws(tmp_path)
    enroll(data)
    b = Bridge(monkeypatch, ok=ok)
    res = cmd(data, "configure", {"revision": rev(data), "enabled": False, "capabilities": SUGGESTED})
    assert res == {"ok": True, "revocations_pending": True}
    assert C.load(data)["enabled"] is False and C.fence_present(data)
    s = cmd(data, "summary")
    assert s["revocations_pending"] is True and s["enabled"] is False and s["gate"] == "disabled"
    assert worker.run(data, now=NOW) == {"status": "disabled"}
    before = C.load(data)                             # turning back on needs a working invalidation
    assert cmd(data, "configure", {"revision": before["revision"], "enabled": True, "capabilities": SUGGESTED}) == {
        "ok": False, "code": "invalidate_failed"}
    assert C.load(data) == before and b.calls >= 2
    b.ok = True
    assert cmd(data, "configure", {"revision": before["revision"], "enabled": True, "capabilities": SUGGESTED}) == {
        "ok": True}
    assert not C.fence_present(data) and "revocations_pending" not in cmd(data, "summary")
    assert len(worker.run(data, now=NOW)["completed"]) == 1


def test_narrowing_fence_stops_work(tmp_path, monkeypatch):
    data = make_ws(tmp_path)
    enroll(data)
    b = Bridge(monkeypatch, ok=False, pending=True)
    assert cmd(data, "configure", {"revision": rev(data), "enabled": True, "capabilities": NARROW}) == {
        "ok": True, "revocations_pending": True}
    calls = b.calls
    for _ in range(2):                                # fenced: no work, and no extra revocation while one pends
        assert worker.run(data, now=NOW) == {"status": "gated", "reason": "revocations_pending"}
    assert b.calls == calls and not (data / "missions" / "ledger.db").exists()
    assert C.gate_state(data, revision=None, now=NOW) == "revocations_pending"
    b.pending = False                                 # Hands received the earlier one; one more must succeed
    assert worker.run(data, now=NOW) == {"status": "gated", "reason": "revocations_pending"}
    assert b.calls == calls + 1 and C.fence_present(data)
    b.ok = True
    out = worker.run(data, now=NOW)                   # reconciled: the fire runs (drafts are off: nothing admitted)
    assert out["status"] == "ran" and not C.fence_present(data) and (data / "missions" / "ledger.db").exists()


def test_cancel_undo_remove_fenced(tmp_path, monkeypatch):
    data = make_ws(tmp_path)
    enroll(data, records=[record("a"), record("b"), record("c")])
    assert len(worker.run(data, now=NOW)["completed"]) == 3
    mids = [m["id"] for m in cmd(data, "summary")["missions"]]
    Bridge(monkeypatch, ok=False)
    assert cmd(data, "cancel", {"revision": rev(data), "id": mids[0]}) == {"ok": True, "revocations_pending": True}
    assert cmd(data, "undo", {"revision": rev(data), "id": mids[1]}) == {"ok": True, "revocations_pending": True}
    rc, res, out = _cli(data, "event", "remove", "--revision", str(rev(data)), "--id", "hsf:c")
    assert rc == 0 and res["revocations_pending"] is True and res["notice"] == cli.PENDING_NOTICE
    assert "not confirmed" in res["notice"] and "cancelled at" not in out.lower()
    states = {m["id"]: m["state"] for m in cmd(data, "summary")["missions"]}
    assert states[mids[0]] == "cancelled" and states[mids[1]] == "undone"
    assert worker.run(data, now=NOW) == {"status": "gated", "reason": "revocations_pending"}
    assert {m["id"]: m["state"] for m in cmd(data, "summary")["missions"]} == states    # nothing reconciled yet
    rc, res, _ = _cli(data, "disable", "--revision", str(rev(data)))
    assert rc == 0 and res["revocations_pending"] is True


def test_widening_still_refused(tmp_path, monkeypatch):
    data = make_ws(tmp_path)
    doc = enroll(data, modes=NARROW)
    Bridge(monkeypatch, ok=False)
    before = tree(data)
    for payload in ({"enabled": True, "capabilities": SUGGESTED}, {"enabled": True, "capabilities": NARROW}):
        assert cmd(data, "configure", {"revision": doc["revision"], **payload}) == {
            "ok": False, "code": "invalidate_failed"}
    with pytest.raises(C.ConfigError) as exc:
        C.put_event(data, record("new"), revision=doc["revision"], now=NOW, replace=False)
    assert exc.value.code == "invalidate_failed" and tree(data) == before and not C.fence_present(data)


def test_real_bridge_untrusted_state(tmp_path):
    """The shipped bridge refuses an untrusted (linked) state dir: Off still applies locally, fenced."""
    if WINDOWS:
        pytest.skip("directory symlinks need extra privileges on Windows")
    data = make_ws(tmp_path)
    enroll(data)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (data / C.AUTHORITY_DIR).symlink_to(elsewhere, target_is_directory=True)
    control = CORE / "scripts" / "ruby_mission_control.py"     # the real Controls adapter, in its own process
    req = {"op": "configure", "payload": {"revision": rev(data), "enabled": False, "capabilities": SUGGESTED}}
    p = subprocess.run([sys.executable, "-B", str(control), "--data-dir", str(data)], input=json.dumps(req),
                       capture_output=True, text=True, timeout=60,
                       env=child_env({"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "LANG": "C.UTF-8"}))
    assert (p.returncode, json.loads(p.stdout)) == (0, {"ok": True, "revocations_pending": True}), p.stderr
    assert C.load(data)["enabled"] is False and C.fence_present(data)
    data = make_ws(tmp_path, name="b")                # the same through the in-process service
    enroll(data)
    (data / C.AUTHORITY_DIR).symlink_to(elsewhere, target_is_directory=True)
    assert cmd(data, "configure", {"revision": rev(data), "enabled": False, "capabilities": SUGGESTED}) == {
        "ok": True, "revocations_pending": True}
    assert C.reconcile(data, now=NOW) is False and list(elsewhere.iterdir()) == []
    (data / C.AUTHORITY_DIR).unlink()
    assert C.reconcile(data, now=NOW) is True and "revocations_pending" not in cmd(data, "summary")


KILL = r"""
import os, sys, types
from datetime import datetime
sys.path.insert(0, sys.argv[1])
from ruby.missions import configuration as C
mod = types.ModuleType(C.BRIDGE_MODULE)
mod.invalidate = lambda data, *, now: False
sys.modules[C.BRIDGE_MODULE] = mod
real = C.write_private_json
def write(d, name, doc):
    real(d, name, doc)
    if name == C.FENCE:
        os._exit(9)                                   # killed after the fence, before the change is written
C.write_private_json = write
C.set_enabled(sys.argv[2], enabled=False, modes=None, revision=int(sys.argv[3]),
              now=datetime.fromisoformat(sys.argv[4]))
"""


def test_kill_after_fence_stays_fenced(tmp_path, monkeypatch):
    data = make_ws(tmp_path)
    enroll(data)
    before = C.load(data)
    p = subprocess.run([sys.executable, "-B", "-c", KILL, str(CORE), str(data), str(before["revision"]),
                        NOW.isoformat()], capture_output=True, text=True, timeout=60,
                       env=child_env({"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}))
    assert p.returncode == 9, p.stderr
    assert C.load(data) == before and C.fence_present(data)        # request lost, fence kept: still no work
    Bridge(monkeypatch, ok=False)
    assert worker.run(data, now=NOW) == {"status": "gated", "reason": "revocations_pending"}
    Bridge(monkeypatch, ok=True)
    assert len(worker.run(data, now=NOW)["completed"]) == 1 and not C.fence_present(data)


def test_bad_fence_fails_closed(tmp_path, monkeypatch):
    data = make_ws(tmp_path)
    enroll(data)
    fence = data / "missions" / "runtime" / C.FENCE
    fence.write_text("{not json")
    if not WINDOWS:
        os.chmod(fence, 0o600)
    assert C.gate_state(data, revision=None, now=NOW) == "revocations_pending"
    assert cmd(data, "summary")["revocations_pending"] is True
    if not WINDOWS:
        os.chmod(fence, 0o644)                         # unsafe fence: still a fence, never trusted as absent
        assert C.fence_present(data) and C.gate_state(data, revision=None, now=NOW) == "revocations_pending"
    Bridge(monkeypatch, ok=True)
    assert C.reconcile(data, now=NOW) is True and not os.path.lexists(fence)


def test_bridge_helper_reported(tmp_path, monkeypatch):
    data = make_ws(tmp_path)
    enroll(data)
    b = Bridge(monkeypatch, ok=True, pending=True)
    assert cmd(data, "summary")["revocations_pending"] is True       # shown, but only the local fence gates work
    b.pending = "maybe"
    assert cmd(data, "summary")["revocations_pending"] is True       # non-bool answer: fail closed
    b.pending = False
    assert "revocations_pending" not in cmd(data, "summary")


# ---------------------------------------------------------------- audit-runtime #3 / audit-controls #1: STOP, HOLD

def test_mode_save_keeps_stop(tmp_path):
    data = make_ws(tmp_path)
    enroll(data)
    _stop(data, NOW + timedelta(minutes=1))
    later = NOW + timedelta(minutes=2)
    consent = C.load(data)["consent_at"]
    for modes in (NARROW, SUGGESTED):                 # narrowing and identical saves while on
        assert cmd(data, "configure", {"revision": rev(data), "enabled": True, "capabilities": modes},
                   now=later) == {"ok": True}
        assert C.load(data)["consent_at"] == consent
        assert C.gate_state(data, revision=None, now=later) == "stopped"
    assert worker.run(data, now=later) == {"status": "gated", "reason": "stopped"}
    assert cmd(data, "configure", {"revision": rev(data), "enabled": False, "capabilities": SUGGESTED},
               now=later) == {"ok": True}
    assert cmd(data, "configure", {"revision": rev(data), "enabled": True, "capabilities": SUGGESTED},
               now=later) == {"ok": True}                # off -> on is the explicit resume
    assert C.gate_state(data, revision=None, now=later) is None


@pytest.mark.parametrize("hold", ["operator", "stop_invalid", "control_unavailable"])
def test_held_gate_blocks_enabling(tmp_path, monkeypatch, hold):
    data = make_ws(tmp_path)
    enroll(data)
    _stop(data, NOW + timedelta(minutes=1))
    assert cmd(data, "configure", {"revision": rev(data), "enabled": False, "capabilities": SUGGESTED}) == {
        "ok": True}
    stop = (data / "STOP").read_bytes()
    if hold == "operator":
        (data / "HOLD").write_text("operator hold")
    elif hold == "stop_invalid":
        (data / "STOP").write_text("{not json")
    else:
        from ruby.hands import authority
        monkeypatch.setattr(authority, "hold_state", lambda d, now: (True, "control_unavailable"))
    before = tree(data / "missions")
    later = NOW + timedelta(minutes=5)
    for modes in (SUGGESTED, NARROW):
        assert cmd(data, "configure", {"revision": rev(data), "enabled": True, "capabilities": modes},
                   now=later) == {"ok": False, "code": "missions_held"}
    rc, res, out = _cli(data, "enable", "--revision", str(rev(data)))
    assert (rc, res) == (1, {"ok": False, "code": "missions_held"}) and "type" not in out   # no challenge shown
    assert tree(data / "missions") == before
    if hold == "operator":
        (data / "HOLD").unlink()
    elif hold == "stop_invalid":
        (data / "STOP").write_bytes(stop)
    else:
        monkeypatch.undo()
    assert C.load(data)["enabled"] is False           # the refused enable left nothing behind to resume
    doc = C.set_enabled(data, enabled=True, modes=None, revision=rev(data), now=later)
    assert doc["enabled"] and C.gate_state(data, revision=None, now=later, hours=False) is None


def test_held_allows_off_and_narrow(tmp_path):
    data = make_ws(tmp_path)
    enroll(data)
    (data / "HOLD").write_text("operator hold")
    assert cmd(data, "configure", {"revision": rev(data), "enabled": True, "capabilities": NARROW}) == {"ok": True}
    assert cmd(data, "configure", {"revision": rev(data), "enabled": False, "capabilities": NARROW}) == {"ok": True}
    assert C.load(data)["capabilities"]["local_drafts"]["mode"] == "off" and not C.load(data)["enabled"]


def test_cli_enable_names_stop(tmp_path):
    data = make_ws(tmp_path)
    enroll(data, now=NOW - timedelta(minutes=10))
    stop_at = NOW - timedelta(minutes=1)
    _stop(data, stop_at)
    rc, res, out = _cli(data, "enable", "--revision", str(rev(data)), "--preset", "keep")
    assert rc == 0 and res["ok"] and f"A STOP from {stop_at.isoformat()} is on record" in out
    assert C.load(data)["consent_at"] == NOW.isoformat(timespec="seconds")
    assert C.gate_state(data, revision=None, now=NOW, hours=False) is None    # explicit CLI resume after review
    rc, res, out = _cli(data, "enable", "--revision", str(rev(data)), "--preset", "keep")
    assert rc == 0 and "A STOP from" not in out       # that STOP no longer applies: nothing to name


def test_cli_enable_stale_stop(tmp_path):
    data = make_ws(tmp_path)
    enroll(data, now=NOW - timedelta(minutes=10))
    _stop(data, NOW - timedelta(minutes=1), "1")
    doc = C.set_enabled(data, enabled=False, modes=None, revision=rev(data), now=NOW)

    class Racing(Tty):
        def readline(self, *_):                       # a new STOP lands while the code is being typed
            _stop(data, NOW + timedelta(seconds=30), "2")
            return super().readline()
    before = tree(data / "missions")
    rc, res, out = _cli(data, "enable", "--revision", str(doc["revision"]), t=Racing())
    assert "A STOP from" in out and (rc, res) == (1, {"ok": False, "code": "stop_changed"})
    assert tree(data / "missions") == before
    with pytest.raises(C.ConfigError) as exc:          # the core API enforces it too, for any client
        C.set_enabled(data, enabled=True, modes=None, revision=doc["revision"], now=NOW, stop_marker=None)
    assert exc.value.code == "stop_changed"


# ---------------------------------------------------------------- audit-runtime #5: unrelated changes

def test_unrelated_change_keeps_attempt(tmp_path, monkeypatch):
    data = make_ws(tmp_path)
    enroll(data)
    real = research.prepare

    def prepare(*a, **k):
        assert cmd(data, "reset", {"revision": rev(data)}) == {"ok": True}     # learning reset during research
        return real(*a, **k)
    monkeypatch.setattr(research, "prepare", prepare)
    out = worker.run(data, now=NOW)
    assert len(out["completed"]) == 1, out
    m = engine.status(data)["missions"][0]
    assert m["status"] == "complete" and m["attempts"] == 1


# ---------------------------------------------------------------- audit-authority learning gates

def test_learning_gates_under_stop(tmp_path):
    data = make_ws(tmp_path)
    enroll(data)
    worker.run(data, now=NOW)
    s = C.engine_settings(C.load(data))
    _stop(data, NOW + timedelta(minutes=1))
    closed = lambda: False  # noqa: E731
    assert feedback.decide_proposal(data, s, "p-" + "0" * 16, accept=True, now=NOW, gate=closed) == {
        "ok": False, "reason": "gated"}
    assert feedback.decide_proposal(data, s, "p-" + "0" * 16, accept=False, now=NOW, gate=closed)["reason"] == \
        "not_open"                                     # reject is not gated (it reached the ledger)
    assert feedback.set_learning(data, s, True, now=NOW, gate=closed) == {"ok": False, "reason": "gated"}
    assert feedback.set_learning(data, s, False, now=NOW, gate=closed)["ok"] is True
    assert cmd(data, "decide", {"revision": rev(data), "id": "p-" + "0" * 16, "accept": True}) == {
        "ok": False, "code": "gated"}
    assert cmd(data, "reset", {"revision": rev(data)}) == {"ok": True}
    rc, res, _ = _cli(data, "learning", "on", "--revision", str(rev(data)))
    assert (rc, res) == (1, {"ok": False, "code": "gated"})
    assert _cli(data, "learning", "off", "--revision", str(rev(data)))[0] == 0


# ---------------------------------------------------------------- audit-product U6: disclosure

def test_disclosure_names_metadata(tmp_path):
    data = make_ws(tmp_path)
    doc = enroll(data, catalogs=[local_catalog(), public_catalog()])
    rc, res, out = _cli(data, "disclose", "--revision", str(doc["revision"]))
    assert rc == 0 and res["ok"]
    for phrase in ("IP address", "time of each request", "exact URL", "TLS SNI", "DNS resolver",
                   f'User-Agent "{transport.USER_AGENT}"', "at most 6 reads per mission", "3 missions per day",
                   "GET https://agenda.hsf.example/2027/agenda", "GET https://people.hsf.example/2027/speakers.txt"):
        assert phrase in out, phrase
    assert C.DISCLOSURE_VERSION.endswith("/2")


# ---------------------------------------------------------------- run-once (offline setups)

def test_run_once_offline_only(tmp_path):
    data = make_ws(tmp_path)
    enroll(data)
    rc, res, _ = _cli(data, "run-once", tty=False)
    assert (rc, res) == (1, {"ok": False, "code": "not_interactive"})
    (data / "HOLD").write_text("operator hold")
    rc, res, _ = _cli(data, "run-once")
    assert rc == 1 and res["status"] == "gated" and res["reason"] == "held"
    (data / "HOLD").unlink()
    rc, res, out = _cli(data, "run-once")
    assert rc == 0 and res["ok"] and res["ready"] == 1 and len(res["completed"]) == 1
    assert TITLE_CANARY not in out and "DRAFT" not in out and "Mira" not in out
    rc, res, _ = _cli(data, "run-once")                # the ledger and caps, not the CLI, decide what runs
    assert rc == 0 and res["completed"] == [] and res["admitted"] == [] and res["ready"] == 0
    pub = make_ws(tmp_path, name="pub")
    doc = enroll(pub, catalogs=[public_catalog()], records=[record(catalog_id="cat-hsf-public")], disclose=True)
    assert doc["capabilities"]["public_research"]["mode"] == "auto"
    rc, res, _ = _cli(pub, "run-once")
    assert (rc, res) == (1, {"ok": False, "code": "public_sources_enrolled"})
    assert not (pub / "missions" / "ledger.db").exists()
