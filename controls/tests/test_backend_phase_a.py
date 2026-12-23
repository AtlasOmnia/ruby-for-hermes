"""0.4.1 (Ruby Phase A): the backend passes Ruby's own read-only acceptance summary (``status {"contract":
"ruby-controls/v4"}`` -> ``acceptance``, schema ``ruby-acceptance/v1``) through unchanged; an older Ruby sends none and
the page then shows no card. Real host route, real Ruby candidate entry, synthetic profile."""
from __future__ import annotations

from conftest import RUBY_HOME

BASE = "/api/plugins/ruby-controls"


def test_state_passes_rubys_acceptance_summary_through(host):
    client, auth = host
    st = client.get(f"{BASE}/state", headers=auth).json()
    assert st["version"] == "0.11.11"
    stat = st["status"]
    has_outcomes = (RUBY_HOME / "scripts" / "ruby" / "outcomes.py").exists()
    if st.get("contract") == "ruby-controls/v4" and has_outcomes:
        a = stat["acceptance"]
        if a["ok"]:
            assert a["schema"] == "ruby-acceptance/v1" and a["window_days"] == 7
            assert sum(a["counts"].values()) == a["nudges"]
        else:
            assert a["code"] in ("no_store", "store_schema", "store_unreadable")
    else:
        assert "acceptance" not in stat
