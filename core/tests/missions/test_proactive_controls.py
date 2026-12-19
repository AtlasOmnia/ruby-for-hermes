"""Beta 8 approval screen, runtime side: Controls records or withdraws the one fixed personal meeting-brief consent.

Covers ``proactive_state`` / ``proactive_review`` / ``proactive_apply`` (:mod:`ruby.missions.proactive_controls`
through :func:`ruby.missions.service.command` and the real adapter script): first-time personal setup, the separate
Missions and STOP acknowledgements, HOLD / malformed / future STOP, existing settings kept, stale / replayed /
duplicate applies, disable that keeps Missions on, content-free replies. All data is invented; no network is used.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import proactive_support as W
import proactive_world as PW
from ruby.missions import configuration as C, proactive as P, proactive_controls as PC, service, worker
from test_proactive_prep import MEET, NOW, RELATED

STATE_KEYS = {"state", "setup_required", "enable_required", "stop_at", "expires_at", "can_enable", "can_disable",
              "reason"}
BRIEF_SCRIPT = {"choice": [{"action": 2, "terms": [], "records": [1]}],
                "brief": [{"known": [1], "questions": ["Which date suits?"], "missing": []}]}
CORE = Path(__file__).resolve().parents[2]


def _cmd(data, op, payload=None, now=NOW):
    return service.command(data, op, {} if payload is None else payload, now=now)


def _state(data, now=NOW):
    out = _cmd(data, "proactive_state", now=now)
    assert out["ok"] is True and set(out) == STATE_KEYS | {"ok"}, out
    return out


def _review(data, action="enable", now=NOW):
    return _cmd(data, "proactive_review", {"action": action}, now=now)


def _apply(data, rv, *, action="enable", now=NOW, ack_missions=None, ack_stop=None, stamp=None):
    want_m = action == "enable" and (rv["setup_required"] or rv["enable_required"])
    want_s = action == "enable" and rv["stop_at"] is not None
    return _cmd(data, "proactive_apply", {"action": action, "stamp": stamp or rv["stamp"],
                                          "ack_missions": want_m if ack_missions is None else ack_missions,
                                          "ack_stop": want_s if ack_stop is None else ack_stop}, now=now)


def _new_user(tmp_path, records=(MEET, *RELATED)):
    data = W.make_workspace(tmp_path)
    PW.put_snapshot(data, now=NOW, records=list(records))
    return data


def _stop(data, at):
    (data / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s" + "1" * 16, "at": at.isoformat(), "by": "phone",
                                           "command": "stop", "source": {}}))


def _tree(path: Path) -> dict:
    """Every entry under ``path`` with the sha256 of each file (bytes), for nothing-changed assertions. The tick
    store's SQLite ``-wal`` / ``-shm`` sidecars are left out: the existing firewall check (``muse_boundary.policy``,
    also behind the Missions summary gate) opens that store read-side."""
    out = {}
    for root, dirs, files in os.walk(path):
        for n in dirs:
            out[os.path.relpath(os.path.join(root, n), path)] = "dir"
        for n in files:
            if n in ("ruby.db-wal", "ruby.db-shm"):
                continue
            p = os.path.join(root, n)
            # Windows forbids a second read of byte zero while the configuration lock is held.
            # A regular zero-byte lock has exactly the empty hash; still compare every entry.
            empty_lock = (os.name == "nt" and n == "config.lock" and not os.path.islink(p)
                          and os.path.isfile(p) and os.stat(p).st_size == 0)
            out[os.path.relpath(p, path)] = hashlib.sha256(b"" if empty_lock else Path(p).read_bytes()).hexdigest()
    return out


def _runtime(data):
    return data / "missions" / "runtime"


def _script():
    return json.loads(json.dumps(BRIEF_SCRIPT))


# ---------------------------------------------------------------- first use

def test_new_user_state_and_review_create_nothing_and_name_every_choice(tmp_path):
    data = _new_user(tmp_path)
    before = _tree(data)
    st = _state(data)
    assert st == {"ok": True, "state": "off", "setup_required": True, "enable_required": True, "stop_at": None,
                  "expires_at": None, "can_enable": True, "can_disable": False, "reason": None}
    rv = _review(data)
    assert rv["ok"] is True and set(rv) == STATE_KEYS | {"ok", "stamp", "effects"}
    assert len(rv["stamp"]) == 64 and set(rv["stamp"]) <= set("0123456789abcdef")
    text = "\n".join(rv["effects"])
    assert "First-time personal setup" in text and "every Missions mode off" in text and "cleanup off" in text
    assert "Turn Ruby Missions on (separate choice)" in text
    assert "Kinds: meeting_brief." in text and "web_search" not in text
    assert "No web search or web pages" in text and "does not turn Missions off" in text
    assert "does not register that schedule" in text      # the job itself stays a separate rubyctl step
    assert _review(data, "disable") == {"ok": False, "code": "already_off"}
    assert _tree(data) == before                          # reading, reviewing: nothing created or changed


def test_new_user_with_old_stop_needs_both_separate_acknowledgements(tmp_path):
    data = _new_user(tmp_path)
    _stop(data, NOW - timedelta(days=3))
    stop_bytes = (data / "STOP").read_bytes()
    rv = _review(data)
    assert rv["ok"] and rv["stop_at"] == (NOW - timedelta(days=3)).isoformat() and rv["setup_required"]
    assert any(line.startswith(f"A STOP from {rv['stop_at']} is on record") for line in rv["effects"])
    before = _tree(data)
    for m, s, code in ((False, True, "ack_missions_required"), (True, False, "ack_stop_required"),
                       (False, False, "ack_missions_required")):
        assert _apply(data, rv, ack_missions=m, ack_stop=s) == {"ok": False, "code": code}
    assert _tree(data) == before                          # no implicit setup, enable or resume
    out = _apply(data, rv)
    assert out["ok"] is True and out["state"] == "on" and not out["setup_required"] and not out["enable_required"]
    assert out["stop_at"] is None and out["can_disable"] and out["reason"] == "already_on"
    assert out["expires_at"] == (NOW + timedelta(days=7)).isoformat(timespec="seconds")
    doc = C.load(data)
    assert doc["enabled"] and doc["lanes"] == ["personal"] and doc["retention"]["cleanup_consent"] is False
    assert {n: doc["capabilities"][n]["mode"] for n in doc["capabilities"]} == {
        "local_brief": "off", "local_drafts": "off", "deadline_check": "off", "public_research": "off"}
    assert doc["catalogs"] == {} and doc["events"] == {} and doc["consent_at"] == NOW.isoformat(timespec="seconds")
    cons = P.load(data)
    assert cons["lanes"] == ["personal"] and cons["kinds"] == ["meeting_brief"]
    assert (cons["horizon_hours"], cons["calls_per_fire"], cons["previews_per_day"], cons["days"]) == (72, 12, 3, 7)
    assert "research" not in cons and cons["model"] == W.MODEL
    assert (data / "STOP").read_bytes() == stop_bytes     # STOP never cleared, renamed or rewritten


def test_controls_consent_then_a_real_fire_prepares_one_local_brief(tmp_path):
    data = _new_user(tmp_path)
    assert _apply(data, _review(data))["state"] == "on"
    model = PW.ScriptedModel(_script())
    out = worker.run(data, now=NOW + timedelta(minutes=3), prep_model=model)
    assert out["proactive"]["prepared"] == 1, out
    assert [k for k, _ in model.requests] == ["choice", "brief"]


def test_apply_runs_no_model_no_research_and_writes_no_preview(tmp_path, monkeypatch):
    from ruby.missions import proactive_local as PL

    def boom(*_a, **_k):
        raise AssertionError("no model request from an apply")
    monkeypatch.setattr(PL, "_transport", boom)
    monkeypatch.setattr(P, "LocalModel", boom)
    monkeypatch.setattr(P, "step", boom)
    assert not hasattr(P, "HermesResearch")
    data = _new_user(tmp_path)
    assert _apply(data, _review(data))["ok"] is True
    assert not (_runtime(data) / P.LEDGER).exists() and not (_runtime(data) / P.PREVIEW_DIR).exists()


def test_firewall_unconfigured_refuses_enable_and_creates_nothing(tmp_path):
    data = _new_user(tmp_path)
    (data / "collectors.json").unlink()
    before = _tree(data)
    st = _state(data)
    assert st["can_enable"] is False and st["reason"] == "firewall_unconfigured"
    assert _review(data) == {"ok": False, "code": "firewall_unconfigured"}
    assert _tree(data) == before


# ---------------------------------------------------------------- stamp: short-lived, bound, single use

def test_stamp_expires_before_120_seconds_and_binds_the_action(tmp_path):
    data = _new_user(tmp_path)
    rv = _review(data)
    assert _apply(data, rv, now=NOW + timedelta(seconds=120)) == {"ok": False, "code": "review_stale"}
    assert _apply(data, rv, stamp="0" * 64) == {"ok": False, "code": "review_stale"}
    assert _apply(data, rv, stamp=rv["stamp"].upper()) == {"ok": False, "code": "bad_payload"}
    assert C.load(data) is None
    assert _apply(data, rv, now=NOW + timedelta(seconds=89))["ok"] is True


def test_replayed_or_duplicate_apply_is_refused_and_changes_nothing(tmp_path):
    data = _new_user(tmp_path)
    rv = _review(data)
    assert _apply(data, rv)["ok"] is True
    after = _tree(data)
    assert _apply(data, rv) == {"ok": False, "code": "already_on"}
    off = _review(data, "disable")
    assert _apply(data, off, action="disable")["state"] == "off"
    after_off = _tree(data)
    assert _apply(data, off, action="disable") == {"ok": False, "code": "already_off"}
    assert _apply(data, rv) == {"ok": False, "code": "review_stale"}   # an old enable review never revives
    assert _tree(data) == after_off and after != after_off


@pytest.mark.parametrize("change", ["stop", "hold_then_gone", "missions_setup", "consent", "config_bump"])
def test_any_change_between_review_and_apply_voids_the_stamp(tmp_path, change):
    data = _new_user(tmp_path)
    if change in ("consent", "config_bump"):
        W.setup_missions(data, now=NOW)
    rv = _review(data)
    assert rv["ok"], rv
    if change == "stop":
        _stop(data, NOW - timedelta(hours=1))
    elif change == "hold_then_gone":
        (data / "HOLD").write_text("{}")
        assert _apply(data, rv) == {"ok": False, "code": "held"}
        assert C.load(data) is None
        (data / "HOLD").unlink()           # the reviewed snapshot is back exactly: the stamp is valid again
        assert _apply(data, rv)["ok"] is True
        return
    elif change == "missions_setup":
        W.setup_missions(data, now=NOW)
    elif change == "consent":
        PW.consent(data, now=NOW - timedelta(days=8), kinds=("meeting_brief",))     # an expired consent appears
    elif change == "config_bump":
        doc = C.load(data)
        C.bump(data, revision=doc["revision"], now=NOW, invalidates=False)
    before = _tree(data)
    out = _apply(data, rv, ack_missions=rv["setup_required"] or rv["enable_required"], ack_stop=False)
    assert out == {"ok": False, "code": "review_stale"}
    assert _tree(data) == before


def test_concurrent_setup_after_the_stamp_check_is_a_refused_partial_free_race(tmp_path, monkeypatch):
    data = _new_user(tmp_path)
    rv = _review(data)
    real = C.setup

    def racing(d, payload, *, revision, now):
        real(d, payload, revision=0, now=now)              # another writer wins the compare-and-swap
        return real(d, payload, revision=revision, now=now)
    monkeypatch.setattr(C, "setup", racing)
    assert _apply(data, rv) == {"ok": False, "code": "stale_revision"}
    assert not (_runtime(data) / P.FILE).exists()


def test_a_change_during_apply_is_named_as_a_partial_and_the_state_surfaces_it(tmp_path, monkeypatch):
    data = _new_user(tmp_path)
    rv = _review(data)
    real = C.set_enabled

    def racing(*a, **k):
        out = real(*a, **k)
        PW.consent(data, now=NOW - timedelta(days=8), kinds=("meeting_brief",))     # consent file changes
        return out
    monkeypatch.setattr(C, "set_enabled", racing)
    assert _apply(data, rv) == {"ok": False, "code": "partial_missions:state_changed"}
    st = _state(data)
    assert st["setup_required"] is False and st["enable_required"] is False and st["state"] == "expired"


# ---------------------------------------------------------------- HOLD and STOP

def test_hold_refuses_enable_but_disable_works_and_hold_is_untouched(tmp_path):
    data = PW.make_world(tmp_path, now=NOW, records=[MEET])
    PW.consent(data, now=NOW, kinds=("meeting_brief",))
    (data / "HOLD").write_text("{}")
    hold = (data / "HOLD").read_bytes()
    st = _state(data)
    assert st["state"] == "on" and st["can_enable"] is False and st["can_disable"] is True
    out = _apply(data, _review(data, "disable"), action="disable")
    assert out["ok"] is True and out["state"] == "off" and out["reason"] == "held"
    assert (data / "HOLD").read_bytes() == hold and C.load(data)["enabled"] is True


@pytest.mark.parametrize("with_hold", [False, True])
def test_malformed_stop_is_distinct_and_ends_the_consent_even_under_a_hold(tmp_path, with_hold):
    data = PW.make_world(tmp_path, now=NOW, records=[MEET])
    PW.consent(data, now=NOW - timedelta(hours=1), kinds=("meeting_brief",))
    (data / "STOP").write_text("not json")
    if with_hold:
        (data / "HOLD").write_text("{}")
    st = _state(data)
    assert st["state"] == "stopped" and st["can_disable"] is True     # never "on" behind a HOLD (review N3)
    assert st["stop_at"] is None
    assert _apply(data, _review(data, "disable"), action="disable")["state"] == "off"
    st = _state(data)
    assert st["can_enable"] is False and st["reason"] == "stop_invalid" and st["stop_at"] is None
    assert (data / "STOP").read_text() == "not json"


def test_future_stop_is_distinct_and_refuses_enable(tmp_path):
    data = _new_user(tmp_path)
    _stop(data, NOW + timedelta(hours=2))
    st = _state(data)
    assert st["can_enable"] is False and st["reason"] == "stop_future"
    assert st["stop_at"] == (NOW + timedelta(hours=2)).isoformat()


def test_resume_after_stop_with_missions_on_keeps_modes_and_records_a_fresh_consent(tmp_path):
    data = PW.make_world(tmp_path, now=NOW - timedelta(days=2), records=[MEET, *RELATED])
    PW.consent(data, now=NOW - timedelta(days=2), kinds=("meeting_brief",))
    _stop(data, NOW - timedelta(days=1))
    old = C.load(data)
    st = _state(data)
    assert st["state"] == "stopped" and st["enable_required"] is True and st["setup_required"] is False
    rv = _review(data)
    text = "\n".join(rv["effects"])
    assert "Resume Ruby Missions after the STOP below" in text and "local_brief auto" in text
    assert "replaces the earlier stopped brief consent" in text
    assert _apply(data, rv, ack_stop=False) == {"ok": False, "code": "ack_stop_required"}
    out = _apply(data, rv)
    assert out["ok"] is True and out["state"] == "on" and out["stop_at"] is None
    new = C.load(data)
    assert new["consent_at"] == NOW.isoformat(timespec="seconds") and new["capabilities"] == old["capabilities"]
    assert new["lanes"] == old["lanes"] and new["retention"] == old["retention"] and new["enabled"] is True
    assert C.gate_state(data, revision=None, now=NOW, hours=False) is None


def test_stop_only_after_the_brief_consent_needs_the_stop_ack_but_not_missions(tmp_path):
    data = PW.make_world(tmp_path, now=NOW - timedelta(days=2), records=[MEET])
    PW.consent(data, now=NOW - timedelta(days=2), kinds=("meeting_brief",))
    _stop(data, NOW - timedelta(days=1))
    doc = C.load(data)
    doc = C.set_enabled(data, enabled=False, modes=None, revision=doc["revision"], now=NOW - timedelta(hours=1))
    C.set_enabled(data, enabled=True, modes=None, revision=doc["revision"], now=NOW - timedelta(hours=1))
    st = _state(data)
    assert st["state"] == "stopped" and st["enable_required"] is False and st["stop_at"] is not None
    rv = _review(data)
    assert any("resumes these briefs after that STOP" in x for x in rv["effects"])
    assert _apply(data, rv, ack_missions=True) == {"ok": False, "code": "ack_missions_unexpected"}
    rev = C.load(data)["revision"]
    assert _apply(data, rv)["state"] == "on" and C.load(data)["revision"] == rev    # Missions untouched


# ---------------------------------------------------------------- existing settings

def test_existing_disabled_missions_keep_their_settings_and_are_disclosed(tmp_path):
    data = W.make_workspace(tmp_path)
    doc = C.setup(data, {"lanes": ["personal"], "cleanup_consent": True}, revision=0, now=NOW)
    doc = C.set_enabled(data, enabled=True, modes=dict(W.MODES, local_drafts="ask"), revision=doc["revision"],
                        now=NOW)
    doc = C.set_enabled(data, enabled=False, modes=None, revision=doc["revision"], now=NOW)
    rv = _review(data)
    text = "\n".join(rv["effects"])
    assert "First-time" not in text and "Turn Ruby Missions on" in text
    assert "local_drafts ask" in text and "packet cleanup consent yes" in text
    assert _apply(data, rv)["state"] == "on"
    new = C.load(data)
    assert new["capabilities"] == doc["capabilities"] and new["retention"] == doc["retention"] and new["enabled"]


def test_enabling_missions_with_wider_lanes_or_web_mode_is_refused(tmp_path):
    data = W.make_workspace(tmp_path)
    doc = C.setup(data, {"lanes": ["personal", "business"], "cleanup_consent": False}, revision=0, now=NOW)
    assert _state(data)["reason"] == "missions_lanes_wider"
    f = PC._facts(data, NOW)
    f["doc"] = dict(doc, lanes=["personal"], capabilities=dict(doc["capabilities"], public_research={"mode": "ask"}))
    assert PC.state_of(f)["reason"] == "missions_web_mode"


def test_pending_revocations_refuse_enable(tmp_path):
    data = W.make_workspace(tmp_path)
    C.setup(data, {"lanes": ["personal"], "cleanup_consent": False}, revision=0, now=NOW)
    (_runtime(data) / C.FENCE).write_text("{}")
    os.chmod(_runtime(data) / C.FENCE, 0o600)
    assert _state(data)["reason"] == "revocations_pending"


# ---------------------------------------------------------------- on / expired / invalid / disable

def test_disable_deletes_previews_keeps_missions_on_and_says_so(tmp_path):
    data = _new_user(tmp_path)
    _apply(data, _review(data))
    assert worker.run(data, now=NOW + timedelta(minutes=3), prep_model=PW.ScriptedModel(_script()))[
        "proactive"]["prepared"] == 1
    rev = C.load(data)["revision"]
    st = _state(data)
    assert st["can_enable"] is False and st["reason"] == "already_on" and st["can_disable"] is True
    assert _review(data) == {"ok": False, "code": "already_on"}
    rv = _review(data, "disable")
    assert rv["effects"][0].endswith("(1 stored on this computer).")
    assert rv["effects"][1].startswith("Ruby Missions stay on: this does not turn Missions off")
    assert _apply(data, rv, action="disable", ack_missions=True) == {"ok": False, "code": "ack_missions_unexpected"}
    assert _apply(data, rv, action="disable", ack_stop=True) == {"ok": False, "code": "ack_stop_unexpected"}
    out = _apply(data, rv, action="disable")
    assert out["ok"] is True and out["state"] == "off" and out["can_enable"] is True and out["expires_at"] is None
    assert list((_runtime(data) / P.PREVIEW_DIR).iterdir()) == []
    doc = C.load(data)
    assert doc["enabled"] is True and doc["revision"] == rev


def test_expired_consent_is_never_renewed_without_an_explicit_apply(tmp_path):
    data = PW.make_world(tmp_path, now=NOW - timedelta(days=8), records=[MEET])
    PW.consent(data, now=NOW - timedelta(days=8), kinds=("meeting_brief",))
    before = _tree(data)
    st = _state(data)
    assert st["state"] == "expired" and st["can_enable"] is True and st["enable_required"] is False
    _review(data)
    assert _tree(data) == before
    out = _apply(data, _review(data))
    assert out["state"] == "on" and out["expires_at"] == (NOW + timedelta(days=7)).isoformat(timespec="seconds")


@pytest.mark.parametrize("raw", [b"{", pytest.param(b"[" * 200000 + b"]" * 200000, id="deep-400k"), b'{"schema": "x"}'])
def test_invalid_consent_file_can_only_be_turned_off(tmp_path, raw):
    data = PW.make_world(tmp_path, now=NOW, records=[MEET])
    f = _runtime(data) / P.FILE
    f.write_bytes(raw)
    os.chmod(f, 0o600)
    st = _state(data)
    assert st["state"] == "invalid" and st["can_enable"] is False and st["reason"] == "proactive_invalid"
    assert st["can_disable"] is True
    assert _apply(data, _review(data, "disable"), action="disable")["state"] == "off"


def test_missions_off_with_consent_on_is_refused_never_a_silent_resume(tmp_path):
    data = PW.make_world(tmp_path, now=NOW, records=[MEET])
    PW.consent(data, now=NOW, kinds=("meeting_brief",))
    doc = C.load(data)
    C.set_enabled(data, enabled=False, modes=None, revision=doc["revision"], now=NOW)
    st = _state(data)
    assert st["state"] == "on" and st["enable_required"] is True and st["reason"] == "missions_off"


# ---------------------------------------------------------------- boundary: shapes and content

@pytest.mark.parametrize("op,payload,code", [
    ("proactive_state", {"x": 1}, "bad_payload"),
    ("proactive_review", {"action": "enable", "lanes": ["work"]}, "bad_payload"),
    ("proactive_review", {"action": "renew"}, "bad_action"),
    ("proactive_apply", {"action": "enable", "stamp": "a" * 64, "ack_missions": 1, "ack_stop": False},
     "bad_payload"),
    ("proactive_apply", {"action": "enable", "stamp": "a" * 63, "ack_missions": True, "ack_stop": False},
     "bad_payload"),
    ("proactive_apply", {"action": "enable", "stamp": "a" * 64, "ack_missions": True}, "bad_payload"),
    ("proactive_apply", {"action": "enable", "stamp": "a" * 64, "ack_missions": True, "ack_stop": False,
                         "kinds": ["other_kind"]}, "bad_payload"),
])
def test_exact_payload_shapes(tmp_path, op, payload, code):
    data = _new_user(tmp_path)
    before = _tree(data)
    assert _cmd(data, op, payload) == {"ok": False, "code": code}
    assert _tree(data) == before


def test_replies_never_carry_items_titles_or_paths(tmp_path):
    data = _new_user(tmp_path)
    for out in (_state(data), _review(data), _review(data), _apply(data, _review(data))):
        blob = json.dumps(out)
        for secret in (MEET["title"], RELATED[0]["title"], RELATED[1]["subject"], str(tmp_path), "lease"):
            assert secret not in blob


def test_real_adapter_end_to_end_state_review_apply(tmp_path):
    data = _new_user(tmp_path)

    def call(op, payload):
        env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
        p = subprocess.run([sys.executable, "-I", "-B", str(CORE / "scripts" / "ruby_mission_control.py"),
                            "--data-dir", str(data)], input=json.dumps({"op": op, "payload": payload}),
                           capture_output=True, text=True, env=env, timeout=60)
        return p.returncode, json.loads(p.stdout)
    rc, st = call("proactive_state", {})
    assert rc == 0 and set(st) == STATE_KEYS | {"ok"} and st["setup_required"] is True
    rc, rv = call("proactive_review", {"action": "enable"})
    assert rc == 0 and rv["ok"] is True
    rc, bad = call("proactive_apply", {"action": "enable", "stamp": rv["stamp"], "ack_missions": False,
                                       "ack_stop": False})
    assert (rc, bad) == (1, {"ok": False, "code": "ack_missions_required"})
    rc, out = call("proactive_apply", {"action": "enable", "stamp": rv["stamp"], "ack_missions": True,
                                       "ack_stop": False})
    assert rc == 0 and out["state"] == "on" and set(out) == STATE_KEYS | {"ok"}
    rc, again = call("proactive_apply", {"action": "enable", "stamp": rv["stamp"], "ack_missions": True,
                                         "ack_stop": False})
    assert (rc, again) == (1, {"ok": False, "code": "already_on"})


def _stop_on_lock(monkeypatch, data, nth=1):
    """A STOP lands just as the ``nth`` configuration lock of the apply is taken (after the stamp check)."""
    real = C.locked
    seen = []

    class Racing:
        def __init__(self, d):
            self.cm = real(d)

        def __enter__(self):
            out = self.cm.__enter__()
            seen.append(1)
            if len(seen) == nth:
                _stop(data, NOW - timedelta(minutes=1))
            return out

        def __exit__(self, *exc):
            return self.cm.__exit__(*exc)
    monkeypatch.setattr(C, "locked", Racing)


def test_a_stop_landing_under_the_lock_does_not_block_disable(tmp_path, monkeypatch):
    data = PW.make_world(tmp_path, now=NOW, records=[MEET])
    PW.consent(data, now=NOW, kinds=("meeting_brief",))
    rv = _review(data, "disable")
    _stop_on_lock(monkeypatch, data)
    out = _apply(data, rv, action="disable")
    doc = P.load(data)
    assert out == _state(data) and out["state"] == "off" and doc is not None and not doc["enabled"]
    assert json.loads((data / "STOP").read_bytes())["at"] == (NOW - timedelta(minutes=1)).isoformat()


@pytest.mark.parametrize("nth,code", [(1, "partial_setup:stop_changed"), (2, "partial_setup:stop_changed"),
                                      (3, "partial_rollback:state_changed")])
def test_a_stop_landing_mid_apply_refuses_the_next_step_and_names_the_partial(tmp_path, monkeypatch, nth, code):
    data = _new_user(tmp_path)
    rv = _review(data)
    _stop_on_lock(monkeypatch, data, nth)      # 1 = setup, 2 = Missions on (binds the STOP shown), 3 = consent
    assert _apply(data, rv) == {"ok": False, "code": code}
    assert not (_runtime(data) / P.FILE).exists()
    st = _state(data)        # setup remains, but Missions cannot keep running past this new STOP
    assert st["setup_required"] is False and st["state"] == "off" and st["enable_required"] is True
    assert st["stop_at"] is not None and C.gate_state(data, revision=None, now=NOW, hours=False) == "disabled"


def test_an_apply_that_is_not_in_force_afterwards_is_reported_not_masked(tmp_path, monkeypatch):
    data = _new_user(tmp_path)
    rv = _review(data)
    monkeypatch.setattr(P, "enable", lambda *a, **k: {"ok": True})
    assert _apply(data, rv) == {"ok": False, "code": "partial_consent:not_in_force"}


def test_a_disable_that_is_not_in_force_afterwards_is_reported_not_masked(tmp_path, monkeypatch):
    data = PW.make_world(tmp_path, now=NOW, records=[MEET])
    PW.consent(data, now=NOW, kinds=("meeting_brief",))
    rv = _review(data, "disable")
    monkeypatch.setattr(P, "disable", lambda *a, **k: {"ok": True})
    assert _apply(data, rv, action="disable") == {"ok": False, "code": "partial_disable:not_in_force"}
