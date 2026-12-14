"""S13 learned need-patterns (``ruby/patterns.py``): genericness validator, lifecycle, matching, hints budget,
export / import round trip and shipped packs.

Every record and pattern here is invented; no real names or places.
"""
from __future__ import annotations

import json

import pytest

from conftest import et
from judge_helpers import bill, cal, mail, task
from ruby import patterns, store

NOW = et(2026, 11, 23, 9, 0)


def base_pattern(**over):
    p = {
        "signals": [{"source": "todoist", "where": {"overdue": True}, "min_count": 3, "group_by": "project"}],
        "need_type": "overdue_pileup",
        "offer_shape": "point out the pile of overdue tasks and offer to spread them over the next days",
        "action_type": "todoist.reschedule",
        "lane_scope": ["personal", "business"],
    }
    p.update(over)
    return p


@pytest.fixture
def conn(data_dir):
    c = store.open_store(data_dir)
    yield c
    c.close()


# ---------- genericness validator ----------

def test_generic_pattern_passes():
    ok, code = patterns.check_generic(base_pattern())
    assert ok, code


@pytest.mark.parametrize("shape, code", [
    ("remind about the dentist with Doctor Lindqvist", "offer_shape"),        # a capitalised name
    ("ask about the 289 renewal", "offer_shape"),                             # a number tied to a person/bill
    ("call 555-0142 about it", "offer_shape"),
    ("write to someone at mail.example about it", "offer_shape"),            # domain / address-like
    ("see https://example.org", "offer_shape"),
    ("mention the payment to tessa", "deny_term"),                           # configured employee name
    ("check the northwind audit item", "deny_term"),                          # a WORK-mapped name
    ("point out the claimant review", "deny_term"),                           # WORK record content
])
def test_validator_rejects_personal_and_work_content(shape, code):
    deny = patterns.DenyTerms(["Tessa", "Northwind", "claimant"])
    ok, got = patterns.check_generic(base_pattern(offer_shape=shape), deny)
    assert not ok and got == code


def test_validator_rejects_secret_like_and_overlong_text():
    ok, code = patterns.check_generic(base_pattern(offer_shape="token " + "a" * 200))
    assert not ok and code == "offer_shape"


def test_validator_rejects_personal_need_type_and_unknown_vocabulary():
    assert patterns.check_generic(base_pattern(need_type="Maya_birthday"))[1] == "need_type"
    assert patterns.check_generic(base_pattern(need_type="tessa_pay"), patterns.DenyTerms(["tessa"]))[1] == "deny_term"
    bad_feature = base_pattern(signals=[{"source": "todoist", "where": {"title": "garage"}, "min_count": 1}])
    assert patterns.check_generic(bad_feature)[1] == "signals"           # no free text anywhere in signals
    bad_source = base_pattern(signals=[{"source": "facebook", "min_count": 1}])
    assert patterns.check_generic(bad_source)[1] == "signals"
    bad_group = base_pattern(signals=[{"source": "todoist", "min_count": 2, "group_by": "title"}])
    assert patterns.check_generic(bad_group)[1] == "signals"
    huge = base_pattern(signals=[{"source": "todoist", "min_count": 5000}])
    assert patterns.check_generic(huge)[1] == "signals"
    extra = dict(base_pattern(), note="Maya likes this")
    assert patterns.check_generic(extra)[1] == "schema"


def test_validator_work_scope_is_pointer_only_and_never_acts():
    work = base_pattern(lane_scope=["work"], need_type="work_pointer", action_type=None)
    assert patterns.check_generic(work)[1] == "work_shape"
    assert patterns.check_generic({**work, "offer_shape": patterns.WORK_SHAPE})[0]
    assert patterns.check_generic({**work, "offer_shape": patterns.WORK_SHAPE,
                                   "action_type": "todoist.reschedule"})[1] == "action_type"
    assert patterns.check_generic(base_pattern(action_type="email.send"))[1] == "action_type"


def test_deny_terms_from_runtime_config(data_dir, conn):
    (data_dir / "collectors.json").write_text(json.dumps({
        "schema": "ruby-collectors/v1",
        "calendar": {"calendars": {"Copperleaf": "business", "Northwind": "work"}},
        "todoist": {"projects": {"Garden crew": "business"}},
        "lane_labels": {"work": "Kestrel"},
    }))
    (data_dir / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", "employee_names": ["Tessa Brook"],
                                                     "home_address": ["12 Harbor Lane"]}))
    store.save_snapshot(conn, "t1", NOW, "weekday", [task("u1", "2026-11-23", lane="work", title="Claimant interview")],
                        [])
    deny = patterns.deny_terms(data_dir, conn, NOW)
    # The configured (organisation-specific) work-lane label is denied; the built-in lane id ``work`` is a generic
    # word of Ruby's closed vocabulary (need type ``work_pointer``) and is therefore not a deny term.
    for word in ("copperleaf", "northwind", "garden crew", "tessa", "harbor", "kestrel"):
        assert deny.hits(word), word
    assert "work" in patterns.CLOSED_VOCAB and not deny.hits("work")
    assert not deny.hits("claimant")   # WORK snapshot token: work_tokens source removed 2026-12-04 (design decision)
    assert not deny.hits("overdue tasks")


# ---------- lifecycle ----------

def test_lifecycle_propose_strengthen_weaken_retire(conn):
    pid = patterns.propose(conn, base_pattern(), origin="live", now=NOW)
    row = patterns.get(conn, pid)
    assert row["status"] == "candidate" and row["origin"] == "live"
    assert patterns.propose(conn, base_pattern(), origin="live", now=NOW) == pid  # same content, same id
    assert patterns.add_evidence(conn, pid, "useful", "offer:1", NOW)
    assert not patterns.add_evidence(conn, pid, "useful", "offer:1", NOW)       # idempotent by evidence key
    patterns.add_evidence(conn, pid, "missed", "miss:a", NOW)
    row = patterns.get(conn, pid)
    assert row["status"] == "active" and row["useful"] == 1 and row["missed"] == 1
    c_active = row["confidence"]
    for i in range(3):
        patterns.add_evidence(conn, pid, "not_useful", f"offer:n{i}", NOW)
    row = patterns.get(conn, pid)
    assert row["confidence"] < c_active and row["status"] == "candidate"        # weakened, demoted
    for i in range(3, 8):
        patterns.add_evidence(conn, pid, "not_useful", f"offer:n{i}", NOW)
    assert patterns.get(conn, pid)["status"] == "retired"                      # auto-retired
    patterns.add_evidence(conn, pid, "useful", "offer:late", NOW)
    assert patterns.get(conn, pid)["status"] == "retired"                      # retired is sticky


def test_manual_retire_and_retired_never_match(conn):
    pid = patterns.propose(conn, base_pattern(), origin="gym", now=NOW, status="active")
    recs = [task(i, "2026-11-20", overdue=True, title="Chore") for i in range(3)]
    for r in recs:
        r["project"] = "Home"
    assert [h.pattern["id"] for h in patterns.match(conn, recs, NOW)] == [pid]
    assert patterns.retire(conn, pid, "owner", NOW)
    assert patterns.match(conn, recs, NOW) == []


def test_propose_refuses_non_generic(conn):
    with pytest.raises(patterns.NotGeneric):
        patterns.propose(conn, base_pattern(offer_shape="ask Maya about it"), origin="live", now=NOW)
    assert conn.execute("SELECT count(*) FROM patterns").fetchone()[0] == 0


# ---------- matching ----------

def _proj(r, project):
    r["project"] = project
    return r


def test_match_group_by_min_count_and_lane_scope(conn):
    pid = patterns.propose(conn, base_pattern(), origin="live", now=NOW, status="active")
    spread = [_proj(task(i, "2026-11-20", overdue=True), f"P{i}") for i in range(3)]   # 3 overdue, 3 projects
    assert patterns.match(conn, spread, NOW) == []
    one = [_proj(task(i, "2026-11-20", overdue=True), "Home") for i in range(3)]
    hits = patterns.match(conn, one, NOW)
    assert hits and hits[0].pattern["id"] == pid and set(hits[0].refs) == {r["ref"] for r in one}
    work = [task(f"u{i}", "2026-11-20", overdue=True, lane="work") for i in range(5)]
    assert patterns.match(conn, work, NOW) == []                                         # outside lane scope


def test_match_multi_signal_and_due_window(conn):
    p = base_pattern(signals=[{"source": "bills", "where": {"due_within_days": 30}, "min_count": 1},
                              {"source": "mail", "where": {"unread": True}, "min_count": 1}],
                     need_type="renewal_charge", action_type=None,
                     offer_shape="point out the coming renewal and offer to help decide whether to keep it")
    pid = patterns.propose(conn, p, origin="gym", now=NOW, status="active")
    b = bill("b1", "2026-12-10")
    assert patterns.match(conn, [b], NOW) == []                                         # needs both signals
    hits = patterns.match(conn, [b, mail(1, "Your plan renews soon")], NOW)
    assert [h.pattern["id"] for h in hits] == [pid] and set(hits[0].refs) == {"bill:b1", "mail:1"}
    far = bill("b2", "2027-03-01")
    assert patterns.match(conn, [far, mail(1, "x")], NOW) == []


def test_top_k_orders_by_strength_and_limits(conn):
    ids = []
    preds = {"todoist": {"due_within_days": 7}, "calendar": {"due_within_days": 7}, "mail": {"unread": True},
             "bills": {"due_within_days": 7}}   # S14.2: a degenerate (predicate-free, min_count 1) pattern never matches
    for i, src in enumerate(("todoist", "calendar", "mail", "bills")):
        sig = [{"source": src, "where": preds[src], "min_count": 1}]
        pid = patterns.propose(conn, base_pattern(signals=sig, action_type=None, need_type="deadline_risk"),
                               origin="gym", now=NOW, status="active")
        for j in range(i + 1):
            patterns.add_evidence(conn, pid, "useful", f"k{i}-{j}", NOW)
        ids.append(pid)
    recs = [task(1, "2026-11-24"), cal("e1", "2026-11-23T15:00:00-05:00"), mail(1, "hello"), bill("b", "2026-11-25")]
    hits = patterns.match(conn, recs, NOW, k=2)
    assert [h.pattern["id"] for h in hits] == [ids[3], ids[2]]


def test_render_hints_bounded_and_content_free(conn):
    for i in range(6):
        sig = [{"source": "todoist", "min_count": 1, "where": {"due_within_days": i + 1}}]
        patterns.propose(conn, base_pattern(signals=sig), origin="gym", now=NOW, status="active")
    recs = [task(1, "2026-11-23", title="Secret garden plan")]
    hits = patterns.match(conn, recs, NOW, k=8)
    text, used = patterns.render_hints(hits, max_chars=400)
    assert len(text) <= 400 and 0 < len(used) < len(hits)
    assert "Secret garden" not in text and "todoist:1" in text


# ---------- export / import ----------

def test_export_import_round_trip(data_dir, tmp_path, conn):
    a = patterns.propose(conn, base_pattern(), origin="live", now=NOW)
    for i in range(3):
        patterns.add_evidence(conn, a, "useful", f"o{i}", NOW)
    b = patterns.propose(conn, base_pattern(need_type="deadline_risk", signals=[{"source": "reminders",
                                                                                "min_count": 1}]),
                         origin="gym", now=NOW)
    patterns.retire(conn, b, "test", NOW)
    pack = patterns.export_pack(conn, now=NOW)
    assert pack["schema"] == patterns.PACK_SCHEMA and [p["id"] for p in pack["patterns"]] == [a]
    full = patterns.export_pack(conn, include_retired=True, now=NOW)
    assert {p["id"] for p in full["patterns"]} == {a, b}
    other = tmp_path / "other"
    other.mkdir()
    c2 = store.open_store(other)
    res = patterns.import_pack(c2, json.loads(json.dumps(full)), now=NOW)
    assert res["imported"] == 2 and res["rejected"] == {}
    again = patterns.export_pack(c2, include_retired=True, now=NOW)
    strip = lambda ps: sorted(({k: v for k, v in p.items() if k not in ("created_at", "updated_at")} for p in ps),
                              key=lambda p: p["id"])
    assert strip(again["patterns"]) == strip(full["patterns"])
    assert patterns.import_pack(c2, full, now=NOW)["imported"] == 0                     # idempotent
    assert patterns.get(c2, a)["useful"] == 3
    c2.close()


def test_import_rejects_non_generic_entries_and_bad_schema(conn):
    good = patterns.pattern_doc(base_pattern(), origin="gym", now=NOW)
    bad = patterns.pattern_doc(base_pattern(offer_shape="ask Maya Calloway about it"), origin="gym", now=NOW)
    res = patterns.import_pack(conn, {"schema": patterns.PACK_SCHEMA, "patterns": [good, bad]}, now=NOW)
    assert res["imported"] == 1 and res["rejected"] == {"offer_shape": 1}
    with pytest.raises(patterns.PackError):
        patterns.import_pack(conn, {"schema": "something-else", "patterns": []}, now=NOW)
    tampered = dict(good, id="p0000000000000000")
    assert patterns.import_pack(conn, {"schema": patterns.PACK_SCHEMA, "patterns": [tampered]},
                                now=NOW)["rejected"] == {"id": 1}


def test_shipped_packs_import_once(tmp_path, conn):
    packs = tmp_path / "packs"
    packs.mkdir()
    doc = {"schema": patterns.PACK_SCHEMA, "patterns": [patterns.pattern_doc(base_pattern(), origin="gym", now=NOW,
                                                                             status="active")]}
    (packs / "gym.json").write_text(json.dumps(doc))
    assert patterns.ensure_packs(conn, NOW, root=packs) == {"packs": 1, "imported": 1}
    assert patterns.ensure_packs(conn, NOW, root=packs) == {"packs": 0, "imported": 0}
    assert [p["origin"] for p in patterns.listing(conn)] == ["gym"]


def test_repo_ships_no_pattern_content():
    from conftest import REPO
    assert sorted(p.name for p in (REPO / "ruby" / "packs").glob("*.json")) == []


def test_committed_gym_learned_pack_is_generic_and_imports_cleanly(conn):
    """The pack used for the S13 gym "after" runs (learned from train-only outcomes) is a committed,
    reproducible fixture: every entry passes the genericness validator and imports without rejects."""
    from pathlib import Path
    doc = json.loads((Path(__file__).parent / "fixtures" / "gym-learned-pack.json").read_text())
    assert doc["schema"] == patterns.PACK_SCHEMA and doc["patterns"]
    for p in doc["patterns"]:
        assert p["origin"] == "gym"
        ok, code = patterns.check_generic(p)
        assert ok, (p["id"], code)
    res = patterns.import_pack(conn, doc, now=NOW)
    assert res["rejected"] == {} and res["imported"] == len(doc["patterns"])
