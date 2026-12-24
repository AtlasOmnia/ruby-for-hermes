"""Ratings on retained Ruby outputs. No sender, approval, job or model calls."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from . import controls, goals, secrets, sender, store, validate
from .missions import permissions
from .stable_read import stable_read

PAGE = 20
RATINGS = ('useful', 'not_useful')
# One suggestion per offer, not one copy per transport retry. A pending, lapsed
# or suppressed native handoff is not an output. Never infer a delivery receipt.
INDEX = """
SELECT 's:'||o.id AS k, o.created_at AS at, 'suggestion' AS kind,
       CASE WHEN max(d.status='confirmed') THEN 'confirmed' ELSE 'unconfirmed' END AS state
FROM offers o JOIN deliveries d ON d.offer_id=o.id
WHERE o.shadow=0 AND (d.status='confirmed' OR (d.status='unconfirmed' AND
      (d.transport NOT LIKE 'native:%' OR d.error='native:taken')))
GROUP BY o.id
UNION ALL
SELECT 'r:'||id, created_at, slot, state FROM rhythm_runs
WHERE mode='live' AND state IN ('confirmed','unconfirmed') AND outcome IN ('sent','unconfirmed')
  AND NOT EXISTS (SELECT 1 FROM offers o WHERE o.item_ref = 'rhythm:'||rhythm_runs.slot||':'||rhythm_runs.id)
UNION ALL
SELECT 'd:'||id, created_at, 'digest', state FROM digest_items WHERE state IN ('confirmed','unconfirmed')
UNION ALL
SELECT 'p:'||id, at, 'checkin', CASE WHEN outcome='sent' THEN 'confirmed' ELSE 'unconfirmed' END
FROM day_events WHERE shadow=0 AND kind='ping' AND outcome IN ('sent','unconfirmed')
UNION ALL
SELECT 'f:'||id, sent_at, 'followup', CASE WHEN message_id IS NOT NULL THEN 'confirmed' ELSE 'unconfirmed' END
FROM followups WHERE sent_at IS NOT NULL
UNION ALL
SELECT 'm:'||id, reminded_at, 'reminder', CASE WHEN reminder_message_id IS NOT NULL THEN 'confirmed' ELSE 'unconfirmed' END
FROM followups WHERE reminded_at IS NOT NULL
UNION ALL
SELECT 'b:'||id, sent_at, 'reset', CASE WHEN message_id IS NOT NULL THEN 'confirmed' ELSE 'unconfirmed' END
FROM support_resets WHERE sent_at IS NOT NULL AND state NOT IN ('send_claimed','refused')
"""


def _index(conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='prior_checkins'").fetchone():
        return INDEX
    return INDEX + """
    UNION ALL SELECT 'a:'||followup_id, sent_at, 'followup',
        CASE WHEN sent_ok THEN 'confirmed' ELSE 'unconfirmed' END FROM prior_checkins WHERE sent_at IS NOT NULL
    UNION ALL SELECT 'z:'||followup_id, reminded_at, 'reminder',
        CASE WHEN reminded_ok THEN 'confirmed' ELSE 'unconfirmed' END FROM prior_checkins WHERE reminded_at IS NOT NULL
    """


def _rating_key(key):
    # Keep the original rating keyed by send time even after the active row moves on.
    return {'a': 'f', 'z': 'm'}.get(key[0], key[0]) + key[1:]


def _rhythm_run(item_ref):
    """``rhythm:<slot>:<run>`` -> the canonical run pk for a host-relayed Rhythm offer, else None."""
    parts = str(item_ref or '').split(':')
    if len(parts) == 3 and parts[0] == 'rhythm' and parts[2].isascii() and parts[2].isdecimal():
        return int(parts[2])
    return None


def _safe_text(ctx, row, source, pk):
    text = row['text']
    if not isinstance(text, str) or not text.strip() or len(text) > 8000 or secrets.contains(text):
        return None
    if source == 's':
        if row['lane'] != 'personal' or sender.offer_taint(ctx.conn, pk):
            return None
        if row['candidate_id'] is not None:
            cand = ctx.conn.execute('SELECT lane, local_only FROM candidates WHERE id=?', (row['candidate_id'],)).fetchone()
            if not cand or cand['lane'] != 'personal' or cand['local_only'] != 0:
                return None
    else:
        if source == 'r':
            # Only v2 and v3 record the facts actually shown to the model. Never infer
            # provenance from a clean tick or assume an unknown version is safe.
            if row['prompt_version'] not in ('rhythm-v2', 'rhythm-v3'):
                return None
            try:
                items = json.loads(row['items'])
            except (TypeError, ValueError, RecursionError):
                return None
            if not isinstance(items, list) or any(
                    not isinstance(item, dict) or item.get('lane') != 'personal' or item.get('local_only')
                    for item in items):
                return None
        if source == 'r' and ctx.conn.execute(
                "SELECT 1 FROM rhythm_items WHERE run_id=? AND (lane!='personal' OR local_only!=0)",
                (row['run_id'],)).fetchone():
            return None
        if source == 'd':
            if row['offer_id'] is not None:
                offer = ctx.conn.execute('SELECT * FROM offers WHERE id=?', (row['offer_id'],)).fetchone()
                if offer is None or not _safe_text(ctx, offer, 's', row['offer_id']):
                    return None
            if row['day_plan_id'] is not None or row['rhythm_run_id'] is not None:
                return None
        snapshot_id = 'rhythm-' + row['run_id'] if source == 'r' else row['tick_id']
        snap = store.get_snapshot(ctx.conn, snapshot_id)
        if not snap or validate.work_tainted(snap['records'], snap['facts']):
            return None
    try:
        goals.check_work_text(ctx, text)
    except goals.GoalError:
        return None
    return text


def _item(ctx, index):
    key, at, kind, state = index
    source, number = key.split(':')
    pk = int(number)
    conn = ctx.conn
    if source in ('p', 'f', 'm', 'b', 'a', 'z'):
        # These streams have no independent feedback field. Never reuse reply,
        # decision or action columns. Sent time distinguishes later follow-ups.
        labels = []
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='output_ratings'").fetchone():
            labels = [tuple(x) for x in conn.execute(
                'SELECT label, recorded_at FROM output_ratings WHERE output_key=? AND at=?', (_rating_key(key), at))]
        # No verifiable safe text for support messages or work-mixed plans.
        row = {'text': None}
    elif source == 's':
        row = conn.execute('SELECT * FROM offers WHERE id=?', (pk,)).fetchone()
        labels = [tuple(f) for f in conn.execute(
            'SELECT label,source,recorded_at,reaction FROM feedback WHERE offer_id=? ORDER BY recorded_at DESC,id DESC',
            (pk,))]
    else:
        table = {'r':'rhythm_runs', 'd':'digest_items'}[source]
        row = conn.execute(f'SELECT * FROM {table} WHERE id=?', (pk,)).fetchone()
        labels = [(row['label'], source, row['labelled_at'], row['reaction'])]
    current = next((x[0] for x in labels if x[0] != 'no_reaction'), None)
    text = _safe_text(ctx, row, source, pk)
    version = [key, at, state, kind, row['text'], labels, text is not None]
    revision = hashlib.sha256(json.dumps(version, ensure_ascii=True).encode()).hexdigest()
    return dict(key=key, at=store.iso(store.parse_iso(at)), kind=kind, state=state, text=text,
                rating=current if current in RATINGS else None, revision=revision)


def _context(conn, data):
    if store.schema_version(conn) != store.SCHEMA_VERSION:
        raise ValueError('schema')
    return goals.Ctx(conn=conn, data=data, now=datetime.now(timezone.utc), actor='controls', writable=False,
                     tz=ZoneInfo("UTC"))


def _list(data, before):
    with stable_read(data) as conn:
        if conn is None:
            return dict(items=[], next=None)
        ctx = _context(conn, data)
        query = 'SELECT * FROM (' + _index(conn) + ')'
        args = ()
        if before is not None:
            stamp, key = before.split('|')
            if not re.fullmatch('[srdpfmbaz]:[1-9][0-9]{0,18}', key) or store.iso(store.parse_iso(stamp)) != stamp:
                raise ValueError('cursor')
            query += ' WHERE (at,k)<(?,?)'
            args = (stamp,key)
        rows = conn.execute(query + ' ORDER BY at DESC,k DESC LIMIT 21', args).fetchall()
        items = [_item(ctx, row) for row in rows[:PAGE]]
        cursor = rows[PAGE-1][1] + '|' + rows[PAGE-1][0] if len(rows)>PAGE else None
        return dict(items=items, next=cursor)


def _rate(data, key, revision, rating):
    if not re.fullmatch('[srdpfmbaz]:[1-9][0-9]{0,18}', key) or rating not in RATINGS:
        raise ValueError('invalid')
    source, number = key.split(':')
    path = store.db_path(data)
    conn = sqlite3.connect(path.as_uri()+'?mode=rw', uri=True, timeout=2)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('PRAGMA trusted_schema=OFF')
        conn.execute('PRAGMA foreign_keys=ON')
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            ctx = _context(conn, data)
            if controls._held(data, ctx.now):
                raise ValueError('held')
            index = conn.execute('SELECT * FROM (' + _index(conn) + ') WHERE k=?', (key,)).fetchone()
            if not index or _item(ctx, index)['revision'] != revision:
                raise ValueError('stale')
            if source in ('p', 'f', 'm', 'b', 'a', 'z'):
                conn.execute("CREATE TABLE IF NOT EXISTS output_ratings("
                             "output_key TEXT NOT NULL, at TEXT NOT NULL, label TEXT NOT NULL "
                             "CHECK(label IN ('useful','not_useful')), recorded_at TEXT NOT NULL, "
                             "PRIMARY KEY(output_key,at))")
                conn.execute("INSERT INTO output_ratings VALUES(?,?,?,?) ON CONFLICT(output_key,at) "
                             "DO UPDATE SET label=excluded.label, recorded_at=excluded.recorded_at",
                             (_rating_key(key), index[1], rating, ctx.now.isoformat()))
            elif source == 's':
                store.set_feedback(conn, int(number), rating, ctx.now, source='native_owner')
                offer = conn.execute('SELECT item_ref FROM offers WHERE id=?', (int(number),)).fetchone()
                run = _rhythm_run(offer['item_ref']) if offer is not None else None
                if run is not None:
                    from . import rhythm
                    rhythm.on_label(conn, run, rating, None, ctx.now)
            else:
                from . import rhythm
                run = int(number)
                if source == 'd':
                    run = conn.execute('SELECT rhythm_run_id FROM digest_items WHERE id=?', (int(number),)).fetchone()[0]
                    conn.execute('UPDATE digest_items SET label=?, reaction=NULL, labelled_at=? WHERE id=?',
                                 (rating, store.iso(ctx.now), int(number)))
                if run is not None and rhythm.on_label(conn, run, rating, None, ctx.now) is None:
                    raise ValueError('missing_run')
            if _item(ctx, index)['rating'] != rating or controls._held(data, datetime.now(timezone.utc)):
                raise ValueError('refused')
        return {'saved':True}
    finally:
        conn.close()


def command(data, op, **args):
    if data.name != 'workspace' or data.parent.name != 'ruby' or data.resolve(strict=True) != data:
        raise ValueError('workspace')
    permissions.check_dir(data, private=False)
    for suffix in ('','-shm','-wal','-journal'):
        permissions.check_file(data / ('ruby.db' + suffix), private=False)
    if op == 'list':
        return _list(data, **args)
    if op == 'rate':
        return _rate(data, **args)
    raise ValueError('operation')