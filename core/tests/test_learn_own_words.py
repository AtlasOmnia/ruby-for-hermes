"""Issue #32, second reader: learning's session reader (``learn.default_sessions``) reads a message as the person's
words only when the conversation scan would.

The ``asked_elsewhere`` miss compares user messages from the scan's session stores with Ruby's records. It used its
own SQL, so quoted replies, automatic notices, repeated copies, other people's group messages, Ruby's own ask
sessions, cron prompts, hidden rows and sessions of other sources were all read as the person's own asks. Every test
drives the real ``default_sessions`` path through a real ``scan.json``. All content is invented.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from observer_probe import NOT_OBSERVED, OBSERVED
from session_fixtures import db_for, make_root
from ruby import learn, scanner

SINCE = et(2026, 11, 22, 4, 0)
UNTIL = et(2026, 11, 23, 4, 0)
T = et(2026, 11, 22, 15, 0)
H = timedelta(hours=1)


@pytest.fixture
def root(tmp_path):
    return make_root(tmp_path)


def setup(data_dir, root, **over):
    (data_dir / scanner.FILE_NAME).write_text(json.dumps({"schema": scanner.SCHEMA, "hermes_root": str(root),
                                                           **over}))


def asks(data_dir, since=SINCE, until=UNTIL):
    return learn.default_sessions(data_dir)(since, until)


def texts(data_dir, **kw):
    return [m["text"] for m in asks(data_dir, **kw)]


# ---------- (1) quotes ----------

QUOTE = "I will book the plumber for Tuesday. " * 60   # ~2,200 characters: past the old 2,000-character cut


@pytest.mark.parametrize("pointer", [f'[Replying to: "{QUOTE}"]', f'[Replying to your previous message: "{QUOTE}"]',
                                     "[Reply context] The user is replying to your earlier reply. Quoted excerpt:\n"
                                     f"> {QUOTE}\n[End reply context]"], ids=["plain", "own", "desktop"])
def test_reply_quote_is_not_read_as_the_persons_words(data_dir, root, pointer):
    db = db_for(root, "default")
    s = db.session(source="telegram", started=T)
    db.msg(s, "user", f"{pointer}\n\nNo, ask Sam to call them instead.", T)
    db.close()
    setup(data_dir, root)
    assert texts(data_dir) == ["No, ask Sam to call them instead."]


def test_message_that_is_only_a_quote_is_left_out(data_dir, root):
    db = db_for(root, "default")
    s = db.session(source="telegram", started=T)
    db.msg(s, "user", '[Replying to: "renew the passport invented"]', T)
    db.msg(s, "user", "pick up the dry cleaning", T + H)
    db.close()
    setup(data_dir, root)
    assert texts(data_dir) == ["pick up the dry cleaning"]


# ---------- (2) automatic notices ----------

@pytest.mark.parametrize("notice", [
    "[IMPORTANT: Background process proc_7 completed normally (exit code 0).] renew passport output",
    "[System note: the invented passport renewal reminder was rescheduled]",
    "A background subagent you dispatched earlier has finished. Passport renewal summary.",
    "Cronjob Response: passport renewal digest"], ids=["process", "system", "subagent", "cron"])
def test_automatic_notice_is_left_out(data_dir, root, notice):
    db = db_for(root, "default")
    s = db.session(source="tui", started=T)
    db.msg(s, "user", notice, T)
    db.msg(s, "user", "[IMPORTANT: call the bank about the passport fee]", T + H)   # typed by the person: kept
    db.close()
    setup(data_dir, root)
    assert texts(data_dir) == ["[IMPORTANT: call the bank about the passport fee]"]


# ---------- (3) repeated copies ----------

def test_repeated_copy_after_compression_is_read_once(data_dir, root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=T)
    first = db.msg(s, "user", "renew the passport this week", T, active=0, compacted=1)
    db.msg(s, "assistant", "Noted.", T + timedelta(seconds=5), active=0, compacted=1)
    db.msg(s, "user", " renew the passport this week\n", T)   # the copy compression left behind: new id
    db.close()
    setup(data_dir, root)
    got = asks(data_dir)
    assert [(m["id"], m["text"]) for m in got] == [(first, "renew the passport this week")]


# ---------- (4) group chats, Discord and speaker labels ----------

def test_telegram_and_discord_groups_are_left_out_by_default(data_dir, root):
    db = db_for(root, "default")
    for source in ("telegram", "discord"):
        g = db.session(source=source, started=T, chat_type="group")
        db.msg(g, "user", f"{source} group: renew the passport", T)
        d = db.session(source=source, started=T, chat_type="dm")
        db.msg(d, "user", f"{source} dm: renew the passport", T)
    db.close()
    setup(data_dir, root, sources=scanner.DEFAULT_SOURCES + ["discord"])
    assert texts(data_dir) == ["telegram dm: renew the passport", "discord dm: renew the passport"]


def test_group_message_with_a_speaker_label_is_left_out(data_dir, root):
    db = db_for(root, "default")
    g = db.session(source="discord", started=T, chat_type="group")
    db.msg(g, "user", "[Alex] I will renew the passport", T)
    db.msg(g, "user", "[Recent channel messages]\nAlex: passport renewal", T + H)
    db.msg(g, "user", "renew the passport myself", T + 2 * H)
    db.close()
    setup(data_dir, root, sources=scanner.DEFAULT_SOURCES + ["discord"], discord_dm_only=False)
    assert texts(data_dir) == ["renew the passport myself"]


# ---------- the scan's other rules ----------

def test_sources_and_created_sources_follow_the_scan(data_dir, root):
    db = db_for(root, "default")
    for source in ("slack", "cron", "tui"):
        s = db.session(source=source, started=T)
        db.msg(s, "user", f"{source}: renew the passport", T)
    for created in ("cron", "subagent", "kanban"):
        s = db.session(source="tui", started=T, created_source=created)
        db.msg(s, "user", f"{created} prompt: renew the passport", T)
    db.close()
    setup(data_dir, root)
    assert texts(data_dir) == ["tui: renew the passport"]


def test_hidden_rows_follow_the_scan(data_dir, root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=T)
    db.msg(s, "user", "display kind: renew the passport", T, display_kind="system_note")
    db.msg(s, "user", "inactive: renew the passport", T, active=0, compacted=0)
    db.msg(s, "user", "summary: renew the passport", T, _compressed_summary=1)
    db.msg(s, "user", "steer: renew the passport", T, display_kind="steer")
    db.msg(s, "user", "compacted: renew the passport", T, active=0, compacted=1)
    db.close()
    setup(data_dir, root)
    assert texts(data_dir) == ["steer: renew the passport", "compacted: renew the passport"]


def test_ruby_own_sessions_and_asks_are_left_out(data_dir, root):
    db = db_for(root, "default")
    for kw in ({"title": "[ruby-ask] passport"}, {"model_config": {"ruby_origin": "ask"}}):
        s = db.session(source="tui", started=T, **kw)
        db.msg(s, "user", "ruby session: renew the passport", T)
    db.conn.execute("INSERT INTO sessions(id, source, started_at, chat_type, profile_name) "
                    "VALUES ('spec-ro-ruby-1', 'tui', ?, 'dm', 'default')", (T.timestamp(),))
    db.msg("spec-ro-ruby-1", "user", "ruby ask session: renew the passport", T)
    s = db.session(source="tui", started=T)
    db.msg(s, "user", "[ruby-ask] is the passport renewed?", T)
    db.msg(s, "user", "renew the passport", T + H)
    db.close()
    setup(data_dir, root)
    assert texts(data_dir) == ["renew the passport"]


def test_other_profile_ruby_and_delegated_sessions_are_left_out(data_dir, root):
    db = db_for(root, "default")
    for kw in ({"profile_name": "business"}, {"profile_name": "ruby"},
               {"model_config": {"_delegate_from": "parent-session"}}):
        s = db.session(source="tui", started=T, **kw)
        db.msg(s, "user", "not mine: renew the passport", T)
    s = db.session(source="tui", started=T, profile_name=None)
    db.msg(s, "user", "mine: renew the passport", T)
    db.close()
    setup(data_dir, root)
    assert texts(data_dir) == ["mine: renew the passport"]


# ---------- kept as it was ----------

def test_time_window_fields_and_text_cut_are_kept(data_dir, root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=SINCE - H)
    db.msg(s, "user", "before the window", SINCE - timedelta(seconds=1))
    at_since = db.msg(s, "user", "at the start", SINCE)
    db.msg(s, "assistant", "an answer is never an ask", T)
    long_id = db.msg(s, "user", "x" * 2500, T + timedelta(seconds=0.25))
    db.msg(s, "user", "at the end", UNTIL)
    db.msg(s, "user", "after the window", UNTIL + H)
    db.close()
    setup(data_dir, root)
    got = asks(data_dir)
    assert [(m["profile"], m["id"], m["at"]) for m in got] == [
        ("default", at_since, SINCE.timestamp()), ("default", long_id, (T + timedelta(seconds=0.25)).timestamp())]
    assert got[0]["text"] == "at the start" and got[1]["text"] == "x" * 2000


def test_at_most_500_asks_per_store_the_oldest_first(data_dir, root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=T)
    ids = []
    for i in range(620):
        at = T + timedelta(seconds=i)
        ids.append(db.msg(s, "user", f"ask number {i}", at))
        db.msg(s, "assistant", f"answer number {i}", at)
    db.close()
    setup(data_dir, root)
    got = asks(data_dir)
    assert [m["id"] for m in got] == ids[:500]


def test_restricted_session_is_still_left_out(data_dir, root):
    db = db_for(root, "default")
    db.conn.execute("ALTER TABLE messages ADD COLUMN display_metadata TEXT")
    blocked, clean = db.session(started=T), db.session(started=T)
    db.msg(blocked, "tool", "restricted source", SINCE - 3 * H, active=0, display_metadata='{"data_use":["x"]}')
    db.msg(blocked, "user", "restricted request", T)
    db.msg(clean, "user", "visible", T)
    db.close()
    setup(data_dir, root)
    assert texts(data_dir) == ["visible"]


def test_never_raises(data_dir, root, monkeypatch):
    setup(data_dir, root)
    assert asks(data_dir) == []                              # no store yet
    bad = root / "state.db"
    bad.write_bytes(b"not a database at all " * 10)
    assert asks(data_dir) == []
    bad.unlink()
    db = db_for(root, "default")
    db.close()
    (data_dir / scanner.FILE_NAME).write_text("{broken")
    assert asks(data_dir) == []
    setup(data_dir, root)

    def boom(*a, **kw):
        raise RuntimeError("invented failure")
    monkeypatch.setattr(scanner, "_select", boom)
    assert asks(data_dir) == []


def test_extra_store_follows_its_own_sources(data_dir, root):
    (root / "profiles" / "family").mkdir()
    db = db_for(root, "family")
    for source in ("telegram", "tui", "bot_room"):
        s = db.session(source=source, started=T)
        db.msg(s, "user", f"{source}: renew the passport", T)
    c = db.session(source="cron", started=T, created_source="cron")
    db.msg(c, "user", "cron prompt: renew the passport", T)
    db.close()
    setup(data_dir, root, extra_stores=[{"profile": "family", "lane": "personal", "sources": ["bot_room", "cron"]}])
    assert [(m["profile"], m["text"]) for m in asks(data_dir)] == [("family", "bot_room: renew the passport")]


@pytest.mark.skipif(not OBSERVED, reason=NOT_OBSERVED)
def test_live_wal_store_through_the_observer(data_dir, root):
    db = db_for(root, "default")
    db.conn.execute("PRAGMA journal_mode = WAL")
    db.conn.execute("PRAGMA wal_autocheckpoint = 0")
    s = db.session(source="telegram", started=T)
    db.msg(s, "user", "I will mow the lawn", T, active=0, compacted=1)
    db.msg(s, "user", "I will mow the lawn", T)
    db.msg(s, "user", '[Replying to: "I will paint the shed"]\n\nNot this week.', T)
    db.msg(s, "user", "[IMPORTANT: Background process proc_7 completed normally (exit code 0).]", T)
    setup(data_dir, root)
    try:
        assert scanner.is_wal_store(db.path)
        got = texts(data_dir)
    finally:
        db.close()
    assert got == ["I will mow the lawn", "Not this week."]
