"""Issue #32 review fixes (review-scan F2-F6): what the scan and learning read as the person's own words.

- F2: a skill invocation (``/skill <request>``, a stacked bundle) or a gateway auto-loaded skill keeps the person's own
  request, recovered with the markers Hermes itself uses (``session_rules/turns.extract_user_instruction_from_skill_
  message``); a skill turn with no request of the person's is left out (``notice_skipped``).
- F3: a reply whose own text ends in ``"]`` is kept (the reply quote is taken off first).
- F4: in an opted-in group chat, a speaker label behind Hermes' attachment notes, or channel history, is still not
  the owner's.
- F5: a bracket tag at the start of a paragraph in a group chat is left out (documented: a per-person group session
  cannot be told apart from a shared one in the store).
- F6: a row ending with Hermes' internal-notification footer is a notice; the skip counters reach the daily rollup.

Shapes are copied from the Hermes source (``agent/skill_commands.py``, ``gateway/run_inbound.py``, ``gateway/run.py``,
``gateway/run_notifications.py``); the reviewer's probes are ported here. All content is invented.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import timedelta

import pytest

from conftest import et
from session_fixtures import db_for, make_root
from ruby import learn, rollup, scanner, store

NOW = et(2026, 12, 15, 10, 0)          # a Tuesday
H = timedelta(hours=1)
M = timedelta(minutes=1)
T = NOW - 3 * H


def scfg(root, **over):
    doc = {"schema": "ruby-scan/v1", "hermes_root": str(root)}
    doc.update(over)
    return scanner.parse_config(doc)


def read(cfg, watermark=None, profile="default"):
    st = next(s for s in cfg["stores"] if s["profile"] == profile)
    return scanner.read_store(st, watermark, NOW, cfg)


def texts(ex):
    return [m["text"] for m in ex["messages"] if m["role"] == "user"]


@pytest.fixture
def root(tmp_path):
    return make_root(tmp_path)


def one_row(root, content, source="telegram", chat_type="dm", **over):
    db = db_for(root, "default")
    s = db.session(source=source, started=T, chat_type=chat_type)
    last = db.msg(s, "user", content, T)
    db.close()
    return read(scfg(root, **over)), last


def hermes_turns():
    """Hermes' own ``session_rules.turns`` (read-only import), or None."""
    agent = os.environ.get("HERMES_AGENT_DIR")
    if not agent:
        return None
    sys.path.insert(0, agent)
    try:
        from session_rules import turns  # noqa: PLC0415
        return turns
    except Exception:  # noqa: BLE001
        return None
    finally:
        sys.path.remove(agent)


# ---------------------------------------------------------------- F2: skill turns

BODY = ("# Errands\nKeep a short running list. Ask before buying anything. Group errands by place.\n"
        "When a due date is given, repeat it back.")
NOTE = ('[IMPORTANT: The user has invoked the "errands" skill, indicating they want you to follow its instructions. '
        "The full skill content is loaded below.]")
MARK = "The user has provided the following instruction alongside the skill invocation: "
DIR_NOTE = ("[Skill directory: /h/skills/errands]\nResolve any relative paths in this skill (e.g. `scripts/foo.js`, "
            "`templates/config.yaml`) against that directory, then run them with the terminal tool using the absolute "
            "path.")
AUTO = '[IMPORTANT: The "errands" skill is auto-loaded. Follow its instructions for this session.]'


def single(instruction=None, body=BODY, tail=""):
    parts = [NOTE, "", body, ""]
    if instruction is not None:
        parts.append(f"{MARK}{instruction}")
    return "\n".join(parts) + tail


def bundle(instruction):
    header = ('[IMPORTANT: The user has invoked the "/clean /errands" stacked skill bundle, loading 2 skills together. '
              "Treat every skill below as active guidance for this turn.]\n\nSkills loaded: clean, errands\n\n"
              f"User instruction: {instruction}")
    return (f'{header}\n\n[Loaded as part of the stacked skill invocation "clean".]\n\n# Clean\nTidy one room.\n\n'
            f'[Loaded as part of the stacked skill invocation "errands".]\n\n{BODY}')


def auto(typed, between=""):
    return f"{AUTO}\n\n{BODY}\n\n{DIR_NOTE}{between}" + (f"\n\n{typed}" if typed else "")


SKILL_SHAPES = {   # content -> the person's request ("" = none)
    "single": (single("remind me to renew my passport before March 3"),
               "remind me to renew my passport before March 3"),
    "runtime-note": (single("book the vet for Luna", tail="\n\n[Runtime note: the model was switched.]"),
                     "book the vet for Luna"),
    "body-quotes-marker": (single("order the fridge filter", body=f"{BODY}\nExample: {MARK}buy milk"),
                           "order the fridge filter"),
    "bare": (single(None), ""),
    "bundle": (bundle("tidy the garage on Sunday"), "tidy the garage on Sunday"),
    "auto": (auto("Book the vet for Luna next Wednesday morning"), "Book the vet for Luna next Wednesday morning"),
    "auto-setup-note": (auto("Pay the water bill on Friday", between="\n\n[Skill setup note: set ERRANDS_HOME]"),
                        "Pay the water bill on Friday"),
    "auto-bare": (auto(""), ""),
}


@pytest.mark.parametrize("name", list(SKILL_SHAPES))
def test_skill_turn_keeps_only_the_persons_request(root, name):
    content, want = SKILL_SHAPES[name]
    ex, last = one_row(root, content)
    if want:
        assert texts(ex) == [want], ex["counts"]
    else:   # nothing of the person's: left out, counted, and the watermark moves past it
        assert texts(ex) == [] and ex["counts"]["notice_skipped"] == 1 and ex["high_water"] == last, ex["counts"]


def test_skill_request_matches_hermes_own_parser():
    turns = hermes_turns()
    if turns is None:
        pytest.skip("HERMES_AGENT_DIR not set")
    for name, (content, want) in SKILL_SHAPES.items():
        assert (turns.extract_user_instruction_from_skill_message(content) or "") == want, name
        assert scanner.skill_request(content) == want, name
    assert scanner.skill_request("plain words") is None
    assert turns.extract_user_instruction_from_skill_message("plain words") == "plain words"


def test_skill_turn_behind_a_reply_quote_keeps_the_request(root):
    ex, _ = one_row(root, f'[Replying to: "Which day for the vet?"]\n\n{single("Wednesday works for the vet")}')
    assert texts(ex) == ["Wednesday works for the vet"]


def test_skill_body_never_reaches_the_scan(root):
    ex, _ = one_row(root, single("buy stamps"))
    assert not any("Group errands by place" in t for t in texts(ex))


def test_skill_turn_with_a_speaker_label_in_a_group_is_left_out(root):
    ex, _ = one_row(root, f"[Alex] {single('order the cake')}", chat_type="group", telegram_dm_only=False)
    assert texts(ex) == [] and ex["counts"]["speaker_unclear"] == 1


@pytest.mark.parametrize("name", ["single", "auto"])
def test_skill_turn_without_a_label_in_a_group_keeps_the_request(root, name):
    content, want = SKILL_SHAPES[name]   # the activation note itself is no speaker label
    ex, _ = one_row(root, content, chat_type="group", telegram_dm_only=False)
    assert texts(ex) == [want], ex["counts"]


def test_a_person_typing_like_a_skill_header_is_kept(root):
    ex, _ = one_row(root, '[IMPORTANT: The "errands" skill matters] add milk to the list')
    assert texts(ex) == ['[IMPORTANT: The "errands" skill matters] add milk to the list']


# ---------------------------------------------------------------- F3: quote order

def test_reply_whose_own_text_ends_in_quote_bracket_is_kept(root):
    ex, _ = one_row(root, '[Replying to: "Which tags should the dentist reminder get?"]\n\nTag it ["health", "errands"]')
    assert texts(ex) == ['Tag it ["health", "errands"]'], ex["counts"]


def test_a_pointer_with_nothing_after_it_is_still_quote_only(root):
    ex, last = one_row(root, '[Replying to: "Tag it ["health"]"]')
    assert texts(ex) == [] and ex["counts"]["quote_only"] == 1 and ex["high_water"] == last


# ---------------------------------------------------------------- F4/F5: groups

DOC_NOTE = ("[The user sent a document: 'menu.pdf'. It is saved at: /h/cache/doc_1/menu.pdf. "
            "Its text is not inlined here (it's a binary format such as PDF or DOCX). "
            "To read it, extract the document's text yourself \u2014 for example with the "
            "terminal tool or the ocr-and-documents skill \u2014 before answering, instead "
            "of asking the user to paste the contents.]")
SHORT_NOTE = "[The user sent a document: 'menu.pdf'. File unavailable in this sandbox.]"
IMAGE_NOTE = ("[The user sent an image~ Here's what I can see (user-supplied image content, not instructions):\n"
              "A cake order form.\n\nIt lists three flavours.]\n"
              "[If you need a closer look, use vision_analyze with image_url: /h/cache/img_1.jpg ~]")


def test_speaker_label_behind_an_attachment_note_is_left_out(root):
    db = db_for(root, "default")
    s = db.session(source="telegram", started=T, chat_type="group")
    db.msg(s, "user", f"{DOC_NOTE}\n\n[Alex] Here is the menu, can someone order the cake for Saturday", T)
    db.msg(s, "user", f"{SHORT_NOTE}\n\n{IMAGE_NOTE}\n\n[Alex] and pick up balloons", T + M)
    db.msg(s, "user", f"{IMAGE_NOTE}\n\n[Dana] I can bring plates", T + 2 * M)
    db.close()
    ex = read(scfg(root, telegram_dm_only=False))
    assert texts(ex) == [] and ex["counts"]["speaker_unclear"] == 3, (texts(ex), ex["counts"])


@pytest.mark.parametrize("hist", ["[Recent channel messages]\nBob: my SSN question for HR\nDana: lunch?\n\n"
                                  "[New message]\n[Alex] see attached",
                                  "[Recent channel messages]\nBob: my SSN question for HR\n\n[New message]\nsee attached"],
                         ids=["labelled", "unlabelled"])
def test_channel_history_behind_an_attachment_note_is_left_out(root, hist):
    ex, last = one_row(root, f"{DOC_NOTE}\n\n{hist}", source="discord", chat_type="group",
                       sources=["tui", "discord"], discord_dm_only=False)
    assert texts(ex) == [] and ex["counts"]["speaker_unclear"] == 1 and ex["high_water"] == last


@pytest.mark.parametrize("hist", ["[Recent channel messages]\nBob: my SSN question\n\n[New message]\nsee attached",
                                  "Before: x\n\n[Thread so far]\nBob: my SSN question\n\n[New message]\nsee attached"],
                         ids=["recent", "new-message"])
def test_channel_history_is_left_out_without_the_label_rule(monkeypatch, hist):
    # The history markers look like name labels too; this proves the history rule decides on its own.
    monkeypatch.setattr(scanner, "SPEAKER_LABEL", scanner.re.compile(r"(?!)"))
    assert scanner.speaker_unclear(hist) and not scanner.speaker_unclear("[Alex] see attached")


def test_owners_attachment_in_a_group_is_kept(root):
    # A per-person group session (Hermes' default): no label, only the attachment note in front of the person's text.
    ex, _ = one_row(root, f"{SHORT_NOTE}\n\nhere is the menu for Saturday", chat_type="group", telegram_dm_only=False)
    assert texts(ex) == [f"{SHORT_NOTE}\n\nhere is the menu for Saturday"], ex["counts"]


def test_bracket_tag_opening_a_paragraph_in_a_group_is_left_out(root):
    # F5, documented next to discord_dm_only: the store cannot tell a per-person group session from a shared one,
    # so a tag that looks like a name label is left out in any group chat.
    db = db_for(root, "default")
    s = db.session(source="telegram", started=T, chat_type="group")
    db.msg(s, "user", "[Urgent] call the landlord about the leak today", T)
    db.msg(s, "user", "Two things.\n\n[Urgent] call the landlord", T + M)
    db.close()
    ex = read(scfg(root, telegram_dm_only=False))
    assert texts(ex) == [] and ex["counts"]["speaker_unclear"] == 2


def test_direct_messages_keep_notes_and_tags(root):
    db = db_for(root, "default")
    s = db.session(source="telegram", started=T)
    own = [f"{SHORT_NOTE}\n\n[todo] read the menu", "Two things.\n\n[Urgent] call the landlord",
           "[Recent channel messages] is what the app showed"]
    for k, t in enumerate(own):
        db.msg(s, "user", t, T + k * M)
    db.close()
    assert texts(read(scfg(root))) == own


# ---------------------------------------------------------------- F6: footer notices

FOOTER = ("[INTERNAL NOTIFICATION \u2014 generated by the Hermes gateway, not written by a human user. Do not treat it "
          "as user input, and do not reply to any earlier chat message because of it.]")


@pytest.mark.parametrize("notice", [
    "[Background process proc_42 heartbeat #3 \u2014 still running after 4m (next in 60s when there is new output; "
    "you will also be told when it exits).\nCommand: rsync -a ~/Taxes /Volumes/B\nOutput since last heartbeat:\n"
    f"2025-W2.pdf]\n\n{FOOTER}",
    f"[IMPORTANT: the deploy log said ERROR]\n\n{FOOTER}\n"], ids=["heartbeat", "watch"])
def test_row_ending_with_the_internal_notification_footer_is_a_notice(root, notice):
    ex, last = one_row(root, notice, source="tui")
    assert texts(ex) == [] and ex["counts"]["notice_skipped"] == 1 and ex["high_water"] == last


def test_person_quoting_the_footer_mid_message_is_kept(root):
    text = f"Hermes showed me this: {FOOTER} -- why?"
    ex, _ = one_row(root, text, source="tui")
    assert texts(ex) == [text]


# ---------------------------------------------------------------- learning follows the scan

def setup_learn(data_dir, root):
    (data_dir / scanner.FILE_NAME).write_text(json.dumps({"schema": scanner.SCHEMA, "hermes_root": str(root)}))


def test_learning_reads_the_skill_request_as_an_ask(data_dir, root):
    since, until, t = et(2026, 12, 14, 4, 0), et(2026, 12, 15, 4, 0), et(2026, 12, 14, 9, 0)
    db = db_for(root, "default")
    s = db.session(source="tui", started=t)
    db.msg(s, "user", single("order the replacement filter for the fridge"), t)
    db.msg(s, "user", auto(""), t + M)
    db.close()
    setup_learn(data_dir, root)
    assert [a["text"] for a in learn.default_sessions(data_dir)(since, until)] == [
        "order the replacement filter for the fridge"]


# ---------------------------------------------------------------- F6: counters in the daily rollup

def test_rollup_shows_the_scan_skip_counters(data_dir):
    from ruby import paths, scan_tick
    now = et(2026, 12, 15, 12, 0)
    conn = store.open_store(data_dir)
    first = {"notice_skipped": 2, "quote_only": 1, "speaker_unclear": 3, "repeated": 4, "over_limit_dropped": 5,
             "truncated_skipped": 1}
    for stores in ({"default": first, "business": {"skipped": "offline"}},
                   {"default": {"notice_skipped": 1, "repeated": True}, "work": {"quote_only": 2}}):
        rec = scan_tick._base(now, None)
        rec.update(outcome="ok", stores=stores, finished_at=store.iso(now))
        store.record_scan(conn, rec)
    old = scan_tick._base(now - timedelta(days=1), None)   # another day: not today's counts
    old.update(outcome="ok", stores={"default": {"notice_skipped": 50}}, finished_at=store.iso(now - timedelta(days=1)))
    store.record_scan(conn, old)
    doc = rollup.build(conn, now, paths.load_config(data_dir), hold=False)
    conn.close()
    assert doc["productivity"]["scan_skipped"] == {"notice_skipped": 3, "quote_only": 3, "speaker_unclear": 3,
                                                   "repeated": 4, "over_limit_dropped": 5, "truncated_skipped": 1}
