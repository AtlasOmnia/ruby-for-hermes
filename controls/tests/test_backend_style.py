"""Check-in style (``follow_through.check_in_style``) through the REAL host route, auth guard and plugin mount, with
this core's real entry script and a real tick in a synthetic profile (invented data only): describe -> preview ->
nonce-bound commit -> tick acknowledgement -> status; refusals leave the file untouched. Against an older Ruby (no
``check_in_styles`` in its description) the field is refused by Ruby itself and nothing is saved."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

from conftest import RUBY_HOME

BASE = "/api/plugins/ruby-controls"
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
NOW = "2026-12-07T07:30:00-05:00"


def _s(style=None, tone="default"):
    ft = {"tone": tone}
    if style is not None:
        ft["check_in_style"] = style
    return {"schema": "ruby-controls/v4", "profile": "ruby",
            "intensity": {"default": "close", "schedule": [], "custom": None}, "override": None,
            "hours": {"timezone": "America/New_York", "days": {d: {"start": "08:00", "end": "22:00"} for d in DAYS},
                      "evening_from": "19:00", "quiet_extra": [], "busy_suppression": False},
            "follow_through": ft}


def _state(client, auth):
    return client.get(f"{BASE}/state", headers=auth).json()


def _preview(client, auth, settings, base=None):
    if base is None:
        st = _state(client, auth)["status"]
        base = st.get("revision") if isinstance(st.get("revision"), int) else (st.get("settings") or {}).get("revision", 0)
    return client.post(f"{BASE}/preview", headers=auth,
                       json={"target_profile": "ruby", "base_revision": base, "settings": settings})


def _commit(client, auth, pv, settings):
    return client.post(f"{BASE}/commit", headers=auth, json={"target_profile": "ruby", "intent": pv["intent"],
                       "base_revision": pv["base_revision"], "digest": pv["digest"], "settings": settings})


def _tick(now):
    env = {"HERMES_HOME": str(RUBY_HOME), "PATH": "/usr/bin:/bin", "RUBY_NOW": now, "LANG": "C.UTF-8",
           "RUBY_NO_NETWORK": "1"}
    p = subprocess.run([sys.executable, "-I", "-B", str(RUBY_HOME / "scripts" / "ruby_tick.py")], env=env,
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]


def _file(ws):
    p = ws / "controls" / "settings.json"
    return p.read_bytes() if p.exists() else None


@pytest.fixture
def styled(host):
    client, auth = host
    st = _state(client, auth)
    if st["contract"] != "ruby-controls/v4" or "check_in_styles" not in st["describe"]:
        pytest.skip("older Ruby: covered by test_older_ruby_refuses_the_field")
    return st


def test_state_describes_the_styles(host, styled):
    d = styled["describe"]
    assert d["check_in_styles"] == ["adaptive", "conversational", "quick_replies"]
    assert d["check_in_style_default"] == "adaptive"                 # absent = the approved default
    assert styled["contract_sha256"] == d["contract_sha256"]        # the pinned v4 handshake still matches


@pytest.mark.parametrize("style", ["adaptive", "conversational", "quick_replies"])
def test_each_style_round_trips_through_preview_commit_tick_status(host, ruby_ws, monkeypatch, styled, style):
    client, auth = host
    monkeypatch.setenv("RUBY_NOW", NOW)
    s = _s(style, tone="gentle")
    pv = _preview(client, auth, s, base=0)
    assert pv.status_code == 200, pv.text
    body = pv.json()
    assert body["effects"]["check_in_style"] == style and body["effects"]["permissions_change"] is False
    assert body["normalized"]["follow_through"]["check_in_style"] == style
    c = _commit(client, auth, body, s)
    assert c.status_code == 200, c.text
    assert c.json()["digest"] == body["digest"]
    raw = json.loads(_file(ruby_ws))
    assert raw["follow_through"]["check_in_style"] == style and raw["follow_through"]["tone"] == "gentle"
    monkeypatch.setenv("RUBY_NOW", "2026-12-07T10:05:00-05:00")
    _tick("2026-12-07T10:05:00-05:00")
    st = _state(client, auth)["status"]
    assert st["settings"]["follow_through"]["check_in_style"] == style
    assert st["settings"]["digest"] == body["digest"] and st["loaded"] is True
    eff = json.loads((ruby_ws / "controls" / "effective.json").read_text())
    assert eff["settings_digest"] == body["digest"]


def test_commit_of_another_style_than_previewed_is_refused(host, ruby_ws, monkeypatch, styled):
    client, auth = host
    monkeypatch.setenv("RUBY_NOW", NOW)
    pv = _preview(client, auth, _s("conversational"), base=0).json()
    r = _commit(client, auth, pv, _s("quick_replies"))
    assert r.status_code == 409 and r.json()["code"] == "digest_mismatch"
    assert _file(ruby_ws) is None


@pytest.mark.parametrize("bad", ["chatty", "Quick_Replies", "", None, 3, ["adaptive"]])
def test_invalid_style_refused_with_fixed_code_nothing_written(host, ruby_ws, monkeypatch, styled, bad):
    client, auth = host
    monkeypatch.setenv("RUBY_NOW", NOW)
    s = _s()
    s["follow_through"]["check_in_style"] = bad
    r = _preview(client, auth, s, base=0)
    assert r.status_code == 400 and r.json() == {"ok": False, "code": "invalid:check_in_style"}
    assert _file(ruby_ws) is None


def test_a_page_without_the_field_cannot_drop_a_saved_style(host, ruby_ws, monkeypatch, styled):
    client, auth = host
    monkeypatch.setenv("RUBY_NOW", NOW)
    s = _s("quick_replies")
    pv = _preview(client, auth, s, base=0).json()
    assert _commit(client, auth, pv, s).status_code == 200
    before = _file(ruby_ws)
    old = _s()                                          # what an older page sends
    pv2 = _preview(client, auth, old, base=1).json()
    r = _commit(client, auth, pv2, old)
    assert r.status_code == 409 and r.json()["code"] == "field_drop"
    assert _file(ruby_ws) == before


def test_older_ruby_refuses_the_field(host, ruby_ws, monkeypatch):
    client, auth = host
    st = _state(client, auth)
    if st["contract"] == "ruby-controls/v4" and "check_in_styles" in st["describe"]:
        pytest.skip("this Ruby knows check_in_style")
    monkeypatch.setenv("RUBY_NOW", NOW)
    before = _file(ruby_ws)
    r = _preview(client, auth, _s("conversational"), base=0)
    assert r.status_code == 400 and r.json()["code"] in ("unknown_field", "invalid:schema")
    assert _file(ruby_ws) == before
