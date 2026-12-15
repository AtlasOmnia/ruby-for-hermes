"""Synthetic conference fixture for the research lane (shared by the test_research*.py modules).

Fixed, invented sources only: a schema.org JSON-LD agenda page and a ruby_text/1 speakers page on two approved
hosts, plus the same material as explicit local catalog text. Nothing here touches the network."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from ruby.missions import research, transport

ET = ZoneInfo("America/New_York")
NOW = datetime(2027, 2, 1, 12, 0, tzinfo=ET)
RETRIEVED = datetime(2027, 2, 1, 17, 0, tzinfo=timezone.utc)
AGENDA_HOST = "agenda.lfsummit.example"
PEOPLE_HOST = "people.lfsummit.example"
AGENDA_URL = f"https://{AGENDA_HOST}/2027/agenda"
PEOPLE_URL = f"https://{PEOPLE_HOST}/2027/speakers.txt"
TITLE_CANARY = "Zq7 canary trip"
GOAL_CANARY = "zq7goalcanary"


def person(name):
    return {"@type": "Person", "name": name}


def agenda_data(extra_sessions=()):
    sessions = [
        {"@type": "Event", "identifier": "s1", "name": "Local-first sync in practice",
         "startDate": "2027-03-04T10:00:00-05:00", "endDate": "2027-03-04T10:45:00-05:00",
         "description": "How production teams ship CRDT sync while keeping privacy by default.",
         "keywords": "local-first, sync, CRDT", "performer": [person("Ada Byron")]},
        {"@type": "Event", "identifier": "s2", "name": "Privacy engineering for on-device assistants",
         "startDate": "2027-03-04T10:15:00-05:00", "endDate": "2027-03-04T11:00:00-05:00",
         "description": "Threat models and data minimisation for assistants that run on the device.",
         "keywords": "privacy, on-device", "performer": [person("Lin Okafor")]},
        {"@type": "Event", "identifier": "s3", "name": "Hiring and growing Rust teams",
         "startDate": "2027-03-04T13:00:00-05:00", "endDate": "2027-03-04T13:45:00-05:00",
         "description": "What worked when building a systems team from two to twenty.",
         "keywords": "rust, hiring", "performer": [person("Sam Ruiz")]},
        {"@type": "Event", "identifier": "s4", "name": "Keynote: the future of cloud",
         "startDate": "2027-03-04T09:00:00-05:00", "endDate": "2027-03-04T09:45:00-05:00",
         "description": "Opening keynote.", "keywords": "cloud", "performer": [person("Kim Vale")]},
        *extra_sessions,
    ]
    return {"@context": "https://schema.org", "@type": "BusinessEvent", "name": "Local-First Summit 2027",
            "startDate": "2027-03-04T09:00:00-05:00", "endDate": "2027-03-05T17:00:00-05:00",
            "location": {"@type": "Place", "name": "Harbor Hall, Boston"}, "subEvent": sessions}


def agenda_html(data=None, *, head="", body=""):
    blob = json.dumps(data or agenda_data(), indent=1).replace("</", "<\\/")   # as real JSON-LD writers do
    return (f"<!doctype html><html><head><title>Agenda</title>{head}"
            f"<script type=\"application/ld+json\">{blob}</script></head>"
            f"<body><h1>Agenda</h1>{body}</body></html>")


SPEAKERS_TEXT = """record: speaker
name: Ada Byron
role: Staff engineer
org: Example Labs
bio: Builds sync engines.

record: speaker
name: Lin Okafor
role: Privacy researcher
org: Northwind University

record: speaker
name: Sam Ruiz
role: Engineering manager
org: Ferrous Co
"""


def event(**over):
    e = {"id": "series-lfs:occ-2027-03-04", "revision": 1, "lane": "business", "kind": "conference",
         "title": f"{TITLE_CANARY}", "deadline": "2027-02-20T17:00:00-05:00",
         "goals": ["local-first sync", "privacy engineering", f"hiring Rust engineers {GOAL_CANARY}"],
         "catalog_id": "cat-lfs-2027"}
    e.update(over)
    return e


def catalog(**over):
    c = {"schema": research.CATALOG_SCHEMA, "catalog_id": "cat-lfs-2027", "kind": "conference",
         "name": "Local-First Summit 2027", "allowed_hosts": [AGENDA_HOST, PEOPLE_HOST],
         "sources": [{"id": "agenda", "role": "agenda", "format": "schema_org_jsonld", "url": AGENDA_URL,
                      "label": "Summit agenda"},
                     {"id": "speakers", "role": "speakers", "format": "ruby_text/1", "url": PEOPLE_URL,
                      "label": "Speaker list"}]}
    c.update(over)
    return c


def local_catalog():
    c = catalog(allowed_hosts=[])
    c["sources"] = [{"id": "agenda", "role": "agenda", "format": "schema_org_jsonld", "text": agenda_html(),
                     "as_of": "2027-01-28", "label": "Saved agenda"},
                    {"id": "speakers", "role": "speakers", "format": "ruby_text/1", "text": SPEAKERS_TEXT,
                     "as_of": "2027-01-28", "label": "Saved speakers"}]
    return c


def pages(agenda=None, speakers=None):
    return {AGENDA_URL: ("text/html; charset=utf-8", (agenda or agenda_html()).encode()),
            PEOPLE_URL: ("text/plain; charset=utf-8", (speakers or SPEAKERS_TEXT).encode())}


def offline(page_map=None, hosts=(AGENDA_HOST, PEOPLE_HOST)):
    return transport.OfflineFetcher(frozenset(hosts), page_map if page_map is not None else pages(),
                                    clock=lambda: RETRIEVED)


class Gate:
    """Counts calls; closes after ``open_for`` calls (None = always open)."""

    def __init__(self, open_for=None):
        self.calls, self.open_for = 0, open_for

    def __call__(self):
        self.calls += 1
        return self.open_for is None or self.calls <= self.open_for


def clone(x):
    return copy.deepcopy(x)


def test_fixture_is_valid_and_offline():
    assert research.validate_event(event())["kind"] == "conference"
    assert research.validate_catalog(catalog())["catalog_id"] == "cat-lfs-2027"
    assert research.validate_catalog(local_catalog())["allowed_hosts"] == []
    f = offline()
    got = f(AGENDA_URL, gate=lambda: True)
    assert got.content_type == "text/html" and got.address is None and got.retrieved_at == RETRIEVED
