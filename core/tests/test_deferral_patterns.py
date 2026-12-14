"""S14 (spec §16/§17): the closed pattern vocabulary gains the integer feature ``deferrals_min`` and the built-in
need type ``repeated_deferral``; the dream ``learn`` stage records one ``missed`` evidence per item that reached
``deferral_min`` deferrals without an offer in the 3 days before. The derived pattern carries no action.

Every record and pattern is invented; time is injected.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from acting_helpers import rec
from conftest import et
from ruby import judge, learn, patterns, store

NOW = et(2026, 11, 26, 9, 0)
NIGHT = "2026-11-26"
LO, HI = store.iso(et(2026, 11, 26)), store.iso(et(2026, 11, 27))
DAY = timedelta(days=1)


def pat(n=3, **over):
    p = {"signals": [{"source": "todoist", "where": {"deferrals_min": n}, "min_count": 1}],
         "need_type": "repeated_deferral", "offer_shape": patterns.OFFER_SHAPES["repeated_deferral"],
         "action_type": None, "lane_scope": ["personal"]}
    p.update(over)
    return p


@pytest.fixture
def conn(data_dir):
    c = store.open_store(data_dir)
    yield c
    c.close()


# ---------- vocabulary ----------

@pytest.mark.parametrize("v, ok", [(1, True), (20, True), (0, False), (21, False), (True, False), (3.0, False),
                                   ("3", False)])
def test_deferrals_min_bounds(v, ok):
    assert patterns.check_generic(pat(n=v))[0] is ok


def test_repeated_deferral_is_a_builtin_generic_shape_with_no_action():
    shape = patterns.OFFER_SHAPES["repeated_deferral"]
    assert "repeated_deferral" in patterns.NEED_TYPES and patterns.SHAPE_RE.match(shape)
    assert patterns.check_generic(pat(), patterns.DenyTerms(["Invented", "Garage"]))[0]
    where = patterns.propose_schema()["properties"]["patterns"]["items"]["properties"]["signals"]["items"][
        "properties"]["where"]["properties"]
    assert where["deferrals_min"] == {"type": "integer", "minimum": 1, "maximum": 20}
    assert patterns.describe_signals(pat()["signals"]) == ">=1 todoist (moved later >= 3 times)"


def test_match_reads_the_record_feature_only():
    p = {**patterns.pattern_doc(pat(), origin="live", now=NOW), "status": "active"}
    plain = rec(1, "Invented task", "2026-11-28", overdue=False)
    assert patterns.match([p], [plain], NOW) == []                       # observe mode: no field -> no hint
    assert patterns.match([p], [{**plain, "deferrals": 2}], NOW) == []
    hits = patterns.match([p], [{**plain, "deferrals": 3}], NOW)
    assert [h.refs for h in hits] == [["todoist:1"]]
    work = {**rec(2, "Invented work", "2026-11-28", lane="work", overdue=False), "deferrals": 5}
    assert patterns.match([p], [work], NOW) == []                         # outside lane scope


def test_pack_round_trip_and_older_install_rejects_only_that_pattern(conn, data_dir, monkeypatch):
    pid = patterns.propose(conn, pat(), origin="live", now=NOW)
    other = patterns.propose(conn, {"signals": [{"source": "todoist", "where": {"overdue": True}, "min_count": 3}],
                                    "need_type": "overdue_pileup", "action_type": None, "lane_scope": ["personal"]},
                             origin="live", now=NOW)
    pack = patterns.export_pack(conn, now=NOW)
    assert {p["id"] for p in pack["patterns"]} == {pid, other}
    c2 = store.open_store(data_dir.parent / "other")
    assert patterns.import_pack(c2, json.loads(json.dumps(pack)), now=NOW)["imported"] == 2
    c2.close()
    monkeypatch.setattr(patterns, "INT_FEATURES", {"due_within_days": (0, 90), "age_days_min": (0, 365)})  # 0.13
    c3 = store.open_store(data_dir.parent / "old")
    res = patterns.import_pack(c3, pack, now=NOW)
    assert res["imported"] == 1 and res["rejected"] == {"signals": 1}
    c3.close()


def test_derive_from_an_annotated_record():
    d = patterns.derive_from_record({**rec(1, "Invented task", "2026-11-28", overdue=False), "deferrals": 4}, NOW)
    assert d["need_type"] == "repeated_deferral" and d["action_type"] is None
    assert d["signals"][0]["where"]["deferrals_min"] == 4
    plain = patterns.derive_from_record(rec(1, "Invented task", "2026-11-28", overdue=False), NOW)
    assert plain["need_type"] == "deadline_risk" and "deferrals_min" not in plain["signals"][0]["where"]


# ---------- learn: deferral missed evidence ----------

def hist(conn, ref, n, at, lane="personal"):
    conn.execute("INSERT INTO item_history(ref, source, lane, first_seen, last_seen, last_due, deferrals, "
                 "last_deferred_at) VALUES (?, 'todoist', ?, ?, ?, '2026-11-30', ?, ?)",
                 (ref, lane, store.iso(at - 5 * DAY), store.iso(at), n, store.iso(at)))


def test_deferral_miss_once_per_item_without_action(conn):
    hist(conn, "todoist:1", 3, et(2026, 11, 26, 15))
    hist(conn, "todoist:2", 2, et(2026, 11, 26, 15))                   # below deferral_min
    hist(conn, "todoist:3", 5, et(2026, 11, 20, 15))                   # last deferral on another day
    out = learn.mine_deferrals(conn, LO, HI, 3)
    assert len(out) == 1
    p, key = out[0]
    assert key.startswith("miss:deferral:") and len(key) == len("miss:deferral:") + 12 and "todoist" not in key
    assert p == pat() and patterns.check_generic(p)[0]


def test_no_deferral_miss_when_ruby_offered_within_three_days(conn):
    hist(conn, "todoist:1", 3, et(2026, 11, 26, 15))
    store.create_offer(conn, tag="R1", lane="personal", item_ref="todoist:1", text="x", now=et(2026, 11, 24, 10))
    assert learn.mine_deferrals(conn, LO, HI, 3) == []


def _learn(conn, data_dir, jcfg):
    from ruby import dream
    cfg = dream.parse_config({"learn": {"model": False}})
    res = learn.collect(conn, NIGHT, cfg, NOW, {"jcfg": jcfg, "sessions_fn": lambda a, b: []}, LO, HI, data_dir)
    conn.execute("BEGIN IMMEDIATE")
    res["apply"]()
    conn.execute("COMMIT")
    return res["counts"]


def test_learn_records_deferral_evidence_idempotently_and_may_activate(conn, data_dir):
    jcfg = judge.parse_config({})
    hist(conn, "todoist:1", 3, et(2026, 11, 26, 15))
    c = _learn(conn, data_dir, jcfg)
    assert c["missed"]["deferral"] == 1 and c["evidence"]["missed"] == 1
    _learn(conn, data_dir, jcfg)                                          # re-run of the same night: no double count
    pid = patterns.pattern_id(pat())
    row = patterns.get(conn, pid)
    assert (row["missed"], row["status"], row["action_type"]) == (1, "candidate", None)
    hist(conn, "todoist:2", 4, et(2026, 11, 26, 16))
    _learn(conn, data_dir, jcfg)
    row = patterns.get(conn, pid)
    assert (row["missed"], row["status"]) == (2, "active")              # decision 3: missed evidence may activate


def test_recurring_completion_bulk_move_is_still_not_a_miss(conn):
    """SPEC-PREP probe 1 (fixed in S13.1; kept green here)."""
    at = et(2026, 11, 26, 10)
    store.save_snapshot(conn, "a", at, "weekday",
                        [rec(100 + i, f"Chore {i}", "2026-11-26", recurring=True, overdue=False) for i in range(3)], [])
    store.save_snapshot(conn, "b", at + timedelta(hours=6), "weekday",
                        [rec(100 + i, f"Chore {i}", "2026-11-27", recurring=True, overdue=False) for i in range(3)], [])
    assert learn.mine_reschedules(conn, LO, HI, 3) == []
