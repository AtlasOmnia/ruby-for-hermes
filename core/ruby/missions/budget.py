"""Actual public-read limits across retries (Beta 5 initial ceiling: 6 public reads per mission).

The engine reserves ``public_reads_per_mission`` in its ledger but cannot see reads inside ``prepare``; research
reads each URL source once per invocation and the engine retries a transient failure on later fires. This module
counts every real fetch attempt per mission generation (``<occurrence id>@<revision>``) in
``<data>/missions/runtime/reads.json`` and persists the increment BEFORE the request is made, so a crash, a timeout
or a retry can never spend more than the cap. Only the worker holding the engine's single lease fetches; the file
lock still serializes writers. The file holds ids, counts and expiry times only.
"""
from __future__ import annotations

import json
import os
import re
import time as _time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from ruby import win_io
from ruby.missions import configuration as C
from ruby.missions.transport import FetchRefused

READS = "reads.json"
LOCK = "reads.lock"
SCHEMA = "ruby.missions.reads/1"
MAX_ENTRIES = 512
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@-]{0,127}@[1-9][0-9]{0,8}")


class BudgetError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def key_for(event: dict) -> str:
    return f"{event['id']}@{event['revision']}"


@contextmanager
def _locked(data: Path):
    d = C._existing_dir(Path(data))
    if d is None:
        raise BudgetError("not_set_up")
    path = d / LOCK
    fd = win_io.open_file(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = _time.monotonic() + C.LOCK_TIMEOUT_S
        while True:
            try:
                win_io.lock(fd, exclusive=True, blocking=False)
                break
            except BlockingIOError:
                if _time.monotonic() > deadline:
                    raise BudgetError("busy") from None
                _time.sleep(0.02)
        if not win_io.same_file(fd, path):
            raise BudgetError("unsafe_path")
        yield d
    finally:
        os.close(fd)


def _load(d: Path) -> dict:
    path = d / READS
    try:
        if not C._check_file(path):
            return {"schema": SCHEMA, "entries": {}}
        doc = json.loads(C._read_bytes(path).decode("utf-8"))
    except C.ConfigError:
        raise BudgetError("unsafe_path") from None
    except (OSError, ValueError):
        raise BudgetError("reads_unreadable") from None
    ok = (isinstance(doc, dict) and set(doc) == {"schema", "entries"} and doc["schema"] == SCHEMA
          and isinstance(doc["entries"], dict))
    if ok:
        for k, v in doc["entries"].items():
            if (not _KEY.fullmatch(k) or not isinstance(v, dict) or set(v) != {"used", "expires"}
                    or not C._int(v["used"]) or v["used"] < 0 or C._aware(v["expires"]) is None):
                ok = False
                break
    if not ok:
        raise BudgetError("reads_invalid")
    return doc


def used(data, key: str) -> int:
    """Reads spent so far for ``key`` (0 when unknown). Read-only."""
    d = C._existing_dir(Path(data))
    if d is None:
        return 0
    entry = _load(d)["entries"].get(key)
    return 0 if entry is None else entry["used"]


def take(data, key: str, *, cap: int, expires: datetime, now: datetime) -> bool:
    """Spend one read for ``key`` if fewer than ``cap`` were spent; persisted before returning ``True``."""
    if not _KEY.fullmatch(key) or not C._int(cap) or cap < 0:
        raise BudgetError("bad_key")
    with _locked(data) as d:
        doc = _load(d)
        entries = {k: v for k, v in doc["entries"].items() if C._aware(v["expires"]) > now or k == key}
        entry = entries.get(key) or {"used": 0, "expires": C._iso(expires)}
        if entry["used"] >= cap:
            return False
        if key not in entries and len(entries) >= MAX_ENTRIES:
            raise BudgetError("reads_full")
        entry["used"] += 1
        entries[key] = entry
        C.write_private_json(d, READS, {"schema": SCHEMA, "entries": entries})
    return True


class BoundedFetch:
    """``fetch(url, *, gate)`` that spends one persisted read before every real request and refuses
    (``read_budget_exhausted``, not retryable) once the mission's cap is used, across invocations and retries."""

    def __init__(self, inner, data, key: str, *, cap: int, expires: datetime, clock):
        self.inner, self.data, self.key, self.cap, self.expires, self.clock = inner, data, key, cap, expires, clock
        self.attempts = 0

    def __call__(self, url, *, gate):
        if not callable(gate) or gate() is not True:
            raise FetchRefused("gate_closed")
        try:
            allowed = take(self.data, self.key, cap=self.cap, expires=self.expires, now=self.clock())
        except BudgetError:
            raise FetchRefused("read_budget_unavailable") from None
        if not allowed:
            raise FetchRefused("read_budget_exhausted")
        self.attempts += 1
        return self.inner(url, gate=gate)
