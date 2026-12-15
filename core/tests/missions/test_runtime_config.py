"""W2 runtime lane: opt-in configuration, compare-and-swap, enrollment rules, invalidation hook and the Controls
command adapter (in-process and through the real ``scripts/ruby_mission_control.py`` subprocess)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from datetime import timedelta
from pathlib import Path

import pytest

from ruby.missions import configuration as C, policy, service, worker
from test_runtime_support import (CID, GOAL_CANARY, NOW, TITLE_CANARY, enroll, local_catalog, make_ws, public_catalog,
                                  record, tree)
from test_winjoin_support import WINDOWS, add_foreign_ace, assert_owner_only, child_env, restore_owner_only

CORE = Path(__file__).resolve().parents[2]
CONTROL = CORE / "scripts" / "ruby_mission_control.py"
ALL_OFF = {n: "off" for n in policy.EXECUTABLE}
SUGGESTED = {"local_brief": "auto", "local_drafts": "auto", "deadline_check": "auto", "public_research": "off"}


def cmd(data, op, payload=None, now=NOW):
    return service.command(data, op, {} if payload is None else payload, now=now)


@pytest.fixture(autouse=True)
def no_bridge(monkeypatch):
    """Each test imports the shipped reply bridge afresh (not enrolled here: its ``invalidate`` is True and creates
    nothing); tests that need another bridge behaviour install a double."""
    monkeypatch.delitem(sys.modules, C.BRIDGE_MODULE, raising=False)


def test_missing_settings_mean_disabled_and_nothing_is_created(tmp_path):
    data = make_ws(tmp_path)
    before = tree(data.parent)
    s = cmd(data, "summary")
    assert s == {"ok": True, "revision": 0, "enabled": False, "capabilities": ALL_OFF, "missions": [],
                 "proposals": [], "gate": "not_set_up"}
    assert worker.run(data, now=NOW) == {"status": "disabled"}
    for op, payload in (("configure", {"revision": 1, "enabled": True, "capabilities": SUGGESTED}),
                        ("cancel", {"revision": 1, "id": "m-" + "0" * 24}), ("reset", {"revision": 1}),
                        ("feedback", {"revision": 1, "id": "m-" + "0" * 24, "label": "useful"})):
        assert cmd(data, op, payload) == {"ok": False, "code": "not_set_up"}
    with pytest.raises(C.ConfigError) as exc:
        C.setup(data, {"lanes": ["business"], "cleanup_consent": False}, revision=3, now=NOW)
    assert exc.value.code == "not_set_up"
    assert tree(data.parent) == before and not (data / "missions").exists()


def test_setup_needs_a_firewall_policy_and_stays_disabled(tmp_path):
    bare = make_ws(tmp_path, environment=None, name="bare")
    with pytest.raises(C.ConfigError) as exc:
        C.setup(bare, {"lanes": ["business"], "cleanup_consent": False}, revision=0, now=NOW)
    assert exc.value.code == "firewall_unconfigured" and not (bare / "missions").exists()
    data = make_ws(tmp_path)
    doc = C.setup(data, {"lanes": ["business"], "cleanup_consent": True}, revision=0, now=NOW)
    assert doc["enabled"] is False and doc["environment"] == "synthetic" and doc["profile"] == "ruby"
    assert doc["capabilities"] == {n: {"mode": "off"} for n in policy.EXECUTABLE}
    rt = data / "missions" / "runtime"
    assert_owner_only(data / "missions", directory=True)           # POSIX 0700/0600; Windows owner + DACL
    assert_owner_only(rt, directory=True)
    assert_owner_only(rt / "config.json", directory=False)
    assert worker.run(data, now=NOW) == {"status": "disabled"}
    assert not (data / "missions" / "ledger.db").exists()


def test_compare_and_swap_refuses_stale_and_replayed_intents(tmp_path):
    data = make_ws(tmp_path)
    doc = enroll(data)
    rev = doc["revision"]
    intent = {"revision": rev, "enabled": True, "capabilities": dict(SUGGESTED, local_drafts="ask")}
    assert cmd(data, "configure", intent) == {"ok": True}
    assert cmd(data, "configure", intent) == {"ok": False, "code": "stale_revision"}      # replayed tab
    assert cmd(data, "configure", dict(intent, revision=rev + 5)) == {"ok": False, "code": "stale_revision"}
    assert cmd(data, "configure", dict(intent, revision=True)) == {"ok": False, "code": "bad_revision"}
    s = cmd(data, "summary")
    assert s["revision"] == rev + 1 and s["capabilities"]["local_drafts"] == "ask"


def test_configure_changes_modes_only_and_never_broadens(tmp_path):
    data = make_ws(tmp_path)
    doc = enroll(data, caps={"missions_per_day": 2})
    raw = json.loads((data / "missions" / "runtime" / "config.json").read_text())
    raw["capabilities"]["local_brief"]["expires"] = "2027-03-01T00:00:00-05:00"     # narrower expiry set locally
    raw["capabilities"]["local_brief"]["lanes"] = ["business"]
    C.write_private_json(data / "missions" / "runtime", "config.json", raw)
    rev = doc["revision"]
    full = {"revision": rev, "enabled": True, "capabilities": SUGGESTED}
    for extra in ({"lanes": ["personal", "business"]}, {"caps": {"missions_per_day": 3}}, {"path": "/tmp/x"},
                  {"catalogs": {}}, {"disclosure": {}}, {"module": "os"}):
        assert cmd(data, "configure", {**full, **extra}) == {"ok": False, "code": "bad_payload"}
    partial = {"revision": rev, "enabled": True, "capabilities": {"local_brief": "auto"}}
    assert cmd(data, "configure", partial) == {"ok": False, "code": "bad_capabilities"}
    wild = {"revision": rev, "enabled": True, "capabilities": dict(SUGGESTED, local_brief="always")}
    assert cmd(data, "configure", wild) == {"ok": False, "code": "bad_capabilities"}
    research_on = {"revision": rev, "enabled": True, "capabilities": dict(SUGGESTED, public_research="auto")}
    assert cmd(data, "configure", research_on) == {"ok": False, "code": "disclosure_required"}
    assert cmd(data, "configure", dict(full, enabled=False)) == {"ok": True}
    after = C.load(data)
    assert after["lanes"] == ["business"] and after["caps"] == {"missions_per_day": 2}
    assert after["capabilities"]["local_brief"] == {"mode": "auto", "lanes": ["business"],
                                                    "expires": "2027-03-01T00:00:00-05:00"}
    assert after["catalogs"] == doc["catalogs"] and after["events"] == doc["events"] and not after["enabled"]


def test_enrollment_rules_and_stable_occurrence_identity(tmp_path):
    data = make_ws(tmp_path)
    doc = enroll(data)
    rev = lambda: C.load(data)["revision"]  # noqa: E731
    eid = "hsf:2027-main"
    assert doc["events"][eid]["revision"] == 1
    cases = [(record("m1", kind="other"), "unsupported_kind"),
             (record("x", catalog_id="cat-none"), "catalog_missing"),
             (record("x", kind="deadline"), "catalog_kind_mismatch"), (record("x", lane="personal"), "lane_disabled"),
             ({**record("x"), "attendees": ["a@b"]}, "event_fields"), (record("bad id"), "event_identity"),
             (record("x", deadline="2027-02-20 17:00"), "event_deadline")]
    for rec, code in cases:
        with pytest.raises(C.ConfigError) as exc:
            C.put_event(data, rec, revision=rev(), now=NOW, replace=False)
        assert exc.value.code == code, rec
    with pytest.raises(C.ConfigError) as exc:
        C.put_event(data, record(), revision=rev(), now=NOW, replace=False)
    assert exc.value.code == "event_exists"
    C.put_event(data, record(), revision=rev(), now=NOW, replace=True)                # unchanged: same revision
    assert C.load(data)["events"][eid]["revision"] == 1
    C.put_event(data, record(deadline="2027-02-20T18:00:00-05:00"), revision=rev(), now=NOW, replace=True)
    assert C.load(data)["events"][eid]["revision"] == 2                               # moved: new generation
    C.remove_event(data, eid, revision=rev(), now=NOW)
    assert eid not in C.load(data)["events"] and C.load(data)["retired"][eid] == 2
    C.put_event(data, record(), revision=rev(), now=NOW, replace=False)               # re-add continues
    assert C.load(data)["events"][eid]["revision"] == 3
    cat = local_catalog()
    cat["sources"][0]["as_of"] = "2027-02-11"
    C.put_catalog(data, cat, revision=rev(), now=NOW, replace=True)                   # catalog change -> new gen
    assert C.load(data)["events"][eid]["revision"] == 4
    with pytest.raises(C.ConfigError) as exc:
        C.remove_catalog(data, CID, revision=rev(), now=NOW)
    assert exc.value.code == "catalog_in_use"
    evil = public_catalog()
    evil["sources"][0]["url"] = "https://169.254.169.254/latest"
    with pytest.raises(C.ConfigError) as exc:
        C.put_catalog(data, evil, revision=rev(), now=NOW, replace=False)
    assert exc.value.code == "catalog_invalid"
    meeting = dict(local_catalog("cat-meet"), kind="meeting")
    C.put_catalog(data, meeting, revision=rev(), now=NOW, replace=False)
    C.put_event(data, record("m1", kind="meeting", catalog_id="cat-meet"), revision=rev(), now=NOW, replace=False)
    assert any(e["kind"] == "meeting" for e in C.event_list(C.load(data)))


def test_disclosure_is_exact_and_voided_by_a_changed_public_source(tmp_path):
    data = make_ws(tmp_path)
    doc = enroll(data, catalogs=[local_catalog(), public_catalog()], disclose=False)
    assert C.engine_settings(doc)["public_disclosure"] == {}
    with pytest.raises(C.ConfigError) as exc:
        C.acknowledge_disclosure(data, digest="0" * 64, revision=doc["revision"], now=NOW)
    assert exc.value.code == "disclosure_changed"
    doc = C.acknowledge_disclosure(data, digest=C.disclosure_digest(doc), revision=doc["revision"], now=NOW)
    p1 = doc["policy_revision"]
    assert C.engine_settings(doc)["public_disclosure"] == {"acknowledged_revision": p1}
    assert cmd(data, "configure", {"revision": doc["revision"], "enabled": True,
                                   "capabilities": dict(SUGGESTED, public_research="auto")}) == {"ok": True}
    doc = C.load(data)
    cat = public_catalog()
    cat["allowed_hosts"].append("extra.hsf.example")
    cat["sources"].append({"id": "extra", "role": "reference", "format": "ruby_text/1",
                           "url": "https://extra.hsf.example/notes.txt"})
    doc = C.put_catalog(data, cat, revision=doc["revision"], now=NOW, replace=True)
    assert not C.disclosure_current(doc) and C.engine_settings(doc)["public_disclosure"] == {}
    assert doc["policy_revision"] > p1
    perms = policy.effective_permissions(C.engine_settings(doc), now=NOW)
    assert perms["capabilities"]["public_research"]["lanes"]["business"]["reason"] == "disclosure_not_acknowledged"


def _bridge(monkeypatch, behaviour, calls):
    mod = types.ModuleType(C.BRIDGE_MODULE)

    def invalidate(data, *, now):
        calls.append((Path(data), now, json.loads((Path(data) / "missions" / "runtime" / "config.json").read_text())
                      ["revision"]))
        if behaviour == "raise":
            raise RuntimeError("bridge detail")
        return behaviour
    mod.invalidate = invalidate
    monkeypatch.setitem(sys.modules, C.BRIDGE_MODULE, mod)


def test_invalidation_runs_before_policy_input_and_cancellation_changes(tmp_path, monkeypatch):
    data = make_ws(tmp_path)
    doc = enroll(data)
    worker.run(data, now=NOW)
    mid = cmd(data, "summary")["missions"][0]["id"]
    calls = []
    _bridge(monkeypatch, True, calls)
    rev = doc["revision"]
    assert cmd(data, "configure", {"revision": rev, "enabled": True, "capabilities": SUGGESTED}) == {"ok": True}
    assert calls[-1][2] == rev                                     # called while the old document was in force
    assert cmd(data, "feedback", {"revision": rev + 1, "id": mid, "label": "useful"}) == {"ok": True}
    assert len(calls) == 1                                         # learning feedback is not a policy change
    assert cmd(data, "cancel", {"revision": rev + 2, "id": mid}) == {"ok": True}
    assert len(calls) == 2 and cmd(data, "summary")["missions"][0]["state"] == "cancelled"

    (data / C.AUTHORITY_DIR).mkdir(mode=0o700)                     # reply lane state exists
    # W4 gatefix: a failed invalidation refuses every widening or no-op change unchanged ...
    for behaviour in (False, "raise", None):
        _bridge(monkeypatch, behaviour, calls)
        before = C.load(data)
        res = cmd(data, "configure", {"revision": before["revision"], "enabled": True, "capabilities": SUGGESTED})
        assert res == {"ok": False, "code": "invalidate_failed"} and C.load(data) == before
        assert not C.fence_present(data)
    monkeypatch.setitem(sys.modules, C.BRIDGE_MODULE, None)       # simulate missing bridge even when shipped
    before = C.load(data)
    with pytest.raises(C.ConfigError) as exc:
        C.put_event(data, record("other"), revision=before["revision"], now=NOW, replace=False)
    assert exc.value.code == "bridge_unavailable" and C.load(data) == before
    # ... while turning Missions off applies behind the durable local fence (test_gatefix_runtime.py has the rest).
    _bridge(monkeypatch, False, calls)
    assert cmd(data, "configure", {"revision": before["revision"], "enabled": False, "capabilities": SUGGESTED}) == {
        "ok": True, "revocations_pending": True}
    assert C.load(data)["enabled"] is False and C.fence_present(data)
    (data / C.AUTHORITY_DIR).rmdir()
    _bridge(monkeypatch, True, calls)
    assert C.reconcile(data, now=NOW) is True and not C.fence_present(data)
    assert cmd(data, "summary").get("revocations_pending") is None


def test_unsafe_paths_are_refused_never_fixed(tmp_path):
    data = make_ws(tmp_path)
    enroll(data)
    link = tmp_path / "link-ws"
    link.symlink_to(data, target_is_directory=True)
    assert cmd(link, "summary") == {"ok": False, "code": "unsafe_path"}
    assert cmd(Path("relative/ws"), "summary") == {"ok": False, "code": "bad_data_dir"}
    cfg = data / "missions" / "runtime" / "config.json"
    if WINDOWS:                                       # a foreign read ACE (mode bits do not describe a DACL there)
        add_foreign_ace(cfg)
    else:
        os.chmod(cfg, 0o644)
    assert cmd(data, "summary") == {"ok": False, "code": "unsafe_path"}
    if not WINDOWS:
        assert cfg.stat().st_mode & 0o777 == 0o644                  # refused, never fixed
    assert worker.run(data, now=NOW) == {"status": "refused", "reason": "unsafe_path"}
    if WINDOWS:
        restore_owner_only(cfg)
    else:
        os.chmod(cfg, 0o600)
    assert cmd(data, "summary")["ok"] is True
    os.link(cfg, tmp_path / "hard")
    assert cmd(data, "summary") == {"ok": False, "code": "unsafe_path"}
    os.unlink(tmp_path / "hard")
    real = tmp_path / "elsewhere.json"
    real.write_bytes(cfg.read_bytes())
    if not WINDOWS:
        os.chmod(real, 0o600)
    cfg.unlink()
    cfg.symlink_to(real)
    assert cmd(data, "summary") == {"ok": False, "code": "unsafe_path"}


def test_summary_and_receipts_carry_no_text_titles_or_paths(tmp_path):
    data = make_ws(tmp_path)
    enroll(data)
    worker.run(data, now=NOW)
    s = cmd(data, "summary")
    assert [m["state"] for m in s["missions"]] == ["complete"] and s["missions"][0]["kind"] == "conference"
    blob = json.dumps(s)
    for canary in (TITLE_CANARY, GOAL_CANARY, str(data), "Harbor", "Mira", "DRAFT"):
        assert canary not in blob
    assert set(s) == {"ok", "revision", "enabled", "capabilities", "missions", "proposals", "gate"}
    assert cmd(data, "approve", {"revision": s["revision"], "id": s["missions"][0]["id"]}) == {
        "ok": False, "code": "unknown_op"}


def _control(data, request, *, args=None, env=None, cwd=None):
    argv = [sys.executable, "-B", str(CONTROL)] + (["--data-dir", str(data)] if args is None else args)
    body = request if isinstance(request, (bytes, str)) else json.dumps(request)
    p = subprocess.run(argv, input=body if isinstance(body, bytes) else body.encode(), capture_output=True,
                       timeout=60, env=child_env({"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(data.parent),
                                                  "TMPDIR": os.environ.get("TMPDIR", "/tmp"), **(env or {})}),
                       cwd=cwd or str(data.parent))
    return p.returncode, json.loads(p.stdout.decode()), p.stderr.decode()


def test_control_script_contract_through_a_real_subprocess(tmp_path):
    data = make_ws(tmp_path)
    doc = enroll(data)
    rc, out, err = _control(data, {"op": "summary", "payload": {}})
    assert rc == 0 and out["ok"] and out["revision"] == doc["revision"] and out["enabled"], err
    rc, out, _ = _control(data, {"op": "configure", "payload": {"revision": doc["revision"] - 1, "enabled": False,
                                                                "capabilities": SUGGESTED}})
    assert (rc, out) == (1, {"code": "stale_revision", "ok": False})
    rc, out, _ = _control(data, {"op": "configure", "payload": {"revision": doc["revision"], "enabled": False,
                                                                "capabilities": SUGGESTED}})
    assert (rc, out) == (0, {"ok": True}) and C.load(data)["enabled"] is False
    assert _control(data, b"{not json")[:2] == (1, {"code": "bad_request", "ok": False})
    assert _control(data, {"op": "summary", "payload": {}, "path": "/etc"})[:2] == (1, {"code": "bad_request",
                                                                                        "ok": False})
    assert _control(data, {"op": "summary", "payload": {}}, args=["--data-dir", "rel/ws"])[:2] == (
        2, {"code": "usage", "ok": False})
    assert _control(data, {"op": "summary", "payload": {}}, args=["--data-dir", str(data), "--x"])[0] == 2
    assert _control(data, b" " * (70 * 1024))[:2] == (1, {"code": "request_too_large", "ok": False})


def test_control_script_ignores_ambient_imports(tmp_path):
    data = make_ws(tmp_path)
    enroll(data)
    evil = tmp_path / "evil"
    (evil / "ruby" / "missions").mkdir(parents=True)
    marker = tmp_path / "imported-evil"
    payload = f"open({str(marker)!r}, 'w').write('x')\n"
    for rel in ("ruby/__init__.py", "ruby/missions/__init__.py", "ruby/missions/service.py"):
        (evil / rel).write_text(payload)
    for env, cwd in (({"PYTHONPATH": str(evil)}, None), ({}, str(evil))):
        rc, out, err = _control(data, {"op": "summary", "payload": {}}, env=env, cwd=cwd)
        assert rc == 0 and out["ok"], err
    assert not marker.exists()


def test_stale_settings_after_disable_reenable_keep_one_ledger_binding(tmp_path):
    data = make_ws(tmp_path)
    doc = enroll(data)
    assert worker.run(data, now=NOW)["completed"]
    later = NOW + timedelta(minutes=10)
    assert cmd(data, "configure", {"revision": doc["revision"], "enabled": False, "capabilities": SUGGESTED},
               now=later) == {"ok": True}
    assert worker.run(data, now=later) == {"status": "disabled"}
    doc = C.load(data)
    assert cmd(data, "configure", {"revision": doc["revision"], "enabled": True, "capabilities": SUGGESTED},
               now=later) == {"ok": True}
    out = worker.run(data, now=later + timedelta(minutes=10))
    assert out["status"] == "ran" and out["completed"] == [] and out["admitted"] == []
