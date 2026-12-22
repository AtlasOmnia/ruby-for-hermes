"""Authenticated real-host round trip. Use a disposable Ruby workspace only."""
import subprocess
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import live_wal_readable

URL = "/api/plugins/ruby-controls/output-feedback"


def test_output_feedback(host, ruby_ws, monkeypatch):
    client, auth = host
    core = Path(os.environ["RC_RUBY_CORE"])
    monkeypatch.syspath_prepend(str(core))
    from ruby import store
    doc = dict(op="list", target_profile="ruby", before=None)
    assert client.post(URL, json=doc).status_code == 401
    def post(**kw):
        return client.post(URL, headers=auth, json=dict(target_profile="ruby", **kw))
    conn = None
    live = live_wal_readable()

    def fingerprint():
        # Closing a raw descriptor in this process can drop SQLite's POSIX locks.
        probe = """
import hashlib, pathlib, sys
for name in sys.argv[1:]:
    p = pathlib.Path(name)
    if p.exists():
        print(p.name, hashlib.sha256(p.read_bytes()).hexdigest())
"""
        return (sorted(p.name for p in ruby_ws.iterdir()),
                subprocess.check_output([sys.executable, "-I", "-B", "-S", "-c", probe, *files], timeout=10))

    def read_page(before):
        original = fingerprint()
        res = post(op="list", before=before)
        assert fingerprint() == original
        return res

    def page(before=None):
        nonlocal conn
        # Without a confined observer a live WAL is refused. Then let the last writer checkpoint
        # naturally before each positive read, including after fixture updates.
        checkpoint = conn is not None and not live
        if checkpoint:
            conn.close()
            assert not any(p.exists() for p in files[1:])
        res = read_page(before)
        assert res.status_code == 200, res.text
        assert "no-store" in res.headers["cache-control"]
        if checkpoint:
            conn = store.connect(files[0])
        return res.json()
    assert client.post(URL, headers=auth, json={**doc, "target_profile":"assistant"}).status_code != 200
    manifest = ruby_ws / "manifest.json"
    old = manifest.read_bytes() if manifest.exists() else None
    manifest.write_text(json.dumps(dict(repo=str(core), profile="ruby")))
    manifest.chmod(0o600)
    files = [ruby_ws / ("ruby.db" + suffix) for suffix in ("", "-wal", "-shm", "-journal")]
    for path in files:
        if path.exists():
            path.rename(path.with_suffix(path.suffix + ".preserved"))
    try:
        assert page() == {"items":[], "next":None}
        assert not any(p.exists() for p in files)
        conn = store.open_store(ruby_ws)
        now = datetime.now(timezone.utc)
        store.save_snapshot(conn, "demo", now, None, [], [])
        for i in range(22):
            text = "Private work title" if i == 21 else f"Return library book {i}"
            oid = store.create_offer(conn, tag=f"H{i+1}", lane="work" if i==21 else "personal",
                                     item_ref="tasks:demo", text=text, now=now, tick_id="demo")
            did = store.claim_send(conn, oid, now, transport="telegram", chat_id="private-id")
            store.finish_send(conn, oid, did, now, confirmed=True, message_id=str(i))
        conn.execute("INSERT INTO rhythm_runs(run_id,local_date,slot,day_type,mode,outcome,state,text,created_at,tick_id) "
                     "VALUES('test','2026-01-01','brief','weekday','live','sent','confirmed','Breakfast',?,'demo')", (store.iso(now),))
        conn.execute("INSERT INTO digest_items(local_date,kind,text,state,created_at,updated_at,tick_id) "
                     "VALUES('2026-01-01','overflow','Digest line','confirmed',?,?,'demo')", (store.iso(now),)*2)
        stamp = store.iso(now)
        conn.execute("INSERT INTO followups(kind,state,due_at,expires_at,agreed_at,sent_at,reminded_at,updated_at) "
                     "VALUES('reset','reminded',?,?,?,?,?,?)",(stamp,)*6)
        conn.execute("INSERT INTO day_events(local_date,plan_id,kind,outcome,at,shadow,mode) "
                     "VALUES('2026-01-01','demo','ping','sent',?,0,'live')",(stamp,))
        conn.commit()
        assert files[1].stat().st_size > 32 and files[2].is_file()
        if not live:
            refused = read_page(None)
            assert refused.status_code == 409
            assert refused.json() == {"ok": False, "code": "feedback_unavailable"}
        first = page()
        assert len(first["items"]) == 20 and first["next"]
        second = page(first["next"])
        rows = first["items"] + second["items"]
        assert not second["next"] and len(rows)==len({r['key'] for r in rows})==27
        assert 'Private work title' not in str(rows) and 'private-id' not in str(rows)
        def rate(row, rating="useful"):
            return post(op="rate", key=row["key"], revision=row["revision"], rating=rating)
        by = {r['key']:r for r in rows}
        assert by['s:22']['text'] is None
        assert by['s:21']['text']=='Return library book 20'
        assert rate(by['s:21'], 'approve').status_code != 200
        for key in ('s:21','d:1','r:1','p:1','f:1','m:1'):
            assert rate(by[key]).json() == {"saved":True}
            assert rate(by[key], 'not_useful').status_code != 200
        assert conn.execute('SELECT label FROM feedback WHERE offer_id=21').fetchone()[0]=='useful'
        assert conn.execute('SELECT label FROM rhythm_runs').fetchone()[0]=='useful'
        assert conn.execute('SELECT label FROM digest_items').fetchone()[0]=='useful'
        refreshed = page()
        rows = {r['key']:r for r in refreshed['items'] + page(refreshed['next'])['items']}
        assert all(rows[k]['rating']=='useful' for k in ('s:21','d:1','r:1','p:1','f:1','m:1'))
        assert rate(rows['s:21'],'not_useful').json()=={'saved':True}
        assert [r[0] for r in conn.execute('SELECT label FROM feedback')]==['not_useful']
        assert not list(conn.execute('SELECT * FROM proposals'))
        assert store.offer_state(conn,21)=='confirmed'
        # Previously issued tokens cannot override a newer rating in another client.
        assert rate(by['s:20']).json() == {'saved':True}
        assert rate(rows['s:20'],'not_useful').status_code != 200
        assert rate({**rows['s:2'], 'key':'s:3'}).status_code != 200
        (ruby_ws/'HOLD').touch()
        assert rate(rows['s:4']).status_code != 200
        (ruby_ws/'HOLD').unlink()
        assert conn.execute('SELECT count(*) FROM feedback').fetchone()[0] == 2
        assert conn.execute('SELECT count(*) FROM output_ratings').fetchone()[0] == 3
        def history():
            first = page()
            return {r['key']:r for r in first['items'] + page(first['next'])['items']}
        # The ordinary tick was clean but the actual prompt included work data.
        conn.execute("UPDATE rhythm_runs SET prompt_version='rhythm-v2' WHERE id=1")
        store.save_snapshot(conn, 'rhythm-test', now, None, [{'lane':'work','title':'confidential project'}], [])
        assert history()['r:1']['text'] is None
        conn.execute('UPDATE rhythm_runs SET tick_id=NULL WHERE id=1')
        store.save_snapshot(conn, 'rhythm-test', now, None, [], [])
        for version in (None, 'rhythm-v1', 'unknown'):
            conn.execute('UPDATE rhythm_runs SET prompt_version=? WHERE id=1', (version,))
            assert history()['r:1']['text'] is None
        conn.execute("UPDATE rhythm_runs SET prompt_version='rhythm-v2', items=? WHERE id=1",
                     (json.dumps([{'lane':'work'}]),))
        assert history()['r:1']['text'] is None
        conn.execute("UPDATE rhythm_runs SET items='[]' WHERE id=1")
        assert history()['r:1']['text']=='Breakfast'
        for i in (2,3):
            conn.execute("INSERT INTO rhythm_runs(run_id,local_date,slot,day_type,mode,outcome,state,created_at,label) "
                         "VALUES(?,'2026-01-01','brief','weekday','shadow','shadow',NULL,?,'not_useful')",(str(i),stamp))
        assert rate(history()['r:1'],'not_useful').json()=={'saved':True}
        assert conn.execute("SELECT count(*) FROM rhythm_mutes WHERE slot='brief'").fetchone()[0]==1
        conn.execute("UPDATE digest_items SET rhythm_run_id=2,kind='rhythm' WHERE id=1")
        assert rate(history()['d:1'],'useful').json()=={'saved':True}
        assert conn.execute('SELECT label FROM rhythm_runs WHERE id=2').fetchone()[0]=='useful'
        from ruby import followups
        followups._update(conn, 1, now, state='agreed', rescheduled=1, sent_at=None, reminded_at=None,
                          message_id=None, reminder_message_id=None)
        older = history()
        for kind in ('followup','reminder'):
            item, = [r for r in older.values() if r['kind']==kind]
            assert item['rating']=='useful'
            assert rate(item,'not_useful').json()=={'saved':True}
        assert conn.execute('SELECT count(*) FROM output_ratings').fetchone()[0]==3
        assert not conn.execute('SELECT reply FROM day_events WHERE reply IS NOT NULL').fetchone()
        assert post(op='list',before='forged').status_code != 200
    finally:
        if conn is not None:
            conn.close()
        for path in files:
            path.unlink(missing_ok=True)
            backup = path.with_suffix(path.suffix + '.preserved')
            if backup.exists():
                backup.rename(path)
        if old is None:
            manifest.unlink()
        else:
            manifest.write_bytes(old)