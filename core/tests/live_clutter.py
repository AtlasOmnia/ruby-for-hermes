"""Synthetic "live-clutter" fixture (S14.1): the shape of a busy live workspace, with invented content only.

About 350 learned facts (answered and inferred, some WORK-lane ``local_only``), 100 Todoist tasks (most overdue),
50 open scanner / dream candidates, 60 notes (Obsidian + Apple), plus a little calendar, bills, mail, weather and
reminders. Every word is generated from small invented vocabularies, so no real person, place or message is in it.
Deterministic: the same call always returns the same records.
"""
from __future__ import annotations

from ruby.collectors import base

FETCHED = "2026-11-28T15:00:00+00:00"
WORDS = ("garden", "invoice", "kettle", "harbor", "violin", "ledger", "bicycle", "lantern", "meadow", "pottery",
         "satchel", "compass", "orchard", "quartz", "ribbon", "saddle", "thimble", "walnut", "yarrow", "zephyr",
         "anchor", "biscuit", "candle", "dahlia", "ember", "fennel", "gravel", "hazel", "iris", "juniper")
CATEGORIES = ("preference", "routine", "person", "place", "work", "health", "finance", "schedule", "energy", "other")
SOURCES_SHOWN = ("calendar", "todoist", "reminders", "session_scan", "dream_connect", "bills", "weather", "mail",
                 "notes_obsidian", "notes_apple")


def _words(i: int, n: int) -> str:
    return " ".join(WORDS[(i * 7 + k * 3) % len(WORDS)] for k in range(n))


def facts(n: int = 350) -> list[dict]:
    out = []
    for i in range(n):
        lane = "work" if i % 9 == 0 else ("business" if i % 7 == 0 else "personal")
        out.append({"id": i + 1, "fact": f"Fact {i}: likes the {_words(i, 12)} arrangement on most days",
                    "category": CATEGORIES[i % len(CATEGORIES)], "topic": _words(i + 3, 2),
                    "inferred": 0 if i % 25 == 0 else 1, "source": "answer" if i % 25 == 0 else "memory",
                    "lane": lane, "local_only": int(lane == "work"), "confidence": round(0.3 + (i % 7) / 10, 2),
                    "updated_at": f"2026-11-{1 + i % 27:02d}T12:00:00+00:00", "evidence_ref": [f"memory:p:M#{i}"]})
    return out


def todoist(n: int = 100) -> list[dict]:
    out = []
    for i in range(n):
        overdue = i < 70
        due = f"2026-{10 + (i % 2)}-{1 + i % 27:02d}" if overdue else f"2026-12-{1 + i % 27:02d}"
        lane = "business" if i % 5 == 0 else "personal"
        out.append(base.record(lane, "todoist", f"todoist:{1000 + i}", FETCHED, title=f"Sort the {_words(i, 6)}",
                               due=due, due_has_time=False, overdue=overdue, priority=1 + i % 4, project="Inbox",
                               recurring=False, description=f"Remember the {_words(i + 1, 25)}"))
    return out


def candidates(n: int = 50) -> list[dict]:
    out = []
    for i in range(n):
        source = "dream_connect" if i % 5 == 0 else "session_scan"
        lane = "work" if i % 4 == 0 else "personal"
        out.append(base.record(lane, source, f"scan:clutter:{i}", f"2026-11-{1 + i % 27:02d}T12:00:00+00:00",
                               kind="follow_up", text=f"Follow up on the {_words(i, 30)}", due=None,
                               local_only=lane == "work", candidate_id=i + 1))
    return out


def notes(n_obsidian: int = 50, n_apple: int = 10) -> list[dict]:
    out = []
    for i in range(n_obsidian + n_apple):
        kind, source = ("obsidian", "notes_obsidian") if i < n_obsidian else ("apple", "notes_apple")
        out.append(base.record("personal", source, f"note:{kind}:{i:012x}", FETCHED, title=f"Notes on {_words(i, 3)}",
                               title_hash=f"t{i}", folder="Inbox", modified=f"2026-11-{1 + i % 27:02d}T09:00:00-05:00",
                               body=f"Thinking about the {_words(i, 120)}", body_status="ok", body_truncated=False,
                               pointer_only=False, untrusted_content=True))
    return out


def few() -> list[dict]:
    out = [base.record("personal", "calendar", f"cal:c{i}", FETCHED, event_id=f"c{i}",
                       occurrence=f"2026-11-{28 + i % 3}T1{i}:00:00-05:00", title=f"Visit the {_words(i, 2)}",
                       start=f"2026-11-{28 + i % 3}T1{i}:00:00-05:00", end=f"2026-11-{28 + i % 3}T1{i}:30:00-05:00",
                       all_day=False, busy=True, location=None, virtual=False) for i in range(5)]
    out += [base.record("personal", "bills", f"bill:b{i}", FETCHED, payee=f"Utility {i}", category="utilities",
                        due_rule="monthly", next_due=f"2026-12-0{i + 1}", overdue=False, amount=40.0 + i,
                        autopay=False, status="active", eligible=True, needs_confirmation=False) for i in range(3)]
    out += [base.record("personal", "mail", f"mail:{i}", FETCHED, account="Inbox", sender_role="person",
                        sender_domain="example.org", subject=f"About the {_words(i, 4)}", subject_hash=f"s{i}",
                        received=f"2026-11-28T0{i}:10:00-05:00", unread=True, flagged=False, needs_reply=True,
                        pointer_only=False, untrusted_content=True, body=f"Hello, {_words(i, 200)}",
                        body_status="ok", body_truncated=False, attachments=[]) for i in range(8)]
    out += [base.record("personal", "weather", f"weather:2026-11-28T1{i}:00", FETCHED,
                        block_start=f"2026-11-28T1{i}:00:00-05:00", block_end=f"2026-11-28T1{i + 3}:00:00-05:00",
                        precip_bucket="low", temp_bucket="mild") for i in range(2)]
    out += [base.record("personal", "reminders", f"reminder:r{i}", FETCHED, title=f"Water the {_words(i, 2)}",
                        due=f"2026-11-2{8 + i % 2}", due_has_time=False, overdue=False) for i in range(3)]
    return out


def records() -> list[dict]:
    """Collector records first (the order ``snapshot.build`` + ``candidate_records`` produce), candidates after."""
    return few() + todoist() + notes() + candidates()
