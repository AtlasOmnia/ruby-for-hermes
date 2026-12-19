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
                       r'booked twice|two commitments at (?:the )?same time)\b')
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


def date_context(text):
    text = text.casefold()
    return bool(_DATE.search(text) or _DEADLINE.search(text) or _DENIED.search(text)
                or re.search(r"\b(?:start|launch|begin|open)\w*\b|\d+[/.-]\d+", text))


def scan_due(message, due, today=None):
    """Only the cited excerpt can establish a date, not the extracted summary."""
    text = ' '.join(message.casefold().replace('’', "'").split())
    if not due or _DENIED.search(text):
        return False
    at = datetime.fromisoformat(due)
    for clause in re.split(r'[.;!?\n]', text):
        if not re.search(r'\b(?:due|deadline|by|before|no later than)\b', clause):
            continue
        if not _DATE.search(clause) or not _when(clause, at, today):
            continue
        if 'T' in due and not _CLOCK.search(clause):
            continue
        if re.search(r'\b(?:starts?|launches?|begins?|opens?)\s+(?:on )?' + _DATE.pattern, clause):
            continue
        return True
    return False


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
            or record.get('status', 'confirmed') != 'confirmed' or record.get('cancelled')
            or record.get('tentative') or record.get('confirmed') is False):
        return None
    try:
        start, end = (datetime.fromisoformat(record[k]) for k in ('start', 'end'))
        if start.tzinfo and end.tzinfo and start < end:
            return start, end
    except (KeyError, TypeError, ValueError):
        return None
    return None


def _supported(text, item, records, conflict):
    span = _interval(item)
    if not span or not item.get('ref'):
        return False
    start, end = span
    # Accept generic wording or the actual event titles, not a new purpose
    # attached to unrelated busy time.
    purpose = re.search(r'\bfor (?:the )?(.+?)[.!?]*$', text)
    if purpose and not _DATE.match(purpose[1]) and not _CLOCK.match(purpose[1]):
        if not item.get('title') or item['title'].casefold() not in purpose[1]:
            return False
    if not conflict:
        return _when(text, start, item.get('_today'))
    for other in records:
        if not other.get('ref') or other['ref'] == item['ref'] or other.get('lane') != item.get('lane'):
            continue
        if item.get('event_id') and item['event_id'] == other.get('event_id'):
            continue
        pair = _interval(other)
        if pair and max(start, pair[0]) < min(end, pair[1]):
            overlap = max(start, pair[0]).astimezone(start.tzinfo)
            if purpose and (not other.get('title') or other['title'].casefold() not in purpose[1]):
                continue
            if _when(text, overlap, item.get('_today')):
                return True
    return False


def refusal(text, item, records):
    text = ' '.join(text.casefold().replace('’', "'").split())
    conflict = bool(_CONFLICT.search(text))
    if (conflict or _RESERVED.search(text)) and not _supported(text, item, records, conflict):
        return 'unconfirmed_conflict' if conflict else 'unconfirmed_reservation'
    if _DEADLINE.search(text) and not _DENIED.search(text):
        due = item.get('due') or item.get('next_due')
        if item.get('source') == 'dream_connect' or not due:
            return 'unconfirmed_deadline'
        try:
            at = datetime.fromisoformat(due)
        except (ValueError, TypeError):
            return 'unconfirmed_deadline'
        if not _when(text.split('—')[0], at, item.get('_today')):
            return 'unconfirmed_deadline'
    return None
