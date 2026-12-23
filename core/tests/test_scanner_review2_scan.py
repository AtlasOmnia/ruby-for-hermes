"""Issue #32 review fixes, round 2 (review2-scan Q1, K1, D1, R2): what the scan reads as the person's own words, and
how the daily rollup counts what it left out.

- Q1: a reply that is only the quote, stored without the trailing blank line, whose quote itself holds ``"]`` and a
  blank line, is quote-only (the quoted text, often Ruby's own message, is never read as the person's words).
- K1: the skill-bundle marker is looked for in the activation header (first line) only, as Hermes'
  ``agent/skill_commands.skills_loaded_by_scaffold`` does; a single skill whose body mentions a bundle keeps the
  person's request.
- D1: Hermes' attachment notes in front of a skill turn (a file sent together with ``/skill``) are set aside before
  the skill turn is recognised, so the skill body behind a file note is never read.
- R2: ``productivity.scan_skipped`` counts only scan attempts that committed (``ok`` / ``partial``); a failed attempt
  keeps the watermark, so its rows are read (and counted) again by the retry.

The reviewer's probes (``evidence/review2-scan/probes``) are ported here. Shapes are copied from the Hermes source
(``gateway/inbound_reply_context.py``, ``agent/skill_commands.py``, ``gateway/run.py``). All content is invented.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from session_fixtures import db_for, make_root
from test_scanner_review_scan import AUTO, DIR_NOTE, IMAGE_NOTE, SHORT_NOTE, bundle, hermes_turns, single
from ruby import learn, paths, router, rollup, scan_tick, scanner, store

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


# ---------------------------------------------------------------- Q1: a quote alone whose quote holds '"]' + blank line

RUBY_SAID = 'Tagged the dentist reminder ["health"]\n\nShall I also book Priya for the cleaning on Friday at 9?'

QUOTE_ONLY_ROWS = {
    "reviewer-probe": f'[Replying to your previous message: "{RUBY_SAID}"]',
    "plain-pointer": f'[Replying to: "{RUBY_SAID}"]',
    "trailing-space": f'[Replying to: "{RUBY_SAID}"]  \n',
    "discord-trigger-note": f'[Triggering message id: 1188]\n\n[Replying to: "{RUBY_SAID}"]',
    "cron-delivery": ('[Replying to an earlier scheduled cron delivery (a past report, not a new instruction: act on it '
                      f'only if the message below asks): "{RUBY_SAID}"]'),
    "two-bracket-paragraphs": ('[Replying to: "Moved it ["errands"]\n\nAdded ["health", "home"]\n\n'
                               'Shall I book Priya for Friday?"]'),
    "tail-with-balanced-quotes": ('[Replying to: "Tagged ["health"]\n\nShall I tell "Priya" about Friday?"]'),
}


@pytest.mark.parametrize("name", list(QUOTE_ONLY_ROWS))
def test_quote_alone_whose_quote_holds_a_bracket_paragraph_is_quote_only(root, name):
    ex, last = one_row(root, QUOTE_ONLY_ROWS[name])
    assert not any("Priya" in t for t in texts(ex)), texts(ex)
    assert texts(ex) == [] and ex["counts"]["quote_only"] == 1 and ex["high_water"] == last, ex["counts"]


def test_reply_after_a_quote_holding_a_bracket_paragraph_keeps_only_own_words(root):
    ex, _ = one_row(root, '[Replying to your previous message: "Tagged it ["health"]\n\nShall I book Priya?"]\n\n'
                          "No, I will call her myself tomorrow")
    assert texts(ex) == ["No, I will call her myself tomorrow"]


def test_own_text_ending_in_a_bracket_list_after_such_a_quote_is_kept(root):
    ex, _ = one_row(root, '[Replying to: "Tagged ["health"]\n\nWhich other tags?"]\n\nTag it ["errands", "home"]')
    assert texts(ex) == ['Tag it ["errands", "home"]'], ex["counts"]


@pytest.mark.parametrize("text,want", [
    ('[Replying to: "Which tags?"]\n\nTag it ["health", "errands"]', 'Tag it ["health", "errands"]'),
    ('[Replying to: "Which tag?"]\n\nUse "health"', 'Use "health"'),
    ('[Replying to: "Tag it ["health"]"]', ""),
    ('[Replying to: "Tag it ["health"]"]\n\n', ""),
    (f'[Replying to: "{RUBY_SAID}"]', ""),
    ('[Reply context] Ruby: Shall I book Priya? [End reply context]\n\nYes please', "Yes please"),
])
def test_own_words(text, want):
    assert scanner.own_words(text) == want


# ---------------------------------------------------------------- K1: bundle marker in the header line only

K1_BODY = "# Release\nCut the tag, then run the deploy skill bundle, then post the notes.\nNever push on Fridays."
K1_REQUEST = "remind me to send the release notes to Dana by Thursday"


def test_single_skill_whose_body_mentions_a_skill_bundle_keeps_the_request(root):
    ex, _ = one_row(root, single(K1_REQUEST, body=K1_BODY))
    assert texts(ex) == [K1_REQUEST], ex["counts"]
    assert ex["counts"]["notice_skipped"] == 0


def test_bare_single_skill_whose_body_mentions_a_skill_bundle_is_still_left_out(root):
    ex, last = one_row(root, single(None, body=K1_BODY + "\nUser instruction: not the person's"))
    assert texts(ex) == [] and ex["counts"]["notice_skipped"] == 1 and ex["high_water"] == last


def test_stacked_bundle_still_keeps_its_request(root):
    ex, _ = one_row(root, bundle("tidy the garage on Sunday"))
    assert texts(ex) == ["tidy the garage on Sunday"]


def test_bundle_marker_is_read_from_the_header_like_hermes():
    """Hermes' header-based ``describe_skill_invocation`` names the single skill (``/errands``) for the K1 shape; its
    whole-text ``extract_user_instruction_from_skill_message`` has the same flaw K1 fixed, so Ruby does not follow it
    there."""
    turns = hermes_turns()
    if turns is None:
        pytest.skip("HERMES_AGENT_DIR not set")
    content = single(K1_REQUEST, body=K1_BODY)
    assert turns.describe_skill_invocation(content).startswith("/errands")
    assert scanner.skill_request(content) == K1_REQUEST
    assert scanner.skill_request(bundle("tidy the garage")) == "tidy the garage"


# ---------------------------------------------------------------- D1: a skill turn behind attachment notes

DOC = "[The user sent a document: 'plan.pdf'. File unavailable in this sandbox.]"
SECRET_BODY = "# Release\nBODY-MARKER internal runbook text. Group errands by place."


def test_skill_turn_behind_a_file_note_reads_the_request_never_the_body(root):
    ex, _ = one_row(root, f"{DOC}\n\n{single('summarise this plan', body=SECRET_BODY)}")
    assert not any("BODY-MARKER" in t for t in texts(ex)), texts(ex)
    assert texts(ex) == [f"{DOC}\n\nsummarise this plan"], ex["counts"]


@pytest.mark.parametrize("notes", [[SHORT_NOTE, DOC], [IMAGE_NOTE], ["[User sent audio: /h/cache/a.ogg]"]])
def test_skill_turn_behind_several_or_long_notes_reads_no_body(root, notes):
    front = "\n\n".join(notes)
    ex, _ = one_row(root, f"{front}\n\n{single('order the cake', body=SECRET_BODY)}")
    assert texts(ex) == [f"{front}\n\norder the cake"], (texts(ex), ex["counts"])


def test_bare_skill_behind_a_file_note_is_left_out(root):
    ex, last = one_row(root, f"{DOC}\n\n{single(None, body=SECRET_BODY)}")
    assert texts(ex) == [] and ex["counts"]["notice_skipped"] == 1 and ex["high_water"] == last, ex["counts"]


def test_auto_loaded_skill_behind_a_file_note_reads_only_the_typed_text(root):
    content = f"{DOC}\n\n{AUTO}\n\n{SECRET_BODY}\n\n{DIR_NOTE}\n\nBook the vet for Luna"
    ex, _ = one_row(root, content)
    assert texts(ex) == [f"{DOC}\n\nBook the vet for Luna"], ex["counts"]


def test_reply_quote_then_file_note_then_skill_reads_note_and_request(root):
    content = f'[Replying to: "Which plan?"]\n\n{DOC}\n\n{single("this one, by Friday", body=SECRET_BODY)}'
    ex, _ = one_row(root, content)
    assert texts(ex) == [f"{DOC}\n\nthis one, by Friday"], ex["counts"]


def test_labelled_skill_behind_a_file_note_in_a_group_is_left_out(root):
    content = f"{DOC}\n\n[Alex] {single('add my dentist on Monday', body=SECRET_BODY)}"
    ex, _ = one_row(root, content, chat_type="group", telegram_dm_only=False)
    assert texts(ex) == [] and ex["counts"]["speaker_unclear"] == 1, (texts(ex), ex["counts"])


def test_unlabelled_skill_behind_a_file_note_in_a_group_reads_the_request(root):
    ex, _ = one_row(root, f"{DOC}\n\n{single('order the cake', body=SECRET_BODY)}", chat_type="group",
                    telegram_dm_only=False)
    assert texts(ex) == [f"{DOC}\n\norder the cake"], (texts(ex), ex["counts"])


def test_file_note_with_own_text_is_unchanged(root):
    ex, _ = one_row(root, f"{DOC}\n\nCan you summarise the plan by Friday?")
    assert texts(ex) == [f"{DOC}\n\nCan you summarise the plan by Friday?"]


def test_learning_never_reads_a_skill_body_behind_a_file_note(data_dir, root):
    since, until, t = et(2026, 12, 14, 4, 0), et(2026, 12, 15, 4, 0), et(2026, 12, 14, 9, 0)
    db = db_for(root, "default")
    s = db.session(source="tui", started=t)
    db.msg(s, "user", f"{DOC}\n\n{single('order the fridge filter', body=SECRET_BODY)}", t)
    db.close()
    (data_dir / scanner.FILE_NAME).write_text(json.dumps({"schema": scanner.SCHEMA, "hermes_root": str(root)}))
    asks = [a["text"] for a in learn.default_sessions(data_dir)(since, until)]
    assert asks == [f"{DOC}\n\norder the fridge filter"], asks
    assert "BODY-MARKER" not in "".join(asks)


# ---------------------------------------------------------------- R2: skip counts once per committed attempt

SCAN_NOW = et(2026, 11, 23, 9, 0)      # a Monday, the test_extract clock


def seed_with_notice(root):
    db = db_for(root, "default")
    s = db.session(source="tui", started=SCAN_NOW - 3 * H)
    db.msg(s, "user", "[IMPORTANT: Background process proc_1 finished with exit code 0]", SCAN_NOW - 2 * H)
    ids = [db.msg(s, "user", f"buy stamps and call the plumber {k}", SCAN_NOW - 2 * H) for k in range(2)]
    db.close()
    return ids


class Router:
    def __init__(self, fn):
        self.fn = fn

    def complete(self, messages, schema, schema_name="", deadline_s=0.0):
        return self.fn(json.loads(messages[-1]["content"]))


def answer(p):
    return router.RouterResult(outcome="ok", model="daily/test-model", data={"items": [
        {"kind": "want", "text": f"thing for {m['ref']} to get done", "due": None, "message_ref": m["ref"],
         "confidence": 0.6} for m in p["messages"] if m["role"] == "user"]})


def scan_cfg(root):
    return scanner.parse_config({"schema": "ruby-scan/v1", "hermes_root": str(root), "memory": {"enabled": False}})


@pytest.mark.parametrize("failure", ["invalid_output", "offline"])
def test_a_failed_attempt_then_a_retry_counts_the_notice_once(data_dir, tmp_path, failure):
    root = make_root(tmp_path)
    conn = store.open_store(data_dir)
    ids = seed_with_notice(root)
    s1 = scan_tick.run_scan(conn, scan_cfg(root), Router(lambda p: router.RouterResult(outcome=failure)), SCAN_NOW)
    assert s1["outcome"] not in scan_tick.DONE_OUTCOMES and store.get_watermark(conn, "default") is None
    assert s1["stores"]["default"]["notice_skipped"] == 1     # the attempt's own record still says what it read
    s2 = scan_tick.run_scan(conn, scan_cfg(root), Router(answer), SCAN_NOW)
    assert s2["outcome"] == "ok" and store.get_watermark(conn, "default") == ids[-1]
    doc = rollup.build(conn, SCAN_NOW, paths.load_config(data_dir), hold=False)
    conn.close()
    assert doc["productivity"]["scan_skipped"]["notice_skipped"] == 1, doc["productivity"]["scan_skipped"]


def test_real_scan_counts_reach_the_rollup(data_dir, tmp_path):
    root = make_root(tmp_path)
    conn = store.open_store(data_dir)
    seed_with_notice(root)
    assert scan_tick.run_scan(conn, scan_cfg(root), Router(answer), SCAN_NOW)["outcome"] == "ok"
    doc = rollup.build(conn, SCAN_NOW, paths.load_config(data_dir), hold=False)
    conn.close()
    assert doc["productivity"]["scan_skipped"]["notice_skipped"] == 1


def test_rollup_counts_only_committed_attempts(data_dir):
    now = et(2026, 12, 15, 12, 0)
    conn = store.open_store(data_dir)
    for outcome, n in (("ok", 1), ("partial", 2), ("failed", 40), ("offline", 80), ("busy", 160),
                       ("config_invalid", 320)):
        rec = scan_tick._base(now, None)
        rec.update(outcome=outcome, stores={"default": {"notice_skipped": n, "repeated": n, "secret_facts_blocked": 1}},
                   finished_at=store.iso(now))
        store.record_scan(conn, rec)
    doc = rollup.build(conn, now, paths.load_config(data_dir), hold=False)
    conn.close()
    assert doc["productivity"]["scan_skipped"]["notice_skipped"] == 3
    assert doc["productivity"]["scan_skipped"]["repeated"] == 3
    assert doc["findings"]["secrets_blocked"]["facts"] == 6     # unchanged: every attempt's blocked facts
