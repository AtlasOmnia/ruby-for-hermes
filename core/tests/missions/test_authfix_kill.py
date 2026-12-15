"""authfix runtime #7 (audit-runtime): real process death, not an in-process exception.

``os._exit`` in a child process runs no ``finally`` block, no connection cleanup and no lock release, exactly like a
kill. Two places are covered, each followed by two restarts:

* Hands dies right after the provider accepted a mission write and before the result is journaled: one POST in
  total, the request is answered ``interrupted`` from the journal and never replayed, the receipt says
  ``unresolved`` (never inferred complete), the runner lock is free and no SQLite WAL is left behind.
* the issuer dies between publishing the binding and the grant: recovery publishes by the original ids, Hands
  executes once, a further restart changes nothing.

Offline: the Todoist double keeps its state in a JSON file shared by the processes (no socket).
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

from test_authority_world import NOW, TOKEN, World
from test_engine_support import CORE

from ruby import mission_issuer as mi
from ruby.hands import queue

HANDS = r"""
import copy, json, os, sys
from datetime import datetime
from pathlib import Path
core, data, now, state_path, kill = sys.argv[1:6]
sys.path.insert(0, core)
from ruby.hands import executor, todoist
st = json.loads(Path(state_path).read_text())
def save():
    Path(state_path).write_text(json.dumps(st))
def factory(cfg):
    class Adapter:
        def get_task(self, tid):
            st["calls"].append(["GET", tid]); save()
            if tid not in st["tasks"]:
                raise todoist.AdapterError("http_404")
            return copy.deepcopy(st["tasks"][tid])
        def update_task(self, tid, body):
            st["calls"].append(["POST", tid]); t = st["tasks"][tid]
            t["due"] = {"date": body["due_date"], "string": body["due_date"], "is_recurring": False, "timezone": None}
            st["n"] += 1; t["updated_at"] = "2026-01-01T00:03:%02dZ" % st["n"]; save()
            if kill == "after_post":
                os._exit(137)                 # the provider took the write; the executor never hears back
            return copy.deepcopy(t)
    return Adapter()
out = executor.run_once(now=datetime.fromisoformat(now), data=Path(data), adapter_factory=factory)
print(json.dumps(out))
"""

ISSUER = r"""
import os, sys
from datetime import datetime
core, ledger_dir, root, offer_id, now = sys.argv[1:6]
sys.path.insert(0, core)
from ruby import issuer, mission_issuer as mi
def die(*a, **k):
    os._exit(137)                             # after the binding step, before the grant
issuer.publish = die
conn = mi.open_ledger(ledger_dir)
mi.publish(conn, root, offer_id, now=datetime.fromisoformat(now))
"""


def _task(task_id: str) -> dict:
    return {"id": task_id, "content": "Synthetic task", "description": "", "priority": 1, "checked": False,
            "deadline": None, "updated_at": "2026-01-01T00:00:00Z",
            "due": {"date": "2026-01-20", "string": "2026-01-20", "is_recurring": False, "timezone": None}}


class Shared:
    def __init__(self, w: World, tmp_path: Path, *task_ids):
        self.w, self.path = w, tmp_path / "todoist-state.json"
        for t in task_ids:
            w.provider.tasks[t] = _task(t)                          # offers fingerprint the same synthetic tasks
        self.path.write_text(json.dumps({"tasks": copy.deepcopy(w.provider.tasks), "calls": [], "n": 0}))

    def run(self, kill="no"):
        env = {k: v for k, v in os.environ.items() if k not in ("HANDS_DATA", "HANDS_NOW", "PYTHONPATH")}
        env["TODOIST_API_TOKEN"] = TOKEN
        return subprocess.run([sys.executable, "-B", "-c", HANDS, str(CORE), str(self.w.data), NOW.isoformat(),
                               str(self.path), kill], capture_output=True, text=True, timeout=120, env=env)

    def posts(self):
        return [c for c in json.loads(self.path.read_text())["calls"] if c[0] == "POST"]


def _no_leftovers(w):
    assert not [p.name for p in w.data.iterdir() if p.name.endswith(("-wal", "-shm", "-journal"))]
    assert not [p for p in (w.root / "processing").iterdir() if p.suffix == ".json"]
    with queue.runner_lock(w.root) as owner:
        assert owner is True                                         # the dead runner's lock died with it


def test_kill_after_the_provider_write_before_journaling_then_restart_twice(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    shared = Shared(w, tmp_path, "t1")
    acc = w.approve(w.act_offer(["t1"]))
    first = shared.run(kill="after_post")
    assert first.returncode == 137, first.stdout + first.stderr
    assert len(shared.posts()) == 1
    for _ in range(2):
        again = shared.run()
        assert again.returncode == 0, again.stdout + again.stderr
    assert len(shared.posts()) == 1                                  # never replayed
    resp = w.response(acc["request_id"])
    assert resp["status"] == "failed" and resp["code"] == "interrupted", resp     # answered from the journal
    assert w.row(acc["request_id"])["status"] in ("interrupted", "failed")
    assert w.receipt(acc["request_id"])["resolution"] == "unresolved"
    assert w.receipt(acc["request_id"])["undo_available"] is False
    assert w.files("grants") == [] and len(w.files("grants/used")) == 1
    _no_leftovers(w)


def test_issuer_killed_between_binding_and_grant_resumes_by_original_ids(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    shared = Shared(w, tmp_path, "t1")
    acc = w.approve(w.act_offer(["t1"]), publish=False)
    child = subprocess.run([sys.executable, "-B", "-c", ISSUER, str(CORE), str(w.control / "mission_authority"),
                            str(w.root), acc["offer_id"], NOW.isoformat()], capture_output=True, text=True,
                           timeout=120, env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
    assert child.returncode == 137, child.stdout + child.stderr
    assert w.files("missions/bindings") == [f"{acc['request_id']}.json"]
    assert w.files("grants") == [] and w.files("incoming") == []
    assert shared.run().returncode == 0 and shared.posts() == []      # a binding alone authorizes nothing
    assert mi.recover(w.ledger, w.root, now=NOW) == [(acc["offer_id"], "published")]
    assert mi.recover(w.ledger, w.root, now=NOW) == []
    for _ in range(2):
        assert shared.run().returncode == 0
    assert len(shared.posts()) == 1 and w.response(acc["request_id"])["status"] == "executed"
    assert len(w.files("grants/used")) == 1
    _no_leftovers(w)
