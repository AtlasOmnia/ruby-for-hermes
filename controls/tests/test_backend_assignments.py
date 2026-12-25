"""Quote comparisons through the real Hermes routes and the real pinned child, on an invented profile. Offline."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from conftest import RUBY_HOME

URL = "/api/plugins/ruby-controls/assignments"
CORE = Path(os.environ["RC_RUBY_CORE"])
STORE = ("ruby.db", "ruby.db-journal", "ruby.db-shm", "ruby.db-wal")
CREATE = {"op": "create", "target_profile": "ruby", "title": "Twelve task chairs", "goal_id": None, "currency": "USD",
          "budget": "1500", "deadline": "2099-01-22", "stop_on": "2099-01-15", "max_checks": 10, "quotes": [
              {"id": i, "vendor": v, "revision": 1, "as_of": "2027-01-04", "currency": "USD", "goods": "1200.00",
               "delivery_fee": fee, "tax": "75.60", "delivers_by": "2099-01-19"}
              for i, v, fee in (("q1", "Alder Supply", "60.00"), ("q2", "Birch Works", None))]}


def core(code):
    """Run the candidate's own Ruby on the synthetic workspace."""
    return subprocess.run([sys.executable, "-B", "-c", code, str(RUBY_HOME / "workspace")], cwd=CORE, check=True,
                          capture_output=True, text=True).stdout


@pytest.fixture
def ws(ruby_ws, tmp_path):
    files = [ruby_ws / name for name in ("manifest.json", *STORE)]
    moved = []
    try:
        for p in files:
            if p.exists():
                moved.append((p, p.rename(tmp_path / p.name)))
        files[0].write_text(json.dumps({"repo": str(CORE), "profile": "ruby"}))
        core("import sys; from pathlib import Path; from ruby import store; store.open_store(Path(sys.argv[1])).close()")
        yield ruby_ws
    finally:
        for p in files:
            p.unlink(missing_ok=True)
        for p, saved in moved:
            saved.rename(p)


def snapshot(ws):
    conn = sqlite3.connect(ws / "ruby.db")
    try:
        dump = list(conn.iterdump())
    finally:
        conn.close()
    files = {p.relative_to(RUBY_HOME).as_posix(): p.read_bytes() for p in RUBY_HOME.rglob("*")
             if p.is_file() and p.name not in STORE and "backups" not in p.parts and "__pycache__" not in p.parts}
    return dump, files


WAKE = """
import sys
from datetime import datetime, timezone
from pathlib import Path
from ruby.assignments import worker
worker._closed = lambda data, now: None            # whatever hour the suite runs at
print(worker.step(Path(sys.argv[1]), lambda: datetime.now(timezone.utc)))
"""


def test_upgrade_starts_nothing_and_a_cancel_persists(host, ws):
    client, auth = host
    assert client.get(URL).status_code == client.post(URL, json=CREATE).status_code == 401
    before = snapshot(ws)
    assert client.get(URL, headers=auth).json() == {"ok": True, "items": [], "scheduled": False}      # the first read after an upgrade
    assert snapshot(ws) == before

    def post(**body):
        return client.post(URL, headers=auth, json={"target_profile": "ruby", **body})

    draft, = post(**CREATE).json()["items"]
    assert draft["state"] == "draft" and draft["quotes"][1]["delivery_fee"] is None
    assert snapshot(ws)[1] == before[1]                                            # the store only: no job, no other file
    assert post(op="start", id=draft["id"], revision=9).json()["code"] == "stale_revision"
    active, = post(op="start", id=draft["id"], revision=draft["revision"]).json()["items"]
    assert active["state"] == "active"
    paused, = post(op="pause", id=draft["id"]).json()["items"]
    assert paused["state"] == "paused"
    gone, = post(op="cancel", id=draft["id"]).json()["items"]
    assert gone["state"] == "cancelled"
    assert client.get(URL, headers=auth).json()["items"] == [gone]                 # a new child process each time
    refused = post(op="start", id=draft["id"], revision=gone["revision"])
    assert refused.status_code == 409 and refused.json()["code"] == "bad_state"
    assert snapshot(ws)[1] == before[1]


def test_a_waiting_comparison_goes_on_with_the_answer(host, ws):
    client, auth = host

    def post(**body):
        return client.post(URL, headers=auth, json={"target_profile": "ruby", **body})

    row, = post(**CREATE).json()["items"]
    post(op="start", id=row["id"], revision=1)
    assert core(WAKE).strip() == "done"
    row, = client.get(URL, headers=auth).json()["items"]
    assert row["state"] == "waiting" and row["needs"] == [{"quote": "q2", "field": "delivery_fee"}]
    answer = {**row["quotes"][1], "revision": 2, "delivery_fee": "95.50"}
    refused = post(op="answer", id=row["id"], revision=1, quotes=[answer])
    assert (refused.status_code, refused.json()["code"]) == (409, "stale_revision")
    row, = post(op="answer", id=row["id"], revision=2, quotes=[answer]).json()["items"]
    assert row["state"] == "active" and row["quotes"][1] == answer
    assert [core(WAKE).strip() for _ in range(3)] == ["done", "done", "idle"]
    row, = client.get(URL, headers=auth).json()["items"]
    assert row["state"] == "compared" and row["checks_used"] == 3


def test_a_quote_in_another_currency_is_kept_and_never_ranked_until_corrected(host, ws):
    client, auth = host

    def post(**body):
        return client.post(URL, headers=auth, json={"target_profile": "ruby", **body})

    quotes = [CREATE["quotes"][0], {**CREATE["quotes"][1], "delivery_fee": "95.50", "currency": "EUR"}]
    refused = post(**{**CREATE, "quotes": quotes, "max_checks": 2})
    assert (refused.status_code, refused.json()["code"]) == (400, "invalid:max_checks")
    row, = post(**{**CREATE, "quotes": quotes, "max_checks": 3}).json()["items"]
    assert row["quotes"] == quotes and row["checks_needed"] == 3
    post(op="start", id=row["id"], revision=1)
    assert [core(WAKE).strip() for _ in range(2)] == ["done", "idle"]
    row, = client.get(URL, headers=auth).json()["items"]
    assert (row["state"], row["result"], row["needs"]) == ("waiting", None, [{"quote": "q2", "field": "currency"}])
    usd = {**quotes[1], "revision": 2, "currency": "USD", "goods": "1300.00"}
    refused = post(op="answer", id=row["id"], revision=2, quotes=[{**usd, "tax": None}])
    assert (refused.status_code, refused.json()["code"]) == (409, "limit_reached")
    post(op="answer", id=row["id"], revision=2, quotes=[usd])
    assert [core(WAKE).strip() for _ in range(2)] == ["done", "done"]
    row, = client.get(URL, headers=auth).json()["items"]
    assert row["result"]["ranking"] == ["q1", "q2"] and row["result"]["totals"]["q2"] == "1471.10"


def test_a_result_is_revised_and_closed_by_the_person(host, ws):
    client, auth = host

    def post(**body):
        return client.post(URL, headers=auth, json={"target_profile": "ruby", **body})

    quotes = [{**q, "delivery_fee": fee} for q, fee in zip(CREATE["quotes"], ("60.00", "95.50"))]
    key = post(**{**CREATE, "quotes": quotes}).json()["items"][0]["id"]
    post(op="start", id=key, revision=1)
    assert [core(WAKE).strip() for _ in range(2)] == ["done", "done"]
    row, = client.get(URL, headers=auth).json()["items"]
    assert row["state"] == "compared" and row["result"]["ranking"] == ["q1", "q2"]
    newer = {**quotes[1], "revision": 2, "goods": "1100.00"}
    row, = post(op="revise", id=key, revision=2, quotes=[newer]).json()["items"]
    assert (row["state"], row["result"]) == ("active", None)
    assert [core(WAKE).strip() for _ in range(3)] == ["done", "done", "idle"]
    row, = client.get(URL, headers=auth).json()["items"]
    assert row["result"]["ranking"] == ["q2", "q1"] and row["result"]["totals"]["q2"] == "1271.10"
    refused = post(op="close", id=key, revision=2)
    assert (refused.status_code, refused.json()["code"]) == (409, "stale_revision")
    closed, = post(op="close", id=key, revision=3).json()["items"]
    assert closed["state"] == "closed" and closed["result"] == row["result"]


def test_a_deleted_goal_leaves_the_comparison_and_reveals_nothing(host, ws):
    client, auth = host
    gid = int(core("""
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from ruby import goals, store
data = Path(sys.argv[1])
ctx = goals.Ctx(store.open_existing(data), data, datetime.now(timezone.utc), "controls", True, ZoneInfo("UTC"))
goals.create(ctx, title="Zebra studio", category="other", why="Zebra reason")
print(ctx.conn.execute("SELECT id FROM goals").fetchone()[0])
"""))
    row, = client.post(URL, headers=auth, json={**CREATE, "goal_id": gid}).json()["items"]
    assert row["goal"] == {"id": gid, "state": "linked"}
    conn = sqlite3.connect(ws / "ruby.db")
    with conn:
        conn.execute("UPDATE goals SET status = 'deleted'")
    conn.close()
    reply = client.get(URL, headers=auth)
    assert reply.json()["items"][0]["goal"] == {"id": gid, "state": "missing"} and "Zebra" not in reply.text


def test_bad_requests_change_nothing(host, ws):
    client, auth = host
    before = snapshot(ws)
    for body, status, code in (({**CREATE, "target_profile": "assistant"}, 403, "wrong_profile"),
                               ({**CREATE, "path": "/x"}, 400, "invalid:payload"),
                               ({**CREATE, "budget": "1,500"}, 400, "invalid:budget"),
                               ({**CREATE, "goal_id": 5}, 409, "goal_not_found"),
                               ({"target_profile": "ruby", "op": "list"}, 400, "invalid:op"),
                               ({"target_profile": "ruby", "op": "purge", "id": 1}, 400, "invalid:op")):
        reply = client.post(URL, headers=auth, json=body)
        assert (reply.status_code, reply.json()["code"]) == (status, code)
    assert snapshot(ws) == before


def test_older_ruby_and_wrong_bytes_fail_closed(host, ws, tmp_path, monkeypatch):
    client, auth = host
    api = next(m for m in list(sys.modules.values()) if getattr(m, "PLUGIN", None) == "ruby-controls"
               and hasattr(m, "ASSIGNMENTS_TRUST"))
    before = snapshot(ws)
    with monkeypatch.context() as m:
        m.setitem(api.ASSIGNMENTS_TRUST, "ruby/assignments/lifecycle.py", "0" * 64)
        reply = client.post(URL, headers=auth, json=CREATE)
        assert (reply.status_code, reply.json()["code"]) == (409, "contract_mismatch")
    with monkeypatch.context() as m:
        m.setattr(api, "_provider_files", lambda *a, **k: (None, "host_absent"))
        reply = client.get(URL, headers=auth)
        assert (reply.status_code, reply.json()["code"]) == (501, "needs_assignments")
    assert snapshot(ws) == before
