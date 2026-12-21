"""Transactional synthetic sink. Only PreviewCycle owns transitions, never a transport."""
import hmac

from .preview_cycle import _pack, _require


def _keys(db, profile, consent, personal, community):
    secret, authority = db.execute(
        'SELECT secret,authority FROM preview_owner WHERE profile=?', (profile,)).fetchone()

    def digest(*args):
        return hmac.digest(secret, _pack(args), 'sha256').hex()

    return (digest, digest('scope', profile),
            digest('receipt-owner', authority, consent, personal, community))


def prepare(db, profile, enabled, consent, personal, community, *, current):
    """Temporarily reopen pending candidates only inside the guarded tick."""
    if enabled:
        db.execute("""CREATE TABLE IF NOT EXISTS preview_receipts(
            scope TEXT NOT NULL, item TEXT NOT NULL, owner TEXT NOT NULL,
            receipt TEXT NOT NULL UNIQUE, state TEXT NOT NULL CHECK(state IN
            ('pending','received','completed','invalid','retired')),
            PRIMARY KEY(scope,item))""")
        db.execute("""CREATE TABLE IF NOT EXISTS preview_receipt_proof(
            receipt TEXT PRIMARY KEY, evidence TEXT NOT NULL)""")
    elif not db.execute("SELECT 1 FROM sqlite_master WHERE name='preview_receipts'").fetchone():
        return
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='preview_owner'").fetchone():
        return
    if not db.execute('SELECT 1 FROM preview_owner WHERE profile=?', (profile,)).fetchone():
        return
    digest, scope, owner = _keys(db, profile, consent, personal, community)
    # A legacy rotation with no rows could leave an invalid receipt's
    # watch open. Restore that fence even on an ordinary (opt-out) tick.
    db.execute("""UPDATE preview_watch SET presented=1 WHERE scope=? AND presented=0
        AND item IN (SELECT item FROM preview_receipts WHERE scope=?)""", (scope, scope))
    old, = db.execute('SELECT authority FROM preview_owner WHERE profile=?', (profile,)).fetchone()
    if not enabled or digest(current) != old:
        _invalidate(db, scope, None)
        return
    # Capture the watermark BEFORE _run updates it. Older databases have
    # only the ledger proof; never infer equality from a timestamp alone.
    prior = {}
    if db.execute("SELECT 1 FROM preview_receipts WHERE scope=? AND owner=? AND state='pending'",
                  (scope, owner)).fetchone():
        for item, observed, proof in db.execute("""SELECT r.item,w.observed,COALESCE(p.evidence,l.evidence)
                FROM preview_receipts r JOIN preview_watch w USING(scope,item)
                JOIN responsibilities l USING(scope,item)
                LEFT JOIN preview_receipt_proof p ON p.receipt=r.receipt
                WHERE r.scope=? AND r.owner=? AND r.state='pending' AND l.shadow=1""", (scope, owner)):
            prior[item] = (observed, proof)
    db.execute("""UPDATE preview_watch SET presented=0 WHERE scope=? AND item IN
        (SELECT item FROM preview_receipts WHERE scope=? AND owner=? AND state='pending')""",
        (scope, scope, owner))
    return prior


def _invalidate(db, scope, owner):
    # A prior acceptance remains a historical fact, even after revocation.
    db.execute("""UPDATE preview_receipts SET state=CASE state WHEN 'received'
        THEN 'retired' ELSE 'invalid' END WHERE scope=? AND state IN ('pending','received')
        AND (owner IS NOT ? OR NOT EXISTS (SELECT 1 FROM preview_watch w
            WHERE w.scope=preview_receipts.scope AND w.item=preview_receipts.item))""",
        (scope, owner))


def _native_proofs(db, digest, scope, grant, rows, prior, candidates, deferred):
    # Community scan already checks equal-time facts. Bind only the native
    # owner's verified source fact, not mutable preferences or computed advice.
    eligible = {c['id'] for c in candidates} | set(deferred)
    conflicts = set()
    if 'native' not in grant.sources:
        return conflicts
    for row in rows:
        f = row.native
        if not f or f.get('verified') is not True or f.get('id') not in eligible:
            continue
        item = digest('occurrence', f['id'])
        binding = digest(grant.epoch, grant.account, f['topic'], None)
        pending = db.execute("""SELECT r.receipt FROM preview_receipts r
            JOIN preview_watch w USING(scope,item) WHERE r.scope=? AND r.item=?
            AND r.state='pending' AND w.binding=? AND w.observed=? AND w.revision=?""",
            (scope, item, binding, f['observed'], row.revision)).fetchone()
        if not pending:
            continue
        proof = digest(binding, f)
        if prior and item in prior:
            observed, previous = prior[item]
            if f['observed'] == observed and proof != previous:
                conflicts.add(item)
                continue
        db.execute('INSERT OR REPLACE INTO preview_receipt_proof VALUES(?,?)', (pending[0], proof))
    return conflicts


def reconcile(db, profile, consent, personal, community, result, accept, ack, *,
              grant, rows, prior, immediate=False):
    """Only freshly authorized _run outputs can cross into the simulated sink."""
    digest, scope, owner = _keys(db, profile, consent, personal, community)
    _invalidate(db, scope, owner)
    # Keep the ordinary presentation fence even when retry evidence was absent
    # or deferred. Only another opt-in tick may attempt recovery.
    db.execute("""UPDATE preview_watch SET presented=1 WHERE scope=? AND item IN
        (SELECT item FROM preview_receipts WHERE scope=? AND state='pending')""", (scope, scope))
    candidates = result['ready']
    if immediate:
        result.update(ready=[], offers={})
    else:
        result.update(ready=[], pending=[], received=[], completed=[], unacked=[])
    staged = []
    for candidate in candidates:
        item = digest('occurrence', candidate['id'])
        rid = digest('receipt-v1', owner, item)
        inserted = db.execute("""INSERT INTO preview_receipts VALUES(?,?,?,?,'pending')
            ON CONFLICT(scope,item) DO NOTHING""", (scope, item, owner, rid)).rowcount
        _require(inserted or db.execute("""SELECT 1 FROM preview_receipts
                WHERE scope=? AND item=? AND owner=? AND receipt=? AND state='pending'""",
                (scope, item, owner, rid)).fetchone())
        staged.append((candidate, item, rid, inserted))
    conflicts = _native_proofs(db, digest, scope, grant, rows if personal else (), prior,
                               candidates, result['deferred'])
    for candidate, item, rid, inserted in staged:
        if item in conflicts:
            continue
        if immediate:
            result['offers'][candidate['id']] = rid
            result['ready'].append(candidate)
            continue
        if inserted or rid not in accept:
            result['pending'].append(rid)
            continue
        changed = db.execute("""UPDATE preview_receipts SET state='received'
            WHERE scope=? AND item=? AND owner=? AND receipt=? AND state='pending'""",
            (scope, item, owner, rid)).rowcount
        _require(changed == 1)
        result['ready'].append(candidate)
        result['received'].append(rid)

    if immediate:
        return
    # Acknowledgment records only sink bookkeeping, never watch resolution.
    for rid in ack:
        if db.execute("""UPDATE preview_receipts SET state='completed'
            WHERE scope=? AND owner=? AND receipt=? AND state='received'""",
            (scope, owner, rid)).rowcount:
            result['completed'].append(rid)
    result['unacked'] = [r[0] for r in db.execute("""SELECT receipt FROM preview_receipts
        WHERE scope=? AND owner=? AND state='received' ORDER BY receipt""", (scope, owner))]

def version(db):
    # Same-connection writes and commits from another connection, respectively.
    return db.total_changes, db.execute('PRAGMA main.data_version').fetchone()[0]


def acknowledge(db, profile, consent, personal, community, token, expected, validate):
    """Consume only a current immediate offer. Never close the responsibility."""
    _require(not db.in_transaction and db.row_factory is None)
    db.execute('BEGIN IMMEDIATE')
    try:
        _require(version(db) == expected)
        validate()
        _require(db.in_transaction and version(db) == expected)
        _, scope, owner = _keys(db, profile, consent, personal, community)
        changed = db.execute("""UPDATE preview_receipts SET state='completed'
            WHERE scope=? AND owner=? AND receipt=? AND state='pending'""",
            (scope, owner, token)).rowcount
        _require(changed == 1)
        updated = version(db)
        db.execute('COMMIT')
        return updated
    finally:
        if db.in_transaction:
            db.execute('ROLLBACK')