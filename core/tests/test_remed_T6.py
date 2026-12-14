"""T6 remediation (public beta, issue #2 "hands"): grant-source cap, overlapping runners, crash recovery, mid-batch
STOP / HOLD and a retryable conflict ``remove``. Invented ids, a loopback FakeTodoist and temp dirs only.
"""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import threading
from datetime import timedelta

import pytest

from conftest import REPO
from fake_todoist import FakeTodoist
from s17_helpers import CHAT, NOW, TOKEN, USER, grant_for, hands_env, posts, process, reschedule_doc
from test_dayplan_live import queues  # noqa: F401  (fixture)
from test_s17_r7_conflict import bstate, conflict, offered, pdata, removes  # noqa: F401  (fixtures + helpers)


def _mods():
    from ruby.hands import authority, executor, log, protocol, queue, todoist
    return authority, executor, log, protocol, queue, todoist


class Crash(BaseException):
    """A runner dying (kill / power loss) between two steps; never caught by the executor's ``except Exception``."""


def _two_task_doc(fake, *, request_id="request_0001"):
    from ruby.hands import protocol as p
    a = fake.add("task-001", due_date="2026-01-05")
    b = fake.add("task-002", due_date="2026-01-06")
    tasks = [{"id": t["id"], "seen": p.fingerprint(t), "due_date": "2026-02-03"} for t in (a, b)]
    return p.build_request("todoist.reschedule", tasks, request_id=request_id, why_ref="proposal:1",
                           origin_lane="personal", level="ask", now=NOW, evidence_sources=["todoist"])


def _writes_to(fake, task_id, due="2026-02-03"):
    return [r for r in posts(fake) if r[1].endswith("/" + task_id) and (r[2] or {}).get("due_date") == due]


def _write_stop(control, at=NOW):
    (control / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s0123456789abcd01", "at": at.isoformat(),
                                              "by": "phone", "command": "stop"}))


# ---------- 1. one grant-source cap: the documented two ----------

def test_grant_source_config_is_capped_at_the_documented_two(tmp_path):
    authority, executor, *_ = _mods()
    three = [{"chat_id": CHAT, "user_ids": [USER]},
             {"chat_id": "imsg:abcdef1234", "user_ids": ["imsg:12345678ab"]},
             {"chat_id": "515151", "user_ids": ["515151"]}]
    with FakeTodoist() as fake:
        data, _ = hands_env(tmp_path, fake.base_url, extra={"grant_source": three})
        with pytest.raises(executor.ConfigError):
            executor.load_config(data)                     # a third grant source is refused, not silently widened
        assert len(authority.source_configs(three)) == 2
        task = fake.add("task-001")
        doc = reschedule_doc(task)
        grant = authority.build_grant(request_id=doc["request_id"], action_type=doc["action_type"],
                                      params=doc["params"], now=NOW,
                                      source={"chat_id": "515151", "message_id": "901", "user_id": "515151"})
        path = authority.write_grant(executor.queue_root(data), grant)
        # even a caller that bypasses load_config never authorizes from a source past the cap
        assert authority.validate_grant(path, grant, doc, NOW, source_cfg=three, stop=None) == "grant:source"
        (data / "hands.json").write_text(json.dumps({"todoist_base_url": fake.base_url, "grant_source": three[:2]}))
        assert executor.load_config(data)["grant_source"] == three[:2]       # two (Telegram + iMessage) still work
    many = ["todoist", "mail", "web", "notes", "dayplan", "calendar"]
    assert authority.clean_sources(many) == sorted(many)                     # evidence provenance keeps its own cap
    assert authority.taint_of(many) == "external"


# ---------- 2. two claimants race; crashed work is recovered without replaying effects ----------

_CLAIMANT = """
import json, sys
from datetime import datetime
from ruby.hands import executor
print(json.dumps(executor.run_once(now=datetime.fromisoformat(sys.argv[2]), data=sys.argv[1])))
"""


def test_a_second_runner_process_never_claims_work_the_first_runner_holds(tmp_path, monkeypatch):
    _a, executor, log, _p, queue, todoist = _mods()
    monkeypatch.setenv("TODOIST_API_TOKEN", TOKEN)
    with FakeTodoist() as fake:
        task = fake.add("task-001", due_date="2026-01-05")
        data, _ = hands_env(tmp_path, fake.base_url)
        root = executor.queue_root(data)
        doc = reschedule_doc(task)
        grant_for(data, doc)
        queue.enqueue(root, doc)
        entered, release = threading.Event(), threading.Event()

        class Slow(todoist.Adapter):
            def update_task(self, task_id, body):
                entered.set()
                release.wait(30)
                return super().update_task(task_id, body)

        out = {}

        def runner_a():
            try:
                out["a"] = executor.run_once(now=NOW, data=data,
                                             adapter_factory=lambda c: Slow(c["todoist_base_url"], c.get("token")))
            except BaseException as exc:  # noqa: BLE001 — reported by the assertion below
                out["a_exc"] = repr(exc)

        th = threading.Thread(target=runner_a)
        th.start()
        try:
            assert entered.wait(30), "runner A never reached its write"
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            env["PYTHONPATH"] = str(REPO)
            b = subprocess.run([sys.executable, "-c", _CLAIMANT, str(data), NOW.isoformat()], cwd=REPO, env=env,
                               capture_output=True, text=True, timeout=60, check=False)
            mid_response = queue.read_response(root, doc["request_id"])
            conn = log.open_log(data)
            try:
                mid_status = log.get_by_request(conn, doc["request_id"])["status"]
            finally:
                conn.close()
        finally:
            release.set()
            th.join(60)
        assert b.returncode == 0, b.stderr
        b_counts = json.loads(b.stdout.strip().splitlines()[-1])
        assert not {"failed", "executed", "refused", "rejected"} & set(b_counts), b_counts
        assert mid_response is None and mid_status == "started"      # B neither answered nor interrupted A's work
        assert out.get("a") == {"executed": 1}, out
        assert queue.read_response(root, doc["request_id"])["status"] == "executed"
        assert len(_writes_to(fake, "task-001")) == 1
        assert (root / "done" / f"{doc['request_id']}.json").exists()
        assert list((root / "processing").glob("*.json")) == []


def test_work_crashed_mid_batch_is_recovered_without_replaying_a_write(tmp_path, monkeypatch):
    _a, executor, _l, _p, queue, todoist = _mods()
    monkeypatch.setenv("TODOIST_API_TOKEN", TOKEN)
    with FakeTodoist() as fake:
        data, _ = hands_env(tmp_path, fake.base_url)
        root = executor.queue_root(data)
        doc = _two_task_doc(fake)
        grant_for(data, doc)
        queue.enqueue(root, doc)

        class DiesAfterFirstWrite(todoist.Adapter):
            def update_task(self, task_id, body):
                got = super().update_task(task_id, body)
                raise Crash()

        with pytest.raises(Crash):
            executor.run_once(now=NOW, data=data,
                              adapter_factory=lambda c: DiesAfterFirstWrite(c["todoist_base_url"], c.get("token")))
        assert (root / "processing" / f"{doc['request_id']}.json").exists()
        n = len(posts(fake))
        assert executor.run_once(now=NOW, data=data) == {"failed": 1, "reconciled": 1}   # + the read-only pass
        resp = queue.read_response(root, doc["request_id"])
        assert (resp["status"], resp["code"]) == ("failed", "interrupted")
        assert len(posts(fake)) == n and _writes_to(fake, "task-002") == []          # nothing replayed
        assert (root / "done" / f"{doc['request_id']}.json").exists()
        assert executor.run_once(now=NOW, data=data) == {}


def test_a_crash_after_the_effect_but_before_the_answer_replays_nothing(tmp_path, monkeypatch):
    _a, executor, log, _p, queue, _t = _mods()
    monkeypatch.setenv("TODOIST_API_TOKEN", TOKEN)
    with FakeTodoist() as fake:
        task = fake.add("task-001", due_date="2026-01-05")
        data, _ = hands_env(tmp_path, fake.base_url)
        root = executor.queue_root(data)
        doc = reschedule_doc(task)
        grant_for(data, doc)
        queue.enqueue(root, doc)
        real = queue.write_response

        def dies(*a, **k):
            raise Crash()

        monkeypatch.setattr(queue, "write_response", dies)
        with pytest.raises(Crash):
            executor.run_once(now=NOW, data=data)
        monkeypatch.setattr(queue, "write_response", real)
        n = len(posts(fake))
        assert executor.run_once(now=NOW, data=data) == {"executed": 1}
        resp = queue.read_response(root, doc["request_id"])
        conn = log.open_log(data)
        try:
            row = log.get_by_request(conn, doc["request_id"])
        finally:
            conn.close()
        assert resp["status"] == "executed" and resp["undo_token"] == row["undo_token"]
        assert len(posts(fake)) == n == 1                                        # the write happened exactly once


# ---------- 3. STOP / HOLD written mid-batch prevents the next write ----------

@pytest.mark.parametrize("marker", ["stop", "hold"])
def test_stop_or_hold_written_mid_batch_prevents_the_next_write(tmp_path, marker):
    *_, todoist = _mods()
    with FakeTodoist() as fake:
        data, control = hands_env(tmp_path, fake.base_url)
        doc = _two_task_doc(fake)
        grant_for(data, doc)

        class MarksAfterFirstWrite(todoist.Adapter):
            def update_task(self, task_id, body):
                got = super().update_task(task_id, body)
                if task_id == "task-001" and body.get("due_date") == "2026-02-03":
                    if marker == "stop":
                        _write_stop(control)
                    else:
                        (control / "HOLD").write_text("2026-01-02T10:00:00-05:00 cli\n")
                return got

        response = process(data, doc, factory=lambda c: MarksAfterFirstWrite(c["todoist_base_url"], c.get("token")))
        assert _writes_to(fake, "task-002") == []                                # the next write never happened
        assert (response["status"], response["code"]) == ("failed", "stopped" if marker == "stop" else "held")
        assert fake.tasks["task-001"]["due"]["date"] == "2026-01-05"             # the first write was rolled back
        assert fake.tasks["task-002"]["due"]["date"] == "2026-01-06"


def test_stop_landing_between_authorization_and_the_first_write_refuses_it(tmp_path):
    *_, todoist = _mods()
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data, control = hands_env(tmp_path, fake.base_url)
        doc = reschedule_doc(task)
        grant_for(data, doc)

        class StopOnRead(todoist.Adapter):
            def get_task(self, task_id):
                got = super().get_task(task_id)
                _write_stop(control)
                return got

        response = process(data, doc, factory=lambda c: StopOnRead(c["todoist_base_url"], c.get("token")))
        assert (response["status"], response["code"]) == ("refused", "stopped")
        assert posts(fake) == []


# ---------- 4. a failed conflict removal leaves the reply retryable; a retry acts once ----------

def _private_calq(c):
    store = next(iter(c.h.mod._loaded.values()))[0]
    return importlib.import_module(store.__name__.rsplit(".", 1)[0] + ".dayplan.calq")


def _remove_ids(c):
    return sorted(b["block_id"] for d in removes(c.calq) for b in d["params"]["blocks"])


def test_failed_conflict_removal_leaves_the_reply_retryable_and_a_retry_acts_once(conflict):
    c = conflict
    responses = c.calq / "responses"
    parked = c.calq / "responses.parked"
    responses.rename(parked)                                  # the executor queue is unavailable for this reply
    try:
        c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=2), mid="981")
    finally:
        parked.rename(responses)
    assert removes(c.calq) == []
    assert all(bstate(c.data)[b] == "planned" for b in offered(c))
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=3), mid="982")       # the retry acts
    assert _remove_ids(c) == offered(c)
    assert all(bstate(c.data)[b] == "dropped" for b in offered(c))
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=4), mid="983")       # and only once
    assert _remove_ids(c) == offered(c)


def test_a_partly_failed_conflict_removal_retries_only_the_block_that_failed(conflict, monkeypatch):
    c = conflict
    calq = _private_calq(c)
    real, calls = calq.enqueue, []

    def flaky(data, doc):
        calls.append(doc["request_id"])
        if len(calls) == 2:
            raise OSError("synthetic queue failure")
        return real(data, doc)

    monkeypatch.setattr(calq, "enqueue", flaky)
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=2), mid="984")
    first = _remove_ids(c)
    assert len(first) == 1
    st = bstate(c.data)
    assert sorted(st[b] for b in offered(c)) == ["dropped", "planned"]
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=3), mid="985")
    assert _remove_ids(c) == offered(c)                         # one remove per offered block, none twice
    assert all(bstate(c.data)[b] == "dropped" for b in offered(c))
    c.h.call("remove", c.ask["message_id"], c.at + timedelta(minutes=4), mid="986")
    assert _remove_ids(c) == offered(c) and len(calls) == 3
