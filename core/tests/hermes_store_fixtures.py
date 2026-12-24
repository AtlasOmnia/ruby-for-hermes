"""Invented Hermes stores in the real Hermes 1.0.6 schema (b1645bc, persistence/sqlite/_schema_ddl.py), invented content.

The four tables below are copied byte for byte from that file: ``system_prompts``, ``sessions``, ``messages`` and
``session_admissions`` (lines 187-190, 192-262, 264-295, 331-350). An admission is written the way
``gateway/session_authority.py::_admit_native`` and ``_admit_native_write`` write one: principal
``messaging:`` + the JSON list ``[profile, platform, chat_id, thread_id, user_id]``, ``request_id`` = the platform
message id, ``lineage_json`` = ``[target]``, and ``payload_json`` = ``{"text", "native_text_v1": {"source", ...}}``
(``gateway/session_envelope.py::_snapshot_native``).
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path

HERMES_DDL = """
CREATE TABLE IF NOT EXISTS system_prompts (
    hash TEXT PRIMARY KEY,
    prompt TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    runtime_revision INTEGER NOT NULL DEFAULT 0,
    runtime_generation INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    created_source TEXT,
    user_id TEXT,
    session_key TEXT,
    chat_id TEXT,
    chat_type TEXT,
    thread_id TEXT,
    display_name TEXT,
    origin_json TEXT,
    expiry_finalized INTEGER DEFAULT 0,
    model TEXT,
    model_config TEXT,
    system_prompt TEXT,
    system_prompt_hash TEXT,
    parent_session_id TEXT,
    started_at REAL NOT NULL,
    ended_at REAL,
    end_reason TEXT,
    message_count INTEGER DEFAULT 0,
    tool_call_count INTEGER DEFAULT 0,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    cache_read_tokens INTEGER DEFAULT 0,
    cache_write_tokens INTEGER DEFAULT 0,
    reasoning_tokens INTEGER DEFAULT 0,
    cwd TEXT,
    git_branch TEXT,
    git_repo_root TEXT,
    git_metadata_generation INTEGER NOT NULL DEFAULT 0,
    billing_provider TEXT,
    billing_base_url TEXT,
    billing_mode TEXT,
    estimated_cost_usd REAL,
    actual_cost_usd REAL,
    cost_status TEXT,
    cost_source TEXT,
    pricing_version TEXT,
    title TEXT,
    title_source TEXT,
    last_activity_at REAL,
    last_activity_description TEXT,
    last_activity_provenance TEXT,
    api_call_count INTEGER DEFAULT 0,
    handoff_state TEXT,
    handoff_platform TEXT,
    handoff_error TEXT,
    compression_failure_cooldown_until REAL,
    compression_failure_error TEXT,
    compression_fallback_streak INTEGER NOT NULL DEFAULT 0,
    compression_ineffective_count INTEGER NOT NULL DEFAULT 0,
    compression_recovery_deadline REAL,
    compression_overload_streak INTEGER NOT NULL DEFAULT 0,
    profile_name TEXT,
    transport_profile TEXT,
    rewind_count INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    auto_archived INTEGER NOT NULL DEFAULT 0,
    pinned INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0,
    last_read_at REAL,
    tool_names TEXT,
    transcript_revision INTEGER NOT NULL DEFAULT 0,
    prompt_cache_clock TEXT,
    project_id TEXT,
    FOREIGN KEY (parent_session_id) REFERENCES sessions(id),
    FOREIGN KEY (system_prompt_hash) REFERENCES system_prompts(hash)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    role TEXT NOT NULL,
    content TEXT,
    tool_call_id TEXT,
    tool_calls TEXT,
    tool_name TEXT,
    effect_disposition TEXT,
    timestamp REAL NOT NULL,
    token_count INTEGER,
    finish_reason TEXT,
    reasoning TEXT,
    reasoning_content TEXT,
    reasoning_details TEXT,
    codex_reasoning_items TEXT,
    codex_message_items TEXT,
    platform_message_id TEXT,
    observed INTEGER DEFAULT 0,
    _compressed_summary INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    compacted INTEGER NOT NULL DEFAULT 0,
    api_content TEXT,
    display_kind TEXT,
    display_metadata TEXT,
    display_identity BLOB,
    display_order INTEGER,
    message_uid TEXT,
    absorbed_message_uids TEXT,
    tool_call_uids TEXT,
    tool_call_uid TEXT
);
CREATE TABLE IF NOT EXISTS session_admissions (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id TEXT NOT NULL UNIQUE,
    request_id TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    target_session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE RESTRICT,
    lineage_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    payload_digest TEXT NOT NULL,
    intent TEXT NOT NULL CHECK (intent IN ('queue','steer','redirect')),
    status TEXT NOT NULL CHECK (status IN ('queued','started','unknown','terminal')),
    outcome TEXT,
    owner_epoch INTEGER,
    generation INTEGER,
    -- The transcript high-water mark the claim snapshotted: ``messages.id`` at the instant the turn
    -- became ``started``, so every row this turn writes is above it (``branch``'s active-turn boundary).
    transcript_mark INTEGER,
    UNIQUE (principal_id, target_session_id, request_id),
    CHECK (status != 'started' OR (owner_epoch IS NOT NULL AND generation IS NOT NULL))
);
"""


class HermesStore:
    """One profile's ``state.db`` with invented sessions, transcript rows and admission records."""

    def __init__(self, path: Path, profile: str = "default", admissions: bool = True):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path, self.profile = path, profile
        self.conn = sqlite3.connect(str(path), isolation_level=None)
        for ddl in HERMES_DDL.split(";\n"):
            if ddl.strip() and (admissions or "session_admissions" not in ddl):
                self.conn.execute(ddl)

    def session(self, sid: str, *, source: str, chat_type: str, started, chat_id: str | None = None,
                user_id: str | None = None, thread_id: str | None = None, created_source: str | None = None,
                model_config: dict | None = None, title: str | None = None) -> str:
        self.conn.execute(
            "INSERT INTO sessions(id, source, created_source, user_id, chat_id, chat_type, thread_id, model_config, "
            "title, started_at, profile_name) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (sid, source, created_source, user_id, chat_id, chat_type, thread_id,
             json.dumps(model_config) if model_config is not None else None, title, started.timestamp(), self.profile))
        return sid

    def msg(self, sid: str, role: str, text: str, at, pmid: str | None = None, **cols) -> int:
        fields = {"session_id": sid, "role": role, "content": text, "timestamp": at.timestamp(),
                  "platform_message_id": pmid, **cols}
        cur = self.conn.execute(f"INSERT INTO messages({','.join(fields)}) VALUES ({','.join('?' * len(fields))})",
                                list(fields.values()))
        return cur.lastrowid

    def admit(self, *, request_id: str, session_id: str, platform: str, chat_id: str, user_id: str, text: str,
              chat_type: str = "group", thread_id: str | None = None, is_bot: bool = False, user_name: str = "Invented",
              lineage: list | None = None, principal_user: str | None = None, payload=None) -> None:
        source = {"platform": platform, "chat_id": chat_id, "chat_name": None, "chat_type": chat_type,
                  "user_id": user_id, "user_name": user_name, "thread_id": thread_id, "chat_topic": None,
                  "is_bot": is_bot}
        if payload is None:
            payload = {"text": text, "native_text_v1": {
                "source": source, "route": f"agent:main:{platform}:{chat_type}:{chat_id}",
                "event": {"user_id": user_id, "user_name": user_name, "message_id": request_id,
                          "platform_update_id": None, "reply_to_message_id": None, "reply_to_text": None,
                          "reply_to_author_id": None, "reply_to_author_name": None,
                          "reply_to_is_own_message": False, "allow_gateway_control": True},
                "timestamp": "2026-11-23T08:00:00+00:00"}}
        principal = "messaging:" + json.dumps([None, platform, chat_id, thread_id, principal_user or user_id],
                                              separators=(",", ":"))
        self.conn.execute(
            "INSERT INTO session_admissions(admission_id, request_id, principal_id, target_session_id, lineage_json, "
            "payload_json, payload_digest, intent, status, outcome) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex, request_id, principal, session_id, json.dumps(lineage or [session_id]),
             payload if isinstance(payload, str) else json.dumps(payload), "invented-digest", "queue", "terminal",
             "completed"))

    def close(self):
        self.conn.close()


def hermes_store(root: Path, profile: str, admissions: bool = True) -> HermesStore:
    path = root / "state.db" if profile == "default" else root / "profiles" / profile / "state.db"
    return HermesStore(path, profile, admissions)
