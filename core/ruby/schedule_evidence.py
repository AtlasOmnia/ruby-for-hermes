"""Evidence checks for scheduling language. Never promote proposals to events."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

_DAYS = 'monday tuesday wednesday thursday friday saturday sunday'.split()
_DATE = re.compile(r'\b(?:(?:next )?(?:' + '|'.join(_DAYS) + r')|today|tomorrow|\d{4}-\d\d-\d\d)\b')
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


_DAYPART = re.compile(r'\b(morning|afternoon|evening)\b')


def _when(text, at, today=None, *, has_time=True):
    if not has_time and (_CLOCK.search(text) or _DAYPART.search(text)):
        return False
    for part in _DAYPART.findall(text):
        if not {'morning': 5 <= at.hour < 12, 'afternoon': 12 <= at.hour < 18,
                'evening': 18 <= at.hour < 24}[part]:
            return False
    for token in _DATE.findall(text):
        if token.startswith('next '):
            if today is None or token[5:] != _DAYS[at.weekday()] or not 1 <= (at.date() - today).days <= 7:
                return False
        elif token in ('today', 'tomorrow'):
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
        return (_when(text, start, item.get('_today'))
                and _subject_matches(_RESERVED.sub(' ', text), item.get('title')))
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


_LINK = re.compile(r',(?:\s*(?:and|but|while|whereas|however)\b)?|—|\b(?:and|but|while|whereas|however)\b')
_OFFER = re.compile(r'—\s*(?:want to|would you like to|shall we|could we|should we)\b')
_GRAMMAR = set("a an the your you you're it it's this is are has have been already for on at by in of "
               "to must be today tomorrow morning afternoon evening".split())
_ACTIONS = {'renewal': 'renew', 'watering': 'water', 'mailing': 'mail', 'calling': 'call',
            'booking': 'book'}


def _subject_matches(claim, label, *, task=False):
    # Compare the whole residual subject, including identifiers. A shared
    # word (or an additional correct title) cannot license another name.
    def terms(value):
        if task:
            value = re.sub(r'\bpick up\b', 'pickup', value)
        words = re.findall(r"[\w']+", value)
        return [_ACTIONS.get(w, w) for w in words if w not in _GRAMMAR]

    subject = terms(_CLOCK.sub(' ', _DATE.sub(' ', claim)))
    if not subject or subject in (['slot'], ['time'], ['appointment'], ['event'], ['task']):
        return True  # unnamed claim, still requires the cited item's time
    target = terms((label or '').casefold().replace('’', "'"))
    if not task:
        return subject == target
    if target and target[0] in ('return', 'submit', 'send', 'review', 'give', 'water') and subject == target[1:]:
        return True  # e.g. Return item number 1 -> Item number 1
    return sorted(subject) == sorted(target)


def _deadline_matches(text, item, today):
    if item.get('source') == 'dream_connect':
        return False
    try:
        due = item.get('due') or item.get('next_due')
        at = datetime.fromisoformat(due)
    except (ValueError, TypeError):
        return False
    has_time = len(due) > 10 and item.get('due_has_time', True) is True
    if not _when(text, at, today, has_time=has_time):
        return False
    label = item.get('title') or item.get('text') or item.get('payee')
    # The separate absence gate checks negative inventory statements.
    if text in ('nothing is overdue', 'nothing is due'):
        return True
    if re.search(r'\boverdue\b', text) and item.get('overdue') is not True:
        return False
    subject = re.sub(r'^no rush:\s*', '', text)
    subject = re.sub(r'\bdue back\b', 'return', subject)
    subject = re.sub(r'\b(?:deadlines?|due|overdue)\b', ' ', subject)
    if item.get('source') == 'bills' and label == item.get('payee') and label:
        # A utility payee can be phrased as a bill; keep the entire name.
        bill = re.sub(r'\s+utility$', '', label, flags=re.I) + ' bill'
        if _subject_matches(subject, bill):
            return True
    return _subject_matches(subject, label, task=True)


def _deadline_supported(text, item, records, related_refs):
    today = item.get('_today')
    if _deadline_matches(text, item, today):
        return True
    from . import stated_deadline   # issue #30: a full date the cited item's own text gives as its deadline
    if stated_deadline.supports(text, item, today):
        return True
    # An unnamed backlog summary needs enough overdue tasks in this lane.
    summary = re.fullmatch(r'(an?|one|two|three|\d+) (?:overdue )?(?:chores?|tasks?)'
                           r'(?: in one list)?(?: are| have been)?(?: a week)?(?: overdue)?'
                           r'(?: for a week| needs attention)?(?:; they were due on (\d{4}-\d{2}-\d{2}))?', text)
    if summary and 'overdue' in text:
        count = summary[1]
        needed = int(count) if count.isdigit() else {'two': 2, 'three': 3}.get(count, 1)

        def qualifies(record):
            if (not record.get('ref') or record.get('overdue') is not True or record.get('source') == 'dream_connect'
                    or record.get('lane') != item.get('lane')):
                return False
            try:
                due = datetime.fromisoformat(record.get('due')).date()
            except (TypeError, ValueError):
                return False
            if 'a week' in text and (today is None or today - due != timedelta(days=7)):
                return False
            return not summary[2] or due.isoformat() == summary[2]

        return qualifies(item) and 0 < needed <= len({r['ref'] for r in records if qualifies(r)})
    # A shared predicate can name a second task only when explicitly cited.
    pair = re.fullmatch(r'(.+?) and (.+?) are (?:both )?(due .+)', text)
    if pair and related_refs:
        for other in records:
            if (other.get('ref') not in related_refs or other.get('ref') == item.get('ref')
                    or other.get('lane') != item.get('lane')):
                continue
            for first, second in ((item, other), (other, item)):
                if (_deadline_matches(f'{pair[1]} {pair[3]}', first, today)
                        and _deadline_matches(f'{pair[2]} {pair[3]}', second, today)):
                    return True
    return False


def _clauses(text):
    # Keep coordinated subjects together ("A and B are booked"). Split
    # at a link only between predicates, never just before a lone marker.
    def predicate(part):
        return _DEADLINE.search(part) or _RESERVED.search(part) or _DENIED.search(part) or _CONFLICT.search(part)

    def sentences():
        # A period can finish a clock, not the claim. Keep predicate-free
        # qualifiers with it, but never merge a new assertion or denial.
        pending = ''
        boundary = r'[!?\n]|\.(?=\s|$)|;(?!\s*they were due on\b|[^;.!?\n]*\blook open\b)'
        for fragment in re.split(boundary, text):
            part = fragment.strip()
            if not part:
                continue
            qualifier = re.sub(r'^(?:actually|correction|rather)\b[:, ]*', '', part)
            if (predicate(pending) and not predicate(part)
                    and (re.search(r'\d\s*[ap]\.m$', pending) or qualifier != part
                         or _DATE.match(part) or _CLOCK.match(part) or _DAYPART.match(part)
                         or re.match(r'(?:for|on|at|by)\b', part))):
                pending += ' ' + qualifier
            else:
                if pending:
                    yield pending
                pending = part
        if pending:
            yield pending

    for sentence in sentences():
        start = 0
        for link in _LINK.finditer(sentence):
            if predicate(sentence[start:link.start()]) and predicate(sentence[link.end():]):
                yield sentence[start:link.start()]
                start = link.end()
        yield sentence[start:]


def refusal(text, item, records, *, related_refs=()):
    text = text.casefold().replace('’', "'")
    for clause in _clauses(text):
        rule = _claim_refusal(' '.join(clause.split()), item, records, related_refs)
        if rule:
            return rule
    return None


def _has_verified_due(item) -> bool:
    if not isinstance(item, dict) or item.get('source') == 'dream_connect':
        return False
    due = item.get('due') or item.get('next_due')
    if due:
        try:
            datetime.fromisoformat(due)
            return True
        except (ValueError, TypeError):
            pass
    return False


def refusal_model_first(text, item, records, *, related_refs=()):
    """Model-first evidence check: keeps conflict, reservation, and undated-deadline refusals strict,
    but allows natural-language deadline prose when the cited item itself has a verified due date
    (contradicting days are still caught by ``am_dates.due_conflict``)."""
    text_low = text.casefold().replace('’', "'")
    for clause in _clauses(text_low):
        cl = ' '.join(clause.split())
        rule = _claim_refusal(cl, item, records, related_refs)
        if rule in ('unconfirmed_conflict', 'unconfirmed_reservation'):
            return rule
        if rule == 'unconfirmed_deadline':
            if not _has_verified_due(item):
                return rule
            # Still refuse an "overdue" claim when the item is not actually overdue.
            if re.search(r'\boverdue\b', cl) and item.get('overdue') is not True:
                return rule
    return None


def _claim_refusal(text, item, records, related_refs):
    if _CONFLICT.search(text):
        if not _supported(text, item, records, True):
            return 'unconfirmed_conflict'
        # Only the pair predicate (e.g. double booked) is accounted for.
        # A title may itself contain a deadline; still check the original.
    # Exempt only the non-assertive phrase, not other claims in the message.
    booking = re.sub(r"\b(?:want to|would you like to|shall we|could we|should we) set aside\b|"
                     r"\bnothing (?:is|has been) (?:booked|reserved|set aside)\b|"
                     r"\bnot (?:yet )?(?:booked|reserved|set aside)\b", '', _CONFLICT.sub(' ', text))
    if _RESERVED.search(booking) and not _supported(booking, item, records, False):
        return 'unconfirmed_reservation'
    deadline = _DENIED.sub(' ', text).strip()
    if _DEADLINE.search(deadline):
        # Exclude a suggestion's clock only when it contains no new claim.
        parts = _OFFER.split(deadline, maxsplit=1)
        if len(parts) == 2 and not _DEADLINE.search(parts[1]):
            deadline = parts[0].strip()
        if not _deadline_supported(deadline, item, records, related_refs):
            return 'unconfirmed_deadline'
    return None