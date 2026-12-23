"""Issue #32 review fixes, round 4 (review4-misc W1): a quote-only reply row whose quote starts inside a tag list (a
Telegram partial quote of Ruby's ``["office"]``) or holds an emoticon ``:]`` balances the brackets in front of the cut,
so the round-3 rule took the ``"]`` it fell on for the pointer's own close and read Ruby's (or another member's) words
after it as the person's. In that balanced case the row is now also quote-only when the tail after the cut has more
``]`` than ``[`` (its final ``]`` closes nothing in the tail: it is the pointer's close) and an odd number of ``"``.
Q3/Q4 tails (``… ["office"]``) balance and stay read; review2 Q1 and review3 Q6/Q7 stay fixed.

The reviewer's probe (``evidence/review4-misc/probes/test_r4_misc.py``: W1, W3) is ported here. Shapes are from the
Hermes source (``gateway/inbound_reply_context.reply_pointer``, ``run_inbound._prepend_inbound_reply_context``,
``plugins/platforms/telegram/adapter.py`` partial quotes). All content is invented.
"""
from __future__ import annotations

import random

import pytest

from test_scanner_review3_scan import read_rows, root, texts  # noqa: F401  (root is a fixture)
from ruby import scanner


def P(quote, own=None, who=""):
    p = f'[Replying to{who}: "{quote}"]'
    return p if own is None else f"{p}\n\n{own}"


QUOTE_ONLY_BALANCED = {                                                                  # reviewer W1
    "tg-partial-quote": P('office"]\n\nShall I also order the Corvane desk lamp?'),
    "emoticon": P('Done :] Filed it under ["home"]\n\nWant me to book Ellory for the gutters?', who=" your previous message"),
    "other-person-partial": P('errands"]\n\nCan you grab the Hask order on the way?'),
    "partial-two-tags": P('home", "garage"]\n\nShall I book Ellory for Friday?'),
    "partial-second-para": P('office"]\n\nShall I order it?\n\nOr wait until Friday?'),
}


@pytest.mark.parametrize("row", list(QUOTE_ONLY_BALANCED.values()), ids=list(QUOTE_ONLY_BALANCED))
@pytest.mark.parametrize("shape", ["stripped", "blank-line", "padded", "trigger-note"])
def test_a_quote_alone_starting_inside_a_tag_list_is_never_read(root, row, shape):
    content = {"stripped": row, "blank-line": row + "\n\n", "padded": f"  {row}  ",
               "trigger-note": f"[Triggering message id: 991]\n\n{row}"}[shape]
    assert scanner.own_words(content) == ""
    ex, last = read_rows(root, [content])
    assert texts(ex) == [] and ex["counts"]["quote_only"] == 1 and ex["high_water"] == last, (texts(ex), ex["counts"])


@pytest.mark.parametrize("row,own", [
    (P("Want me to add the monitor to your list?", 'Yes, order the 27" monitor and file it under ["office"]'),
     'Yes, order the 27" monitor and file it under ["office"]'),                              # review3 Q3
    (P("Shall I text Priya?", 'Tell Priya "Saturday works for the cleaning ["family"]', who=" your previous message"),
     'Tell Priya "Saturday works for the cleaning ["family"]'),                               # review3 Q4
    (P('office"]\n\nShall I order it?', 'Yes, the 27" one ["desk"]'), 'Yes, the 27" one ["desk"]'),
    (P("Which tag?", 'Use [a] and the 2" bolts ["garage"]'), 'Use [a] and the 2" bolts ["garage"]'),
    (P('Done :] filed', 'Order the 3" hinges ["home"]'), 'Order the 3" hinges ["home"]'),
], ids=["q3-inch-mark", "q4-unclosed-quote", "after-partial-quote", "own-brackets", "after-emoticon"])
def test_a_real_reply_after_the_pointer_is_still_read(root, row, own):
    assert scanner.own_words(row) == own
    ex, _ = read_rows(root, [row])
    assert texts(ex) == [own] and ex["counts"]["quote_only"] == 0, ex["counts"]


# ---------------------------------------------------------------- reviewer W3, plus the count of new drops

def _old_drop(text):
    """The 182111b rule (an odd ``"`` count after the cut is a quote alone), as the reviewer's W3 guard builds it."""
    unq = scanner.REPLY_QUOTE.sub("", text, count=1)
    old = bool(scanner.QUOTE_ONLY.match(text)) and (unq == text or unq.count('"') % 2 == 1)
    return old or not scanner.TASK_LIST_BLOCK.sub("", scanner.TRIGGER_NOTE.sub("", unq, count=1)).strip()


def _round3_drop(text):
    """The 7f01d82 rule (odd-quote rule only when the brackets before the cut do not balance)."""
    unq = scanner.REPLY_QUOTE.sub("", text, count=1)
    cut = text[:len(text) - len(unq)]
    r3 = bool(scanner.QUOTE_ONLY.match(text)) and (unq == text or (cut.count("[") > cut.count("]")
                                                                   and unq.count('"') % 2 == 1))
    return r3 or not scanner.TASK_LIST_BLOCK.sub("", scanner.TRIGGER_NOTE.sub("", unq, count=1)).strip()


def test_drops_stay_a_subset_of_the_previous_rule_and_new_drops_are_w1_shapes_only():
    rnd = random.Random(31)
    parts = ['"', "]", "[", '"]', '["x"]', "\n\n", " a ", '27"', ":]", "Done", '"]\n\n']
    n = {"old": 0, "round3": 0, "now": 0, "new_vs_round3": 0}
    for _ in range(40_000):
        quote = "".join(rnd.choice(parts) for _ in range(rnd.randint(0, 6)))
        own = None if rnd.random() < 0.4 else "".join(rnd.choice(parts) for _ in range(rnd.randint(1, 6)))
        text = P(quote, own)
        old, r3, now = _old_drop(text), _round3_drop(text), scanner.own_words(text) == ""
        n["old"] += old
        n["round3"] += r3
        n["now"] += now
        assert old or not now, text                       # never drop what 182111b read
        assert now or not r3, text                        # only adds drops to the round-3 rule
        if now and not r3:
            n["new_vs_round3"] += 1
            unq = scanner.REPLY_QUOTE.sub("", text, count=1)
            cut = text[:len(text) - len(unq)]
            assert cut.count("[") <= cut.count("]") and unq.count("]") > unq.count("[") and unq.count('"') % 2, text
    print("W3 drops:", n)
    assert n["new_vs_round3"] > 0
