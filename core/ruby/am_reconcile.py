"""Conservative wording for requests with matching preparation evidence.

Only inspect the already selected model view. A match is a reason to check
status, never a completion signal, a change to a task, or permission to act.
"""
from __future__ import annotations

import re

from . import validate

GUIDANCE = ("Compare earlier requests with evidence of preparation for the same item. "
            "Do not assume it is still missing or complete. Distinguish a draft, work awaiting approval, "
            "and a reopened request. Confirm the remaining step instead of asking to start over.")

# Higher priority signals qualify weaker ones regardless of record order.
_SIGNALS = (
    (re.compile(r"\bre[- ]?opened\b|\b(?:needs?|requested) (?:changes|revisions|edits)\b"),
     "the request may have been reopened; confirm what changed"),
    (re.compile(r"\b(?:(?:awaiting|pending|needs?|waiting for|ready for|submitted for) "
                r"(?:\w+ ){0,2}(?:approval|sign[- ]?off)|approval pending)\b"),
     "confirm whether approval is still needed before proceeding"),
    (re.compile(r"\b(?:drafted|a draft|in draft|draft (?:ready|attached|available|saved|exists))\b|\bdraft$"),
     "a draft may already exist; confirm what still needs review"),
    (re.compile(r"\b(?:published|completed|finished|done|approved|cancelled|canceled|declined|resolved)\b"),
     "the request may already be settled; confirm whether anything remains"),
    (re.compile(r"\b(?:prepared|ready|created|assembled|written|built|already exists|put together)\b"),
     "a version may already be prepared; confirm what remains before starting over"),
)
_UNCERTAIN = re.compile(r"\?|\b(?:not|never|no|if|unless|once|when|isn't|wasn't|hasn't|haven't|should|will|be|"
                        r"please|could|would|must|need to|to create|to prepare|to draft)\b")
_REQUEST = re.compile(r"\b(?:prepare|create|draft|write|build|assemble|request(?:ed)?|need|still missing|"
                      r"please|re[- ]?opened)\b", re.I)
_WORD = re.compile(r"[^\W_]+")
_GENERIC = set("""the this that and for from with your our their have has was were been are all new
                  please need needs still already ready prepared prepare make created create draft drafted
                  request review approval awaiting pending reopened confirm today tomorrow yesterday""".split())


def _topics(text):
    # Require adjacent content words, not just a shared verb or a broad project name.
    words = _WORD.findall(text.casefold())
    return {a + " " + b for a, b in zip(words, words[1:])
            if 3 <= len(a) <= 32 and 3 <= len(b) <= 32 and a not in _GENERIC and b not in _GENERIC}


def _subject(text):
    # Only the noun pair immediately before a status can own it. A mention
    # earlier in the sentence (or a longer item's prefix) isn't enough.
    return _topics(" ".join(_WORD.findall(text)[-2:]))


def _signal(clause, heading):
    clause = " ".join(clause.casefold().replace("’", "'").split())
    # Negated approval is itself a pending-status clue, not negated preparation.
    clause = re.sub(r"\bnot (?:yet )?approved\b", "awaiting approval", clause)
    if _UNCERTAIN.search(clause):
        return None
    # Accept an affirmative predicate, optionally qualified by another status
    # ("drafted but awaiting approval"), not a keyword anywhere in the text.
    hits = [(m.start(), rank, m.end()) for rank, (pattern, _) in enumerate(_SIGNALS)
            if (m := pattern.search(clause))]
    if not hits:
        return None
    start, rank, end = min(hits)
    subject = re.sub(r"\b(?:(?:is|was|are|were|(?:has|have|had) (?:already |now )?been) (?:already |now )?|already |now )$",
                     "", clause[:start]).rstrip(" :,–—-")
    keys = _subject(subject) if subject else heading
    if not keys:
        return None
    tail = clause[end:].strip()
    if tail and not re.fullmatch(r"(?:for review|for edits|today|yesterday|now)", tail):
        qualifier = re.sub(r"^(?:,\s*|(?:but|and) )", "", tail)
        qualifier = re.sub(r"^(?:is|was|are|were) +", "", qualifier)
        for other, (pattern, _) in enumerate(_SIGNALS):
            if pattern.fullmatch(qualifier.removesuffix(" for edits")):
                rank = min(rank, other)
                break
        else:
            return None
    return rank, keys


def reconcile(refs, facts):
    """Index same-lane status clues by topic, then bind to visible item refs."""
    signals, topics, requests = {}, {}, set()

    def observe(lane, text, heading=(), *, want=False):
        found = set()
        for clause in re.split(r"[.!;\n]+", text):
            keys = _topics(clause)
            found.update(keys)
            signal = None if want else _signal(clause, heading)
            if want or (signal is None and _REQUEST.search(clause)):
                requests.update((lane, key) for key in keys or heading)
            if signal is not None:
                rank, owners = signal
                for key in owners:
                    pair = (lane, key)
                    signals[pair] = min(rank, signals.get(pair, rank))
        return found

    for ref, record in refs.items():
        if validate.template_only(record) or not isinstance(record.get("lane"), str):
            continue
        view = validate.model_view(record)
        lane = view["lane"]
        want = record.get("source") == "session_scan" and record.get("kind") == "want"
        keys, heading = set(), set()
        for field in ("subject", "title", "text"):
            if isinstance(view.get(field), str):
                keys.update(observe(lane, view[field], want=want))
                heading.update(_subject(view[field]))
        if view.get("due"):
            requests.update((lane, key) for key in keys)
        body_keys = set()
        for field in ("body", "notes", "description"):
            if isinstance(view.get(field), str):
                body_keys.update(observe(lane, view[field], heading, want=want))
        topics[ref] = (lane, keys | body_keys)
    for fact in facts:
        if isinstance(fact.get("lane"), str) and not validate.template_only(fact):
            observe(fact["lane"], str(fact.get("fact") or ""), _subject(str(fact.get("topic") or "")))
    conflicts = requests.intersection(signals)
    result = {}
    for ref, (lane, keys) in topics.items():
        hits = [(signals[lane, key], key) for key in keys if (lane, key) in conflicts]
        if hits:
            result[ref] = min(hits)
        elif refs[ref].get("source") == "session_scan" and refs[ref].get("kind") == "want":
            # An earlier request is not a current status report. Do not consult a
            # different lane to settle the question, even if the topic matches.
            result[ref] = (None, frozenset(keys))
    # Follow durable citations even if the scan was omitted for prompt budget.
    # Do not read hidden text or treat a missing completion as proof of work left.
    for ref, (lane, keys) in topics.items():
        record = refs[ref]
        if record.get("source") != "dream_connect" or ref in result:
            continue
        for parent in record.get("cited_refs") or ():
            if not isinstance(parent, str) or not parent.startswith("scan:"):
                continue
            if parent in topics and topics[parent][0] != lane:
                continue
            if parent in result and result[parent][0] is not None:
                result[ref] = result[parent]
                break
            if parent not in topics or parent in result:
                result[ref] = (None, frozenset(keys), record.get("text"))
    return result


def wording(text, ref, matches):
    """Replace the entire conflicting prose, including unsupported paraphrases.

    Never copy a subject, note or profile string into a message. Retain the
    matched topic only if it also appeared in the generated wording.
    """
    if ref not in matches:
        return text
    rank, topic, *suggestion = matches[ref]
    if (suggestion and text == suggestion[0] and re.fullmatch(r"Consider [^.!?;]{1,270}\.?", text, re.I)):
        return "If still needed: " + text
    if rank is None:
        # A want establishes intent only. Arbitrary generated prose cannot
        # establish current status, even when it avoids familiar status words.
        common = sorted(topic.intersection(_topics(text)))
        prefix = common[0].capitalize() + ": " if common else ""
        return prefix + "Confirm what's ready and what remains."
    line = _SIGNALS[rank][1]
    if topic in _topics(text):
        return f"{topic.capitalize()}: {line}."
    return line.capitalize() + "."