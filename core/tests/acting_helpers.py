"""Shared invented fixtures for S10 acting tests (levels, proposals, proposed actions, hands round trips).

Every record is invented. Todoist goes through ``fake_todoist.FakeTodoist`` on 127.0.0.1 and Telegram through
``send_helpers.FakeTelegram``; nothing reaches the network or a real Hermes home.
"""
from __future__ import annotations

import json
from pathlib import Path

from conftest import et
from ruby.collectors import base
from ruby.hands import protocol

T0 = et(2026, 11, 27, 9, 0)   # Friday 09:00 ET (weekday band); next business day = Monday 2026-11-30
FETCHED = "2026-11-27T14:00:00+00:00"


def raw_task(tid, content, due_date, *, recurring=False, priority=1, string=None):
    due = {"date": due_date, "datetime": None, "string": string or due_date, "is_recurring": recurring,
           "timezone": None, "lang": "en"}
    return {"id": str(tid), "content": content, "description": "", "priority": priority, "checked": False,
            "due": due, "updated_at": "2026-11-20T10:00:00Z"}


def rec(tid, title, due="2026-11-20", *, lane="personal", priority="p4", fp=None, recurring=False, overdue=True):
    fields = {"title": title, "due": due, "due_has_time": False, "overdue": overdue}
    if lane != "work":
        fields.update(priority=priority, project="Home", fp=fp or protocol.fingerprint(raw_task(tid, title, due)),
                      recurring=recurring)
    return base.record(lane, "todoist", f"todoist:{tid}", FETCHED, **fields)


def cal(eid, title, start="2026-11-30T10:00:00-05:00", lane="personal"):
    return base.record(lane, "calendar", f"cal:{eid}", FETCHED, event_id=eid, occurrence=start, title=title,
                       start=start, end=start, all_day=False, busy=True, location=None, virtual=False)


def overdue_records(n_personal=6, n_work=2):
    titles = ["Water the plants", "Sort the garage shelves", "Return the library books", "Clean the gutters",
              "Backup the laptop photos", "Fix the squeaky door", "Organize recipe binder", "Wash the car"]
    out = [rec(100 + i, titles[i % len(titles)]) for i in range(n_personal)]
    out += [rec(900 + i, f"Facility walkthrough {i}", lane="work") for i in range(n_work)]
    return out


def queue_dirs(root: Path) -> Path:
    """The hands queue layout as ``handsctl install`` creates it (S17 adds held / voided / grants)."""
    for sub in ("incoming", "processing", "done", "responses", "held", "voided", "grants", "grants/used",
                "grants/voided"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    return root


def incoming(root: Path) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((root / "incoming").glob("*.json"))]


def respond(root: Path, request_id: str, *, status="executed", code="executed", ok=True, undo_token=None, now=T0,
            counts=None):
    # a valid success receipt counts every task as written (hands counts only read-back-verified writes)
    default = {"tasks": 1, "written": 1} if status in ("executed", "undone") else {"tasks": 1}
    doc = protocol.response(request_id, status=status, code=code, ok=ok, result_ref="todoist:1",
                            undo_token=undo_token, undo_expires_at=None, counts=counts or default, now=now)
    (root / "responses" / f"{request_id}.json").write_text(json.dumps(doc))
    return doc
