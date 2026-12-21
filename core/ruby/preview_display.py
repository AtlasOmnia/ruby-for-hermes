"""Safe user-facing text for an authorized PreviewCycle result (shadow, synthetic).

Use ``PreviewCycle.display()``: it rechecks the tick's authority and passes only
current, authorized, accepted ready candidates here. ``render`` is pure and
writes nothing. Output is controlled wording only: fixed phrases, the topic's
generic preparation template and brief lines that match the structured
briefing's catalog grammar exactly. Anything else is dropped for the generic
fallback, never echoed. No record, receipt, account, profile or hotel
identifier, revision, digest or context is ever rendered.
"""
from datetime import datetime, timezone
import re

from . import preview_facts
from .preview_cycle import _PREP

MAX_ITEMS = 8
NOTHING = 'Ruby preview: nothing to show right now.'
HEADER = 'Ruby preview (shadow practice; nothing was sent)'

_TITLES = {'refund': 'Refund follow-up', 'travel': 'Trip', 'subscription': 'Subscription renewal',
           'meeting': 'Meeting', 'warranty': 'Warranty', 'family': 'Family event',
           'price': 'Price adjustment', 'work': 'Work task', 'savings': 'Savings'}
_ORIGINS = {'community': 'Found by an installed watch.', 'personal': "Found in Ruby's own records."}
_FALLBACK = {None: 'No checked details are attached; general preparation only.',
             'no_facts': 'No current checked details; general preparation only.',
             'conflict': 'Checked details disagreed, so none are shown; general preparation only.',
             'none_selected': 'No details were chosen; general preparation only.'}
_UNAVAILABLE = 'Checked details are unavailable; general preparation only.'
_SOURCE_TEXT = dict(preview_facts._SOURCE_TEXT)
_MONEY = '(?:%s) [0-9]{1,3}(?:,[0-9]{3})*\\.[0-9]{2}' % '|'.join(preview_facts._UNITS)


def _grammar(kind, shape):
    if shape == preview_facts._AMOUNT:
        return _MONEY
    if shape == preview_facts._DATE:
        return '[0-9]{4}-[0-9]{2}-[0-9]{2} UTC \\((?:passed|within 1 day|in 1 day|in [0-9]{1,6} days)\\)'
    if shape == preview_facts._COUNT:
        return '[0-9]{1,4}'
    if shape == preview_facts._STATUS:
        return '(?:%s)' % '|'.join(s.replace('_', ' ') for s in preview_facts._STATUSES[kind])
    return _MONEY + (' (?:more|less) than the prior bill' if kind == 'renewal_change' else '')


# Controlled label -> exact value grammar; the origin is checked separately.
_LINES = {label: re.compile('(%s) \\(([a-z ]{1,120})\\)\\.' % _grammar(kind, shape))
          for kind, (shape, label, _) in preview_facts._KINDS.items()}
_STATUSES = ('selected', 'critical_only', 'none_selected', 'router_error', 'router_malformed',
             'no_facts', 'conflict', 'malformed', 'unsupported_topic')


def _plural(n, word):
    return f'{n} {word}' + ('' if n == 1 else 's')


def _when(stamp, now, zone):
    local = datetime.fromtimestamp(stamp, zone)
    text = local.strftime('%a %b %d, %H:%M ') + (local.tzname() or 'UTC')
    days = (stamp - now) // 86400
    if stamp < now:
        return text + ' (passed)'
    return text + (' (within 1 day)' if days < 1 else f' (in {_plural(days, "day")})')


def _controlled(line):
    """A brief line in the exact catalog grammar, or None."""
    if type(line) is not dict or type(line.get('text')) is not str:
        return None
    label, _, rest = line['text'].partition(': ')
    match = _LINES[label].fullmatch(rest) if label in _LINES else None
    if not match:
        return None
    parts = match.group(2).split(' and ')
    if parts != sorted(set(parts)) or not set(parts) <= set(_SOURCE_TEXT.values()):
        return None
    return line['text']


def _details(topic, brief, now, zone):
    """-> (fact lines, notes). Any deviation yields the generic fallback."""
    if brief is None:
        return [], [_FALLBACK[None]]
    if type(brief) is not dict or brief.get('status') not in _STATUSES:
        return [], [_UNAVAILABLE]
    lines = brief.get('lines')
    texts = [_controlled(l) for l in lines] if type(lines) is list else [None]
    expected = '\n'.join([t for t in texts if t] + [_PREP[topic]])
    if (None in texts or len(texts) > preview_facts.MAX_FACTS or brief.get('text') != expected
            or bool(texts) == bool(brief.get('fallback'))):
        return [], [_UNAVAILABLE]
    notes = []
    if not texts:
        notes.append(_FALLBACK.get(brief['status'], _UNAVAILABLE))
    else:
        cited = brief.get('cited')
        sources = set()
        latest = None
        if type(cited) is list:
            for c in cited:
                if type(c) is dict and c.get('source') in _SOURCE_TEXT and type(c.get('observed')) is int:
                    sources.add(_SOURCE_TEXT[c['source']])
                    latest = max(latest or 0, c['observed'])
        if latest is None or not 0 <= now - latest <= 86400:
            return [], [_UNAVAILABLE]
        local = datetime.fromtimestamp(latest, zone)
        notes.append(f"Checked against {' and '.join(sorted(sources))} at "
                     f"{local.strftime('%a %b %d, %H:%M')} {local.tzname() or 'UTC'}, on this device.")
        if brief.get('ordered_by') == 'router':
            notes.append('Details ordered by the local assistant on this device.')
        elif brief['status'] in ('router_error', 'router_malformed'):
            notes.append('Local ordering was unavailable; standard order used.')
    excluded = brief.get('excluded')
    if type(excluded) is dict and all(type(v) is int and 0 < v <= 99 for v in excluded.values()):
        if excluded.get('stale'):
            notes.append(_plural(excluded['stale'], 'outdated detail') + ' left out.')
        if excluded.get('conflict'):
            notes.append(_plural(excluded['conflict'], 'conflicting detail') + ' left out.')
        hidden = excluded.get('wrong_source', 0) + excluded.get('not_cleared', 0)
        if hidden:
            notes.append(_plural(hidden, 'detail') + ' not cleared for this topic left out.')
    return texts, notes


def render(items, *, now, zone=timezone.utc, waiting=0):
    """Pure: text for ``items``, a list of (candidate, origin) pairs, at tick second ``now``.

    ``origin`` is 'community', 'personal' or None. ``waiting`` counts items that
    still need receipt acceptance; only that count is shown for them.
    """
    if type(now) is not int or type(waiting) is not int or waiting < 0 or type(items) is not list:
        return NOTHING
    out = []
    for candidate, origin in items:
        if type(candidate) is not dict or candidate.get('topic') not in _PREP:
            continue
        topic = candidate['topic']
        title = _TITLES[topic]
        due = candidate.get('due')
        heading = f'{len(out) + 1}. {title}'
        if type(due) is int and 0 <= due <= 253402300799:
            heading += ' - needs attention by ' + _when(due, now, zone)
        lines, notes = _details(topic, candidate.get('brief'), now, zone)
        block = [heading] + ['   ' + t for t in lines] + ['   Next step: ' + _PREP[topic]]
        if origin in _ORIGINS:
            notes.append(_ORIGINS[origin])
        block += ['   ' + n for n in notes]
        out.append(block)
        if len(out) == MAX_ITEMS:
            break
    if not out and not waiting:
        return NOTHING
    text = [f'{HEADER}: {_plural(len(out), "item")} ready.']
    if waiting:
        text.append(f'{_plural(waiting, "item")} waiting for your confirmation before details are shown.')
    for block in out:
        text += block
    shown = len([c for c, _ in items if type(c) is dict and c.get('topic') in _PREP])
    if shown > len(out):
        text.append(f'{shown - len(out)} more not shown.')
    return '\n'.join(text)
