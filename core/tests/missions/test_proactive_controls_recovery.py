"""Fictional Controls recovery races: grant ownership, partial commits and conditional disable."""
import hashlib
import json
from datetime import timedelta
from io import StringIO

import pytest

import proactive_support as W
from ruby.missions import cli, configuration as C, proactive as P, proactive_controls as PC
from test_proactive_controls import NOW, _apply, _new_user, _review, _runtime, _state, _stop, _tree
from test_proactive_controls_revocation import _grant_doc, _settings
from test_proactive_controls_scope import PARTIAL, adapter, commit, enabled


def _journal(data, monkeypatch, interrupted=False):
    grant = P.grant_digest(_grant_doc(data))
    with monkeypatch.context() as m:
        if interrupted:
            def crash(*a, **kw):
                raise OSError
            m.setattr(P, "disable", crash)
        else:
            m.setattr(P, "_purge", lambda d: 0)
        result = _apply(data, _review(data, "disable"), action="disable")
        assert result == ({"ok": False, "code": "internal_oserror"} if interrupted else PARTIAL)
    assert _grant_doc(data)["enabled"] is interrupted
    assert json.loads((_runtime(data) / PC._CLEANUP).read_bytes())["grant"] == grant
    return grant


@pytest.mark.parametrize("interrupted", [False, True])
def test_cli_disable_after_journal_retires_only_receipt(tmp_path, monkeypatch, interrupted):
    data, d, preview = enabled(tmp_path)
    _journal(data, monkeypatch, interrupted)
    stale = adapter(data, "review", action="disable")
    assert cli.main(["--data-dir", str(data), "proactive", "disable"], stdin=StringIO(), stdout=StringIO(),
                    now=NOW + timedelta(minutes=2)) == 0
    assert not preview.exists() and not (d / P.LEDGER).exists()
    before = _tree(data)
    assert commit(data, stale) == {"ok": False, "code": "review_stale"}
    assert adapter(data)["reason"] == "cleanup_pending"
    assert _tree(data) == before
    retry = adapter(data, "review", action="disable")
    out = commit(data, retry)
    assert out == adapter(data) and out["state"] == "off" and out["can_enable"] and not out["can_disable"]
    del before[str((d / PC._CLEANUP).relative_to(data))]
    if interrupted:  # first fire-lock acquisition: the crash preceded it
        before[str((d / P.LOCK).relative_to(data))] = hashlib.sha256(b"").hexdigest()
    assert _tree(data) == before


def test_interrupted_journal_only_accepts_original_grant(tmp_path, monkeypatch):
    data, d, preview = enabled(tmp_path)
    _journal(data, monkeypatch, interrupted=True)
    rv = _review(data, "disable")
    original = _grant_doc(data)
    C.write_private_json(d, P.FILE, dict(original, consent=dict(original["consent"], grant="f" * 64)))
    before = _tree(data)
    assert _apply(data, rv, action="disable") == {"ok": False, "code": "scope_mismatch"}
    assert _tree(data) == before
    C.write_private_json(d, P.FILE, original)
    assert _apply(data, rv, action="disable")["ok"]
    assert not preview.exists() and not (d / PC._CLEANUP).exists() and not _grant_doc(data)["enabled"]


@pytest.mark.parametrize("first_preview", [False, True])
def test_late_preview_for_revoked_grant_is_retryable(tmp_path, first_preview):
    data = _new_user(tmp_path)
    assert _apply(data, _review(data))["ok"]
    d, grant = _runtime(data), P.grant_digest(_grant_doc(data))
    if not first_preview:
        P._write_preview(d, "old", {"grant": grant})
    fd = P._take_lock(d)
    assert fd is not None
    try:
        assert _apply(data, _review(data, "disable"), action="disable") == PARTIAL
        retry = _review(data, "disable")
        P._write_preview(d, "late", {"grant": grant, "kind": "meeting_brief", "title": "fixture-private"})
        assert _apply(data, retry, action="disable") == PARTIAL
    finally:
        P._release_lock(fd)
    off = (d / P.FILE).read_bytes()
    assert adapter(data)["reason"] == "cleanup_pending"
    assert _apply(data, retry, action="disable")["ok"]
    assert not (d / PC._CLEANUP).exists() and not list((d / P.PREVIEW_DIR).iterdir())
    assert (d / P.FILE).read_bytes() == off and _state(data)["can_enable"]


@pytest.mark.parametrize("other", ["foreign", "missing", "wrong_kind", "ledger", "malformed", "bad_receipt", "duplicate_grant"])
def test_blocked_retry_preserves_entire_mixed_store(tmp_path, monkeypatch, other):
    data, d, preview = enabled(tmp_path)
    grant = _journal(data, monkeypatch)
    retry = adapter(data, "review", action="disable")
    P._write_preview(d, "late", {"grant": grant})
    if other == "ledger":
        C.write_private_json(d, P.LEDGER, {"items": {"new": {}}})
    elif other == "bad_receipt":
        (d / PC._CLEANUP).write_text("{}")
    elif other == "duplicate_grant":
        (preview.parent / "late.json").write_text('{"grant":"other","grant":"' + grant + '"}')
    elif other == "malformed":
        (preview.parent / "late.json").write_text("{")
    else:
        P._write_preview(d, "other", {"foreign": {"grant": "0" * 64}, "missing": {},
                                     "wrong_kind": {"grant": grant, "kind": "other_kind"}}[other])
    before = _tree(data)
    st = adapter(data)
    assert st["state"] == "off" and st["reason"] == "cleanup_blocked"
    assert not st["can_enable"] and not st["can_disable"]
    for action in ("enable", "disable"):
        assert adapter(data, "review", action=action) == {"ok": False, "code": "cleanup_blocked"}
    assert commit(data, retry) == {"ok": False, "code": "cleanup_blocked"}
    assert _tree(data) == before


def test_retry_rechecks_foreign_preview_at_fire_lock(tmp_path, monkeypatch):
    data, d, preview = enabled(tmp_path)
    _journal(data, monkeypatch)
    retry = _review(data, "disable")
    lock = P._take_lock

    def racing(path):
        fd = lock(path)
        P._write_preview(d, "late", {"grant": "f" * 64})
        return fd

    monkeypatch.setattr(P, "_take_lock", racing)
    monkeypatch.setattr(P, "_purge", lambda d: pytest.fail("must not purge a changed store"))
    assert _apply(data, retry, action="disable") == {"ok": False, "code": "partial_disable:cleanup_blocked"}
    assert preview.exists() and (d / P.LEDGER).exists() and (d / PC._CLEANUP).exists()
    assert _state(data)["reason"] == "cleanup_blocked"


@pytest.mark.parametrize("start", ["off", "stopped", "already_on"])
def test_failed_grant_only_compensates_our_missions_change(tmp_path, monkeypatch, start):
    data = _new_user(tmp_path)
    original = W.setup_missions(data, now=NOW - timedelta(days=2))
    if start == "off":
        original = C.set_enabled(data, enabled=False, modes=None, now=NOW, revision=original["revision"])
    elif start == "stopped":
        _stop(data, NOW - timedelta(days=1))
    rv = _review(data)
    marker = C.stop_fingerprint(data)

    def fail(*a, **kw):
        assert C.gate_state(data, revision=None, now=NOW, hours=False) is None
        raise OSError("fixture-private")

    monkeypatch.setattr(P, "enable", fail)
    out = _apply(data, rv)
    assert P.load(data) is None and C.stop_fingerprint(data) == marker
    current = _settings(data)
    if start == "already_on":
        assert out == {"ok": False, "code": "internal_oserror"} and current == original
        return
    assert out == {"ok": False, "code": "partial_rollback:internal_oserror"}
    assert not current["enabled"] and current["revision"] == original["revision"] + 2
    assert current["consent_at"] == original["consent_at"] and current["capabilities"] == original["capabilities"]
    assert C.gate_state(data, revision=None, now=NOW, hours=False) == "disabled"
    if start == "stopped":
        assert _review(data)["stop_at"] == rv["stop_at"] is not None
        assert _apply(data, _review(data), ack_stop=False) == {"ok": False, "code": "ack_stop_required"}
        assert C.load(data) == current


@pytest.mark.parametrize("race", ["revision", "same_revision", "raw_bytes", "other_grant", "rollback_error"])
def test_failed_compensation_keeps_original_error_and_other_writer(tmp_path, monkeypatch, race):
    data = _new_user(tmp_path)
    rv, d = _review(data), _runtime(data)
    real, save, seen = P.enable, C.write_private_json, []
    attempts = []

    def race_write(path, name, doc):
        if name == C.CONFIG and seen:
            attempts.append(doc["enabled"])
            if race == "rollback_error":
                raise PermissionError
        save(path, name, doc)

    def fail(*a, **kw):
        doc = _settings(data)
        if race in ("revision", "same_revision"):
            doc["capabilities"]["local_brief"]["mode"] = "auto"
            doc["revision"] += int(race == "revision")
            save(d, C.CONFIG, doc)
        elif race == "raw_bytes":
            (d / C.CONFIG).write_text(json.dumps(doc, indent=2))
        elif race == "other_grant":
            p = P.payload(model=W.MODEL, kinds=("meeting_brief",), days=2)
            real(data, p, digest=P.disclosure(p)[1], now=NOW)
        seen.append(_tree(data))
        raise P.ProactiveError("write_failed")

    monkeypatch.setattr(C, "write_private_json", race_write)
    monkeypatch.setattr(P, "enable", fail)
    assert _apply(data, rv) == {"ok": False, "code": "partial_missions:write_failed"}
    assert attempts == ([False] if race == "rollback_error" else [])
    assert _tree(data) == seen[0] and _settings(data)["enabled"]
    assert (P.load(data) is not None) == (race == "other_grant")


def test_exception_after_grant_replace_is_consent_partial_not_rollback(tmp_path, monkeypatch):
    data = _new_user(tmp_path)
    save = C.write_private_json

    def fail_after_write(d, name, doc):
        save(d, name, doc)
        if name == P.FILE:
            raise OSError

    monkeypatch.setattr(C, "write_private_json", fail_after_write)
    assert _apply(data, _review(data)) == {"ok": False, "code": "partial_consent:internal_oserror"}
    assert _settings(data)["enabled"] and _grant_doc(data)["enabled"]


def test_stop_during_grant_purge_prevents_commit_and_keeps_stop(tmp_path, monkeypatch):
    data = _new_user(tmp_path)
    real = P._purge

    def stop(d):
        _stop(data, NOW - timedelta(seconds=1))
        return real(d)

    monkeypatch.setattr(P, "_purge", stop)
    assert _apply(data, _review(data)) == {"ok": False, "code": "partial_rollback:state_changed"}
    assert P.load(data) is None and not _settings(data)["enabled"]
    assert _state(data)["stop_at"] is not None and (data / "STOP").exists()
