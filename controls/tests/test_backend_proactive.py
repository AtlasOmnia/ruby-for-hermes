"""Personal-brief approval (``/proactive/state``, ``/proactive/intent``, ``/proactive/commit``) through the real host
route, auth guard and plugin mount, with the test double ``tests/proactive_double.py`` installed as the pinned
``scripts/ruby_mission_control.py`` of a synthetic core checkout that the synthetic install manifest names.

Covers the fixed contract (exact state shape, intent = state + intent + effects, commit = fresh state), the server-held
stamp (never shown to the browser), exact acknowledgements, single use, expiry, caller / op / target binding, stale
state, STOP / HOLD changes after review, strict bodies, hostile or old adapters, post-commit verification and the
per-process commit lock. Invented data only; no real Ruby code runs and nothing is scheduled."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import types
from pathlib import Path

import pytest

from conftest import ROOT, RUBY_HOME

BASE = "/api/plugins/ruby-controls"
WS = RUBY_HOME / "workspace"
MANIFEST = WS / "manifest.json"
DOUBLE = Path(__file__).with_name("proactive_double.py")
STATE = WS / "proactive_double.json"
CALLS = WS / "proactive_double_calls.log"
MODE = WS / "proactive_double_mode"
REVIEWED = WS / "reviewed"
STATE_KEYS = {"ok", "state", "setup_required", "enable_required", "stop_at", "expires_at", "can_enable", "can_disable",
              "reason"}
STOP_DOC = {"v": 1, "stop_id": "s0123456789abcdef", "at": "2026-12-01T09:00:00+00:00"}


def _plugin():
    for m in list(sys.modules.values()):
        if getattr(m, "PLUGIN", None) == "ruby-controls" and hasattr(m, "_intents"):
            return m
    raise AssertionError("plugin module not loaded by the host")


def _clean():
    for p in (MANIFEST, STATE, CALLS, MODE, REVIEWED, WS / "HOLD", WS / "STOP"):
        if p.exists() or p.is_symlink():
            p.unlink()


@pytest.fixture
def core(tmp_path_factory, monkeypatch):
    _clean()
    root = Path(tmp_path_factory.mktemp("proactive-core", numbered=True))
    assert root.resolve() == root and RUBY_HOME not in root.parents
    (root / "scripts").mkdir()
    (root / "ruby" / "missions").mkdir(parents=True)
    entry = root / "scripts" / "ruby_mission_control.py"
    shutil.copyfile(DOUBLE, entry)
    for d in (root, root / "scripts", root / "ruby", root / "ruby" / "missions"):
        d.chmod(0o755)
    entry.chmod(0o644)
    MANIFEST.write_text(json.dumps({"repo": str(root), "commit": "0" * 40, "profile": "ruby",
                                    "hermes_home": str(ROOT), "files": {}}))
    monkeypatch.setattr(_plugin(), "MISSION_TRUST",
                        {"scripts/ruby_mission_control.py": hashlib.sha256(entry.read_bytes()).hexdigest()})
    yield root
    _clean()


def _seed(**over):
    doc = {"state": "off", "setup_required": True, "enable_required": True, "stop_at": None, "expires_at": None,
           "reason": None, "hold": False}
    STATE.write_text(json.dumps({**doc, **over}))


def _on():
    _seed(state="on", setup_required=False, enable_required=False, expires_at="2027-01-08T10:00:00+00:00",
          grant="briefs-1")


def _calls():
    return [json.loads(x) for x in CALLS.read_text().splitlines()] if CALLS.exists() else []


def _ops():
    return [c["req"]["op"] for c in _calls()]


def _get(client, auth):
    return client.get(f"{BASE}/proactive/state", headers=auth)


def _intent(client, auth, op="enable", **over):
    body = {"target_profile": "ruby", "op": op, **over}
    return client.post(f"{BASE}/proactive/intent", headers=auth, json=body)


def _commit(client, auth, op, intent, ack_missions=False, ack_stop=False, **over):
    body = {"target_profile": "ruby", "op": op, "intent": intent, "ack_missions": ack_missions,
            "ack_stop": ack_stop, **over}
    return client.post(f"{BASE}/proactive/commit", headers=auth, json=body)


def _err(r, status, code):
    assert r.status_code == status, r.text
    assert r.json() == {"ok": False, "code": code}


def _write_stop(doc=STOP_DOC):
    (WS / "STOP").write_text(json.dumps(doc))


# ---------- authentication and read path ----------

def test_routes_are_behind_the_host_gate(host, core):
    client, _ = host
    for method, path in (("GET", "/proactive/state"), ("POST", "/proactive/intent"), ("POST", "/proactive/commit")):
        for headers in ({}, {"X-Hermes-Session-Token": "forged"}, {"Authorization": "Bearer forged"}):
            body = None if method == "GET" else {"target_profile": "ruby", "op": "enable", "intent": "x" * 40,
                                                 "ack_missions": True, "ack_stop": False}
            assert client.request(method, BASE + path, headers=headers, json=body).status_code == 401
    assert _calls() == []


def test_cross_origin_preflight_is_not_granted(host, core):
    client, _ = host
    for path in ("/proactive/intent", "/proactive/commit"):
        r = client.options(f"{BASE}{path}", headers={"Origin": "https://evil.example",
                                                     "Access-Control-Request-Method": "POST",
                                                     "Access-Control-Request-Headers": "x-hermes-session-token"})
        assert r.headers.get("access-control-allow-origin") in (None, "")
    assert _calls() == []


def test_new_user_state_is_the_exact_contract_and_reading_changes_nothing(host, core):
    client, auth = host
    r = _get(client, auth)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "state": "off", "setup_required": True, "enable_required": True, "stop_at": None,
                        "expires_at": None, "can_enable": True, "can_disable": False, "reason": None}
    [call] = _calls()
    assert call["req"] == {"op": "proactive_state", "payload": {}}
    assert call["argv"] == ["--data-dir", str(WS)]
    assert set(call["env"]) <= {"HERMES_HOME", "PATH", "LANG", "LC_CTYPE", "__CF_USER_TEXT_ENCODING"}
    assert call["cwd"] == str(RUBY_HOME)
    assert str(core) not in r.text and str(ROOT) not in r.text
    for _ in range(3):   # reloads never enable anything
        assert _get(client, auth).json()["state"] == "off"
    assert not STATE.exists() and set(_ops()) == {"proactive_state"}


def test_state_is_rebuilt_from_the_allowlist_only(host, core):
    client, auth = host
    _write_stop()
    _seed(stop_at=STOP_DOC["at"])
    MODE.write_text("leak")
    r = _get(client, auth)
    assert r.status_code == 200 and set(r.json()) == STATE_KEYS
    assert "SECRET" not in r.text and "/Users/" not in r.text and r.json()["stop_at"] == STOP_DOC["at"]


@pytest.mark.parametrize("mode,status,code", [
    ("bad_state", 503, "mission_bad_reply"), ("missing_key", 503, "mission_bad_reply"),
    ("bad_ts", 503, "mission_bad_reply"), ("bool_as_int", 503, "mission_bad_reply"),
    ("text_reason", 503, "mission_bad_reply"), ("crash", 409, "mission_denied"),
    ("old_core", 501, "proactive_unsupported"),
])
def test_hostile_malformed_or_old_adapters_fail_closed(host, core, mode, status, code):
    client, auth = host
    MODE.write_text(mode)
    _err(_get(client, auth), status, code)
    _err(_intent(client, auth), status, code)       # no intent is minted from a bad review
    assert "proactive_apply" not in _ops()
    assert "/Users/" not in json.dumps(_calls()[-1]["req"])


def test_no_manifest_or_unpinned_adapter_never_runs(host, core, monkeypatch):
    client, auth = host
    MANIFEST.unlink()
    _err(_get(client, auth), 501, "needs_missions")
    _err(_intent(client, auth), 501, "needs_missions")
    MANIFEST.write_text(json.dumps({"repo": str(core), "profile": "ruby"}))
    monkeypatch.setattr(_plugin(), "MISSION_TRUST", None)
    _err(_get(client, auth), 501, "missions_unpinned")
    monkeypatch.setattr(_plugin(), "MISSION_TRUST", {"scripts/ruby_mission_control.py": "0" * 64})
    _err(_intent(client, auth), 409, "contract_mismatch")
    assert _calls() == []


# ---------- enable: first-time setup, STOP on record ----------

def test_first_time_enable_after_a_stop_needs_both_acknowledgements_and_keeps_the_stop(host, core):
    client, auth = host
    _write_stop()
    stop_bytes = (WS / "STOP").read_bytes()
    _seed(stop_at=STOP_DOC["at"])
    before = STATE.read_bytes()
    it = _intent(client, auth)
    assert it.status_code == 200, it.text
    body = it.json()
    assert set(body) == STATE_KEYS | {"intent", "effects"}
    assert body["state"] == "off" and body["setup_required"] and body["stop_at"] == STOP_DOC["at"]
    assert isinstance(body["intent"], str) and 16 <= len(body["intent"]) <= 64
    assert any("First-time personal setup" in x for x in body["effects"])
    assert any("STOP is on record" in x for x in body["effects"])
    [review] = [c for c in _calls() if c["req"]["op"] == "proactive_review"]
    assert review["req"]["payload"] == {"action": "enable"}
    assert STATE.read_bytes() == before and "proactive_apply" not in _ops()   # reviewing changed nothing
    stamp = hashlib.sha256(json.dumps({"st": json.loads(before), "a": "enable"}, sort_keys=True).encode()).hexdigest()
    assert stamp not in it.text                                             # the stamp stays on the server
    c = _commit(client, auth, "enable", body["intent"], ack_missions=True, ack_stop=True)
    assert c.status_code == 200, c.text
    assert c.json() == {"ok": True, "state": "on", "setup_required": False, "enable_required": False,
                        "stop_at": STOP_DOC["at"], "expires_at": "2027-01-08T10:00:00+00:00", "can_enable": False,
                        "can_disable": True, "reason": None}
    [apply] = [c["req"]["payload"] for c in _calls() if c["req"]["op"] == "proactive_apply"]
    assert apply == {"action": "enable", "stamp": stamp, "ack_missions": True, "ack_stop": True}
    assert _ops() == ["proactive_review", "proactive_state", "proactive_apply", "proactive_state"]
    assert (WS / "STOP").read_bytes() == stop_bytes                         # STOP is never cleared
    assert not (WS / "HOLD").exists()


@pytest.mark.parametrize("seed,need", [
    ({}, (True, False)),
    ({"stop_at": STOP_DOC["at"]}, (True, True)),
    ({"setup_required": False, "enable_required": True}, (True, False)),
    ({"setup_required": False, "enable_required": False}, (False, False)),
    ({"setup_required": False, "enable_required": False, "stop_at": STOP_DOC["at"]}, (False, True)),
])
def test_enable_acknowledgements_must_be_exact(host, core, seed, need):
    client, auth = host
    if seed.get("stop_at"):
        _write_stop()
    _seed(**seed)
    combos = [(a, b) for a in (False, True) for b in (False, True) if (a, b) != need]
    for a, b in combos:
        it = _intent(client, auth).json()["intent"]
        _err(_commit(client, auth, "enable", it, ack_missions=a, ack_stop=b), 409, "ack_mismatch")
        _err(_commit(client, auth, "enable", it, ack_missions=need[0], ack_stop=need[1]), 409, "intent_invalid")
    assert "proactive_apply" not in _ops()
    it = _intent(client, auth).json()["intent"]
    r = _commit(client, auth, "enable", it, ack_missions=need[0], ack_stop=need[1])
    assert r.status_code == 200 and r.json()["state"] == "on", r.text
    assert _ops().count("proactive_apply") == 1


@pytest.mark.parametrize("value", [1, 0, "true", None, [], {}])
def test_acknowledgements_must_be_booleans(host, core, value):
    client, auth = host
    _seed()
    it = _intent(client, auth).json()["intent"]
    _err(_commit(client, auth, "enable", it, ack_missions=value), 400, "invalid:ack")
    _err(_commit(client, auth, "enable", it, ack_missions=True), 409, "intent_invalid")   # consumed
    assert "proactive_apply" not in _ops()


# ---------- disable ----------

def test_disable_takes_no_acknowledgement_and_works_during_a_hold(host, core):
    client, auth = host
    _on()
    (WS / "HOLD").write_text(json.dumps({"v": 1, "by": "ui", "at": "2026-12-18T10:00:00+00:00"}))
    hold_bytes = (WS / "HOLD").read_bytes()
    st = json.loads(STATE.read_text())
    STATE.write_text(json.dumps({**st, "hold": True}))
    it = _intent(client, auth, "disable")
    assert it.status_code == 200, it.text
    assert any("Missions stay on" in x for x in it.json()["effects"])
    for a, b in ((True, False), (False, True), (True, True)):
        _err(_commit(client, auth, "disable", it.json()["intent"], ack_missions=a, ack_stop=b), 409, "ack_mismatch")
        it = _intent(client, auth, "disable")
    r = _commit(client, auth, "disable", it.json()["intent"])
    assert r.status_code == 200 and r.json()["state"] == "off" and r.json()["can_disable"] is False, r.text
    grant = {"grant": "briefs-1", "expires_at": st["expires_at"], "cleanup": False}
    assert [c["req"]["payload"] for c in _calls() if c["req"]["op"] == "proactive_apply"] == [
        {"action": "disable", "stamp": hashlib.sha256(json.dumps({"st": grant, "a": "disable"},
                                                                 sort_keys=True).encode()).hexdigest(),
         "ack_missions": False, "ack_stop": False}]
    assert (WS / "HOLD").read_bytes() == hold_bytes                       # HOLD is never cleared


@pytest.mark.parametrize("change", ["preview", "STOP", "HOLD"])
def test_disable_survives_drift_after_review(host, core, change):
    client, auth = host
    _on()
    it = _intent(client, auth, "disable").json()["intent"]
    st = json.loads(STATE.read_text())
    if change == "STOP":
        _write_stop()
        st.update(state="stopped", stop_at=STOP_DOC["at"], enable_required=True)
    elif change == "HOLD":
        (WS / "HOLD").write_text(json.dumps({"v": 1, "by": "ui", "at": STOP_DOC["at"]}))
        st.update(hold=True, reason="missions_held")
    else:
        st.update(previews=1)
    STATE.write_text(json.dumps(st))
    markers = {p: p.read_bytes() for p in (WS / "STOP", WS / "HOLD") if p.exists()}
    r = _commit(client, auth, "disable", it)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "off" and not r.json()["can_disable"]
    assert r.json()["stop_at"] == st["stop_at"] and r.json() == _get(client, auth).json()
    assert not json.loads(STATE.read_text()).get("previews")
    assert {p: p.read_bytes() for p in (WS / "STOP", WS / "HOLD") if p.exists()} == markers
    _err(_commit(client, auth, "disable", it), 409, "intent_invalid")
    assert _ops().count("proactive_apply") == 1


@pytest.mark.parametrize("change,code", [
    ({"expires_at": "2027-01-09T10:00:00+00:00"}, "stale_state"),
    ({"blocked": True}, "stale_state"),
    ({"state": "invalid", "reason": "scope_mismatch"}, "stale_state"),
    ({"grant": "briefs-2"}, "stale_stamp"),  # same public view; only Ruby can distinguish grants
])
def test_disable_refuses_changed_authority(host, core, change, code):
    client, auth = host
    _on()
    it = _intent(client, auth, "disable").json()["intent"]
    STATE.write_text(json.dumps({**json.loads(STATE.read_text()), **change}))
    before = STATE.read_bytes()
    _err(_commit(client, auth, "disable", it), 409, code)
    _err(_commit(client, auth, "disable", it), 409, "intent_invalid")
    assert STATE.read_bytes() == before
    assert _ops().count("proactive_apply") == (1 if code == "stale_stamp" else 0)


def test_stopped_does_not_prove_revocation(host, core):
    client, auth = host
    _on()
    _write_stop()
    STATE.write_text(json.dumps({**json.loads(STATE.read_text()), "state": "stopped", "stop_at": STOP_DOC["at"]}))
    it = _intent(client, auth, "disable").json()["intent"]
    MODE.write_text("apply_noop")
    _err(_commit(client, auth, "disable", it), 503, "commit_unverified")
    assert _get(client, auth).json()["state"] == "stopped"


def test_disable_checks_cleanup_even_when_already_off(host, core):
    client, auth = host
    _seed(previews=1)
    it = _intent(client, auth, "disable").json()["intent"]
    MODE.write_text("apply_noop")
    _err(_commit(client, auth, "disable", it), 503, "commit_unverified")
    assert _get(client, auth).json()["can_disable"]
    MODE.unlink()
    it = _intent(client, auth, "disable").json()["intent"]
    _seed(previews=2)
    r = _commit(client, auth, "disable", it)
    assert r.status_code == 200 and r.json()["state"] == "off" and not r.json()["can_disable"]
    assert not json.loads(STATE.read_text()).get("previews")


def test_partial_disable_keeps_the_exact_cleanup_error(host, core):
    client, auth = host
    _on()
    it = _intent(client, auth, "disable").json()["intent"]
    MODE.write_text("cleanup_pending")
    _err(_commit(client, auth, "disable", it), 409, "partial_disable:cleanup_pending")
    assert _get(client, auth).json()["state"] == "off"
    _err(_commit(client, auth, "disable", it), 409, "intent_invalid")
    assert _ops().count("proactive_apply") == 1


def test_enable_is_refused_while_a_hold_holds(host, core):
    client, auth = host
    _seed()
    (WS / "HOLD").write_text(json.dumps({"v": 1, "by": "ui", "at": "2026-12-18T10:00:00+00:00"}))
    _err(_intent(client, auth), 409, "missions_held")
    assert "proactive_review" not in _ops()


@pytest.mark.parametrize("seed,op,code", [
    ({"state": "on", "setup_required": False, "enable_required": False}, "enable", "cannot_enable"),
    ({}, "disable", "cannot_disable"),
    ({"state": "invalid", "reason": "proactive_invalid"}, "enable", "cannot_enable"),
])
def test_ops_that_cannot_apply_are_refused_by_ruby(host, core, seed, op, code):
    client, auth = host
    _seed(**seed)
    _err(_intent(client, auth, op), 409, code)
    assert "proactive_apply" not in _ops()


def test_review_that_says_it_cannot_apply_mints_nothing(host, core):
    client, auth = host
    _seed()
    MODE.write_text("review_says_cannot")
    _err(_intent(client, auth), 409, "cannot_enable")


@pytest.mark.parametrize("mode", ["bad_stamp", "no_effects", "ctl_effects"])
def test_malformed_review_mints_nothing(host, core, mode):
    client, auth = host
    _seed()
    MODE.write_text(mode)
    _err(_intent(client, auth), 503, "mission_bad_reply")


def test_review_extras_never_reach_the_browser(host, core):
    client, auth = host
    _seed()
    MODE.write_text("leak_review")
    r = _intent(client, auth)
    assert r.status_code == 200 and set(r.json()) == STATE_KEYS | {"intent", "effects"}
    assert "/Users/" not in r.text and "stamp" not in r.text


# ---------- binding: single use, expiry, op, caller, target, stale state, markers ----------

def test_intent_is_single_use(host, core):
    client, auth = host
    _seed()
    it = _intent(client, auth).json()["intent"]
    assert _commit(client, auth, "enable", it, ack_missions=True).status_code == 200
    _err(_commit(client, auth, "enable", it, ack_missions=True), 409, "intent_invalid")
    assert _ops().count("proactive_apply") == 1


def test_expired_intent_is_refused(host, core, monkeypatch):
    client, auth = host
    _seed()
    monkeypatch.setattr(_plugin(), "INTENT_TTL_S", -1.0)
    it = _intent(client, auth).json()["intent"]
    _err(_commit(client, auth, "enable", it, ack_missions=True), 409, "intent_expired")
    assert "proactive_apply" not in _ops()


def test_intent_lifetime_is_at_most_120_seconds(host, core):
    assert 0 < _plugin().INTENT_TTL_S <= 120


def test_intent_is_bound_to_the_exact_op(host, core):
    client, auth = host
    _on()
    it = _intent(client, auth, "disable").json()["intent"]
    _err(_commit(client, auth, "enable", it), 409, "intent_invalid")
    assert "proactive_apply" not in _ops()


def test_a_missions_intent_cannot_commit_a_proactive_change(host, core):
    client, auth = host
    _seed()
    nonce = _plugin()._mint({"kind": "missions", "home": str(RUBY_HOME), "target": "ruby", "op": "configure"})
    _err(_commit(client, auth, "enable", nonce, ack_missions=True), 409, "intent_invalid")
    assert "proactive_apply" not in _ops()


def test_intent_is_bound_to_the_caller(host, core, monkeypatch):
    client, auth = host
    _seed()
    p = _plugin()
    monkeypatch.setattr(p, "_caller", lambda request: "a" * 64)
    it = _intent(client, auth).json()["intent"]
    monkeypatch.setattr(p, "_caller", lambda request: "b" * 64)
    _err(_commit(client, auth, "enable", it, ack_missions=True), 409, "intent_invalid")
    monkeypatch.setattr(p, "_caller", lambda request: None)
    _err(_intent(client, auth), 403, "caller_unknown")
    _err(_commit(client, auth, "enable", "x" * 40, ack_missions=True), 403, "caller_unknown")
    assert "proactive_apply" not in _ops()


def _request(headers=None, **state):
    return types.SimpleNamespace(headers=headers or {}, state=types.SimpleNamespace(**state))


def test_session_binding_survives_refresh_and_ignores_unverified_headers(host):
    caller = _plugin()._caller
    sess = types.SimpleNamespace(provider="oidc", issuer="https://id.example", user_id="u1", org_id="",
                                 access_token="t1", refresh_token="r1")
    key = caller(_request(session=sess))
    assert key and "t1" not in key
    refreshed = types.SimpleNamespace(**{**vars(sess), "access_token": "t2"})
    headers = {"authorization": "Bearer t2", "x-hermes-session-token": "ignored", "x-user-id": "u2"}
    assert caller(_request(headers, session=refreshed)) == key
    for field in ("provider", "issuer", "org_id", "user_id"):
        other = types.SimpleNamespace(**{**vars(sess), field: "other"})
        assert caller(_request(headers, session=other)) not in (None, key)
    assert caller(_request(headers, session=types.SimpleNamespace())) is None
    assert caller(_request(headers)) is None
    assert caller(_request()) is None
    assert caller(types.SimpleNamespace()) is None


def test_loopback_session_header_and_legacy_bearer_are_the_same_caller(host, core):
    client, auth = host
    token, = auth.values()
    bearer = {"Authorization": "Bearer " + token}
    # The host allows a valid Bearer beside an invalid session header. Neither may be chosen by guesswork.
    _err(_intent(client, {**bearer, "X-Hermes-Session-Token": "unverified"}), 403, "caller_unknown")
    _err(_intent(client, [*auth.items(), ("X-Hermes-Session-Token", "duplicate")]), 403, "caller_unknown")
    assert _calls() == []
    it = _intent(client, auth).json()["intent"]
    binding = _plugin()._intents[it]
    assert token not in repr(binding)
    assert binding["caller"] == hashlib.sha256(json.dumps(["loopback", token]).encode()).hexdigest()
    assert _commit(client, bearer, "enable", it, ack_missions=True).status_code == 200
    it = _intent(client, bearer, "disable").json()["intent"]
    assert _commit(client, auth, "disable", it).status_code == 200


def test_native_grant_requires_subject_and_owner_authority(host):
    caller = _plugin()._caller
    grant = dict(subject="uid:fixture", instance_id="instance", profile_id="/h/ruby", purpose="native-http",
                 scope="profile", capabilities=frozenset({"http:owner"}))
    headers = {"x-hermes-session-token": "not-verified", "x-hermes-subject": "not-verified"}

    def native(**over):
        return caller(_request(headers, native_http_principal={**grant, **over}))

    key = native()
    assert key and key == caller(_request(native_http_principal=grant))
    for field in ("subject", "instance_id", "profile_id"):
        assert native(**{field: "different"}) not in (None, key)
        for invalid in (None, "", "  ", 1, True, []):
            assert native(**{field: invalid}) is None
        assert caller(_request(headers, native_http_principal={k: v for k, v in grant.items() if k != field})) is None
    assert native(purpose="interactive") is None
    assert native(scope="host") is None
    assert native(capabilities=frozenset()) is None
    assert caller(_request(headers, native_http_principal="not a grant")) is None


def test_verified_native_subject_binds_across_fresh_tickets(host, core):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from gateway.runtime_bootstrap import TicketStore
    from hermes_cli.dashboard_auth.native_http import HEADER, authenticate_native_http, native_profile_scope
    from hermes_cli.plugin_host_http_auth import admitted_for_sensitive_route

    class Registry(list):
        def for_home(self, path):
            return next((a for a in self if a.profile_id == str(path)), None)

    # A private app, the actual host verifier and an in-memory issuer. No gateway or global host changes.
    home, instance = str(RUBY_HOME), "fixture"
    store = TicketStore(instance, frozenset({home}))
    app = FastAPI()
    app.state.gateway_runner = types.SimpleNamespace(
        _draining=False, session_ticket_store=store,
        session_authorities=Registry([types.SimpleNamespace(instance_id=instance, profile_id=home)]),
        session_runtime_descriptor={"state": "ready", "instance_id": instance,
                                    "served_profiles": [{"profile_id": home, "home": home}]})
    app.include_router(_plugin().router, prefix=BASE)

    @app.middleware("http")
    async def verify(request, call_next):
        request.scope["hermes.gateway_socket_peer"] = ("127.0.0.1", 41001)
        rejection = await authenticate_native_http(request)
        if rejection is not None:
            return rejection
        assert request.state.native_http_principal and admitted_for_sensitive_route(request)
        with native_profile_scope(request):
            return await call_next(request)

    def ticket(user):
        subject = json.dumps(["sample", "issuer", user], separators=(",", ":"))
        return {HEADER: store.mint(profile_id=home, subject="auth:v1:" + subject, purpose="native-http")}

    client = TestClient(app)
    it = _intent(client, ticket("one")).json()["intent"]
    _err(_commit(client, ticket("two"), "enable", it, ack_missions=True), 409, "intent_invalid")
    _err(_commit(client, ticket("one"), "enable", it, ack_missions=True), 409, "intent_invalid")
    assert _ops() == ["proactive_review"]
    it = _intent(client, {**ticket("one"), "X-Hermes-Session-Token": "unused"}).json()["intent"]
    assert _commit(client, ticket("one"), "enable", it, ack_missions=True).status_code == 200
    assert _ops().count("proactive_apply") == 1
    it = _intent(client, ticket("one"), "disable").json()["intent"]
    _err(_commit(client, ticket("two"), "disable", it), 409, "intent_invalid")
    _err(_commit(client, ticket("one"), "disable", it), 409, "intent_invalid")
    assert _ops().count("proactive_apply") == 1
    it = _intent(client, ticket("one"), "disable").json()["intent"]
    assert _commit(client, ticket("one"), "disable", it).json()["state"] == "off"


@pytest.mark.parametrize("headers", [{}, {"X-Hermes-Session-Token": "unused"}, {"Authorization": "Bearer unused"},
                                     {"X-Hermes-Subject": "user", "X-Hermes-Gateway-Ticket": "unused"}])
def test_hosted_admission_cannot_identify_a_caller(host, core, headers):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from hermes_cli.plugin_host_http_auth import with_hosted_admission

    app = FastAPI()
    app.include_router(_plugin().router, prefix=BASE)
    hosted = TestClient(with_hosted_admission(app, True))
    _err(_get(hosted, headers), 403, "caller_unknown")
    _err(_intent(hosted, headers), 403, "caller_unknown")
    _err(_commit(hosted, headers, "enable", "x" * 40, ack_missions=True), 403, "caller_unknown")
    assert _calls() == []
    for value in (True, False, "yes"):
        assert _plugin()._caller(_request(headers, hosted_http_authenticated=value)) is None


def _hosted_client(**state):
    """Stand in for the child delivering private per-request state, not for the gateway verifier."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(_plugin().router, prefix=BASE)

    @app.middleware("http")
    async def child(request, call_next):
        request.scope["state"] = state.copy()
        return await call_next(request)

    return TestClient(app)


def test_hosted_binding_requires_unambiguous_verified_state(host):
    caller = _plugin()._caller
    binding = "v1:" + "0123456789abcdef" * 4
    valid = dict(hosted_http_authenticated=True, hosted_http_caller_binding=binding)
    session = types.SimpleNamespace(provider="oidc", issuer="https://id.example", user_id="u1", org_id="")
    grant = dict(subject="user", instance_id="instance", profile_id="/h/ruby", purpose="native-http",
                 scope="profile", capabilities={"http:owner"})
    for direct in (dict(session=session), dict(native_http_principal=grant), dict(token_authenticated=True),
                   dict(token_principal={})):
        assert caller(_request(**valid, **direct)) is None
        assert caller(_request(hosted_http_caller_binding=binding, **direct)) is None
    for value in (None, False, 1, "true"):
        assert caller(_request(hosted_http_authenticated=value, hosted_http_caller_binding=binding)) is None
    for bad in (None, 1, binding.encode(), [], "", binding[3:], "v2:" + binding[3:], binding[:-1], binding + "0",
                binding.upper(), "v1:" + "A" * 64, binding[:-1] + "g", binding + "\n", " " + binding):
        assert caller(_request(hosted_http_authenticated=True, hosted_http_caller_binding=bad)) is None
    assert caller(_request(**valid)) is None


def test_hosted_metadata_never_falls_back_to_loopback_or_client_input(host, core):
    binding = "v1:" + "b" * 64
    headers = {"X-Hermes-Session-Token": "unused", "X-Hermes-Hosted-Http-Caller-Binding": binding}
    for state in (dict(hosted_http_caller_binding=binding), dict(hosted_http_caller_binding=None),
                  dict(hosted_http_authenticated=True),
                  dict(hosted_http_authenticated=False, hosted_http_caller_binding=binding),
                  dict(hosted_http_authenticated=True, hosted_http_caller_binding="v2:" + "b" * 64)):
        client = _hosted_client(**state)
        _err(_intent(client, headers), 403, "caller_unknown")
        _err(_commit(client, headers, "enable", "x" * 40, ack_missions=True), 403, "caller_unknown")
    old = _hosted_client(hosted_http_authenticated=True)
    _err(_intent(old, {}, hosted_http_caller_binding=binding), 400, "invalid:body")
    assert _calls() == []


def test_hosted_binding_cannot_read_or_redeem_a_direct_review(host, core):
    direct, auth = host
    hosted = _hosted_client(hosted_http_authenticated=True, hosted_http_caller_binding="v1:" + "a" * 64)
    _err(_get(hosted, auth), 403, "caller_unknown")
    for op in ("enable", "disable"):
        if op == "disable":
            _on()
        _err(_intent(hosted, auth, op), 403, "caller_unknown")
        nonce = _intent(direct, auth, op).json()["intent"]
        _err(_commit(hosted, auth, op, nonce, ack_missions=op == "enable"), 403, "caller_unknown")
        _err(_commit(direct, auth, op, nonce, ack_missions=op == "enable"), 409, "intent_invalid")
    assert _ops() == ["proactive_review", "proactive_review"]


def test_state_change_after_review_is_stale(host, core):
    client, auth = host
    _seed()
    it = _intent(client, auth).json()["intent"]
    MODE.write_text("flip_after_review")
    _err(_commit(client, auth, "enable", it, ack_missions=True), 409, "stale_state")
    assert "proactive_apply" not in _ops()
    MODE.unlink()
    _err(_commit(client, auth, "enable", it, ack_missions=True), 409, "intent_invalid")   # consumed


def test_two_reviews_only_the_first_commit_applies(host, core):
    client, auth = host
    _seed()
    a = _intent(client, auth).json()["intent"]
    b = _intent(client, auth).json()["intent"]
    assert _commit(client, auth, "enable", a, ack_missions=True).status_code == 200
    _err(_commit(client, auth, "enable", b, ack_missions=True), 409, "stale_state")
    assert _ops().count("proactive_apply") == 1


def test_stop_appearing_after_review_voids_an_enable(host, core):
    client, auth = host
    _seed()
    it = _intent(client, auth).json()["intent"]
    _write_stop()
    _err(_commit(client, auth, "enable", it, ack_missions=True), 409, "intent_invalid")
    assert "proactive_apply" not in _ops()


def test_hold_appearing_after_review_refuses_an_enable(host, core):
    client, auth = host
    _seed()
    it = _intent(client, auth).json()["intent"]
    (WS / "HOLD").write_text(json.dumps({"v": 1, "by": "ui", "at": "2026-12-18T10:00:00+00:00"}))
    _err(_commit(client, auth, "enable", it, ack_missions=True), 409, "missions_held")
    (WS / "HOLD").unlink()
    _err(_commit(client, auth, "enable", it, ack_missions=True), 409, "intent_invalid")   # consumed
    assert "proactive_apply" not in _ops()


def test_concurrent_commit_is_busy_and_consumes_the_intent(host, core):
    client, auth = host
    _seed()
    it = _intent(client, auth).json()["intent"]
    lock = _plugin()._proactive_lock
    assert lock.acquire(blocking=False)
    try:
        _err(_commit(client, auth, "enable", it, ack_missions=True), 409, "proactive_busy")
    finally:
        lock.release()
    _err(_commit(client, auth, "enable", it, ack_missions=True), 409, "intent_invalid")
    assert "proactive_apply" not in _ops()


# ---------- strict bodies ----------

@pytest.mark.parametrize("extra", [{"stamp": "0" * 64}, {"destination": "telegram:1"}, {"scopes": ["web"]},
                                   {"note": "please"}, {"payload": {}}, {"human": True}])
def test_intent_body_is_exact(host, core, extra):
    client, auth = host
    _seed()
    _err(_intent(client, auth, **extra), 400, "invalid:body")
    assert _calls() == []


@pytest.mark.parametrize("over,status,code", [
    ({"target_profile": "assistant"}, 403, "wrong_profile"), ({"op": "renew"}, 400, "invalid:op"),
    ({"op": None}, 400, "invalid:op"),
])
def test_intent_target_and_op(host, core, over, status, code):
    client, auth = host
    _seed()
    r = client.post(f"{BASE}/proactive/intent", headers=auth, json={"target_profile": "ruby", "op": "enable", **over})
    _err(r, status, code)
    assert _calls() == []


@pytest.mark.parametrize("over,status,code", [
    ({"stamp": "0" * 64}, 400, "invalid:body"), ({"lanes": ["work"]}, 400, "invalid:body"),
    ({"target_profile": "assistant"}, 403, "wrong_profile"), ({"op": "renew"}, 400, "invalid:op"),
])
def test_commit_body_is_exact_and_a_bad_one_consumes_the_intent(host, core, over, status, code):
    client, auth = host
    _seed()
    it = _intent(client, auth).json()["intent"]
    body = {"target_profile": "ruby", "op": "enable", "intent": it, "ack_missions": True, "ack_stop": False, **over}
    _err(client.post(f"{BASE}/proactive/commit", headers=auth, json=body), status, code)
    _err(_commit(client, auth, "enable", it, ack_missions=True), 409, "intent_invalid")
    assert "proactive_apply" not in _ops()


def test_missing_commit_field_is_invalid(host, core):
    client, auth = host
    _seed()
    it = _intent(client, auth).json()["intent"]
    r = client.post(f"{BASE}/proactive/commit", headers=auth,
                    json={"target_profile": "ruby", "op": "enable", "intent": it, "ack_missions": True})
    _err(r, 400, "invalid:body")
    assert "proactive_apply" not in _ops()


# ---------- after the commit ----------

def test_refused_apply_passes_ruby_code_and_changes_nothing(host, core):
    client, auth = host
    _seed()
    it = _intent(client, auth).json()["intent"]
    MODE.write_text("apply_fails")
    _err(_commit(client, auth, "enable", it, ack_missions=True), 409, "grant_unavailable")
    MODE.unlink()
    assert _get(client, auth).json()["state"] == "off"


@pytest.mark.parametrize("mode", ["apply_noop", "apply_bad_reply"])
def test_unverified_commit_is_never_reported_as_done(host, core, mode):
    client, auth = host
    _seed()
    it = _intent(client, auth).json()["intent"]
    MODE.write_text(mode)
    _err(_commit(client, auth, "enable", it, ack_missions=True), 503, "commit_unverified")
    assert _ops()[-1] == "proactive_state" or mode == "apply_bad_reply"


def test_old_core_commit_degrades_to_unsupported(host, core):
    client, auth = host
    _seed()
    it = _intent(client, auth).json()["intent"]
    MODE.write_text("old_core")
    _err(_commit(client, auth, "enable", it, ack_missions=True), 501, "proactive_unsupported")
