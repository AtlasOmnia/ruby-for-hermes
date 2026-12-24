"""Issue #3 (vague brief lines): a morning-brief or midday line that only sends the reader away to look again ("Check back
after 10 about the two payments.") says nothing, yet every item behind it was recorded as raised and later check-ins stayed
quiet about them. Now code replaces such a line with the item's own title and due day, and only that item counts as raised;
without a due day or time the line is left out and nothing counts as raised. Lines with a point are untouched.
Everything here is invented; the router and Telegram are fakes."""
from __future__ import annotations

import json

import pytest

import brief_lines as L
from conftest import et
from judge_helpers import bill, cal, decision, mail, task
from rhythm_helpers import Routed, q, run, setup
from send_helpers import FakeTelegram
from ruby import output_feedback, rhythm
from ruby.missions import permissions

MON = (2026, 11, 23)
RENT = task(1, "2026-11-23", title="Pay the rent")
CARD = task(2, "2026-11-23", title="Pay the credit card")
DRILL = task(3, "2026-11-23", title="Return the drill")
VAGUE = "Check back after 10 about the two payments."
SHORT = "Rent and the credit card are both due today and the account will be about $200 short."


def _doc(items, slot="brief"):
    return {"slot": slot, "items": [{"ref": r, "why": w, "related_refs": rel} for r, w, rel in items]}


def _row(data, n=0):
    return q(data, "SELECT * FROM rhythm_runs ORDER BY id")[n]


def _raised(data):
    return {t["topic"] for t in q(data, "SELECT topic FROM offer_topics")}


def _brief(data, items, recs, at=(8, 0), **kw):
    tg = FakeTelegram()
    r = Routed(rhythm_docs=[_doc(items)], **kw)
    run(et(*MON, *at), recs, r, tg)
    return tg, r


def test_the_vague_line_is_worded_by_code_and_raises_only_the_item_it_names(data_dir):
    setup(data_dir)
    tg, _ = _brief(data_dir, [("todoist:1", VAGUE, ["todoist:2"])], {"todoist": [RENT, CARD]})
    assert tg.texts() == ["[R1] Morning brief\n\u2022 Pay the rent \u2014 due today."]
    assert _raised(data_dir) == {"todoist:1"}                 # the credit card was never mentioned
    row = _row(data_dir)
    assert (row["outcome"], row["consumed"], row["items_shown"]) == ("sent", 1, 1)
    dropped = json.loads(row["dropped"])
    assert dropped["no_point"] == 1 and dropped["absence_rendered"] == 0 and "Check back" not in row["dropped"]


def test_a_later_check_in_may_still_raise_the_other_payment(data_dir):
    setup(data_dir)
    _brief(data_dir, [("todoist:1", VAGUE, ["todoist:2"])], {"todoist": [RENT, CARD]})
    tg = FakeTelegram()
    r = Routed(interrupt=[decision("offer", "todoist:2", "Pay the credit card today.")])
    rec = run(et(*MON, 9, 0), {"todoist": [RENT, CARD, DRILL]}, r, tg)     # something new, so the check runs
    assert len(tg.texts()) == 1 and "credit card" in tg.texts()[0].lower(), (rec["decision"], rec["reason"], rec["gate_reason"])


@pytest.mark.parametrize("line", ["Check in again after 10 about your two payments.",
                                  "There are two payments today worth a second look after 10.",
                                  "Remember to check back on the rent and the credit card."])
def test_other_wordings_of_the_same_empty_line_raise_only_the_named_item(data_dir, line):
    setup(data_dir)
    tg, _ = _brief(data_dir, [("todoist:1", line, ["todoist:2"])], {"todoist": [RENT, CARD]})
    assert tg.texts() == ["[R1] Morning brief\n\u2022 Pay the rent \u2014 due today."]
    assert _raised(data_dir) == {"todoist:1"}


def test_two_events_at_the_same_time_are_sent_as_written_and_both_recorded(data_dir):
    setup(data_dir)
    a = cal("a", "2026-11-23T15:00:00-05:00", title="Dentist", end="2026-11-23T15:45:00-05:00")
    b = cal("b", "2026-11-23T15:00:00-05:00", title="Team call", end="2026-11-23T15:30:00-05:00")
    line = "Dentist at 3 and team call at 3 today: take another look."
    tg, _ = _brief(data_dir, [(a["ref"], line, [b["ref"]])], {"calendar": [a, b]})
    assert tg.texts() == [f"[R1] Morning brief\n\u2022 {line}"]
    assert {a["ref"], b["ref"]} <= _raised(data_dir)


@pytest.mark.parametrize("amount", ["75", "20", "9", "12.50", "$75", "750"])
def test_an_amount_still_to_pay_keeps_the_line(data_dir, amount):
    setup(data_dir)
    line = f"Keep an eye on the rent: {amount} still to pay."
    tg, _ = _brief(data_dir, [("todoist:1", line, None)], {"todoist": [RENT]})
    assert tg.texts() == [f"[R1] Morning brief\n\u2022 {line}"]


@pytest.mark.parametrize("due", [None, "2026-11-23"])
def test_an_undated_item_is_left_out_instead_of_sending_its_bare_title(data_dir, due):
    setup(data_dir)
    plan = {**task(5, "2026-11-23", title="Garden plan"), "due": due}
    tg, _ = _brief(data_dir, [("todoist:5", "Take another look at the garden plan later.", None),
                              ("todoist:3", "The drill goes back today.", None)], {"todoist": [plan, DRILL]})
    first = [] if due is None else ["\u2022 Garden plan \u2014 due today."]
    assert tg.texts() == ["\n".join(["[R1] Morning brief", *first, "\u2022 The drill goes back today."])]
    assert _raised(data_dir) == {"todoist:3"} | (set() if due is None else {"todoist:5"})


def test_a_bill_is_worded_from_its_payee_and_due_day(data_dir):
    setup(data_dir)
    tg, _ = _brief(data_dir, [("bill:1", "Check back on the water bill later.", None)], {"bills": [bill(1, "2026-11-23")]})
    assert tg.texts() == ["[R1] Morning brief\n\u2022 Reminder: Water utility \u2014 due today."]


def test_a_line_that_says_the_shortfall_is_sent_as_written_and_recorded(data_dir):
    setup(data_dir)
    tg, _ = _brief(data_dir, [("todoist:1", SHORT, ["todoist:2"])], {"todoist": [RENT, CARD]})
    assert tg.texts() == [f"[R1] Morning brief\n\u2022 {SHORT}"]
    assert {"todoist:1", "todoist:2"} <= _raised(data_dir)
    assert "no_point" not in json.loads(_row(data_dir)["dropped"])


def test_only_the_vague_line_is_affected(data_dir):
    setup(data_dir)
    tg, _ = _brief(data_dir, [("todoist:1", VAGUE, ["todoist:2"]), ("todoist:3", "The drill goes back today.", None)],
                   {"todoist": [RENT, CARD, DRILL]})
    assert tg.texts() == ["[R1] Morning brief\n\u2022 Pay the rent \u2014 due today.\n\u2022 The drill goes back today."]
    assert _raised(data_dir) == {"todoist:1", "todoist:3"}


def test_an_item_code_cannot_word_is_left_out_and_not_recorded(data_dir):
    # an email's subject is the sender's: the only fixed line for it ("An email needs a look.") has no point either
    setup(data_dir)
    recs = {"mail": [mail(1, "Fence quote")], "todoist": [DRILL]}
    tg, _ = _brief(data_dir, [("mail:1", "Check back on the fence quote after 10.", None),
                              ("todoist:3", "The drill goes back today.", None)], recs)
    assert tg.texts() == ["[R1] Morning brief\n\u2022 The drill goes back today."]
    assert _raised(data_dir) == {"todoist:3"}


def test_nothing_left_is_never_called_a_clear_day(data_dir):
    setup(data_dir)
    tg, _ = _brief(data_dir, [("mail:1", "Check back on the fence quote after 10.", None)],
                   {"mail": [mail(1, "Fence quote")]})
    assert tg.texts() == [] and _raised(data_dir) == set()
    assert _row(data_dir)["silent_reason"] == "all_dropped"


def test_an_item_that_is_itself_a_reminder_to_check_back_keeps_its_line(data_dir):
    setup(data_dir)
    own = task(4, "2026-11-23", title="Check back on the parcel after 10")
    tg, _ = _brief(data_dir, [("todoist:4", "Check back on the parcel after 10.", None)], {"todoist": [own]})
    assert tg.texts() == ["[R1] Morning brief\n\u2022 Check back on the parcel after 10."]
    assert _raised(data_dir) == {"todoist:4"}


def test_the_midday_check_follows_the_same_rule(data_dir):
    setup(data_dir)
    _brief(data_dir, [("todoist:3", "The drill goes back today.", None)], {"todoist": [DRILL]})
    tg = FakeTelegram()
    run(et(*MON, 11, 30), {"todoist": [DRILL, RENT]},
        Routed(rhythm_docs=[_doc([("todoist:1", "Check back on the rent later.", None)], "midday")]), tg)
    assert tg.texts() == ["[R2] Midday check\n\u2022 Pay the rent \u2014 due today."]
    assert _raised(data_dir) == {"todoist:3", "todoist:1"}


def test_the_prompt_asks_for_the_point_and_forbids_a_bare_check_back(data_dir):
    setup(data_dir)
    _, r = _brief(data_dir, [("todoist:1", SHORT, None)], {"todoist": [RENT, CARD]})
    system = r.rhythm_system()
    assert "State the point itself" in system and "check back" in system and "rhythm-v3" in system
    # live36: a real model wrote "This task is due today." with nothing else to tell which one
    assert "Name the thing itself" in system and '"this task"' in system
    assert _row(data_dir)["prompt_version"] == "rhythm-v3"


def test_a_brief_from_the_new_prompt_is_still_listed_with_its_text(tmp_path, monkeypatch):
    # Controls' Review outputs shows a brief's text only for prompt versions known to save the facts the model saw
    data = tmp_path / "profiles" / "ruby" / "workspace"
    data.parent.mkdir(parents=True)
    assert permissions.make_private_dir(data)
    monkeypatch.setenv("RUBY_DATA", str(data))
    setup(data)
    _brief(data, [("todoist:3", "The drill goes back today.", None)], {"todoist": [DRILL]})
    [item] = output_feedback.command(data, "list", before=None)["items"]
    assert "drill" in (item["text"] or "")


@pytest.mark.parametrize("window, sent", [(30, 0), (60, 1)])
def test_a_refused_brief_gets_a_second_try_only_with_a_wider_window(data_dir, window, sent):
    # half-hourly checks: the default 30-minute window holds one of them, "window_min": 60 holds two (docs/USER-GUIDE.md)
    setup(data_dir, window_min=window)
    r = Routed(rhythm_docs=[_doc([("todoist:99", "Invented.", None)]), _doc([("todoist:3", "The drill goes back today.", None)])])
    tg = FakeTelegram()
    for at in ((8, 0), (8, 30)):
        run(et(*MON, *at), {"todoist": [DRILL]}, r, tg)
    assert len(tg.texts()) == sent


# ---------- the check itself, on invented lines ----------

def _flag(line, title, related):
    return rhythm.no_point(line, {"title": title}, [{"title": t} for t in related])


@pytest.mark.parametrize("line, title, related", L.VAGUE_DEV + L.VAGUE_HELD + L.VAGUE_FRESH + L.VAGUE_FRESH2
                         + L.VAGUE_REVIEW + L.VAGUE_REVIEW2 + L.VAGUE_REVIEW3)
def test_corpus_vague(line, title, related):
    assert _flag(line, title, related) == (line not in L.MISSED)


@pytest.mark.parametrize("line, title, related", L.GOOD_DEV + L.GOOD_HELD + L.GOOD_FRESH + L.GOOD_FRESH2
                         + L.GOOD_REVIEW + L.GOOD_REVIEW2 + L.GOOD_REVIEW3 + L.KEPT_AS_WRITTEN)
def test_corpus_good(line, title, related):
    assert not _flag(line, title, related)


def test_an_item_that_may_only_be_pointed_at_is_never_judged():
    item = {"title": "Garden plan", "lane": "personal", "local_only": True}
    assert not rhythm.no_point("Check back later.", item) and rhythm.no_point("Check back later.", {"title": "Garden plan"})


@pytest.mark.parametrize("when, vague", [
    ("at 10", True), ("after 10:30", True), ("after 10.30", True), ("at 10 AM", True), ("by 4 p.m.", True), ("at 24", True),
    ("between 10 and 11", True), ("after 10 or 11", True), ("around noon", True), ("at 10 o'clock", True), ("after ten", True),
    ("on Friday the 27th", True), ("on November 27", True), ("on 27 November", True), ("in 45 minutes", True),
    ("at 10 and at 3", False), ("at 25", False), ("at 10:75", False), ("after 75", False), ("20", False), ("at 20%", False),
])
def test_what_counts_as_a_time(when, vague):
    assert _flag(f"Check back on the rent {when}.", "Pay the rent", ()) is vague


def test_a_colon_may_follow_the_time():
    assert _flag("Two payments at 10: check back.", "Pay the rent", ())
    assert not _flag("Rent at 10: 20 still to pay, check back.", "Pay the rent", ())


def test_the_words_inside_a_phrase_are_judged_too():
    assert _flag("Check the rent again later.", "Pay the rent", ())
    assert not _flag("Check the smoke alarm again later.", "Pay the rent", ())
    assert not _flag("Check the oven again at 10.", "Check the oven", ())          # the item is the checking
