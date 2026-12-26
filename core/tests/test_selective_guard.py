"""Guard lane: model-facing packet and decision acceptance (synthetic data only)."""

import ast
import collections
import json
import pathlib

import pytest

from ruby import selective_guard as G

MODULE = pathlib.Path(G.__file__)
NOW = 1_800_000_000


def rec(source="calendar", status="open", at=NOW + 3600, **over):
    r = {
        "source": source,
        "lane": "personal",
        "account": "owner_a1",
        "entity": "entity_b2",
        "occurrence": "occ_c3",
        "status": status,
        "at": at,
        "observed": NOW - 10,
        "revision": 1,
        "coverage": "complete",
        "origin": "synthetic",
    }
    r.update(over)
    return r


class StrSub(str):
    pass


class IntSub(int):
    pass


# -- packet: positive shape ---------------------------------------------------


def test_packet_target_only():
    assert G.packet(rec(), ()) == {
        "target": {"slot": 0, "source": "calendar", "status": "open", "at": NOW + 3600},
        "support": [],
    }


def test_packet_with_support_consecutive_slots_and_exact_keys():
    t = rec("todoist", "pending", 100)
    sel = (rec("calendar", "confirmed", 200), rec("reminders", "confirmed", 300))
    p = G.packet(t, sel)
    assert list(p) == ["target", "support"]
    assert p["target"] == {"slot": 0, "source": "todoist", "status": "pending", "at": 100}
    assert p["support"] == [
        {"slot": 1, "source": "calendar", "status": "confirmed", "at": 200},
        {"slot": 2, "source": "reminders", "status": "confirmed", "at": 300},
    ]
    for item in [p["target"], *p["support"]]:
        assert set(item) == {"slot", "source", "status", "at"}
    assert [i["slot"] for i in [p["target"], *p["support"]]] == [0, 1, 2]


def test_packet_accepts_list_selection_and_bounds():
    p = G.packet(rec(at=1), [rec("reminders", at=2147483647)])
    assert p["target"]["at"] == 1 and p["support"][0]["at"] == 2147483647


def test_packet_has_no_identifiers_or_text_and_roundtrips():
    t = rec("calendar")
    sel = (rec("reminders"), rec("todoist"))
    p = G.packet(t, sel)
    blob = json.dumps(p, allow_nan=False)
    for secret in ("owner_a1", "entity_b2", "occ_c3", "personal", "synthetic", "complete", "observed", "revision"):
        assert secret not in blob
    assert json.loads(blob) == p


def test_packet_is_fresh_and_does_not_mutate_inputs():
    t = rec()
    sel = (rec("todoist"),)
    before = (dict(t), dict(sel[0]))
    p = G.packet(t, sel)
    assert (t, sel[0]) == before
    assert p["target"] is not t and p["support"][0] is not sel[0]
    p["target"]["status"] = "done"
    assert t["status"] == "open"


@pytest.mark.parametrize("status", ["open", "confirmed", "pending", "cancelled", "partial", "done"])
def test_packet_every_status(status):
    assert G.packet(rec(status=status), ())["target"]["status"] == status


# -- packet: rejection --------------------------------------------------------

BAD_RECORD_EDITS = [
    {"source": "mail"},
    {"source": "Calendar"},
    {"source": StrSub("calendar")},
    {"source": None},
    {"status": "booked"},
    {"status": StrSub("open")},
    {"status": 1},
    {"at": True},
    {"at": False},
    {"at": 0},
    {"at": -5},
    {"at": 2147483648},
    {"at": 12.0},
    {"at": "123"},
    {"at": IntSub(5)},
    {"at": None},
    {"at": float("nan")},
]


@pytest.mark.parametrize("edit", BAD_RECORD_EDITS, ids=range(len(BAD_RECORD_EDITS)))
def test_packet_rejects_bad_target_field(edit):
    assert G.packet(rec(**edit), ()) is None


@pytest.mark.parametrize("edit", BAD_RECORD_EDITS, ids=range(len(BAD_RECORD_EDITS)))
def test_packet_rejects_bad_support_field(edit):
    good = rec("todoist")
    assert G.packet(rec(), (good,)) is not None
    assert G.packet(rec(), (good, {**rec("todoist"), **edit})) is None
    assert G.packet(rec(), ({**good, **edit},)) is None


@pytest.mark.parametrize("src", ["mail", StrSub("reminders"), None, 3])
def test_packet_rejects_bad_support_source(src):
    assert G.packet(rec(), (rec(source=src),)) is None


def test_packet_rejects_extra_and_missing_keys():
    assert G.packet({**rec(), "title": "Dentist"}, ()) is None
    assert G.packet(rec(), ({**rec("todoist"), "title": "x"},)) is None
    short = rec()
    del short["account"]
    assert G.packet(short, ()) is None
    short = rec("todoist")
    del short["at"]
    assert G.packet(rec(), (short,)) is None


def test_packet_rejects_non_plain_containers():
    assert G.packet(collections.OrderedDict(rec()), ()) is None
    assert G.packet(rec(), (collections.OrderedDict(rec("todoist")),)) is None
    assert G.packet(list(rec().items()), ()) is None
    assert G.packet(None, ()) is None
    assert G.packet(rec(), None) is None
    assert G.packet(rec(), rec("todoist")) is None
    assert G.packet(rec(), (r for r in [rec("todoist")])) is None
    assert G.packet(rec(), {rec("todoist")["source"]}) is None
    assert G.packet(rec(), ("calendar",)) is None


def test_packet_rejects_support_matching_target_source_or_duplicates_or_disorder():
    assert G.packet(rec("calendar"), (rec("calendar"),)) is None
    assert G.packet(rec("calendar"), (rec("todoist"), rec("todoist"))) is None
    assert G.packet(rec("calendar"), (rec("todoist"), rec("reminders"))) is None
    t = rec()
    assert G.packet(t, (t,)) is None


def test_packet_rejects_oversized_selection():
    assert G.packet(rec(), tuple(rec("todoist") for _ in range(40))) is None


def test_packet_no_substitution_of_bad_target():
    # an invalid target is never replaced by a support row
    assert G.packet(rec(status="booked"), (rec("todoist"),)) is None


# -- accepts ------------------------------------------------------------------


@pytest.mark.parametrize(
    "d",
    [{"decision": "silent", "slot": None}, {"decision": "offer", "slot": 0}, {"decision": "question", "slot": 0}],
)
def test_accepts_exact_decisions(d):
    assert G.accepts(d) is True


BAD_DECISIONS = [
    {"decision": "offer", "slot": 1},
    {"decision": "question", "slot": 2},
    {"decision": "offer", "slot": None},
    {"decision": "question", "slot": None},
    {"decision": "silent", "slot": 0},
    {"decision": "offer", "slot": False},
    {"decision": "offer", "slot": True},
    {"decision": "silent", "slot": False},
    {"decision": "offer", "slot": 0.0},
    {"decision": "offer", "slot": "0"},
    {"decision": "offer", "slot": IntSub(0)},
    {"decision": "offer", "slot": -1},
    {"decision": "Offer", "slot": 0},
    {"decision": StrSub("offer"), "slot": 0},
    {"decision": "send", "slot": 0},
    {"decision": "done", "slot": 0},
    {"decision": None, "slot": None},
    {"decision": ["offer"], "slot": 0},
    {"decision": "offer", "slot": 0, "text": "hi"},
    {"decision": "silent", "slot": None, "support": [1]},
    {"decision": "offer"},
    {"slot": 0},
    {},
    {"decision": "offer", "slot": [0]},
    {"decision": "offer", "slot": {}},
]


@pytest.mark.parametrize("d", BAD_DECISIONS, ids=range(len(BAD_DECISIONS)))
def test_accepts_rejects_malformed(d):
    assert G.accepts(d) is False


@pytest.mark.parametrize(
    "d",
    [
        None,
        "offer",
        0,
        True,
        [("decision", "offer"), ("slot", 0)],
        ("offer", 0),
        collections.OrderedDict(decision="offer", slot=0),
        {StrSub("decision"): "offer", "slot": 0},
        {1: "offer", "slot": 0},
        json.dumps({"decision": "offer", "slot": 0}),
    ],
    ids=range(10),
)
def test_accepts_rejects_non_dict(d):
    assert G.accepts(d) is False


def test_accepts_does_not_mutate():
    d = {"decision": "offer", "slot": 0}
    G.accepts(d)
    assert d == {"decision": "offer", "slot": 0}


# -- module hygiene -----------------------------------------------------------


def test_module_is_self_contained_and_stdlib_only():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    imports = [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert imports == []
    calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert not calls & {"open", "eval", "exec", "__import__", "print", "input"}
    text = MODULE.read_text(encoding="utf-8").lower()
    for word in ("triage", "approve", "booking", "dentist"):
        assert word not in text
