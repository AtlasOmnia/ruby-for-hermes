"""Executor, adapter, recovery, and isolation-boundary acceptance tests."""
from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from fake_todoist import FakeTodoist


NOW = datetime(2026, 1, 2, tzinfo=timezone.utc)
FP = "0123456789abcdef"
REPO = Path(__file__).resolve().parents[1]
TOKEN = "synthetic-test-token-not-a-credential"


def modules():
    return (
        importlib.import_module("ruby.hands.executor"),
        importlib.import_module("ruby.hands.protocol"),
        importlib.import_module("ruby.hands.log"),
        importlib.import_module("ruby.hands.queue"),
        importlib.import_module("ruby.hands.todoist"),
    )


GRANT_SOURCE = {"chat_id": "424242", "user_ids": ["424242"]}


def configure(data: Path, base_url: str, budgets=None):
    """S17 (protocol v2): hands also needs Ruby's control dir (HOLD / STOP) and the authorized grant source."""
    data.mkdir(parents=True, exist_ok=True)
    control = data.parent / f"{data.name}-ruby-control"
    control.mkdir(exist_ok=True)
    (data / "hands.json").write_text(
        json.dumps({"todoist_base_url": base_url, "budgets": budgets or {}, "ruby_workspace": str(control),
                    "grant_source": GRANT_SOURCE}), encoding="utf-8"
    )
    importlib.import_module("ruby.hands.queue").ensure(data / "queue")
    return data


def grant(data: Path, doc: dict, now=NOW):
    """Issue the user's grant for ``doc`` as Ruby's agent-free issuer does (v2: every write needs one)."""
    authority = importlib.import_module("ruby.hands.authority")
    g = authority.build_grant(request_id=doc["request_id"], action_type=doc["action_type"], params=doc["params"],
                              source={"chat_id": "424242", "message_id": "901", "user_id": "424242"}, now=now)
    authority.write_grant(data / "queue", g)
    return g


def request(p, action_type, tasks, *, request_id="request_0001", now=NOW, lane="personal"):
    if action_type == "todoist.reschedule":
        params = {"tasks": [{"id": task["id"], "seen": p.fingerprint(task),
                             "due_date": "2026-02-03"} for task in tasks]}
    elif action_type == "todoist.set_priority":
        params = {"tasks": [{"id": task["id"], "seen": p.fingerprint(task),
                             "priority": 4} for task in tasks]}
    else:
        raise AssertionError(action_type)
    return p.build_request(
        action_type, params["tasks"], request_id=request_id,
        why_ref="todoist:task-001", origin_lane=lane, level="act", now=now, evidence_sources=["todoist"],
    )


def process_one(data: Path, doc: dict, fake: FakeTodoist, *, now=NOW, token=TOKEN, factory=None, with_grant=True):
    executor, p, log, _queue, todoist = modules()
    if (with_grant and isinstance(doc, dict) and doc.get("action_type") in p.ALLOWLIST
            and p.validate_request(doc, now)[0]):
        grant(data, doc, now)
    conn = log.open_log(data)
    config = executor.load_config(data)
    if token is not None:
        config["token"] = token
    if factory is None:
        factory = lambda cfg: todoist.Adapter(cfg["todoist_base_url"], cfg.get("token"))
    try:
        return executor.process(conn, doc, now=now, adapter_factory=factory, config=config), conn
    except BaseException:
        conn.close()
        raise


def test_reschedule_executes_and_persists_inverse_and_undo_token(tmp_path):
    executor, p, log, _queue, _todoist = modules()
    with FakeTodoist() as fake:
        original = fake.add("task-001", due_date="2026-01-05")
        data = configure(tmp_path / "hands", fake.base_url)
        doc = request(p, "todoist.reschedule", [original])
        response, conn = process_one(data, doc, fake)
        assert response["status"] == "executed" and response["ok"] is True
        assert response["result_ref"] == "todoist:1"
        assert response["counts"] == {"tasks": 1, "written": 1}
        assert response["undo_token"] and response["undo_expires_at"]
        row = log.get_by_request(conn, doc["request_id"])
        inverse = json.loads(row["inverse"])
        assert row["status"] == "executed" and row["action_type"] == "todoist.reschedule"
        assert inverse[0]["id"] == "task-001" and inverse[0]["body"] == {"due_date": "2026-01-05"}
        assert inverse[0]["after_fp"] == p.fingerprint(fake.tasks["task-001"])
        assert fake.tasks["task-001"]["due"]["date"] == "2026-02-03"
        conn.close()


def test_set_priority_executes_through_the_todoist_adapter(tmp_path):
    _executor, p, _log, _queue, _todoist = modules()
    with FakeTodoist() as fake:
        original = fake.add("task-001", priority=1)
        data = configure(tmp_path / "hands", fake.base_url)
        doc = request(p, "todoist.set_priority", [original])
        response, conn = process_one(data, doc, fake)
        assert response["status"] == "executed"
        assert fake.tasks["task-001"]["priority"] == 4
        assert [r[2] for r in fake.requests if r[0] == "POST"] == [{"priority": 4}]
        conn.close()


def test_drift_and_completed_tasks_refuse_without_writes(tmp_path):
    _executor, p, _log, _queue, _todoist = modules()
    with FakeTodoist() as fake:
        original = fake.add("task-001")
        data = configure(tmp_path / "hands", fake.base_url)
        doc = request(p, "todoist.set_priority", [original])
        fake.edit("task-001", content="changed after Ruby read")
        response, conn = process_one(data, doc, fake)
        assert (response["status"], response["code"]) == ("refused", "drift")
        assert response["counts"] == {"tasks": 1, "drifted": 1}
        assert not any(method == "POST" for method, _, _ in fake.requests)
        conn.close()

    with FakeTodoist() as fake:
        original = fake.add("task-001")
        fake.tasks["task-001"]["checked"] = True
        data = configure(tmp_path / "completed", fake.base_url)
        doc = request(p, "todoist.set_priority", [original])
        response, conn = process_one(data, doc, fake)
        assert (response["status"], response["code"]) == ("refused", "drift")
        assert not any(method == "POST" for method, _, _ in fake.requests)
        conn.close()


def test_recurring_reschedule_preserves_rule_and_uses_due_string(tmp_path):
    _executor, p, _log, _queue, _todoist = modules()
    with FakeTodoist() as fake:
        original = fake.add("task-001", due_date="2026-01-05",
                            due_string="every monday starting 2026-01-05", recurring=True)
        data = configure(tmp_path / "hands", fake.base_url)
        doc = request(p, "todoist.reschedule", [original])
        response, conn = process_one(data, doc, fake)
        assert response["status"] == "executed"
        due = fake.tasks["task-001"]["due"]
        assert due["is_recurring"] is True and due["date"] == "2026-02-03"
        write = next(body for method, _, body in fake.requests if method == "POST")
        assert write == {"due_string": "every monday starting 2026-02-03", "due_lang": "en"}
        assert "due_date" not in write
        conn.close()


def test_recurrence_loss_is_detected_and_the_task_is_restored(tmp_path, monkeypatch):
    _executor, p, log, _queue, todoist = modules()
    with FakeTodoist() as fake:
        original = fake.add("task-001", due_date="2026-01-05",
                            due_string="every monday starting 2026-01-05", recurring=True)
        data = configure(tmp_path / "hands", fake.base_url)
        doc = request(p, "todoist.reschedule", [original])
        monkeypatch.setattr(todoist, "reschedule_body", lambda _task, date: {"due_date": date})
        response, conn = process_one(data, doc, fake)
        assert (response["status"], response["code"]) == ("failed", "recurrence_lost")
        due = fake.tasks["task-001"]["due"]
        assert due["is_recurring"] is True and due["date"] == "2026-01-05"
        assert any(method == "POST" and body == {"due_date": "2026-02-03"}
                   for method, _, body in fake.requests)
        inverse = json.loads(log.get_by_request(conn, doc["request_id"])["inverse"])
        assert inverse[0]["after_fp"] and len(inverse[0]["after_fp"]) == 16
        assert inverse[0]["after_fp"] != p.fingerprint(fake.tasks["task-001"])
        conn.close()


def test_second_write_failure_rolls_back_all_attempted_tasks(tmp_path, monkeypatch):
    _executor, p, _log, _queue, todoist = modules()
    with FakeTodoist() as fake:
        first = fake.add("task-001", due_date="2026-01-05")
        second = fake.add("task-002", due_date="2026-01-06")
        before = {k: json.loads(json.dumps(v)) for k, v in fake.tasks.items()}
        data = configure(tmp_path / "hands", fake.base_url)
        doc = request(p, "todoist.reschedule", [first, second])
        adapter_cls = todoist.Adapter
        original_update = adapter_cls.update_task
        calls = 0

        def fail_second(self, task_id, body):
            nonlocal calls
            calls += 1
            if calls == 2:
                fake.fail_next(502)
            return original_update(self, task_id, body)

        monkeypatch.setattr(adapter_cls, "update_task", fail_second)
        response, conn = process_one(data, doc, fake)
        assert response["status"] == "failed" and response["code"] == "http_502"
        assert fake.tasks["task-001"]["due"]["date"] == before["task-001"]["due"]["date"]
        assert fake.tasks["task-002"]["due"]["date"] == before["task-002"]["due"]["date"]
        # outcome logic: the rejected second write never landed, so it gets no same-value "restore" write; the
        # landed first write is put back (was ``>= 4`` POSTs, which required that redundant write)
        posts = [path.rsplit("/", 1)[-1] for method, path, _ in fake.requests if method == "POST"]
        assert posts == ["task-001", "task-002", "task-001"]
        conn.close()


def test_rolling_request_and_task_budgets_reject_excess(tmp_path):
    _executor, p, _log, _queue, _todoist = modules()
    with FakeTodoist() as fake:
        first = fake.add("task-001")
        data = configure(tmp_path / "request-budget", fake.base_url,
                         {"todoist.set_priority": {"requests_per_day": 1, "tasks_per_day": 5}})
        first_doc = request(p, "todoist.set_priority", [first], request_id="request_0001")
        response, conn = process_one(data, first_doc, fake)
        assert response["status"] == "executed"
        second_task = fake.add("task-002")
        second_doc = request(p, "todoist.set_priority", [second_task], request_id="request_0002")
        second, conn2 = process_one(data, second_doc, fake)
        assert (second["status"], second["code"]) == ("rejected", "budget")
        assert not any(path.endswith("task-002") and method == "POST"
                       for method, path, _ in fake.requests)
        conn.close()
        conn2.close()

    with FakeTodoist() as fake:
        first, second = fake.add("task-001"), fake.add("task-002")
        data = configure(tmp_path / "task-budget", fake.base_url,
                         {"todoist.reschedule": {"requests_per_day": 10, "tasks_per_day": 1}})
        doc = request(p, "todoist.reschedule", [first, second])
        response, conn = process_one(data, doc, fake)
        assert (response["status"], response["code"]) == ("rejected", "budget")
        assert not any(method == "POST" for method, _, _ in fake.requests)
        conn.close()


def test_never_and_work_requests_are_rejected_without_http_calls(tmp_path):
    executor, p, _log, _queue, _todoist = modules()
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data = configure(tmp_path / "hands", fake.base_url)
        bad = request(p, "todoist.reschedule", [task])
        bad["action_type"] = "email.send"
        refused, conn = process_one(data, bad, fake)
        assert refused["status"] == "rejected" and refused["code"] == "never:email_send"
        work = request(p, "todoist.reschedule", [task], request_id="request_0002")
        work["origin_lane"] = "work"
        refused_work, conn2 = process_one(data, work, fake)
        assert refused_work["status"] == "rejected" and refused_work["code"] == "never:work_lane"
        assert fake.requests == []
        conn.close()
        conn2.close()


def test_invalid_request_labels_are_not_persisted_as_source_text(tmp_path):
    _executor, p, log, _queue, _todoist = modules()
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data = configure(tmp_path / "hands", fake.base_url)
        doc = request(p, "todoist.reschedule", [task])
        doc["action_type"] = "private source note"
        doc["why_ref"] = "private source detail"
        response, conn = process_one(data, doc, fake)
        row = log.get_by_request(conn, doc["request_id"])
        assert response["code"] == "not_allowlisted"
        assert row["action_type"] == "unknown" and row["why_ref"] is None
        conn.close()


def test_same_request_is_idempotent_and_started_rows_are_interrupted(tmp_path):
    executor, p, log, _queue, _todoist = modules()
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data = configure(tmp_path / "hands", fake.base_url)
        doc = request(p, "todoist.set_priority", [task])
        first, conn = process_one(data, doc, fake)
        writes = len([1 for method, _, _ in fake.requests if method == "POST"])
        second = executor.process(
            conn, doc, now=NOW,
            adapter_factory=lambda cfg: importlib.import_module("ruby.hands.todoist").Adapter(
                cfg["todoist_base_url"], cfg.get("token")),
            config={**executor.load_config(data), "token": TOKEN},
        )
        assert second == first
        assert len([1 for method, _, _ in fake.requests if method == "POST"]) == writes
        conn.close()

    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data = configure(tmp_path / "interrupted", fake.base_url)
        doc = request(p, "todoist.set_priority", [task])
        conn = log.open_log(data)
        log.insert_started(conn, request_id=doc["request_id"], action_type=doc["action_type"],
                           level=doc["level"], origin_lane=doc["origin_lane"],
                           why_ref=doc["why_ref"], task_count=1, created_at=doc["created_at"],
                           inverse=[{"id": "task-001", "body": {"priority": 1}, "after_fp": None}])
        cfg = {**executor.load_config(data), "token": TOKEN}
        response = executor.process(
            conn, doc, now=NOW,
            adapter_factory=lambda c: importlib.import_module("ruby.hands.todoist").Adapter(
                c["todoist_base_url"], c.get("token")), config=cfg,
        )
        assert (response["status"], response["code"]) == ("failed", "interrupted")
        assert log.get_by_request(conn, doc["request_id"])["status"] == "interrupted"
        assert not any(method == "POST" for method, _, _ in fake.requests)
        conn.close()


def test_undo_restores_recurring_due_and_original_row_and_rejects_second_undo(tmp_path):
    executor, p, log, _queue, todoist = modules()
    with FakeTodoist() as fake:
        original = fake.add("task-001", due_date="2026-01-05",
                            due_string="every monday starting 2026-01-05", recurring=True,
                            priority=2)
        data = configure(tmp_path / "hands", fake.base_url)
        action = request(p, "todoist.reschedule", [original])
        result, conn = process_one(data, action, fake)
        undo_doc = p.build_undo(result["undo_token"], request_id="request_0002",
                                why_ref="todoist:task-001", now=NOW + timedelta(minutes=1))
        undo, conn2 = process_one(data, undo_doc, fake, now=NOW + timedelta(minutes=1))
        assert undo["status"] == "undone" and undo["code"] == "undone"
        due = fake.tasks["task-001"]["due"]
        assert due["date"] == "2026-01-05" and due["is_recurring"] is True
        assert due["string"] == "every monday starting 2026-01-05"
        original_row = log.get_by_request(conn, action["request_id"])
        assert original_row["status"] == "undone" and original_row["undo_request_id"] == "request_0002"
        second_doc = p.build_undo(result["undo_token"], request_id="request_0003",
                                  why_ref="todoist:task-001", now=NOW + timedelta(minutes=2))
        second, conn3 = process_one(data, second_doc, fake, now=NOW + timedelta(minutes=2))
        assert (second["status"], second["code"]) == ("refused", "undo_done")
        conn.close()
        conn2.close()
        conn3.close()


def test_undo_drift_expiry_and_unknown_token_are_refused(tmp_path):
    _executor, p, _log, _queue, _todoist = modules()
    with FakeTodoist() as fake:
        original = fake.add("task-001", priority=1)
        data = configure(tmp_path / "drift", fake.base_url)
        action = request(p, "todoist.set_priority", [original])
        result, conn = process_one(data, action, fake)
        fake.edit("task-001", content="subsequent user edit")
        fake.requests.clear()
        undo_doc = p.build_undo(result["undo_token"], request_id="request_0002",
                                why_ref="todoist:task-001", now=NOW + timedelta(minutes=1))
        response, conn2 = process_one(data, undo_doc, fake, now=NOW + timedelta(minutes=1))
        assert (response["status"], response["code"]) == ("refused", "undo_drift")
        assert not any(method == "POST" for method, _, _ in fake.requests)
        conn.close()
        conn2.close()

    with FakeTodoist() as fake:
        original = fake.add("task-001", priority=1)
        data = configure(tmp_path / "expired", fake.base_url)
        action = request(p, "todoist.set_priority", [original])
        result, conn = process_one(data, action, fake)
        late = NOW + timedelta(hours=25)
        doc = p.build_undo(result["undo_token"], request_id="request_0002",
                           why_ref="todoist:task-001", now=late)
        response, conn2 = process_one(data, doc, fake, now=late)
        assert (response["status"], response["code"]) == ("refused", "undo_expired")
        conn.close()
        conn2.close()

    with FakeTodoist() as fake:
        data = configure(tmp_path / "unknown", fake.base_url)
        doc = p.build_undo("unknown_token_1234567890", request_id="request_0001",
                           why_ref="todoist:task-001", now=NOW)
        response, conn = process_one(data, doc, fake)
        assert (response["status"], response["code"]) == ("refused", "undo_unknown")
        assert fake.requests == []
        conn.close()


def test_missing_token_fails_without_http_or_secret_leak(tmp_path, monkeypatch):
    executor, p, _log, _queue, _todoist = modules()
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data = configure(tmp_path / "hands", fake.base_url)
        monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)
        (data.parent / ".env").unlink(missing_ok=True)
        doc = request(p, "todoist.reschedule", [task])
        response, conn = process_one(data, doc, fake, token=None)
        assert (response["status"], response["code"]) == ("failed", "no_token")
        assert fake.requests == []
        assert TOKEN not in json.dumps(response)
        conn.close()


def test_run_once_processes_file_drop_and_writes_bounded_response(tmp_path, monkeypatch):
    executor, p, _log, q, _todoist = modules()
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        data = configure(tmp_path / "hands", fake.base_url)
        monkeypatch.setenv("TODOIST_API_TOKEN", fake.token)
        q.ensure(data / "queue")
        doc = request(p, "todoist.reschedule", [task])
        grant(data, doc)
        q.enqueue(data / "queue", doc)
        counts = executor.run_once(now=NOW, data=data)
        assert counts.get("executed") == 1
        response = q.read_response(data / "queue", doc["request_id"])
        assert response and response["status"] == "executed"
        assert (data / "queue" / "done" / f"{doc['request_id']}.json").exists()


def test_safety_refuses_ruby_data_directory_or_database(tmp_path):
    executor, _p, _log, _queue, _todoist = modules()
    nested = tmp_path / "ruby" / "workspace"
    result = executor.run_once(now=NOW, data=nested)
    assert result == {"tick": "refused", "reason": "not_hands_profile"}
    assert not nested.exists()
    with FakeTodoist() as fake:
        data = configure(tmp_path / "hands-data", fake.base_url)
        (data / ("ruby" + ".db")).write_bytes(b"")
        assert executor.run_once(now=NOW, data=data) == {"tick": "refused", "reason": "not_hands_profile"}


def test_main_exits_nonzero_when_tick_reports_failure(tmp_path, monkeypatch):
    """A cron tick that could not run must exit non-zero, or Hermes records success forever.

    run_once reports refused/failed as return values (it never raises); main() must map them
    to exit 1. A busy tick (another runner holds the lock) is a normal overlap and stays 0.
    """
    executor, *_ = modules()
    data = tmp_path / "hands"
    data.mkdir()
    (data / "hands.json").write_text("{ not json", encoding="utf-8")
    monkeypatch.setenv("HANDS_DATA", str(data))
    assert executor.run_once(now=NOW, data=data) == {"tick": "failed", "reason": "config"}
    assert executor.main() == 1                      # {"tick": "failed"} from ConfigError
    monkeypatch.setenv("HANDS_DATA", str(tmp_path / "ruby" / "workspace"))
    assert executor.main() == 1                      # {"tick": "refused"} unsafe data dir
    monkeypatch.setattr(executor, "run_once", lambda **kw: {"tick": "busy"})
    assert executor.main() == 0                      # overlapping tick: nothing wrong
    # A healthy tick that merely processed refused/expired requests reports them as counts
    # keys; those outcome names must never be read as tick failures.
    monkeypatch.setattr(executor, "run_once", lambda **kw: {"refused": 2, "failed": 1})
    assert executor.main() == 0


def test_installed_script_processes_queue_silently_in_subprocess(tmp_path):
    _executor, p, _log, q, _todoist = modules()
    with FakeTodoist() as fake:
        task = fake.add("task-001")
        profile = tmp_path / "profile"
        scripts = profile / "scripts"
        package = scripts / "ruby" / "hands"
        package.mkdir(parents=True)
        (scripts / "ruby" / "__init__.py").write_text("\"\"\"Installed hands package.\"\"\"\n", encoding="utf-8")
        source = REPO / "ruby" / "hands"
        for path in source.glob("*.py"):
            shutil.copy2(path, package / path.name)
        script = scripts / "ruby_hands.py"
        shutil.copy2(REPO / "scripts" / "ruby_hands.py", script)
        data = configure(profile / "workspace", fake.base_url)
        q.ensure(data / "queue")
        doc = request(p, "todoist.reschedule", [task])
        grant(data, doc)
        q.enqueue(data / "queue", doc)
        env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "HANDS_DATA"}}
        env.update({"HANDS_DATA": str(data), "TODOIST_API_TOKEN": fake.token,
                    "HANDS_NOW": NOW.isoformat(timespec="seconds")})
        result = subprocess.run([sys.executable, str(script)], cwd=scripts, env=env,
                                capture_output=True, text=True, timeout=30, check=False)
        assert result.returncode == 0
        assert result.stdout == "" and result.stderr == ""
        response = q.read_response(data / "queue", doc["request_id"])
        assert response and response["status"] == "executed"
        database = (data / "hands.db").read_bytes()
        assert fake.token.encode() not in database
        assert fake.token not in json.dumps(response)


def test_adapter_helpers_keep_recurrence_and_restore_due_shapes():
    _executor, _p, _log, _queue, todoist = modules()
    assert todoist.strip_starting("every monday STARTING 2026-01-05") == "every monday"
    assert todoist.strip_starting("every month from 2026-01-01") == "every month"
    recurring = {"due": {"string": "every monday starting 2026-01-05",
                          "date": "2026-01-05", "is_recurring": True, "lang": "en"}}
    assert todoist.reschedule_body(recurring, "2026-02-03") == {
        "due_string": "every monday starting 2026-02-03", "due_lang": "en"}
    assert todoist.restore_due_body({"due": None}) == {"due_string": "no date"}
    assert todoist.restore_due_body({"due": {"date": "2026-01-05", "string": "every monday starting 2026-01-05",
                                               "is_recurring": True}}) == {
        "due_string": "every monday starting 2026-01-05"}
    assert todoist.restore_due_body({"due": {"date": "2026-01-05", "datetime": "2026-01-05T09:00:00Z"}}) == {
        "due_datetime": "2026-01-05T09:00:00Z"}
    assert todoist.priority_body(3) == {"priority": 3}
    before = {"due": recurring["due"]}
    assert todoist.check_written(before, {"due": {"date": "2026-02-03", "is_recurring": False}},
                                 "reschedule", "2026-02-03") == "recurrence_lost"
    assert todoist.check_written({}, {"priority": 3}, "set_priority", 4) == "write_mismatch"


def test_adapter_url_token_header_and_fixed_error_codes():
    _executor, _p, _log, _queue, todoist = modules()
    with pytest.raises(ValueError):
        todoist.check_base_url("http://example.com/api/v1/")
    with pytest.raises(ValueError):
        todoist.check_base_url("https://example.com/api/v1")
    assert todoist.check_base_url("http://127.0.0.1:1234/api/v1/")
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append((method, url, headers, body, timeout))
        return 200, b'{"id":"task-001"}'

    adapter = todoist.Adapter("http://127.0.0.1:1234/api/v1/", TOKEN, transport=transport)
    assert TOKEN not in repr(adapter)
    assert adapter.get_task("task-001") == {"id": "task-001"}
    assert calls[0][2] == {"Authorization": f"Bearer {TOKEN}"}
    assert TOKEN not in calls[0][1]

    def failing(*_args):
        return 502, b"secret-looking provider body"

    with pytest.raises(todoist.AdapterError) as error:
        todoist.Adapter("http://127.0.0.1:1234/api/v1/", TOKEN, transport=failing).get_task("task-001")
    assert error.value.code == "http_502"
    assert "secret-looking" not in str(error.value) and TOKEN not in str(error.value)


def test_config_and_env_file_parsing_reject_unknown_keys_and_find_token(tmp_path, monkeypatch):
    executor, _p, _log, _queue, _todoist = modules()
    data = tmp_path / "hands"
    data.mkdir()
    (data / "hands.json").write_text(json.dumps({"unknown": True}), encoding="utf-8")
    with pytest.raises(executor.ConfigError):
        executor.load_config(data)
    (data / "hands.json").write_text("{}", encoding="utf-8")
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nexport TODOIST_API_TOKEN='synthetic env token' # note\n", encoding="utf-8")
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)
    assert executor.read_token(data) == "synthetic env token"
    monkeypatch.setenv("TODOIST_API_TOKEN", "environment token")
    assert executor.read_token(data) == "environment token"


def test_data_dir_resolves_hands_home_without_ruby_data_access(tmp_path, monkeypatch):
    executor, _p, _log, _queue, _todoist = modules()
    home = tmp_path / "profiles" / "ruby-hands"
    monkeypatch.delenv("HANDS_DATA", raising=False)
    monkeypatch.setenv("HERMES_HOME", str(home))
    assert executor.data_dir() == home / "workspace"
