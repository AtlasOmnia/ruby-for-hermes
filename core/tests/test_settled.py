"""``ruby.settled``: which words of the person settle an earlier open item (issue #36). The pairs are in settled_cases."""
from __future__ import annotations

import time

import pytest

import settled_cases
from ruby import settled

SETS = ("DEV", "HELD", "FRESH", "FRESH2", "FRESH3", "LATER", "FRESH4", "FRESH5", "FRESH6")
ROWS = [row for name in SETS for row in getattr(settled_cases, name)]


def find(row):
    items = [settled.parse_item(text) for text in (row["item"], *row["others"])]
    return settled.find(row["message"], items, {0} if row["same"] else ()).get(0)


def test_nothing_that_must_stay_open_is_settled_and_no_status_is_mixed_up():
    wrong = [(row["item"], row["message"], find(row)) for row in ROWS if find(row) not in (None, row["expect"])]
    assert wrong == [] and sum(row["expect"] is None for row in ROWS) > 300


def test_most_plain_statements_are_understood():
    plain = [row for row in ROWS if row["expect"]]
    missed = [row["message"] for row in plain if find(row) is None]
    assert len(plain) > 140 and missed == [
        "I changed my mind about the camper van.", "We decided against the campsite.",      # one of many
        "I don't want the concert tickets any longer.",
        # what follows is not made of the few known words, so it may be about the item
        "Hey, I paid the deposit for the hall this morning. Please add the party to my calendar.",
        "Parking permit renewed. What's next on my list?", "Firewood is ordered. Please remind me on Friday to clear the shed.",
        "Garage bill is paid. Please remind me tomorrow to water the plants.",
        "I returned the hedge trimmer. Would you find a recipe for lentil soup?",
        "I've paid the vet bill. Could you look up train times to Porto?",
        "The printer paper is ordered. Please add milk to my shopping list."]


@pytest.mark.parametrize("message", ["", " ", "...", "?", "\n\n", "- ", ":", "I", "the", "never mind", "I have", "done",
                                     "is booked", "I got the", "'s booked", "\u2705", "I booked", "I decided not to"])
def test_fragments_settle_nothing(message):
    items = [settled.parse_item(t) for t in ("Book the plumber.", "", "Book", "The", "Get", "Pick up", "\u2705", "Wants to")]
    assert settled.find(message, items, range(len(items))) == {}


def test_the_same_item_said_twice_is_settled_twice_unless_the_dates_differ():
    twice = [settled.parse_item("Pay the rent."), settled.parse_item("Wants to pay the rent.")]
    assert settled.find("I paid the rent.", twice) == {0: "done", 1: "done"}
    months = [settled.parse_item("Pay the rent.", "2026-12-01"), settled.parse_item("Pay the rent.", "2027-01-01")]
    assert settled.find("I paid the rent.", months) == {}
    months = [settled.parse_item("Pay the rent by 1 December."), settled.parse_item("Pay the rent by 1 January.")]
    assert settled.find("I paid the rent.", months) == {}


def test_a_long_message_is_not_read():
    item = [settled.parse_item("Book the plumber.")]
    more = " Please find a restaurant" + " near the station" * 40
    assert settled.find("The plumber is booked." + more[:501], item) == {0: "done"}
    assert settled.find("The plumber is booked." + more, item) == {}


def test_one_statement_cannot_say_both():
    assert settled.find("The plumber is booked. Never mind the plumber.", [settled.parse_item("Book the plumber.")]) == {}


def test_what_takes_a_statement_back():
    items = [settled.parse_item("Book the plumber."), settled.parse_item("Pay the rent.")]

    def back(message, same=False, follows=False):
        return settled.taken_back(message, items, 0, settled.find(message, items), same, follows)

    for message in ("the plumber cancelled", "I still need a plumber", "what does the plumber charge", "the plumber ghosted me"):
        assert back(message), message                              # about it, and not understood
    assert not back("ok, the plumber is booked") and not back("I booked the plumber and paid the rent")
    assert back("no wait, the electrician", same=True) and not back("no wait, the electrician")
    # The very next message of the conversation may be about it without naming it.
    for message in ("guy bailed on me", "He cancelled.", "ugh", "It fell through", "Can you get me a refund?", "What a mess?",
                    "How do I replace him?"):
        assert back(message, True, True), message
        assert not back(message, True), message
    for message in ("thanks!", "I paid the rent", "Can you show me my calendar?", "Find a recipe for soup",
                    "What is the weather like tomorrow?"):
        assert not back(message, True, True), message


def test_some_and_a_are_not_the_whole_thing_but_may_be_what_was_asked_for():
    def one(item, message):
        return settled.find(message, [settled.parse_item(item)]).get(0)

    assert one("Pay the invoices.", "I paid some invoices.") is None
    assert one("Buy some milk.", "I bought some milk.") == "done"
    assert one("Send the teacher a card.", "I sent the teacher a card.") == "done"
    assert one("Send the teacher the card.", "I sent the teacher a card.") is None
    assert one("Book a room for the workshop.", "I booked a room for the workshop.") == "done"
    assert one("Book plumber.", "I booked a plumber.") == "done"


def test_a_large_store_is_read_quickly():
    items = [settled.parse_item(f"Book the plumber for flat {k}.") for k in range(1000)]
    start = time.monotonic()
    for _ in range(5):
        assert settled.find("I booked the plumber and paid the bill. The plumber is booked.", items) == {}
    assert time.monotonic() - start < 10
