"""Natural replies to the Day Driver's check-ins (start nudge / end check / shape question / plan message).

Pure and deterministic: no model, no I/O. ``driver`` asks :func:`classify` only after the legacy closed vocabulary
(``driver.REPLY_WORDS`` / ``SHAPE_WORDS`` / ``GO_WORDS``) did not match, so every legacy word keeps its exact meaning.

Three kinds of result:

- ``("word", w)``: a narrow, explicit everyday alias of one legacy word (``finished`` -> ``done``, ``give me another
  half hour`` -> ``+30``, ``skip this one`` -> ``skip`` ...). Exact phrases only (case, spacing, trailing punctuation
  and curly apostrophes are normalized); nothing is guessed from a longer sentence.
- ``("ack", "still_working")``: "I'm still working on it" -- an acknowledgement. Never ``+30``, never a move.
- ``("clarify", why)``: a recognisable check-in answer whose meaning is not precisely supported (a time such as
  "after lunch", a duration other than 30 minutes, "not yet"). The driver asks a short question and writes no task,
  calendar or to-do request. On an end check it only marks the check ``ASKED`` in Ruby's own store, so the user gets a
  fresh no-reply window to answer and, with no answer, the block is left as it is (never the no-reply move).

``None`` = not a natural check-in reply (the caller falls back to its legacy handling). Nothing here ever yields
``go``: the plan is applied only by the exact legacy word ``go``.
"""
from __future__ import annotations

import re

ACK_REPLY = "still_working"          # stored on the end check's ``day_events.reply`` (Ruby's store only)
ASKED = "natural_asked"              # stored on the end check's ``day_events.code`` after a clarifying question

_APOS = str.maketrans({"\u2019": "'", "\u2018": "'", "\u02bc": "'", "\u00b4": "'", "`": "'"})


def norm(text) -> str:
    """Lower case, single spaces, straight apostrophes, no trailing ``.!?…,`` (as ``driver._norm_reply`` plus
    apostrophes and commas)."""
    t = " ".join(str(text or "").translate(_APOS).lower().split())
    return t.strip(" .!?…,")


def _forms(*phrases) -> set:
    """Each phrase with ``i'm`` also as ``im`` and ``i am`` and ``let's`` also as ``lets`` / ``let us``."""
    out = set()
    for p in phrases:
        out.add(p)
        if "i'm " in p:
            out.update({p.replace("i'm ", "im "), p.replace("i'm ", "i am ")})
        if "let's " in p:
            out.update({p.replace("let's ", "lets "), p.replace("let's ", "let us ")})
    return out


# narrow explicit aliases of the legacy end-check / nudge words (exact phrases after :func:`norm`)
ALIASES = {
    **{p: "done" for p in _forms("finished", "i'm finished", "i finished", "finished it", "i finished it",
                                 "i'm done", "all done", "all finished", "done with it", "i'm done with it")},
    **{p: "+30" for p in _forms("give me another half hour", "another half hour", "half an hour more",
                                "another half an hour", "give me another half an hour", "half hour more",
                                "another 30 minutes", "another 30 min", "another 30 mins",
                                "30 more minutes", "30 more min", "30 more mins",
                                "give me another 30 minutes", "give me 30 more minutes", "30 minutes more")},
    **{p: "skip" for p in _forms("skip this one", "skip it", "skip this", "skip that", "skip that one",
                                 "skip this one today", "skip it today")},
    **{p: "later" for p in _forms("later today", "do it later", "do it later today", "let's do it later",
                                  "let's do that later", "later please", "later today please")},
    **{p: "tomorrow" for p in _forms("tomorrow please", "do it tomorrow", "let's do it tomorrow",
                                     "let's do that tomorrow", "move it to tomorrow", "push it to tomorrow")},
}
SHAPE_ALIASES = {**{p: "drop" for p in ("drop it", "drop this one")},
                 **{p: "shrink" for p in ("shrink it", "make it shorter")}}
STILL_WORKING = _forms("i'm still working on it", "still working on it", "still working", "i'm still working",
                       "i'm still on it", "still on it", "still at it", "i'm still at it", "working on it still")
NOT_YET = _forms("not yet", "not done", "not done yet", "not finished", "not finished yet", "not quite",
                 "i'm not done", "i'm not done yet", "i'm not finished", "i'm not finished yet")
# A bare yes / no to the completion question ("All done?" in every style). ``yes`` is one of the plugin's consent
# words (S17: a consent word never performs an action except the exact ``go``), so a yes is never turned into
# ``done``: Ruby asks for the explicit word instead. A no is "not yet" (a question; nothing changes).
YES = _forms("yes", "yep", "yeah", "yup", "y", "ya", "yes it is", "yes i am")
NO = _forms("no", "nope", "nah", "not really", "no not yet", "no, not yet", "no i'm not", "no, i'm not")
# plan message only: agreement words that are NOT the apply word ``go`` (they never apply the plan)
PLAN_AGREE = _forms("yes", "y", "yes please", "yep", "yeah", "ok", "okay", "sure", "sounds good", "looks good",
                    "do it", "do that", "go ahead", "let's go", "let's do it", "let's do that", "approve",
                    "approved", "confirm", "accept", "fine", "perfect", "great", "👍")

_MAX_WORDS = 10                     # longer messages are conversation, never a check-in answer
_NUM = r"(?:\d+|a|an|one|two|three|four|five|ten|fifteen|twenty|forty|forty-five|forty five|sixty|ninety|a few|" \
       r"a couple of|a couple|couple|few|some)"
_UNIT = r"(?:min|mins|minute|minutes|hr|hrs|hour|hours|sec|secs|second|seconds|moment|bit|while)"
_DUR_UNIT = r"(?:min|mins|minute|minutes|hr|hrs|hour|hours)"     # a stated amount of time (not "a bit" / "a while")
# a time of day / event anchor Ruby cannot place precisely (no meal / meeting / part-of-day concept in the planner)
_TIME = re.compile(
    r"\b(?:after|before|around|by|until|till|post)\s+(?:lunch|dinner|breakfast|brunch|supper|my\b|the\b|this\b|that\b|"
    r"work|school|noon|midday|\d)"
    r"|\b(?:at|around|by)\s+\d{1,2}(?::\d{2})?\b"
    r"|\b\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m|p\.m|o'clock)\b"
    r"|\b(?:this|tomorrow|in the)\s+(?:morning|afternoon|evening|night)\b"
    r"|\b(?:tonight|noon|midday|lunchtime|lunch time|dinnertime|this weekend|next week|on monday|on tuesday|"
    r"on wednesday|on thursday|on friday|on saturday|on sunday)\b"
    r"|\bin\s+" + _NUM + r"\s+" + _UNIT + r"\b"
    r"|\bin a (?:bit|while|sec|second|minute|moment)\b|\bsoon\b|\bin a little\b")
# a duration other than the supported 30 minutes ("give me an hour", "a few more minutes", "more time")
_DURATION = re.compile(
    r"\b(?:another|more|extra)\b.*\b(?:" + _DUR_UNIT + r"|time)\b"
    r"|\b" + _NUM + r"\s+(?:more\s+)?" + _DUR_UNIT + r"\b"
    r"|\b(?:more time|a bit longer|a little longer|bit longer|little longer|a bit more|a little more|extend it)\b"
    r"|\bgive me a (?:sec|second|minute|moment|bit)\b"
    r"|^\+\s?\d+\s*(?:m|min|mins|minutes|h|hr|hrs|hour|hours)?$")


def classify(text, *, ping_kind: str):
    """``("word", w)`` | ``("ack", ACK_REPLY)`` | ``("clarify", why)`` | ``None`` for one reply to a Day Driver
    message of ``ping_kind`` (``start_nudge`` / ``end_check`` / ``ask_shape`` / ``plan_offer``). ``why`` is one of
    ``time`` / ``duration`` / ``not_yet`` / ``yes`` / ``shape`` / ``plan``."""
    t = norm(text)
    if not t or len(t.split()) > _MAX_WORDS:
        return None
    if ping_kind == "plan_offer":
        if t in PLAN_AGREE or t in YES or t in ALIASES or t in STILL_WORKING or _TIME.search(t):
            return ("clarify", "plan")
        return None
    if ping_kind == "ask_shape":
        if t in SHAPE_ALIASES:
            return ("word", SHAPE_ALIASES[t])
        if t in ALIASES or t in STILL_WORKING or t in NOT_YET or t in YES or t in NO or _TIME.search(t) \
                or _DURATION.search(t):
            return ("clarify", "shape")
        return None
    if ping_kind not in ("start_nudge", "end_check"):
        return None
    if t in ALIASES:
        return ("word", ALIASES[t])
    if t in STILL_WORKING:
        return ("ack", ACK_REPLY)
    if t in NOT_YET or (ping_kind == "end_check" and t in NO):
        return ("clarify", "not_yet")
    if ping_kind == "end_check" and t in YES:     # "All done?" -> "yes": ask for the explicit word, never done
        return ("clarify", "yes")
    if _TIME.search(t):                  # checked before duration: "in an hour" is a time, not "+N"
        return ("clarify", "time")
    if _DURATION.search(t):
        return ("clarify", "duration")
    return None


# ---------- wording (plain, short, code-built; never a task title, never an invented time / duration) ----------

CLARIFY = {
    "time": "I can't set a time like that here, so nothing changed. Should I move it to the next free time today? "
            "Reply later for that.",
    "time_tomorrow": "I can't set a time like that here, so nothing changed. Reply later for the next free time "
                     "today, or tomorrow.",
    "duration": "I can only add 30 minutes at a time, so nothing changed. Reply +30 for 30 more minutes.",
    "not_yet": "Okay, nothing changed. Reply +30 for 30 more minutes, later to move it, or skip.",
    "yes": "Nothing changed yet. To mark it done, reply done.",
    "shape": "Nothing changed. Reply drop, shrink, or fixed time.",
    "plan": "Nothing was added. To put these blocks on your Ruby calendar, reply go to the plan message.",
    "plan_no_calendar": "Nothing changed. To keep this plan, reply go to the plan message.",
}
ACK = {
    "end_check": "Okay, keep going. I won't add time or move it. Reply done when you're finished.",
    "start_nudge": "Okay, keep going.",
    "already": "That check-in is already closed. Nothing changed.",
}
DONE_AFTER_ACK = "Nice work, marked done in today's plan."


def word_confirm(kind: str, *, start: str | None = None, rescheduled: bool | None = None) -> str | None:
    """The short reply for an alias that went through the legacy ``replan`` path, from the real outcome only.
    ``start`` = the block's new local HH:MM (moves); ``rescheduled`` = whether a to-do change was requested."""
    if kind == "close":
        return "Nice work, marked done in today's plan."
    if kind == "drop":
        return "Okay, skipped for today."
    if kind == "extend":
        return "Okay, 30 more minutes."
    if kind == "move" and start:
        return f"Okay, moved it to {start}."
    if kind == "ask_tomorrow":
        return "There's no free time left today, so I left it as it is."
    if kind == "ask_shape":
        return "This one has moved a few times already, so I left it where it is."
    if kind == "push_tomorrow":
        return ("Okay, off today's plan. I asked to move it to tomorrow on your to-do list." if rescheduled else
                "Okay, off today's plan. Your to-do list was not changed.")
    if kind == "shape:drop":
        return "Okay, dropped for today."
    if kind == "shape:shrink":
        return "Okay, I'll leave it for today."
    if kind == "stale":
        return ACK["already"]
    return None
