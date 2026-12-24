"""Missions (Beta 5) through the real host route, auth guard and plugin mount, with the TEMPORARY contract double
``tests/missions_double.py`` installed as ``scripts/ruby_mission_control.py`` of a synthetic core checkout that the
synthetic Ruby install manifest names. Covers the frozen dashboard ops (summary, configure, cancel, undo, feedback,
decide, reset) and the fail-closed paths: no manifest, unpinned or mismatched entry, unsafe checkout paths, hostile or
malformed adapter replies, malformed / stale / replayed / tampered / expired / cross-kind requests and wrong targets.
Invented data only; nothing is scheduled and no real Ruby mission code runs."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from conftest import ROOT, RUBY_HOME

BASE = "/api/plugins/ruby-controls"
WS = RUBY_HOME / "workspace"
MANIFEST = WS / "manifest.json"
DOUBLE = Path(__file__).with_name("missions_double.py")
STATE = WS / "missions_double.json"
CALLS = WS / "missions_double_calls.log"
MODE = WS / "missions_double_mode"
OFF = {"local_brief": "off", "local_drafts": "off", "deadline_check": "off", "public_research": "off"}
ON = {"local_brief": "auto", "local_drafts": "ask", "deadline_check": "auto", "public_research": "off"}
SEED = {"revision": 3, "enabled": True, "capabilities": dict(ON), "disclosure": False, "feedback": {}, "decided": {},
        "missions": [{"id": "m-1", "state": "ready", "kind": "conference"},
                     {"id": "m-2", "state": "complete", "kind": "deadline"},
                     {"id": "m-3", "state": "waiting_approval", "kind": "meeting"},
                     {"id": "m-4", "state": "cancelled", "kind": "comparison"}],
        "proposals": [{"id": "p-1", "kind": "raise_priority"}]}


def _plugin():
    for m in list(sys.modules.values()):
        if getattr(m, "PLUGIN", None) == "ruby-controls" and hasattr(m, "_intents"):
            return m
    raise AssertionError("plugin module not loaded by the host")


def _clean():
    # HOLD / STOP left by the control tests would (rightly) refuse enabling: each mission test starts without them
    for p in (MANIFEST, STATE, CALLS, MODE, WS / "HOLD", WS / "STOP"):
        if p.exists() or p.is_symlink():
            p.unlink()


@pytest.fixture
def core(tmp_path_factory, monkeypatch):
    """A synthetic core checkout (outside the profile) with the double as its pinned adapter, named by the
    synthetic install manifest."""
    _clean()
    root = Path(tmp_path_factory.mktemp("mission-core", numbered=True))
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
    STATE.write_text(json.dumps({**json.loads(json.dumps(SEED)), **over}))


def _setup():
    """Set up in Ruby's local setup (revision 1) but still disabled: the state every write test starts from."""
    _seed(revision=1, enabled=False, capabilities=dict(OFF), missions=[], proposals=[])


def _calls():
    return [json.loads(x) for x in CALLS.read_text().splitlines()] if CALLS.exists() else []


def _ops():
    return [c["req"]["op"] for c in _calls()]


def _state(client, auth):
    r = client.get(f"{BASE}/missions/state", headers=auth)
    assert r.status_code == 200, r.text
    return r.json()


def _intent(client, auth, op, payload, target="ruby"):
    return client.post(f"{BASE}/missions/intent", headers=auth,
                       json={"target_profile": target, "op": op, "payload": payload})


def _commit(client, auth, it, **over):
    body = {"target_profile": "ruby", "op": it["op"], "payload": it["payload"], "intent": it["intent"]}
    body.update(over)
    return client.post(f"{BASE}/missions/commit", headers=auth, json=body)


def _do(client, auth, op, payload):
    it = _intent(client, auth, op, payload)
    assert it.status_code == 200, it.text
    c = _commit(client, auth, it.json())
    assert c.status_code == 200 and c.json() == {"ok": True, "op": op}, c.text
    return it.json()


# ---------- read path ----------

def test_routes_are_behind_the_host_gate(host, core):
    client, _ = host
    for method, path in (("GET", "/missions/state"), ("POST", "/missions/intent"), ("POST", "/missions/commit")):
        for headers in ({}, {"X-Hermes-Session-Token": "forged"}):
            body = None if method == "GET" else {"target_profile": "ruby", "op": "reset", "payload": {"revision": 0},
                                                 "intent": "x" * 40, "human": True}
            assert client.request(method, BASE + path, headers=headers, json=body).status_code == 401
    assert _calls() == []


def test_cross_origin_preflight_is_not_granted(host, core):
    client, _ = host
    r = client.options(f"{BASE}/missions/intent", headers={"Origin": "https://evil.example",
                                                         "Access-Control-Request-Method": "POST",
                                                         "Access-Control-Request-Headers": "x-hermes-session-token"})
    assert r.headers.get("access-control-allow-origin") in (None, "")
    assert _calls() == []


def test_missing_settings_mean_disabled_and_child_is_minimal(host, core):
    client, auth = host
    st = _state(client, auth)
    assert st["scope"] == {"state": "ruby", "profile": "ruby", "target": "ruby"}
    assert st["missions"] == {"ok": True, "revision": 0, "enabled": False, "capabilities": OFF, "missions": [],
                              "proposals": [], "hold": False, "stop": False, "held": False}
    [call] = _calls()
    assert call["req"] == {"op": "summary", "payload": {}}
    assert call["argv"] == ["--data-dir", str(WS)]
    assert set(call["env"]) <= {"HERMES_HOME", "PATH", "LANG", "LC_CTYPE", "RUBY_NOW", "__CF_USER_TEXT_ENCODING"}
    assert call["cwd"] == str(RUBY_HOME)
    assert str(core) not in json.dumps(st) and str(ROOT) not in json.dumps(st)
    assert not STATE.exists()   # reading wrote nothing


def test_summary_is_rebuilt_from_the_allowlist_only(host, core):
    client, auth = host
    _seed()
    (MODE).write_text("leak")
    st = _state(client, auth)
    text = json.dumps(st)
    assert "SECRET" not in text and "/Users/" not in text and "artifact_path" not in text
    ms = st["missions"]
    assert set(ms) == {"ok", "revision", "enabled", "capabilities", "missions", "proposals", "hold", "stop", "held"}
    assert ms["missions"][0] == {"id": "m-1", "state": "unknown", "kind": "conference"}   # unknown state not echoed
    assert all(set(m) == {"id", "state", "kind"} for m in ms["missions"])
    assert ms["proposals"] == [{"id": "p-1", "kind": "raise_priority"}]


def test_a_failed_mission_carries_only_a_known_reason_code(host, core):
    """Issue #3: the reason a mission ended as ``failed`` passes through as one of three fixed codes, never anything
    else, never for another state; an older Ruby that sends none keeps the old shape."""
    client, auth = host
    reasons = ["insufficient_evidence", "transient_error", "prepare_error", "invalid_output_empty",
               "No agenda in /Users/someone/Acme notes.md", "x" * 5000, 7, None, ["insufficient_evidence"], {"a": 1}]
    ms = [{"id": f"m-{i}", "state": "failed", "kind": "meeting", "reason": r} for i, r in enumerate(reasons)]
    ms += [{"id": "m-old", "state": "failed", "kind": "meeting"},
           {"id": "m-run", "state": "retry_at", "kind": "meeting", "reason": "transient_error"},
           {"id": "m-ok", "state": "complete", "kind": "meeting", "reason": "insufficient_evidence"}]
    _seed(missions=ms)
    got = _state(client, auth)["missions"]["missions"]
    assert [(m["id"], m["reason"]) for m in got if "reason" in m] == [
        ("m-0", "insufficient_evidence"), ("m-1", "transient_error"), ("m-2", "prepare_error")]
    assert len(got) == len(ms) and all(set(m) <= {"id", "state", "kind", "reason"} for m in got)


@pytest.mark.parametrize("mode,code", [
    ("bad_caps", "mission_bad_reply"), ("bad_mode", "mission_bad_reply"), ("bad_id", "mission_bad_reply"),
    ("dup_id", "mission_bad_reply"), ("bool_revision", "mission_bad_reply"), ("bad_json", "mission_bad_reply"),
    ("huge", "mission_bad_reply"), ("crash", "mission_denied"), ("text_code", "mission_denied"),
    ("not_ok", "ledger_error"),
])
def test_hostile_or_malformed_adapter_replies_fail_closed(host, core, mode, code):
    client, auth = host
    _seed()
    MODE.write_text(mode)
    st = _state(client, auth)
    assert st["missions"] == {"ok": False, "code": code}
    assert "/Users/" not in json.dumps(st) and "Conference notes" not in json.dumps(st)
    r = _intent(client, auth, "reset", {"revision": 3})
    assert r.status_code in (409, 503) and r.json() == {"ok": False, "code": code}
    assert _ops() == ["summary", "summary"]   # no intent minted, no mutation run


def test_adapter_timeout_is_unavailable(host, core, monkeypatch):
    client, auth = host
    monkeypatch.setattr(_plugin(), "MISSION_TIMEOUT_S", 1.0)
    MODE.write_text("slow")
    assert _state(client, auth)["missions"] == {"ok": False, "code": "mission_unavailable"}


# ---------- which checkout ----------

def test_no_manifest_means_needs_missions_and_nothing_runs(host, core):
    client, auth = host
    MANIFEST.unlink()
    assert _state(client, auth)["missions"] == {"ok": False, "code": "needs_missions"}
    r = _intent(client, auth, "reset", {"revision": 0})
    assert r.status_code == 501 and r.json() == {"ok": False, "code": "needs_missions"}
    assert _calls() == []


def test_unpinned_or_mismatched_entry_never_runs(host, core, monkeypatch):
    client, auth = host
    monkeypatch.setattr(_plugin(), "MISSION_TRUST", None)
    assert _state(client, auth)["missions"] == {"ok": False, "code": "missions_unpinned"}
    monkeypatch.setattr(_plugin(), "MISSION_TRUST", {"scripts/ruby_mission_control.py": "0" * 64})
    assert _state(client, auth)["missions"] == {"ok": False, "code": "contract_mismatch"}
    r = _intent(client, auth, "reset", {"revision": 0})
    assert r.status_code == 409 and r.json()["code"] == "contract_mismatch"
    assert _calls() == []


def test_entry_edited_after_pin_is_refused(host, core):
    client, auth = host
    entry = core / "scripts" / "ruby_mission_control.py"
    entry.write_text(entry.read_text() + "\n# changed\n")
    assert _state(client, auth)["missions"] == {"ok": False, "code": "contract_mismatch"}
    assert _calls() == []


def _manifest(repo, **over):
    MANIFEST.write_text(json.dumps({"repo": repo, "profile": "ruby", **over}))


@pytest.mark.parametrize("case,code", [
    ("relative", "needs_missions"), ("not_json", "needs_missions"), ("other_profile", "needs_missions"),
    ("dotdot", "unsafe_path"), ("inside_profile", "unsafe_path"), ("linked_repo", "unsafe_path"),
    ("linked_entry", "unsafe_path"), ("hardlinked_entry", "unsafe_path"), ("group_writable", "checkout_group_writable"),
    ("linked_manifest", "unsafe_path"), ("missing_entry", "needs_missions"),
])
def test_untrusted_checkout_paths_are_refused(host, core, tmp_path, case, code):
    client, auth = host
    entry = core / "scripts" / "ruby_mission_control.py"
    if case == "relative":
        _manifest("core")
    elif case == "not_json":
        MANIFEST.write_text("{not json")
    elif case == "other_profile":
        _manifest(str(core), profile="assistant")
    elif case == "dotdot":
        _manifest(str(core / ".." / core.name))
    elif case == "inside_profile":
        inside = RUBY_HOME / "workspace" / "fake-core"
        shutil.copytree(core, inside)
        _manifest(str(inside))
    elif case == "linked_repo":
        link = tmp_path / "core-link"
        link.symlink_to(core)
        _manifest(str(link))
    elif case == "linked_entry":
        keep = tmp_path / "real.py"
        shutil.copyfile(entry, keep)
        entry.unlink()
        entry.symlink_to(keep)
    elif case == "hardlinked_entry":
        os.link(entry, tmp_path / "second-name.py")
    elif case == "group_writable":
        (core / "scripts").chmod(0o775)
    elif case == "linked_manifest":
        real = tmp_path / "manifest.json"
        real.write_text(MANIFEST.read_text())
        MANIFEST.unlink()
        MANIFEST.symlink_to(real)
    elif case == "missing_entry":
        entry.unlink()
    try:
        assert _state(client, auth)["missions"] == {"ok": False, "code": code}
        assert _calls() == []
    finally:
        shutil.rmtree(RUBY_HOME / "workspace" / "fake-core", ignore_errors=True)


def test_request_cannot_choose_the_checkout_or_data_dir(host, core):
    client, auth = host
    _setup()
    r = client.post(f"{BASE}/missions/intent", headers=auth, json={
        "target_profile": "ruby", "op": "reset", "payload": {"revision": 1}, "data_dir": "/tmp/evil",
        "repo": "/tmp/evil", "entry": "/tmp/evil.py"})
    assert r.status_code == 200          # extra top-level fields are ignored, never used
    assert [c["argv"] for c in _calls()] == [["--data-dir", str(WS)]]


# ---------- writes ----------

def test_configure_lifecycle_preview_writes_nothing(host, core):
    client, auth = host
    _setup()
    before = STATE.read_bytes()
    it = _intent(client, auth, "configure", {"revision": 1, "enabled": True, "capabilities": ON})
    assert it.status_code == 200, it.text
    body = it.json()
    assert body["op"] == "configure" and body["expires_in_s"] == 120.0 and body["target_profile"] == "ruby"
    assert "Turn Missions on." in body["effects"]
    assert "Local brief: Off \u2192 Automatic." in body["effects"]
    assert "Local drafts: Off \u2192 Ask each time." in body["effects"]
    assert STATE.read_bytes() == before and _ops() == ["summary"]   # the intent ran no mutation
    c = _commit(client, auth, body)
    assert c.status_code == 200 and c.json() == {"ok": True, "op": "configure"}
    assert _ops() == ["summary", "configure"]
    ms = _state(client, auth)["missions"]
    assert ms["revision"] == 2 and ms["enabled"] is True and ms["capabilities"] == ON


def test_intent_is_single_use(host, core):
    client, auth = host
    _setup()
    it = _intent(client, auth, "configure", {"revision": 1, "enabled": True, "capabilities": ON}).json()
    assert _commit(client, auth, it).status_code == 200
    r = _commit(client, auth, it)
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "intent_invalid"}
    assert _ops().count("configure") == 1


@pytest.mark.parametrize("over,consumed", [
    ({"payload": {"revision": 1, "enabled": True, "capabilities": {**ON, "local_drafts": "auto"}}}, True),
    ({"payload": {"revision": 1, "enabled": False, "capabilities": ON}}, True),
    ({"op": "reset", "payload": {"revision": 1}}, True),
    ({"intent": "y" * 40}, False),
    ({"intent": None}, False),
])
def test_commit_must_match_exact_intent(host, core, over, consumed):
    client, auth = host
    _setup()
    it = _intent(client, auth, "configure", {"revision": 1, "enabled": True, "capabilities": ON}).json()
    r = _commit(client, auth, it, **over)
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    assert "configure" not in _ops() and "reset" not in _ops()
    if consumed:                                # a presented nonce is consumed by the failed attempt
        r = _commit(client, auth, it)
        assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
        assert "configure" not in _ops()


def test_malformed_commit_still_consumes_the_intent(host, core):
    client, auth = host
    _setup()
    it = _intent(client, auth, "reset", {"revision": 1}).json()
    r = _commit(client, auth, it, payload={"revision": 1, "grants": ["all"]})
    assert r.status_code == 400 and r.json()["code"] == "invalid:payload"
    r = _commit(client, auth, it)
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    assert "reset" not in _ops()


def test_expired_intent(host, core, monkeypatch):
    client, auth = host
    monkeypatch.setattr(_plugin(), "INTENT_TTL_S", 0.0)
    _setup()
    it = _intent(client, auth, "reset", {"revision": 1}).json()
    r = _commit(client, auth, it)
    assert r.status_code == 409 and r.json()["code"] == "intent_expired"
    assert "reset" not in _ops()


def test_other_kind_intent_cannot_commit_missions_and_back(host, core, ruby_ws):
    client, auth = host
    ctl = client.post(f"{BASE}/control/intent", headers=auth, json={"target_profile": "ruby", "action": "pause_1h"})
    assert ctl.status_code == 200
    r = client.post(f"{BASE}/missions/commit", headers=auth, json={
        "target_profile": "ruby", "op": "reset", "payload": {"revision": 0}, "intent": ctl.json()["intent"]})
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    _setup()
    it = _intent(client, auth, "reset", {"revision": 1}).json()
    r = client.post(f"{BASE}/control", headers=auth, json={"target_profile": "ruby", "action": "pause_1h",
                                                           "intent": it["intent"]})
    assert r.status_code == 409 and r.json()["code"] == "intent_invalid"
    assert not (ruby_ws / "HOLD").exists() and "reset" not in _ops()


def test_intent_from_another_dashboard_process(host, core):
    client, auth = host
    other = ("0" if not _plugin()._worker.startswith("0") else "1") * 8 + "A" * 32
    r = client.post(f"{BASE}/missions/commit", headers=auth, json={
        "target_profile": "ruby", "op": "reset", "payload": {"revision": 0}, "intent": other})
    assert r.status_code == 409 and r.json()["code"] == "unsupported_topology"


def test_stale_revision_at_intent_and_from_second_tab(host, core):
    client, auth = host
    _seed()
    r = _intent(client, auth, "reset", {"revision": 2})
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "stale_revision", "current_revision": 3}
    a = _intent(client, auth, "configure", {"revision": 3, "enabled": False, "capabilities": ON}).json()
    b = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": OFF}).json()
    assert _commit(client, auth, a).status_code == 200
    r = _commit(client, auth, b)                          # Ruby's own compare-and-swap refuses the second tab
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "stale_revision"}
    ms = _state(client, auth)["missions"]
    assert ms["revision"] == 4 and ms["enabled"] is False and ms["capabilities"] == ON


@pytest.mark.parametrize("body,code,status", [
    ({"op": "approve", "payload": {"revision": 3, "id": "m-3"}}, "invalid:op", 400),
    ({"op": "summary", "payload": {}}, "invalid:op", 400),
    ({"op": "run", "payload": {"revision": 3}}, "invalid:op", 400),
    ({"op": "reset", "payload": {"revision": 3, "lane": "business"}}, "invalid:payload", 400),
    ({"op": "reset"}, "invalid:payload", 400),
    ({"op": "reset", "payload": [3]}, "invalid:payload", 400),
    ({"op": "reset", "payload": {"revision": True}}, "invalid:revision", 400),
    ({"op": "reset", "payload": {"revision": -1}}, "invalid:revision", 400),
    ({"op": "reset", "payload": {"revision": 3.0}}, "invalid:revision", 400),
    ({"op": "reset", "payload": {"revision": "3"}}, "invalid:revision", 400),
    ({"op": "cancel", "payload": {"revision": 3, "id": "../m-1"}}, "invalid:id", 400),
    ({"op": "cancel", "payload": {"revision": 3, "id": "m 1"}}, "invalid:id", 400),
    ({"op": "cancel", "payload": {"revision": 3, "id": ""}}, "invalid:id", 400),
    ({"op": "cancel", "payload": {"revision": 3, "id": "x" * 129}}, "invalid:id", 400),
    ({"op": "feedback", "payload": {"revision": 3, "id": "m-2", "label": "great"}}, "invalid:label", 400),
    ({"op": "decide", "payload": {"revision": 3, "id": "p-1", "accept": "yes"}}, "invalid:accept", 400),
    ({"op": "configure", "payload": {"revision": 3, "enabled": 1, "capabilities": ON}}, "invalid:enabled", 400),
    ({"op": "configure", "payload": {"revision": 3, "enabled": True, "capabilities": {**ON, "send": "auto"}}},
     "invalid:capabilities", 400),
    ({"op": "configure", "payload": {"revision": 3, "enabled": True, "capabilities": {**ON, "local_brief": "always"}}},
     "invalid:capabilities", 400),
    ({"op": "configure", "payload": {"revision": 3, "enabled": True, "capabilities": {"local_brief": "auto"}}},
     "invalid:capabilities", 400),
    ({"op": "configure", "payload": {"revision": 3, "enabled": True, "capabilities": ON, "lanes": ["business"]}},
     "invalid:payload", 400),
    ({"op": "configure", "payload": {"revision": 3, "enabled": True, "capabilities": ON,
                                     "public_disclosure": {"acknowledged_revision": 3}}}, "invalid:payload", 400),
])
def test_malformed_requests_refused_before_ruby_runs(host, core, body, code, status):
    client, auth = host
    _seed()
    r = client.post(f"{BASE}/missions/intent", headers=auth, json={"target_profile": "ruby", **body})
    assert r.status_code == status and r.json() == {"ok": False, "code": code}
    assert _calls() == []


def test_wrong_target_and_body_limits(host, core):
    client, auth = host
    r = _intent(client, auth, "reset", {"revision": 0}, target="assistant")
    assert r.status_code == 403 and r.json()["code"] == "wrong_profile"
    r = client.post(f"{BASE}/missions/intent", headers={**auth, "content-type": "application/json"},
                    content=b"{" + b" " * 20000 + b"}")
    assert r.status_code == 413
    r = client.post(f"{BASE}/missions/intent", headers={**auth, "content-type": "application/json"},
                    content=b'{"target_profile":"ruby","op":"reset","payload":{"revision":NaN}}')
    assert r.status_code == 400 and r.json()["code"] == "bad_json"
    assert _calls() == []


def test_no_change_and_unknown_ids_refused_at_intent(host, core):
    client, auth = host
    _seed()
    r = _intent(client, auth, "configure", {"revision": 3, "enabled": True, "capabilities": ON})
    assert r.status_code == 409 and r.json()["code"] == "no_change"
    for op, payload in (("cancel", {"revision": 3, "id": "m-9"}), ("decide", {"revision": 3, "id": "m-1",
                                                                             "accept": True})):
        r = _intent(client, auth, op, payload)
        assert r.status_code == 404 and r.json()["code"] == "not_found"
    assert _ops() == ["summary"] * 3


def test_public_research_auto_is_ruby_s_decision(host, core):
    client, auth = host
    _setup()
    it = _intent(client, auth, "configure", {"revision": 1, "enabled": True,
                                             "capabilities": {**ON, "public_research": "auto"}})
    assert it.status_code == 200
    assert any("Automatic public research stays off" in x for x in it.json()["effects"])
    r = _commit(client, auth, it.json())
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "disclosure_required"}
    assert _state(client, auth)["missions"]["capabilities"] == OFF


def test_cancel_undo_feedback_decide_reset_through_ruby(host, core):
    client, auth = host
    _seed()
    it = _do(client, auth, "cancel", {"revision": 3, "id": "m-1"})
    assert it["effects"][0] == ("Cancel mission m-1 (conference). Ruby stops all further work on it and unlists its "
                                "prepared files. Nothing is deleted.")   # W4 adds the Hands / Todoist lines after it
    _do(client, auth, "feedback", {"revision": 4, "id": "m-2", "label": "too_late"})
    _do(client, auth, "undo", {"revision": 5, "id": "m-2"})
    it = _do(client, auth, "decide", {"revision": 6, "id": "p-1", "accept": False})
    assert it["effects"][0].startswith("Reject suggestion p-1: prepare missions like this one earlier.")
    _do(client, auth, "reset", {"revision": 7})
    ms = _state(client, auth)["missions"]
    assert ms["revision"] == 8 and ms["proposals"] == []
    assert {m["id"]: m["state"] for m in ms["missions"]} == {"m-1": "cancelled", "m-2": "undone",
                                                            "m-3": "waiting_approval", "m-4": "cancelled"}
    saved = json.loads(STATE.read_text())
    assert saved["decided"] == {} and saved["feedback"] == {}   # reset cleared what was learned
    assert [o for o in _ops() if o != "summary"] == ["cancel", "feedback", "undo", "decide", "reset"]


def test_ruby_denials_pass_through_as_codes_only(host, core):
    client, auth = host
    _seed()
    it = _intent(client, auth, "undo", {"revision": 3, "id": "m-1"}).json()   # m-1 is not complete
    r = _commit(client, auth, it)
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "not_undoable"}
    it = _intent(client, auth, "cancel", {"revision": 3, "id": "m-1"}).json()
    MODE.write_text("text_code")
    r = _commit(client, auth, it)
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "mission_denied"}
    assert "/Users/" not in r.text
