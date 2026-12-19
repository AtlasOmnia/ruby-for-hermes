"""Evidence checks for scheduling language. Never promote proposals to events."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

_DAYS = 'monday tuesday wednesday thursday friday saturday sunday'.split()
_DATE = re.compile(r'\b(?:' + '|'.join(_DAYS) + r'|today|tomorrow|\d{4}-\d\d-\d\d)\b')
_CLOCK = re.compile(r'\b(\d{1,2})(?::(\d\d))?\s*([ap]\.?m\.?)\b|\b(\d\d:\d\d)\b')
_DENIED = re.compile(r"\b(?:no|without|not|never|isn't|isnt|unknown|unconfirmed|unspecified|no fixed)\s+"
                     r"(?:a |any |hard |firm |specific |set )?(?:due|deadline|time limit)\b|"
                     r"\bdeadline (?:is )?(?:unknown|unset|not set|tbd)\b")
_DEADLINE = re.compile(r'\b(?:deadline[s]?|due(?! to\b)|overdue|must (?:be )?.{0,40}\bby)\b')
_CONFLICT = re.compile(r'\b(?:double[- ]?book(?:ed|ing)|overlaps?|overlapping|conflicts?|clash(?:es)?|'
                       r'booked twice|(?:two|2) (?:commitments|meetings|appointments|events) '
                       r'(?:scheduled |booked )?at (?:the )?same time)\b')
_RESERVED = re.compile(r'\b(?:reserved|booked|blocked (?:off|out)|locked in|on your calendar|'
                       r'confirmed (?:slot|booking|reservation)|reservation|scheduled for|set aside)\b')


def _when(text, at, today=None):
    for token in _DATE.findall(text):
        if token in ('today', 'tomorrow'):
            if today is not None and at.date() != today + timedelta(days=int(token == 'tomorrow')):
                return False
        elif token not in (_DAYS[at.weekday()], at.date().isoformat()):
            return False
    for h, m, suffix, hhmm in _CLOCK.findall(text):
        if not hhmm:
            if not 1 <= int(h) <= 12:
                return False
            hour = int(h) % 12 + (12 if suffix.startswith('p') else 0)
            hhmm = f'{hour:02d}:{m or "00"}'
        if hhmm != at.strftime('%H:%M'):
            return False
    return True


def candidate_due(row):
    # Older scan rows have no proof, and Connect dates are suggestions only.
    if row['source'] == 'dream_connect':
        return None
    if row['source'] != 'session_scan' or not row['due']:
        return row['due']
    try:
        if json.loads(row['payload'] or '{}').get('confirmed_due') == row['due']:
            return row['due']
    except (TypeError, ValueError, AttributeError):
        return None
    return None


def _interval(record):
    if (record.get('source') != 'calendar' or record.get('busy') is not True or record.get('all_day')
            or not (record.get('status') == 'confirmed' or record.get('confirmed') is True)
            or ('status' in record and record['status'] != 'confirmed')
            or ('confirmed' in record and record['confirmed'] is not True)
            or record.get('cancelled') or record.get('canceled') or record.get('tentative')):
        return None
    try:
        start, end = (datetime.fromisoformat(record[k]) for k in ('start', 'end'))
        if start.tzinfo and end.tzinfo and start < end:
            return start, end
    except (KeyError, TypeError, ValueError):
        return None
    return None


# After removing times and the conflict wording, only generic scheduling
# language or the two event titles may describe the pair.
_GENERIC = re.compile(r"\b(?:you(?:'re)?|your|have|are|is|there|a|an|the|these|those|both|two|2|"
                      r"and|with|between|for|on|at|from|in|calendar|schedule|scheduling|already|starting|starts?|"
                      r"there's|you've|got|scheduled|same|this|morning|afternoon|evening|"
                      r"slots?|events?|meetings?|appointments?|commitments?|times?|bookings?)\b")


def _pair_matches(text, first, second):
    def generic(words):
        words = _CONFLICT.sub(' ', _CLOCK.sub(' ', _DATE.sub(' ', words)))
        return not re.search(r'\w', _GENERIC.sub(' ', words))

    # Separate a trailing offer to help from the assertion it follows.
    text = re.sub(r'[.!?]\s*(?:want to|would you like to|should we) '
                  r'(?:reschedule|move) (?:one|one of them)\?$', '', text)
    if generic(text):
        return True
    titles = [(r.get('title') or '').casefold().replace('’', "'").strip() for r in (first, second)]
    for title in sorted(titles, key=len, reverse=True):
        if not title:
            return False
        text, count = re.subn(r'(?<!\w)' + re.escape(title) + r'(?!\w)', ' ', text, count=1)
        if not count:
            return False
    return generic(text)


def _supported(text, item, records, conflict):
    span = _interval(item)
    if not span or not item.get('ref'):
        return False
    start, end = span
    if not conflict:
        purpose = re.search(r'\bfor (?:the )?(.+?)[.!?]*$', text)
        if purpose and not _DATE.match(purpose[1]) and not _CLOCK.match(purpose[1]):
            if not item.get('title') or item['title'].casefold() not in purpose[1]:
                return False
        return _when(text, start, item.get('_today'))
    for other in records:
        if not other.get('ref') or other['ref'] == item['ref'] or other.get('lane') != item.get('lane'):
            continue
        if item.get('event_id') and item['event_id'] == other.get('event_id'):
            continue
        pair = _interval(other)
        if pair and max(start, pair[0]) < min(end, pair[1]):
            overlap = max(start, pair[0]).astimezone(start.tzinfo)
            if not _pair_matches(text, item, other):
                continue
            if _when(text, overlap, item.get('_today')):
                return True
    return False


def refusal(text, item, records):
    text = ' '.join(text.casefold().replace('’', "'").split())
    conflict = bool(_CONFLICT.search(text))
    # Exempt only the non-assertive phrase, not other claims in the message.
    booking = re.sub(r"\b(?:want to|would you like to|shall we|could we|should we) set aside\b|"
                     r"\bnothing (?:is|has been) (?:booked|reserved|set aside)\b|"
                     r"\bnot (?:yet )?(?:booked|reserved|set aside)\b", '', text)
    if (conflict or _RESERVED.search(booking)) and not _supported(text, item, records, conflict):
        return 'unconfirmed_conflict' if conflict else 'unconfirmed_reservation'
    if _DEADLINE.search(text) and not _DENIED.search(text):
        due = item.get('due') or item.get('next_due')
        if item.get('source') == 'dream_connect' or not due:
            return 'unconfirmed_deadline'
        try:
            at = datetime.fromisoformat(due)
        except (ValueError, TypeError):
            return 'unconfirmed_deadline'
        deadline = re.split(r'—\s*(?:want to|would you like to|shall we|could we|should we)\b', text, maxsplit=1)[0]
        if not _when(deadline, at, item.get('_today')):
            return 'unconfirmed_deadline'
    return None
