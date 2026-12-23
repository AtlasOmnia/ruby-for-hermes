"""Issue #32: the scan reads only the person's own words.

Shapes come from the Hermes source: the gateway reply pointer (``gateway/inbound_reply_context.reply_pointer``,
behind the Discord ``[Triggering message id: ...]`` note), Desktop's ``[Reply context]`` note
(``agent/reply_quote``), automatic notices stored as ``user`` rows (``agent/completion_notices/rendering``,
``session_rules/turns``, ``agent/context_compressor._SYNTHETIC_USER_ROW_PREFIXES``), repeated copies left by
compression (same session, role, timestamp and text, new id) and the ``[Name]`` speaker label Hermes puts on
messages in a shared group chat (``gateway/session.label_shared_sender``). All content is invented.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import REPO, et
from observer_probe import NOT_OBSERVED, OBSERVED
from session_fixtures import db_for, make_root
from ruby import scanner

NOW = et(2026, 11, 23, 9, 0)
H = timedelta(hours=1)
T = NOW - 2 * H


def scfg(root, **over):
    doc = {"schema": "ruby-scan/v1", "hermes_root": str(root)}
    doc.update(over)
    return scanner.parse_config(doc)


def read(cfg, profile="default", watermark=None):
    st = next(s for s in cfg["stores"] if s["profile"] == profile)
    return scanner.read_store(st, watermark, NOW, cfg)


def texts(ex):
    return [m["text"] for m in ex["messages"]]


@pytest.fixture
def root(tmp_path):
    return make_root(tmp_path)


# ---------- (1) reply quotes ----------

LONG_QUOTE = "I will book the plumber for Tuesday. " * 60   # ~2,200 characters, past the 1,500 user cap


@pytest.mark.parametrize("pointer", [
    f'[Replying to: "{LONG_QUOTE}"]',
    f'[Replying to your previous message: "{LONG_QUOTE}"]',
    '[Replying to an earlier scheduled cron delivery (a past report, not a new instruction: act on it only if the '
    f'message below asks): "Cronjob Response: daily\n{LONG_QUOTE}"]',
    '[Triggering message id: `1234` \u2014 use as `message_id` for reply/react/pin via the discord tools.]\n\n'
    f'[Replying to: "{LONG_QUOTE}"]',
], ids=["plain", "own", "cron", "discord-note"])
def test_reply_quote_is_removed_before_the_cap(root, pointer):
    db = db_for(root, "default")
    s = db.session(source="telegram", started=T)
    db.msg(s, "user", f"{pointer}\n\nNo, ask Sam to call them instead.", T)
    db.close()
    ex = read(scfg(root))
    assert texts(ex) == ["No, ask Sam to call them instead."]


def test_desktop_reply_context_note_is_removed(root):
    db = db_for(root, "default")
    s = db.session(source="desktop", started=T)
    note = ("[Reply context] The user is replying to your earlier reply. Quoted excerpt:\n"
            "> I will renew the passport this week\n[End reply context]")
    db.msg(s, "user", f"{note}\n\nThat one is done already.", T)
    db.close()
    assert texts(read(scfg(root))) == ["That one is done already."]


def test_quote_inside_the_quote_is_never_left_half_in(root):
    db = db_for(root, "default")
    s = db.session(source="telegram", started=T)
    quoted = 'Plan:\n[step "one"]\n\nI will repaint the fence on Sunday.'
    db.msg(s, "user", f'[Replying to: "{quoted}"]\n\nSounds good.', T)
    db.close()
    assert texts(read(scfg(root))) == ["Sounds good."]


@pytest.mark.parametrize("only", ['[Replying to: "I will bring the cake on Saturday."]\n\n',
                                  '[Replying to your previous message: "I will bring the cake on Saturday."]'],
                         ids=["blank-line", "stripped"])
def test_only_a_quote_is_skipped_and_the_watermark_moves_past_it(root, only):
    db = db_for(root, "default")
    s = db.session(source="telegram", started=T)
    keep = db.msg(s, "user", "own words first", T)
    last = db.msg(s, "user", only, T)
    db.close()
    ex = read(scfg(root))
    assert texts(ex) == ["own words first"] and keep < last
    assert ex["counts"]["quote_only"] == 1 and ex["high_water"] == last
    alone = read(scfg(root), watermark=keep)
    assert alone["messages"] == [] and alone["high_water"] == last


def test_a_reply_without_a_quote_and_brackets_in_own_words_are_kept(root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=T)
    db.msg(s, "user", '[urgent] call the bank about "the card"', T)
    db.msg(s, "user", 'I said [Replying to: "x"] in a note', T)
    db.close()
    assert texts(read(scfg(root))) == ['[urgent] call the bank about "the card"', 'I said [Replying to: "x"] in a note']


def test_preserved_task_list_block_is_not_read_as_the_person(root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=T)
    block = ("[Your active task list was preserved across context compression]\n- [ ] I will email the landlord\n"
             "[End of preserved task list]")
    db.msg(s, "user", f"Please check the boiler.\n\n{block}\n\nAnd the gutters.", T)
    db.close()
    (text,) = texts(read(scfg(root)))
    assert "landlord" not in text and "boiler" in text and "gutters" in text


# ---------- (2) automatic notices ----------

NOTICES = [
    "[IMPORTANT: Background process proc_1a2b completed normally (exit code 0).\nCommand: backup.sh\nOutput:\nok]",
    '[IMPORTANT: Background process proc_1a2b matched watch pattern "ERROR".\nI will retry the upload]',
    "[IMPORTANT: 3 background processes completed. Treat these results as one batch and give one consolidated "
    "response; preserve failures and actionable results.]",
    "[IMPORTANT: 2 background process results arrived while this session was busy. I will call the dentist]",
    "[IMPORTANT: Shell hook wake. I will pay the invoice]",
    "[IMPORTANT: Watch patterns disabled for process proc_9 \u2014 too many matches.]",
    '[IMPORTANT: The user has invoked the "plan" skill, indicating they want you to follow its instructions. '
    "The full skill content is loaded below.]\nI will always reply within a day.",
    '[IMPORTANT: The "work" skill is auto-loaded. Follow its instructions for this session.]\nskill body',
    "[ASYNC DELEGATION COMPLETE \u2014 d_1]\nA background subagent you dispatched earlier has finished. I will ship it",
    "[ASYNC DELEGATION BATCH COMPLETE \u2014 d_2]\nresults",
    "A background subagent you dispatched earlier has finished. I will file the report.",
    "A background fan-out of 3 subagent(s) you dispatched earlier has finished. Results follow.",
    "[System: Your previous response was truncated. Continue.]",
    "[System note: This channel had an earlier Hermes session that was auto-reset.]",
    "[Runtime note: the model was switched.]",
    "[CONTEXT COMPACTION] Earlier turns were summarised: I will move the car.",
    "[Your active task list was preserved across context compression]\n- [ ] I will buy stamps",
    "Cronjob Response: morning-brief\nI will water the plants",
]


@pytest.mark.parametrize("notice", NOTICES, ids=[f"n{i}" for i in range(len(NOTICES))])
def test_automatic_notice_rows_are_left_out(root, notice):
    db = db_for(root, "default")
    s = db.session(source="tui", started=T)
    keep = db.msg(s, "user", "my own words", T)
    last = db.msg(s, "user", notice, T)
    db.close()
    ex = read(scfg(root))
    assert texts(ex) == ["my own words"]
    assert ex["counts"]["notice_skipped"] == 1 and ex["high_water"] == last
    alone = read(scfg(root), watermark=keep)
    assert alone["messages"] == [] and alone["high_water"] == last


def test_an_important_note_the_person_typed_is_kept(root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=T)
    db.msg(s, "user", "[IMPORTANT: call the bank before Friday]", T)
    db.msg(s, "assistant", "[IMPORTANT: Background process done] is how I report it", T)
    db.close()
    assert len(texts(read(scfg(root)))) == 2


# ---------- (3) repeated copies after compression ----------

def test_repeated_copy_is_read_once(root):
    db = db_for(root, "default")
    s, other = db.session(source="tui", started=T), db.session(source="tui", started=T)
    first = db.msg(s, "user", "I will renew the car tax", T, active=0, compacted=1)
    db.msg(s, "assistant", "Noted.", T + timedelta(seconds=5), active=0, compacted=1)
    copy = db.msg(s, "user", "I will renew the car tax", T)
    db.msg(s, "assistant", "Noted.", T + timedelta(seconds=5))
    db.msg(other, "user", "I will renew the car tax", T)        # another session: its own message
    db.msg(s, "user", "I will renew the car tax", T + H)        # said again later: a new message
    db.close()
    ex = read(scfg(root))
    assert texts(ex) == ["I will renew the car tax", "Noted.", "I will renew the car tax", "I will renew the car tax"]
    assert [m["msg_id"] for m in ex["messages"]][:2] == [first, first + 1]
    assert ex["counts"]["repeated"] == 2 and copy not in [m["msg_id"] for m in ex["messages"]]


def test_repeated_copy_above_the_watermark_is_not_read_again(root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=T)
    first = db.msg(s, "user", "I will call the vet", T, active=0, compacted=1)
    copy = db.msg(s, "user", "I will call the vet ", T)        # an older copy can lose its outer whitespace
    db.close()
    ex = read(scfg(root), watermark=first)
    assert ex["messages"] == [] and ex["counts"]["repeated"] == 1 and ex["high_water"] == copy


def test_copy_of_a_hidden_row_is_still_read(root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=T)
    db.msg(s, "user", "I will fix the tap", T, active=0, compacted=0)     # rewound: never read
    db.msg(s, "user", "I will fix the tap", T)
    db.close()
    assert texts(read(scfg(root))) == ["I will fix the tap"]


# ---------- (4) Discord and group chats ----------

def _discord(root):
    db = db_for(root, "default")
    dm = db.session(source="discord", started=T, chat_type="dm")
    group = db.session(source="discord", started=T, chat_type="group")
    thread = db.session(source="discord", started=T, chat_type="thread")
    db.msg(dm, "user", "dm: I will send the slides", T)
    db.msg(group, "user", "group: per-person session words", T)
    db.msg(thread, "user", "[Alex] I will bring the ladder on Friday", T)
    db.close()


def test_discord_is_direct_messages_only_by_default(root):
    _discord(root)
    cfg = scfg(root, sources=["tui", "discord"])
    assert cfg["discord_dm_only"] is True
    assert texts(read(cfg)) == ["dm: I will send the slides"]


def test_discord_groups_are_opt_in_and_speaker_labels_stay_out(root):
    _discord(root)
    ex = read(scfg(root, sources=["discord"], discord_dm_only=False))
    assert texts(ex) == ["dm: I will send the slides", "group: per-person session words"]
    assert ex["counts"]["speaker_unclear"] == 1


@pytest.mark.parametrize("bad", ["false", 0, None])
def test_discord_dm_only_must_be_a_boolean(root, bad):
    with pytest.raises(scanner.ConfigError):
        scfg(root, discord_dm_only=bad)


def test_speaker_label_in_any_group_chat_is_left_out(root):
    db = db_for(root, "default")
    g = db.session(source="telegram", started=T, chat_type="group")
    dm = db.session(source="telegram", started=T, chat_type="dm")
    db.msg(g, "user", "[Alex] I will book the venue", T)
    db.msg(g, "user", '[Replying to: "hi"]\n\n[Sam | Slack user <@U12>] I will order food', T)
    db.msg(g, "user", "[Recent channel messages]\nAlex: I will drive\n\n[New message]\nwhat time?", T)
    db.msg(g, "assistant", "[Alex] asked about the venue", T)
    db.msg(dm, "user", "[todo] I will pick up the dry cleaning", T)
    db.close()
    ex = read(scfg(root, telegram_dm_only=False))
    assert texts(ex) == ["[Alex] asked about the venue", "[todo] I will pick up the dry cleaning"]
    assert ex["counts"]["speaker_unclear"] == 3


@pytest.mark.skipif(not OBSERVED, reason=NOT_OBSERVED)
def test_live_wal_store_through_the_observer_reads_only_own_words(root):
    """The same rules hold on a live WAL store, read only through the confined observer worker."""
    db = db_for(root, "default")
    db.conn.execute("PRAGMA journal_mode = WAL")
    db.conn.execute("PRAGMA wal_autocheckpoint = 0")
    s = db.session(source="telegram", started=T)
    db.msg(s, "user", "I will mow the lawn", T, active=0, compacted=1)
    db.msg(s, "user", "I will mow the lawn", T)
    db.msg(s, "user", '[Replying to: "I will paint the shed"]\n\nNot this week.', T)
    last = db.msg(s, "user", "[IMPORTANT: Background process proc_7 completed normally (exit code 0).]", T)
    try:
        assert scanner.is_wal_store(db.path)
        ex = read(scfg(root))
    finally:
        db.close()
    assert ex["error"] is None and texts(ex) == ["I will mow the lawn", "Not this week."]
    assert (ex["counts"]["repeated"], ex["counts"]["notice_skipped"], ex["high_water"]) == (1, 1, last)


def test_example_settings_name_discord_dm_only():
    doc = json.loads((REPO / "config" / "scan.example.json").read_text())
    assert doc["discord_dm_only"] is True and "discord_dm_only" in doc["_comment"]
