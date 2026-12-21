"""Trusted structured briefing for PreviewCycle (opt-in via ``briefing=router``).

Facts reach this module only as ``Record.facts`` from the trusted host snapshot,
after PreviewCycle authorized the record (profile, account, revision, topic,
verified and fresh). A package, document or material line cannot supply or
attest a fact, and a Fact carries no 'verified' flag of its own.

Deterministic, not intelligence: shape validation, topic disclosure allowlists,
source and freshness checks, deduplication, conflict rejection, derived
differences, critical-fact protection, caps and the controlled wording. The
router's only role is to order local IDs ('f1', ...) it is shown with their
catalog kind; it never sees values, sources, record IDs, accounts or text.
Any router failure or malformed answer falls back to catalog order. This module
never calls the router itself while building a brief: ``selection`` builds the
request, PreviewCycle sends it via ``route`` outside its writer transaction, and
``brief`` applies the returned (status, order) as data.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import json

MAX_FACTS = 4        # rendered fact lines, excluding the generic template
MAX_INPUT = 16       # facts considered per record; more is malformed
MAX_CHARS = 700      # whole brief text, including the template
_DAY = 86400
_UNITS = ('USD', 'EUR', 'GBP', 'CAD', 'AUD')
_AMOUNT, _DATE, _COUNT, _STATUS, _DELTA = 'amount', 'date', 'count', 'status', 'delta'

# kind: (value type, controlled label, critical)
_KINDS = {
    'amount_due': (_AMOUNT, 'Amount due', True),
    'credit_pending': (_AMOUNT, 'Credit outstanding', True),
    'renewal_amount': (_AMOUNT, 'Renewal charge', True),
    'prior_amount': (_AMOUNT, 'Prior bill', False),
    'price_paid': (_AMOUNT, 'Price paid', False),
    'current_price': (_AMOUNT, 'Current price', False),
    'due_date': (_DATE, 'Due', True),
    'cutoff_date': (_DATE, 'Cancellation or return cutoff', True),
    'renewal_date': (_DATE, 'Renews', True),
    'coverage_end': (_DATE, 'Coverage ends', True),
    'event_date': (_DATE, 'Scheduled', False),
    'checkin_date': (_DATE, 'Check-in', False),
    'nights': (_COUNT, 'Nights', False),
    'attendees': (_COUNT, 'Attendees', False),
    'open_items': (_COUNT, 'Open agenda items', False),
    'refund_status': (_STATUS, 'Refund status', False),
    'reservation_status': (_STATUS, 'Reservation status', False),
    'claim_status': (_STATUS, 'Claim status', False),
    'rsvp_status': (_STATUS, 'Reply status', False),
    'agenda_status': (_STATUS, 'Agenda status', False),
    # Derived deterministically from two validated facts of the same record.
    'renewal_change': (_DELTA, 'Renewal change', True),
    'price_difference': (_DELTA, 'Price drop since purchase', True),
}
_STATUSES = {
    'refund_status': ('requested', 'received', 'issued', 'denied'),
    'reservation_status': ('confirmed', 'waitlisted', 'cancelled'),
    'claim_status': ('not_filed', 'filed', 'approved', 'denied'),
    'rsvp_status': ('pending', 'accepted', 'declined'),
    'agenda_status': ('draft', 'final'),
}
# topic: (authorized origins, disclosure-cleared kinds in catalog order)
_TOPICS = {
    'refund': (('returns', 'purchases', 'billing'),
               ('credit_pending', 'refund_status', 'due_date', 'cutoff_date')),
    'travel': (('reservations',),
               ('checkin_date', 'cutoff_date', 'nights', 'amount_due', 'reservation_status')),
    'subscription': (('billing',), ('renewal_date', 'renewal_amount', 'prior_amount', 'cutoff_date')),
    'meeting': (('calendar', 'documents'), ('event_date', 'attendees', 'open_items', 'agenda_status')),
    'warranty': (('warranties', 'purchases'), ('coverage_end', 'claim_status', 'price_paid')),
    'family': (('family_calendar', 'calendar'), ('event_date', 'attendees', 'rsvp_status')),
    'price': (('prices', 'purchases'), ('price_paid', 'current_price', 'cutoff_date')),
}
_DERIVED = {'subscription': ('renewal_change', 'renewal_amount', 'prior_amount'),
            'price': ('price_difference', 'price_paid', 'current_price')}
_SOURCE_TEXT = {'returns': 'return record', 'purchases': 'purchase record', 'billing': 'billing record',
                'reservations': 'reservation record', 'calendar': 'calendar record',
                'documents': 'document record', 'warranties': 'warranty record',
                'family_calendar': 'family calendar record', 'prices': 'price record'}
_REQUEST = ('Order the fact references by usefulness for preparing this topic. Return only JSON '
            'with "order": an array of the given references, most useful first, each at most once. '
            'Omit references that do not help. Critical references are always shown.')


@dataclass(frozen=True)
class Fact:
    """One typed value from authorized host data. Construct only in the host."""
    kind: str
    value: int | str
    source: str
    observed: int
    revision: int
    unit: str | None = None


class _Malformed(ValueError):
    pass


def _int(value, low, high):
    return type(value) is int and low <= value <= high


def _check(fact):
    """Strict shape. Anything outside the catalog poisons the whole record."""
    if type(fact) is not Fact or type(fact.kind) is not str or fact.kind not in _KINDS:
        raise _Malformed
    kind = _KINDS[fact.kind][0]
    if kind == _DELTA or type(fact.source) is not str or fact.source not in _SOURCE_TEXT:
        raise _Malformed
    if not (_int(fact.observed, 0, 253402300799) and _int(fact.revision, 0, 2**63 - 1)):
        raise _Malformed
    value, unit = fact.value, fact.unit
    ok = {_AMOUNT: lambda: _int(value, 0, 10**12) and unit in _UNITS,
          _DATE: lambda: _int(value, 0, 253402300799) and unit is None,
          _COUNT: lambda: _int(value, 0, 9999) and unit is None,
          _STATUS: lambda: type(value) is str and value in _STATUSES[fact.kind] and unit is None}[kind]
    if not ok():
        raise _Malformed


def _money(cents, unit):
    return f'{unit} {cents // 100:,}.{cents % 100:02d}'


def _value(kind, value, unit, now):
    shape = _KINDS[kind][0]
    if shape == _AMOUNT:
        return _money(value, unit)
    if shape == _DATE:
        day = datetime.fromtimestamp(value, timezone.utc).strftime('%Y-%m-%d')
        days = (value - now) // _DAY
        when = 'passed' if value < now else 'within 1 day' if days < 1 else (
            'in 1 day' if days == 1 else f'in {days} days')
        return f'{day} UTC ({when})'
    if shape == _COUNT:
        return str(value)
    return value.replace('_', ' ')


def _origin(sources):
    return ' and '.join(sorted({_SOURCE_TEXT[s] for s in sources}))


def _entries(topic, facts, *, revision, now, granted):
    origins, cleared = _TOPICS[topic]
    excluded, stale, groups = {}, {}, {}
    for fact in facts:
        _check(fact)
        reason = None
        if fact.kind not in cleared:
            reason = 'not_cleared'
        elif fact.source not in origins or fact.source not in granted:
            reason = 'wrong_source'
        elif fact.revision != revision or not 0 <= now - fact.observed <= _DAY:
            reason = 'stale'
            # One cause per fact so the detail sums to the stale count; a
            # revision mismatch outranks age. Age includes future-dated facts.
            cause = 'revision' if fact.revision != revision else 'age'
            stale[cause] = stale.get(cause, 0) + 1
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
        else:
            groups.setdefault(fact.kind, []).append(fact)
    entries, conflict = [], False
    for kind in cleared:
        same = groups.get(kind, [])
        if not same:
            continue
        if len({(f.value, f.unit) for f in same}) > 1:
            excluded['conflict'] = excluded.get('conflict', 0) + len(same)
            conflict = conflict or _KINDS[kind][2]
            continue
        head = same[0]
        entries.append(dict(kind=kind, facts=same,
                            text=f'{_KINDS[kind][1]}: {_value(kind, head.value, head.unit, now)} '
                                 f'({_origin(f.source for f in same)}).'))
    derived = _DERIVED.get(topic)
    by_kind = {e['kind']: e for e in entries}
    if derived and derived[1] in by_kind and derived[2] in by_kind:
        a, b = by_kind[derived[1]]['facts'][0], by_kind[derived[2]]['facts'][0]
        both = by_kind[derived[1]]['facts'] + by_kind[derived[2]]['facts']
        text = None
        if a.unit == b.unit and derived[0] == 'renewal_change' and a.value != b.value:
            more = 'more' if a.value > b.value else 'less'
            text = f'Renewal change: {_money(abs(a.value - b.value), a.unit)} {more} than the prior bill'
        elif a.unit == b.unit and derived[0] == 'price_difference' and a.value > b.value:
            text = f'Price drop since purchase: {_money(a.value - b.value, a.unit)}'
        if text:
            entries.append(dict(kind=derived[0], facts=both,
                                text=f'{text} ({_origin(f.source for f in both)}).'))
    return entries, excluded, stale, conflict


def _schema(refs):
    return {'type': 'object', 'additionalProperties': False, 'required': ['order'],
            'properties': {'order': {'type': 'array', 'uniqueItems': True, 'maxItems': len(refs),
                                     'items': {'type': 'string', 'enum': list(refs)}}}}


_ANSWERS = ('selected', 'none_selected', 'router_error', 'router_malformed')


def _call_ok(topic, facts, revision, now, granted):
    return (_int(revision, 1, 2**63 - 1) and _int(now, 0, 253402300799) and type(facts) is tuple
            and len(facts) <= MAX_INPUT and type(granted) is tuple and all(type(s) is str for s in granted))


def _examine(topic, facts, revision, now, granted):
    """-> (early status or None, entries, excluded, stale). Never raises on bad input."""
    if type(topic) is not str or topic not in _TOPICS:
        return 'unsupported_topic', [], {}, {}
    if not _call_ok(topic, facts, revision, now, granted):
        return 'malformed', [], {}, {}
    try:
        entries, excluded, stale, conflict = _entries(topic, facts, revision=revision, now=now,
                                                      granted=granted)
    except _Malformed:
        return 'malformed', [], {}, {}
    if conflict:
        return 'conflict', [], excluded, stale
    if not entries:
        return 'no_facts', [], excluded, stale
    for number, entry in enumerate(entries, 1):
        entry['ref'] = f'f{number}'
    return None, entries, excluded, stale


def selection(topic, facts, *, revision, now, granted):
    """The ordering request for one record, or None when there is nothing to order.

    Pure: computed inside the tick transaction, sent by PreviewCycle only after
    that transaction has been rolled back and the gate rechecked.
    """
    early, entries, _, _ = _examine(topic, facts, revision, now, granted)
    if early or len(entries) < 2:
        return None
    refs = [e['ref'] for e in entries]
    shown = [dict(ref=e['ref'], kind=e['kind'], critical=_KINDS[e['kind']][2]) for e in entries]
    messages = [{'role': 'system', 'content': _REQUEST},
                {'role': 'user', 'content': json.dumps({'topic': topic, 'facts': shown})}]
    return dict(messages=messages, schema=_schema(refs), refs=refs)


def route(request, complete):
    """Return (status, order) for one request via ``complete(messages, schema, name)``.

    Only exact known references are accepted.
    """
    refs = request['refs']
    try:
        result = complete(request['messages'], request['schema'], 'preview_facts')
        if result.outcome == 'invalid_output':  # answered, but not a valid ordering
            return 'router_malformed', list(refs)
        if result.outcome != 'ok':
            return 'router_error', list(refs)
        data = result.data
    except Exception:  # selector failure is reported, never echoed
        return 'router_error', list(refs)
    order = data.get('order') if type(data) is dict and data.keys() == {'order'} else None
    if (type(order) is not list or len(order) > len(refs) or len(set(map(repr, order))) != len(order)
            or not all(type(r) is str and r in refs for r in order)):
        return 'router_malformed', list(refs)
    return ('selected' if order else 'none_selected'), order


def brief(topic, facts, *, record, revision, now, granted, template, choice=None):
    """Controlled-language brief for one authorized ready candidate.

    ``choice`` is a (status, order) pair from ``route`` for this record's
    ``selection``, or None for deterministic catalog order. Nothing here calls out.
    """
    def out(status, ordered_by=None, lines=(), cited=(), excluded=None, stale=None):
        text = '\n'.join([l['text'] for l in lines] + [template])
        data = dict(status=status, ordered_by=ordered_by, fallback=not lines, text=text,
                    lines=list(lines), cited=list(cited), excluded=dict(sorted((excluded or {}).items())))
        if stale:  # present exactly when excluded['stale'] > 0; values sum to it
            data['stale_detail'] = dict(revision=stale.get('revision', 0), age=stale.get('age', 0))
        return data
    if type(template) is not str:
        template = ''
    early, entries, excluded, stale = _examine(topic, facts, revision, now, granted)
    if early:
        return out(early, excluded=excluded, stale=stale)
    refs = [e['ref'] for e in entries]
    status, ordered_by, order = 'selected', 'catalog', list(refs)
    if choice is not None and len(entries) > 1:
        ok = (type(choice) is tuple and len(choice) == 2 and choice[0] in _ANSWERS
              and type(choice[1]) is list and len(set(map(repr, choice[1]))) == len(choice[1])
              and all(type(r) is str and r in refs for r in choice[1]))
        status, order = (choice[0], list(choice[1])) if ok else ('router_malformed', list(refs))
        if status in ('router_error', 'router_malformed'):
            order = list(refs)
        ordered_by = 'router' if status in ('selected', 'none_selected') else 'catalog'
    by_ref = {e['ref']: e for e in entries}
    chosen = order + [e['ref'] for e in entries if _KINDS[e['kind']][2] and e['ref'] not in order]
    while chosen and (len(chosen) > MAX_FACTS or
                      len('\n'.join([by_ref[r]['text'] for r in chosen] + [template])) > MAX_CHARS):
        optional = [r for r in chosen if not _KINDS[by_ref[r]['kind']][2]]
        chosen.remove(optional[-1] if optional else chosen[-1])
    cited, lines, local = [], [], {}
    for ref in chosen:
        line_refs = []
        for fact in by_ref[ref]['facts']:
            key = id(fact)
            if key not in local:
                local[key] = f'c{len(local) + 1}'
                cited.append(dict(ref=local[key], record=record, source=fact.source, kind=fact.kind,
                                  revision=fact.revision, observed=fact.observed))
            line_refs.append(local[key])
        lines.append(dict(text=by_ref[ref]['text'], refs=line_refs))
    if not lines:
        return out('none_selected', ordered_by, excluded=excluded, stale=stale)
    if status == 'none_selected':
        status = 'critical_only'  # selector chose nothing; protected critical facts shown
    return out(status, ordered_by, lines, cited, excluded, stale)
