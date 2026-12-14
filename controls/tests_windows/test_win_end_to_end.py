"""End to end through the plugin's own route functions and Ruby's REAL entries as child processes (this platform's
interpreter, the plugin's minimal environment). Skips where Ruby's package cannot be imported yet. Synthetic data."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

import rc_plugin_loader as L
from conftest import NOW, WINDOWS

pytestmark = pytest.mark.usefixtures("need_ruby")
WAL_GOAL = "Synthetic goal only in the WAL"
QUIET = {"schema": "ruby-controls/v1", "profile": "ruby",
         "support": {"preset": "quiet", "checks": "quiet", "nudges": "quiet"}}


def _post(fn, body: dict):
    return L.response(L.run_route(fn(L.Request(json.dumps(body).encode("utf-8")))))


def _store_digest(ws: Path) -> dict:
    """Content hashes; ``-shm`` by size / mtime on Windows (an open SQLite connection may hold byte locks in it)."""
    out = {}
    for p in sorted(ws.glob("ruby.db*")):
        if WINDOWS and p.name.endswith("-shm"):
            st = p.stat()
            out[p.name] = (st.st_size, st.st_mtime_ns)
        else:
            out[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _leftovers(d: Path) -> list:
    return sorted(p.name for p in d.iterdir())


def test_state_answers_a_pinned_contract_without_leaking_paths(api, profile, monkeypatch):
    monkeypatch.setenv("RUBY_NOW", NOW)
    st = L.run_route(api.state())
    assert st["scope"] == {"state": "ruby", "profile": "ruby", "target": "ruby"}, st
    assert "ruby" not in st, st.get("ruby")
    assert st["contract"] == "ruby-controls/v4" and st["describe"]["contract_sha256"] == st["contract_sha256"]
    assert st["describe"]["envelope"] == {"weekday": 12, "weekend": 6, "per_hour": 3, "min_gap_min": 30}
    assert str(profile) not in json.dumps(st) and str(profile.parent.parent) not in json.dumps(st)


def test_settings_preview_commit_and_single_use_intent(api, profile, child_tmp, monkeypatch):
    monkeypatch.setenv("RUBY_NOW", NOW)
    code, pv = _post(api.preview, {"target_profile": "ruby", "base_revision": 0, "settings": QUIET})
    assert code == 200 and pv["ok"] and len(pv["digest"]) == 64, pv
    assert not (profile / "workspace" / "controls" / "settings.json").exists()      # preview writes nothing
    body = {"target_profile": "ruby", "intent": pv["intent"], "base_revision": 0, "digest": pv["digest"],
            "settings": QUIET}
    code, c = _post(api.commit, body)
    assert code == 200 and c["revision"] == 1 and c["loaded"] is False, c
    assert (profile / "workspace" / "controls" / "settings.json").is_file()
    code, again = _post(api.commit, body)                                               # the nonce is single use
    assert code == 409 and again["code"] == "intent_invalid"
    st = L.run_route(api.state())
    assert st["status"]["settings"]["revision"] == 1 and st["status"]["pending"] is True
    if WINDOWS:
        assert _leftovers(child_tmp) == []


def test_control_pause_and_resume(api, profile, monkeypatch):
    monkeypatch.setenv("RUBY_NOW", NOW)
    for action in ("pause_1h", "resume"):
        code, it = _post(api.control_intent, {"target_profile": "ruby", "action": action})
        assert code == 200, it
        code, res = _post(api.control, {"target_profile": "ruby", "action": action, "intent": it["intent"]})
        assert code == 200 and res.get("ok"), res


def test_wrong_target_and_other_profile_are_refused(api, profile, tmp_path):
    code, r = _post(api.preview, {"target_profile": "assistant", "base_revision": 0, "settings": QUIET})
    assert code == 403 and r["code"] == "wrong_profile"
    other = tmp_path / "profiles" / "assistant"
    (other / "workspace").mkdir(parents=True)
    api.test_holder["home"] = other
    code, r = _post(api.preview, {"target_profile": "ruby", "base_revision": 0, "settings": QUIET})
    assert code == 403 and r["code"] == "not_ruby_profile"


def test_v5_state_reads_a_live_wal_store_without_touching_it(api, bridge, profile, child_tmp, monkeypatch):
    """Ruby's own store code makes the store; a goal committed only to the WAL is visible through the v5 bridge's
    private snapshot, and no byte of ruby.db / -wal / -shm changes (Windows: no private copy left in TEMP)."""
    monkeypatch.setenv("RUBY_NOW", "2026-12-12T15:00:00+00:00")
    ws = profile / "workspace"
    c = bridge.store.open_store(ws)
    try:
        c.executescript(bridge.goals.DDL)
        c.execute("PRAGMA wal_autocheckpoint = 0")
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.execute("INSERT INTO goals (slug, title, category, created_at, updated_at) VALUES (?,?,?,?,?)",
                  ("synthetic-wal", WAL_GOAL, "other", "2026-12-12T15:00:00+00:00", "2026-12-12T15:00:00+00:00"))
        c.commit()
        assert (ws / "ruby.db-wal").stat().st_size > 0
        before = _store_digest(ws)
        out = L.run_route(api.v5_state())
        v5 = out.get("v5") or {}
        assert v5.get("ok"), out
        assert v5["contract"] == "ruby-controls/v5"
        assert WAL_GOAL in json.dumps(v5["status"]["goals"]), v5["status"]["goals"]
        assert v5["status"]["ideas"]["engine"] == "none"            # no engine in a test profile
        assert _store_digest(ws) == before
        if WINDOWS:
            assert _leftovers(child_tmp) == []
    finally:
        c.close()


def test_v5_refuses_a_hard_linked_store(api, profile, tmp_path):
    other = tmp_path / "sibling.db"
    sqlite3.connect(str(other)).close()
    try:
        import os
        os.link(other, profile / "workspace" / "ruby.db")
    except OSError:
        pytest.skip("hard links unavailable here")
    assert L.run_route(api.v5_state())["scope"]["state"] == "unsafe_path"


def test_steering_roundtrip_saves_exact_lf_bytes(api, profile, monkeypatch):
    monkeypatch.setenv("RUBY_NOW", NOW)
    text = "Synthetic line one.\r\nSynthetic line two.\r\n"
    code, pv = _post(api.steering_preview, {"target_profile": "ruby", "text": text})
    assert code == 200 and pv["ok"], pv
    code, c = _post(api.steering_commit, {"target_profile": "ruby", "text": text, "intent": pv["intent"],
                                          "digest": pv["digest"], "base_sha": pv["base_sha"]})
    assert code == 200 and c.get("saved"), c
    disk = (profile / "workspace" / "PROACTIVE_PREFERENCES.md").read_bytes()
    assert disk == b"Synthetic line one.\nSynthetic line two.\n"
    assert c["sha"] == hashlib.sha256(disk).hexdigest()
    st = L.run_route(api.v5_state())["v5"]["status"]["steering"]
    assert st["sha"] == c["sha"] and st["text"] == disk.decode("utf-8")


def test_v5_without_the_bridge_is_needs_v5(api, profile):
    (profile / "scripts" / "ruby_controls_goals.py").unlink()
    assert L.run_route(api.v5_state())["v5"] == {"ok": False, "code": "needs_v5"}
