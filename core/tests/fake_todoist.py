"""Loopback-only Todoist fixture with deterministic task state and request capture."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


class FakeTodoist:
    """Small HTTP server modeling the task endpoints used by Ruby Hands."""

    def __init__(self):
        self.token = "synthetic-test-token-not-a-credential"
        self.tasks: dict[str, dict] = {}
        self.requests: list[tuple[str, str, dict | None]] = []
        self._counter = 0
        self._fail_status: int | None = None
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def _reply(self, status: int, payload: dict | None = None):
                body = b"" if payload is None else json.dumps(payload).encode("utf-8")
                self.send_response(status)
                if payload is not None:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def _task(self):
                parts = [p for p in urlsplit(self.path).path.split("/") if p]
                if len(parts) != 4 or parts[:3] != ["api", "v1", "tasks"]:
                    return None
                return fixture.tasks.get(parts[3])

            def _authorized(self):
                return self.headers.get("Authorization") == f"Bearer {fixture.token}"

            def do_GET(self):
                if not self._authorized():
                    self._reply(401, {"error": "unauthorized"})
                    return
                task_id = self.path.rsplit("/", 1)[-1]
                fixture.requests.append(("GET", urlsplit(self.path).path, None))
                task = self._task()
                self._reply(200, task) if task is not None else self._reply(404, {"error": "missing"})

            def do_POST(self):
                if not self._authorized():
                    self._reply(401, {"error": "unauthorized"})
                    return
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                try:
                    body = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._reply(400, {"error": "bad json"})
                    return
                fixture.requests.append(("POST", urlsplit(self.path).path, body))
                if fixture._fail_status is not None:
                    status, fixture._fail_status = fixture._fail_status, None
                    self._reply(status, {"error": "synthetic failure"})
                    return
                task = self._task()
                if task is None:
                    self._reply(404, {"error": "missing"})
                    return
                if "priority" in body:
                    task["priority"] = body["priority"]
                elif "due_date" in body:
                    value = body["due_date"]
                    task["due"] = {
                        "date": value,
                        "string": value,
                        "is_recurring": False,
                        "timezone": None,
                    }
                elif "due_datetime" in body:
                    value = body["due_datetime"]
                    task["due"] = {
                        "date": value[:10],
                        "datetime": value,
                        "string": value,
                        "is_recurring": False,
                        "timezone": None,
                    }
                elif "due_string" in body:
                    value = body["due_string"]
                    if value.lower() == "no date":
                        task["due"] = None
                    elif value.lower().startswith("every"):
                        marker = " starting "
                        due_date = "2026-01-01"
                        index = value.lower().rfind(marker)
                        if index >= 0:
                            due_date = value[index + len(marker):index + len(marker) + 10]
                        task["due"] = {
                            "date": due_date,
                            "string": value,
                            "is_recurring": True,
                            "timezone": None,
                        }
                    elif len(value) == 10:
                        task["due"] = {
                            "date": value,
                            "string": value,
                            "is_recurring": False,
                            "timezone": None,
                        }
                    else:
                        self._reply(400, {"error": "invalid due string"})
                        return
                else:
                    self._reply(400, {"error": "unsupported body"})
                    return
                fixture._bump(task)
                self._reply(200, task)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self.base_url = f"http://127.0.0.1:{self._server.server_port}/api/v1/"

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_args):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3)

    def _bump(self, task: dict):
        self._counter += 1
        task["updated_at"] = f"2026-01-01T00:00:{self._counter:02d}Z"

    def add(
        self,
        task_id: str,
        content: str = "Fixture task",
        due_date: str | None = None,
        due_string: str | None = None,
        recurring: bool = False,
        priority: int = 1,
        description: str = "",
    ) -> dict:
        due = None
        if due_string is not None or due_date is not None:
            if recurring:
                due_string = due_string or "every day"
                due = {
                    "date": due_date or "2026-01-01",
                    "string": due_string,
                    "is_recurring": True,
                    "timezone": None,
                    "lang": "en",
                }
            else:
                value = due_date or due_string
                due = {
                    "date": value[:10],
                    "string": value,
                    "is_recurring": False,
                    "timezone": None,
                    "lang": "en",
                }
        task = {
            "id": task_id,
            "content": content,
            "description": description,
            "priority": priority,
            "checked": False,
            "due": due,
            "updated_at": "2026-01-01T00:00:00Z",
        }
        self.tasks[task_id] = task
        return task

    def fail_next(self, status: int):
        self._fail_status = status

    def edit(self, task_id: str, **changes):
        task = self.tasks[task_id]
        task.update(changes)
        self._bump(task)
        return task
