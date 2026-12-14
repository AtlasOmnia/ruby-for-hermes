"""Invented Hermes-like session stores (real column *structure*, invented content) for scanner tests."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

SESSIONS_DDL = """
CREATE TABLE sessions (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, user_id TEXT, model TEXT, model_config TEXT,
    parent_session_id TEXT, started_at REAL NOT NULL, ended_at REAL, title TEXT, chat_type TEXT,
    profile_name TEXT, created_source TEXT, hidden INTEGER NOT NULL DEFAULT 0
)"""
MESSAGES_DDL = """
CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL REFERENCES sessions(id), role TEXT NOT NULL,
    content TEXT, tool_name TEXT, timestamp REAL NOT NULL, active INTEGER NOT NULL DEFAULT 1,
    compacted INTEGER NOT NULL DEFAULT 0, display_kind TEXT, _compressed_summary INTEGER NOT NULL DEFAULT 0
)"""


class StateDB:
    def __init__(self, path: Path, profile: str):
        self.path = path
        self.profile = profile
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), isolation_level=None)
        self.conn.execute(SESSIONS_DDL)
        self.conn.execute(MESSAGES_DDL)
        self._n = 0

    def session(self, *, source: str = "tui", started: datetime, title: str | None = None, chat_type: str = "dm",
                created_source: str | None = None, model_config: dict | None = None,
                profile_name: str | None = "__same__") -> str:
        self._n += 1
        sid = f"s{self._n:03d}"
        pname = self.profile if profile_name == "__same__" else profile_name
        self.conn.execute("INSERT INTO sessions(id, source, model_config, started_at, title, chat_type, profile_name, "
                          "created_source) VALUES (?,?,?,?,?,?,?,?)",
                          (sid, source, json.dumps(model_config) if model_config is not None else None,
                           started.timestamp(), title, chat_type, pname, created_source))
        return sid

    def msg(self, sid: str, role: str, text: str | None, at: datetime, **cols) -> int:
        fields = {"session_id": sid, "role": role, "content": text, "timestamp": at.timestamp(), **cols}
        cur = self.conn.execute(f"INSERT INTO messages({','.join(fields)}) VALUES ({','.join('?' * len(fields))})",
                                list(fields.values()))
        return cur.lastrowid

    def close(self):
        self.conn.close()


def make_root(tmp_path: Path) -> Path:
    """A fake Hermes root with the four scanned profiles (no content yet)."""
    root = tmp_path / "hermes"
    (root / "profiles").mkdir(parents=True)
    return root


def db_for(root: Path, profile: str) -> StateDB:
    path = root / "state.db" if profile == "default" else root / "profiles" / profile / "state.db"
    return StateDB(path, profile)
