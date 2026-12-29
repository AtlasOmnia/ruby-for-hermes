"""Goal help, lane B: recorded replies, and a few constructed ones, replayed through ``ruby.goal_fact``.

Two small fixtures under ``fixtures/goal_fact``:

- ``replay.json``: ten FICTIONAL goals from the critic build's development runs with the model's recorded reply to the
  look-around, the one request copied from that build. The look must build the very messages that were recorded
  (their hash is in the fixture), which shows the copied prompt, schema and record layout are unchanged, and
  :func:`ruby.goal_fact.pick` must take the finding the fixture names.
- ``working.json``: eight workings for five INVENTED goals, each with its record and the line code wrote. Each entry
  says where it comes from (``source``). Four are ``recorded``: what the local Qwen returned through Ruby's own router
  (2026-12-28) for a scooter, a lawn and a hose. Four are ``constructed``: written by hand for a choir and a reading
  list, in the shapes a model reply has (a rate from a weekly figure, a count of days, rounded and unrounded
  results). No model wrote those four.

The recorded ones prove the code path on real replies, not how the model will answer next time. The constructed ones
prove only that code checks and writes such a working.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date

import pytest

from conftest import REPO
from ruby import goal_fact as gf

FIX = REPO / "tests" / "fixtures" / "goal_fact"
LOOKS = json.loads((FIX / "replay.json").read_text(encoding="utf-8"))
WORKINGS = json.loads((FIX / "working.json").read_text(encoding="utf-8"))
# sha256 of the look prompt, and of its reply format in canonical JSON, as they stand in the critic build
COPIED = {"LOOK": "5a5a28db9d6ef4e752b6df0586bfb56901ece2606547f7b711d7b807a5d59605",
          "LOOK_FORMAT": "c87df34fa4407f78f55e84213229c2771e8aa8bcb83f02f3cd3640a296364f59"}


def test_the_copied_prompt_and_reply_format_are_unchanged():
    assert hashlib.sha256(gf.LOOK.encode("utf-8")).hexdigest() == COPIED["LOOK"]
    assert gf._sha(gf.LOOK_FORMAT) == COPIED["LOOK_FORMAT"]


def test_the_samples_are_small():
    assert len(LOOKS) == 10 and {c["source"].split("/")[0] for c in LOOKS} == {"r10", "r11"}
    assert sum(c["expect"] is None for c in LOOKS) == 1
    assert len(WORKINGS) == 8 and len({w["id"] for w in WORKINGS}) == 8
    assert {w["goal"] for w in WORKINGS if w["source"] == "recorded"} == {"scooter", "lawn", "hose"}
    assert {w["goal"] for w in WORKINGS if w["source"] == "constructed"} == {"choir", "books"}
    assert all(("call" in w) is (w["source"] == "recorded") for w in WORKINGS)      # no call number without a call


@pytest.mark.parametrize("case", LOOKS, ids=lambda c: "%s-%s" % (c["source"].replace("/", "-"), c["index"]))
def test_recorded_looks_replay_and_the_same_finding_is_taken(case):
    changed = []

    def generate(kind, messages, response_format=None):
        if kind != "look" or gf._sha(messages) != case["look"]["messages_sha"] or response_format != gf.LOOK_FORMAT:
            changed.append(kind)                         # noted here: the look itself swallows an error raised here
        return case["look"]["reply"], case["look"]["finish"]

    _, record = gf.context(case["entry"])
    _, items = gf.look(case["entry"], generate)
    assert changed == [] and items is not None
    item = gf.pick(items, record, range(3, 3 + len(case["entry"]["know"])))
    assert (item and {k: item[k] for k in ("kind", "lines", "noticed")}) == case["expect"]


@pytest.mark.parametrize("case", WORKINGS, ids=lambda w: w["id"])
def test_the_workings_are_verified_and_written_out(case):
    record, today = {int(n): text for n, text in case["record"].items()}, date.fromisoformat(case["today"])
    done, dated, why = gf.verify(case["steps"], *gf._material(record), today)
    assert why is None and dated is case["dated"]
    assert gf.write(done) == case["text"]


def test_the_workings_show_what_was_asked_for():
    text = {w["id"]: w["text"] for w in WORKINGS}
    assert text["scooter-call-2"] == (
        "From your own numbers: savings by the hold date = £800 (360 + 40 x 11; 11 Fridays from 8 January 2027 to "
        "20 March 2027); short of the price = £40 (840 - 800).")
    assert text["lawn-call-4"] == ("From your own numbers: seed for the lawn = 1.75 kg (50 x 35 / 1,000); spare seed in "
                               "the shed = 0.75 kg (2.5 - 1.75).")
    assert text["choir-example-2"] == (
        "From your own numbers: hours a month = about 34.67 (8 x 52 / 12); "
        "bars an hour = about 12.98 (450 / 34.67).")
    assert text["books-example-2"] == (
        "From your own numbers: days to the date = 307 (307 days from 11 January 2027 to 14 November 2027); "
        "books left to read = 27 (36 - 9); books a week = about 0.62 ((36 - 9) / (307 / 7)).")
    assert not any("today" in w["text"] for w in WORKINGS)
