"""#37 "Today's tasks" (addendum ``ruby-controls/v5-dayplan-picks``) through the real host route and Ruby's real
bridge: one read of what Ruby remembered, one write of today's picks, nothing read from or written to a task list.
Invented tasks only."""
from __future__ import annotations

import hashlib
import sys
from datetime import datetime, timezone

import pytest

from conftest import RUBY_HOME
from test_backend_v5_ideas import BASE, BRIDGE, WS, _plugin, _state, swap  # noqa: F401

pytestmark = pytest.mark.skipif(not BRIDGE.exists() or "dayplan_picks" not in BRIDGE.read_text(),
                                reason="the candidate Ruby has no Today's tasks")
SRC = "task_0123456789abcdef"


@pytest.fixture
def remembered():
    """Two personal undated tasks and one WORK task as Ruby keeps them after a check; removed afterwards."""
    sys.path.insert(0, str(RUBY_HOME / "scripts"))
    from ruby import store
    from ruby.dayplan import tasklist
    conn = store.open_store(WS)
    tasklist._ensure(conn)
    at = store.iso(datetime.now(timezone.utc))
    for tid, title, lane in (("t1", "Draft the garden plan", "personal"), ("t2", "Return the drill", "personal"),
                             ("t3", "Quarterly numbers", "work")):
        conn.execute(f"INSERT INTO {tasklist.TABLE}(ref, source, title, lane, seen_at) VALUES (?,?,?,?,?)",
                     (f"{SRC}:{tid}", SRC, title, lane, at))
    conn.commit()
    conn.close()
    yield
    conn = store.open_store(WS)
    conn.execute(f"DROP TABLE IF EXISTS {tasklist.TABLE}")
    conn.close()


def read(client, auth):
    return client.get(f"{BASE}/dayplan/picks", headers=auth, params={"profile": "ruby"})


def pick(client, auth, **over):
    return client.post(f"{BASE}/dayplan/picks", headers=auth, json={"target_profile": "ruby", **over})


def test_read_and_pick_without_work_tasks(host, remembered):
    client, auth = host
    r = read(client, auth)
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["kind"] == "dayplan_picks" and v["max"] == 20
    assert [(t["ref"], t["picked"]) for t in v["tasks"]] == [(f"{SRC}:t1", False), (f"{SRC}:t2", False)]
    assert "Quarterly numbers" not in r.text                                    # a WORK title never reaches the page
    w = pick(client, auth, refs=[f"{SRC}:t2"])
    assert w.status_code == 200 and w.json()["saved"] is True and w.json()["picked"] == 1
    assert [t["picked"] for t in read(client, auth).json()["tasks"]] == [False, True]
    assert pick(client, auth, refs=[]).json()["picked"] == 0


@pytest.mark.parametrize("body,code", [({"refs": [f"{SRC}:t3"]}, "not_found"), ({"refs": ["nope:1"]}, "not_found"),
                                       ({"refs": "x"}, "invalid:field"), ({"refs": ["a"] * 21}, "invalid:field"),
                                       ({"refs": [], "extra": 1}, "invalid:field")])
def test_refusals_write_nothing(host, remembered, body, code):
    client, auth = host
    r = pick(client, auth, **body)
    assert not r.json()["ok"] and r.json()["code"] == code
    assert not any(t["picked"] for t in read(client, auth).json()["tasks"])


def test_only_a_ruby_naming_the_pinned_addendum(host, remembered, swap):   # noqa: F811
    client, auth = host
    doc = RUBY_HOME / "plugins" / "ruby-controls" / "contract" / "controls-contract-v5-dayplan-picks.md"
    pin = _plugin().PICKS_CONTRACT_SHA256
    text = BRIDGE.read_text()
    assert hashlib.sha256(doc.read_bytes()).hexdigest() == pin and pin in text
    for new, code in ((text.replace(pin, "0" * 64), "contract_mismatch"),
                      (text.replace('out["dayplan_picks_contract"] =', 'out["later"] ='), "needs_dayplan_picks")):
        swap(BRIDGE, new)
        for r in (read(client, auth), pick(client, auth, refs=[])):
            assert not r.json()["ok"] and r.json()["code"] == code
