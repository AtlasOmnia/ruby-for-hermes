"""Shared invented fixtures for S17 (v0.18.0): executor authority (grants, HOLD/STOP), phone control, consent,
global send budget and taint. Every id, token and chat below is synthetic; nothing reaches a real profile or network.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

CHAT = "424242"          # same invented home chat as send_helpers.CHAT
USER = "424242"          # the (invented) authorized user id: a private chat id equals the user id
STRANGER = "31337"
NOW = datetime(2026, 1, 2, 15, 0, tzinfo=timezone.utc)
TOKEN = "synthetic-test-token-not-a-credential"


def source(message_id="901", chat_id=CHAT, user_id=USER) -> dict:
    return {"chat_id": str(chat_id), "message_id": str(message_id), "user_id": str(user_id)}


def hands_env(tmp_path: Path, base_url: str, *, grant_source=True, extra=None) -> tuple[Path, Path]:
    """A hands data dir ``<tmp>/profiles/ruby-hands/workspace`` with its queue, and Ruby's sibling workspace (the
    control dir that carries HOLD / STOP)."""
    from ruby.hands import executor, queue
    data = tmp_path / "profiles" / "ruby-hands" / "workspace"
    control = tmp_path / "profiles" / "ruby" / "workspace"
    data.mkdir(parents=True, exist_ok=True)
    control.mkdir(parents=True, exist_ok=True)
    cfg = {"todoist_base_url": base_url}
    if grant_source:
        cfg["grant_source"] = {"chat_id": CHAT, "user_ids": [USER]}
    cfg.update(extra or {})
    (data / "hands.json").write_text(json.dumps(cfg), encoding="utf-8")
    queue.ensure(executor.queue_root(data))
    return data, control


def load_cfg(data: Path, token=TOKEN) -> dict:
    from ruby.hands import executor
    cfg = executor.load_config(data)
    cfg["token"] = token
    return cfg


def reschedule_doc(task: dict, *, request_id="request_0001", now=NOW, level="ask", sources=("todoist",),
                   due="2026-02-03"):
    from ruby.hands import protocol as p
    return p.build_request("todoist.reschedule", [{"id": task["id"], "seen": p.fingerprint(task), "due_date": due}],
                           request_id=request_id, why_ref="proposal:1", origin_lane="personal", level=level,
                           now=now, evidence_sources=list(sources))


def grant_for(data: Path, doc: dict, *, now=NOW, src=None, **over) -> dict:
    """Issue (write) a grant exactly as Ruby's agent-free issuer does."""
    from ruby.hands import authority, executor
    grant = authority.build_grant(request_id=doc["request_id"], action_type=doc["action_type"], params=doc["params"],
                                  source=src or source(), now=now)
    if not over:
        authority.write_grant(executor.queue_root(data), grant)
        return grant
    # a tampered grant: the issuer refuses to write a malformed one, so plant the file directly (0600)
    grant.update(over)
    import os
    path = executor.queue_root(data) / "grants" / f"{grant['grant_id']}.json"
    path.write_text(json.dumps(grant), encoding="utf-8")
    os.chmod(path, 0o600)
    return grant


def process(data: Path, doc: dict, *, now=NOW, factory=None, token=TOKEN):
    from ruby.hands import executor, log, todoist
    conn = log.open_log(data)
    cfg = load_cfg(data, token)
    factory = factory or (lambda c: todoist.Adapter(c["todoist_base_url"], c.get("token")))
    try:
        return executor.process(conn, doc, now=now, adapter_factory=factory, config=cfg)
    finally:
        conn.close()


def posts(fake) -> list:
    return [r for r in fake.requests if r[0] == "POST"]


def write_cli_hold(control: Path, text="2026-01-02T10:00:00-05:00") -> Path:
    path = control / "HOLD"
    path.write_text(text)
    return path
