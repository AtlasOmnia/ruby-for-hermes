"""W4 controlsfix: Missions follow Ruby's actual gate, through the real host app.

* ``held`` (enabling refused) comes from Ruby's gate when it reports a hold, and otherwise from the HOLD / STOP
  markers read with Ruby's own rule: an expired user Pause no longer holds; an operator, malformed, naive-time or
  unreadable HOLD does. The REAL adapter proves the expired Pause reads as running and a STOP is resumed only by
  Off (saved) then On (saved), the STOP named in that review.
* Optional ``revocations_pending``: passed through only as ``true``, in the summary and in an op's reply.
* Checkout diagnostics: CRLF line endings and group-writable checkouts get their own codes (still refused).
* No test clock reaches the adapter.
Invented data only; nothing is scheduled and nothing leaves the machine.
"""
from __future__ import annotations

import json
import subprocess
import time
from datetime import datetime, timedelta, timezone

import pytest

from conftest import RUBY_HOME
from test_backend_missions import (MODE, ON, STATE, WS, _calls, _commit, _intent, _ops, _seed, _state,  # noqa: F401
                                   core)
from test_backend_missions_trust import CAND, PY, _marker, markers, real_core  # noqa: F401 (fixtures)

NOW = datetime.now(timezone.utc)
PAST, FUTURE = (NOW - timedelta(hours=1)).isoformat(timespec="seconds"), "2099-01-01T00:00:00+00:00"


def _hold(**doc):
    _marker("HOLD", json.dumps({"v": 1, "by": "ui", "command": "pause_1h", "set_at": PAST, **doc}))


# ---------- held: Ruby's gate, or the markers by Ruby's own rule ----------

@pytest.mark.parametrize("case,held", [
    ("expired_ui", False), ("expired_phone_z", False), ("future", True), ("no_expiry", True),
    ("operator_past", True), ("naive_time", True), ("bad_json", True), ("v2", True), ("dir", True),
])
def test_hold_marker_is_read_with_ruby_s_expiry_rule(host, core, markers, case, held):
    client, auth = host
    _seed(enabled=False)
    if case == "expired_ui":
        _hold(expires_at=PAST)
    elif case == "expired_phone_z":
        _hold(by="phone", expires_at=PAST.replace("+00:00", "Z"))
    elif case == "future":
        _hold(expires_at=FUTURE)
    elif case == "no_expiry":
        _hold()
    elif case == "operator_past":
        _hold(by="operator", expires_at=PAST)
    elif case == "naive_time":
        _hold(expires_at=PAST.replace("+00:00", ""))
    elif case == "bad_json":
        _marker("HOLD", "{not json")
    elif case == "v2":
        _hold(v=2, expires_at=PAST)
    elif case == "dir":
        (WS / "HOLD").mkdir()
    ms = _state(client, auth)["missions"]
    assert ms["hold"] is True and ms["held"] is held
    r = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": ON})
    if held:
        assert r.status_code == 409 and r.json() == {"ok": False, "code": "missions_held"}
    else:
        assert r.status_code == 200 and r.json()["effects"][0] == "Turn Missions on.", r.text
        assert _commit(client, auth, r.json()).json() == {"ok": True, "op": "configure"}


@pytest.mark.parametrize("mode", ["gate_held", "gate_stop_invalid", "gate_control_unavailable"])
def test_ruby_s_gate_hold_wins_without_any_marker(host, core, mode):
    client, auth = host
    _seed()
    MODE.write_text(mode)
    ms = _state(client, auth)["missions"]
    assert ms["hold"] is False and ms["held"] is True
    r = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": {**ON, "local_brief": "off"}})
    assert r.status_code == 409 and r.json()["code"] == "missions_held"


def test_malformed_stop_holds_like_ruby_s_stop_invalid(host, core, markers):
    client, auth = host
    _seed(enabled=False)
    _marker("STOP", '{"v": 1, "stop_id": "s0123", "at": "2026-12-15T08:00:00+00:00"}')
    ms = _state(client, auth)["missions"]
    assert ms["stop"] is True and ms["held"] is True
    assert _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": ON}).json()["code"] \
        == "missions_held"


def test_a_hold_that_changes_after_the_review_voids_it(host, core, markers):
    client, auth = host
    _seed(enabled=False)
    _hold(expires_at=PAST)
    it = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": ON}).json()
    _hold(expires_at=PAST, command="pause")            # still expired, but not the marker that was reviewed
    r = _commit(client, auth, it)
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    it = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": ON}).json()
    _hold(expires_at=FUTURE)                           # a new Pause: refused, and the nonce is used up
    assert _commit(client, auth, it).json()["code"] == "missions_held"
    (WS / "HOLD").unlink()
    assert _commit(client, auth, it).json()["code"] == "intent_invalid"
    assert "configure" not in _ops()


# ---------- STOP: Off then On; a STOP on record is named in the enabling review ----------

def test_stop_on_record_named_when_turning_on_from_off_with_a_gate_report(host, core, markers):
    client, auth = host
    _seed(enabled=False)
    MODE.write_text("gate_disabled")
    _marker("STOP")
    fx = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": ON}).json()["effects"]
    assert fx[0] == "Turn Missions on."
    assert "A STOP is on record. Turning Missions on is your fresh consent from now: that STOP no longer pauses " \
           "Missions." in fx


def test_stop_without_a_gate_report_refuses_saves_with_missions_on(host, core, markers):
    client, auth = host
    _seed()                                            # on, older adapter: no gate field
    _marker("STOP")
    r = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": {**ON, "local_brief": "off"}})
    assert r.status_code == 409 and r.json()["code"] == "missions_stopped"
    assert _intent(client, auth, "configure", {"revision": 3, "enabled": False, "capabilities": ON}).status_code == 200


def test_open_gate_with_an_older_stop_allows_mode_changes_without_a_consent_line(host, core, markers):
    client, auth = host
    _seed()
    MODE.write_text("gate_open")                       # Ruby: the STOP is older than the consent
    _marker("STOP")
    it = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": {**ON, "local_brief": "off"}})
    assert it.status_code == 200, it.text
    assert not any("STOP" in x for x in it.json()["effects"]), "a mode save is not consent"


def test_every_configure_review_says_hands_approvals_are_withdrawn(host, core):
    client, auth = host
    _seed()
    fx = _intent(client, auth, "configure", {"revision": 3, "enabled": False, "capabilities": ON}).json()["effects"]
    assert any(x.startswith("Ruby first withdraws the mission approvals it has handed to Hands") and
               "never reports anything outside this computer as cancelled" in x for x in fx)
    fx = _intent(client, auth, "cancel", {"revision": 3, "id": "m-1"}).json()["effects"]
    assert len(fx) == 3 and "after a cancel Ruby cannot offer to undo it" in fx[2]


# ---------- revocations_pending ----------

def test_revocations_pending_in_summary_and_reply(host, core):
    client, auth = host
    _seed()
    MODE.write_text("pending")
    assert _state(client, auth)["missions"]["revocations_pending"] is True
    it = _intent(client, auth, "cancel", {"revision": 3, "id": "m-1"}).json()
    assert _commit(client, auth, it).json() == {"ok": True, "op": "cancel", "revocations_pending": True}
    MODE.write_text("pending_odd")                     # an odd value in a reply still means: not confirmed
    it = _intent(client, auth, "cancel", {"revision": 4, "id": "m-3"}).json()
    assert _commit(client, auth, it).json() == {"ok": True, "op": "cancel", "revocations_pending": True}


@pytest.mark.parametrize("mode,shown", [("pending_false", None), ("", None), ("pending_bad", "bad")])
def test_revocations_pending_absent_false_or_malformed(host, core, mode, shown):
    client, auth = host
    _seed()
    if mode:
        MODE.write_text(mode)
    ms = _state(client, auth)["missions"]
    if shown == "bad":
        assert ms == {"ok": False, "code": "mission_bad_reply"}
    else:
        assert ms["ok"] is True and "revocations_pending" not in ms
        it = _intent(client, auth, "reset", {"revision": 3}).json()
        assert _commit(client, auth, it).json() == {"ok": True, "op": "reset"}


# ---------- no test clock ----------

def test_no_test_clock_reaches_the_mission_adapter(host, core, monkeypatch):
    client, auth = host
    monkeypatch.setenv("RUBY_NOW", "2020-01-01T00:00:00+00:00")
    _state(client, auth)
    [call] = _calls()
    assert "RUBY_NOW" not in call["env"]


# ---------- checkout diagnostics (still refused) ----------

@pytest.mark.parametrize("case,code", [("crlf", "crlf_checkout"), ("crlf_and_edited", "contract_mismatch"),
                                       ("crlf_entry", "crlf_checkout"), ("other_writable_file", "checkout_group_writable"),
                                       ("group_writable_root", "checkout_group_writable"),
                                       ("group_writable_entry", "checkout_group_writable")])
def test_checkout_diagnostics(host, real_core, case, code):
    client, auth = host
    target = real_core / "ruby" / "missions" / "policy.py"
    entry = real_core / "scripts" / "ruby_mission_control.py"
    if case == "crlf":
        target.write_bytes(target.read_bytes().replace(b"\n", b"\r\n"))
    elif case == "crlf_and_edited":
        target.write_bytes(target.read_bytes().replace(b"\n", b"\r\n") + b"# edited\r\n")
    elif case == "crlf_entry":
        entry.write_bytes(entry.read_bytes().replace(b"\n", b"\r\n"))
    elif case == "other_writable_file":
        target.chmod(0o646)
    elif case == "group_writable_root":
        real_core.chmod(0o775)
    elif case == "group_writable_entry":
        entry.chmod(0o664)
    try:
        ms = _state(client, auth)["missions"]
        assert ms == {"ok": False, "code": code}
        assert str(real_core) not in json.dumps(ms)
    finally:
        real_core.chmod(0o755)


# ---------- the REAL adapter: expired Pause, HOLD, STOP -> Off -> On ----------

_RUBY = r"""
import json, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
core, data, step = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(core))
from ruby.missions import configuration as C
from ruby import phone
now = datetime.now(timezone.utc)
caps = {"local_brief": "auto", "local_drafts": "off", "deadline_check": "auto", "public_research": "off"}
if step == "setup":
    C.setup(data, {"lanes": ["business"], "cleanup_consent": False}, revision=0, now=now - timedelta(minutes=10))
    C.set_enabled(data, enabled=True, modes=caps, revision=1, now=now - timedelta(minutes=9))
elif step == "expired_hold":
    assert phone.write_phone_hold(data, command="pause", now=now - timedelta(hours=2),
                                  expires_at=now - timedelta(hours=1), source={})
elif step == "hold":
    assert phone.write_phone_hold(data, command="pause", now=now, expires_at=now + timedelta(hours=1), source={})
elif step == "stop":
    assert phone.lift_phone_hold(data, now=now) == "lifted"
    phone.write_stop(data, command="stop", now=now, source={})
print(json.dumps({"ok": True}))
"""


@pytest.fixture
def real_ws(real_core):
    """The candidate's own mission setup (enabled) in the synthetic Ruby workspace; removed afterwards."""
    fw = WS / "collectors.json"
    made = not fw.exists()
    if made:
        fw.write_text(json.dumps({"firewall": {"environment": "synthetic", "strict": True, "sources": {}}}))
    mode = WS.stat().st_mode & 0o777
    WS.chmod(0o700)

    def ruby(step):
        p = subprocess.run([PY, "-I", "-B", "-c", _RUBY, str(CAND), str(WS), step], capture_output=True, text=True,
                           timeout=120, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HERMES_HOME": str(RUBY_HOME)})
        assert p.returncode == 0, p.stderr[-2000:]
    ruby("setup")
    yield ruby
    WS.chmod(mode)
    if made:
        fw.unlink()
    for name in ("HOLD", "STOP"):
        if (WS / name).exists():
            (WS / name).unlink()


def test_real_adapter_expired_pause_reads_as_running_and_stop_resumes_off_then_on(host, real_ws):
    client, auth = host
    ms = _state(client, auth)["missions"]
    assert ms["ok"] is True and ms["enabled"] is True and ms["gate"] is None and ms["held"] is False, ms
    real_ws("expired_hold")                               # Ruby's own expired Pause, file still on record
    ms = _state(client, auth)["missions"]
    assert (ms["gate"], ms["hold"], ms["held"]) == (None, True, False), ms
    it = _intent(client, auth, "configure", {"revision": ms["revision"], "enabled": True,
                                             "capabilities": {**ms["capabilities"], "local_drafts": "ask"}})
    assert it.status_code == 200, it.text
    assert _commit(client, auth, it.json()).json() == {"ok": True, "op": "configure"}
    real_ws("hold")                                       # a Pause in force
    ms = _state(client, auth)["missions"]
    assert (ms["gate"], ms["held"]) == ("held", True), ms
    r = _intent(client, auth, "configure", {"revision": ms["revision"], "enabled": True,
                                            "capabilities": {**ms["capabilities"], "local_drafts": "off"}})
    assert r.json()["code"] == "missions_held"
    real_ws("stop")                                       # a STOP after the consent: Ruby's gate is stopped
    ms = _state(client, auth)["missions"]
    assert (ms["gate"], ms["stop"], ms["held"]) == ("stopped", True, False), ms
    for caps in (ms["capabilities"], {**ms["capabilities"], "local_drafts": "off"}):
        r = _intent(client, auth, "configure", {"revision": ms["revision"], "enabled": True, "capabilities": caps})
        assert r.status_code == 409 and r.json()["code"] == "missions_stopped", r.text
    off = _intent(client, auth, "configure", {"revision": ms["revision"], "enabled": False,
                                              "capabilities": ms["capabilities"]}).json()
    assert _commit(client, auth, off).json() == {"ok": True, "op": "configure"}
    ms = _state(client, auth)["missions"]
    assert (ms["enabled"], ms["gate"], ms["stop"]) == (False, "disabled", True), ms
    on = _intent(client, auth, "configure", {"revision": ms["revision"], "enabled": True,
                                             "capabilities": ms["capabilities"]}).json()
    assert on["effects"][0] == "Turn Missions on." and any(x.startswith("A STOP is on record.") for x in on["effects"])
    time.sleep(1.1)   # Ruby's times have whole seconds: the fresh consent must be later than the STOP
    assert _commit(client, auth, on).json() == {"ok": True, "op": "configure"}
    ms = _state(client, auth)["missions"]
    assert (ms["enabled"], ms["gate"]) == (True, None), ms   # Ruby took the explicit Off -> On as fresh consent
    assert str(WS) not in json.dumps(ms)
