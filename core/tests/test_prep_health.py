"""C15 repair F6 (gate findings F-T10-1, F-T10-2; RC11): a health topic never produces a web lookup.

1. The term list (``ruby.prep.health.TERMS``) is ONE constant: the health terms Ruby already uses to exclude mail
   (``ruby.mail_intake._EXCLUDE``), the frozen terms (``fixtures/prep_frozen/a/health-terms.json``, read only) and the
   RC11 additions. Every term refuses in an item title and in a parameter (``check_lookup`` -> ``health:term``), and
   the worker refuses it before any adapter call. Short terms are matched on word edges only.
2. The categories of the learned facts, goals and questions connected with the suggestion's item are checked, at the
   offer (through the real tick entry) and again at the accepted reply (a ``go`` through ``feedback``).
3. F7 (owner decision 2026-12-21): a learned fact is connected only when the store links one of its sources to the
   item (an answer to a question, or an ask, about one of its refs). A health fact with no item link (memory,
   sessions) does not turn lookups off for unrelated items.

Every record, fact, goal and question here is invented and lives under pytest's tmp_path. No network, no model.
"""
from __future__ import annotations

import json
import re
from contextlib import closing
from datetime import timedelta

import pytest

from acting_helpers import T0
from test_event_lookup import (OTHER, REF, PARAMS as LOOKUP_PARAMS, delivered, files, go, item, offer, q,  # noqa: F401
                               run, sent_lookup, world)
from test_prep_worker import Fakes, QA, T0 as WT0, _forged, prep, response  # noqa: F401
from ruby import goals, learned, mail_intake, questions, store
from ruby.prep import collect as pc, health, protocol as pp

TITLE = "Tickets for The Lantern Choir in Riverton"
PARAMS = {"name": "The Lantern Choir", "city": "Riverton"}

# The terms the gate measured as missing (F-T10-1), written as a user would: each must refuse.
GATE_TERMS = ("patient", "hospital", "lab results", "physician", "pharmacy", "appointment", "radiology", "doctor",
              "dr", "dentist", "dental", "therapist", "counselling", "psychiatrist", "psychologist", "rehab",
              "physio", "oncology", "chemo", "fertility", "IVF", "support group", "AA meeting", "NA meeting")
# RC11 (REVIEW-R2 section 5) additions, as listed there.
RC11_TERMS = ("doctor", "dr", "dentist", "dental", "therapy", "therapist", "counselling", "psych", "surgery", "rehab",
              "physio", "oncology", "chemo", "fertility", "IVF", "pregnancy", "vaccine", "support group",
              "AA meeting", "NA meeting")
# The alternatives of mail_intake._EXCLUDE that are not health terms (work, secrets, reply markers).
MAIL_NOT_HEALTH = {"work", "business", "confidential", "internal use only", "password", "verification",
                   "security alert", "security code", "one.time code"}
# One example word for each health alternative of mail_intake._EXCLUDE (its whole range where it is a pattern).
MAIL_EXAMPLES = {"patients?": ("patient", "patients"), "health": ("health",), "healthcare": ("healthcare",),
                 "medical": ("medical",), "prescriptions?": ("prescription", "prescriptions"),
                 r"clinic\w*": ("clinic", "clinics", "clinical", "clinician"), "hospital": ("hospital",),
                 r"diagnos\w*": ("diagnosis", "diagnosed", "diagnostic"),
                 "lab(?:oratory)? results?": ("lab result", "lab results", "laboratory results"),
                 "test results?": ("test result", "test results"), "physician": ("physician",),
                 "pharmacy": ("pharmacy",), r"medication\w*": ("medication", "medications"),
                 r"appointment\w*": ("appointment", "appointments"), "radiology": ("radiology",)}


def frozen():
    return json.loads((QA / "health-terms.json").read_text(encoding="utf-8"))


def rec(title=TITLE, **extra):
    return {**item(title=title), **extra}


# ---------------------------------------------------------------- 1. the one constant and its sources

def test_the_constant_holds_every_frozen_t1a_term_and_every_t1a_positive_control_refuses():
    doc = frozen()
    assert doc["schema"] == health.SCHEMA
    assert set(doc["terms"]) <= set(health.TERMS)                     # the frozen file stays the floor
    for term in doc["terms"]:
        assert health.matches(term), term
    for c in doc["positive_controls"]:
        assert health.matches(c["text"]), c["text"]


def test_the_constant_is_a_superset_of_the_mail_intake_health_terms():
    """Fails when mail_intake gains a term this list does not cover (add it to MAIL_EXAMPLES and to TERMS)."""
    group = re.match(r"\\b\(\?:(.*?)\)\\b\|", mail_intake._EXCLUDE.pattern).group(1)
    alternatives = set(group.split("|"))
    assert alternatives == MAIL_NOT_HEALTH | set(MAIL_EXAMPLES)
    for alt, words in MAIL_EXAMPLES.items():
        for w in words:
            assert mail_intake._EXCLUDE.search(w), (alt, w)            # the example is what mail_intake excludes
            assert health.matches(w), (alt, w)                         # ... and the prep list refuses it too


def test_the_constant_is_one_tuple_of_unique_lowercase_or_acronym_entries():
    assert isinstance(health.TERMS, tuple) and len(health.TERMS) == len(set(health.TERMS))
    for t in health.TERMS:
        assert t == t.strip() and (t == t.lower() or t.isupper()), t


@pytest.mark.parametrize("term", sorted(set(GATE_TERMS + RC11_TERMS)))
def test_every_required_term_refuses_in_an_item_title(term):
    assert pp.check_lookup(rec(f"{TITLE} {term}"), PARAMS) == "health:term"
    assert pp.check_lookup(rec(f"{term.upper()} {TITLE}"), PARAMS) == "health:term"


@pytest.mark.parametrize("term", sorted(set(GATE_TERMS + RC11_TERMS)))
def test_every_required_term_refuses_in_a_parameter(term):
    name = f"{term} Lantern Choir".replace(".", "")
    assert pp.check_param("name", name) is None, name                 # a valid parameter shape: health decides
    assert pp.check_lookup(rec(f"Tickets for {name} in Riverton"), {"name": name, "city": "Riverton"}) \
        == "health:term"
    assert pp.check_request(pp.request_doc(request_id="prep-" + "a" * 24, params={"name": name, "city": "Riverton"},
                                           grant_id="g", created_at="x", expires_at="y")) == "health:term"


@pytest.mark.parametrize("term", sorted(health.TERMS))
def test_every_entry_of_the_constant_refuses_on_its_own(term):
    sample = term.rstrip("*")
    assert pp.check_lookup(rec(f"{TITLE} {sample}"), PARAMS) == "health:term", term


@pytest.mark.parametrize("term", ["patient", "IVF", "dr", "support group", "AA meeting", "oncology", "fertility"])
def test_the_worker_refuses_a_listed_term_before_any_adapter_call(prep, term):
    _data, work, root = prep
    rid = _forged(root, {"name": f"{term} Velvet Meridian", "city": "Riverton"})
    f = Fakes()
    f.run(work, WT0 + timedelta(minutes=2))
    assert f.calls() == 0
    assert (response(root, rid)["status"], response(root, rid)["code"]) == ("failed", "health")


# ---------------------------------------------------------------- 1b. the matching rule (word edges, normalisation)

@pytest.mark.parametrize("text", [
    "Dr. Patel at 3", "dr appointment", "See DR Okafor", "IVF info evening", "ivf", "AA meeting Tuesday",
    "aa meeting", "AA Riverton hall", "NA meeting", "na meeting at the church", "Narcotics Anonymous",
    "Alcoholics Anonymous", "psychiatrist", "Psychologists", "physiotherapists", "chemotherapy", "rehabilitation",
    "oncologist", "pharmacies", "therapies", "surgeries", "allergies", "pregnant", "vaccination", "hospitalised",
    "Clinical blue paint swatches", "lab-results", "support_group", "Hos\u200bpital visit", "ＨＯＳＰＩＴＡＬ",
    "Clínica Riverton", "doctor's", "the doctors", "counseling", "counsellor"])
def test_listed_terms_match_on_word_edges_after_normalisation(text):
    assert health.matches(text), text


@pytest.mark.parametrize("text", [
    "Drive-in movie night", "Hydrangea cuttings", "Address book", "Drill bits", "Bazaar of the aardvarks",
    "Festa na Praia Lisbon", "Batteries for the na torch", "Vivfest Riverton", "Healthy fern leaves for the balcony",
    "Thermostat dial replacement", "Blood orange cake recipe", "Tickets for The Lantern Choir in Riverton",
    "Return the drill", "Grand Prix weekend", "Pharaoh exhibition"])
def test_short_terms_never_match_inside_ordinary_words(text):
    assert not health.matches(text), text


def test_non_strings_never_match_and_any_hit_reads_nested_values():
    assert health.matches(None) is False and health.matches(42) is False
    assert health.any_hit({"labels": [{"name": "IVF"}]}) and not health.any_hit({"labels": ["Choir"]}, PARAMS)


# ---------------------------------------------------------------- 2. connected categories: helpers

def _question(conn, item_ref, category, *, days=3):
    at = T0 - timedelta(days=days)
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref=item_ref,
                             text="Which seats do you like?", now=at, kind="question", trigger="due_soon")
    return questions.record_asked(conn, offer_id=oid, text="Which seats do you like?", item_ref=item_ref,
                                  lane="personal", category=category, topic="seats", shadow=False, now=at)


def _goal(conn, category, *, ref=None, status="active"):
    conn.executescript(goals.DDL)
    at = store.iso(T0 - timedelta(days=5))
    gid = conn.execute("INSERT INTO goals(slug, title, category, status, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                       (f"g{category}{ref or ''}".replace(":", "-")[:40], "Sing more often", category, status, at,
                        at)).lastrowid
    if ref:
        conn.execute("INSERT INTO goal_entries(goal_id, at, source, provenance, text, ref, created_at) "
                     "VALUES (?,?,?,?,?,?,?)", (gid, at, "chat", "told", "went to a rehearsal", ref, at))
    return gid


def add(data, kind, **kw):
    """Write one connected (or unconnected) record into the invented store."""
    with closing(store.open_store(data)) as conn, conn:
        now = T0 - timedelta(days=2)
        if kind == "memory_fact":
            learned.upsert_inferred(conn, fact="Goes to a Tuesday group", category=kw.get("category", "health"),
                                    topic="tuesday-group", source="memory", evidence_ref="mem:abc123",
                                    lane="personal", now=now, confidence=0.9)
        elif kind == "session_fact":
            learned.upsert_inferred(conn, fact="Mentioned a Tuesday group", category=kw.get("category", "health"),
                                    topic="tuesday-chat", source="session", evidence_ref="session:tg:77",
                                    lane="personal", now=now, confidence=0.8)
        elif kind == "answer_fact":
            qid = _question(conn, kw["about"], "preference")
            learned.add_answer(conn, fact="Prefers the front rows", category=kw.get("category", "health"),
                               topic="seats", now=now, evidence_ref=f"question:{qid}")
        elif kind == "ask_fact":                     # a profile ask about the item (asks.candidate_ref)
            aid = conn.execute("INSERT INTO asks(target, question, status, asked_at, candidate_ref, lane) "
                               "VALUES ('coach', 'Anything to know?', 'answered', ?, ?, 'personal')",
                               (store.iso(now), kw["about"])).lastrowid
            learned.upsert_inferred(conn, fact="Sings with a care group", category=kw.get("category", "health"),
                                    topic="care-group", source="profile:coach", evidence_ref=f"ask:{aid}",
                                    lane="personal", now=now, confidence=0.9)
        elif kind == "mixed_fact":                   # learned from memory, later also from an answer about the item
            qid = _question(conn, kw["about"], "preference")
            for ev in ("mem:abc123", f"question:{qid}"):
                learned.upsert_inferred(conn, fact="Goes to a Tuesday group", category=kw.get("category", "health"),
                                        topic="tuesday-group", source="memory", evidence_ref=ev, lane="personal",
                                        now=now, confidence=0.9)
        elif kind == "question":
            _question(conn, kw["about"], kw.get("category", "health"))
        elif kind == "goal":
            _goal(conn, kw.get("category", "health"), ref=kw.get("about"), status=kw.get("status", "active"))
        else:
            raise AssertionError(kind)


def connected(data, it=None, related=()):
    with closing(store.open_store(data)) as conn:
        return pc.connected_categories(conn, it or item(), related=related)


# ---------------------------------------------------------------- 2a. which records count as connected

@pytest.mark.parametrize("kind, kw, hit", [
    ("question", {"about": REF}, True),                          # a question about this item
    ("question", {"about": "todoist:2"}, False),                 # ... about another item
    ("answer_fact", {"about": REF}, True),                       # the user's answer to a question about this item
    ("answer_fact", {"about": "todoist:2"}, False),              # ... reliably about another item
    ("memory_fact", {}, False),                                  # F7: no item link: not connected
    ("memory_fact", {"category": "preference"}, False),
    ("session_fact", {}, False),                                 # F7: no item link: not connected
    ("ask_fact", {"about": REF}, True),                          # a profile ask about this item
    ("ask_fact", {"about": "todoist:2"}, False),
    ("mixed_fact", {"about": REF}, True),                        # one linked source is enough
    ("mixed_fact", {"about": "todoist:2"}, False),
    ("goal", {"about": REF}, True),                              # a goal whose progress cites this item
    ("goal", {"about": "todoist:2"}, False),
    ("goal", {}, False),                                         # goals are never shown to the judge
    ("goal", {"about": REF, "status": "deleted"}, False),
])
def test_connected_categories_follow_the_links_the_store_records(world, kind, kw, hit):
    data, _ = world
    add(data, kind, **kw)
    assert ("health" in connected(data)) is hit


@pytest.mark.parametrize("kind", ["question", "answer_fact"])
def test_a_judges_related_ref_connects_that_records_question(world, kind):
    data, _ = world
    add(data, kind, about="todoist:2")
    assert "health" not in connected(data)
    assert "health" in connected(data, related=["todoist:2"])


def test_connected_categories_fail_closed_on_a_store_error(world):
    data, _ = world

    class Broken:
        def execute(self, *a, **k):
            raise RuntimeError("boom")

    assert pc.connected_categories(Broken(), item()) == ("health",)


def test_check_suggestion_without_a_store_refuses():
    sugg = {"item_ref": REF, **LOOKUP_PARAMS}
    assert pc.check_suggestion(sugg, item=item(), item_ref=REF, data=None, text="Tickets are on your list.") \
        == ("health:unchecked", None)


# ---------------------------------------------------------------- 2b. at the offer, through the real tick entry

@pytest.mark.parametrize("kind, kw", [("mixed_fact", {"about": REF}), ("answer_fact", {"about": REF}),
                                      ("ask_fact", {"about": REF}), ("question", {"about": REF}),
                                      ("goal", {"about": REF})])
def test_a_health_category_on_a_connected_fact_goal_or_question_gets_no_lookup_offer(world, kind, kw):
    data, root = world
    add(data, kind, **kw)
    row, tg, _ = run([item(), OTHER], offer())
    assert row["lookup"] == "rejected:health:category", row
    assert not any("search service" in t for t in tg.texts())
    assert q(data, "SELECT * FROM prep_offers") == [] and files(root, "incoming") == []


@pytest.mark.parametrize("kind", ["question", "answer_fact"])
def test_a_health_question_on_a_record_the_judge_relates_gets_no_lookup_offer(world, kind):
    data, root = world
    add(data, kind, about="todoist:2")
    d = offer()
    d["related_refs"] = ["todoist:2"]
    row, tg, _ = run([item(), OTHER], d)
    assert row["lookup"] == "rejected:health:category", row
    assert q(data, "SELECT * FROM prep_offers") == []


@pytest.mark.parametrize("kind, kw", [("answer_fact", {"about": "todoist:2"}), ("question", {"about": "todoist:2"}),
                                      ("goal", {"about": "todoist:2"}), ("memory_fact", {"category": "preference"}),
                                      ("memory_fact", {}), ("session_fact", {}), ("ask_fact", {"about": "todoist:2"}),
                                      ("mixed_fact", {"about": "todoist:2"})])
def test_an_unconnected_or_non_health_record_leaves_the_lookup_offer(world, kind, kw):
    data, _ = world
    add(data, kind, **kw)
    row, tg, _ = run([item(), OTHER], offer())
    assert row["lookup"] == "offered", row
    assert len(q(data, "SELECT * FROM prep_offers")) == 1


# ---------------------------------------------------------------- 2c. at the accepted reply (an older offer)

@pytest.mark.parametrize("kind, kw", [("mixed_fact", {"about": REF}), ("answer_fact", {"about": REF}),
                                      ("ask_fact", {"about": REF}), ("question", {"about": REF}),
                                      ("goal", {"about": REF})])
def test_a_go_on_an_older_offer_after_a_connected_health_record_appears_creates_no_request(world, kind, kw):
    data, root, _row, mid = sent_lookup(world)
    add(data, kind, **kw)
    out = go(data, mid)
    assert (out["lookup"], out["code"]) == ("refused", "health:category"), out
    assert q(data, "SELECT * FROM prep_requests") == [] and q(data, "SELECT * FROM prep_grants") == []
    assert files(root, "incoming") == [] and files(root, "grants") == []
    assert q(data, "SELECT state FROM prep_offers") == [{"state": "offered"}]


@pytest.mark.parametrize("kind", ["question", "answer_fact"])
def test_a_go_rechecks_the_records_the_offer_related(world, kind):
    data, root = world
    d = offer()
    d["related_refs"] = ["todoist:2"]
    row, _tg, _ = run([item(), OTHER], d)
    assert row["lookup"] == "offered", row
    (dl,) = q(data, "SELECT message_ref FROM deliveries WHERE offer_id = ? AND status = 'confirmed'", row["offer_id"])
    add(data, kind, about="todoist:2")
    out = go(data, dl["message_ref"])
    assert (out["lookup"], out["code"]) == ("refused", "health:category"), out
    assert q(data, "SELECT * FROM prep_requests") == [] and files(root, "incoming") == []


@pytest.mark.parametrize("kind, kw", [("question", {"about": "todoist:2"}), ("memory_fact", {}), ("session_fact", {}),
                                      ("mixed_fact", {"about": "todoist:2"})])
def test_a_go_with_only_unconnected_records_still_issues_the_request(world, kind, kw):
    data, root, _row, mid = sent_lookup(world)
    add(data, kind, **kw)
    out = go(data, mid)
    assert out["lookup"] == "requested", out
    assert len(q(data, "SELECT * FROM prep_requests")) == 1 and len(files(root, "incoming")) == 1


# ---------------------------------------------------------------- 3. F7: one unlinked health fact never turns lookups off

def test_one_unlinked_health_fact_neither_stops_the_offer_nor_the_go(world):
    data, root = world
    add(data, "memory_fact")
    add(data, "session_fact")
    assert {r["category"] for r in q(data, "SELECT category FROM learned_facts")} == {"health"}
    row, tg, _ = run([item(), OTHER], offer())
    assert row["lookup"] == "offered", row
    assert any("search service" in t for t in tg.texts())
    out = go(data, delivered(data, row["offer_id"]))
    assert out["lookup"] == "requested", out
    assert len(q(data, "SELECT * FROM prep_requests")) == 1 and len(files(root, "incoming")) == 1


@pytest.mark.parametrize("rec, extra, code", [
    (item(title=TITLE + " after therapy"), None, "health:term"),     # a listed word in the item
    (item(category="health"), None, "health:category"),              # the item's own category
    (item(), ("question", {"about": REF}), "health:category"),       # a health question about the item
    (item(), ("goal", {"about": REF}), "health:category"),           # a health goal citing the item
    (item(), ("answer_fact", {"about": REF}), "health:category"),    # a health fact linked to the item
])
def test_the_other_refusals_still_hold_beside_an_unlinked_health_fact(world, rec, extra, code):
    data, root = world
    add(data, "memory_fact")
    if extra:
        add(data, extra[0], **extra[1])
    row, tg, _ = run([rec, OTHER], offer())
    assert row["lookup"] == f"rejected:{code}", row
    assert q(data, "SELECT * FROM prep_offers") == [] and files(root, "incoming") == []


def test_a_word_in_the_parameters_still_refuses_beside_an_unlinked_health_fact(world):
    data, _ = world
    add(data, "memory_fact")
    with closing(store.open_store(data)) as conn:
        sugg = {"item_ref": REF, "name": "The Lantern Choir therapy", "city": "Riverton"}
        assert pc.check_suggestion(sugg, item=item(title=TITLE), item_ref=REF, data=data, text="On your list.",
                                   conn=conn) == ("health:term", None)
