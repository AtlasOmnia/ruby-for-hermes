"""SQLite store: migrations, WAL, single-flight lease, offer state machine, record helpers."""
from __future__ import annotations

from datetime import timedelta

import pytest

from conftest import et
from ruby import store

TABLES = {"ticks", "candidates", "offers", "deliveries", "feedback", "learned_facts", "asks", "leases"}


def tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_migrations_create_schema_wal_and_are_idempotent(data_dir):
    conn = store.open_store(data_dir)
    assert TABLES <= tables(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    conn.execute("INSERT INTO asks(target, question, status, asked_at) VALUES ('t', 'q', 'pending', 'x')")
    conn.commit()
    store.migrate(conn)
    store.migrate(conn)
    conn.close()
    conn = store.open_store(data_dir)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION
    assert conn.execute("SELECT count(*) FROM asks").fetchone()[0] == 1


def test_newer_schema_refused(data_dir):
    conn = store.open_store(data_dir)
    conn.execute(f"PRAGMA user_version = {store.SCHEMA_VERSION + 1}")
    conn.close()
    with pytest.raises(store.SchemaError):
        store.open_store(data_dir)


def test_learned_facts_columns(data_dir):
    conn = store.open_store(data_dir)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(learned_facts)")}
    assert {"fact", "category", "source", "evidence_ref", "learned_at", "review_by", "confidence",
            "inferred"} <= cols
    cols = {r[1] for r in conn.execute("PRAGMA table_info(asks)")}
    assert {"target", "question", "answer", "tokens", "status"} <= cols


def test_lease_single_flight_and_stale_expiry(data_dir):
    conn = store.open_store(data_dir)
    t0 = et(2026, 11, 23, 9, 0)
    assert store.acquire_lease(conn, "tick", "a", ttl_s=600, now=t0) is True
    assert store.acquire_lease(conn, "tick", "b", ttl_s=600, now=t0 + timedelta(minutes=5)) is False
    store.release_lease(conn, "tick", "b")  # not the holder: no effect
    assert store.acquire_lease(conn, "tick", "b", ttl_s=600, now=t0 + timedelta(minutes=6)) is False
    # Stale lease (holder crashed) expires and is taken over.
    assert store.acquire_lease(conn, "tick", "b", ttl_s=600, now=t0 + timedelta(minutes=11)) is True
    store.release_lease(conn, "tick", "b")
    assert conn.execute("SELECT count(*) FROM leases").fetchone()[0] == 0
    assert store.acquire_lease(conn, "tick", "c", ttl_s=600, now=t0 + timedelta(minutes=12)) is True


def test_offer_state_machine(data_dir):
    conn = store.open_store(data_dir)
    now = et(2026, 11, 23, 9, 0)
    oid = store.create_offer(conn, tag="H1", lane="personal", item_ref="r1", text="x", now=now)
    assert store.offer_state(conn, oid) == "prepared"
    for state in ("send_claimed", "confirmed", "resolved"):
        store.transition_offer(conn, oid, state, now=now)
    assert store.offer_state(conn, oid) == "resolved"
    with pytest.raises(store.InvalidTransition):
        store.transition_offer(conn, oid, "expired", now=now)  # terminal

    oid2 = store.create_offer(conn, tag="H2", lane="personal", item_ref="r2", text="y", now=now)
    with pytest.raises(store.InvalidTransition):
        store.transition_offer(conn, oid2, "confirmed", now=now)  # must claim the send first
    store.transition_offer(conn, oid2, "send_claimed", now=now)
    store.transition_offer(conn, oid2, "unconfirmed", now=now)
    with pytest.raises(store.InvalidTransition):
        store.transition_offer(conn, oid2, "send_claimed", now=now)  # never retried blindly
    store.transition_offer(conn, oid2, "expired", now=now)
    assert store.offer_state(conn, oid2) == "expired"

    oid3 = store.create_offer(conn, tag="H3", lane="personal", item_ref="r3", text="z", now=now)
    store.transition_offer(conn, oid3, "expired", now=now)  # a prepared offer may lapse unsent
    with pytest.raises(store.InvalidTransition):
        store.transition_offer(conn, oid3, "bogus", now=now)
    with pytest.raises(KeyError):
        store.transition_offer(conn, 9999, "send_claimed", now=now)


def test_invalid_transition_does_not_mutate(data_dir):
    conn = store.open_store(data_dir)
    now = et(2026, 11, 23, 9, 0)
    oid = store.create_offer(conn, tag="H1", lane="personal", item_ref="r1", text="x", now=now)
    before = conn.execute("SELECT * FROM offers WHERE id=?", (oid,)).fetchone()
    with pytest.raises(store.InvalidTransition):
        store.transition_offer(conn, oid, "resolved", now=now + timedelta(minutes=1))
    assert conn.execute("SELECT * FROM offers WHERE id=?", (oid,)).fetchone() == before


def test_record_validation(data_dir):
    conn = store.open_store(data_dir)
    now = et(2026, 11, 23, 9, 0)
    oid = store.create_offer(conn, tag="H1", lane="personal", item_ref="r1", text="x", now=now)
    store.add_feedback(conn, oid, "useful", now=now, reaction="👍")
    with pytest.raises(ValueError):
        store.add_feedback(conn, oid, "great", now=now)
    store.add_learned_fact(conn, fact="f", category="routine", source="profile:example", evidence_ref="e",
                           now=now, confidence=0.5, inferred=True)
    with pytest.raises(ValueError):
        store.add_learned_fact(conn, fact="f", category="c", source="guess", evidence_ref="e", now=now)
    with pytest.raises(ValueError):
        store.add_ask(conn, target="t", question="q", now=now, status="sent_twice")
    with pytest.raises(ValueError):
        store.create_offer(conn, tag="H9", lane="mystery", item_ref="r", text="x", now=now)


def test_export_v1_views_are_installed_and_read_only(data_dir):
    import sqlite3

    conn = store.open_store(data_dir)
    views = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='view'")}
    expected = {"export_v1_candidates", "export_v1_offers", "export_v1_feedback", "export_v1_facts"}
    assert expected <= views
    for name in expected:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(f"INSERT INTO {name} DEFAULT VALUES")
    conn.close()


def test_export_v1_populated_views_exclude_private_rows_and_content(data_dir):
    from datetime import datetime, timezone

    conn = store.open_store(data_dir)
    now = datetime(2026, 11, 23, 14, 0, tzinfo=timezone.utc)

    def candidate(ref, lane="personal", local_only=0, text="Synthetic candidate"):
        cur = conn.execute(
            "INSERT INTO candidates(item_ref,lane,source,status,payload,created_at,kind,text,local_only) "
            "VALUES (?,?,?,'open',?,?,?,?,?)",
            (ref, lane, "ext:sample", "{\"excerpt\":\"EXCERPT_SECRET\",\"body\":\"BODY_SECRET\","
             "\"payload\":\"PAYLOAD_SECRET\"}", store.iso(now), "task", text, local_only),
        )
        return cur.lastrowid

    public_id = candidate("public:item", text="CANDIDATE_TEXT_SECRET")
    work_id = candidate("work:item", lane="work")
    local_id = candidate("local:item", local_only=1)
    cross_lane_id = candidate("cross-lane:item")

    def offer(candidate_id, ref, lane):
        offer_id = store.create_offer(
            conn, tag=f"T{candidate_id}", lane=lane, item_ref=ref, text="OFFER_BODY_SECRET", now=now,
            candidate_id=candidate_id, band="weekday",
        )
        store.set_feedback(conn, offer_id, "useful", now, reaction="👍")
        return offer_id

    public_offer = offer(public_id, "public:item", "personal")
    work_offer = offer(work_id, "work:item", "work")
    local_offer = offer(local_id, "local:item", "personal")
    cross_lane_offer = offer(cross_lane_id, "cross-lane:item", "work")

    def fact(text, lane="personal", local_only=0):
        cur = conn.execute(
            "INSERT INTO learned_facts(fact,category,source,learned_at,lane,local_only) VALUES (?,?,?,?,?,?)",
            (text, "synthetic", "session", store.iso(now), lane, local_only),
        )
        return cur.lastrowid

    public_fact = fact("Synthetic shareable fact")
    work_fact = fact("Synthetic WORK fact", lane="work")
    local_fact = fact("Synthetic local fact", local_only=1)

    rows = {
        name: conn.execute(f"SELECT * FROM {name}").fetchall()
        for name in ("export_v1_candidates", "export_v1_offers", "export_v1_feedback", "export_v1_facts")
    }
    assert {row["candidate_id"] for row in rows["export_v1_candidates"]} == {public_id, cross_lane_id}
    assert {row["offer_id"] for row in rows["export_v1_offers"]} == {public_offer}
    assert {(row["source"], row["item_ref"]) for row in rows["export_v1_feedback"]} == {
        ("ext:sample", "public:item")
    }
    assert {row["fact_id"] for row in rows["export_v1_facts"]} == {public_fact}
    assert not {work_id, local_id} & {row["candidate_id"] for row in rows["export_v1_candidates"]}
    assert not {work_offer, local_offer, cross_lane_offer} & {row["offer_id"] for row in rows["export_v1_offers"]}
    assert not {work_fact, local_fact} & {row["fact_id"] for row in rows["export_v1_facts"]}

    forbidden_columns = {"text", "body", "excerpt", "payload"}
    all_values = []
    for name, view_rows in rows.items():
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({name})")}
        assert forbidden_columns.isdisjoint(columns)
        all_values.extend(value for row in view_rows for value in tuple(row))
    serialized = repr(all_values)
    for secret in ("CANDIDATE_TEXT_SECRET", "OFFER_BODY_SECRET", "EXCERPT_SECRET", "BODY_SECRET", "PAYLOAD_SECRET"):
        assert secret not in serialized
    import sqlite3

    read_only = sqlite3.connect(f"{store.db_path(data_dir).as_uri()}?mode=ro", uri=True)
    read_only.row_factory = sqlite3.Row
    assert read_only.execute("SELECT count(*) FROM export_v1_candidates").fetchone()[0] == 2
    with pytest.raises(sqlite3.OperationalError):
        read_only.execute("INSERT INTO candidates(item_ref,lane,source,created_at) VALUES ('x','personal','test','x')")
    read_only.close()
    conn.close()
