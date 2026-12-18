"""Synthetic snapshot and offline model double."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import proactive_support as W
from ruby import store
from ruby.missions import proactive as P


def make_world(root: Path, *, now: datetime, records: list, lanes=("personal",)) -> Path:
    data = W.make_workspace(root)
    W.setup_missions(data, now=now, lanes=lanes)
    put_snapshot(data, now=now, records=records)
    return data


def put_snapshot(data: Path, *, now: datetime, records: list, tick: str | None = None) -> None:
    conn = store.open_store(data)
    try:
        store.save_snapshot(conn, tick or f"t-{now.isoformat()}", now, None, records, [])
        conn.commit()
    finally:
        conn.close()


def consent(data: Path, *, now: datetime, **kw) -> dict:
    """Record the consent exactly as the CLI does after its challenge (same payload, disclosure digest)."""
    p = P.payload(model=W.MODEL, **kw)
    return P.enable(data, p, digest=P.disclosure(p)[1], now=now)


class ScriptedModel:
    """``script``: {"choice": [dict,...], "brief": [...]} popped in order; or a callable
    ``(kind, user) -> dict``."""

    def __init__(self, script):
        self.script = script
        self.requests: list = []

    def ask(self, messages):
        system, user = messages[0]["content"], json.loads(messages[1]["content"])
        kind = "choice" if system == P.CHOICE else "brief"
        self.requests.append((kind, user))
        if callable(self.script):
            return self.script(kind, user)
        return self.script[kind].pop(0)
