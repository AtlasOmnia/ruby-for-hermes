"""Issue #46 tests: deterministic 3-tier context store eviction ('room for what matters')."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
import pytest

from ruby import context_store as cs

NOW = datetime(2026, 12, 30, 14, 0, tzinfo=timezone.utc)


def _payload(source: str, ident: str, kind: str, *, offset_min: int = 0) -> bytes:
    obs = (NOW - timedelta(minutes=offset_min)).isoformat()
    exp = (NOW + timedelta(days=14)).isoformat()
    return json.dumps({
        "schema": "ruby-context/v1", "source": source, "id": ident,
        "kind": kind, "text": f"{kind} item {ident}",
        "observed_at": obs, "expires_at": exp,
    }).encode("utf-8")


def _new_state(*sources: str) -> dict:
    st = cs.empty_state()
    st["enabled"] = True
    for s in sources:
        st["sources"].append(s)
    return st


def test_evicts_done_and_not_useful_first_without_tombstone():
    st = _new_state("src_a")
    for i in range(4):
        cs.import_payload(st, _payload("src_a", f"i{i}", "conversation", offset_min=40 - i), source="src_a", now=NOW, max_items=4)
    # Mark i2 done and i1 not_useful
    st["feedback"][cs.key("src_a", "i2")] = {"useful": 0, "not_useful": 0, "done": 1, "last_at": NOW.isoformat()}
    st["feedback"][cs.key("src_a", "i1")] = {"useful": 0, "not_useful": 1, "done": 0, "last_at": NOW.isoformat()}

    res, k = cs.import_payload(st, _payload("src_a", "i4", "conversation"), source="src_a", now=NOW, max_items=4)
    assert res == "stored" and k == cs.key("src_a", "i4")
    assert cs.key("src_a", "i2") not in st["items"]  # 'done' yielded first
    assert st["tombstones"].get("src_a", {}) == {}  # eviction never writes a deletion tombstone

    # Next import evicts 'not_useful' (i1)
    res2, _ = cs.import_payload(st, _payload("src_a", "i5", "conversation"), source="src_a", now=NOW, max_items=4)
    assert res2 == "stored" and cs.key("src_a", "i1") not in st["items"]


def test_issue46_repro_commitment_from_second_source_evicts_busiest_low_priority():
    st = _new_state("noisy_notes", "calendar_src")
    # Fill store with 5 conversation items from noisy_notes
    for i in range(5):
        cs.import_payload(st, _payload("noisy_notes", f"n{i}", "conversation", offset_min=100 - i * 10),
                          source="noisy_notes", now=NOW, max_items=5)
    # Protect n0 as 'useful' -> n1 (next oldest) should be evicted instead
    st["feedback"][cs.key("noisy_notes", "n0")] = {"useful": 1, "not_useful": 0, "done": 0, "last_at": NOW.isoformat()}

    res, k = cs.import_payload(st, _payload("calendar_src", "c1", "commitment"),
                               source="calendar_src", now=NOW, max_items=5)
    assert res == "stored" and k == cs.key("calendar_src", "c1")
    assert cs.key("noisy_notes", "n0") in st["items"]      # useful item protected!
    assert cs.key("noisy_notes", "n1") not in st["items"]  # oldest unprotected item from busiest source evicted!
    assert len(st["items"]) == 5


def test_full_store_of_active_commitments_still_refuses_store_full():
    st = _new_state("src_a", "src_b")
    for i in range(3):
        cs.import_payload(st, _payload("src_a", f"c{i}", "commitment", offset_min=30 - i),
                          source="src_a", now=NOW, max_items=3)
    with pytest.raises(cs.ContextError) as exc:
        cs.import_payload(st, _payload("src_b", "x1", "conversation"), source="src_b", now=NOW, max_items=3)
    assert exc.value.code == "store_full"
    with pytest.raises(cs.ContextError) as exc2:
        cs.import_payload(st, _payload("src_b", "c9", "commitment"), source="src_b", now=NOW, max_items=3)
    assert exc2.value.code == "store_full"
