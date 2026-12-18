"""Narrow Controls consent: real adapter processes, fictional local documents, no CLI or tool calls."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

import proactive_support as W

from ruby.missions import configuration as C, proactive as P, proactive_controls as PC
from test_proactive_controls import CORE, _apply, _new_user, _review, _runtime, _state, _stop, _tree, NOW


def adapter(data, op="state", **payload):
    proc = subprocess.run([sys.executable, "-I", "-B", str(CORE / "scripts/ruby_mission_control.py"),
                           "--data-dir", str(data)], capture_output=True, text=True, timeout=30,
                          input=json.dumps({"op": "proactive_" + op, "payload": payload}),
                          env={"HOME": str(data.parents[3]), "PATH": "/usr/bin:/bin"})
    result = json.loads(proc.stdout)
    assert proc.returncode == (0 if result["ok"] else 1)
    assert "fixture-private" not in proc.stdout + proc.stderr
    return result


def commit(data, review, action="disable"):
    return adapter(data, "apply", action=action, stamp=review["stamp"], ack_missions=False, ack_stop=False)


def enabled(tmp_path):
    data = _new_user(tmp_path)
    now = datetime.now(timezone.utc)
    assert _apply(data, _review(data, now=now), now=now)["ok"]
    d = _runtime(data)
    (d / P.PREVIEW_DIR).mkdir(mode=0o700)
    C.write_private_json(d / P.PREVIEW_DIR, "sample.json", {"title": "fixture-private"})
    C.write_private_json(d, P.LEDGER, {"items": {}})
    return data, d, d / P.PREVIEW_DIR / "sample.json"


def foreign(data, *, expired=False, **options):
    doc = P.load(data)
    assert doc is not None
    options.setdefault("kinds", ("meeting_brief",))
    if "route_sha256" in options:
        # Foreign schemas have no valid constructor here; simulate one on disk and require refusal.
        doc["research"] = {"route_sha256": options["route_sha256"]}
        doc["kinds"] = list(options["kinds"])
        doc["days"] = options.get("days", doc["days"])
        p = P._payload_of(doc)
    else:
        p = P.payload(model=W.MODEL, **options)
    when = datetime.now(timezone.utc) - timedelta(days=10 if expired else 1)
    doc.update(p, updated_at=C._iso(when))
    doc["consent"].update(at=C._iso(when), expires_at=C._iso(when + timedelta(days=p["days"])),
                          digest=doc["consent"]["digest"] if "research" in doc else P.disclosure(p)[1])
    C.write_private_json(_runtime(data), P.FILE, doc)
    if "research" in doc:
        with pytest.raises(P.ProactiveError):
            P.load(data)
    else:
        assert P.load(data) == doc


@pytest.mark.parametrize("options", [
    {"kinds": ("other_kind",), "route_sha256": "a" * 64, "days": 2},
    {"kinds": ("meeting_brief", "other_preview"), "route_sha256": "b" * 64},
    {"calls": 11}, {"previews": 4}, {"horizon_hours": 70}, {"days": 6}, {"route_sha256": "c" * 64},
])
@pytest.mark.parametrize("epoch", ["active", "expired", "stopped"])
def test_adapter_preserves_other_scope(tmp_path, options, epoch):
    data, d, preview = enabled(tmp_path)
    prior = adapter(data, "review", action="disable")
    foreign(data, expired=epoch == "expired", **options)
    if epoch == "stopped":
        _stop(data, datetime.now(timezone.utc) - timedelta(hours=1))
    before = _tree(data)
    st = adapter(data)
    assert (st["state"], st["reason"], st["can_enable"], st["can_disable"], st["expires_at"]) == (
        "invalid", "scope_mismatch", False, False, None)
    for action in ("enable", "disable"):
        assert adapter(data, "review", action=action) == {"ok": False, "code": "scope_mismatch"}
        assert commit(data, prior, action) == {"ok": False, "code": "scope_mismatch"}
    assert _tree(data) == before


@pytest.mark.parametrize("edit", ["duplicate_kind", "expiry", "original_scope", "foreign_digest"])
def test_original_scope_is_not_reconstructed_from_defaults(tmp_path, edit):
    data, d, preview = enabled(tmp_path)
    doc = P.load(data)
    assert doc is not None
    if edit == "duplicate_kind":
        doc["kinds"] *= 2
        with pytest.raises(P.ProactiveError):
            P.disclosure(P._payload_of(doc))
    elif edit == "expiry":
        at = datetime.fromisoformat(doc["consent"]["at"])
        doc["consent"]["expires_at"] = C._iso(at + timedelta(days=8))
    elif edit == "original_scope":
        doc.update(calls_per_fire=10)  # payload and digest now disagree
    else:
        doc["consent"]["digest"] = P.disclosure({**PC.scope_payload(W.MODEL), "days": 2})[1]
    C.write_private_json(d, P.FILE, doc)
    before = _tree(data)
    st = _state(data)
    assert st["reason"] == "scope_mismatch" and not st["can_disable"] and not st["can_enable"]
    assert _tree(data) == before


def test_adapter_review_only_excludes_unrelated_pricing(tmp_path):
    data = _new_user(tmp_path)
    review = adapter(data, "review", action="enable")
    original, digest = P.disclosure(PC.scope_payload(W.MODEL))
    assert not any("price" in s for s in original)
    assert all(s in review["effects"] for s in original)
    assert not any(word in " ".join(review["effects"]) for word in ("price", "fees", "web_search"))
    assert adapter(data, "apply", action="enable", stamp=review["stamp"], ack_missions=True, ack_stop=False)["ok"]
    grant = P.load(data)
    assert grant is not None
    assert grant["consent"]["digest"] == digest and P._payload_of(grant) == PC.scope_payload(W.MODEL)
    assert "research" not in grant


PARTIAL = {"ok": False, "code": "partial_disable:cleanup_pending"}


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="requires unprivileged directory permissions")
@pytest.mark.parametrize("mode", [0o500, 0])
def test_adapter_partial_disable_retries_while_held(tmp_path, mode):
    data, d, preview = enabled(tmp_path)
    _stop(data, datetime.now(timezone.utc) - timedelta(days=1))
    (data / "HOLD").write_text("{}")
    protected = [d / C.CONFIG, data / "STOP", data / "HOLD"]
    before = [p.read_bytes() for p in protected]
    preview.parent.chmod(mode)
    try:
        rv = adapter(data, "review", action="disable")
        if not mode:
            assert "0 stored" not in " ".join(rv["effects"])
        assert commit(data, rv) == PARTIAL
        off = (d / P.FILE).read_bytes()
        assert json.loads(off)["enabled"] is False
        st = adapter(data)
        assert (st["state"], st["reason"], st["can_enable"], st["can_disable"]) == (
            "off", "cleanup_pending", False, True)
        assert adapter(data, "review", action="enable") == {"ok": False, "code": "cleanup_pending"}
        retry = adapter(data, "review", action="disable")
        assert "already off" in " ".join(retry["effects"]) and commit(data, retry) == PARTIAL
    finally:
        preview.parent.chmod(0o700)
    assert preview.exists()
    rv = adapter(data, "review", action="disable")
    assert "1 stored" in " ".join(rv["effects"])
    out = commit(data, rv)
    assert out == adapter(data) and out["state"] == "off" and out["reason"] == "held" and not out["can_disable"]
    assert not preview.exists() and not (d / P.LEDGER).exists() and (d / P.FILE).read_bytes() == off
    assert [p.read_bytes() for p in protected] == before
    assert commit(data, rv) == {"ok": False, "code": "already_off"}


@pytest.mark.parametrize("change", ["new_grant", "different_off", "missing_grant", "new_ledger", "new_preview"])
def test_cleanup_receipt_does_not_transfer(tmp_path, monkeypatch, change):
    data, d, preview = enabled(tmp_path)
    original = P.load(data)
    assert original is not None
    with monkeypatch.context() as m:
        m.setattr(P, "_purge", lambda d: 0)  # silent partial: verify both stores, not the reported count
        assert _apply(data, _review(data, "disable"), action="disable") == PARTIAL
    rv = adapter(data, "review", action="disable")
    assert rv["reason"] == "cleanup_pending"
    if change == "new_grant":
        original["consent"]["grant"] = "a" * 64
        C.write_private_json(d, P.FILE, original)
    elif change == "different_off":
        off = json.loads((d / P.FILE).read_bytes())
        C.write_private_json(d, P.FILE, dict(off, updated_at=C._iso(NOW + timedelta(days=1))))
    elif change == "missing_grant":
        (d / P.FILE).unlink()
    elif change == "new_ledger":
        C.write_private_json(d, P.LEDGER, {"items": {"new": {"kind": "other_preview"}}})
    else:
        C.write_private_json(preview.parent, preview.name, {"grant": "b" * 64, "kind": "other_kind"})
    before = _tree(data)
    if change == "different_off":
        assert commit(data, rv) == {"ok": False, "code": "review_stale"}
        fresh = adapter(data, "review", action="disable")
        assert fresh["reason"] == "cleanup_pending" and _tree(data) == before
        off = (d / P.FILE).read_bytes()
        assert commit(data, fresh)["ok"] and (d / P.FILE).read_bytes() == off
        assert not preview.exists() and not (d / P.LEDGER).exists()
        return
    code = "cleanup_blocked" if change in ("new_ledger", "new_preview") else "scope_mismatch"
    assert commit(data, rv) == {"ok": False, "code": code}
    assert adapter(data, "review", action="disable") == {"ok": False, "code": code}
    assert _tree(data) == before


@pytest.mark.parametrize("remaining", ["ledger", "preview"])
def test_no_unowned_cleanup_even_on_enable(tmp_path, remaining):
    data, d, preview = enabled(tmp_path)
    if remaining == "ledger":
        preview.unlink()
    else:
        (d / P.LEDGER).unlink()
    C.write_private_json(d, P.FILE, {"schema": P.SCHEMA, "enabled": False, "updated_at": C._iso(NOW)})
    before = _tree(data)
    st = _state(data)
    assert st["reason"] == "scope_mismatch" and not st["can_enable"] and not st["can_disable"]
    assert _tree(data) == before


@pytest.mark.parametrize("remaining", ["ledger", "preview"])
def test_disabled_receipt_survives_one_remaining_store(tmp_path, monkeypatch, remaining):
    data, d, preview = enabled(tmp_path)
    ledger = d / P.LEDGER

    def incomplete(_d):
        (preview if remaining == "ledger" else ledger).unlink()
        return 1

    with monkeypatch.context() as m:
        m.setattr(P, "_purge", incomplete)
        assert _apply(data, _review(data, "disable"), action="disable") == PARTIAL
    off = (d / P.FILE).read_bytes()
    assert adapter(data)["reason"] == "cleanup_pending"
    rv = adapter(data, "review", action="disable")
    out = commit(data, rv)
    assert out["ok"] and out["can_enable"] and not out["can_disable"]
    assert (d / P.FILE).read_bytes() == off and not ledger.exists() and not preview.exists()


def test_retry_never_purges_without_an_inventory(tmp_path, monkeypatch):
    data, d, preview = enabled(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(P, "_purge", lambda _d: 0)
        assert _apply(data, _review(data, "disable"), action="disable") == PARTIAL
    before = _tree(data)
    real = type(preview).iterdir

    def cannot_list(path):
        if path == preview.parent:
            raise PermissionError
        return real(path)

    with monkeypatch.context() as m:
        m.setattr(type(preview), "iterdir", cannot_list)
        m.setattr(P, "_purge", lambda _d: pytest.fail("no deletion with an unknown inventory"))
        rv = _review(data, "disable")
        assert _apply(data, rv, action="disable") == PARTIAL
    assert _tree(data) == before
