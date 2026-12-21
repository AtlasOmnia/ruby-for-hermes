"""Opt-in local advice only. The trusted host owns identity, transactions and effects."""
import hashlib
import json
import re


_DAY = 86400
_MONEY = ('savings', 'refund', 'subscription', 'price')
_TOPICS = _MONEY + ('travel', 'meeting', 'work', 'family', 'warranty')
_CONTEXTS = ('personal', 'professional', 'family', 'travel', 'solo')
_OUTCOMES = ('accepted', 'rejected', 'ignored', 'corrected')
# Canonical descriptions double as the review surface. Never retain the utterance.
_RULES = {
    'family_work': (('work', 'meeting'), ('family',),
                    'Defer routine work and meetings during family time, except deadlines.'),
    'solo_travel': (('travel',), ('solo',),
                    'For solo trips, prioritize convenience over hotel amenities.'),
    'family_travel': (('travel',), ('family',),
                      'For family trips, prefer refundable reservations, two beds and breakfast included.'),
    'savings': (_MONEY, (),
                'Prioritize savings, refunds, subscriptions and price adjustments; '
                'keep amounts under ${amount} quiet unless there is a deadline.'),
    'professional_work': (('work', 'meeting'), ('professional',),
                          'Prioritize routine work and meetings in professional time.'),
    'personal_work': (('work', 'meeting'), ('personal',),
                      'Keep routine work and meetings quiet in personal time, except deadlines.'),
}
_PHRASES = {
    "don't interrupt me with routine work matters during family time": 'family_work',
    'defer routine work during family time': 'family_work',
    'defer routine work and meetings during family time': 'family_work',
    "don't interrupt me about routine work during family time": 'family_work',
    "don't interrupt me about routine work during personal time": 'personal_work',
    'prioritize routine work and meetings in professional time': 'professional_work',
    'on solo trips, prioritize convenience over hotel amenities': 'solo_travel',
    'when i travel alone, prioritize convenience over hotel amenities': 'solo_travel',
    'when i travel with my family, prefer refundable reservations, two beds and breakfast included': 'family_travel',
    "when i'm traveling alone, prioritize convenience over hotel amenities": 'solo_travel',
    'when traveling alone, prioritize convenience over hotel amenities': 'solo_travel',
    'when traveling with family, prefer refundable reservations, two beds and breakfast included': 'family_travel',
    'prioritize routine work during professional time': 'professional_work',
    "don't interrupt me with routine work matters during personal time": 'personal_work',
}
_SAVING = re.compile(r"be more aggressive about saving me money,? but don't bother me with anything "
                     r"under \$([0-9]{1,7})(?:\.([0-9]{1,2}))? unless there's a deadline")
_SHORT_SAVING = re.compile(r"prioritize savings,? but keep amounts (?:under|below) "
                           r"\$([0-9]{1,7})(?:\.([0-9]{1,2}))? quiet unless there's a deadline")


def _require(condition):
    if not condition:
        raise ValueError('invalid personal input')


def _host(profile, now):
    _require(type(profile) is str and re.fullmatch('[a-z0-9][a-z0-9_-]{0,63}', profile))
    _require(type(now) is int and 0 <= now < 253402300800)


def _item(item):
    _require(type(item) is dict and item.keys() == {'topic', 'contexts', 'routine', 'deadline', 'cents'})
    _require(type(item['topic']) is str and item['topic'] in _TOPICS)
    _require(type(item['deadline']) is bool and type(item['routine']) is bool)
    cents = item['cents']
    _require(cents is None or (type(cents) is int and cents >= 0))
    ctx = item['contexts']
    _require(type(ctx) is list and len(ctx) <= len(_CONTEXTS) and
             all(type(c) is str and c in _CONTEXTS for c in ctx) and len(ctx) == len(set(ctx)))


def _proposal(rule, cents: int | None = None):
    _require(type(rule) is str and rule in _RULES)
    summary = _RULES[rule][2]
    if rule == 'savings':
        if type(cents) is not int or not 0 < cents < 1_000_000_000:
            raise ValueError('invalid personal input')
        summary = summary.format(amount=f'{cents // 100}.{cents % 100:02d}')
    else:
        _require(cents is None)
    return dict(rule=rule, threshold_cents=cents, summary=summary)


def propose(text):
    """Recognize complete, bounded sentences; reject partial matches and extra clauses."""
    _require(type(text) is str and 0 < len(text) <= 512)
    phrase = ' '.join(text.lower().replace('’', "'").split()).removesuffix('.')
    phrase = phrase.replace('travelling', 'traveling').replace('prioritise', 'prioritize')
    phrase = phrase.replace('do not ', "don't ").replace('there is ', "there's ")
    phrase = phrase.removeprefix('please ')
    match = _SAVING.fullmatch(phrase) or _SHORT_SAVING.fullmatch(phrase)
    if match:
        return _proposal('savings', int(match[1]) * 100 + int((match[2] or '').ljust(2, '0')))
    return _proposal(_PHRASES.get(phrase))


def _load(db, profile):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_memory'").fetchone():
        row = db.execute('SELECT body FROM personal_memory WHERE profile=?', (profile,)).fetchone()
        if row:
            return json.loads(row[0])
    return dict(rows=[], undo=None, serial=0)


def _init(db):
    db.execute('CREATE TABLE IF NOT EXISTS personal_memory(profile TEXT PRIMARY KEY, body TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS personal_seen(profile TEXT, digest BLOB, PRIMARY KEY(profile,digest))')


def _save(db, profile, memory):
    db.execute('INSERT INTO personal_memory VALUES(?,?) ON CONFLICT(profile) DO UPDATE SET body=excluded.body',
               (profile, json.dumps(memory, separators=(',', ':'))))


def _new_id(memory):
    memory['serial'] += 1
    return f"p{memory['serial']}"


def _matches(row, item):
    if item['topic'] not in row['topics']:
        return False
    if row['rule'] in ('pattern', 'exact'):
        return (row['contexts'] == sorted(item['contexts']) and row['routine'] == item['routine']
                and row['deadline'] == item['deadline'])
    if row['rule'].endswith('_work') and not item['routine']:
        return False
    return set(row['contexts']).issubset(item['contexts'])


def _ambiguous(item):
    return 'family' in item['contexts'] and 'solo' in item['contexts']


def _trend(row, now):
    # Three consecutive recent votes, never a plurality across a long history.
    recent = [vote for stamp, vote in row['votes'] if now - 30 * _DAY < stamp <= now]
    if len(recent) >= 3 and recent[-1] in ('accepted', 'rejected') and recent[-3:] == [recent[-1]] * 3:
        return recent[-1]
    return None


def _cooling(row, now):
    # Timing only. Anchor conflict checks to the rejection so a mixed signal
    # cannot start deferring later just because the acceptance aged out.
    if row['kind'] != 'inferred' or not row['enabled'] or not row['routine'] or row['deadline']:
        return False
    stamp, outcome = row['votes'][-1]
    return (outcome == 'rejected' and stamp < now < stamp + _DAY and
            not any(v == 'accepted' and t > stamp - _DAY for t, v in row['votes']))


def _active(row, now):
    return bool(row['enabled'] and row['updated_at'] <= now < row['review_at'] and
                (row['kind'] == 'explicit' or _trend(row, now)))


def _description(row, trend):
    scope = ('routine' if row['routine'] else 'non-routine') + ' ' + row['topics'][0]
    scope += ' with a deadline' if row['deadline'] else ' without a deadline'
    action = {'accepted': 'Prioritize', 'rejected': 'Lower priority for' if row['deadline'] else 'Defer'}
    return f"{action.get(trend, 'No consistent pattern for')} {scope}."


def _view(row, now):
    public = {k: v for k, v in row.items() if k not in ('votes', 'routine', 'deadline', 'threshold_cents', 'choice')}
    public.update(active=_active(row, now), confidence=1, evidence={})
    if row['kind'] == 'inferred':
        trend = _trend(row, now)
        votes = [v for stamp, v in row['votes'] if now - 30 * _DAY < stamp <= now]
        evidence = {v: votes.count(v) for v in ('accepted', 'rejected', 'corrected')}
        summary = _description(row, trend)
        if not trend and _cooling(row, now):
            public['pause_until'] = row['votes'][-1][0] + _DAY
            summary += ' Pause repeats for 24 hours after rejection.'
        public.update(summary=summary,
                      confidence=min(.9, .15 * evidence.get(trend, 0) + .3) if trend else 0,
                      evidence=evidence)
    return public


def _state(memory, now):
    return dict(preferences=[_view(row, now) for row in memory['rows']], can_undo=memory['undo'] is not None)


def _install(memory, now, proposal, target):
    _require(type(proposal) is dict)
    if 'choice' in proposal:
        choice = proposal['choice']
        _require(target is not None and target['rule'] in ('pattern', 'exact') and
                 proposal.keys() == {'choice'} and type(choice) is str and choice in ('prioritize', 'lower'))
        # Scope is copied from the reviewed row, never from the request.
        target.pop('votes', None)
        target.update(rule='exact', kind='explicit', source='edit', choice=choice,
                      summary=_description(target, 'accepted' if choice == 'prioritize' else 'rejected'),
                      updated_at=now, last_confirmed=now, review_at=now + 365 * _DAY, enabled=True)
        return
    rule = proposal.get('rule')
    canonical = _proposal(rule, proposal.get('threshold_cents'))
    _require(proposal == canonical)
    rows = memory['rows']
    previous = next((r for r in rows if r['rule'] == rule), None)
    _require(target is None or previous is None or previous is target)
    old = target or previous
    topics, contexts, _ = _RULES[rule]
    new = dict(canonical, id=old['id'] if old else _new_id(memory), kind='explicit',
               source='edit' if target else 'conversation', topics=list(topics), contexts=list(contexts),
               created_at=old['created_at'] if old and old['rule'] == rule else now,
               updated_at=now, last_confirmed=now, review_at=now + 365 * _DAY, enabled=True)
    # Discard shadowed evidence rather than letting it wake up on expiry or deletion.
    memory['rows'] = [r for r in rows if r is not old and not (
        r['kind'] == 'inferred' and _matches(new, dict(topic=r['topics'][0], contexts=r['contexts'],
                                                      routine=r['routine'])))] + [new]


def confirm(db, profile, now, proposal):
    return manage(db, profile, now, dict(op='confirm', proposal=proposal))


def manage(db, profile, now, request):
    """Private settings interface. Confirmation and edit are trusted user acts."""
    _host(profile, now)
    _require(type(request) is dict and type(request.get('op')) is str)
    op = request['op']
    fields = {'state': (), 'propose': ('text',), 'confirm': ('proposal',), 'edit': ('id', 'proposal'),
              'disable': ('id',), 'delete': ('id',), 'undo': ()}
    _require(op in fields and request.keys() == {'op', *fields[op]})
    if op == 'propose':
        return propose(request['text'])
    memory = _load(db, profile)
    if op == 'state':
        return _state(memory, now)
    target = None
    if 'id' in request:
        _require(type(request['id']) is str)
        target = next((r for r in memory['rows'] if r['id'] == request['id']), None)
        _require(target is not None)
    if op == 'undo':
        _require(memory['undo'] is not None)
        memory['rows'], memory['undo'] = memory['undo'], None
    elif op == 'delete':
        if target is None:
            raise ValueError('invalid personal input')
        # Keep only per-topic freshness cutoffs, not the deleted scope or its evidence.
        cutoffs = memory.setdefault('deleted_through', {})
        for topic in target['topics']:
            cutoffs[topic] = max(now, cutoffs.get(topic, -1))
        memory['rows'].remove(target)
        memory['undo'] = None
    else:
        memory['undo'] = [r.copy() for r in memory['rows']]
        if op == 'disable':
            if target is None or not target['enabled']:
                raise ValueError('invalid personal input')
            target.update(enabled=False, updated_at=now)
        else:
            _install(memory, now, request['proposal'], target)
    _init(db)
    _save(db, profile, memory)
    return _state(memory, now)


def observe(db, profile, now, item, event_id, outcome):
    """Consume one final, authenticated feedback event. Silence cannot affect a trend."""
    _host(profile, now)
    _item(item)
    _require(type(event_id) is str and re.fullmatch('[a-z0-9][a-z0-9_-]{0,127}', event_id))
    _require(type(outcome) is str and outcome in _OUTCOMES)
    _init(db)
    digest = hashlib.sha256((profile + ':' + event_id).encode('ascii')).digest()
    if not db.execute('INSERT OR IGNORE INTO personal_seen VALUES(?,?)', (profile, digest)).rowcount:
        return {'recorded': False}
    if outcome == 'ignored' or not item['contexts'] or _ambiguous(item):
        return {'recorded': True}
    memory = _load(db, profile)
    if now <= memory.get('deleted_through', {}).get(item['topic'], -1):
        return {'recorded': True}
    if outcome == 'corrected' and any(r['kind'] == 'inferred' and _matches(r, item)
                                      and now >= r['updated_at'] for r in memory['undo'] or ()):
        # A protected current row must not shield the snapshot from correction.
        memory['undo'] = None
        _save(db, profile, memory)
    row: dict | None = next((r for r in memory['rows'] if _matches(r, item)), None)
    if row and (row['kind'] == 'explicit' or not row['enabled'] or now < row['updated_at']):
        return {'recorded': True}
    if not row:
        row = dict(id=_new_id(memory), kind='inferred', source='feedback', rule='pattern',
                   contexts=sorted(item['contexts']), topics=[item['topic']], routine=item['routine'],
                   deadline=item['deadline'], created_at=now, last_confirmed=None, enabled=True, votes=[])
        memory['rows'].append(row)
    recent = [pair for pair in row['votes'] if pair[0] > now - 30 * _DAY]
    if outcome == 'corrected':
        recent = []  # a correction invalidates old evidence; it isn't a negative vote
    row.update(votes=recent[-4:] + [[now, outcome]], updated_at=now, review_at=now + 30 * _DAY)
    memory['undo'] = None
    _save(db, profile, memory)
    return {'recorded': True}


def hold_kind(db, profile, now, item):
    """Classify the winning advice only, using the same rule precedence as decide."""
    if decide(db, profile, now, item)['timing'] == 'normal':
        return None
    matches = [r for r in _load(db, profile)['rows'] if _matches(r, item) and _active(r, now)]
    if not matches:
        return 'cooling'
    order = ('exact', 'family_work', 'personal_work', 'professional_work', 'savings',
             'family_travel', 'solo_travel', 'pattern')
    return min(matches, key=lambda r: order.index(r['rule']))['kind']


def decide(db, profile, now, item):
    """Return only bounded hints. Deadlines are never deferred or silenced."""
    _host(profile, now)
    _item(item)
    neutral = dict(timing='normal', rank=0, priorities=[])
    if _ambiguous(item):
        return neutral
    scoped = [r for r in _load(db, profile)['rows'] if _matches(r, item)]
    matches = [r for r in scoped if _active(r, now)]
    # In overlapping work contexts, protect family/personal time over promotion.
    order = ('exact', 'family_work', 'personal_work', 'professional_work', 'savings',
             'family_travel', 'solo_travel', 'pattern')
    if not matches:
        if any(_cooling(r, now) for r in scoped):
            return dict(neutral, timing='defer')
        return neutral
    row = min(matches, key=lambda r: order.index(r['rule']))
    rule = row['rule']
    if rule == 'savings':
        if item['cents'] is not None and item['cents'] < row['threshold_cents'] and not item['deadline']:
            return dict(neutral, timing='quiet', rank=-3)
        return dict(neutral, rank=3, priorities=['savings'])
    if rule == 'family_travel':
        return dict(neutral, rank=2, priorities=['refundable', 'two_beds', 'breakfast'])
    if rule == 'solo_travel':
        return dict(neutral, rank=2, priorities=['convenience', 'hotel_amenities'])
    if rule == 'professional_work':
        return dict(neutral, rank=2)
    if rule == 'exact':
        if row['choice'] == 'prioritize':
            return dict(neutral, rank=2)
        return dict(neutral, rank=-2, timing='normal' if item['deadline'] else 'defer')
    if rule == 'pattern':
        if _trend(row, now) == 'accepted':
            return dict(neutral, rank=1)
        return dict(neutral, rank=-1, timing='normal' if item['deadline'] else 'defer')
    if item['deadline']:
        return neutral
    return dict(neutral, timing='defer' if rule == 'family_work' else 'quiet', rank=-2)
