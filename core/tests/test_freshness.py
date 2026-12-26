"""``ruby.freshness.assess``: a bounded, read-only look at the local store right before an offer is claimed.

Synthetic rows only, written through Ruby's own store paths (``store.create_offer``, the scan candidate shape,
``extract._settle``). ``stale`` needs the offer's exact linked candidate, the personal lane on both, and dated settle
evidence written after the draft; everything else that is not plainly open is ``unknown``.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timedelta

import pytest

from ruby import extract, freshness, store
from conftest import et

T0 = et(2026, 12, 20, 9, 0)
DRAFT = T0 + timedelta(hours=1)
NOW = T0 + timedelta(hours=3)


@pytest.fixture
def conn(tmp_path):
    c = store.open_store(tmp_path / "data")
    yield c
    c.close()


def _candidate(conn, *, ref="task:water-plants", lane="personal", source="session_scan", status="open",
               payload=None, expires_at=None, at=T0) -> int:
    return conn.execute(
        "INSERT INTO candidates(item_ref, lane, source, status, expires_at, payload, created_at, kind, text, "
        "session_ref, message_ref, confidence, scan_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ref, lane, source, status, store.iso(expires_at) if expires_at else None, payload, store.iso(at),
         "commitment", "water the plants", "sess-1", "msg-1", 0.9, "scan-1")).lastrowid


def _offer(conn, cid, *, ref="task:water-plants", lane="personal", source="session_scan", at=DRAFT) -> int:
    return store.create_offer(conn, tag=store.next_offer_tag(conn), lane=lane, item_ref=ref,
                              text="Want to water the plants now?", now=at, candidate_id=cid,
                              item_source=source, item_key=ref)


def _settle(conn, cid, status="done", at=DRAFT + timedelta(minutes=30)):
    conn.execute("BEGIN IMMEDIATE")
    assert extract._settle(conn, cid, status, "msg-2", at) == 1
    conn.execute("COMMIT")


# ---------- positive paths ----------

def test_open_linked_personal_candidate_is_current(conn):
    cid = _candidate(conn)
    assert freshness.assess(conn, _offer(conn, cid), NOW) == "current"


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_settled_after_draft_on_exact_personal_link_is_stale(conn, status):
    cid = _candidate(conn)
    oid = _offer(conn, cid)
    _settle(conn, cid, status)
    row = conn.execute("SELECT status, payload FROM candidates WHERE id = ?", (cid,)).fetchone()
    assert row["status"] == status and json.loads(row["payload"])["settled"]["message_ref"] == "msg-2"  # real shape
    assert freshness.assess(conn, oid, NOW) == "stale"


# ---------- date negatives ----------

def test_settled_before_draft_is_unknown(conn):
    cid = _candidate(conn)
    _settle(conn, cid, at=T0 + timedelta(minutes=10))
    assert freshness.assess(conn, _offer(conn, cid), NOW) == "unknown"


def test_settled_in_the_same_second_as_the_draft_is_unknown(conn):
    cid = _candidate(conn)
    oid = _offer(conn, cid)
    _settle(conn, cid, at=DRAFT)
    assert freshness.assess(conn, oid, NOW) == "unknown"


def test_settle_dated_after_now_is_unknown(conn):
    cid = _candidate(conn)
    oid = _offer(conn, cid)
    _settle(conn, cid, at=NOW + timedelta(minutes=1))
    assert freshness.assess(conn, oid, NOW) == "unknown"


def test_now_before_the_draft_is_unknown(conn):
    cid = _candidate(conn)
    oid = _offer(conn, cid)
    assert freshness.assess(conn, oid, DRAFT - timedelta(minutes=1)) == "unknown"


def test_expired_open_candidate_is_unknown_not_current(conn):
    cid = _candidate(conn, expires_at=NOW - timedelta(minutes=1))
    assert freshness.assess(conn, _offer(conn, cid), NOW) == "unknown"


# ---------- identity, lane and source negatives ----------

@pytest.mark.parametrize("lane", ["business", "work"])
def test_non_personal_lane_is_never_stale(conn, lane):
    cid = _candidate(conn, lane=lane)
    oid = _offer(conn, cid, lane=lane)
    assert freshness.assess(conn, oid, NOW) == "unknown"
    _settle(conn, cid)
    assert freshness.assess(conn, oid, NOW) == "unknown"


def test_lane_mismatch_between_offer_and_candidate_is_unknown(conn):
    cid = _candidate(conn, lane="business")
    oid = _offer(conn, cid, lane="personal")
    _settle(conn, cid)
    assert freshness.assess(conn, oid, NOW) == "unknown"


def test_item_ref_mismatch_is_unknown(conn):
    cid = _candidate(conn, ref="task:water-plants")
    oid = _offer(conn, cid, ref="task:call-dentist")
    _settle(conn, cid)
    assert freshness.assess(conn, oid, NOW) == "unknown"


def test_wrong_source_is_unknown(conn):
    cid = _candidate(conn, source="session_scan")
    oid = _offer(conn, cid, source="todoist")
    _settle(conn, cid)
    assert freshness.assess(conn, oid, NOW) == "unknown"


def test_unlinked_offer_is_unknown_even_when_a_same_ref_candidate_is_done(conn):
    cid = _candidate(conn)
    oid = _offer(conn, None)
    _settle(conn, cid)
    assert freshness.assess(conn, oid, NOW) == "unknown"


def test_dangling_candidate_link_is_unknown(conn):
    conn.execute("PRAGMA foreign_keys = OFF")
    oid = _offer(conn, 999)
    assert freshness.assess(conn, oid, NOW) == "unknown"


# ---------- evidence negatives: closed is not done, missing is not done ----------

def test_done_without_dated_settle_evidence_is_unknown(conn):
    cid = _candidate(conn, status="done")   # the commitments / follow-up close: status only, no settle record
    assert freshness.assess(conn, _offer(conn, cid), NOW) == "unknown"


def test_closed_candidate_is_unknown(conn):
    cid = _candidate(conn)
    oid = _offer(conn, cid)
    conn.execute("UPDATE candidates SET status = 'closed' WHERE id = ?", (cid,))
    assert freshness.assess(conn, oid, NOW) == "unknown"


@pytest.mark.parametrize("payload", [
    "{not json", json.dumps(["x"]), json.dumps({"settled": "yes"}),
    json.dumps({"settled": {"message_ref": "msg-2"}}),
    json.dumps({"settled": {"at": "2026-12-20T10:30:00+00:00"}}),
    json.dumps({"settled": {"message_ref": "msg-2", "at": "2026-12-20T10:30:00"}}),   # naive
    json.dumps({"settled": {"message_ref": "msg-2", "at": "soon"}}),
])
def test_malformed_settle_evidence_is_unknown(conn, payload):
    cid = _candidate(conn)
    oid = _offer(conn, cid)
    conn.execute("UPDATE candidates SET status = 'done', payload = ? WHERE id = ?", (payload, cid))
    assert freshness.assess(conn, oid, NOW) == "unknown"


def test_deleted_candidate_row_is_unknown(conn):
    cid = _candidate(conn)
    oid = _offer(conn, cid)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("DELETE FROM candidates WHERE id = ?", (cid,))
    assert freshness.assess(conn, oid, NOW) == "unknown"


# ---------- bad input and failures ----------

@pytest.mark.parametrize("offer_id", [12345, None, "1", True, 1.0])
def test_missing_or_odd_offer_id_is_unknown(conn, offer_id):
    _offer(conn, _candidate(conn))
    assert freshness.assess(conn, offer_id, NOW) == "unknown"


@pytest.mark.parametrize("now", [datetime(2026, 12, 20, 12, 0), None, "2026-12-20T12:00:00+00:00"])
def test_naive_or_missing_now_is_unknown(conn, now):
    cid = _candidate(conn)
    oid = _offer(conn, cid)
    _settle(conn, cid)
    assert freshness.assess(conn, oid, now) == "unknown"


def test_unusable_connection_is_unknown(conn):
    oid = _offer(conn, _candidate(conn))
    conn.close()
    assert freshness.assess(conn, oid, NOW) == "unknown"
    assert freshness.assess(None, oid, NOW) == "unknown"


def test_plain_tuple_rows_work(conn):
    cid = _candidate(conn)
    oid = _offer(conn, cid)
    _settle(conn, cid)
    raw = sqlite3.connect(conn.execute("PRAGMA database_list").fetchone()[2])   # no row_factory
    try:
        assert freshness.assess(raw, oid, NOW) == "stale"
    finally:
        raw.close()


# ---------- no side effects ----------

def test_read_only_silent_and_outside_any_transaction(conn, caplog):
    cid = _candidate(conn)
    oid = _offer(conn, cid)
    _settle(conn, cid)
    before = conn.total_changes
    snap = [tuple(r) for r in conn.execute("SELECT * FROM candidates")] + \
           [tuple(r) for r in conn.execute("SELECT * FROM offers")]
    with caplog.at_level(logging.DEBUG):
        assert freshness.assess(conn, oid, NOW) == "stale"
        assert freshness.assess(conn, oid + 1, NOW) == "unknown"
    assert conn.total_changes == before and not conn.in_transaction
    assert snap == [tuple(r) for r in conn.execute("SELECT * FROM candidates")] + \
        [tuple(r) for r in conn.execute("SELECT * FROM offers")]
    assert caplog.records == []


def test_assess_keeps_a_caller_transaction_open(conn):
    oid = _offer(conn, _candidate(conn))
    conn.execute("BEGIN IMMEDIATE")
    try:
        assert freshness.assess(conn, oid, NOW) == "current"
        assert conn.in_transaction
    finally:
        conn.execute("ROLLBACK")


def test_codes_are_the_fixed_set():
    assert freshness.CODES == ("current", "stale", "unknown")
