"""Local suggestions from stored context commitments, ranked with the user's feedback.

Pure functions over a :mod:`ruby.context_store` state dict; the caller loads and saves it. Only ``commitment`` items
from currently allowed sources that have not expired are suggested. Ranking is a small, explicit integer score:

- urgency from the item's own expiry: within 24 h ``+3``, 72 h ``+2``, 7 days ``+1`` (``due_24h`` / ``due_72h`` /
  ``due_7d``);
- observed in the last 7 days ``+1`` (``recent``);
- each word shared with ``--about`` ``+3``, at most three words (``matches_about``);
- feedback: ``useful`` ``+2`` each, ``not_useful`` ``-3`` each, both capped at three marks; ``done`` hides the item.

Feedback is stored with the item, so it changes the ranking on every later invocation and is removed with the item
(delete, expiry, revocation). A suggestion is local output only: nothing is sent, scheduled or executed, and the text
is never read as an instruction. Displayed text has control, format and separator characters replaced by visible
``<U+XXXX>`` markers so a payload cannot drive the terminal.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone

from . import context_store as cs

MAX_LIMIT = 10
DEFAULT_LIMIT = 3
MAX_ABOUT_CHARS = 200
SHOW_CHARS = 200
WORD = re.compile(r"[a-z0-9]{3,}")
_UNSAFE_CATEGORIES = ("Cc", "Cf", "Zl", "Zp", "Co", "Cs", "Cn")


def safe_text(text: str, limit: int | None = None) -> str:
    """Terminal-safe display copy: whitespace controls become a space, other controls/format characters a marker."""
    out = []
    for ch in text:
        if ch in "\t\n\r\v\f":
            out.append(" ")
        elif unicodedata.category(ch) in _UNSAFE_CATEGORIES:
            out.append(f"<U+{ord(ch):04X}>")
        else:
            out.append(ch)
    shown = "".join(out)
    if limit is not None and len(shown) > limit:
        shown = shown[:limit - 1] + "\u2026"
    return shown


def _words(text: str) -> set:
    return set(WORD.findall(text.lower()))


def record_feedback(state: dict, source: str, ident: str, label: str, now: datetime) -> dict:
    cs.check_source(source)
    cs.check_id(ident)
    if label not in cs.FEEDBACK_LABELS:
        raise cs.ContextError("bad_label")
    t = now.astimezone(timezone.utc)
    k = cs.key(source, ident)
    item = state["items"].get(k)
    if item is None or datetime.fromisoformat(item["expires_at"]) <= t:
        raise cs.ContextError("not_found")
    rec = state["feedback"].setdefault(k, {"useful": 0, "not_useful": 0, "done": 0, "last_at": t.isoformat()})
    rec[label] = min(rec[label] + 1, 99)
    rec["last_at"] = t.isoformat()
    return {label: rec[label] for label in cs.FEEDBACK_LABELS}


def _score(item: dict, fb: dict | None, about: set, t: datetime) -> tuple[int, list]:
    score, reasons = 0, []
    left = datetime.fromisoformat(item["expires_at"]) - t
    if left <= timedelta(hours=24):
        score, reasons = 3, ["due_24h"]
    elif left <= timedelta(hours=72):
        score, reasons = 2, ["due_72h"]
    elif left <= timedelta(days=7):
        score, reasons = 1, ["due_7d"]
    if t - datetime.fromisoformat(item["observed_at"]) <= timedelta(days=7):
        score += 1
        reasons.append("recent")
    shared = len(about & _words(item["text"]))
    if shared:
        score += 3 * min(shared, 3)
        reasons.append("matches_about")
    if fb:
        if fb["useful"]:
            score += 2 * min(fb["useful"], 3)
            reasons.append("marked_useful")
        if fb["not_useful"]:
            score -= 3 * min(fb["not_useful"], 3)
            reasons.append("marked_not_useful")
    return score, reasons


def suggest(state: dict, now: datetime, *, about: str | None = None, limit: int = DEFAULT_LIMIT) -> list:
    if not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
        raise cs.ContextError("bad_limit")
    if about is not None and len(about) > MAX_ABOUT_CHARS:
        raise cs.ContextError("bad_about")
    t = now.astimezone(timezone.utc)
    words = _words(about or "")
    allowed = set(state["sources"])
    ranked = []
    for k, item in cs.live_items(state, t):
        source, _, ident = k.partition("/")
        fb = state["feedback"].get(k)
        if item["kind"] != "commitment" or source not in allowed or (fb and fb["done"]):
            continue
        score, reasons = _score(item, fb, words, t)
        ranked.append((-score, item["expires_at"], k, source, ident, score, reasons, item))
    ranked.sort(key=lambda r: (r[0], r[1], r[2]))
    return [{"rank": i + 1, "ref": k, "source": source, "id": ident, "score": score, "reasons": reasons,
             "text": safe_text(item["text"], SHOW_CHARS)}
            for i, (_, _, k, source, ident, score, reasons, item) in enumerate(ranked[:limit])]
