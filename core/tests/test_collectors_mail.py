"""Mail collector metadata: read-only Envelope Index, per-account lanes, WORK records pointer-only (output flag).

Bodies (spec §4 decision, 2026-11-27) are covered in test_collectors_mail_bodies.py; here the body loader
is a stub so nothing touches a real mail store.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3

import pytest

from collector_helpers import ACCOUNTS, NOW, build_mail_db
from ruby.collectors import mail

CFG = {"accounts": {"Home Mail Example": "personal", "me@biz.example": "business", "Work Mail Example": "work"},
       "unmapped_lane": "work", "since_h": 24, "limit": 100}


@pytest.fixture
def db(tmp_path):
    return build_mail_db(tmp_path / "Envelope Index")


def run(db, cfg=CFG):
    return mail.collect(cfg, NOW, open_index=lambda: mail.connect_ro(db), accounts=lambda uuids: ACCOUNTS,
                        load_body=lambda rowid, url: None)


def test_selects_unread_or_flagged_inbox_last_24h(db):
    res = run(db)
    refs = {r["ref"] for r in res.records if r["lane"] != "work"}
    assert refs == {"mail:10", "mail:11", "mail:12", "mail:15"}
    assert res.coverage == {"source": "mail", "ok": True, "error": None, "n": 6}


def test_personal_and_business_record_fields(db):
    r = {x["ref"]: x for x in run(db).records}
    m10 = r["mail:10"]
    assert m10["lane"] == "personal" and m10["sender_domain"] == "pals.example" and m10["sender_role"] == "person"
    assert m10["subject"] == "Dinner Saturday?" and m10["needs_reply"] is True and m10["unread"] is True
    assert m10["received"] == "2026-11-23T07:00:00-05:00"
    assert "friend@pals.example" not in json.dumps(m10) and "A Friend" not in json.dumps(m10)
    assert r["mail:11"]["sender_role"] == "automated" and r["mail:11"]["needs_reply"] is False
    assert r["mail:15"]["sender_role"] == "list" and r["mail:15"]["needs_reply"] is False
    m12 = r["mail:12"]
    assert m12["lane"] == "business" and m12["flagged"] is True and m12["subject"] == "Re: Quote for next week"


def test_work_lane_records_pointer_only_and_lane_tagged(db):
    work = {x["ref"]: x for x in run(db).records if x["lane"] == "work"}
    assert set(work) == {"mail:13", "mail:14"}
    for u in work.values():
        assert u["pointer_only"] is True and u["source"] == "mail"
        assert u["subject_hash"] == hashlib.sha256(" ".join(u["subject"].split()).casefold().encode()).hexdigest()[:12]
    assert work["mail:14"]["flagged"] is True and work["mail:14"]["unread"] is False
    personal = [x for x in run(db).records if x["lane"] != "work"]
    assert all(x.get("pointer_only") is False for x in personal)


def test_unmapped_account_uses_strict_default(db):
    cfg = {**CFG, "accounts": {"Home Mail Example": "personal"}}
    lanes = {x["ref"]: x["lane"] for x in run(db, cfg).records}
    assert lanes["mail:10"] == "personal"
    assert lanes["mail:12"] == "work"                      # biz account fell to the strict lane


def test_never_reads_index_snippets_and_never_writes(db, monkeypatch):
    seen = []
    real = mail.connect_ro

    def spy():
        conn = real(db)
        conn.set_trace_callback(seen.append)
        return conn
    mail.collect(CFG, NOW, open_index=spy, accounts=lambda u: ACCOUNTS, load_body=lambda r, u: None)
    sql = " ".join(seen).lower()
    assert "summary" not in sql and "searchable_message" not in sql
    assert not any(s.strip().lower().startswith(("insert", "update", "delete", "create", "drop")) for s in seen)


def test_connect_is_read_only(db):
    conn = mail.connect_ro(db)
    with pytest.raises(sqlite3.Error):
        conn.execute("DELETE FROM messages")


def test_store_unavailable_is_coverage(tmp_path):
    res = mail.collect(CFG, NOW, open_index=lambda: mail.connect_ro(tmp_path / "missing"), accounts=lambda u: {},
                       load_body=lambda r, u: None)
    assert res.coverage["ok"] is False and res.coverage["error"] == "store_unavailable" and res.records == []
