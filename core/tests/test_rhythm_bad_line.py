"""Issue #3 (morning brief note): one model line naming an item that was not shown no longer refuses the whole morning
brief. That line alone is left out (counted by code, never by model text) and the rest goes out, each remaining line
still through every existing check. Nothing valid left, or a bad line that is not cleanly separable from the others:
refused exactly as before (failed, not consumed, retried inside the window). The midday check and the wrap-up keep the
old whole-message refusal. Everything here is invented; the router and Telegram are fakes."""
from __future__ import annotations

import json

import pytest

from conftest import et
from judge_helpers import task
from rhythm_helpers import Routed, q, rdoc, run, setup
from send_helpers import FakeTelegram

MON = (2026, 11, 23)
TASK = task(1, "2026-11-23", title="Renew library card")
TASK2 = task(2, "2026-11-23", title="Return the drill")
BAD_WHY = "Pick up the invented parcel from the locker."
GOOD1 = "Library card renewal is due today."
GOOD2 = "The drill return is due today."


def _runs(data):
    return q(data, "SELECT * FROM rhythm_runs ORDER BY id")


def _doc(items, slot="brief"):
    return {"slot": slot, "items": [{"ref": r, "why": w, "related_refs": rel} for r, w, rel in items]}


def _refused_as_before(data_dir, tg):
    row = _runs(data_dir)[0]
    assert (row["outcome"], row["reason"], row["consumed"]) == ("failed", "invalid:unknown_ref", 0)
    assert row["text"] is None and row["items_shown"] in (None, 0) and tg.calls == []
    return row


def test_one_unknown_ref_drops_only_that_line_and_sends_the_rest(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", GOOD1), ("todoist:99", BAD_WHY), ("todoist:2", GOOD2)])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK, TASK2]}, r, tg)
    assert tg.texts() == [f"[R1] Morning brief\n• {GOOD1}\n• {GOOD2}"]
    sent = tg.texts()[0]
    assert "parcel" not in sent and "locker" not in sent and "todoist:99" not in sent   # never mentions the dropped item
    row = _runs(data_dir)[0]
    assert (row["outcome"], row["consumed"], row["items_shown"]) == ("sent", 1, 2)
    dropped = json.loads(row["dropped"])
    assert dropped["model_lines"] == {"unknown_ref": 1}             # a code and a count, no model text
    assert "parcel" not in row["dropped"] and "todoist:99" not in row["dropped"]
    assert [i["ref"] for i in json.loads(row["items"])] == ["todoist:1", "todoist:2"]
    items = q(data_dir, "SELECT item_ref FROM rhythm_items ORDER BY pos")
    assert items == [{"item_ref": "todoist:1"}, {"item_ref": "todoist:2"}]
    assert {t["topic"] for t in q(data_dir, "SELECT topic FROM offer_topics")} == {"todoist:1", "todoist:2"}


def test_two_unknown_refs_are_both_counted(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:98", BAD_WHY), ("todoist:1", GOOD1), ("cal:x", "Invented.")])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg)
    assert tg.texts() == [f"[R1] Morning brief\n• {GOOD1}"]
    assert json.loads(_runs(data_dir)[0]["dropped"])["model_lines"] == {"unknown_ref": 2}


def test_only_unknown_refs_is_refused_as_before_and_retried(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:98", BAD_WHY), ("todoist:99", "Invented.")]), rdoc("brief", [])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg)
    _refused_as_before(data_dir, tg)
    run(et(*MON, 8, 15), {"todoist": [TASK]}, r, tg)          # retried inside the window, as before
    assert [x["outcome"] for x in _runs(data_dir)] == ["failed", "sent"]


def test_remaining_line_still_fully_checked_and_nothing_left_is_refused_as_before(data_dir):
    # the one valid-ref line fails the unchanged validator (a street address): no valid line is left, so the brief is
    # refused exactly as before -- never a "clear day" and never an "all dropped" silence that would consume the slot
    setup(data_dir)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:99", BAD_WHY),
                                           ("todoist:1", "Renew the library card at 12 Oak Street today.")])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg)
    _refused_as_before(data_dir, tg)


def test_remaining_lines_keep_every_check(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:99", BAD_WHY),
                                           ("todoist:1", "Renew the library card at 12 Oak Street today."),
                                           ("todoist:2", GOOD2)])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK, TASK2]}, r, tg)
    assert tg.texts() == [f"[R1] Morning brief\n• {GOOD2}"]
    dropped = json.loads(_runs(data_dir)[0]["dropped"])
    assert dropped["model_lines"] == {"unknown_ref": 1}
    assert dropped["validator"] == 1 and dropped["validator_rules"] == {"street_address": 1}


@pytest.mark.parametrize("bad_ref", ["todoist:1, todoist:99", "todoist:2 todoist:1", "todoist:1|todoist:2"])
def test_a_line_mixing_two_items_is_refused_as_before(data_dir, bad_ref):
    setup(data_dir)
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:2", GOOD2), (bad_ref, BAD_WHY)])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK, TASK2]}, r, tg)
    _refused_as_before(data_dir, tg)


def test_a_bad_line_tied_to_a_shown_record_is_refused_as_before(data_dir):
    setup(data_dir)
    r = Routed(rhythm_docs=[_doc([("todoist:2", GOOD2, None), ("todoist:99", BAD_WHY, ["todoist:1"])])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK, TASK2]}, r, tg)
    _refused_as_before(data_dir, tg)


def test_a_kept_line_tied_to_the_bad_item_is_refused_as_before(data_dir):
    # the kept line says it is about the same matter as the unknown item: it may mention it, so nothing is sent
    setup(data_dir)
    r = Routed(rhythm_docs=[_doc([("todoist:2", GOOD2, ["todoist:99"]), ("todoist:99", BAD_WHY, None)])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK, TASK2]}, r, tg)
    _refused_as_before(data_dir, tg)


@pytest.mark.parametrize("order, reason", [("bad_first", "invalid:unknown_ref"), ("ctrl_first", "invalid:control_chars")])
def test_other_refusals_keep_their_code_and_precedence(data_dir, order, reason):
    setup(data_dir)
    lines = [("todoist:99", BAD_WHY), ("todoist:1", "Library card\u200b renewal is due today.")]
    r = Routed(rhythm_docs=[rdoc("brief", lines if order == "bad_first" else lines[::-1])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg)
    row = _runs(data_dir)[0]
    assert (row["outcome"], row["reason"], row["consumed"]) == ("failed", reason, 0) and tg.calls == []


def test_brief_without_a_bad_line_records_no_line_count(data_dir):
    setup(data_dir)
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [("todoist:1", GOOD1)])]), tg)
    assert tg.texts() == [f"[R1] Morning brief\n• {GOOD1}"]
    assert "model_lines" not in json.loads(_runs(data_dir)[0]["dropped"])


def test_midday_keeps_the_whole_message_refusal(data_dir):
    setup(data_dir)
    later = task(2, "2026-11-23", title="Return the drill")
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", GOOD1)]),
                            rdoc("midday", [("todoist:2", GOOD2), ("todoist:99", BAD_WHY)])])
    tg = FakeTelegram()
    run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg)
    run(et(*MON, 11, 30), {"todoist": [TASK, later]}, r, tg)
    mid = _runs(data_dir)[1]
    assert (mid["slot"], mid["outcome"], mid["reason"], mid["consumed"]) == ("midday", "failed", "invalid:unknown_ref", 0)
    assert len(tg.calls) == 1
