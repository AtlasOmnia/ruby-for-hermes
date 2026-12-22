"""F11 (c15): the independent review G3's findings, each as a behaviour test.

The tick tests drive the real tick entry point (``tick.run``) with real Controls v4 files, a fake clock, a fake router
transport (the fake model) and a fake Telegram, through the helpers of ``tests/test_tuning_r2.py``. Names and details
are invented. No network, no model, no real profile.
"""
from __future__ import annotations

import os
import pytest

from judge_helpers import cal
from test_day_suggestion import q, qroot, setup  # noqa: F401
from test_tuning_r2 import TEMPLATE, offer, one_tick, texts, world
from ruby import offer_text

# ================================================================ G3-1: guard_unnamed never silences a time-critical item

# T0 is Friday 2026-11-27 09:00 ET. "Friday soccer" starts at 09:30: time-critical by the code's measure (event_60m),
# and its title has a weekday, so the deterministic wording may not echo it (``offer_text.name_item`` -> unnamed).
SOCCER = cal("soccer", "2026-11-27T09:30:00-05:00", title="Friday soccer")
SOCCER_TEXT = "Soccer starts at 9:30. Want me to text the coach you're running late?"


def _pre_f9_wording(data, monkeypatch, level):
    """What the same tick sent before F9: ``name_item`` was not called at all."""
    data.mkdir()
    with monkeypatch.context() as m:
        m.setenv("RUBY_DATA", str(data))
        m.setattr(offer_text, "name_item", lambda wording, *, item, suggestion=None, **kw: (wording, None))
        world(data, level=level)
        row, _ = one_tick(data, offer(SOCCER_TEXT, ref="cal:soccer"), {"calendar": [SOCCER]})
    assert row["reason"] == "shadow_prepared", row
    return texts(data)


@pytest.mark.parametrize("level", [None, *TEMPLATE])
def test_an_unnamed_message_about_a_time_critical_event_is_still_sent_as_before(data_dir, monkeypatch, level):
    before = _pre_f9_wording(data_dir.parent / "before", monkeypatch, level)
    assert before == ["Soccer starts at 9:30."]
    data = data_dir
    world(data, level=level)
    row, _ = one_tick(data, offer(SOCCER_TEXT, ref="cal:soccer"), {"calendar": [SOCCER]})
    assert (row["decision"], row["reason"], row["outcome"]) == ("offer", "shadow_prepared", "prepared"), row
    assert "unnamed" in row["guard_codes"]
    assert texts(data) == before            # the guarded wording, unchanged: never an unnamed fragment worse than it


# ================================================================ G3-5: spacing is measured between the checks' own times

from datetime import timedelta  # noqa: E402

from acting_helpers import T0  # noqa: E402
from router_helpers import FakeClock  # noqa: E402
from send_helpers import FakeTelegram  # noqa: E402
from test_level_tick import Model, run  # noqa: E402
from test_tuning_r2 import HALF, PLANTS, PLANTS_TEXT, SHELVES, SHELVES_TEXT  # noqa: E402


def _judged(data, text, ref, now, seconds, telegram):
    """One check at its slot time ``now`` whose model call takes ``seconds``."""
    clock = FakeClock()

    def slow(_n):
        clock.t += seconds
    m = Model(offer(text, ref=ref), on_post=slow)
    # issue #24: Max asks again only for a real reason, so the shelves task changes after the first check
    shelves = SHELVES if ref == "todoist:102" else {**SHELVES, "priority": "p2"}
    return run(now, m, {"todoist": [PLANTS, shelves]}, clock=clock, telegram=telegram)


@pytest.mark.parametrize("first_s,second_s,jitter_s", [(40, 20, 0), (20, 40, 0), (0, 0, 0), (170, 5, 0), (5, 170, 0),
                                                    (20, 20, 50)])
def test_a_message_sent_at_one_hours_check_does_not_hold_the_next_hours_check(data_dir, qroot, first_s, second_s,
                                                                              jitter_s):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    jitter = timedelta(seconds=jitter_s)     # the first tick started late on its slot (cron jitter)
    first = _judged(data_dir, PLANTS_TEXT, "todoist:102", T0 + jitter, first_s, tg)
    assert first["outcome"] == "sent", first
    row = _judged(data_dir, SHELVES_TEXT, "todoist:103", T0 + 2 * HALF, second_s, tg)
    assert (row["decision"], row["reason"], row["outcome"]) == ("offer", "sent", "sent"), row
    assert texts(data_dir) == [PLANTS_TEXT, SHELVES_TEXT] and len(tg.calls) == 2


@pytest.mark.parametrize("first_s,second_s", [(40, 20), (0, 170), (170, 0)])
def test_the_check_half_an_hour_later_is_still_held_whatever_the_judgment_took(data_dir, qroot, first_s, second_s):
    world(data_dir, mode="pilot")
    tg = FakeTelegram()
    assert _judged(data_dir, PLANTS_TEXT, "todoist:102", T0, first_s, tg)["outcome"] == "sent"
    row = _judged(data_dir, SHELVES_TEXT, "todoist:103", T0 + HALF, second_s, tg)
    assert (row["decision"], row["reason"]) == ("offer", "judge_spacing"), row
    assert texts(data_dir) == [PLANTS_TEXT] and len(tg.calls) == 1


# ================================================================ G3-9: a name ending in a newline is not a name

import sys  # noqa: E402

from session_fixtures import make_root  # noqa: E402
from ruby import dream, scanner  # noqa: E402

TRAILING = ("\n", "\r", "\r\n", " ", "\t", "\x00", "\x0b", "\x0c", "\u2028", "\u00a0")


@pytest.mark.parametrize("tail", TRAILING)
@pytest.mark.parametrize("name", ["acme", "work", "default"])
def test_a_profile_name_with_a_trailing_newline_or_space_is_refused(name, tail):
    with pytest.raises(scanner.ConfigError):
        scanner.parse_profile_names({"business": name + tail})


@pytest.mark.parametrize("tail", TRAILING)
def test_an_extra_store_name_with_a_trailing_newline_is_refused(tmp_path, tail):
    root = make_root(tmp_path)
    if "\x00" not in tail and os.name != "nt":   # Windows does not allow such a folder name
        (root / "profiles" / ("side" + tail)).mkdir()    # even when a directory with that exact name exists
    with pytest.raises(scanner.ConfigError, match="not a profile name"):
        scanner.parse_config({"schema": "ruby-scan/v1", "hermes_root": str(root), "memory": {"enabled": False},
                              "extra_stores": [{"profile": "side" + tail, "lane": "personal", "sources": ["tui"]}]})


@pytest.mark.parametrize("tail", TRAILING)
def test_a_dream_stage_name_with_a_trailing_newline_is_refused(tail):
    # the same name pattern (``^[a-z0-9][a-z0-9_-]{0,63}$``) guards Dream's external stage names
    with pytest.raises(dream.ConfigError, match="name"):
        dream.parse_config({"external_stages": [{"name": "deep" + tail, "command": [sys.executable],
                                                 "timeout_s": 60}]})


# ================================================================ G3-3: work data is never read under another lane

def _scan(root, **over):
    return scanner.parse_config({"schema": "ruby-scan/v1", "hermes_root": str(root), "memory": {"enabled": False},
                                 **over})


@pytest.fixture
def hroot(tmp_path):
    r = make_root(tmp_path)
    for p in ("work", "work-email", "business", "dayjob", "side"):
        (r / "profiles" / p / "memories").mkdir(parents=True)
    return r


def test_a_mapped_profile_that_is_a_symlink_to_the_work_profile_is_refused(hroot):
    # the reviewer's case: profiles/acme -> profiles/work, and acme fills the business role
    (hroot / "profiles" / "acme").symlink_to(hroot / "profiles" / "work")
    with pytest.raises(scanner.ConfigError, match="symlink"):
        _scan(hroot, profile_names={"business": "acme"})


@pytest.mark.parametrize("target", ["work", "work-email", "dayjob", "business", "side", "elsewhere"])
def test_any_store_profile_directory_that_is_a_symlink_is_refused(hroot, tmp_path, target):
    (tmp_path / "elsewhere").mkdir()
    dest = tmp_path / "elsewhere" if target == "elsewhere" else hroot / "profiles" / target
    (hroot / "profiles" / "linked").symlink_to(dest)
    for doc in ({"profile_names": {"business": "linked"}},                           # a mapped role
                {"profile_names": {"work": "linked"}},
                {"extra_stores": [{"profile": "linked", "lane": "personal", "sources": ["tui"]}]}):   # an extra store
        with pytest.raises(scanner.ConfigError, match="symlink"):
            _scan(hroot, **doc)


def test_a_built_in_profile_directory_that_is_a_symlink_is_refused(tmp_path):
    root = make_root(tmp_path)
    (root / "profiles" / "work" / "memories").mkdir(parents=True)
    (root / "profiles" / "business").symlink_to(root / "profiles" / "work")
    with pytest.raises(scanner.ConfigError, match="symlink"):
        _scan(root)


@pytest.mark.parametrize("key", ["memories_dir", "path"])
@pytest.mark.parametrize("profile,into", [("business", "work"), ("default", "work"), ("business", "work-email"),
                                          ("default", "dayjob"), ("business", "side"), ("business", "default"),
                                          ("work", "business")])
def test_a_store_path_override_into_another_profiles_directory_is_refused(hroot, key, profile, into):
    # the reviewer's second case: a business store whose memories_dir is the work profile's memories
    names = {"work": "dayjob"} if into == "dayjob" else {}
    base = hroot if into == "default" else hroot / "profiles" / into
    where = base / ("memories" if key == "memories_dir" else "state.db")
    with pytest.raises(scanner.ConfigError, match="another profile"):
        _scan(hroot, **({"profile_names": names} if names else {}), stores=[{"profile": profile, key: str(where)}])


@pytest.mark.parametrize("key", ["memories_dir", "path"])
def test_an_extra_store_path_override_into_the_work_profile_is_refused(hroot, key):
    where = hroot / "profiles" / "work" / ("memories" if key == "memories_dir" else "state.db")
    with pytest.raises(scanner.ConfigError, match="another profile"):
        _scan(hroot, extra_stores=[{"profile": "side", "lane": "personal", "sources": ["tui"], key: str(where)}])


def test_a_mnemosyne_path_into_the_work_profile_is_refused(hroot):
    with pytest.raises(scanner.ConfigError, match="another profile"):
        _scan(hroot, memory={"enabled": True, "mnemosyne": {"business": str(hroot / "profiles" / "work" / "m.db")}})


def test_two_stores_cannot_share_an_outside_path(hroot, tmp_path):
    shared = tmp_path / "outside" / "memories"
    with pytest.raises(scanner.ConfigError, match="another store"):
        _scan(hroot, stores=[{"profile": "work", "memories_dir": str(shared)},
                             {"profile": "business", "memories_dir": str(shared)}])
    with pytest.raises(scanner.ConfigError, match="another store"):
        _scan(hroot, stores=[{"profile": "work", "memories_dir": str(shared)},
                             {"profile": "business", "memories_dir": str(shared / "inner")}])


def test_own_paths_and_paths_outside_the_hermes_root_are_still_accepted(hroot, tmp_path):
    cfg = _scan(hroot, profile_names={"work": "dayjob"},
                stores=[{"profile": "business", "memories_dir": str(hroot / "profiles" / "business" / "notes")},
                        {"profile": "default", "path": str(hroot / "state.db")},
                        {"profile": "dayjob", "memories_dir": str(tmp_path / "outside" / "work-mem")}],
                extra_stores=[{"profile": "side", "lane": "personal", "sources": ["tui"]}],
                memory={"enabled": True, "mnemosyne": {"business": str(tmp_path / "mn.db")}})
    lanes = {s["profile"]: s["lane"] for s in cfg["stores"]}
    assert lanes == {"default": "personal", "business": "business", "dayjob": "work", "work-email": "work",
                     "side": "personal"}


# ================================================================ G3-6: removing what only code may write, robustly

from judge_helpers import bill  # noqa: E402
from ruby import judge_tick  # noqa: E402
from test_tuning_r2 import PERMIT, NOTE  # noqa: E402

OPEN = "The permit is open."
ASK = "Do you have the form?"


@pytest.mark.parametrize("text,want", [
    (f"{OPEN} (Practice: I would set 1 task (the permit) to p1.) {ASK}", f"{OPEN} {ASK}"),             # nested
    (f"{OPEN} (Practice: I would set 1 task (the permit (p1)) to p1.) {ASK}", f"{OPEN} {ASK}"),        # twice nested
    (f"{OPEN} (practice: nothing changes. Do you still have the form?", f"{OPEN} Do you still have the form?"),
    (f"{OPEN} (Practice: I would set it to p1", OPEN),                                                  # unclosed, last
    (f"{OPEN} {NOTE} {ASK}", f"{OPEN} {ASK}"),                                                          # the code's own
    (f"{OPEN} (practice: nothing changes) {ASK}", f"{OPEN} {ASK}"),
    (f"{OPEN} (Practice: I'd bump it; no change yet.) {ASK}", f"{OPEN} {ASK}"),
])
def test_a_nested_or_unclosed_practice_note_is_removed_and_the_question_after_it_kept(text, want):
    assert judge_tick.clean_model_text(text) == want


@pytest.mark.parametrize("text", [
    "Your piano lesson (practice: scales, then Chopin) is at 5.",
    "Band rehearsal (practice: the two new songs) starts at 7.",
    "Soccer (practice: drills only) is on Saturday. Do you have the shin guards?",
])
def test_an_ordinary_practice_phrase_in_prose_is_kept(text):
    assert judge_tick.clean_model_text(text) == text


@pytest.mark.parametrize("line", [
    "Reply go and I'll set it to p1.", "Just reply go and I'll set it to p1.", "Reply 'go' and I'll set it to p1.",
    "Reply “go” and I'll set it to p1.", "Reply \"go\" to set it to p1.", "Simply reply GO to set it to p1.",
    "If you reply go, I'll set it to p1.", "Reply with go and it moves to p1.", "Reply with the word go to move it.",
    "Reply: go, and I'll set it to p1.", "Respond go and it's done.", "Answer go and I'll handle it.",
    "Say go and I'll set it to p1.", "Type go to confirm.", "Send ‘go’ and I'll move it.",
])
def test_english_reply_go_lines_are_removed(line):
    assert judge_tick.clean_model_text(f"{OPEN} {line} {ASK}") == f"{OPEN} {ASK}"


@pytest.mark.parametrize("text", [
    "The go-kart track opens at 9.", "Did you send go-bags to the shelter?", "Let it go until the weekend.",
    "Say goodbye to the old router.", "Reply to the landlord by Friday.",
])
def test_ordinary_sentences_with_go_are_kept(text):
    assert judge_tick.clean_model_text(text) == text


WATER_BILL = bill("water", "2026-11-30", payee="Water utility")
RENT_WATER = {**PERMIT, "id": "106", "ref": "todoist:106", "title": "Rent · Water"}


@pytest.mark.parametrize("text,item", [
    ("Rent · Water: both are due Friday.", WATER_BILL),          # the label holds the item's own name
    ("Rent · Water: both are due Friday.", RENT_WATER),          # the item's own title looks like a label
    ("Water utility · Rent — both are due Friday.", WATER_BILL),
])
def test_a_label_that_is_the_items_own_name_is_kept(text, item):
    assert judge_tick.clean_model_text(text, item=item) == text


@pytest.mark.parametrize("text,item,want", [
    ("Pilot · finances — the Water utility bill is due Monday.", WATER_BILL, "The Water utility bill is due Monday."),
    ("Shop · permit — filing the November permit is still open.", PERMIT, "Filing the November permit is still open."),
    ("Pilot · finances — the permit is still open.", None, "The permit is still open."),
])
def test_a_label_that_is_not_the_items_name_is_still_stripped(text, item, want):
    assert judge_tick.clean_model_text(text, item=item) == want


NOTHING_TEXT = "Nothing is pressing on the garage shelves."


@pytest.mark.parametrize("tail", [
    "Just reply go if you want it moved.", "Reply 'go' if you want it moved.", "Reply “go” if you want it moved.",
    "If you reply go, I'll move it.", "Say go and I'll move it.",
    "(Practice: I would move 1 Todoist task (the shelves) to Saturday.)", "(practice: nothing changes",
])
def test_nothing_is_pressing_cannot_be_dodged_by_a_model_written_reply_line_or_note(data_dir, tail):
    world(data_dir)
    row, _ = one_tick(data_dir, offer(f"{NOTHING_TEXT} {tail}", ref="todoist:103"), {"todoist": [PLANTS, SHELVES]})
    assert (row["reason"], row["validator_rule"]) == ("validator:nothing_needed", "nothing_needed"), row
    assert texts(data_dir) == []


def test_nothing_is_pressing_with_a_question_is_still_sent(data_dir):
    world(data_dir)
    text = f"{NOTHING_TEXT} Do you still want them sorted this month?"
    row, _ = one_tick(data_dir, offer(text, ref="todoist:103"), {"todoist": [PLANTS, SHELVES]})
    assert row["reason"] == "shadow_prepared" and texts(data_dir) == [text], row


# ================================================================ G3-7: offers to write or put text together

from test_tuning_r2 import CLINIC, review  # noqa: E402


@pytest.mark.parametrize("text", [
    "Want me to write up the note to the clinic?", "Should I put together a short summary for you?",
    "Want me to write the note to the clinic?", "Shall I write a short summary for you?",
    "Should I write it up for you?", "Can I put together the list for the clinic?",
    "Want me to prepare the note to the clinic?", "Should I summarize the invoice for you?",
    "Want me to summarise the invoice?",
])
def test_an_unbound_offer_to_write_or_put_text_together_is_removed(text):
    out, _, codes = review(f"{STILL} {text}", CLINIC)
    assert "unbound_action" in codes and text not in out, (codes, out)


STILL = "The clinic invoice is still open."


@pytest.mark.parametrize("text", [
    "The write-up is due for you on Monday.", "That write-off for you was approved last week.",
    "The written note for you is in the folder.", "Should I check the write-up is in the folder?",
    "The clinic wrote back for you yesterday.",
])
def test_ordinary_uses_of_write_are_not_offers(text):
    _, _, codes = review(f"{STILL} {text}", CLINIC)
    assert "unbound_action" not in codes, codes
    assert not offer_text._promise(text)


# ================================================================ status: the questions budget of the level in force

from contextlib import closing  # noqa: E402

from test_level_tick import save_level  # noqa: E402
from ruby import store  # noqa: E402


@pytest.mark.parametrize("level,limit", [("quiet", 1), ("balanced", 1), ("active", 2), ("close", 3), ("max", 3),
                                         (None, 1)])
def test_status_prints_the_questions_limit_of_the_level_in_force(data_dir, level, limit):
    import rubyctl
    with closing(store.open_store(data_dir)):
        pass
    if level is not None:
        save_level(data_dir, level)
    assert f"budgets: questions 0/{limit} today;" in rubyctl.budgets_report(data_dir, T0)
