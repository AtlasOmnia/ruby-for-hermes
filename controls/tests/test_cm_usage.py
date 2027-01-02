"""Bot Chat context usage (``_cm_usage``) against stores written by the REAL Hermes persistence layer.

Every store lives in a synthetic temporary ``profiles/ruby``. Nothing here opens a real profile or the network.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the reader answers unknown on Windows")
DASHBOARD = Path(__file__).resolve().parents[1] / "dashboard"
SECRET = "PRIVATE-MARKER"
MODEL = "synthetic-model"
UNKNOWN = {"used": None, "limit": None, "as_of": None, "compressions": None, "history": [], "basis": "unknown"}


def _load():
    part = DASHBOARD / "cm_usage.py"
    part = part if part.exists() else DASHBOARD / "plugin_api.py"
    spec = importlib.util.spec_from_file_location("cm_usage_under_test", part)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cm = _load()


def files(home):
    """Bytes, identity and time of every file, read in another process: closing a descriptor here would drop the locks
    the open store holds."""
    code = ("import hashlib, json, pathlib, sys\n"
            "print(json.dumps({p.name: [hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_ino,"
            " p.stat().st_mtime_ns] for p in pathlib.Path(sys.argv[1]).iterdir() if p.is_file()}))")
    got = subprocess.run([sys.executable, "-I", "-c", code, str(home)], capture_output=True, check=True)
    return json.loads(got.stdout)


class Chat:
    """One Bot Chat, created, bound and metered through Hermes' own repositories."""

    def __init__(self, home, title="Bot Chat"):
        from persistence.authority.bindings import NewSessionBinding, local_session_id
        from persistence_assembly import open_persistence, profile_scope
        self.home = home
        self.store = open_persistence(profile_scope(home=home), eager=True)
        self.epoch = self.store.runtime.begin_epoch(instance_id="synthetic")
        self.owner = self.tip = local_session_id("ruby", SECRET, "req-1")
        self.route = f"agent:ruby:local:dm:{self.owner}"
        self.store.bindings.reserve(epoch=self.epoch, owner=None, binding=NewSessionBinding(
            profile_id="ruby", principal_id=SECRET, request_id="req-1", session_id=self.owner, route=self.route,
            entry=self.entry(self.owner), created_source="desktop",
            policy={"source": "gui", "model": MODEL, "cwd": "/synthetic", "request_json": json.dumps({"q": SECRET})}))
        self.say(SECRET)
        if title:
            self.store.sessions.set_title(self.owner, title)

        # 1.1.2 has rotation history but no durable compression total. Require the
        # reader and writer together; never synthesize a total from rotations.
        self.counts = hasattr(self.store.lineage, "compression_count")
        assert self.counts == hasattr(self.store.lineage, "set_compression_count")

    def expected_count(self, value):
        return value if self.counts else None

    def entry(self, sid):
        at = "2026-01-01T00:00:00+00:00"
        return {"session_key": self.route, "session_id": sid, "created_at": at, "updated_at": at,
                "origin": {"chat_id": self.owner, "chat_type": "dm", "user_id": SECRET, "platform": "local"}}

    def say(self, text):
        from persistence.conversation.messages import NewMessage
        self.store.messages.append(self.tip, NewMessage(role="user", content=text))

    def reply(self, prompt, window=65536, task="", **extra):
        """What Hermes persists for one provider reply: the usage anchor, the route and the running totals."""
        from agent.compaction.context_accounting import _serialize, capture_usage_anchor
        from persistence.conversation.usage import BillingRoute, TokenCounts, UsageDelta
        anchor = _serialize(capture_usage_anchor(prompt, 700, [{"role": "user", "content": SECRET}]))
        route = {"model": MODEL, "provider": "custom", "base_url": "http://" + SECRET, "context_length": window}
        self.store.sessions.patch_model_config(self.tip, {"_usage_anchor": anchor, "_context_route": route, **extra})
        self.store.usage.queue_usage(self.tip, UsageDelta(
            tokens=TokenCounts(input_tokens=prompt, output_tokens=700), api_call_count=1, task=task,
            route=BillingRoute(MODEL, "custom")))
        assert self.store.usage.flush_usage()

    def compact_in_place(self):
        from persistence.conversation.messages import NewMessage
        self.store.messages.compact(self.tip, [NewMessage(role="user", content=SECRET)],
                                    model_config_patch={"_usage_anchor": None, "_proactive_prune_cold_credit": None})
        if self.counts:
            self.store.lineage.set_compression_count(self.tip, self.store.lineage.compression_count(self.tip) + 1)

    def rotate(self, child):
        from persistence.conversation.lineage import CompressionChild
        from persistence.conversation.messages import NewMessage
        count = self.store.lineage.compression_count(self.tip) if self.counts else None
        self.store.lineage.publish_compression_child(
            self.tip, CompressionChild(child, "gui", model=MODEL), [NewMessage(role="user", content=SECRET)],
            require_compression_lease=False)
        self.tip = child
        if self.counts:
            self.store.lineage.set_compression_count(child, count + 1)

    def reset(self, child):
        self.store.bindings.reset_target(epoch=self.epoch, parent_session_id=self.tip, entry=self.entry(child))
        self.tip = child

    def sql(self, statement, *args):
        with sqlite3.connect(self.home / "state.db") as conn:
            conn.execute(statement, args)
        conn.close()

    def checkpoint(self):
        conn = sqlite3.connect(self.home / "state.db")
        assert conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
        conn.close()

    def close(self):
        self.store.close()


@pytest.fixture
def home(tmp_path):
    path = tmp_path / "profiles" / "ruby"
    path.mkdir(parents=True)
    return path


@pytest.fixture
def chat(home):
    made = Chat(home)
    yield made
    made.close()


def test_reports_the_last_measured_prompt_not_the_running_total(chat):
    start = int(time.time())
    for prompt in (9000, 12000, 20000):
        chat.reply(prompt)
    got = cm._cm_usage(chat.home)
    assert start <= got.pop("as_of") <= time.time()
    assert got == {"used": 20000, "limit": 65536, "compressions": chat.expected_count(0),
                   "history": [], "basis": "prompt"}
    assert chat.store.sessions.get(chat.tip).as_session_row()["input_tokens"] == 41000


def test_agrees_with_the_host_about_which_transcript_is_the_bot_chat(chat):
    from bots.live_delivery import bot_chat_target
    chat.reply(9000)
    chat.rotate("segment-2")
    chat.reset("segment-3")
    chat.reply(1234)
    named = chat.store.sessions.get_by_title("Bot Chat")
    assert bot_chat_target(chat.store, named.session_id).tip == "segment-3"
    got = cm._cm_usage(chat.home)
    # A fresh chat after /new: the earlier part's compression is not this transcript's.
    assert (got["used"], got["compressions"], got["history"]) == (1234, chat.expected_count(0), [])


def test_compression_clears_usage_until_the_next_reply_and_invents_no_event(chat):
    chat.reply(50000)
    chat.compact_in_place()
    got = cm._cm_usage(chat.home)
    assert got == {**UNKNOWN, "limit": 65536, "compressions": chat.expected_count(1)}
    chat.reply(8000)
    got = cm._cm_usage(chat.home)
    assert (got["used"], got["compressions"], got["history"]) == (8000, chat.expected_count(1), [])


def test_rotated_compressions_are_dated_by_the_stored_end_of_each_part(chat):
    for n in (2, 3):
        chat.rotate(f"segment-{n}")
    chat.reply(7000)
    chat.sql("UPDATE sessions SET ended_at = 1700000000.9 WHERE id = ?", chat.owner)
    chat.sql("UPDATE sessions SET ended_at = 1700009000.1 WHERE id = 'segment-2'")
    got = cm._cm_usage(chat.home)
    assert got["history"] == [{"at": 1700000000, "count": 1}, {"at": 1700009000, "count": 1}]
    assert got["compressions"] == chat.expected_count(2) and got["used"] == 7000


def test_history_keeps_only_the_newest_events(chat, monkeypatch):
    monkeypatch.setattr(cm, "_CM_USAGE_HISTORY_MAX", 1)
    chat.rotate("segment-2")
    chat.rotate("segment-3")
    chat.sql("UPDATE sessions SET ended_at = 1700000000 WHERE id = ?", chat.owner)
    chat.sql("UPDATE sessions SET ended_at = 1700009000 WHERE id = 'segment-2'")
    got = cm._cm_usage(chat.home)
    assert got["history"] == [{"at": 1700009000, "count": 1}] and got["compressions"] == chat.expected_count(2)


def test_a_count_its_own_records_contradict_is_unknown(chat):
    chat.rotate("segment-2")
    if chat.counts:
        chat.sql("UPDATE sessions SET compression_count = 0")
    got = cm._cm_usage(chat.home)
    assert got["compressions"] is None and len(got["history"]) == 1


def test_zero_is_unknown_when_hermes_ran_a_compression_call(chat):
    chat.reply(9000)
    chat.store.usage.record_auxiliary_usage(chat.tip, "compression", model=MODEL)
    assert cm._cm_usage(chat.home)["compressions"] is None


def test_hermes_adjusted_figure_is_an_estimate(chat):
    chat.reply(30000, _proactive_prune_cold_credit=4000)
    got = cm._cm_usage(chat.home)
    assert (got["used"], got["basis"]) == (30000, "estimate")


def test_undated_or_inherited_figure_is_unknown(chat):
    chat.reply(30000)
    chat.sql("DELETE FROM session_model_usage")
    got = cm._cm_usage(chat.home)
    assert (got["used"], got["as_of"], got["basis"]) == (None, None, "unknown")


@pytest.mark.parametrize("change, limit", [
    ("UPDATE sessions SET model = 'another-model'", None),
    ("UPDATE sessions SET model_config = json_remove(model_config, '$._context_route.context_length')", None),
    ("UPDATE sessions SET model_config = json_set(model_config, '$._context_route.context_length', 100)", None),
    ("UPDATE sessions SET model_config = json_set(model_config, '$._context_route.context_length', '65536')", None),
    ("UPDATE sessions SET source = 'desktop'", 65536),
])
def test_limit_only_for_the_model_and_window_hermes_confirmed(chat, change, limit):
    chat.reply(30000)
    chat.sql(change)
    got = cm._cm_usage(chat.home)
    assert (got["used"], got["limit"]) == (30000, limit)


@pytest.mark.parametrize("change", [
    "UPDATE sessions SET title = 'Bot Chat #2'",
    "UPDATE sessions SET title = 'bot chat'",
    "UPDATE sessions SET archived = 1",
    "UPDATE sessions SET chat_type = 'group'",
    "UPDATE sessions SET chat_id = NULL",
    "UPDATE sessions SET user_id = 'someone-else'",
    "UPDATE sessions SET session_key = 'agent:ruby:telegram:dm:1'",
    "UPDATE sessions SET profile_name = 'assistant'",
    "UPDATE sessions SET end_reason = 'compression'",
    "DELETE FROM state_meta WHERE key GLOB 'gateway.local_policy.v1:*'",
    "UPDATE state_meta SET value = 'not json' WHERE key GLOB 'gateway.local_policy.v1:*'",
    "UPDATE state_meta SET value = json_set(value, '$.route', 'agent:ruby:telegram:group:1') "
    "WHERE key GLOB 'gateway.local_policy.v1:*'",
    "UPDATE state_meta SET value = json_set(value, '$.entry.session_id', 'elsewhere') "
    "WHERE key GLOB 'gateway.local_policy.v1:*'",
    "UPDATE state_meta SET value = json_set(value, '$.lineage', json('[\"other\"]')) "
    "WHERE key GLOB 'gateway.local_policy.v1:*'",
])
def test_any_doubt_about_the_chat_reports_nothing(chat, change):
    chat.reply(30000)
    assert cm._cm_usage(chat.home)["used"] == 30000
    chat.sql(change)
    assert cm._cm_usage(chat.home) == UNKNOWN


def test_another_route_shared_by_receipt_and_row_is_refused(chat):
    chat.reply(30000)
    chat.sql("UPDATE sessions SET session_key = 'agent:other:local:dm:1'")
    chat.sql("UPDATE state_meta SET value = json_set(value, '$.route', 'agent:other:local:dm:1') "
             "WHERE key GLOB 'gateway.local_policy.v1:*'")
    assert cm._cm_usage(chat.home) == UNKNOWN


def test_archived_bot_chat_with_an_open_later_part_is_refused(chat):
    chat.reset("segment-2")
    chat.reply(30000)
    assert cm._cm_usage(chat.home)["used"] == 30000
    chat.sql("UPDATE sessions SET archived = 1 WHERE id = ?", chat.owner)
    assert cm._cm_usage(chat.home) == UNKNOWN


def test_other_sessions_are_never_reported(home):
    made = Chat(home, title="Something else")
    made.reply(30000)
    assert cm._cm_usage(home) == UNKNOWN
    made.close()


@pytest.mark.parametrize("value", [0, -5, 1.5, "20000", True, None, 10 ** 12, [1], {"a": 1}])
def test_malformed_figures_are_unknown(chat, value):
    chat.reply(30000)
    chat.sql("UPDATE sessions SET model_config = json_set(model_config, '$._usage_anchor.prompt_tokens', json(?))",
             json.dumps(value))
    got = cm._cm_usage(chat.home)
    assert got["basis"] == "unknown" or (value is True and got["used"] == 1)   # SQLite reads JSON true as 1
    json.dumps(got, allow_nan=False)


@pytest.mark.parametrize("seen", [time.time() + 10 ** 6, -1, "soon", float("inf")])
def test_impossible_times_are_unknown(chat, seen):
    chat.reply(30000)
    chat.sql("UPDATE session_model_usage SET last_seen = ?", seen)
    got = cm._cm_usage(chat.home)
    assert got["as_of"] is None and got["used"] is None


def test_damaged_model_config_is_unknown(chat):
    chat.reply(30000)
    chat.sql("UPDATE sessions SET model_config = '{broken'")
    assert cm._cm_usage(chat.home) == {**UNKNOWN, "compressions": chat.expected_count(0)}


def test_older_store_without_the_count_column(chat):
    chat.reply(30000)
    chat.close()
    with sqlite3.connect(chat.home / "state.db") as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
    conn.close()
    assert ("compression_count" in columns) == chat.counts
    if chat.counts:
        chat.sql("ALTER TABLE sessions DROP COLUMN compression_count")
    got = cm._cm_usage(chat.home)
    assert got["used"] == 30000 and got["compressions"] is None


def test_live_wal_read_sees_commits_and_changes_no_file(chat):
    assert (chat.home / "state.db-wal").exists() and (chat.home / "state.db-shm").exists()
    for prompt in (11000, 12000):
        chat.reply(prompt)
        before = files(chat.home)
        assert cm._cm_usage(chat.home)["used"] == prompt
        assert files(chat.home) == before


def test_closed_store_read_creates_no_sidecar(chat):
    chat.reply(11000)
    chat.close()
    chat.checkpoint()
    before = files(chat.home)
    assert not any(name.startswith("state.db-") for name in before)
    assert cm._cm_usage(chat.home)["used"] == 11000
    assert files(chat.home) == before


def test_store_closed_before_the_child_opens_it_gets_no_new_sidecar(chat, monkeypatch):
    chat.reply(11000)
    real, after_close = subprocess.run, []

    def close_first(*args, **kwargs):
        monkeypatch.setattr(subprocess, "run", real)
        chat.close()
        after_close.append(files(chat.home))
        return real(*args, **kwargs)
    monkeypatch.setattr(subprocess, "run", close_first)
    assert cm._cm_usage(chat.home) == UNKNOWN
    assert "state.db-wal" not in after_close[0] and files(chat.home) == after_close[0]


def test_store_closing_while_the_child_opens_it_keeps_its_wal(chat):
    chat.reply(11000)
    pause = "    sys.stderr.write('.'); sys.stderr.flush(); sys.stdin.readline()\n    c = sqlite3.connect("
    worker = cm._CM_USAGE_WORKER.replace("    c = sqlite3.connect(", pause)
    assert worker != cm._CM_USAGE_WORKER
    child = subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", worker, *cm._cm_usage_target(chat.home, True)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert child.stderr.read(1) == b"."
    chat.close()
    before = files(chat.home)
    out, _ = child.communicate(b"\n", timeout=10)
    assert child.returncode == 0 and json.loads(out)["used"] == 11000
    assert "state.db-wal" in before and files(chat.home) == before


@pytest.mark.parametrize("drop", ["state.db-shm", "state.db-wal"])
def test_half_a_wal_is_unknown_and_left_alone(chat, tmp_path, drop):
    chat.reply(10000)
    chat.checkpoint()   # the main file alone is readable, and stale
    chat.reply(11000)
    other = tmp_path / "copy" / "profiles" / "ruby"
    other.mkdir(parents=True)
    for name in ("state.db", "state.db-wal", "state.db-shm"):
        shutil.copy(chat.home / name, other / name)
    (other / drop).unlink()
    before = files(other)
    assert cm._cm_usage(other) == UNKNOWN
    assert files(other) == before


def test_rollback_journal_is_unknown(chat):
    chat.reply(11000)
    chat.checkpoint()
    (chat.home / "state.db-journal").write_bytes(b"x")
    assert cm._cm_usage(chat.home) == UNKNOWN


@pytest.mark.parametrize("make", ["symlink", "hardlink", "directory", "absent", "junk"])
def test_unsafe_or_unreadable_store_is_unknown(chat, tmp_path, make):
    chat.reply(11000)
    chat.close()
    chat.checkpoint()
    home, target = tmp_path / "other" / "profiles" / "ruby", chat.home / "state.db"   # a store that reads fine in place
    home.mkdir(parents=True)
    db = home / "state.db"
    assert cm._cm_usage(chat.home)["used"] == 11000
    {"symlink": lambda: db.symlink_to(target), "hardlink": lambda: os.link(target, db), "directory": db.mkdir,
     "absent": lambda: None, "junk": lambda: db.write_bytes(b"junk" * 1000)}[make]()
    names = sorted(p.name for p in home.iterdir())
    assert cm._cm_usage(home) == UNKNOWN
    assert sorted(p.name for p in home.iterdir()) == names


def test_only_the_ruby_profile_starts_a_reader(chat, tmp_path, monkeypatch):
    chat.reply(11000)
    chat.close()
    other = tmp_path / "profiles" / "assistant"
    shutil.copytree(chat.home, other)
    linked = tmp_path / "linked" / "profiles"
    linked.mkdir(parents=True)
    (linked / "ruby").symlink_to(chat.home)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("a reader started"))
    for path in (other, linked / "ruby", tmp_path / "profiles" / "ruby" / "nested", tmp_path / "absent" / "ruby"):
        assert cm._cm_usage(path) == UNKNOWN


def test_store_replaced_during_the_read_is_discarded(chat, monkeypatch):
    chat.reply(11000)
    chat.close()
    real = subprocess.run

    def swap(*args, **kwargs):
        got = real(*args, **kwargs)
        copy = chat.home / "copy"
        shutil.copy(chat.home / "state.db", copy)
        copy.replace(chat.home / "state.db")
        return got
    monkeypatch.setattr(subprocess, "run", swap)
    assert cm._cm_usage(chat.home) == UNKNOWN


@pytest.mark.parametrize("fail", [subprocess.TimeoutExpired("x", 1), OSError("x")])
def test_reader_failure_is_unknown(chat, monkeypatch, fail):
    def run(*_a, **_k):
        raise fail
    monkeypatch.setattr(subprocess, "run", run)
    assert cm._cm_usage(chat.home) == UNKNOWN


def test_nothing_private_leaves_the_child(chat, monkeypatch):
    chat.rotate("segment-2")
    chat.reply(11000)
    seen, real = [], subprocess.run

    def spy(argv, **kwargs):
        got = real(argv, **kwargs)
        seen.append((got.stdout, kwargs["env"]))
        return got
    monkeypatch.setattr(subprocess, "run", spy)
    assert cm._cm_usage(chat.home)["used"] == 11000
    (raw, env), = seen
    for private in (SECRET, MODEL, chat.owner, "segment-2", "synthetic"):
        assert private.encode() not in raw
    assert env == {"PATH": "/usr/bin:/bin"}


@pytest.mark.parametrize("query, allowed", [
    ("SELECT ended_at FROM sessions", True),
    ("SELECT compression_count FROM sessions", True),
    ("SELECT content FROM messages", False),
    ("SELECT count(*) FROM messages", False),
    ("SELECT system_prompt FROM sessions", False),
    ("SELECT origin_json FROM sessions", False),
    ("SELECT entry_json FROM gateway_routing", False),
    ("UPDATE sessions SET title = 'x'", False),
    ("ATTACH ':memory:' AS other", False),
    ("PRAGMA journal_mode", False),
])
def test_the_child_cannot_read_or_write_anything_else(chat, query, allowed):
    chat.reply(11000)
    before = files(chat.home)
    worker = cm._CM_USAGE_WORKER.replace("json.dumps(read())", f"json.dumps(c.execute({query!r}).fetchall())")
    assert worker != cm._CM_USAGE_WORKER
    got = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", worker, *cm._cm_usage_target(chat.home, True)],
                         capture_output=True)
    if query == "SELECT compression_count FROM sessions" and not chat.counts:
        assert got.returncode != 0  # absent column, even though the authorizer allows it
    else:
        assert (got.returncode == 0) is allowed, got.stderr
    assert files(chat.home) == before