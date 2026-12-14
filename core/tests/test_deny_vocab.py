"""S14.5: the learn-stage deny list never blocks Ruby's own closed vocabulary (spec §16).

Synthetic only. The runtime deny list (``patterns.deny_terms``) is built from configured source names, learned-fact
proper nouns, WORK-lane snapshot tokens, employee names, home-address words and the lane label. Before S14.5 a real
configuration whose list / project names are ordinary words ("Family", "Health", "Tasks", ...) blocked every shipped
need type, so the dream ``learn`` stage could never store a mined missed-need pattern. Ruby's code-authored vocabulary
(``patterns.CLOSED_VOCAB``) is exempt; personal free text stays deny-checked exactly as before.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from acting_helpers import T0, rec
from conftest import REPO, et
from judge_helpers import make_router, ready_script, task
from ruby import dream, patterns, store

NOW = et(2026, 11, 26, 10, 0)
NIGHT = "2026-11-26"
FIRE = T0.replace(hour=1, minute=0)
DAY = et(2026, 11, 26, 10, 0)
PY = Path.home() / ".hermes" / "hermes-agent" / "venv" / "bin" / "python"


def _fact(conn, text, at=NOW):
    conn.execute("INSERT INTO learned_facts(fact, category, source, learned_at, confidence, inferred, topic, fact_key, "
                 "lane, local_only, updated_at, evidence_count, last_seen_at) VALUES "
                 "(?, 'other', 'memory', ?, 0.5, 1, 'misc', ?, 'personal', 0, ?, 1, ?)",
                 (text, store.iso(at), "k" + str(abs(hash(text)) % 10_000_000), store.iso(at), store.iso(at)))


def _colliding_runtime(data_dir, conn, *, label=None):
    """A synthetic runtime whose names are ordinary words that also occur in Ruby's own vocabulary."""
    doc = {
        "schema": "ruby-collectors/v1",
        "calendar": {"lanes": {"Family": "personal", "Health": "personal", "Travel": "personal",
                               "Copperleaf": "business", "Northwind": "work"}},
        "todoist": {"projects": {"Tasks": "personal", "Plan": "personal", "Follow up": "personal",
                                 "Family Plan": "personal", "Garden crew": "business"}},
        "reminders": {"lists": {"List": "personal", "Message": "personal"}},
    }
    if label:
        doc["lane_labels"] = {"work": label}
    (data_dir / "collectors.json").write_text(json.dumps(doc))
    (data_dir / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", "employee_names": ["Tessa Brook"],
                                                     "home_address": ["12 Harbor Lane"]}))
    _fact(conn, "Keeps the Family Task list and the Message Point notes together.")
    _fact(conn, "Prefers the Health follow-up with Doctor Lindqvist on Mondays.")
    store.save_snapshot(conn, "t-work", NOW, "weekday",
                        [task("u1", "2026-11-26", lane="work", title="Claimant schedule review"),
                         task("u2", "2026-11-26", lane="work", title="Schedule the plan for the deadline")], [])


def _shape_pattern(need_type, shape, scope=("personal",)):
    return {"signals": [{"source": "todoist", "min_count": 1}], "need_type": need_type, "offer_shape": shape,
            "action_type": None, "lane_scope": list(scope)}


@pytest.fixture
def conn(data_dir):
    c = store.open_store(data_dir)
    yield c
    c.close()


# ---------- the closed vocabulary is exempt ----------

def test_all_shipped_offer_shapes_pass_with_colliding_runtime_names(data_dir, conn):
    _colliding_runtime(data_dir, conn)
    deny = patterns.deny_terms(data_dir, conn, NOW)
    blocked = [nt for nt, shape in patterns.OFFER_SHAPES.items()
               if not patterns.check_generic(_shape_pattern(nt, shape), deny)[0]]
    assert blocked == []
    assert len(patterns.OFFER_SHAPES) == 15
    # the default shape and the WORK pointer pattern too
    assert patterns.check_generic(_shape_pattern("deadline_risk", patterns.DEFAULT_SHAPE), deny)[0]
    assert patterns.check_generic(_shape_pattern("work_pointer", patterns.WORK_SHAPE, ("work",)), deny)[0]


def test_closed_vocab_covers_shapes_slugs_and_pointer_shape():
    v = patterns.CLOSED_VOCAB
    for w in ("family", "health", "travel", "tasks", "plan", "follow", "list", "message", "point", "task",
              "schedule", "conflict", "pileup", "followup", "pointer", "only", "item"):
        assert w in v, w
    assert patterns.GENERIC_VOCAB <= v


def test_deny_terms_never_contain_closed_vocab_words(data_dir, conn):
    _colliding_runtime(data_dir, conn)
    deny = patterns.deny_terms(data_dir, conn, NOW)
    assert not (deny.words & patterns.CLOSED_VOCAB)
    assert not [ph for ph in deny.phrases if set(ph) <= patterns.CLOSED_VOCAB]
    assert patterns.DenyTerms(["Family Plan", "Follow up", "Tasks"]).hits("family plan follow up tasks") is False


# ---------- privacy intent unchanged ----------

@pytest.mark.parametrize("shape", [
    "point out the copperleaf item and offer a hand with it",        # configured name not in the vocabulary
    "point out the northwind item and offer a hand with it",         # a WORK-mapped name
    "point out the garden crew list and offer to help plan it",      # a configured multi-word name
    "point out the payment for tessa and offer to help check it",    # employee name
    "point out the harbor errand and offer a hand with it",          # home-address word
    "point out the lindqvist visit and offer to help book it",       # learned-fact proper noun
])
def test_personal_words_in_model_shape_still_rejected(data_dir, conn, shape):
    _colliding_runtime(data_dir, conn)
    deny = patterns.deny_terms(data_dir, conn, NOW)
    assert patterns.check_generic(_shape_pattern("event_prep", shape), deny) == (False, "deny_term")


def test_builtin_work_lane_id_is_closed_vocabulary_and_a_configured_label_is_denied(data_dir, conn):
    """The protected lane's built-in id ``work`` is a generic word that is part of Ruby's own closed vocabulary
    (need type ``work_pointer``), so it never becomes a deny term; the privacy intent (an organisation-specific lane
    label never appears in a learned pattern) is carried by the configured ``lane_labels.work`` label."""
    assert "work" in patterns.CLOSED_VOCAB
    _colliding_runtime(data_dir, conn, label="Kestrel Health")
    deny = patterns.deny_terms(data_dir, conn, NOW)
    for shape in ("point out the kestrel item and offer a hand with it",
                  "point out the kestrel health item and offer a hand with it"):
        assert patterns.check_generic(_shape_pattern("event_prep", shape), deny) == (False, "deny_term"), shape
    assert deny.hit_sources("a kestrel item") == {"lane_label"}


def test_work_snapshot_tokens_no_longer_denied(data_dir, conn):
    """2026-12-04, an explicit design decision: the ``work_tokens`` deny source (content words of recent WORK-lane /
    local_only snapshot records) is removed for dream learn/connect; every other source still denies."""
    _colliding_runtime(data_dir, conn)
    deny = patterns.deny_terms(data_dir, conn, NOW)
    shape = "point out the claimant item and offer a hand with it"   # "claimant": a WORK snapshot distinctive token
    assert patterns.check_generic(_shape_pattern("event_prep", shape), deny) == (True, None)
    assert "claimant" not in deny.words and "work_tokens" not in deny.source_counts()


def test_personal_need_type_slug_still_rejected(data_dir, conn):
    _colliding_runtime(data_dir, conn)
    deny = patterns.deny_terms(data_dir, conn, NOW)
    p = _shape_pattern("copperleaf_followup", "point out the open follow-up and offer to help close it")
    assert patterns.check_generic(p, deny) == (False, "deny_term")


def test_configured_lane_label_still_rejected(data_dir, conn):
    _colliding_runtime(data_dir, conn, label="Clinic")
    deny = patterns.deny_terms(data_dir, conn, NOW)
    p = _shape_pattern("event_prep", "point out the clinic item and offer a hand with it")
    assert patterns.check_generic(p, deny) == (False, "deny_term")


# ---------- proper-noun harvesting ----------

def test_fact_proper_nouns_only_mid_sentence_and_not_common(data_dir, conn):
    _fact(conn, "Likes the gym. Mornings work best. Doctor Lindqvist is on Mondays. Remember the Task and Note.")
    deny = patterns.deny_terms(data_dir, conn, NOW)
    assert deny.hits("lindqvist")                                        # a mid-sentence capitalised name
    for w in ("doctor", "mornings", "mondays", "task", "note", "remember"):  # sentence-initial / common / vocabulary
        assert not deny.hits(w), w
    assert deny.source_counts()["fact_propernouns"] >= 1


# ---------- telemetry ----------

def test_deny_hit_sources_categories(data_dir, conn):
    _colliding_runtime(data_dir, conn)
    deny = patterns.deny_terms(data_dir, conn, NOW)
    assert deny.hit_sources("the copperleaf item") == {"config_names"}
    assert deny.hit_sources("for tessa") == {"employees"}
    assert deny.hit_sources("the harbor errand") == {"address"}
    assert deny.hit_sources("the claimant thing") == set()   # work_tokens source removed 2026-12-04 (design decision)
    assert deny.hit_sources("doctor lindqvist") == {"fact_propernouns"}
    assert deny.hit_sources("a work item") == set()   # built-in lane id: closed vocabulary (configured label: above)
    assert deny.hit_sources("point out the overdue tasks") == set()
    assert set(deny.source_counts()) == set(patterns.DENY_SOURCES)


def _run_dream(data, *completions):
    r, t, clock = make_router(ready_script(*completions))
    out = dream.run(FIRE, router=r, calendar_fn=lambda now, days: [], clock=clock.monotonic, sleep=clock.sleep,
                    sessions_fn=lambda since, until: [])
    return out, t


def _learn_counts(conn, night=NIGHT):
    row = conn.execute("SELECT status, counts FROM dream_stages WHERE night = ? AND stage = 'learn'",
                       (night,)).fetchone()
    return row["status"], json.loads(row["counts"])


def test_learn_stores_mined_miss_despite_colliding_names_and_counts_deny_sources(data_dir):
    conn = store.open_store(data_dir)
    _colliding_runtime(data_dir, conn)
    before = [rec(100 + i, f"Chore {i}", due="2026-11-20") for i in range(4)]
    after = [rec(100 + i, f"Chore {i}", due="2026-12-02", overdue=False) for i in range(4)]
    store.save_snapshot(conn, "t-morning", DAY, "weekday", before, [])
    store.save_snapshot(conn, "t-evening", DAY + timedelta(hours=6), "weekday", after, [])
    conn.close()
    base = {"signals": [{"source": "todoist", "where": {"overdue": True}, "min_count": 4}], "need_type": "event_prep",
            "action_type": None, "lane_scope": ["personal"]}
    props = [dict(base, offer_shape="point out the copperleaf item and offer a hand with it"),
             dict(base, offer_shape="point out the payment for tessa and offer to help check it"),
             dict(base, offer_shape="point out the claimant item and offer a hand with it")]
    _run_dream(data_dir, {"patterns": props})  # (the later connect stage has no scripted reply: learn is checked)
    conn = store.open_store(data_dir)
    status, counts = _learn_counts(conn)
    assert status == "done"
    assert counts["rejected"].get("deny_term", 0) == 0                     # the mined miss is no longer blocked
    assert counts["evidence"]["missed"] == 1
    # the WORK-token shape is stored since 2026-12-04 (work_tokens deny source removed, an explicit design decision)
    assert [r["need_type"] for r in patterns.listing(conn, include_retired=True)] == ["overdue_pileup", "event_prep"]
    assert counts["model"]["rejected"] == {"deny_term": 2}   # the WORK-token shape is no longer denied (2026-12-04)
    by = counts["deny_term_by_source"]
    assert set(by) == set(patterns.DENY_SOURCES)
    assert by == {"config_names": 1, "fact_propernouns": 0, "employees": 1, "address": 0, "lane_label": 0}
    assert "work_tokens" not in patterns.DENY_SOURCES
    blob = json.dumps(counts).lower()
    for w in ("copperleaf", "tessa", "claimant", "harbor", "lindqvist"):
        assert w not in blob, w
    conn.close()


# ---------- rubyctl patterns deny-audit ----------

def _ctl(tmp: Path, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "HERMES_HOME", "RUBY_DATA", "RUBY_MODE",
                                                            "RUBY_NOW"}}
    exe = str(PY) if PY.exists() else sys.executable
    return subprocess.run([exe, str(REPO / "rubyctl.py"), *args, "--hermes-home", str(tmp / "home")],
                          capture_output=True, text=True, timeout=120, cwd=str(tmp), env=env)


def test_rubyctl_deny_audit_reports_categories_never_terms(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    c = store.open_store(data)
    _colliding_runtime(data, c)
    c.commit()
    c.close()
    r = _ctl(tmp_path, "patterns", "deny-audit", "--data-dir", str(data))
    assert r.returncode == 0, r.stdout + r.stderr
    for nt in patterns.OFFER_SHAPES:
        assert re.search(rf"^{nt}\s+ok$", r.stdout, re.M), nt
    low = r.stdout.lower()
    assert "blocked" not in low.replace("0 blocked", "")
    for w in ("copperleaf", "northwind", "garden", "tessa", "harbor", "claimant", "lindqvist"):
        assert w not in low, w
    r = _ctl(tmp_path, "patterns", "deny-audit", "--json", "--data-dir", str(data))
    assert r.returncode == 0, r.stdout + r.stderr
    doc = json.loads(r.stdout)
    assert set(doc["need_types"]) == set(patterns.OFFER_SHAPES)
    assert all(v == {"ok": True, "blocked_by": []} for v in doc["need_types"].values())
    assert set(doc["term_counts"]) == set(patterns.DENY_SOURCES)
    assert all(isinstance(n, int) for n in doc["term_counts"].values())
    for w in ("copperleaf", "northwind", "garden", "tessa", "harbor", "claimant", "lindqvist"):
        assert w not in r.stdout.lower(), w


def test_deny_audit_shows_blocking_category_for_a_blocked_type(data_dir, conn):
    deny = patterns.DenyTerms()
    deny.add("overdue-ish custom", source="config_names")  # phrase words "custom" is not vocabulary
    rep = patterns.deny_audit(deny)
    assert rep["need_types"]["overdue_pileup"] == {"ok": True, "blocked_by": []}
    d2 = patterns.DenyTerms()
    d2.words.add("overdue")  # simulate a pre-S14.5 deny list holding a vocabulary word directly
    d2.sources["overdue"] = {"config_names"}
    rep = patterns.deny_audit(d2)
    assert rep["need_types"]["overdue_pileup"] == {"ok": False, "blocked_by": ["config_names"]}
    assert "overdue" not in json.dumps(rep["term_counts"])


def test_s14_5_ships_in_version():
    import ruby
    assert tuple(map(int, ruby.__version__.split("."))) >= (0, 14, 5)
