"""Opt-in, data-only watches. Host supplies coherent facts, grants and transaction.

No source reader, scheduler, model, action or delivery channel lives here.
"""
import hashlib
import json
import re
import secrets
from typing import NamedTuple


class _Policy(NamedTuple):
    name: str
    source: str
    anchor: str
    triggers: tuple
    done: str
    days: int
    extra: tuple = ()
    extra_source: str = ''
    future: bool = False
    threshold: str = ''


# Host vocabulary bounds what authors may combine. Extra evidence is either a
# whole bundle or absent. A price comparison always needs both source scopes.
_POLICY = {
    'refund': _Policy('refund-watch', 'returns', 'returned', ('near', 'overdue'),
                      'refunded', 3, ('outstanding',)),
    'travel': _Policy('travel-guardian', 'reservations', 'reserved', ('disruption', 'near'),
                      'travelled', 7),
    'subscription': _Policy('subscription-watch', 'billing', 'active', ('renewal', 'increase'),
                            'cancelled', 7),
    'meeting': _Policy('meeting-ready', 'calendar', 'meeting', ('near',), 'prepared', 2,
                       ('research', 'documents', 'talking_points'), 'documents', True),
    'warranty': _Policy('warranty-watch', 'warranties', 'covered', ('repair_open', 'near'),
                        'repaired', 30),
    'family': _Policy('family-coordinator', 'family_calendar', 'family_event',
                      ('conflict', 'prep_needed'), 'coordinated', 7, future=True),
    'price': _Policy('price-protection', 'purchases', 'eligible', ('price_drop',),
                     'adjusted', 30, extra_source='prices', threshold='price_drop'),
}
_SOURCES = {s for v in _POLICY.values() for s in (v.source, v.extra_source) if s}
_TIME = {'near', 'overdue'}
_MAX_TIME = 253402300799


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def _keys(x, names):
    _check(type(x) is dict and len(x) == len(names) and x.keys() == set(names), 'check fields')


def _number(x, low=0, high=_MAX_TIME):
    _check(type(x) is int and low <= x <= high, 'integer outside limits')


def _slug(x):
    _check(type(x) is str and len(x) <= 64 and re.fullmatch('[a-z][a-z0-9_-]*', x), 'invalid identifier')


def _codes(x, vocabulary, empty=False):
    _check(type(x) is list and (empty or x) and len(x) <= len(vocabulary)
           and all(type(k) is str and len(k) <= 32 and k in vocabulary for k in x)
           and len(set(x)) == len(x), 'check evidence or source list')
    return set(x)


def _config(cfg):
    _keys(cfg, ('days', 'min_cents'))
    _number(cfg['days'], 1, 90)
    _number(cfg['min_cents'], 0, 100000000)
    return cfg


def _library(topic):
    v = _POLICY[topic]
    return dict(schema=1, engine=1, topic=topic, id=v.name, version=1,
                require=[v.anchor, *v.extra], triggers=list(v.triggers), complete=v.done,
                permissions=[v.source] + ([v.extra_source] if v.extra_source else []),
                approval='always', stop='verified', interval=900, limit=8,
                defaults=dict(days=v.days, min_cents=0))


def template(text):
    """Constrained authoring shortcut, never interpret free-form instructions."""
    _check(type(text) is str and text.isascii() and len(text) <= 48, 'use Watch and a topic')
    for topic in _POLICY:
        if text.strip().lower() in ('watch '+topic, 'watch '+topic+'s'):
            return _library(topic)
    raise ValueError('use Watch and a topic')


class _Rule(NamedTuple):
    policy: _Policy
    required: set
    triggers: set
    sources: set


def _compile(p):
    _keys(p, _library('refund'))
    _slug(p['id'])
    _slug(p['topic'])
    _check(p['topic'] in _POLICY, 'unsupported topic')
    v = _POLICY[p['topic']]
    _check(all(p['id'] != other.name or v == other for other in _POLICY.values()), 'reserved identifier')
    for field in ('schema', 'engine'):
        _number(p[field], 1, 1)
    _number(p['version'], 1, 1000000)
    _number(p['interval'], 300, 86400)
    _number(p['limit'], 1, 16)
    _config(p['defaults'])
    _check(p['approval'] == 'always' and p['stop'] == 'verified' and p['complete'] == v.done,
           'keep approval and verified completion')
    required = _codes(p['require'], {v.anchor, *v.extra})
    _check(required == {v.anchor, *v.extra} or (v.extra_source and required == {v.anchor}),
           'missing required evidence')
    sources = {v.source}
    if v.extra_source and (v.threshold or len(required) > 1):
        sources.add(v.extra_source)
    _check(_codes(p['permissions'], _SOURCES) == sources, 'request only necessary sources')
    return _Rule(v, required, _codes(p['triggers'], v.triggers), sources)


def _validate(facts, grants, now):
    allowed = _codes(grants, _SOURCES, empty=True)
    _check(type(facts) is list and len(facts) <= 128, 'at most 128 facts')
    seen = set()
    for f in facts:
        _keys(f, ('id', 'topic', 'observed', 'due', 'cents', 'previous', 'verified', 'evidence'))
        _slug(f['id'])
        _slug(f['topic'])
        _check(f['id'] not in seen and f['topic'] in _POLICY, 'duplicate occurrence or unknown topic')
        seen.add(f['id'])
        _number(f['observed'], 0, now)
        if f['due'] is not None:
            _number(f['due'])
        for k in ('cents', 'previous'):
            if f[k] is not None:
                _number(f[k], 0, 1000000000000)
        _check(type(f['verified']) is bool, 'verification must be boolean')
        v = _POLICY[f['topic']]
        codes = _codes(f['evidence'], {v.anchor, *v.extra, *v.triggers, v.done} - _TIME, empty=True)
        _check(v.done not in codes or len(codes) == 1, 'conflicting completion evidence')
    return allowed


def cutoff(topic, triggers, due):
    """Last instant is exclusive; expected refunds allow seven days to follow up."""
    return due + 7*86400 if topic == 'refund' and 'overdue' in triggers else due


def _evaluate(rule, cfg, now, f):
    v, required, triggers, _ = rule
    codes = set(f['evidence'])
    due, amount, prior = f['due'], f['cents'], f['previous']
    if not f['verified'] or now - f['observed'] > 86400:
        return None
    if v.done in codes:
        return dict(id=f['id'], topic=f['topic'], cents=None, deadline=False, routine=False,
                    due=None, evidence=[v.done], status='resolved')
    if not required <= codes or (v.future and (due is None or due < now)):
        return None
    # Terminal evidence above is independent of the opening budget. An
    # expired opportunity still advances replay protection, never a quota.
    if due is not None and cutoff(f['topic'], triggers, due) <= now:
        return None
    near = due is not None and now <= due <= now + cfg['days'] * 86400
    hits = triggers & codes
    if not near:
        hits -= {'renewal', 'conflict', 'prep_needed'}
    elif 'near' in triggers:
        hits.add('near')
    if 'overdue' in triggers and due is not None and due < now:
        hits.add('overdue')
    if hits & {'price_drop', 'increase'}:
        if prior is None or amount is None or (amount <= prior if 'increase' in hits else prior <= amount):
            # A scheduled renewal is independent of an unproven price change.
            hits -= {'price_drop', 'increase'}
        else:
            amount = abs(prior - amount)
    if not hits or (cfg['min_cents'] and (amount is None or amount < cfg['min_cents'])):
        return None
    urgent = bool(hits & {'disruption', 'overdue', 'conflict', 'repair_open', 'increase', 'price_drop'})
    return dict(id=f['id'], topic=f['topic'], cents=amount, deadline=due is not None,
                routine=not urgent, due=due, evidence=sorted(required | hits), status='ready')


def _simulate(req, now):
    p = req['package']
    rule = _compile(p)
    cfg = _config(req.get('config', p['defaults']))
    if 'facts' in req:
        facts, grants = req['facts'], req['grants']
    else:
        trigger = p['triggers'][0]
        due = max(0, now-1) if trigger == 'overdue' else min(_MAX_TIME, now+86400)
        facts = [dict(id='sample-' + p['topic'], topic=p['topic'], observed=now, due=due, cents=3000,
                      previous={'increase': 2000, 'price_drop': 4200}.get(trigger), verified=True,
                      evidence=p['require'] + ([] if trigger in _TIME else [trigger]))]
        grants = p['permissions']
    allowed = _validate(facts, grants, now)
    findings = []
    if rule.sources <= allowed:
        for f in _ordered(facts, p):
            result = _evaluate(rule, cfg, now, f)
            if result and result['status'] == 'ready':
                findings.append(result)
                if len(findings) == p['limit']:
                    break
    return dict(facts=facts, grants=grants, findings=findings)


def _ordered(facts, p):
    return sorted((f for f in facts if f['topic'] == p['topic']),
                  key=lambda f: (_MAX_TIME if f['due'] is None else f['due'], f['id']))


def _dump(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'))


def _init(db):
    db.execute('''CREATE TABLE IF NOT EXISTS community_packages(
        profile TEXT, id TEXT, topic TEXT, package TEXT, config TEXT, enabled INTEGER,
        previous TEXT, status TEXT, last_scan INTEGER, PRIMARY KEY(profile,id), UNIQUE(profile,topic))''')
    db.execute('''CREATE TABLE IF NOT EXISTS community_reviews(
        profile TEXT PRIMARY KEY, token TEXT, action TEXT, package TEXT, created INTEGER)''')
    db.execute('''CREATE TABLE IF NOT EXISTS community_activity(
        profile TEXT, id TEXT, at INTEGER, event TEXT, n INTEGER)''')
    db.execute('''CREATE TABLE IF NOT EXISTS community_seen(
        profile TEXT, id TEXT, topic TEXT, observed INTEGER, digest TEXT,
        status TEXT CHECK(status IN ('waiting','ready','resolved')), PRIMARY KEY(profile,id))''')


def _installed(db, profile):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='community_packages'").fetchone():
        return None
    rows = db.execute('''SELECT id, package,config,enabled,previous,status,last_scan
                         FROM community_packages WHERE profile=? ORDER BY id''', (profile,))
    return {key: dict(package=json.loads(p), config=json.loads(cfg), enabled=bool(on),
                      rollback=json.loads(old) if old else None, status=status, last_scan=last)
            for key, p, cfg, on, old, status, last in rows}


def _state(db, profile):
    entries = _installed(db, profile)
    activity = []
    if entries is not None:
        rows = db.execute('''SELECT id,at,event,n FROM community_activity
                             WHERE profile=? ORDER BY rowid DESC LIMIT 50''', (profile,))
        activity = [dict(id=k, at=t, event=e, count=n) for k, t, e, n in rows]
    return dict(catalog=[_library(t) for t in _POLICY], installed=list((entries or {}).values()),
                activity=activity)


def _record(db, profile, key, now, event, count=0):
    db.execute('INSERT INTO community_activity VALUES(?,?,?,?,?)', (profile,key,now,event,count))
    db.execute('''DELETE FROM community_activity WHERE profile=? AND rowid NOT IN
                (SELECT rowid FROM community_activity WHERE profile=? ORDER BY rowid DESC LIMIT 50)''',
               (profile, profile))


def _action(entries, p):
    old = entries.get(p['id'])
    if not old:
        _check(all(e['package']['topic'] != p['topic'] for e in entries.values()), 'topic already installed')
        return 'install'
    if old['rollback'] == p:
        return 'rollback'
    _check(old['package']['topic'] == p['topic'] and old['package']['version'] < p['version'],
           'use a newer version of the same topic')
    return 'update'


_FIELDS = {'state': (), 'preview': ('package',), 'install': ('package','review'),
           'update': ('package','review'), 'configure': ('id','config'), 'rollback': ('id','review'),
           'enable': ('id',), 'disable': ('id',), 'uninstall': ('id',), 'export': ('id',),
           'simulate': ('package',)}


def manage(db, profile, now, request):
    """Host-only controls commands. Preview stages a single expiring confirmation."""
    _slug(profile)
    _number(now)
    _check(type(request) is dict, 'expected request object')
    op = request.get('op')
    _check(type(op) is str and op in _FIELDS, 'unknown operation')
    fields = {'op', *_FIELDS[op]}
    if op == 'simulate':
        if 'config' in request:
            fields.add('config')
        if 'facts' in request:
            fields.update(('facts','grants'))
    _keys(request, fields)
    if op == 'state':
        return _state(db, profile)
    if op == 'simulate':
        return _simulate(request, now)
    entries = _installed(db, profile) or {}
    if 'id' in request:
        key = request['id']
        _slug(key)
        _check(key in entries, 'not installed')
    else:
        _compile(request['package'])
        key = request['package']['id']
    if op == 'export':
        return {'package':entries[key]['package']}
    if op in ('preview','install','update','rollback'):
        p = entries[key]['rollback'] if op == 'rollback' else request['package']
        _compile(p)
        action = _action(entries, p)
        if op == 'preview':
            token = secrets.token_hex(24)
            _init(db)
            db.execute('INSERT OR REPLACE INTO community_reviews VALUES(?,?,?,?,?)',
                       (profile,token,action,_dump(p),now))
            before = entries[key]['package']['permissions'] if key in entries else []
            return dict(package=p, review=token, permissions=p['permissions'], action=action,
                        added=[s for s in p['permissions'] if s not in before])
        _check(op == action and type(request['review']) is str and len(request['review']) == 48,
               'preview again')
        _check(db.execute("SELECT 1 FROM sqlite_master WHERE name='community_reviews'").fetchone(),
               'preview first')
        review = db.execute('SELECT token,action,package,created FROM community_reviews WHERE profile=?',
                            (profile,)).fetchone()
        _check(review and review[:3] == (request['review'],op,_dump(p)) and 0 <= now-review[3] <= 900,
               'preview again')
        previous = _dump(entries[key]['package']) if op == 'update' else None
        db.execute('''INSERT OR REPLACE INTO community_packages VALUES(?,?,?,?,?,0,?,'disabled',NULL)''',
                   (profile,key,p['topic'],_dump(p),_dump(p['defaults']),previous))
    elif op == 'uninstall':
        db.execute('DELETE FROM community_packages WHERE profile=? AND id=?', (profile,key))
        db.execute('DELETE FROM community_activity WHERE profile=? AND id=?', (profile,key))
        # Keep occurrence fences, including nonmatches, across reinstall.
    elif op == 'configure':
        cfg = _config(request['config'])
        db.execute('UPDATE community_packages SET config=? WHERE profile=? AND id=?', (_dump(cfg),profile,key))
    else:
        on = op == 'enable'
        db.execute('UPDATE community_packages SET enabled=?,status=? WHERE profile=? AND id=?',
                   (int(on),'waiting' if on else 'disabled',profile,key))
    db.execute('DELETE FROM community_reviews WHERE profile=?', (profile,))
    if op != 'uninstall':
        _record(db, profile, key, now, op)
    return _state(db, profile)


def _admit(db, profile, f, result, can_open):
    """Fence old snapshots and terminal work; do not store raw evidence."""
    key = (profile, f['id'])
    row = db.execute('SELECT topic,observed,digest,status FROM community_seen WHERE profile=? AND id=?',
                     key).fetchone()
    if row and (row[3] == 'resolved' or f['observed'] < row[1]):
        return None
    digest = hashlib.sha256(_dump(dict(f, evidence=sorted(f['evidence']))).encode()).hexdigest()
    if row:
        _check(row[0] == f['topic'] and (row[1] != f['observed'] or row[2] == digest),
               'conflicting occurrence')
    status = row[3] if row else 'waiting'
    emit = False
    if result and result['status'] == 'resolved':
        emit = status == 'ready'
        status = 'resolved'
    elif result and can_open and status == 'waiting':
        emit = True
        status = 'ready'
    if not row or row[1] != f['observed'] or status != row[3]:
        db.execute('INSERT OR REPLACE INTO community_seen VALUES(?,?,?,?,?,?)',
                   (*key,f['topic'],f['observed'],digest if status != 'resolved' else None,status))
    return result if emit else None


def scan(db, profile, now, facts, grants):
    """Consume one authorized host snapshot; caller rolls back if handoff fails."""
    _slug(profile)
    _number(now)
    allowed = _validate(facts, grants, now)
    output = []
    for key, entry in (_installed(db, profile) or {}).items():
        if not entry['enabled']:
            continue
        p = entry['package']
        rule = _compile(p)
        if not rule.sources <= allowed:
            if entry['status'] != 'missing_grants':
                db.execute("UPDATE community_packages SET status='missing_grants' WHERE profile=? AND id=?",
                           (profile,key))
                _record(db, profile, key, now, 'missing_grants')
            continue
        last = entry['last_scan']
        due = last is None or now >= last + p['interval']
        ready = closed = 0
        for f in _ordered(facts, p):
            # Cadence limits openings, never observation ordering or closure.
            result = None
            if due or rule.policy.done in f['evidence']:
                result = _evaluate(rule, entry['config'], now, f)
            item = _admit(db, profile, f, result, due and ready < p['limit'])
            if item:
                output.append(item)
                if item['status'] == 'ready':
                    ready += 1
                else:
                    closed += 1
        if due or closed:
            status = 'limit' if ready == p['limit'] else 'ready' if ready else 'resolved' if closed else 'checked'
            db.execute('UPDATE community_packages SET status=?,last_scan=? WHERE profile=? AND id=?',
                       (status,now if due else last,profile,key))
            _record(db, profile, key, now, status, ready+closed)
        elif entry['status'] == 'missing_grants':
            db.execute("UPDATE community_packages SET status='waiting' WHERE profile=? AND id=?",
                       (profile,key))
            _record(db, profile, key, now, 'waiting')
    return output
