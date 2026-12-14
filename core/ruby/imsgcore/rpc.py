"""Minimal ``imsg rpc`` JSON-RPC 2.0 client over the child's stdin/stdout (no network, no listener). Stdlib only.

Documented contract (imsg 0.20.0 ``docs/rpc.md``): one JSON object per line; delivery failures carry
``data = {retry_safe, disposition, transport, operation, detail}`` with disposition ``not_started`` (proved never
dispatched), ``may_have_completed`` or ``still_in_flight``. Only ``not_started`` (plus pre-dispatch protocol
rejections and a child that never started) is definitive no-send evidence; everything else is ambiguous.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time

# JSON-RPC rejections that happen before any dispatch (framing / unknown method / invalid params / not admitted)
PRE_DISPATCH_CODES = frozenset({-32700, -32600, -32601, -32602, -32000})


class RpcError(Exception):
    def __init__(self, code, message: str = "", data=None):
        super().__init__(f"rpc error {code}")
        self.code = code
        self.data = data if isinstance(data, dict) else None

    @property
    def definitive_no_send(self) -> bool:
        if self.data is not None and "disposition" in self.data:
            return self.data.get("disposition") == "not_started" and self.data.get("retry_safe") is True
        return self.code in PRE_DISPATCH_CODES


class RpcUnavailable(Exception):
    """The child could not be started at all: nothing was dispatched."""


class RpcTimeout(Exception):
    """No response in time: the outcome is unknown."""


class RpcSession:
    """One ``imsg rpc`` child. ``call`` sends one request and waits for its response (notifications are queued)."""

    def __init__(self, imsg_bin: str, db: str | None = None, env: dict | None = None):
        argv = [imsg_bin, "rpc"] + (["--db", db] if db else [])
        try:
            self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, text=True, bufsize=1,
                                         env=env if env is not None else dict(os.environ))
        except OSError as exc:
            raise RpcUnavailable(type(exc).__name__) from None
        self._lines: queue.Queue = queue.Queue()
        self._next = 0
        self.notifications: list = []
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        try:
            for line in self.proc.stdout:
                self._lines.put(line)
        finally:
            self._lines.put(None)

    def call(self, method: str, params: dict | None, timeout: float):
        self._next += 1
        rid = self._next
        req = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            req["params"] = params
        try:
            self.proc.stdin.write(json.dumps(req) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            raise RpcTimeout("stdin_closed") from None
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise RpcTimeout("timeout")
            try:
                line = self._lines.get(timeout=left)
            except queue.Empty:
                raise RpcTimeout("timeout") from None
            if line is None:
                raise RpcTimeout("eof")
            try:
                doc = json.loads(line)
            except ValueError:
                continue
            if not isinstance(doc, dict):
                continue
            if "id" not in doc:
                self.notifications.append(doc)
                continue
            if doc.get("id") != rid:
                continue
            if "error" in doc:
                err = doc["error"] if isinstance(doc["error"], dict) else {}
                raise RpcError(err.get("code"), str(err.get("message", ""))[:80], err.get("data"))
            return doc.get("result")

    def close(self, grace: float = 15.0) -> None:
        """Close stdin (imsg drains accepted mutations, then exits). Kill only after the grace period."""
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
