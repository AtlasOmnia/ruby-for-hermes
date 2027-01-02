"""Reusable Ruby Spaces definitions: built-in examples, and export of a Space's own definition (pure).

A template is a definition and nothing else. Records, ids, schedules, sources and grants have no place in the schema,
so a document that carries any of them is refused rather than trimmed.
"""
from __future__ import annotations

import re

from . import schema
from .contract import CONTRACT

_CONTACT = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+|\+?\d(?:[ ().-]*\d){9,}")   # an email address, or ten or more digits


def _space(title: str, fields: list, widgets: list) -> dict:
    """``fields``: (label, type, *options); ``widgets``: (type, title, field key, group key), the keys optional."""
    return {
        "schema": CONTRACT, "title": title,
        "fields": [{"key": label.lower().replace(" ", "_").replace("-", "_"), "label": label, "type": kind,
                    **({"options": options} if options else {})} for label, kind, *options in fields],
        "widgets": [dict(zip(("type", "title", "field", "group"), widget)) for widget in widgets]}


_EXAMPLES = {
    "business": _space(
        "Client pipeline",
        [("Client", "text"), ("Stage", "enum", "New", "Talking", "Proposal", "Won", "Lost"), ("Value", "money"),
         ("Next step", "text"), ("Follow-up", "date"), ("Notes", "note")],
        [("board", "Clients by stage", "stage"), ("chart", "Value by stage", "value", "stage"),
         ("summary", "Total value", "value"), ("table", "All clients"), ("form", "Add client")]),
    "subscription": _space(
        "Subscriptions",
        [("Name", "text"), ("Cost", "money"), ("Billing", "enum", "Monthly", "Yearly"), ("Renews", "date"),
         ("Active", "bool")],
        [("summary", "Total cost", "cost"), ("chart", "Cost by subscription", "cost", "name"),
         ("table", "All subscriptions"), ("form", "Add subscription")]),
    "research": _space(
        "Research watch",
        [("Topic", "text"), ("Status", "enum", "To read", "Reading", "Done"), ("Source", "text"), ("Found", "date"),
         ("Insight", "note")],
        [("board", "Reading board", "status"), ("note", "Insights", "insight"), ("table", "All findings"),
         ("form", "Add finding")]),
    "custom": _space(
        "Packing list",
        [("Item", "text"), ("Quantity", "number"), ("Packed", "bool")],
        [("progress", "Packed so far", "packed"), ("checklist", "To pack", "packed"), ("form", "Add item")]),
    "quiz": _space(
        "Quiz",
        [("Question", "text"), ("Answer", "text"), ("Learned", "bool")],
        [("quiz", "Practice", "question", "answer"), ("progress", "Learned so far", "learned"),
         ("form", "Add question")]),
    "scores": _space(
        "Scorekeeper",
        [("Player", "text"), ("Points", "number")],
        [("counter", "Points", "points"), ("chart", "Points by player", "points", "player"), ("form", "Add player")]),
}
NAMES = tuple(_EXAMPLES)


def example(name: str) -> dict:
    """A fresh copy of one built-in definition."""
    if name not in NAMES:
        raise ValueError("unknown_template")
    return schema.validate(_EXAMPLES[name])


def export(definition: dict) -> dict:
    """The definition as a reusable template. Wording that holds an email address or a phone or account number is
    refused (``private_content``): rename it first. Other names in titles, labels and options can't be recognized."""
    out = schema.validate(definition)
    wording = [out["title"], *(w["title"] for w in out["widgets"])]
    for field in out["fields"]:
        wording += field["label"], *field.get("options", ())
    if any(_CONTACT.search(text) for text in wording):
        raise ValueError("private_content")
    return out
