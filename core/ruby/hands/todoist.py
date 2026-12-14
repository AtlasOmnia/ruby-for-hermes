"""Minimal Todoist REST adapter with loopback-only HTTP support for offline tests.

The default transport sends the Bearer token the way ``ruby.outbound_http`` does, but stays stdlib-only because this
package is installed alone into the ruby-hands profile: one direct ``http.client`` connection to the URL's own host
(never an environment / system proxy), verified TLS for https, and no redirect is followed, so a 3xx comes back as
``http_<status>``. A response over :data:`MAX_RESPONSE_BYTES` is ``bad_response``, never truncated."""
from __future__ import annotations

import http.client
import json
import re
import socket
import ssl
import urllib.error
import urllib.parse
from urllib.parse import urlsplit

from . import protocol

DEFAULT_BASE = "https://api.todoist.com/api/v1/"
MAX_RESPONSE_BYTES = 4_000_000
_TLS: ssl.SSLContext | None = None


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
    global _TLS
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
        raise ValueError("invalid Todoist URL")
    port = parts.port or (443 if scheme == "https" else 80)
    try:
        if scheme == "https":
            _TLS = _TLS or ssl.create_default_context()
            conn = http.client.HTTPSConnection(parts.hostname, port, timeout=timeout, context=_TLS)
        else:
            conn = http.client.HTTPConnection(parts.hostname, port, timeout=timeout)
        try:
            conn.request(method, (parts.path or "/") + (f"?{parts.query}" if parts.query else ""), body=body,
                         headers=headers)
            response = conn.getresponse()
            status, raw = int(response.status), response.read(MAX_RESPONSE_BYTES + 1)
        finally:
            conn.close()
    except http.client.HTTPException:
        raise
    except OSError as exc:  # the stdlib client's old shape: URLError, a timeout as its reason
        raise urllib.error.URLError(exc) from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise AdapterError("bad_response")
    return status, raw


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


def _shape(task: dict) -> dict:
    """The task's mutable state without ``updated_at`` (a write always bumps it)."""
    return {"id": str(task.get("id")), "content": task.get("content"), "description": task.get("description"),
            "priority": task.get("priority"), "due": protocol._norm_due(task.get("due")),
            "deadline": protocol.deadline_of(task), "done": bool(task.get("checked") or task.get("is_completed"))}


def unchanged(before: dict, observed: dict) -> bool:
    return isinstance(observed, dict) and _shape(before) == _shape(observed)


def postcondition(before: dict, observed, kind: str, value) -> str | None:
    """planning verify: judge an independent read-back (never the write answer). ``None`` only when the target field
    shows exactly the requested value and every other mutable field is as the fresh read before the write."""
    if not isinstance(observed, dict):
        return "unverified"
    kind = kind.rsplit(".", 1)[-1]
    b, o = _shape(before), _shape(observed)
    if o["id"] != b["id"] or o["done"]:
        return "postcondition_mismatch"
    code = check_written(before, observed, kind, value)
    if code:
        return code
    if o["deadline"] != b["deadline"]:
        return "deadline_changed" if kind == "reschedule" else "concurrent_edit"
    target = "due" if kind == "reschedule" else "priority"
    return "concurrent_edit" if any(o[k] != b[k] for k in o if k not in (target, "deadline")) else None
