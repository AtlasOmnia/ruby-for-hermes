"""TEMPORARY stand-in for Ruby's ``ruby/goal_fact.py`` in the Controls backend tests (``test_backend_goal_notes.py``
installs it as the synthetic Ruby's ``scripts/ruby/goal_fact.py`` for one test and puts the real file back).

It has exactly the two functions Ruby's Controls bridge calls, with the signatures the fact module promises:
``view(data, now=None)`` -> the open facts, each with an id and plain ``text``; ``review(data, fact_id, useful,
now=None)`` -> whether the answer was kept. The facts are whatever the test wrote to ``goal_fact_double.json`` in the workspace. Like the real
module it shows and keeps nothing while Ruby's ``fact`` switch is off. Invented facts only; it calls no model.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import goal_help

FILE = "goal_fact_double.json"


def _doc(data) -> dict:
    p = Path(data) / FILE
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"facts": [], "answers": {}}


def view(data, now=None) -> list:
    if not goal_help.load(data)["fact"]:
        return []
    doc = _doc(data)
    return [f for f in doc["facts"] if not isinstance(f, dict) or str(f.get("id")) not in doc["answers"]]


def review(data, fact_id, useful: bool, now=None) -> bool:
    if not isinstance(useful, bool) or type(fact_id) is not int:
        raise ValueError("answer")
    if not goal_help.load(data)["fact"]:
        return False
    doc = _doc(data)
    if not any(isinstance(f, dict) and f.get("id") == fact_id for f in doc["facts"]):
        return False
    doc["answers"][str(fact_id)] = "useful" if useful else "not_useful"
    (Path(data) / FILE).write_text(json.dumps(doc), encoding="utf-8")
    return True
