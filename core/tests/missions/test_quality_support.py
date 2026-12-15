"""Shared synthetic fixtures for the quality lane (no tests here; invented material only, offline).

Three local catalogs next to the runtime lane's conference (``test_runtime_support``): a meeting agenda, a deadline
requirements list and an options list, all ``ruby_text/1`` explicit local material with fixed dates. Each event title
carries its own canary so a leak between missions or into the ledger is visible.
"""
from __future__ import annotations

from ruby.missions import research

import test_runtime_support as S

MEETING_TEXT = """record: event
name: Vendor renewal review
start: 2027-02-19T15:00:00-05:00
location: Room 4B

record: session
id: a1
title: Security questionnaire status
start: 2027-02-19T15:00:00-05:00
end: 2027-02-19T15:20:00-05:00
topics: security; questionnaire
speakers: Pat Lee

record: session
id: a2
title: Renewal pricing and seat count
start: 2027-02-19T15:20:00-05:00
end: 2027-02-19T15:45:00-05:00
topics: pricing; seats
speakers: Dana Cho

record: session
id: a3
title: Office move update
start: 2027-02-19T15:45:00-05:00
end: 2027-02-19T15:55:00-05:00

record: speaker
name: Pat Lee
role: Account lead
org: Northwind Supply

record: speaker
name: Dana Cho
role: Procurement manager
"""

DEADLINE_TEXT = """record: requirement
id: r1
text: Submit the signed grant agreement
due: 2027-02-19

record: requirement
id: r2
text: Upload the budget justification
due: 2027-02-10

record: requirement
id: r3
text: Confirm the project start date
due: 2027-03-15

record: requirement
id: r4
text: Name a finance contact
"""

OPTIONS_TEXT = """record: option
id: o1
name: Larkspur Sync Pro
summary: Hosted sync service with offline support
features: offline sync; end-to-end encryption; audit log
cost: 120 USD/year
limits: 10 seats

record: option
id: o2
name: Tidepool Basic
features: offline sync
cost: 60 USD/year
limits: 3 seats

record: option
id: o3
name: Cedar Local
features: end-to-end encryption; self-hosted
cost: 0 USD/year
limits: no mobile app
"""

TITLES = {"conference": "Qx9 private trip", "meeting": "Mt4 renewal call", "deadline": "Dl6 grant filing",
          "comparison": "Cp2 sync tool choice"}
GOALS = {"conference": S.GOALS, "meeting": ["renewal pricing", "security questionnaire", "data retention"],
         "deadline": [], "comparison": ["offline sync", "end-to-end encryption"]}
DEADLINES = {"conference": S.DEADLINE, "meeting": "2027-02-19T14:00:00-05:00",
             "deadline": "2027-02-20T12:00:00-05:00", "comparison": "2027-02-21T09:00:00-05:00"}


def _local(cid: str, kind: str, name: str, role: str, text: str, label: str) -> dict:
    return {"schema": research.CATALOG_SCHEMA, "catalog_id": cid, "kind": kind, "name": name, "allowed_hosts": [],
            "sources": [{"id": "main", "role": role, "format": "ruby_text/1", "text": text, "as_of": "2027-02-12",
                         "label": label}]}


def meeting_catalog(text: str = MEETING_TEXT) -> dict:
    return _local("cat-meet", "meeting", "Vendor renewal review", "agenda", text, "Meeting agenda")


def deadline_catalog(text: str = DEADLINE_TEXT) -> dict:
    return _local("cat-dead", "deadline", "Grant filing", "requirements", text, "Funder checklist")


def comparison_catalog(text: str = OPTIONS_TEXT) -> dict:
    return _local("cat-cmp", "comparison", "Sync tool options", "options", text, "Vendor sheet")


CATALOG_IDS = {"conference": S.CID, "meeting": "cat-meet", "deadline": "cat-dead", "comparison": "cat-cmp"}


def catalogs() -> list[dict]:
    return [S.local_catalog(), meeting_catalog(), deadline_catalog(), comparison_catalog()]


def record(kind: str, occurrence: str = "one", **over) -> dict:
    rec = S.record(occurrence, series=kind[:4], deadline=DEADLINES[kind], catalog_id=CATALOG_IDS[kind],
                   title=TITLES[kind], kind=kind, goals=GOALS[kind] or ["x"])
    rec["goals"] = list(GOALS[kind])
    rec.update(over)
    return rec


def event(kind: str, **over) -> dict:
    """The shared research event (as the engine passes it to ``prepare``)."""
    ev = {"id": f"{kind[:4]}:one", "revision": 1, "lane": "business", "kind": kind, "title": TITLES[kind],
          "deadline": DEADLINES[kind], "goals": list(GOALS[kind]), "catalog_id": CATALOG_IDS[kind]}
    ev.update(over)
    return ev


CATALOG = {"conference": S.local_catalog, "meeting": meeting_catalog, "deadline": deadline_catalog,
           "comparison": comparison_catalog}


def assemble(kind: str, *, catalog=None, ev=None, now=S.NOW):
    return research.assemble(ev or event(kind), catalog or CATALOG[kind](), fetch=None, gate=lambda: True, now=now)
