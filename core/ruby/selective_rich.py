"""One-shot, pre-linked synthetic fixtures only. Not a collector, sender or live API.

Input is one target and a list of other records, each with an attached fixture
title. No linking by prose, no cross-snapshot cache, no implicit model route.
"""
from datetime import datetime, timezone

from . import secrets, selective_identity, selective_judge
from .selective_replay import Replay


def _split(row, now):
    if type(row) is not dict or len(row) != 12 or 'title' not in row:
        return None
    record = row.copy()
    title = record.pop('title')
    if (not selective_identity.valid(record, now) or type(title) is not str
            or not 1 <= len(title) <= 180 or not title.strip() or not title.isprintable()
            or any(c in title for c in '<>') or secrets.contains(title)):
        return None
    return record, title


def _prepare(now, target, evidence, representation):
    if representation not in ('typed', 'title', 'both') or type(evidence) is not list or len(evidence) > 32:
        return None
    main = _split(target, now)
    if main is None:
        return None
    subject, title = main
    # Keep title and full record together. Never use slot number or time alone
    # to recover text, and never assume sorted order matches input order.
    records, titles = [], {}
    for row in evidence:
        item = _split(row, now)
        if item is None:
            return None
        rec, text = item
        records.append(rec)
        if not selective_identity.relevant(subject, rec, now):
            continue
        versions = titles.setdefault(rec['source'], {})
        bound = (rec['at'], rec['status'], text)
        if versions.setdefault(rec['revision'], bound) != bound:
            return None

    def describe(support):
        if representation == 'typed':
            return support
        result = []
        for entry in support:
            versions = titles.get(entry['source'])
            if not versions:
                return None
            # Replay rejects conflicting latest revisions and source identities.
            copy = dict(entry)
            at, status, text = versions[max(versions)]
            if (at, status) != (entry['at'], entry['status']):
                return None
            if representation == 'title':
                del copy['status']
            copy['title'] = text
            result.append(copy)
        return result

    def stamp(seconds):
        return datetime.fromtimestamp(seconds, timezone.utc).isoformat()

    event = subject['source'] == 'calendar'
    record = dict(source=subject['source'], lane='personal', title=title,
                  ref=('cal' if event else subject['source']) + ':1',
                  fetched_at=stamp(subject['observed']))
    if event:
        record.update(start=stamp(subject['at']), all_day=False, busy=True)
    else:
        record.update(due=stamp(subject['at']), due_has_time=True, overdue=subject['at'] < now)
    replay = Replay()
    prepared = selective_judge._prepare(replay, now, record, subject, records, describe)
    if prepared is None:
        return None
    return replay, record, prepared


def render(now, target, evidence, *, representation='title'):
    """Prepare messages for local inspection without any model or provider."""
    result = _prepare(now, target, evidence, representation)
    if result is None:
        return None
    _, _, (_, built) = result
    return built.messages
