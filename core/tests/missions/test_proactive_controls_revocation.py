"""Review-to-confirm races, STOP disclosure and partial outcomes on fictional workspaces."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta

import pytest

import proactive_support as W
import proactive_world as PW
from ruby import win_io
from ruby.missions import configuration as C, proactive as P, proactive_controls as PC, worker
from test_proactive_controls import NOW, _apply, _new_user, _review, _runtime, _script, _state, _stop, _tree
from test_proactive_controls_scope import PARTIAL, adapter, commit, enabled


def _settings(data):
    doc = C.load(data)
    assert doc is not None
    return doc


def _grant_doc(data):
    doc = P.load(data)
    assert doc is not None
    return doc


@pytest.mark.parametrize("change", ["fire", "stop", "hold", "settings", "expiry"])
def test_disable_tracks_the_grant_not_other_changes(tmp_path, change):
    data = _new_user(tmp_path)
    now = NOW + timedelta(minutes=1)
    started = now - timedelta(days=7) + timedelta(seconds=1) if change == "expiry" else NOW
    assert _apply(data, _review(data, now=started), now=started)["ok"]
    rv = _review(data, "disable", now=now)
    assert rv["state"] == "on"
    if change == "fire":
        result = worker.run(data, now=now, prep_model=PW.ScriptedModel(_script()))
        assert result["proactive"]["prepared"] == 1, result
    elif change == "stop":
        _stop(data, now)
    elif change == "hold":
        (data / "HOLD").write_text("{}")
    elif change == "settings":
        C.set_enabled(data, enabled=False, modes=None, revision=_settings(data)["revision"], now=now)
    else:
        assert _state(data, now + timedelta(seconds=2))["state"] == "expired"
    d = _runtime(data)
    protected = [p for p in (d / C.CONFIG, data / "STOP", data / "HOLD") if p.exists()]
    before = [p.read_bytes() for p in protected]
    later = now + timedelta(seconds=2)
    out = _apply(data, rv, action="disable", now=later)
    assert out == _state(data, later) and out["state"] == "off" and not out["can_disable"]
    assert not list((d / P.PREVIEW_DIR).glob("*.json")) and not (d / P.LEDGER).exists()
    assert not _grant_doc(data)["enabled"] and [p.read_bytes() for p in protected] == before


@pytest.mark.parametrize("at_lock", [False, True])
def test_new_grant_with_identical_terms_never_inherits_disable(tmp_path, monkeypatch, at_lock):
    data = _new_user(tmp_path)
    assert _apply(data, _review(data))["ok"]
    rv = _review(data, "disable")
    old = _grant_doc(data)["consent"]["grant"]
    real = C.locked

    def replace():
        PW.consent(data, now=NOW, kinds=("meeting_brief",))
        assert _grant_doc(data)["consent"]["grant"] != old
        C.write_private_json(_runtime(data), P.LEDGER, {"items": {}})

    @contextmanager
    def racing(path):
        with real(path) as d:
            replace()
            yield d

    if at_lock:
        monkeypatch.setattr(C, "locked", racing)
    else:
        replace()
    assert _apply(data, rv, action="disable") == {"ok": False, "code": "state_changed" if at_lock else "review_stale"}
    assert _grant_doc(data)["enabled"] and (_runtime(data) / P.LEDGER).exists()
    assert not (_runtime(data) / PC._CLEANUP).exists()


def test_disable_still_binds_action_and_expires(tmp_path):
    data = _new_user(tmp_path)
    earlier = NOW - timedelta(days=8)
    assert _apply(data, _review(data, now=earlier), now=earlier)["ok"]
    enable, disable = _review(data), _review(data, "disable")
    before = _tree(data)
    stale = {"ok": False, "code": "review_stale"}
    assert _apply(data, enable, action="disable") == stale
    assert _apply(data, disable) == stale
    assert _apply(data, disable, action="disable", now=NOW + timedelta(seconds=120)) == stale
    assert _tree(data) == before


def test_adapter_retry_follows_same_receipt_despite_hold_and_partial_cleanup(tmp_path, monkeypatch):
    data, d, preview = enabled(tmp_path)
    original = adapter(data, "review", action="disable")
    unlink = type(preview).unlink

    def blocked(path, *a, **kw):
        if path == preview:
            raise PermissionError
        return unlink(path, *a, **kw)

    with monkeypatch.context() as m:
        m.setattr(type(preview), "unlink", blocked)
        assert _apply(data, _review(data, "disable"), action="disable") == PARTIAL
    off = (d / P.FILE).read_bytes()
    assert commit(data, original) == {"ok": False, "code": "review_stale"}
    retry = adapter(data, "review", action="disable")
    assert retry["reason"] == "cleanup_pending"
    (data / "HOLD").write_text("{}")
    (d / P.LEDGER).unlink()
    out = commit(data, retry)
    assert out == adapter(data) and out["state"] == "off" and out["reason"] == "held"
    assert not preview.exists() and (d / P.FILE).read_bytes() == off
    assert (data / "HOLD").read_text() == "{}" and not out["can_disable"]


@pytest.mark.parametrize("drafts", ["auto", "ask", "off"])
def test_stop_effect_names_the_modes_that_can_resume(tmp_path, drafts):
    data = _new_user(tmp_path)
    old = W.setup_missions(data, now=NOW - timedelta(days=2), modes={"local_drafts": drafts})
    _stop(data, NOW - timedelta(days=1))
    marker = (data / "STOP").read_bytes()
    rv = _review(data)
    line = next(s for s in rv["effects"] if s.startswith("A STOP from "))
    assert "Missions and these briefs" in line and "nothing else resumes" not in line
    assert "local_brief auto" in line and "deadline_check auto" in line and "public_research" not in line
    if drafts == "off":
        assert "local_drafts" not in line
    else:
        assert f"local_drafts {drafts}" in line
    assert _apply(data, rv, ack_stop=False) == {"ok": False, "code": "ack_stop_required"}
    assert C.load(data) == old
    assert _apply(data, rv)["state"] == "on"
    assert C.gate_state(data, revision=None, now=NOW, hours=False) is None
    assert _apply(data, _review(data, "disable"), action="disable")["state"] == "off"
    assert _settings(data)["capabilities"] == old["capabilities"] and (data / "STOP").read_bytes() == marker
    assert C.gate_state(data, revision=None, now=NOW, hours=False) is None


def test_stop_first_setup_has_no_modes_to_resume(tmp_path):
    data = _new_user(tmp_path)
    _stop(data, NOW - timedelta(days=1))
    line = next(s for s in _review(data)["effects"] if s.startswith("A STOP from "))
    assert "Missions and these briefs" in line and "all Missions modes stay off" in line
    assert "nothing else resumes" not in line


def test_failed_brief_write_after_stop_reports_rollback(tmp_path, monkeypatch):
    data = _new_user(tmp_path)
    _stop(data, NOW - timedelta(days=1))
    marker = (data / "STOP").read_bytes()
    rv = _review(data)
    real = win_io.replace

    def refuse(src, dst):
        if dst == _runtime(data) / P.FILE:
            raise PermissionError
        return real(src, dst)

    monkeypatch.setattr(win_io, "replace", refuse)
    assert _apply(data, rv) == {"ok": False, "code": "partial_rollback:internal_permissionerror"}
    st = _state(data)
    assert st["state"] == "off" and not st["setup_required"] and st["enable_required"] and st["stop_at"] == rv["stop_at"]
    assert not _settings(data)["enabled"] and C.gate_state(data, revision=None, now=NOW, hours=False) == "disabled"
    assert (data / "STOP").read_bytes() == marker and P.load(data) is None


def test_partial_missions_never_overwrites_a_later_settings_writer(tmp_path, monkeypatch):
    data = _new_user(tmp_path)
    rv = _review(data)
    real = C.set_enabled
    saved = []

    def race(*a, **kw):
        doc = real(*a, **kw)
        saved.append(real(data, enabled=True, modes=W.MODES, revision=doc["revision"], now=NOW))
        return doc

    monkeypatch.setattr(C, "set_enabled", race)
    assert _apply(data, rv) == {"ok": False, "code": "partial_missions:state_changed"}
    assert C.load(data) == saved[0] and P.load(data) is None


def test_unreadable_missions_after_consent_is_not_verified_success(tmp_path, monkeypatch):
    data = _new_user(tmp_path)
    rv = _review(data)
    d = _runtime(data)
    real = win_io.open_file

    def fail_read(path, *args, **kwargs):
        if path == d / C.CONFIG and (d / P.FILE).exists():
            raise PermissionError
        return real(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(win_io, "open_file", fail_read)
        assert _apply(data, rv) == {"ok": False, "code": "partial_consent:config_unreadable"}
    assert _grant_doc(data)["enabled"] and _state(data)["state"] == "on"


def test_hold_at_consent_preserves_exact_partial_after_stop(tmp_path, monkeypatch):
    data = _new_user(tmp_path)
    _stop(data, NOW - timedelta(days=1))
    rv = _review(data)
    real = P.enable

    def race(*a, **kw):
        (data / "HOLD").write_text("{}")
        return real(*a, **kw)

    monkeypatch.setattr(P, "enable", race)
    assert _apply(data, rv) == {"ok": False, "code": "partial_rollback:missions_held"}
    st = _state(data)
    assert st["reason"] == "held" and st["state"] == "off" and st["stop_at"] == rv["stop_at"]
    assert _settings(data)["consent_at"] is None and not _settings(data)["enabled"]
    assert (data / "STOP").exists() and (data / "HOLD").exists() and P.load(data) is None


def test_stop_does_not_offer_expired_or_excluded_modes_as_resuming(tmp_path):
    data = _new_user(tmp_path)
    doc = W.setup_missions(data, now=NOW - timedelta(days=2))
    doc["capabilities"]["local_drafts"]["expires"] = C._iso(NOW - timedelta(days=1))
    doc["capabilities"]["deadline_check"]["lanes"] = []
    C.write_private_json(_runtime(data), C.CONFIG, doc)
    _stop(data, NOW - timedelta(hours=1))
    rv = _review(data)
    line = next(s for s in rv["effects"] if s.startswith("A STOP from "))
    assert "local_brief auto" in line and "local_drafts" not in line and "deadline_check" not in line
    assert "local_drafts auto" in " ".join(rv["effects"])  # configured choice is retained
    assert _apply(data, rv)["ok"] and _settings(data)["capabilities"] == doc["capabilities"]
