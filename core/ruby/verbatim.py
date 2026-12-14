"""Verbatim guard (spec §4, §11): persisted items must be the model's paraphrase, never copied source text.

Applied in code before any write of model output (session-scan candidates, session- and memory-derived
learned facts). The prompt also asks for "your own words"; this module is what enforces it.

Both sides are normalized the same way (casefold, punctuation -> space, whitespace collapsed) and split into
word tokens. A *run* is a contiguous sequence of tokens that appears, in order, in both the item and one source
text. An item is **verbatim** when, against any single source text in the batch:

1. it shares a run of at least ``MIN_RUN_WORDS`` tokens, or
2. it shares a run whose normalized text is at least ``MIN_RUN_CHARS`` characters long, or
3. at least ``MAX_COVERAGE`` of its tokens lie inside shared runs that are "substantial" — at least
   ``COVERAGE_RUN_WORDS`` tokens, or a run (even one token) of at least ``COVERAGE_RUN_CHARS`` characters
   (catches a copied long unique token such as an id or a code).

Short overlaps — a proper noun, an amount, a two-word phrase — are not substantial runs, so items such as
"Wants a used car for <Name>, budget 9000" pass. Matching is token-aligned (a run never starts mid-word).
"""
from __future__ import annotations

import re

MIN_RUN_WORDS = 8
MIN_RUN_CHARS = 40
MAX_COVERAGE = 0.6
COVERAGE_RUN_WORDS = 3
COVERAGE_RUN_CHARS = 16

_PUNCT = re.compile(r"[^\w\s]|_")

RESTATE_INSTRUCTION = (
    "These items copied the source text. Restate each one in your own words, no quotes: one short neutral "
    "sentence that keeps the meaning, names and dates but copies no phrase from the source. Keep the same "
    "reference field. Same JSON schema; reply with JSON only."
)


def tokens(text: str | None) -> list[str]:
    return _PUNCT.sub(" ", (text or "").casefold()).split()


def _run_chars(toks: list[str], end: int, length: int) -> int:
    seg = toks[end - length + 1:end + 1]
    return sum(len(t) for t in seg) + len(seg) - 1


def _against(item: list[str], src: list[str]) -> bool:
    if not item or not src:
        return False
    where: dict[str, list[int]] = {}
    for j, t in enumerate(src):
        where.setdefault(t, []).append(j)
    covered = [False] * len(item)
    prev: dict[int, int] = {}
    for i, t in enumerate(item):
        cur: dict[int, int] = {}
        for j in where.get(t, ()):
            length = prev.get(j - 1, 0) + 1
            cur[j] = length
            chars = _run_chars(item, i, length)
            if length >= MIN_RUN_WORDS or chars >= MIN_RUN_CHARS:
                return True
            if length >= COVERAGE_RUN_WORDS or chars >= COVERAGE_RUN_CHARS:
                for k in range(i - length + 1, i + 1):
                    covered[k] = True
        prev = cur
    return sum(covered) / len(item) >= MAX_COVERAGE


def is_verbatim(text: str, sources) -> bool:
    """True when ``text`` copies any one of ``sources`` under the rules above."""
    item = tokens(text)
    return any(_against(item, tokens(s)) for s in sources)


def split(items: list[dict], key: str, sources) -> tuple[list[dict], list[dict]]:
    """Partition model items into (kept, copied) by ``item[key]``."""
    srcs = [tokens(s) for s in sources]
    kept, copied = [], []
    for it in items:
        toks = tokens(it[key])
        (copied if any(_against(toks, s) for s in srcs) else kept).append(it)
    return kept, copied
