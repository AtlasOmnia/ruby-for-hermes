"""Pure, deterministic decision details for preview prep. No calls, no I/O.

Attach to a decision the selector already cited only lines that are already
screened and explicitly labelled as its owner, date, missing information or a
basic fact (cost, options, limits). Never edits, merges or paraphrases a line.
A detail belongs to a decision when it follows it in the same document (no
filtered line or other decision in between, short window), or, outside every
decision block, when it shares a content word with exactly one decision line.
A labelled key naming a subject must name the decision's subject: in a block every
key word must appear in the decision line (a missing marker must share one), and a
late detail's key words, or all its words when the key is bare, must appear there.
Ambiguous links and repeated owners or dates for one decision are dropped, and no
date detail is added when the decision line or a selected non-decision line already
states a date (a second date would be an unmarked conflict).
"""
import re

_WINDOW = 4  # lines after a decision that can hold its details
_DECISION = re.compile(r'^\W*(?:open |pending |key )?(?:decisions?|decide|to decide)\b', re.I)
_KINDS = (
    ('owner', re.compile(r'\b(?:owners?|lead|assignee|assigned to|responsible|point person)\b', re.I)),
    ('date', re.compile(r'\b(?:due|deadline|date|when|timing)\b', re.I)),
    ('missing', re.compile(r'\b(?:open questions?|missing|unknowns?|blockers?|pending)\b', re.I)),
    ('fact', re.compile(r'\b(?:cost|budget|price|quote|options?|constraints?|capacity|limits?)\b', re.I)),
)
_SINGLE = ('owner', 'date')  # two of these for one decision is a conflict
_ABSENT = re.compile(r'\b(?:tbd|tbc|unknown|unconfirmed|unassigned|not (?:yet )?(?:known|decided|'
                     r'confirmed|chosen|assigned|available|set))\b', re.I)
_WORD = re.compile(r'[a-z]{4,}')
_DATED = re.compile(
    r'\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|'
    r'sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|'
    r'mon|tues?|wed|thu(?:rs?)?|fri|sat|sun|(?:mon|tues|wednes|thurs|fri|satur|sun)day|'
    r'today|tonight|tomorrow|yesterday|noon|midnight|eod|eow|\d{1,2}(?:st|nd|rd|th))\b|'
    r'\b\d{1,4}[/.-]\d{1,2}(?:[/.-]\d{2,4})?\b', re.I)
_STOP = frozenset((
    'that this with from have will what which when where their there about into onto than then '
    'them they were been being also only just over under after before while each other more most '
    'some such very much many need needs needed still should would could does done make made take '
    'item items note notes line lines meeting agenda team today tomorrow week month '
    # label and marker words carry no topic
    'owner owners lead assignee assigned responsible person point date timing question questions '
    'missing unknown unknowns blocker blockers pending cost budget price quote option options '
    'constraint constraints capacity limit limits decision decisions decide unconfirmed unassigned '
    'known decided confirmed chosen available').split())


def _words(line):
    out = set()
    for word in _WORD.findall(line.lower()):
        if word.endswith('s') and len(word) > 4:
            word = word[:-1]
        if word not in _STOP:
            out.add(word)
    return out


def _label(line):
    """(kind, key words) for an explicit label in a short key before the first colon."""
    key, colon, value = line.partition(':')
    if colon and len(key) <= 40 and re.search(r'\w', value):
        for name, pattern in _KINDS:
            if pattern.search(key):
                return name, _words(key)
    return None, (_words(key) if colon and len(key) <= 40 else set())


def kind(line):
    """Explicit label in a short key before the first colon, else a missing-value marker."""
    name, _ = _label(line)
    return name or ('missing' if _ABSENT.search(line) else None)


def link(lines, safe, spans, decisions, cited=()):
    """lines: every normalized original line (global order, filtered ones too);
    safe: numbers allowed to the selector; spans: (first, last) per document;
    decisions: numbers the selector cited as decisions; cited: every number it cited.
    Returns {decision: [numbers]}."""
    marks = {n for n in range(1, len(lines) + 1) if _DECISION.match(lines[n - 1])} | set(decisions)
    topic = {d: _words(lines[d - 1]) for d in marks}
    owner = {}
    for first, last in spans:
        for d in range(first, last + 1):
            if d in marks:
                for n in range(d + 1, min(last, d + _WINDOW) + 1):
                    if n in marks or n not in safe:
                        break
                    owner[n] = d
    found = {d: [] for d in decisions}
    for n in sorted(safe):
        label = None if n in marks else kind(lines[n - 1])
        if label is None:
            continue
        words = _words(lines[n - 1])
        hits = {d for d in marks if words & topic[d]}
        named, subject = _label(lines[n - 1])
        if n in owner:
            target = owner[n] if not hits - {owner[n]} else None
            if target is not None and subject and not (
                    subject <= topic[target] if named else subject & topic[target]):
                target = None
        else:
            target = hits.pop() if len(hits) == 1 else None
            if target is not None and not (subject or words) <= topic[target]:
                target = None
        if target in found:
            found[target].append((label, n))
    others = any(_DATED.search(lines[n - 1]) for n in set(cited) - set(decisions))
    out = {}
    for d, items in found.items():
        labels = [label for label, _ in items]
        dated = others or _DATED.search(lines[d - 1])
        out[d] = [n for label, n in items if label not in _SINGLE or labels.count(label) == 1
                  if not (label == 'date' and dated)]
    return out
