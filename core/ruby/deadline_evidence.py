"""Session scan evidence: a date must qualify the cited obligation itself."""
from __future__ import annotations

import re
from datetime import datetime

from . import schedule_evidence as schedule

_MONTHS = 'january february march april may june july august september october november december'.split()
_MONTH = '(?:' + '|'.join(_MONTHS + [m[:3] for m in _MONTHS] + ['sept']) + r')\.?'
_DAY = r'(\d{1,2})(?:st|nd|rd|th)?'
_NAMED = re.compile(rf'\b(?:({_MONTH})\s+{_DAY}|{_DAY}\s+({_MONTH}))(?:,?\s+(\d{{4}}))?\b')
_MARKER = re.compile(r'\b(?:due|deadline|by|before|no later than)\b')
_BREAK = re.compile(r'[;!?\n]|\.(?=\s|$)|,(?!\s*\d{4}-)|\b(?:and|but|while|whereas|however)\b')
_NEGATIVE = re.compile(r"\b(?:no(?! later than)|not|never|without|isn't|isnt|unknown|unconfirmed|"
                       r"unspecified|unset|tbd|cancelled|canceled)\b")
_START = re.compile(r'\b(?:start|launch|begin|open)\w*\b')
_FILLER = set('a an the my your our their this that i we you it is are be has have must need needs '
              'to for of on in at please send submit give provide review finish complete deliver '
              'due deadline by before no later than today tomorrow'.split())


def date_context(text):
    text = text.casefold()
    return bool(schedule._DATE.search(text) or _NAMED.search(text) or _START.search(text)
                or re.search(r'\b(?:due|overdue|deadlines?|time limit)\b|\d+[/.-]\d+', text))


def _subject(text):
    terms = re.findall(r'[^\W\d_]+', schedule._DATE.sub(' ', text))
    words = set(terms) - _FILLER
    # "Newsletter feedback" and "feedback on the newsletter" have the
    # same head, whereas "newsletter" alone names a different deliverable.
    head = None
    for term in terms:
        if head and term in ('on', 'for', 'of', 'about'):
            break
        if term in words:
            head = term
    return words, head


def scan_due(message, due, today=None, *, item_text):
    """Use the summary only to identify the obligation, never to supply a date."""
    if not due:
        return False
    at = datetime.fromisoformat(due)

    def iso(match):
        first, day, other_day, last, year = match.groups()
        month = next(i for i, name in enumerate(_MONTHS, 1) if name.startswith((first or last)[:3]))
        return f'{int(year or at.year):04}-{month:02}-{int(day or other_day):02}'

    # Resolve written dates before splitting on punctuation inside e.g. Nov. 27, 2026.
    text = _NAMED.sub(iso, message.casefold().replace('’', "'"))
    target, target_head = _subject(_NAMED.sub(iso, item_text.casefold()))
    for part in _BREAK.split(text):
        clause = ' '.join(part.split())
        marker = _MARKER.search(clause)
        if not marker or _NEGATIVE.search(clause) or re.search(r'\bdue to\b', clause):
            continue
        if re.search(_START.pattern + r'\s+(?:on |by |before )?' + schedule._DATE.pattern, clause):
            continue
        if not schedule._DATE.search(clause) or not schedule._when(clause, at, today):
            continue
        if today is None and re.search(r'\b(?:today|tomorrow)\b', clause):
            continue
        if 'T' in due and not schedule._CLOCK.search(clause):
            continue
        # Ignore incidental words after the date. Also handle "deadline for X is Friday".
        subject = clause[:marker.start()]
        rest = clause[marker.end():].strip()
        if rest.startswith('for '):
            subject = schedule._DATE.split(rest, 1)[0]
        words, head = _subject(subject)
        if head and head == target_head and (words <= target or target <= words):
            return True
    return False
