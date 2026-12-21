"""In-process synthetic practice_feed only. ACK rechecks consent read-only; nothing here sends.

Trusted host serializes policy changes, owns an idle private tuple connection,
and provides coherent, scoped snapshots at a fixed simulated tick second. A
Grant asserts current practice consent, hours/floor, strict shadow settings
and account binding in addition to tick's allowed(). Change epoch on any
permission or binding transition, including disable/re-enable. Never construct
these objects from package or Controls input. Results are for immediate use;
only opaque replay fences survive, not advice or a queue of stale messages.
"""
from dataclasses import asdict, dataclass, fields
from datetime import datetime
import hmac
import json
import re
import secrets

from . import responsibilities as ledger
from . import preview_facts
from .preview_facts import Fact


@dataclass(frozen=True)
class Grant:
    profile: str
    account: str
    epoch: int
    sources: tuple[str, ...]


@dataclass(frozen=True)
class Hotel:
    """Comparable all-in totals for the exact stay, occupancy and currency."""
    id: str
    observed: int
    cents: int
    refundable: bool
    beds: int
    breakfast: bool
    minutes: int
    verified: bool


@dataclass(frozen=True)
class Record:
    profile: str
    account: str
    revision: int
    fact: dict | None
    contexts: tuple[str, ...] = ()
    hotels: tuple[Hotel, ...] = ()
    native: dict | None = None
    # Typed host facts; read only when PreviewCycle(briefing=router) opts in.
    facts: tuple[Fact, ...] = ()


_PREP = {
    'refund': 'Match the return receipt to the outstanding credit before following up.',
    'travel': 'Check the reservation, cancellation cutoff and disruption before changing plans.',
    'subscription': 'Compare renewal cost with the prior bill and check cancellation terms.',
    'meeting': 'Review the agenda, gather supporting documents and list decisions needed.',
    'warranty': 'Collect the receipt, coverage dates and repair reference before contacting support.',
    'family': 'Compare event times and confirm who can cover preparation and travel.',
    'price': 'Check the price difference against the adjustment window and purchase terms.',
    'work': 'Review the next task and its dependencies.',
    'savings': 'Compare the net savings after fees before deciding.',
}
_SOURCES = {'native', 'reservations', 'returns', 'billing', 'warranties',
            'calendar', 'documents', 'family_calendar', 'purchases', 'prices'}
_DAY = 86400


class _Refused(ValueError):
    pass


def _require(condition):
    if not condition:
        raise _Refused('invalid practice input')


def _slug(value):
    _require(type(value) is str and re.fullmatch('[a-z][a-z0-9_-]{0,63}', value))


def _integer(value, low=0, high=253402300799):
    _require(type(value) is int and low <= value <= high)


def _freeze(value):
    """Immutable comparison only. JSON cannot distinguish a list from a tuple."""
    kind = type(value)
    if kind in (Record, Hotel, Fact):
        return kind, tuple(_freeze(getattr(value, f.name)) for f in fields(kind))
    if kind in (tuple, list):
        return kind, tuple(_freeze(element) for element in value)
    if kind is dict:
        _require(all(type(key) is str for key in value))
        return kind, tuple((key, _freeze(value[key])) for key in sorted(value))
    _require(value is None or kind in (int, str, bool))
    return kind, value


def _pack(data):
    return json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _options(row, now, priorities):
    choices = []
    seen = set()
    for h in row.hotels:
        _require(type(h) is Hotel)
        _slug(h.id)
        _require(h.id not in seen)
        seen.add(h.id)
        _integer(h.observed)
        _integer(h.cents, 1, 10**12)
        _integer(h.beds, 1, 32)
        _integer(h.minutes, 0, 1440)
        _require(all(type(b) is bool for b in (h.verified, h.refundable, h.breakfast)))
        if h.verified and 0 <= now-h.observed <= _DAY:
            choices.append(h)

    def order(h):
        scores = dict(refundable=not h.refundable, two_beds=h.beds < 2,
                      breakfast=not h.breakfast, convenience=h.minutes,
                      hotel_amenities=not h.breakfast, savings=h.cents)
        return tuple(scores[p] for p in priorities) + (h.cents, h.minutes, h.id)
    return [asdict(h) for h in sorted(choices, key=order)]


def _candidate(row, finding, advice, now):
    alternatives = _options(row, now, advice['priorities'])
    prep = _PREP[finding['topic']]
    if alternatives:
        best = alternatives[0]
        terms = 'refundable' if best['refundable'] else 'non-refundable'
        meal = 'included' if best['breakfast'] else 'not included'
        prep = (f"Compare {best['id']} at {best['cents']} cents total: {terms}, "
                f"{best['beds']} bed(s), breakfast {meal}, {best['minutes']} min away. " + prep)
    elif finding['topic'] in ('subscription', 'price') and finding['cents'] is not None:
        if set(finding['evidence']) & {'increase', 'price_drop'}:
            prep = f"Verified difference: {finding['cents']} cents. " + prep
    return dict(finding, rank=advice['rank'], preparation=prep, alternatives=alternatives)


def _inputs(rows, grant, installed, native, now, owners, digest):
    """Authorize before projection. Only exact community facts enter scan."""
    selected = {}
    seen = set()
    for row in rows:
        _require(type(row) is Record and (row.profile, row.account) == (grant.profile, grant.account))
        _integer(row.revision, 1, 2**63-1)
        _require(type(row.contexts) is tuple and type(row.hotels) is tuple and len(row.hotels) <= 32)
        _require((row.fact is None) != (row.native is None))
        f = row.native if row.fact is None else row.fact
        _require(type(f) is dict)
        topic = f['topic']
        entry = installed.get(topic)
        if row.fact is not None:
            if not entry:
                continue
            # An agenda-only watch has no document permission, even if another
            # capability or an earlier version had it.
            if topic == 'meeting' and 'documents' not in entry['package']['permissions']:
                if set(f['evidence']) - {'meeting', 'prepared'}:
                    continue
        else:
            if not native or 'native' not in grant.sources:
                continue
            _require(f.keys() == {'id','topic','observed','due','cents','verified','routine','status'})
            _require(f['status'] in ('ready', 'resolved') and type(f['routine']) is bool)
        _slug(f['id'])
        owner = (f['id'], row.fact is None)
        _require(owner not in seen)
        seen.add(owner)
        _require(topic in _PREP and (not row.hotels or topic == 'travel'))
        _integer(f['observed'])
        if f['due'] is not None:
            _integer(f['due'])
        if f['cents'] is not None:
            _integer(f['cents'], 0, 10**12)
        if f['verified'] is not True or not 0 <= now-f['observed'] <= _DAY:
            continue
        old = selected.get(f['id'])
        if old:
            # Equivalent native and community records: one authoritative owner.
            _require((row.fact is None) != (old.fact is None))
            b, a = (row, old) if row.fact is not None else (old, row)
            _require(b.revision == a.revision and b.contexts == a.contexts)
            _require(all(b.fact[k] == a.native[k] for k in ('topic','observed','due','cents')))
            done = installed[b.fact['topic']]['package']['complete'] in b.fact['evidence']
            _require(done == (a.native['status'] == 'resolved'))
            row = a if owners.get(digest('occurrence', f['id'])) == (topic, True) else b
        selected[f['id']] = row
    # A missing owner is not permission to transfer a watch. In particular,
    # never let a replacement proof mutate the other engine's replay fence.
    for uid, row in list(selected.items()):
        owner = owners.get(digest('occurrence', uid))
        if owner and (row.native is not None) != owner[1]:
            del selected[uid]
    return selected


def _state(db, profile, grant, now, community):
    if not community:
        return {}
    state = community.manage(db, profile, now, {'op':'state'})
    return {e['package']['topic']: (e['package'], e['config']) for e in state['installed']
            if e['enabled'] and set(e['package']['permissions']) <= set(grant.sources)}


def _private(db, profile, grant, now):
    db.execute("""CREATE TABLE IF NOT EXISTS preview_owner(
        profile TEXT PRIMARY KEY, secret BLOB, epoch INTEGER, stamp INTEGER, authority TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS preview_watch(
        scope TEXT, item TEXT, binding TEXT, revision INTEGER, observed INTEGER,
        presented INTEGER, PRIMARY KEY(scope,item))""")
    # NULL means known undated. A pre-upgrade watch has no such proof:
    # require a newer observation bounded by its existing ledger cutoff.
    columns = {r[1] for r in db.execute('PRAGMA table_info(preview_watch)')}
    if 'source_cutoff' not in columns:
        db.execute('ALTER TABLE preview_watch ADD COLUMN source_cutoff INTEGER DEFAULT -1')
        db.execute('ALTER TABLE preview_watch ADD COLUMN observation TEXT')
    old = db.execute('SELECT secret,epoch,stamp,authority FROM preview_owner WHERE profile=?',
                     (profile,)).fetchone()
    secret = old[0] if old else secrets.token_bytes(32)

    def digest(*args):
        return hmac.digest(secret, _pack(args), 'sha256').hex()
    authority = digest(asdict(grant))
    if old:
        _require(now >= old[2] and (grant.epoch > old[1] or
                                    (grant.epoch == old[1] and authority == old[3])))
    db.execute('INSERT OR REPLACE INTO preview_owner VALUES(?,?,?,?,?)',
               (profile, secret, grant.epoch, now, authority))
    return digest, digest('scope', profile), old[1] if old else grant.epoch


def _terminal(db, key):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='responsibilities'").fetchone():
        return False
    return db.execute("SELECT 1 FROM responsibilities WHERE scope=? AND item=? AND shadow=1",
                      (key.scope, key.item)).fetchone() is not None


def _observation(digest, row):
    # Context and alternatives may change independently of the source event.
    fact = row.native if row.fact is None else dict(row.fact, evidence=sorted(row.fact['evidence']))
    return digest('observation', row.revision, fact)


def _run(db, profile, now, grant, rows, personal, community, policy, chosen=None):
    digest, scope, old_epoch = _private(db, profile, grant, now)
    installed = {topic: dict(package=p, config=c) for topic, (p, c) in policy.items()}
    ledger.purge(db, scope, shadow=True, now=now)
    watches = {s.key.item: s for s in ledger.due(db, scope, shadow=True, now=now)}
    # Rebind only an identical, still authorized source, account and policy.
    # Epoch protects the grant snapshot, not the lifetime of unrelated work.
    definitions = list(policy.items())
    if personal and 'native' in grant.sources:
        definitions.extend((topic, None) for topic in _PREP)
    bindings = {digest(old_epoch, grant.account, t, p): (t, p) for t, p in definitions}
    owners = {}
    for item, binding in db.execute('SELECT item,binding FROM preview_watch WHERE scope=?', (scope,)).fetchall():
        if item not in watches or binding not in bindings:
            if item in watches:
                ledger.forget(db, watches.pop(item).key)
            db.execute('DELETE FROM preview_watch WHERE scope=? AND item=?', (scope,item))
            continue
        topic, definition = bindings[binding]
        owners[item] = (topic, definition is None)
        if old_epoch != grant.epoch:
            db.execute('UPDATE preview_watch SET binding=? WHERE scope=? AND item=?',
                       (digest(grant.epoch, grant.account, topic, definition), scope, item))

    selected = _inputs(rows, grant, installed, personal, now, owners, digest)
    # A closed occurrence cannot reopen, even with a revised due date. Keep
    # active watches for proof processing, but never spend capacity on fences.
    for uid in list(selected):
        key = ledger.Key(scope, digest('occurrence', uid), True)
        if key.item not in watches and _terminal(db, key):
            del selected[uid]
    grants = [s for s in grant.sources if s != 'native']
    # Filter against committed watch history BEFORE scan: community admission
    # must not consume a conflicting event or abort unrelated current work.
    if community:
        community._validate([r.fact for r in selected.values() if r.fact is not None], grants, now)
    joins = {}
    for uid, row in list(selected.items()):
        item = digest('occurrence', uid)
        previous = watches.get(item)
        join = db.execute("""SELECT binding,revision,observed,presented,source_cutoff,observation
            FROM preview_watch WHERE scope=? AND item=?""", (scope,item)).fetchone()
        _require(bool(previous) == bool(join))
        if not join:
            continue
        f = row.fact if row.fact is not None else row.native
        definition = policy[f['topic']] if row.fact is not None else None
        _require(previous is not None and join[0] == digest(grant.epoch, grant.account, f['topic'], definition)
                 and join[1] == previous.revision)
        observed = f['observed']
        if observed < join[2] or row.revision < join[1]:
            del selected[uid]
        elif observed == join[2] and _observation(digest, row) != join[5]:
            # Neither variant at this second may subsequently authorize retry.
            db.execute('UPDATE preview_watch SET observation=NULL WHERE scope=? AND item=?',
                       (scope,item))
            del selected[uid]
        else:
            joins[item] = join
    facts = [r.fact for r in selected.values() if r.fact is not None]
    hints = community.scan(db, profile, now, facts, grants) if community else []
    found = {h['id']:h for h in hints}
    _require(len(found) == len(hints) and found.keys() <= {f['id'] for f in facts})
    result = dict(ready=[], resolved=[], deferred=[])

    for uid, row in selected.items():
        f = row.fact if row.fact is not None else row.native
        topic = f['topic']
        definition = policy[topic] if row.fact is not None else None
        binding = digest(grant.epoch, grant.account, topic, definition)
        item = digest('occurrence', uid)
        key = ledger.Key(scope, item, True)
        previous = watches.get(item)
        join = joins[item] if previous else ()
        if definition:
            package, config = definition
            done = f['evidence'] == [package['complete']]
            hint = found.get(uid)
            # scan emits no hint for a first or waiting completion. Check its
            # committed-in-this-transaction watermark, never the raw proof alone.
            if not previous and not hint:
                accepted = db.execute('SELECT observed,status FROM community_seen WHERE profile=? AND id=?',
                                      (profile, uid)).fetchone()
                if not accepted or accepted[0] != f['observed'] or (done and accepted[1] != 'resolved'):
                    continue
        else:
            done = f['status'] == 'resolved'
            hint = dict(id=uid, topic=topic, due=f['due'], cents=f['cents'], evidence=[],
                        deadline=f['due'] is not None, routine=f['routine'], status=f['status'])
        if done:
            if not previous:
                # Preserve a prior terminal status on repeated proof.
                if not _terminal(db, key):
                    ledger.forget(db, key)
                continue
            _require(hint and hint['status'] == 'resolved' and hint['topic'] == topic and
                     row.revision == previous.revision and f['observed'] > join[2])
            _require(ledger.finish(db, key, revision=row.revision, reason='handled'))
            db.execute('DELETE FROM preview_watch WHERE scope=? AND item=?', (scope,item))
            result['resolved'].append(uid)
            continue
        # Keep the actual source window separate from the internal watch TTL.
        # Refund follow-up remains valid beyond the expected repayment date.
        cutoff = f['due']
        if definition and cutoff is not None:
            cutoff = community.cutoff(topic, package['triggers'], cutoff)
        deadline = cutoff if cutoff is not None else (previous.deadline if previous else now + 7*_DAY)
        if previous and row.revision == previous.revision:
            bound = previous.deadline if join[4] == -1 else join[4]
            if deadline <= now or (bound is not None and (cutoff is None or cutoff > bound)):
                # A correction cannot close, erase or extend a date. Remember
                # elapsed evidence as a ceiling so even a newer replay cannot
                # revive it. NULL observation blocks retries at this second.
                ceiling = join[4]
                if deadline <= now and (bound is None or deadline < bound):
                    ceiling = deadline
                db.execute("""UPDATE preview_watch SET observed=?,source_cutoff=?,observation=NULL
                    WHERE scope=? AND item=?""", (f['observed'],ceiling,scope,item))
                continue
            deadline = min(deadline, previous.deadline)
        elif deadline <= now:
            if previous:
                _require(row.revision > previous.revision and f['observed'] > join[2])
                ledger.forget(db, key)
                db.execute('DELETE FROM preview_watch WHERE scope=? AND item=?', (scope,item))
            else:
                ledger.expire_revision(db, key, revision=row.revision, deadline=deadline, now=now)
            continue
        if not hint and not previous:
            continue
        if definition:
            # Re-evaluate a deferred watch against current evidence, never the
            # old finding. Simulation cannot open a watch (scan owns admission).
            check = community.manage(db, profile, now, dict(op='simulate', package=package,
                                     config=config, facts=[f], grants=grants))['findings']
            if hint:
                _require(check == [hint])
            hint = check[0] if check else None
        if not previous or row.revision > previous.revision:
            if previous:
                _require(f['observed'] > join[2])
            signal = ledger.Signal(key, row.revision, digest(binding, f), f['observed'], now, deadline)
            if not ledger.observe(db, signal, now=now):
                continue  # terminal replay fence
        elif deadline < previous.deadline and not join[3] and hint:
            # Only a fresh, eligible correction can shorten an unshown watch.
            if f['observed'] <= join[2]:
                continue
            _require(hint['deadline'] and hint['status'] == 'ready')
            signal = ledger.Signal(key, row.revision, digest(binding, f), f['observed'], now, deadline)
            _require(ledger.tighten_shadow(db, signal, now=now))
        presented = bool(join and join[3])
        if hint and not presented:
            _require(hint['status'] == 'ready' and hint['due'] == f['due'] and hint['topic'] == topic)
            advice = dict(rank=0, priorities=[], timing='normal')
            if personal:
                request = {k:hint[k] for k in ('topic','cents','deadline','routine')}
                advice = personal.decide(db, profile, now, dict(request, contexts=list(row.contexts)))
            if advice['timing'] == 'normal':
                result['ready'].append(_candidate(row, hint, advice, now))
                if chosen is not None:
                    chosen[uid] = row
                presented = True
            else:
                result['deferred'].append(uid)
        db.execute("""INSERT OR REPLACE INTO preview_watch
            (scope,item,binding,revision,observed,presented,source_cutoff,observation)
            VALUES(?,?,?,?,?,?,?,?)""", (scope,item,binding,row.revision,f['observed'],
                                         int(presented),cutoff,_observation(digest, row)))
    result['ready'].sort(key=lambda h: (not h['deadline'], h['routine'], -h['rank'], h['due'] or 0, h['id']))
    return result


MAX_BRIEFS = 8  # selector calls per tick; later candidates keep deterministic catalog order


def _requests(result, chosen, now, grant):
    """Pure: the ordering request of each of the first MAX_BRIEFS ready candidates."""
    requests = {}
    for candidate in result['ready'][:MAX_BRIEFS]:
        row = chosen[candidate['id']]
        f = row.native if row.fact is None else row.fact
        request = preview_facts.selection(f['topic'], row.facts, revision=row.revision, now=now,
                                          granted=grant.sources)
        if request is not None:
            requests[candidate['id']] = request
    return requests


def _brief(result, chosen, now, grant, choices):
    """Pure: attach each ready candidate's brief from its own authorized row and
    the selector answers gathered before this transaction began."""
    for candidate in result['ready']:
        row = chosen[candidate['id']]
        f = row.native if row.fact is None else row.fact
        candidate['brief'] = preview_facts.brief(
            f['topic'], row.facts, record=candidate['id'], revision=row.revision, now=now,
            granted=grant.sources, template=_PREP[f['topic']], choice=choices.get(candidate['id']))


def _local_route(selector):
    """Only the opt-in openai-local Router on exact 127.0.0.1 with the stock
    loopback transport: no Hermes or cloud route, chain, other host or key."""
    from . import local_transport, router
    try:
        cfg = selector.cfg
        return (type(selector) is router.Router and selector.local is True and selector.hermes is None
                and selector.chain == [] and type(cfg) is dict and cfg.get('client') == router.LOCAL_CLIENT
                and cfg.get('fallbacks') == [] and cfg.get('allowed_hosts') == []
                and cfg.get('api_key_env') is None and selector._bearer is None
                and selector.port == router.local_port(cfg.get('base_url'))
                and selector.transport is router._local_only
                and selector.local_transport is local_transport.request)
    except Exception:  # any unexpected shape is simply not an authorized route
        return False


class PreviewCycle:
    def __init__(self, db, profile, *, personal=False, community=False,
                 grant=None, snapshot=None, clock=None, receipts=False, accept=(), ack=(),
                 immediate=False, briefing=None):
        _slug(profile)
        # Opt-in structured briefing: a local-only Router whose only role is
        # ordering. Re-checked around every call; see _local_route.
        _require(briefing is None or _local_route(briefing))
        _require(type(personal) is bool and type(community) is bool)
        _require(type(receipts) is bool and type(immediate) is bool and not (receipts and immediate))
        for ids in (accept, ack):
            _require(type(ids) is tuple and len(ids) <= 128 and
                     all(type(i) is str and re.fullmatch('[0-9a-f]{64}', i) for i in ids)
                     and len(set(ids)) == len(ids))
        _require((receipts or not (accept or ack)) and not set(accept).intersection(ack))
        self._host = (db, profile, personal, community, grant, snapshot, clock, receipts, accept, ack, immediate,
                      briefing)
        self._ack = None
        self._view = None
        self.result = self.health = None

    def display(self, zone=None):
        """Safe user-facing text for this feed's last tick (see preview_display).

        Opt-in and read-only: rechecks the same authority, consent, clock second
        and snapshot as acknowledge; anything else shows only the neutral line.
        Receipt mode shows only accepted candidates; immediate mode only
        acknowledged offers. Nothing is written or retained.
        """
        from . import preview_display
        from datetime import timezone
        if self.health != 'ok' or self._view is None:
            return preview_display.NOTHING
        view, stamp = self._view
        try:
            items, waiting = view()
            return preview_display.render(items, now=stamp, zone=zone or timezone.utc, waiting=waiting)
        except Exception:  # stale, revoked or changed evidence; never echo
            return preview_display.NOTHING

    def acknowledge(self, token):
        """Caller confirms mock acceptance on this feed, immediately after tick."""
        if self.health != 'ok' or self._ack is None or type(token) is not str:
            return False
        try:
            return self._ack(token)
        except Exception:  # closed connection, lost authority or stale evidence
            return False

    def process(self, conn, now, allowed):
        self._ack = None
        self._view = None
        self.result = None
        self.health = 'refused'
        host = self._host
        db, profile, use_a, use_b, grant, snapshot, clock, receipts, accept, ack, immediate, briefing = host
        if not (use_a or use_b) or not callable(allowed):
            return
        if not callable(grant) or not callable(snapshot) or not callable(clock):
            return
        started = False
        try:
            _require(type(now) is datetime and now.utcoffset() is not None)
            stamp = int(now.timestamp())
            _integer(stamp)
            _require(db is not conn and db.row_factory is None and not db.in_transaction)
            paths = [r[2] for r in db.execute('PRAGMA database_list') if r[2]]
            _require(not any(r[2] in paths for r in conn.execute('PRAGMA database_list')))

            def gate(source=conn):
                _require(self._host is host and allowed() is True)
                current = grant()
                _require(type(current) is Grant and current.profile == profile)
                _slug(current.account)
                _integer(current.epoch, 1, 2**63-1)
                sources = current.sources
                _require(type(sources) is tuple and sources and len(set(sources)) == len(sources)
                         and set(sources) <= _SOURCES)
                consent = None
                if source.execute("SELECT 1 FROM sqlite_master WHERE name='practice_consent'").fetchone():
                    consent, = source.execute('SELECT * FROM practice_consent')
                    _require(tuple(consent[:2]) == ('synthetic-shadow/v1','on'))
                    _require(re.fullmatch('[0-9a-f]{64}', consent[2]) and consent[2] != '0'*64)
                    consent = consent[2]
                current_time = clock()
                _require(type(current_time) is int and current_time == stamp and allowed() is True)
                return current, consent

            authority = gate()
            permission = authority[0]
            personal = community = None
            if use_a:
                from . import personal
            if use_b:
                from . import community
            def begin():
                nonlocal started
                db.execute('BEGIN IMMEDIATE')
                started = True
                before = db.total_changes
                policy = _state(db, profile, permission, stamp, community)
                _require(gate() == authority)
                rows = snapshot(permission)
                _require(type(rows) is list and len(rows) <= 128)
                pinned = _freeze(rows)
                _require(gate() == authority)
                _require(db.total_changes == before)
                from . import preview_receipts
                # Separate ownership domains: switching sinks retires outstanding
                # work instead of transferring presentation rights.
                identity = ('immediate-v1', authority[1]) if immediate else authority[1]
                prior = preview_receipts.prepare(db, profile, receipts or immediate, identity,
                                                 use_a, use_b, current=asdict(permission))
                chosen = {} if briefing is not None else None
                result = _run(db, profile, stamp, permission, rows, personal, community, policy, chosen)
                # Use the same receipt decision in the rolled-back plan and
                # final transaction. Pending rows must never consume a call.
                if receipts and briefing is not None:
                    _require(_freeze(rows) == pinned and gate() == authority)
                    preview_receipts.reconcile(db, profile, identity, use_a, use_b, result, accept, ack,
                                               grant=permission, rows=rows, prior=prior, immediate=False)
                return preview_receipts, policy, rows, pinned, identity, prior, chosen, result

            choices = {}
            if briefing is not None:
                # Plan in a transaction that is rolled back, so the selector never
                # runs while this store's writer lock is held. Only the ordering
                # requests leave; the final transaction must reproduce them exactly.
                _require(_local_route(briefing))
                *_, plan_pinned, _, _, plan_chosen, plan_result = begin()
                plan = _requests(plan_result, plan_chosen, stamp, permission)
                db.execute('ROLLBACK')
                started = False

                def current():
                    _require(_local_route(briefing) and not db.in_transaction)
                    _require(gate() == authority)
                    latest = snapshot(permission)
                    _require(type(latest) is list and _freeze(latest) == plan_pinned)
                    _require(gate() == authority and _local_route(briefing) and not db.in_transaction)

                from .router import Router
                # The class's own method: an instance attribute cannot redirect it.
                complete = Router.complete.__get__(briefing)
                for uid, request in plan.items():
                    current()
                    choices[uid] = preview_facts.route(request, complete)
                    current()  # a change during the call discards it before any further call
            preview_receipts, policy, rows, pinned, identity, prior, chosen, result = begin()
            after = db.total_changes
            if briefing is not None:
                _require(pinned == plan_pinned and
                         _pack(_requests(result, chosen, stamp, permission)) == _pack(plan))
                _brief(result, chosen, stamp, permission, choices)
            _require(gate() == authority)
            refreshed = snapshot(permission)
            _require(type(refreshed) is list and len(refreshed) == len(rows) and
                     _freeze(refreshed) == pinned)
            _require(_state(db, profile, permission, stamp, community) == policy)
            _require(gate() == authority and db.in_transaction and db.total_changes == after)
            if immediate or (receipts and briefing is None):
                _require(_freeze(rows) == pinned)
                preview_receipts.reconcile(db, profile, identity, use_a, use_b, result, accept, ack,
                                           grant=permission, rows=rows, prior=prior, immediate=immediate)
            published = _freeze(result)
            path = conn.execute('PRAGMA database_list').fetchone()[2]

            def validate():
                # Tick closes its own connection on return. Re-read consent
                # without creating a replacement store or retaining a writer.
                from contextlib import closing
                from pathlib import Path
                import sqlite3

                def check():
                    if path:
                        uri = Path(path).as_uri() + '?mode=ro'
                        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as reader:
                            _require(gate(reader) == authority)
                    else:
                        _require(gate() == authority)

                check()
                latest = snapshot(permission)
                _require(type(latest) is list and len(latest) == len(rows) and
                         _freeze(latest) == pinned)
                check()
                _require(self.result is result and _freeze(result) == published)

            acknowledged = set()
            if immediate:
                expected = preview_receipts.version(db)
                tokens = frozenset(result['offers'].values())

                def confirm(token):
                    nonlocal expected
                    if token not in tokens:
                        return False
                    expected = preview_receipts.acknowledge(
                        db, profile, identity, use_a, use_b, token, expected, validate)
                    acknowledged.add(token)
                    return True

            # Display view: the same ready candidates, never a copy in the store.
            origins = {uid: 'personal' if row.fact is None else 'community'
                       for uid, row in (chosen or {}).items()}

            def view():
                _require(self._host is host and not db.in_transaction)
                validate()
                ready = [c for c in result['ready']
                         if not immediate or result['offers'].get(c['id']) in acknowledged]
                waiting = len(result.get('pending', ())) + len(result['ready']) - len(ready)
                return [(c, origins.get(c['id'])) for c in ready], waiting

            db.execute('COMMIT')
            started = False
            self.result, self.health = result, 'ok'
            self._view = (view, stamp)
            if immediate and tokens:
                self._ack = confirm
        except _Refused:
            self.health = 'refused'
        except Exception:  # private failure, never echo source content into the tick
            self.health = 'failed'
        finally:
            if started and db.in_transaction:
                db.execute('ROLLBACK')