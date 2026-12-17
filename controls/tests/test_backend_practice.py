"""Real profile-scoped Hermes routes and pinned practice child, offline; no provider or jobs."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from conftest import RUBY_HOME

URL = "/api/plugins/ruby-controls/practice"
CORE = Path(os.environ["RC_RUBY_CORE"])


@pytest.fixture
def practice(ruby_ws, tmp_path):
    # Isolate from the other real-host modules even in a full backend run.
    files = [ruby_ws / name for name in ("manifest.json", "collectors.json", "config.json", "ruby.db",
                                         "ruby.db-journal", "ruby.db-shm", "ruby.db-wal")]
    moved = []
    try:
        for p in files:
            if p.exists() or p.is_symlink():
                moved.append((p, p.rename(tmp_path / p.name)))
        files[0].write_text(json.dumps({"repo": str(CORE), "profile": "ruby"}))
        files[1].write_text(json.dumps({"schema": "ruby-collectors/v1", "firewall": {
            "strict": True, "environment": "synthetic", "sources": {}}}))
        yield files[3]
    finally:
        for p in files:
            p.unlink(missing_ok=True)
        for p, saved in moved:
            saved.rename(p)


def test_real_practice_child(host, practice):
    client, auth = host
    assert client.get(URL).status_code == client.post(URL, json={}).status_code == 401
    view = client.get(URL, headers=auth).json()
    assert view["state"] == "off" and not practice.exists()

    def post(op, **extra):
        return client.post(URL, headers=auth, json={"op": op, "grant": view["grant"], "target_profile": "ruby", **extra})

    assert post("opt-in", target_profile="assistant").status_code != 200
    assert post("opt-in", path="elsewhere").status_code == 400
    assert post("correct", token="free text").status_code == 400
    view = post("opt-in").json()
    assert view["state"] == "on"
    # Seed through the candidate's real ledger, not through a dashboard write endpoint.
    subprocess.run([sys.executable, "-B", "-c", """
from ruby import responsibilities as ledger
import sqlite3, sys
with sqlite3.connect(sys.argv[1]) as conn:
    for i in (1, 2, 3):
        key = ledger.Key('a'*64, str(i)*64, True)
        assert ledger.observe(conn, ledger.Signal(key, 1, 'e'*64, 1, 2, 30+i), now=1)
""", str(practice)], cwd=CORE, check=True)
    view = client.get(URL, headers=auth).json()
    assert len(view["watches"]) == 3 and "a"*64 not in str(view)
    assert view["watches"][0]["evidence"] == "e"*64
    before = view["grant"]
    view = post("pause").json()
    assert view["state"] == "paused" and post("opt-in", grant=before).status_code == 409
    for op in ("correct", "forget"):
        view = post(op, token=view["watches"][0]["token"]).json()
    assert len(view["watches"]) == 1
    view = post("revoke").json()
    assert view["state"] == "revoked" and not view["watches"]
    assert client.get(URL, headers=auth).json() == view
    with closing(sqlite3.connect(practice)) as conn:
        assert conn.execute("SELECT status,evidence FROM responsibilities ORDER BY item").fetchall() == [
            ("dismissed", None), ("forgotten", None), ("forgotten", None)]
    (RUBY_HOME / "workspace" / "config.json").write_text('{"mode":"pilot"}')
    assert post("opt-in").status_code == 409


def test_wrong_watch_pin_fails_closed(host, practice, monkeypatch):
    client, auth = host
    api = next(m for m in list(sys.modules.values()) if getattr(m, "PLUGIN", None) == "ruby-controls"
               and hasattr(m, "WATCH_TRUST"))
    monkeypatch.setitem(api.WATCH_TRUST, "ruby/watch_controls.py", "0" * 64)
    assert client.get(URL, headers=auth).status_code == 409
    assert not practice.exists()
