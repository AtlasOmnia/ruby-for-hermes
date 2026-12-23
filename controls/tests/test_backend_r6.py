"""0.4.2 (Ruby R6): the backend passes Ruby's own ``limits`` block (status -> what nudge limit applies right now:
source controls|ramp, level, cap, hour_cap, spacing_min) through unchanged; the page reads only Ruby's numbers. With a
saved v4 Max schedule on a Monday morning Ruby reports Max's own 16 / 4 an hour / 20 min (R6 r2: of the 16, 12 for
nudges and 4 kept for the day plan and check-ins). An older Ruby sends none.
Real host route, real Ruby candidate entry, synthetic profile."""
from __future__ import annotations

from conftest import RUBY_HOME
from test_backend_v4 import BASE, _commit, _preview, _s, _state


def _r6_ruby() -> bool:
    caps = RUBY_HOME / "scripts" / "ruby" / "caps.py"
    return caps.exists() and "def offer_limits" in caps.read_text(encoding="utf-8")


def test_state_passes_rubys_limits_through(host, ruby_ws, monkeypatch):
    client, auth = host
    st = client.get(f"{BASE}/state", headers=auth).json()
    assert st["version"] == "0.11.10"
    if st.get("contract") != "ruby-controls/v4":
        assert "limits" not in st["status"]
        return
    monkeypatch.setenv("RUBY_NOW", "2026-12-07T07:30:00-05:00")
    s = _s()
    pv = _preview(client, auth, s, base=st["status"]["revision"] or 0)
    assert pv.status_code == 200, pv.text
    assert _commit(client, auth, pv.json(), s).status_code == 200
    monkeypatch.setenv("RUBY_NOW", "2026-12-07T10:05:00-05:00")
    stat = _state(client, auth)["status"]
    if not _r6_ruby():
        assert "limits" not in stat
        return
    lim = stat["limits"]
    if "urgent" in lim:     # issue #24: of the 4 of Max's 16 that offers leave, 3 are for urgent offers only
        assert (lim["source"], lim["level"], lim["cap"], lim["day_cap"], lim["reserve"], lim["urgent"], lim["hour_cap"],
                lim["spacing_min"]) == ("controls", "max", 12, 16, 1, 3, 4, 20)
    elif "reserve" in lim:  # Ruby R6: cap = the tick nudges' share, 4 of Max's 16 kept
        assert (lim["source"], lim["level"], lim["cap"], lim["day_cap"], lim["reserve"], lim["hour_cap"],
                lim["spacing_min"]) == ("controls", "max", 12, 16, 4, 4, 20)
    else:                   # an earlier Ruby R6 (no reserve)
        assert (lim["source"], lim["level"], lim["cap"], lim["hour_cap"], lim["spacing_min"]) == ("controls", "max", 16, 4, 20)
    assert lim["cap"] <= lim["hard_ceiling"]["weekday"] and lim["hour_cap"] <= lim["hard_ceiling"]["per_hour"]
