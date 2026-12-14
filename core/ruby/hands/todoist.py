"""Minimal Todoist REST adapter with loopback-only HTTP support for offline tests."""
from __future__ import annotations

import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import urlsplit

DEFAULT_BASE = "https://api.todoist.com/api/v1/"


class AdapterError(RuntimeError):
    """Provider failure represented only by a fixed, non-sensitive reason code."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def check_base_url(url: str) -> str:
    """Require HTTPS, except for literal loopback HTTP used by local fixtures."""
    if not isinstance(url, str) or not url.endswith("/"):
        raise ValueError("Todoist base URL must end with slash")
    parsed = urlsplit(url)
    if parsed.username is not None or parsed.password is not None or not parsed.hostname:
        raise ValueError("invalid Todoist base URL")
    if parsed.query or parsed.fragment:
        raise ValueError("invalid Todoist base URL")
    if parsed.scheme == "https":
        return url
    if parsed.scheme == "http" and parsed.hostname.lower() in {"127.0.0.1", "localhost", "::1"}:
        return url
    raise ValueError("Todoist base URL must use HTTPS or local loopback HTTP")


def _http_transport(method, url, headers, body, timeout):
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class Adapter:
    """Small credential-safe client for the Todoist task GET/POST endpoints."""

    def __init__(self, base_url: str, token: str, transport=None, timeout: float = 15.0):
        self.base_url = check_base_url(base_url)
        self._token = token
        self.transport = transport or _http_transport
        self.timeout = float(timeout)

    def __repr__(self):
        return f"Adapter(base_url={self.base_url!r}, timeout={self.timeout!r})"

    def _call(self, method, url, body=None):
        headers = {"Authorization": f"Bearer {self._token}"}
        body_bytes = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            body_bytes = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            result = self.transport(method, url, headers, body_bytes, self.timeout)
        except AdapterError:
            raise
        except (TimeoutError, socket.timeout) as exc:
            raise AdapterError("timeout") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise AdapterError("timeout") from exc
            raise AdapterError(f"error:{type(exc).__name__}") from exc
        except Exception as exc:
            raise AdapterError(f"error:{type(exc).__name__}") from exc
        if (not isinstance(result, tuple) or len(result) != 2 or
                not isinstance(result[0], int) or not isinstance(result[1], (bytes, bytearray))):
            raise AdapterError("bad_response")
        return result[0], bytes(result[1])

    @staticmethod
    def _object(status: int, body: bytes) -> dict:
        if status != 200:
            raise AdapterError(f"http_{status}")
        try:
            value = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AdapterError("bad_response") from exc
        if not isinstance(value, dict):
            raise AdapterError("bad_response")
        return value

    def get_task(self, task_id: str) -> dict:
        url = self.base_url + "tasks/" + urllib.parse.quote(str(task_id), safe="")
        status, body = self._call("GET", url)
        return self._object(status, body)

    def update_task(self, task_id: str, body: dict) -> dict:
        url = self.base_url + "tasks/" + urllib.parse.quote(str(task_id), safe="")
        status, response = self._call("POST", url, body)
        if status == 204:
            return self.get_task(task_id)
        return self._object(status, response)


def strip_starting(value: str) -> str:
    """Remove a recurrence's trailing starting/from clause before rebasing it."""
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+(?:starting\s+.+|from\s+.+)\s*$", "", value, flags=re.IGNORECASE).strip()


def reschedule_body(task: dict, new_date: str) -> dict:
    due = task.get("due")
    if isinstance(due, dict) and due.get("is_recurring") and due.get("string"):
        body = {"due_string": f"{strip_starting(due['string'])} starting {new_date}"}
        if due.get("lang") is not None:
            body["due_lang"] = due["lang"]
        return body
    return {"due_date": new_date}


def restore_due_body(prior_task: dict) -> dict:
    due = prior_task.get("due")
    if not isinstance(due, dict):
        return {"due_string": "no date"}
    if due.get("is_recurring") and due.get("string"):
        prior_date = str(due.get("date") or "")[:10]
        if prior_date:
            return {"due_string": f"{strip_starting(due['string'])} starting {prior_date}"}
    if due.get("datetime"):
        return {"due_datetime": due["datetime"]}
    if due.get("date"):
        return {"due_date": str(due["date"])[:10]}
    return {"due_string": "no date"}


def priority_body(priority: int) -> dict:
    return {"priority": priority}


def check_written(before: dict, after: dict, kind: str, value) -> str | None:
    """Check a provider response and ensure recurrence was not silently discarded."""
    kind = kind.rsplit(".", 1)[-1]
    if kind == "reschedule":
        due = after.get("due")
        actual = due.get("date") if isinstance(due, dict) else None
        actual = actual[:10] if isinstance(actual, str) else actual
        if actual != value:
            return "write_mismatch"
        prior_due = before.get("due")
        if (isinstance(prior_due, dict) and prior_due.get("is_recurring") and
                not (isinstance(due, dict) and due.get("is_recurring"))):
            return "recurrence_lost"
        return None
    if kind == "set_priority":
        return None if after.get("priority") == value else "write_mismatch"
    return "write_mismatch"
