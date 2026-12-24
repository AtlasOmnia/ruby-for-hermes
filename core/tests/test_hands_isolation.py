"""Static and dynamic checks for the hard Ruby/Hands isolation boundary."""
from __future__ import annotations

import ast
import importlib
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest


REPO = Path(__file__).resolve().parents[1]
HANDS = REPO / "ruby" / "hands"
SCRIPT = REPO / "scripts" / "ruby_hands.py"


def test_all_hands_modules_and_entrypoint_exist_and_import_only_safe_modules():
    expected = {
        "__init__.py", "protocol.py", "queue.py", "log.py", "todoist.py", "executor.py", "authority.py", "mission_guard.py",
        "winacl.py", "reminders.py",
    }
    files = sorted(path for path in HANDS.glob("*.py"))
    assert {path.name for path in files} == expected
    assert SCRIPT.is_file()
    for path in files + [SCRIPT]:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    continue
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                if module == "ruby.hands" or module.startswith("ruby.hands."):
                    continue
                if module.startswith("ruby.") or module == "ruby":
                    raise AssertionError(f"forbidden Ruby import {module!r} in {path.name}")
                root = module.split(".", 1)[0]
                assert root in sys.stdlib_module_names, f"non-stdlib import {module!r} in {path.name}"


def test_hands_sources_do_not_embed_ruby_data_paths_or_database_names():
    forbidden = ("ruby.db", "profiles/ruby/", "workspace/ruby")
    for path in sorted(HANDS.glob("*.py")) + [SCRIPT]:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                lowered = node.value.lower()
                assert not any(value in lowered for value in forbidden), (path.name, node.value)


def test_data_dir_uses_only_the_hands_profile_workspace(tmp_path, monkeypatch):
    executor = importlib.import_module("ruby.hands.executor")
    home = tmp_path / "profiles" / "ruby-hands"
    monkeypatch.delenv("HANDS_DATA", raising=False)
    monkeypatch.setenv("HERMES_HOME", str(home))
    assert executor.data_dir() == home / "workspace"


def test_build_request_cannot_add_source_text_fields():
    protocol = importlib.import_module("ruby.hands.protocol")
    now = datetime(2026, 1, 2, tzinfo=timezone.utc)
    doc = protocol.build_request(
        "todoist.reschedule",
        [{"id": "task-001", "seen": "0123456789abcdef", "due_date": "2026-02-03"}],
        request_id="request_0001", why_ref="todoist:task-001", origin_lane="personal",
        level="act", now=now, evidence_sources=["todoist"],
    )
    assert set(doc) == protocol.REQUEST_KEYS
    assert not ({"text", "title", "content", "description"} & set(doc))


def test_hands_config_env_and_database_files_reject_symlinks(tmp_path, monkeypatch):
    executor = importlib.import_module("ruby.hands.executor")
    log = importlib.import_module("ruby.hands.log")
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)
    data = tmp_path / "hands-workspace"
    data.mkdir()

    outside_env = tmp_path / "outside.env"
    outside_env.write_text("TODOIST_API_TOKEN=synthetic-token", encoding="utf-8")
    (tmp_path / ".env").symlink_to(outside_env)
    assert executor.read_token(data) is None

    outside_config = tmp_path / "outside.json"
    outside_config.write_text("{}", encoding="utf-8")
    (data / "hands.json").symlink_to(outside_config)
    with pytest.raises(executor.ConfigError):
        executor.load_config(data)

    outside_db = tmp_path / "outside.db"
    conn = sqlite3.connect(outside_db)
    conn.close()
    (data / "hands.db").symlink_to(outside_db)
    with pytest.raises(RuntimeError):
        log.open_log(data)
