"""Integrity and variation checks for the selective-context case fixture.

This file checks only the fixture ``selective_cases.json``: its shape, a
spec-consistency reference written from the documented contract (strict record
schema, 900 s observation window, exact composite identity with a different
source, latest revision per source, ambiguity and the 32-entry bound), and
coverage of the required scenario families. It imports no lane module; the
integration owner runs the cases against the wired API.
"""

import copy
import json
import re
from pathlib import Path

import pytest

FIXTURE = Path(__file__).with_name("selective_cases.json")
CASE_KEYS = {"name", "now", "target", "evidence", "expected"}
RECORD_KEYS = {
    "source", "lane", "account", "entity", "occurrence", "status",
    "at", "observed", "revision", "coverage", "origin",
}
SOURCES = ("calendar", "reminders", "todoist")
STATUSES = ("open", "confirmed", "pending", "cancelled", "partial", "done")
OPAQUE = re.compile(r"[a-z0-9_]{1,32}")
NAME = re.compile(r"[a-z][a-z0-9_]{2,63}")
INT_MAX = 2147483647
WINDOW = 900
MAX_MATCHED = 32
MIN_CASES = 16
FAMILIES = ("nonbooking", "conflict", "privacy", "malformed", "timing",
            "moved", "distractor")
PREFIXES = FAMILIES + ("bound",)


def strict_int(value):
    return type(value) is int and 1 <= value <= INT_MAX


def record_ok(record, now):
    """Strict synthetic record check; True only for an exact valid dict."""
    if type(record) is not dict or set(record) != RECORD_KEYS:
        return False
    if not all(type(record[k]) is str for k in
               ("source", "lane", "account", "entity", "occurrence",
                "status", "coverage", "origin")):
        return False
    if record["source"] not in SOURCES or record["status"] not in STATUSES:
        return False
    if (record["lane"], record["coverage"], record["origin"]) != (
            "personal", "complete", "synthetic"):
        return False
    if not all(OPAQUE.fullmatch(record[k]) for k in
               ("account", "entity", "occurrence")):
        return False
    if not all(strict_int(record[k]) for k in ("at", "observed", "revision")):
        return False
    return strict_int(now) and 0 <= now - record["observed"] <= WINDOW


def _identity(record):
    return record["account"], record["entity"], record["occurrence"]


def reference(case):
    """Expected outcome derived from the written contract (None = unknown)."""
    now, target, evidence = case["now"], case["target"], case["evidence"]
    if type(evidence) is not list or not record_ok(target, now):
        return None
    if not all(record_ok(r, now) for r in evidence):
        return None
    if any(_identity(r) == _identity(target) and r["source"] == target["source"] for r in evidence):
        return None
    matched = [r for r in evidence if _identity(r) == _identity(target)
               and r["source"] != target["source"]]
    if len(matched) > MAX_MATCHED:
        return None
    latest = {}
    for source in sorted({r["source"] for r in matched}):
        rows = [r for r in matched if r["source"] == source]
        for a in rows:
            for b in rows:
                if a["revision"] == b["revision"] and (
                        a["status"], a["at"]) != (b["status"], b["at"]):
                    return None
                if a["revision"] > b["revision"] and a["observed"] < b["observed"]:
                    return None
        top = max(r["revision"] for r in rows)
        latest[source] = next(r for r in rows if r["revision"] == top)
    if len({r["status"] for r in latest.values()}) > 1:
        return None
    return sorted(latest)


def _case_problems(index, case):
    if type(case) is not dict or set(case) != CASE_KEYS:
        return [f"case {index}: keys must be exactly {sorted(CASE_KEYS)}"]
    out = []
    name = case["name"]
    if type(name) is not str or not NAME.fullmatch(name):
        out.append(f"case {index}: bad name")
    elif not name.startswith(tuple(p + "_" for p in PREFIXES)):
        out.append(f"{name}: name lacks a family prefix")
    if not strict_int(case["now"]):
        out.append(f"{name}: now must be a strict int")
    if type(case["evidence"]) is not list:
        out.append(f"{name}: evidence must be a list")
    expected = case["expected"]
    if expected is not None:
        if type(expected) is not list or expected != sorted(set(expected)) or \
                not all(type(s) is str and s in SOURCES for s in expected):
            out.append(f"{name}: expected must be null or sorted unique sources")
    if not out and reference(case) != expected:
        out.append(f"{name}: expected {expected!r} != contract {reference(case)!r}")
    return out


def check_fixture(cases):
    """Return a list of integrity/variation problems (empty means sound)."""
    if type(cases) is not list:
        return ["fixture must be a JSON array"]
    problems = []
    if len(cases) < MIN_CASES:
        problems.append(f"need at least {MIN_CASES} cases, got {len(cases)}")
    for i, case in enumerate(cases):
        problems.extend(_case_problems(i, case))
    if problems:
        return problems
    names = [c["name"] for c in cases]
    if len(set(names)) != len(names):
        problems.append("case names must be unique")
    bodies = [json.dumps({k: c[k] for k in CASE_KEYS - {"name"}},
                         sort_keys=True) for c in cases]
    if len(set(bodies)) != len(bodies):
        problems.append("two cases are identical apart from the name")
    for family in FAMILIES:
        if not any(n.startswith(family + "_") for n in names):
            problems.append(f"missing family {family}")
    nulls = [c for c in cases if c["expected"] is None]
    resolved = [c for c in cases if c["expected"] is not None]
    if len(nulls) < 5 or len(resolved) < 5:
        problems.append("need at least 5 unknown and 5 resolved cases")
    if not any(c["expected"] == [] for c in resolved):
        problems.append("need a resolved case with no selected source")
    if not any(len(c["expected"]) > 1 for c in resolved):
        problems.append("need a resolved case with several sources")
    reasons = set()
    for c in nulls:
        if not record_ok(c["target"], c["now"]):
            reasons.add("target")
        elif not all(record_ok(r, c["now"]) for r in c["evidence"]):
            reasons.add("evidence")
        else:
            reasons.add("ambiguous")
    if reasons != {"target", "evidence", "ambiguous"}:
        problems.append(f"unknown reasons not varied: {sorted(reasons)}")
    valid = [r for c in cases for r in [c["target"], *c["evidence"]]
             if record_ok(r, c["now"])]
    if {r["status"] for r in valid} != set(STATUSES):
        problems.append("valid records do not use every status")
    if {c["target"]["source"] for c in resolved} != set(SOURCES):
        problems.append("resolved targets do not use every source")
    ages = {c["now"] - r["observed"] for c in resolved
            for r in [c["target"], *c["evidence"]]}
    if not {0, WINDOW} <= ages:
        problems.append("resolved cases must hit both window edges (0 and 900)")
    return problems


def load():
    return json.loads(FIXTURE.read_text(encoding="ascii"))


def test_fixture_is_sound():
    assert check_fixture(load()) == []


def test_fixture_is_bounded_ascii_json():
    raw = FIXTURE.read_bytes()
    assert len(raw) < 200_000
    raw.decode("ascii")
    assert json.loads(raw) == load()


def _valid_record():
    return {"source": "todoist", "lane": "personal", "account": "acct_a1",
            "entity": "ent_101", "occurrence": "occ_101a", "status": "open",
            "at": 1798086400, "observed": 1797999940, "revision": 1,
            "coverage": "complete", "origin": "synthetic"}


@pytest.mark.parametrize("change", [
    {"revision": True}, {"revision": 0}, {"at": 2147483648}, {"at": 1.0},
    {"observed": 1797999099}, {"observed": 1798000001}, {"lane": "work"},
    {"status": "booked"}, {"account": "Acct"}, {"entity": "e" * 33},
    {"occurrence": ""}, {"coverage": "partial"}, {"origin": "provider"},
    {"source": "gmail"}, {"title": "x"},
], ids=lambda c: "-".join(f"{k}" for k in c))
def test_record_check_rejects_single_defect(change):
    now = 1798000000
    assert record_ok(_valid_record(), now)
    assert not record_ok({**_valid_record(), **change}, now)


def test_record_check_rejects_missing_field_and_bad_now():
    rec = _valid_record()
    del rec["observed"]
    assert not record_ok(rec, 1798000000)
    assert not record_ok(_valid_record(), True)


def _first(cases, pred):
    return next(c for c in cases if pred(c))


def _drop_to_fifteen(cases):
    del cases[15:]


def _duplicate_name(cases):
    cases[1]["name"] = cases[0]["name"]


def _null_to_empty(cases):
    _first(cases, lambda c: c["expected"] is None)["expected"] = []


def _resolved_to_null(cases):
    _first(cases, lambda c: c["expected"])["expected"] = None


def _unsorted_expected(cases):
    case = _first(cases, lambda c: c["expected"] and len(c["expected"]) > 1)
    case["expected"].reverse()


def _extra_case_key(cases):
    cases[0]["note"] = "x"


def _bool_now(cases):
    cases[0]["now"] = True


def _drop_family(cases):
    for c in cases:
        if c["name"].startswith("privacy_"):
            c["name"] = "distractor_" + c["name"]


def _clone_body(cases):
    cases[1] = {**copy.deepcopy(cases[0]), "name": cases[1]["name"]}


def _drop_ambiguous(cases):
    cases[:] = [c for c in cases if not (
        c["expected"] is None and record_ok(c["target"], c["now"])
        and all(record_ok(r, c["now"]) for r in c["evidence"]))]


@pytest.mark.parametrize("mutate", [
    _drop_to_fifteen, _duplicate_name, _null_to_empty, _resolved_to_null,
    _unsorted_expected, _extra_case_key, _bool_now, _drop_family,
    _clone_body, _drop_ambiguous,
], ids=lambda f: f.__name__.strip("_"))
def test_integrity_check_catches_corruption(mutate):
    cases = copy.deepcopy(load())
    mutate(cases)
    assert check_fixture(cases) != []


def test_integrity_check_rejects_non_array():
    assert check_fixture({"cases": []}) != []
