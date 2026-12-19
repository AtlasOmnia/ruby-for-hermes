"""Legacy-preservation harness: replay request docs through the REAL Hands executor, offline.

:func:`legacy_replay` runs ``ruby.hands.executor.process`` (unchanged, imported read-only) over an in-memory
``adapter_factory`` whose adapter only reads and writes a private copy of the caller's synthetic tasks. Everything the
executor touches lives in one private temporary directory that is removed before returning: a Hands data dir with its
queue and ``hands.db``, and a sibling Ruby control dir whose ``collectors.json`` carries a ``production`` firewall
policy (so the executor's workspace check passes and its real validation, grant, HOLD/STOP, drift, deadline and
read-back logic decides). Grants are issued with ``authority.build_grant`` / ``write_grant`` exactly as Ruby's
issuer does. No network, no live profile, no Todoist transport: the factory never builds ``todoist.Adapter``.

The result is deterministic for the same inputs, so the same replay on the base commit and on a candidate can be
compared byte for byte (legacy isolation). The only nondeterministic response field, the random ``undo_token``, is
replaced by a fixed marker; its presence is kept. Simulation only.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Mapping, Optional, Sequence

from ruby.hands import authority, executor, log, protocol, queue, todoist

UNDO_TOKEN_MARK = "<undo-token>"
GRANT_SOURCE = {"chat_id": "424242", "user_ids": ["424242"]}      # invented ids (tests/fixtures/grants)
TOKEN = "synthetic-test-token-not-a-credential"
_FIREWALL = {"schema": "ruby-collectors/v1",
             "firewall": {"schema": "ruby-firewall/v1", "environment": "production", "strict": True, "sources": {}}}


class _MemoryAdapter:
    """``get_task`` / ``update_task`` over a dict of synthetic tasks; records every call in ``calls``."""

    def __init__(self, tasks: dict, calls: list, stamp: str):
        self._tasks, self._calls, self._stamp = tasks, calls, stamp

    def get_task(self, task_id):
        self._calls.append(["get", str(task_id)])
        if task_id not in self._tasks:
            raise todoist.AdapterError("http_404")
        return copy.deepcopy(self._tasks[task_id])

    def update_task(self, task_id, body):
        self._calls.append(["update", str(task_id), copy.deepcopy(body)])
        task = self._tasks.get(task_id)
        if task is None:
            raise todoist.AdapterError("http_404")
        if not isinstance(body, dict) or (len(body) != 1 and set(body) != {"due_string", "due_lang"}):
            raise todoist.AdapterError("http_400")
        due = task.get("due") if isinstance(task.get("due"), dict) else None
        if "priority" in body:
            task["priority"] = body["priority"]
        elif "due_date" in body:
            task["due"] = {**(due or {}), "date": body["due_date"], "datetime": None, "string": body["due_date"],
                           "is_recurring": bool(due and due.get("is_recurring"))}
        elif "due_datetime" in body:
            value = body["due_datetime"]
            task["due"] = {**(due or {}), "date": value[:10], "datetime": value, "string": value,
                           "is_recurring": False}
        elif "due_string" in body:
            text = body["due_string"]
            if text == "no date":
                task["due"] = None
            elif due and due.get("is_recurring") and " starting " in text:
                task["due"] = {**due, "date": text.rsplit(" starting ", 1)[1][:10], "string": text}
            else:
                raise todoist.AdapterError("http_400")
        else:
            raise todoist.AdapterError("http_400")
        task["updated_at"] = self._stamp
        return copy.deepcopy(task)


def _redact(response: dict) -> dict:
    out = dict(response)
    if out.get("undo_token") is not None:
        out["undo_token"] = UNDO_TOKEN_MARK
    return out


def _grant(root: Path, doc, index: int, now: datetime) -> None:
    """Write the user's exact single-use grant for ``doc`` when the real issuer would accept it; else none."""
    if not isinstance(doc, dict):
        return
    try:
        grant = authority.build_grant(request_id=doc.get("request_id"), action_type=doc.get("action_type"),
                                      params=doc.get("params"),
                                      source={"chat_id": GRANT_SOURCE["chat_id"], "message_id": str(901 + index),
                                              "user_id": GRANT_SOURCE["user_ids"][0]},
                                      now=now)
        authority.write_grant(root, grant)
    except (ValueError, TypeError, authority.GrantError):
        return


def legacy_replay(requests: Sequence[dict], *, now: datetime, tasks: Mapping[str, dict],
                  calls: Optional[list] = None) -> list[dict]:
    """Replay ``requests`` in order through the real ``executor.process`` and return its response docs.

    ``tasks`` (id -> Todoist-shaped synthetic task) is deep-copied; the caller's mapping is never changed. ``calls``
    (optional) receives every adapter call ``["get", id]`` / ``["update", id, body]`` in order, then one final
    ``["tasks", <final task copy>]`` entry, so a caller can prove that a rejected request reached no adapter.
    """
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("aware datetime required")
    state = copy.deepcopy(dict(tasks))
    trace: list = []
    stamp = now.isoformat(timespec="seconds")
    base = Path(tempfile.mkdtemp(prefix="rubysim-legacy-"))
    try:
        os.chmod(base, 0o700)
        data = base / "profiles" / "ruby-hands" / "workspace"
        control = base / "profiles" / "ruby" / "workspace"
        data.mkdir(parents=True, mode=0o700)
        control.mkdir(parents=True, mode=0o700)
        (control / "collectors.json").write_text(json.dumps(_FIREWALL), encoding="utf-8")
        (data / "hands.json").write_text(json.dumps({"grant_source": GRANT_SOURCE}), encoding="utf-8")
        root = executor.queue_root(data)
        queue.ensure(root)
        config = executor.load_config(data)
        config["token"] = TOKEN
        if config["control_dir"].resolve() != control.resolve():
            raise RuntimeError("legacy replay control dir mismatch")

        def factory(_config):
            return _MemoryAdapter(state, trace, stamp)

        conn = log.open_log(data)
        try:
            out = []
            for index, doc in enumerate(requests):
                doc = copy.deepcopy(doc)
                _grant(root, doc, index, now)
                response = executor.process(conn, doc, now=now, adapter_factory=factory, config=config)
                out.append(_redact(response))
        finally:
            conn.close()
    finally:
        shutil.rmtree(base, ignore_errors=True)
    if calls is not None:
        calls.extend(trace)
        calls.append(["tasks", copy.deepcopy(state)])
    return out


def replay_bytes(requests: Sequence[dict], *, now: datetime, tasks: Mapping[str, dict]) -> bytes:
    """Canonical bytes of one replay (responses, adapter calls, final tasks) for base/candidate comparison."""
    calls: list = []
    responses = legacy_replay(requests, now=now, tasks=tasks, calls=calls)
    return json.dumps({"responses": responses, "calls": calls, "protocol": protocol.PROTOCOL},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
